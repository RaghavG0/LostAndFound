"""PostgreSQL access: a small bounded connection pool and a transaction helper.

The original code opened a new ``psycopg2.connect()`` per request. That works, but every
request paid a TCP + TLS + auth round trip to Render Postgres. This module keeps a
small pool (default 5, well under Render's per-plan connection limits) and makes
callers *wait* (up to ``DB_POOL_WAIT_SECONDS``) for a free connection instead of
failing immediately, which is what plain ``ThreadedConnectionPool`` would do.

Every connection uses UTC, a statement timeout and a lock timeout, so a stuck lock
can never hang a request forever.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import Iterator

import psycopg2
import psycopg2.extensions
import psycopg2.extras
import psycopg2.pool

from config import get_settings

log = logging.getLogger(__name__)


class DatabaseUnavailable(RuntimeError):
    """Raised when no connection can be obtained (DB down or pool exhausted)."""


_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_slots: threading.BoundedSemaphore | None = None
_init_lock = threading.Lock()


def connect_kwargs() -> dict:
    s = get_settings()
    if not s.database_url:
        raise DatabaseUnavailable("DATABASE_URL is not configured")
    kwargs = {
        "dsn": s.database_url,
        "connect_timeout": 5,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
        "application_name": "lost-and-found-api",
        "options": (
            f"-c timezone=UTC -c statement_timeout={s.db_statement_timeout_ms} "
            f"-c lock_timeout={s.db_lock_timeout_ms}"
        ),
    }
    if s.db_sslmode:
        kwargs["sslmode"] = s.db_sslmode
    return kwargs


def _ensure_pool() -> None:
    global _pool, _slots
    if _pool is not None:
        return
    with _init_lock:
        if _pool is not None:
            return
        s = get_settings()
        try:
            _pool = psycopg2.pool.ThreadedConnectionPool(0, s.db_pool_max, **connect_kwargs())
        except psycopg2.OperationalError as exc:
            raise DatabaseUnavailable("Could not connect to the database") from exc
        _slots = threading.BoundedSemaphore(s.db_pool_max)


def close_pool() -> None:
    global _pool, _slots
    with _init_lock:
        if _pool is not None:
            _pool.closeall()
        _pool, _slots = None, None


@contextmanager
def get_conn() -> Iterator[psycopg2.extensions.connection]:
    """Borrow a pooled connection. Broken connections are discarded, not reused."""
    _ensure_pool()
    assert _pool is not None and _slots is not None
    if not _slots.acquire(timeout=get_settings().db_pool_wait_seconds):
        raise DatabaseUnavailable("Timed out waiting for a database connection")
    conn = None
    try:
        try:
            conn = _pool.getconn()
        except psycopg2.OperationalError as exc:
            raise DatabaseUnavailable("Could not connect to the database") from exc
        yield conn
    finally:
        if conn is not None:
            broken = bool(conn.closed)
            if not broken and conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                try:
                    conn.rollback()
                except psycopg2.Error:
                    broken = True
            _pool.putconn(conn, close=broken)
        _slots.release()


@contextmanager
def transaction() -> Iterator[psycopg2.extras.RealDictCursor]:
    """Run a block in one transaction: COMMIT on success, ROLLBACK on any exception."""
    with get_conn() as conn:
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                yield cur
            conn.commit()
        except BaseException:
            if not conn.closed:
                conn.rollback()
            raise


def ping() -> bool:
    with transaction() as cur:
        cur.execute("SELECT 1 AS ok")
        return cur.fetchone()["ok"] == 1
