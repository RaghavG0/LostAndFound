"""Scheduled claim expiry.

Render Cron Job command (root directory ``backend``):
    python -m jobs.expire_claims

Exit code 0 on success, 1 on failure, so Render marks a failed run (and emails the
owner if notifications are enabled). Safe to run as often as you like: every step is
idempotent and uses row locks, so it cannot race user requests or another run.
"""
import logging
import sys

from config import get_settings
from db import close_pool
from logging_config import configure_logging
from services.claims import expire_due_claims

log = logging.getLogger("jobs.expire_claims")


def main() -> int:
    configure_logging(get_settings().log_level)
    try:
        total = {"candidates": 0, "expired": 0, "skipped_locked": 0}
        while True:  # drain in batches
            result = expire_due_claims(batch_size=500)
            for key in total:
                total[key] += result[key]
            if result["candidates"] < 500 or result["expired"] == 0:
                break
        log.info("expiry job finished", extra=total)
        return 0
    except Exception:
        log.exception("expiry job failed")
        return 1
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main())
