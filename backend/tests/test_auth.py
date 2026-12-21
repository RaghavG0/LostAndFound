import time

import jwt
import pytest

import auth


def _google(monkeypatch, **claims):
    info = {
        "iss": "https://accounts.google.com",
        "email": "f20230099@hyderabad.bits-pilani.ac.in",
        "email_verified": True,
        "name": "New Student",
        "sub": "123",
        **claims,
    }
    seen = {}

    def fake_verify(token, request, audience, clock_skew_in_seconds):
        seen["audience"] = audience
        if token.startswith("bad"):
            raise ValueError("Token used too late")
        return info

    monkeypatch.setattr(auth.google_id_token, "verify_oauth2_token", fake_verify)
    return seen


def test_login_issues_session_and_creates_user(client, monkeypatch, raw_db):
    seen = _google(monkeypatch)
    res = client.post("/api/auth/google", json={"id_token": "x" * 40})
    assert res.status_code == 200, res.text
    body = res.json()
    assert seen["audience"] == "test-client-id.apps.googleusercontent.com"
    assert body["token_type"] == "bearer" and body["access_token"]
    assert body["user"]["email"] == body["email"] == "f20230099@hyderabad.bits-pilani.ac.in"
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["user_id"] == body["user_id"]
    # Second login reuses the same row
    again = client.post("/api/auth/google", json={"id_token": "x" * 40}).json()
    assert again["user_id"] == body["user_id"]
    with raw_db.cursor() as cur:
        cur.execute('SELECT count(*) FROM "USER"')
        assert cur.fetchone()[0] == 1


def test_login_rejects_other_domains(client, monkeypatch):
    _google(monkeypatch, email="someone@gmail.com")
    assert client.post("/api/auth/google", json={"id_token": "x" * 40}).status_code == 403


def test_login_rejects_lookalike_domain(client, monkeypatch):
    _google(monkeypatch, email="x@evil-hyderabad.bits-pilani.ac.in")
    assert client.post("/api/auth/google", json={"id_token": "x" * 40}).status_code == 403


def test_login_rejects_unverified_email(client, monkeypatch):
    _google(monkeypatch, email_verified=False)
    assert client.post("/api/auth/google", json={"id_token": "x" * 40}).status_code == 401


def test_login_rejects_invalid_google_token(client, monkeypatch):
    _google(monkeypatch)
    assert client.post("/api/auth/google", json={"id_token": "bad" + "x" * 40}).status_code == 401


def test_login_fails_closed_without_client_id(client, monkeypatch):
    _google(monkeypatch)
    import dataclasses

    from config import get_settings

    patched = dataclasses.replace(get_settings(), google_client_id=None)
    monkeypatch.setattr(auth, "get_settings", lambda: patched)
    assert client.post("/api/auth/google", json={"id_token": "x" * 40}).status_code == 503


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/items"),
        ("get", "/api/items/mine"),
        ("post", "/api/items"),
        ("delete", "/api/items/1"),
        ("get", "/api/claims"),
        ("get", "/api/claims/my"),
        ("post", "/api/claims"),
        ("post", "/api/claim"),
        ("delete", "/api/claims/1"),
        ("post", "/api/claims/1/complete"),
        ("get", "/api/admin/claims"),
        ("get", "/api/auth/me"),
    ],
)
def test_protected_endpoints_require_a_session(client, method, path):
    res = getattr(client, method)(path)
    assert res.status_code == 401
    assert res.headers.get("www-authenticate") == "Bearer"


def test_expired_session_rejected(client, reporter):
    from config import get_settings

    now = int(time.time())
    token = jwt.encode(
        {"sub": str(reporter["user_id"]), "iat": now - 7200, "nbf": now - 7200, "exp": now - 3600,
         "iss": auth.TOKEN_ISSUER, "aud": auth.TOKEN_AUDIENCE},
        get_settings().session_secret, algorithm="HS256",
    )
    res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401 and "expired" in res.json()["detail"].lower()


def test_forged_and_unsigned_tokens_rejected(client, reporter):
    now = int(time.time())
    claims = {"sub": str(reporter["user_id"]), "iat": now, "exp": now + 3600, "iss": auth.TOKEN_ISSUER, "aud": auth.TOKEN_AUDIENCE}
    forged = jwt.encode(claims, "wrong-secret-" + "y" * 40, algorithm="HS256")
    unsigned = jwt.encode(claims, None, algorithm="none")
    for token in (forged, unsigned, reporter["token"][:-3] + "abc"):
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_for_deleted_user_rejected(client, reporter, raw_db):
    with raw_db.cursor() as cur:
        cur.execute('DELETE FROM "USER" WHERE user_id = %s', (reporter["user_id"],))
    assert client.get("/api/auth/me", headers=reporter["headers"]).status_code == 401


def test_client_supplied_user_id_cannot_impersonate(client, reporter, claimant, create_item, claim_item):
    item = create_item(reporter)
    # Claiming "as" the reporter while signed in as the claimant is refused outright.
    res = claim_item(claimant, item["item_id"], user_id=reporter["user_id"])
    assert res.status_code == 403
    # Legacy form field on item creation is likewise checked.
    res = client.post(
        "/api/items",
        data={"item_name": "x", "location": "y", "date_found": "2026-12-01", "category_id": "1",
              "phone_number": "9876543210", "room_number": "A1", "user_id": str(reporter["user_id"])},
        headers=claimant["headers"],
    )
    assert res.status_code == 403


def test_legacy_my_claims_path_is_not_an_idor(client, reporter, claimant):
    assert client.get(f"/api/claims/my/{claimant['user_id']}", headers=reporter["headers"]).status_code == 403
    assert client.get(f"/api/claims/my/{claimant['user_id']}", headers=claimant["headers"]).status_code == 200


def test_admin_endpoints_require_admin(client, reporter, admin):
    assert client.get("/api/admin/claims", headers=reporter["headers"]).status_code == 403
    assert client.get("/api/admin/claims", headers=admin["headers"]).status_code == 200
