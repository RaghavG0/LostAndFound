"""Authentication and authorization.

Flow
----
1. The browser obtains a Google ID token (Google Identity Services) and posts it once to
   ``POST /api/auth/google``.
2. ``verify_google_id_token`` checks signature, issuer, audience (our client ID), expiry
   and ``email_verified``. Missing ``GOOGLE_CLIENT_ID`` fails *closed* (the original code
   silently skipped the audience check in that case).
3. The API issues its own short-lived session token (HS256 JWT signed with
   ``SESSION_SECRET``), returned in the JSON body.
4. Every protected request sends ``Authorization: Bearer <token>``. ``get_current_user``
   verifies it and loads the user from the database. Handlers take the user id **only**
   from this dependency, never from the request body or path.

Why a bearer token and not a cookie: the frontend (vercel.app) and API (onrender.com)
are different sites, so a session cookie would be a third-party cookie that Safari and
Chrome increasingly block. A bearer header has no CSRF exposure either.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from config import get_settings
from db import transaction

log = logging.getLogger(__name__)

TOKEN_ISSUER = "lost-and-found-api"
TOKEN_AUDIENCE = "lost-and-found-web"
_GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
_google_request = google_requests.Request()


class AuthConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    name: str
    subject: str


@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    email: str
    name: str
    is_admin: bool


def verify_google_id_token(token: str) -> GoogleIdentity | None:
    """Return the verified identity, or None if the token is invalid."""
    client_id = get_settings().google_client_id
    if not client_id:
        raise AuthConfigError("GOOGLE_CLIENT_ID is not configured")
    try:
        info = google_id_token.verify_oauth2_token(
            token, _google_request, client_id, clock_skew_in_seconds=10
        )
    except ValueError as exc:  # bad signature, wrong audience, expired, malformed
        log.info("google token rejected", extra={"reason": type(exc).__name__})
        return None
    if info.get("iss") not in _GOOGLE_ISSUERS:
        return None
    if not info.get("email") or info.get("email_verified") is not True:
        return None
    return GoogleIdentity(
        email=info["email"].strip().lower(),
        name=(info.get("name") or info["email"].split("@")[0])[:100],
        subject=info.get("sub", ""),
    )


def email_allowed(email: str) -> bool:
    domain = get_settings().allowed_email_domain
    return email.rsplit("@", 1)[-1] == domain


def is_admin_email(email: str) -> bool:
    return email.lower() in get_settings().admin_emails


def create_session_token(user_id: int, email: str) -> tuple[str, int]:
    s = get_settings()
    now = int(time.time())
    expires_at = now + s.session_ttl_hours * 3600
    claims = {
        "sub": str(user_id),
        "email": email,
        "iat": now,
        "nbf": now,
        "exp": expires_at,
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, s.session_secret, algorithm="HS256"), expires_at


def decode_session_token(token: str) -> dict:
    return jwt.decode(
        token,
        get_settings().session_secret,
        algorithms=["HS256"],  # pinned: never accept "none" or asymmetric confusion
        audience=TOKEN_AUDIENCE,
        issuer=TOKEN_ISSUER,
        options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        leeway=10,
    )


_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Not signed in")
    try:
        claims = decode_session_token(credentials.credentials)
        user_id = int(claims["sub"])
    except jwt.ExpiredSignatureError:
        raise _unauthorized("Session expired, please sign in again")
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise _unauthorized("Invalid session token")

    with transaction() as cur:
        cur.execute('SELECT user_id, email, name FROM "USER" WHERE user_id = %s', (user_id,))
        row = cur.fetchone()
    if row is None:
        raise _unauthorized("Account no longer exists")
    return CurrentUser(
        user_id=row["user_id"],
        email=row["email"],
        name=row["name"],
        is_admin=is_admin_email(row["email"]),
    )


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user


def ensure_same_user(claimed_user_id: int | None, user: CurrentUser) -> None:
    """Legacy clients still send ``user_id``. It is never used for identity; if it is
    present and disagrees with the session, the request is rejected outright."""
    if claimed_user_id is not None and claimed_user_id != user.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "user_id does not match the signed-in user")
