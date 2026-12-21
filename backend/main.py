"""Lost & Found API.

Start command (unchanged from the original deployment):
    uvicorn main:app --host 0.0.0.0 --port $PORT
"""
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

import psycopg2
import psycopg2.errors
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from config import get_settings
from db import DatabaseUnavailable, close_pool
from errors import DomainError
from logging_config import configure_logging
from routers import admin, auth_routes, claims, health, items
from storage import ImageValidationError, StorageError

settings = get_settings()
configure_logging(settings.log_level)
log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info(
        "api starting",
        extra={
            "environment": settings.environment,
            "storage": settings.storage_backend,
            "cors_origins": list(settings.cors_origins),
        },
    )
    yield
    close_pool()


app = FastAPI(title="BITS Lost & Found API", version="2.0.0", lifespan=lifespan)

# ---------------------------------------------------------------- CORS
# Explicit allow-list from CORS_ORIGINS (comma separated). No wildcard. Credentials are
# not needed because auth uses an Authorization header, not cookies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
    max_age=600,
)


# ---------------------------------------------------------------- request logging
@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    response.headers["X-Request-ID"] = request_id
    # Only log what is worth reading: errors and slow requests. Never the query string
    # (it can contain search text) or headers (they carry the bearer token).
    if response.status_code >= 400 or elapsed_ms > 1000:
        level = logging.WARNING if response.status_code >= 500 or elapsed_ms > 1000 else logging.INFO
        log.log(
            level,
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": elapsed_ms,
            },
        )
    return response


# ---------------------------------------------------------------- error mapping
def _error(request: Request, status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(
        {"detail": detail, "request_id": getattr(request.state, "request_id", None)},
        status_code=status_code,
    )


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return _error(request, exc.status_code, exc.detail)


@app.exception_handler(ImageValidationError)
async def image_error(request: Request, exc: ImageValidationError):
    return _error(request, exc.status_code, str(exc))


@app.exception_handler(StorageError)
async def storage_error(request: Request, exc: StorageError):
    log.error("object storage error", exc_info=exc, extra={"request_id": request.state.request_id})
    return _error(request, 503, "Image storage is temporarily unavailable, please try again")


@app.exception_handler(psycopg2.errors.UniqueViolation)
async def unique_violation(request: Request, exc: psycopg2.errors.UniqueViolation):
    # Safety net: the row lock should make this unreachable for claims, but if the
    # partial unique index fires, the client still gets a clean conflict, not a 500.
    constraint = getattr(getattr(exc, "diag", None), "constraint_name", None)
    log.warning("unique violation", extra={"constraint": constraint, "request_id": request.state.request_id})
    if constraint == "uq_claim_live_per_item":
        return _error(request, 409, "This item was just claimed by someone else")
    return _error(request, 409, "This record already exists")


@app.exception_handler(psycopg2.errors.LockNotAvailable)
async def lock_timeout(request: Request, exc: psycopg2.errors.LockNotAvailable):
    return _error(request, 409, "This item is being updated by someone else, please retry")


@app.exception_handler(DatabaseUnavailable)
async def db_unavailable(request: Request, exc: DatabaseUnavailable):
    log.error("database unavailable", extra={"request_id": request.state.request_id, "reason": str(exc)})
    return _error(request, 503, "Database temporarily unavailable, please try again")


@app.exception_handler(psycopg2.OperationalError)
async def db_operational(request: Request, exc: psycopg2.OperationalError):
    log.error("database error", exc_info=exc, extra={"request_id": request.state.request_id})
    return _error(request, 503, "Database temporarily unavailable, please try again")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.error("unhandled error", exc_info=exc, extra={"request_id": getattr(request.state, "request_id", None)})
    return _error(request, 500, "Internal server error")


# ---------------------------------------------------------------- routes
app.include_router(health.router)
app.include_router(auth_routes.router)
app.include_router(items.router)
app.include_router(claims.router)
app.include_router(admin.router)

# Legacy images (pre-Cloudinary rows store "/uploads/<file>"). Served only until
# scripts/migrate_local_images.py has moved them; new uploads never land here in production.
if os.path.isdir(settings.local_upload_dir):
    app.mount("/uploads", StaticFiles(directory=settings.local_upload_dir), name="uploads")
