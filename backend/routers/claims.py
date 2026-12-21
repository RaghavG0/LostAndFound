from fastapi import APIRouter, Depends, HTTPException, status

from auth import CurrentUser, ensure_same_user, get_current_user
from db import transaction
from schemas import ClaimRequest, ClaimResult, MyClaim, PublicClaim
from services import claims as lifecycle
from storage import get_storage

router = APIRouter(prefix="/api", tags=["claims"])


def _create(payload: ClaimRequest, user: CurrentUser) -> dict:
    ensure_same_user(payload.user_id, user)
    with transaction() as cur:
        return lifecycle.create_claim(
            cur, user, payload.item_id, payload.id_number, payload.room_number, payload.phone_number
        )


@router.post("/claims", status_code=201, response_model=ClaimResult)
def create_claim(payload: ClaimRequest, user: CurrentUser = Depends(get_current_user)):
    return _create(payload, user)


# The original route name. Kept so older clients keep working; the report documented
# the plural form, which is now the canonical one.
@router.post("/claim", status_code=201, response_model=ClaimResult, include_in_schema=False)
def create_claim_legacy(payload: ClaimRequest, user: CurrentUser = Depends(get_current_user)):
    return _create(payload, user)


@router.get("/claims", response_model=list[PublicClaim])
def recent_claims(user: CurrentUser = Depends(get_current_user)):
    """Campus-wide feed of the last 30 days. Deliberately contains no ID numbers, phone
    numbers or rooms (the original endpoint returned all three for every claimant)."""
    lifecycle.maybe_sweep()
    storage = get_storage()
    with transaction() as cur:
        cur.execute(
            """
            SELECT C.claim_id, C.item_id, I.item_name, I.image_url, U.name AS claimant_name,
                   C.claim_status, C.claim_date, C.claimed_at, C.expires_at, C.claimed_by
              FROM claim C
              JOIN item I ON I.item_id = C.item_id
              JOIN "USER" U ON U.user_id = C.claimed_by
             WHERE C.claimed_at >= now() - interval '30 days'
               AND C.claim_status <> 'CANCELLED'
               AND I.status <> 'ARCHIVED'
             ORDER BY C.claimed_at DESC
             LIMIT 200
            """
        )
        rows = cur.fetchall()
    return [
        {
            **r,
            "image_url": storage.display_url(r["image_url"]),
            "thumbnail_url": storage.thumbnail_url(r["image_url"]),
            "is_mine": r["claimed_by"] == user.user_id,
        }
        for r in rows
    ]


def _my_claims(user: CurrentUser) -> list[dict]:
    lifecycle.maybe_sweep()
    storage = get_storage()
    with transaction() as cur:
        cur.execute(
            """
            SELECT C.claim_id, C.item_id, I.item_name, I.image_url, C.claim_status, C.claim_date,
                   C.claimed_at, C.expires_at, C.phone_number, C.room_number, D.id_number,
                   R.name AS reporter_name, R.email AS reporter_email,
                   I.reporter_phone, I.reporter_room
              FROM claim C
              JOIN item I ON I.item_id = C.item_id
              JOIN "USER" R ON R.user_id = I.uploaded_by
              LEFT JOIN claimant_id_details D ON D.claim_id = C.claim_id
             WHERE C.claimed_by = %s
             ORDER BY C.claimed_at DESC
            """,
            (user.user_id,),
        )
        rows = cur.fetchall()
    out = []
    for r in rows:
        active = r["claim_status"] == "ACTIVE"
        out.append(
            {
                **r,
                "image_url": storage.display_url(r["image_url"]),
                "thumbnail_url": storage.thumbnail_url(r["image_url"]),
                "reporter_phone": r["reporter_phone"] if active else None,
                "reporter_room": r["reporter_room"] if active else None,
                "reporter_email": r["reporter_email"] if active else None,
            }
        )
    return out


@router.get("/claims/my", response_model=list[MyClaim])
def my_claims(user: CurrentUser = Depends(get_current_user)):
    return _my_claims(user)


@router.get("/claims/my/{user_id}", response_model=list[MyClaim], include_in_schema=False)
def my_claims_legacy(user_id: int, user: CurrentUser = Depends(get_current_user)):
    """Original URL shape. The path id must match the session (this was an IDOR before)."""
    if user_id != user.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only view your own claims")
    return _my_claims(user)


@router.delete("/claims/{claim_id}", response_model=ClaimResult)
def cancel_claim(claim_id: int, user: CurrentUser = Depends(get_current_user)):
    with transaction() as cur:
        return lifecycle.cancel_claim(cur, user, claim_id)


@router.post("/claims/{claim_id}/complete", response_model=ClaimResult)
def complete_claim(claim_id: int, user: CurrentUser = Depends(get_current_user)):
    with transaction() as cur:
        return lifecycle.complete_claim(cur, user, claim_id)
