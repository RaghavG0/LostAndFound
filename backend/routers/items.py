import logging
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.concurrency import run_in_threadpool

from auth import CurrentUser, ensure_same_user, get_current_user
from config import get_settings
from db import transaction
from errors import BadRequest
from schemas import ArchiveResult, CategoryOut, ItemOut, MyItemOut, clean_phone, mask_id_number
from services import claims as lifecycle
from storage import (
    delete_quietly,
    get_storage,
    read_upload_limited,
    validate_image,
)

router = APIRouter(prefix="/api", tags=["items"])
log = logging.getLogger(__name__)

_ITEM_COLUMNS = """
    I.item_id, I.item_name, I.description, I.location_found, I.date_found, I.image_url,
    I.status, I.created_at, I.uploaded_by, I.reporter_phone, I.reporter_room, I.archived_at,
    C.category_id, C.category_name, U.name AS reporter_name, U.email AS reporter_email
"""


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _item_out(row: dict, user: CurrentUser) -> dict:
    storage = get_storage()
    contact_unknown = row["reporter_phone"] is None and row["reporter_room"] is None
    return {
        **row,
        "image_url": storage.display_url(row["image_url"]),
        "thumbnail_url": storage.thumbnail_url(row["image_url"]),
        "reporter_email": row["reporter_email"] if contact_unknown else None,
        "is_owner": row["uploaded_by"] == user.user_id,
    }


@router.get("/categories", response_model=list[CategoryOut])
def list_categories():
    with transaction() as cur:
        cur.execute("SELECT category_id, category_name FROM category ORDER BY category_id")
        return cur.fetchall()


@router.get("/items", response_model=list[ItemOut])
def list_items(
    user: CurrentUser = Depends(get_current_user),
    category: str | None = Query(None, max_length=50),
    category_id: int | None = Query(None, gt=0),
    days: int | None = Query(None, ge=1, le=365),
    location: str | None = Query(None, max_length=100),
    search: str | None = Query(None, max_length=100),
    limit: int = Query(60, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10_000),
):
    """Public found-item listing (FOUND only: never CLAIMED, RETURNED or ARCHIVED)."""
    lifecycle.maybe_sweep()
    sql = f"""
        SELECT {_ITEM_COLUMNS}
          FROM item I
          JOIN category C ON C.category_id = I.category_id
          JOIN "USER" U ON U.user_id = I.uploaded_by
         WHERE I.status = 'FOUND'
    """
    params: list = []
    if category:
        sql += " AND C.category_name = %s"
        params.append(category)
    if category_id:
        sql += " AND I.category_id = %s"
        params.append(category_id)
    if days:
        sql += " AND I.date_found >= CURRENT_DATE - %s"
        params.append(days)
    if location:
        sql += " AND I.location_found ILIKE %s"
        params.append(_like(location))
    if search:
        sql += " AND (I.item_name ILIKE %s OR I.description ILIKE %s)"
        params += [_like(search), _like(search)]
    sql += " ORDER BY I.created_at DESC, I.item_id DESC LIMIT %s OFFSET %s"
    params += [limit, offset]
    with transaction() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [_item_out(r, user) for r in rows]


@router.get("/items/mine", response_model=list[MyItemOut])
def my_items(
    user: CurrentUser = Depends(get_current_user),
    include_archived: bool = False,
):
    """Items the signed-in user reported, with the live claim (if any) for handover."""
    lifecycle.maybe_sweep()
    with transaction() as cur:
        cur.execute(
            f"""
            SELECT {_ITEM_COLUMNS},
                   CL.claim_id, CL.claim_status, CL.claimed_at, CL.expires_at,
                   CL.phone_number AS claimant_phone, CL.room_number AS claimant_room,
                   CU.name AS claimant_name, CU.email AS claimant_email, D.id_number
              FROM item I
              JOIN category C ON C.category_id = I.category_id
              JOIN "USER" U ON U.user_id = I.uploaded_by
              LEFT JOIN claim CL ON CL.item_id = I.item_id AND CL.claim_status IN ('ACTIVE', 'COMPLETED')
              LEFT JOIN "USER" CU ON CU.user_id = CL.claimed_by
              LEFT JOIN claimant_id_details D ON D.claim_id = CL.claim_id
             WHERE I.uploaded_by = %s AND (I.status <> 'ARCHIVED' OR %s)
             ORDER BY I.created_at DESC, I.item_id DESC
            """,
            (user.user_id, include_archived),
        )
        rows = cur.fetchall()
    out = []
    for r in rows:
        item = _item_out(r, user)
        item["claim"] = (
            {
                "claim_id": r["claim_id"],
                "claim_status": r["claim_status"],
                "claimant_name": r["claimant_name"],
                "claimant_email": r["claimant_email"],
                "claimant_phone": r["claimant_phone"],
                "claimant_room": r["claimant_room"],
                "claimant_id_number_masked": mask_id_number(r["id_number"]),
                "claimed_at": r["claimed_at"],
                "expires_at": r["expires_at"],
            }
            if r["claim_id"]
            else None
        )
        out.append(item)
    return out


def _required_text(value: str, field: str, max_len: int) -> str:
    value = (value or "").strip()
    if not value:
        raise BadRequest(f"{field} is required")
    if len(value) > max_len:
        raise BadRequest(f"{field} must be at most {max_len} characters")
    return value


@router.post("/items", status_code=201, response_model=ItemOut)
async def create_item(
    user: CurrentUser = Depends(get_current_user),
    item_name: str = Form(...),
    description: str = Form(""),
    location: str = Form(...),
    date_found: date = Form(...),
    category_id: int = Form(...),
    phone_number: str = Form(...),
    room_number: str = Form(...),
    image: UploadFile | None = File(None),
    user_id: int | None = Form(None),  # legacy, never trusted
):
    ensure_same_user(user_id, user)
    item_name = _required_text(item_name, "Item name", 100)
    location = _required_text(location, "Location", 100)
    room_number = _required_text(room_number, "Room number", 20)
    description = (description or "").strip()[:2000] or None
    try:
        phone_number = clean_phone(phone_number)
    except ValueError as exc:
        raise BadRequest(str(exc))
    if date_found > date.today() + timedelta(days=1):
        raise BadRequest("Date found cannot be in the future")

    stored = None
    if image is not None and image.filename:
        # ImageValidationError -> 400/413 via the handler in main.py
        data = await read_upload_limited(image, get_settings().max_upload_bytes)
        validated = await run_in_threadpool(validate_image, data)
        # Upload first so no DB row ever points at a missing object ...
        stored = await run_in_threadpool(get_storage().upload, validated)

    def _insert() -> dict:
        with transaction() as cur:
            cur.execute("SELECT 1 FROM category WHERE category_id = %s", (category_id,))
            if cur.fetchone() is None:
                raise BadRequest("Unknown category")
            cur.execute(
                """
                INSERT INTO item (item_name, description, location_found, date_found,
                                  image_url, image_key, uploaded_by, current_holder,
                                  reporter_phone, reporter_room, holder_phone, holder_room, category_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING item_id
                """,
                (
                    item_name, description, location, date_found,
                    stored.url if stored else None, stored.key if stored else None,
                    user.user_id, user.user_id,
                    phone_number, room_number,
                    # holder_* kept in sync for one release so a rollback to the old code
                    # still shows correct contact details; new code never reads them.
                    phone_number, room_number,
                    category_id,
                ),
            )
            item_id = cur.fetchone()["item_id"]
            cur.execute(
                f"""SELECT {_ITEM_COLUMNS} FROM item I
                      JOIN category C ON C.category_id = I.category_id
                      JOIN "USER" U ON U.user_id = I.uploaded_by
                     WHERE I.item_id = %s""",
                (item_id,),
            )
            return cur.fetchone()

    try:
        row = await run_in_threadpool(_insert)
    except BaseException:
        # ... and if the DB insert fails, remove the object we just uploaded.
        if stored is not None:
            await run_in_threadpool(delete_quietly, stored.key)
        raise
    log.info("item created", extra={"item_id": row["item_id"], "user_id": user.user_id, "has_image": bool(stored)})
    return _item_out(row, user)


@router.delete("/items/{item_id}", response_model=ArchiveResult)
def delete_item(item_id: int, user: CurrentUser = Depends(get_current_user)):
    """Owner-only delete. Soft-archives the listing; see docs/architecture.md."""
    with transaction() as cur:
        return lifecycle.archive_item(cur, user, item_id)
