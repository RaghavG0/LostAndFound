"""Explicit, protected administrator endpoints. Admins are configured with the
ADMIN_EMAILS environment variable; there is no way to become admin through the API."""
from fastapi import APIRouter, Depends

from auth import CurrentUser, require_admin
from db import transaction
from schemas import AdminClaim
from services import claims as lifecycle
from storage import delete_quietly

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/claims", response_model=list[AdminClaim])
def all_claims(admin: CurrentUser = Depends(require_admin), limit: int = 500):
    with transaction() as cur:
        cur.execute(
            """
            SELECT C.claim_id, C.item_id, I.item_name, I.status AS item_status,
                   U.name AS claimant_name, U.email AS claimant_email, D.id_number,
                   C.phone_number, C.room_number, C.claim_status, C.claimed_at, C.expires_at
              FROM claim C
              JOIN item I ON I.item_id = C.item_id
              JOIN "USER" U ON U.user_id = C.claimed_by
              LEFT JOIN claimant_id_details D ON D.claim_id = C.claim_id
             ORDER BY C.claimed_at DESC
             LIMIT %s
            """,
            (min(max(limit, 1), 2000),),
        )
        return cur.fetchall()


@router.delete("/items/{item_id}")
def hard_delete_item(item_id: int, admin: CurrentUser = Depends(require_admin)):
    with transaction() as cur:
        result = lifecycle.hard_delete_item(cur, admin, item_id)
    # The object is deleted only after the DB commit succeeded. If this fails the object
    # is an orphan, which scripts/cleanup_orphan_images.py removes later.
    image_deleted = delete_quietly(result.pop("image_key"))
    return {**result, "image_deleted": image_deleted, "status": "deleted"}


@router.post("/expire-claims")
def run_expiry(admin: CurrentUser = Depends(require_admin)):
    return lifecycle.expire_due_claims()
