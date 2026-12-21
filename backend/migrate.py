"""Minimal versioned migration runner for the raw-SQL schema.

    python migrate.py            # apply pending migrations
    python migrate.py --status   # show applied / pending, change nothing

* Migrations are ``migrations/NNNN_name.sql`` and run in filename order.
* Each file runs in its own transaction together with its ``schema_migrations`` row,
  so a failure leaves the database exactly as it was before that file.
* A session-level advisory lock makes concurrent runs (two deploys at once) safe.
* An existing pre-upgrade database (has the ``item`` table, no ``schema_migrations``) is
  *baselined*: 0001 is recorded as applied without executing it.
* Applied files are checksummed; editing an applied migration is reported as an error.

Why not Alembic: the project deliberately uses raw SQL via psycopg2; Alembic would add
SQLAlchemy only to run SQL files. This file is ~100 lines and has tests.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from pathlib import Path

import psycopg2

from db import connect_kwargs

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BASELINE = "0001_baseline"
LOCK_KEY = 74_201_337  # arbitrary, constant advisory-lock id for this app

log = logging.getLogger("migrate")


class MigrationError(RuntimeError):
    pass


def discover(directory: Path = MIGRATIONS_DIR) -> list[tuple[str, str, str]]:
    files = sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    out = []
    for f in files:
        sql = f.read_text(encoding="utf-8")
        out.append((f.stem, sql, hashlib.sha256(sql.encode()).hexdigest()))
    return out


def _bootstrap(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    TEXT PRIMARY KEY,
            checksum   TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            baselined  BOOLEAN NOT NULL DEFAULT false
        )
        """
    )


def run(dsn_kwargs: dict | None = None, *, status_only: bool = False, directory: Path = MIGRATIONS_DIR) -> list[str]:
    migrations = discover(directory)
    conn = psycopg2.connect(**(dsn_kwargs or connect_kwargs()))
    conn.autocommit = False
    applied_now: list[str] = []
    try:
        cur = conn.cursor()
        cur.execute("SET lock_timeout = 0; SET statement_timeout = 0")
        cur.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        _bootstrap(cur)
        conn.commit()

        cur.execute("SELECT version, checksum FROM schema_migrations")
        applied = dict(cur.fetchall())

        if BASELINE not in applied:
            cur.execute("SELECT to_regclass('public.item') IS NOT NULL")
            if cur.fetchone()[0]:
                baseline = next(m for m in migrations if m[0] == BASELINE)
                if status_only:
                    print(f"would baseline existing schema as {BASELINE}")
                else:
                    cur.execute(
                        "INSERT INTO schema_migrations (version, checksum, baselined) VALUES (%s, %s, true)",
                        (BASELINE, baseline[2]),
                    )
                    conn.commit()
                    log.warning("existing schema detected; recorded %s as baseline", BASELINE)
                    applied[BASELINE] = baseline[2]

        for version, sql, checksum in migrations:
            if version in applied:
                if applied[version] != checksum and version != BASELINE:
                    raise MigrationError(f"{version} was modified after being applied")
                if status_only:
                    print(f"applied  {version}")
                continue
            if status_only:
                print(f"pending  {version}")
                continue
            log.warning("applying %s", version)
            try:
                cur.execute(sql)
                cur.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)", (version, checksum)
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            applied_now.append(version)
        return applied_now
    finally:
        try:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            conn.commit()
        finally:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--status", action="store_true", help="list applied/pending migrations only")
    args = parser.parse_args(argv)
    try:
        done = run(status_only=args.status)
    except Exception as exc:
        log.error("migration failed: %s", exc)
        return 1
    if not args.status:
        print(f"applied {len(done)} migration(s): {', '.join(done) or 'none pending'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
