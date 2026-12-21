"""Test setup: a dedicated PostgreSQL test database, never production.

TEST_DATABASE_URL must point at a database whose name contains "test"; it is dropped
and recreated at the start of the session. Default: postgresql://postgres@localhost:5432/lostandfound_test
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg2
import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5432/lostandfound_test")
_db_name = urlparse(TEST_DB_URL).path.lstrip("/")
if "test" not in _db_name:
    raise RuntimeError(f"Refusing to run tests against database {_db_name!r}: name must contain 'test'")

UPLOAD_DIR = tempfile.mkdtemp(prefix="lf-test-uploads-")
ALLOWED_ORIGIN = "https://lost-and-found-bits.vercel.app"

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": TEST_DB_URL,
        "SESSION_SECRET": "test-secret-" + "x" * 40,
        "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
        "CORS_ORIGINS": f"{ALLOWED_ORIGIN},http://localhost:3000",
        "STORAGE_BACKEND": "local",
        "LOCAL_UPLOAD_DIR": UPLOAD_DIR,
        "ADMIN_EMAILS": "admin@hyderabad.bits-pilani.ac.in",
        "EXPIRY_SWEEP_INTERVAL_SECONDS": "0",
        "MAX_UPLOAD_BYTES": str(200 * 1024),
        "DB_POOL_MAX": "8",
        "LOG_LEVEL": "WARNING",
    }
)


def admin_url(url: str = TEST_DB_URL) -> str:
    parts = urlparse(url)
    return urlunparse(parts._replace(path="/postgres"))


def recreate_database(name: str) -> None:
    conn = psycopg2.connect(admin_url())
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{name}"')
    conn.close()


@pytest.fixture(scope="session", autouse=True)
def database():
    recreate_database(_db_name)
    import migrate

    migrate.run({"dsn": TEST_DB_URL})
    yield
    from db import close_pool

    close_pool()


@pytest.fixture(autouse=True)
def clean_tables(database):
    conn = psycopg2.connect(TEST_DB_URL)
    with conn, conn.cursor() as cur:
        cur.execute('TRUNCATE claimant_id_details, claim, item, "USER" RESTART IDENTITY CASCADE')
    conn.close()
    yield


@pytest.fixture
def raw_db():
    """A separate autocommit connection for arranging and asserting state."""
    conn = psycopg2.connect(TEST_DB_URL)
    conn.autocommit = True
    yield conn
    conn.close()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


class Users:
    def __init__(self, raw_db):
        self.raw_db = raw_db

    def create(self, local: str, name: str | None = None) -> dict:
        from auth import create_session_token

        email = f"{local}@hyderabad.bits-pilani.ac.in"
        with self.raw_db.cursor() as cur:
            cur.execute(
                'INSERT INTO "USER" (name, email, bits_id) VALUES (%s, %s, %s) RETURNING user_id',
                (name or local.title(), email, local[:20]),
            )
            user_id = cur.fetchone()[0]
        token, _ = create_session_token(user_id, email)
        return {"user_id": user_id, "email": email, "token": token, "headers": {"Authorization": f"Bearer {token}"}}


@pytest.fixture
def users(raw_db):
    return Users(raw_db)


@pytest.fixture
def reporter(users):
    return users.create("f20230001", "Riya Reporter")


@pytest.fixture
def claimant(users):
    return users.create("f20230002", "Chetan Claimant")


@pytest.fixture
def stranger(users):
    return users.create("f20230003", "Sam Stranger")


@pytest.fixture
def admin(users):
    return users.create("admin", "Ada Admin")


ITEM_FORM = {
    "item_name": "Blue water bottle",
    "description": "Milton, has a sticker",
    "location": "Library, F Block",
    "date_found": "2026-12-01",
    "category_id": "1",
    "phone_number": "9876543210",
    "room_number": "VK-101",
}


@pytest.fixture
def create_item(client):
    def _create(user: dict, **overrides) -> dict:
        files = overrides.pop("files", None)
        data = {**ITEM_FORM, **overrides}
        res = client.post("/api/items", data=data, files=files, headers=user["headers"])
        assert res.status_code == 201, res.text
        return res.json()

    return _create


CLAIM_BODY = {"id_number": "2023A7PS0002H", "room_number": "BM-202", "phone_number": "9000000002"}


@pytest.fixture
def claim_item(client):
    def _claim(user: dict, item_id: int, **overrides):
        return client.post("/api/claims", json={"item_id": item_id, **CLAIM_BODY, **overrides}, headers=user["headers"])

    return _claim
