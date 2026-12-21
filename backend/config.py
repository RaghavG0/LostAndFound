"""Environment-driven configuration.

All settings come from environment variables (loaded from backend/.env in local
development). Secrets are never logged. ``get_settings()`` is cached; tests can call
``get_settings.cache_clear()`` after changing the environment.
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger(__name__)

DEV_CORS_ORIGINS = ("http://localhost:3000", "http://127.0.0.1:3000")


def _list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    # Origins never carry a trailing slash; the original list contained one that
    # could never match a browser Origin header.
    return [part.strip().rstrip("/") for part in raw.split(",") if part.strip()]


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    environment: str
    database_url: str
    db_sslmode: str | None
    db_pool_max: int
    db_pool_wait_seconds: float
    db_statement_timeout_ms: int
    db_lock_timeout_ms: int

    google_client_id: str | None
    allowed_email_domain: str
    session_secret: str
    session_ttl_hours: int
    admin_emails: frozenset[str]

    cors_origins: tuple[str, ...]
    cors_origin_regex: str | None

    storage_backend: str  # "cloudinary" (production) or "local" (development/tests only)
    local_upload_dir: str
    cloudinary_folder: str
    max_upload_bytes: int
    max_image_pixels: int

    claim_ttl_days: int
    expiry_sweep_interval_seconds: int
    log_level: str

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def _load() -> Settings:
    environment = os.getenv("ENVIRONMENT", "development").strip().lower()
    is_prod = environment == "production"

    session_secret = os.getenv("SESSION_SECRET", "")
    if not session_secret:
        if is_prod:
            raise ConfigError("SESSION_SECRET must be set in production")
        # Development convenience: a per-process secret. Sessions do not survive a restart.
        session_secret = secrets.token_urlsafe(48)
        log.warning("SESSION_SECRET not set; using an ephemeral development secret")
    elif is_prod and len(session_secret) < 32:
        raise ConfigError("SESSION_SECRET must be at least 32 characters")

    cors_origins = tuple(_list("CORS_ORIGINS"))
    if not cors_origins and not is_prod:
        cors_origins = DEV_CORS_ORIGINS
    if "*" in cors_origins:
        raise ConfigError("CORS_ORIGINS must list explicit origins; '*' is not allowed")

    storage_backend = os.getenv("STORAGE_BACKEND", "local" if not is_prod else "cloudinary").lower()
    if storage_backend not in {"local", "cloudinary"}:
        raise ConfigError("STORAGE_BACKEND must be 'local' or 'cloudinary'")

    settings = Settings(
        environment=environment,
        database_url=os.getenv("DATABASE_URL", ""),
        db_sslmode=os.getenv("DB_SSLMODE") or None,
        db_pool_max=_int("DB_POOL_MAX", 5),
        db_pool_wait_seconds=float(os.getenv("DB_POOL_WAIT_SECONDS", "10")),
        db_statement_timeout_ms=_int("DB_STATEMENT_TIMEOUT_MS", 10_000),
        db_lock_timeout_ms=_int("DB_LOCK_TIMEOUT_MS", 5_000),
        google_client_id=os.getenv("GOOGLE_CLIENT_ID") or None,
        allowed_email_domain=os.getenv("ALLOWED_EMAIL_DOMAIN", "hyderabad.bits-pilani.ac.in").lower(),
        session_secret=session_secret,
        session_ttl_hours=_int("SESSION_TTL_HOURS", 12),
        admin_emails=frozenset(e.lower() for e in _list("ADMIN_EMAILS")),
        cors_origins=cors_origins,
        cors_origin_regex=os.getenv("CORS_ORIGIN_REGEX") or None,
        storage_backend=storage_backend,
        local_upload_dir=os.getenv("LOCAL_UPLOAD_DIR", os.path.join(os.path.dirname(__file__), "uploads")),
        cloudinary_folder=os.getenv("CLOUDINARY_FOLDER", "lost-and-found/items").strip("/"),
        max_upload_bytes=_int("MAX_UPLOAD_BYTES", 5 * 1024 * 1024),
        max_image_pixels=_int("MAX_IMAGE_PIXELS", 40_000_000),
        claim_ttl_days=_int("CLAIM_TTL_DAYS", 7),
        expiry_sweep_interval_seconds=_int("EXPIRY_SWEEP_INTERVAL_SECONDS", 60),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )

    if is_prod:
        missing = [
            name
            for name, value in (
                ("DATABASE_URL", settings.database_url),
                ("GOOGLE_CLIENT_ID", settings.google_client_id),
                ("CORS_ORIGINS", settings.cors_origins),
            )
            if not value
        ]
        if missing:
            raise ConfigError(f"Missing required production settings: {', '.join(missing)}")
        if settings.storage_backend == "local":
            raise ConfigError("STORAGE_BACKEND=local is not allowed in production (Render disk is ephemeral)")
        if not os.getenv("CLOUDINARY_URL"):
            raise ConfigError("CLOUDINARY_URL must be set when STORAGE_BACKEND=cloudinary")
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _load()
