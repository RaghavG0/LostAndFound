import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from db import DatabaseUnavailable, transaction
from storage import get_storage

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


@router.get("/api/health")
def health():
    """Liveness: the process is up. Used as Render's health-check path (it must not fail
    just because the database blips, or Render would restart a healthy process)."""
    return {"status": "ok"}


@router.get("/api/health/ready")
def ready():
    """Readiness: database reachable, storage configured, expiry job keeping up."""
    checks: dict = {}
    healthy = True
    try:
        with transaction() as cur:
            cur.execute(
                """
                SELECT
                  (SELECT max(version) FROM schema_migrations) AS schema_version,
                  (SELECT count(*) FROM claim
                    WHERE claim_status = 'ACTIVE' AND expires_at < now() - interval '2 hours')
                    AS overdue_active_claims
                """
            )
            row = cur.fetchone()
        checks["database"] = "ok"
        checks["schema_version"] = row["schema_version"]
        checks["overdue_active_claims"] = row["overdue_active_claims"]
    except DatabaseUnavailable:
        checks["database"] = "unavailable"
        healthy = False
    except Exception:
        log.exception("readiness check failed")
        checks["database"] = "error"
        healthy = False
    storage = get_storage()
    checks["storage"] = f"{storage.name}:{'configured' if storage.is_configured() else 'not-configured'}"
    healthy = healthy and storage.is_configured()
    return JSONResponse({"status": "ok" if healthy else "degraded", "checks": checks}, status_code=200 if healthy else 503)
