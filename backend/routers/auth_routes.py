from fastapi import APIRouter, Depends, HTTPException, status

from auth import (
    AuthConfigError,
    CurrentUser,
    create_session_token,
    email_allowed,
    get_current_user,
    is_admin_email,
    verify_google_id_token,
)
from config import get_settings
from db import transaction
from schemas import AuthOut, GoogleLoginRequest, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/google", response_model=AuthOut)
def google_login(payload: GoogleLoginRequest):
    try:
        identity = verify_google_id_token(payload.id_token)
    except AuthConfigError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in is not configured on the server")
    if identity is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Google sign-in could not be verified")
    if not email_allowed(identity.email):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"Please sign in with your @{get_settings().allowed_email_domain} account"
        )

    with transaction() as cur:
        # Upsert is race-free for a double-clicked login; login_timestamp tracks last login.
        cur.execute(
            """
            INSERT INTO "USER" (name, email, bits_id) VALUES (%s, %s, %s)
            ON CONFLICT (email) DO UPDATE SET login_timestamp = CURRENT_TIMESTAMP
            RETURNING user_id, name, email
            """,
            (identity.name, identity.email, identity.email.split("@")[0][:20]),
        )
        row = cur.fetchone()

    token, expires_at = create_session_token(row["user_id"], row["email"])
    user = UserOut(
        user_id=row["user_id"], email=row["email"], name=row["name"], is_admin=is_admin_email(row["email"])
    )
    return AuthOut(access_token=token, expires_at=expires_at, user=user, user_id=user.user_id, email=user.email)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser = Depends(get_current_user)):
    return UserOut(user_id=user.user_id, email=user.email, name=user.name, is_admin=user.is_admin)
