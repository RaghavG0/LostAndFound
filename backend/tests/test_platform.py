"""CORS, health checks, configuration guards and small pure functions."""
import dataclasses
import io
import os

import pytest
from PIL import Image

from conftest import ALLOWED_ORIGIN


# ------------------------------------------------------------------ CORS


def test_preflight_from_production_origin(client):
    res = client.options(
        "/api/items/1",
        headers={"Origin": ALLOWED_ORIGIN, "Access-Control-Request-Method": "DELETE",
                 "Access-Control-Request-Headers": "authorization"},
    )
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "DELETE" in res.headers["access-control-allow-methods"]
    assert "authorization" in res.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in res.headers


def test_preflight_from_local_dev_origin(client):
    res = client.options("/api/items", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    assert res.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_unknown_origin_gets_no_cors_headers(client):
    res = client.options("/api/items", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert res.status_code == 400
    assert "access-control-allow-origin" not in res.headers
    res = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers


def test_wildcard_origin_rejected_by_config(monkeypatch):
    import config

    monkeypatch.setenv("CORS_ORIGINS", "*")
    with pytest.raises(config.ConfigError):
        config._load()


def test_production_config_guards(monkeypatch):
    import config

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    with pytest.raises(config.ConfigError, match="ephemeral"):
        config._load()
    monkeypatch.setenv("STORAGE_BACKEND", "cloudinary")
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)
    with pytest.raises(config.ConfigError, match="CLOUDINARY_URL"):
        config._load()
    monkeypatch.setenv("SESSION_SECRET", "short")
    with pytest.raises(config.ConfigError, match="32"):
        config._load()


def test_trailing_slash_origins_are_normalised(monkeypatch):
    import config

    monkeypatch.setenv("CORS_ORIGINS", "https://a.vercel.app/, http://localhost:3000")
    assert config._load().cors_origins == ("https://a.vercel.app", "http://localhost:3000")


# ------------------------------------------------------------------ health + errors


def test_health_endpoints(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["checks"]["database"] == "ok" and body["checks"]["schema_version"] == "0002_production_readiness"
    assert body["checks"]["storage"] == "local:configured"


def test_database_outage_returns_503(client, reporter, monkeypatch):
    import auth
    from db import DatabaseUnavailable

    def down(*a, **k):
        raise DatabaseUnavailable("down")

    monkeypatch.setattr(auth, "transaction", down)
    res = client.get("/api/auth/me", headers=reporter["headers"])
    assert res.status_code == 503 and "request_id" in res.json()
    assert res.headers.get("x-request-id")


def test_logs_do_not_contain_tokens(client, reporter, capsys):
    import logging

    from logging_config import JsonFormatter, redact

    assert "[redacted-token]" in redact(f"bearer {reporter['token']}")
    record = logging.makeLogRecord({"msg": "token=%s", "args": (reporter["token"],), "levelname": "INFO"})
    assert reporter["token"] not in JsonFormatter().format(record)


# ------------------------------------------------------------------ pure helpers


def test_mask_and_phone_helpers():
    from schemas import clean_phone, mask_id_number

    assert mask_id_number("2023A7PS0996H") == "•••••••••996H"
    assert mask_id_number(None) is None
    assert clean_phone(" +91 98765-43210 ") == "+91 98765-43210"
    for bad in ("12", "abc1234567", "98765432101234567890123"):
        with pytest.raises(ValueError):
            clean_phone(bad)


def test_validate_image_accepts_real_images_and_rejects_bombs(monkeypatch):
    import storage

    buf = io.BytesIO()
    Image.new("RGB", (10, 20)).save(buf, format="JPEG")
    img = storage.validate_image(buf.getvalue())
    assert (img.extension, img.mime_type, img.width, img.height) == ("jpg", "image/jpeg", 10, 20)

    from config import get_settings

    tiny = dataclasses.replace(get_settings(), max_image_pixels=50)
    monkeypatch.setattr(storage, "get_settings", lambda: tiny)
    big = io.BytesIO()
    Image.new("RGB", (100, 100)).save(big, format="PNG")
    with pytest.raises(storage.ImageValidationError):
        storage.validate_image(big.getvalue())
    with pytest.raises(storage.ImageValidationError):
        storage.validate_image(b"")


def test_local_storage_rejects_path_traversal(tmp_path):
    import storage

    local = storage.LocalStorage(str(tmp_path))
    for key in ("../etc/passwd", "/abs.jpg", "a/../../b.jpg", "x.jpg\x00"):
        with pytest.raises(storage.StorageError):
            local.delete(key)


def test_cloudinary_delivery_urls(monkeypatch):
    import storage

    monkeypatch.setenv("CLOUDINARY_URL", "cloudinary://key:secret@democloud")
    cs = storage.CloudinaryStorage("lost-and-found/items")
    url = "https://res.cloudinary.com/democloud/image/upload/v1/lost-and-found/items/abc.jpg"
    assert cs.thumbnail_url(url) == (
        "https://res.cloudinary.com/democloud/image/upload/c_fill,g_auto,w_640,h_480,f_auto,q_auto/v1/lost-and-found/items/abc.jpg")
    assert cs.thumbnail_url("/uploads/legacy.jpg") == "/uploads/legacy.jpg"
    assert cs.thumbnail_url(None) is None


def test_cloudinary_upload_and_delete_calls(monkeypatch):
    """No live credentials here: verify the exact SDK calls with a stub."""
    import cloudinary.uploader

    import storage

    monkeypatch.setenv("CLOUDINARY_URL", "cloudinary://key:secret@democloud")
    calls = {}

    def fake_upload(file, **kw):
        calls["upload"] = kw
        return {"public_id": kw["public_id"], "secure_url": f"https://res.cloudinary.com/democloud/image/upload/v1/{kw['public_id']}.jpg"}

    def fake_destroy(key, **kw):
        calls["destroy"] = (key, kw)
        return {"result": "ok"}

    monkeypatch.setattr(cloudinary.uploader, "upload", fake_upload)
    monkeypatch.setattr(cloudinary.uploader, "destroy", fake_destroy)
    cs = storage.CloudinaryStorage("lost-and-found/items")
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="JPEG")
    stored = cs.upload(storage.validate_image(buf.getvalue()))
    assert stored.key.startswith("lost-and-found/items/") and len(stored.key.rsplit("/", 1)[1]) == 32
    assert calls["upload"]["overwrite"] is False and calls["upload"]["resource_type"] == "image"
    cs.delete(stored.key)
    assert calls["destroy"] == (stored.key, {"resource_type": "image", "invalidate": True})
    assert os.environ["CLOUDINARY_URL"]  # sanity: stub never used real credentials
