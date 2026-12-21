"""Claim and item lifecycle: the only code that changes ITEM.status or CLAIM.claim_status.

State machine
-------------
ITEM:  FOUND --claim--> CLAIMED --cancel/expire--> FOUND
                         CLAIMED --handover confirmed--> RETURNED
       FOUND | RETURNED --owner deletes--> ARCHIVED (soft delete)
CLAIM: ACTIVE --> CANCELLED | EXPIRED | COMPLETED   (terminal; rows are never deleted)

Concurrency rules
-----------------
* Every state change locks the ITEM row first (``SELECT ... FOR UPDATE``), then touches
  CLAIM rows. One fixed lock order (ITEM -> CLAIM) means no deadlocks between claim,
  cancel, complete, archive and the expiry job.
* Status is (re)checked *while holding the lock*, so check-then-act races are gone.
* The partial unique index ``uq_claim_live_per_item`` stays as a database-level safety
  net; a violation is reported as HTTP 409 by main.py.
* All timestamps come from the database clock (``now()``, TIMESTAMPTZ, session in UTC).
"""
from __future__ import annotations

import logging
import threading
import time

from auth import CurrentUser
from config import get_settings
from db import transaction
from errors import Conflict, Forbidden, NotFound

log = logging.getLogger(__name__)


def lock_item(cur, item_id: int, *, skip_locked: bool = False) -> dict | None:
    cur.execute(
        "SELECT item_id, status, uploaded_by, image_key, image_url FROM item "
        "WHERE item_id = %s FOR UPDATE" + (" SKIP LOCKED" if skip_locked else ""),
        (item_id,),
    )
    return cur.fetchone()


def expire_if_due(cur, item_id: int) -> int | None:
    """Expire the item's ACTIVE claim if its deadline has passed. Caller holds the item lock.

    Idempotent: a second call finds no ACTIVE overdue claim and changes nothing.
    Legacy claims (created before expiry existed) have ``expires_at IS NULL`` and never
    auto-expire; see docs/database_changes.md.
    """
    cur.execute(
        """
        UPDATE claim SET claim_status = 'EXPIRED', expired_at = now()
         WHERE item_id = %s AND claim_status = 'ACTIVE'
           AND expires_at IS NOT NULL AND expires_at <= now()
        RETURNING claim_id
        """,
        (item_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cur.execute("UPDATE item SET status = 'FOUND' WHERE item_id = %s AND status = 'CLAIMED'", (item_id,))
    log.info("claim expired", extra={"claim_id": row["claim_id"], "item_id": item_id})
    return row["claim_id"]


# ---------------------------------------------------------------- claims


def create_claim(cur, user: CurrentUser, item_id: int, id_number: str, room: str, phone: str) -> dict:
    item = lock_item(cur, item_id)
    if item is None or item["status"] == "ARCHIVED":
        raise NotFound("Item not found")
    if item["status"] == "CLAIMED" and expire_if_due(cur, item_id):
        item["status"] = "FOUND"
    if item["status"] == "CLAIMED":
        raise Conflict("This item has already been claimed by someone else")
    if item["status"] != "FOUND":
        raise Conflict("This item is no longer available")
    if item["uploaded_by"] == user.user_id:
        raise Forbidden("You reported this item, so you cannot claim it")

    ttl = get_settings().claim_ttl_days
    cur.execute(
        """
        INSERT INTO claim (item_id, claimed_by, room_number, phone_number, claim_status,
                           claimed_at, expires_at, claim_date, expiry_date)
        VALUES (%s, %s, %s, %s, 'ACTIVE', now(), now() + make_interval(days => %s),
                (now() AT TIME ZONE 'UTC')::date,
                ((now() + make_interval(days => %s)) AT TIME ZONE 'UTC')::date)
        RETURNING claim_id, claimed_at, expires_at
        """,
        (item_id, user.user_id, room, phone, ttl, ttl),
    )
    claim = cur.fetchone()
    cur.execute(
        "INSERT INTO claimant_id_details (claim_id, id_number) VALUES (%s, %s)",
        (claim["claim_id"], id_number),
    )
    # Only the status changes. Reporter contact columns are never overwritten (bug #5).
    cur.execute("UPDATE item SET status = 'CLAIMED' WHERE item_id = %s", (item_id,))
    log.info("claim created", extra={"claim_id": claim["claim_id"], "item_id": item_id, "user_id": user.user_id})
    return {
        "claim_id": claim["claim_id"],
        "item_id": item_id,
        "claim_status": "ACTIVE",
        "claimed_at": claim["claimed_at"],
        "expires_at": claim["expires_at"],
    }


def _claim_for_update(cur, claim_id: int) -> dict:
    cur.execute(
        "SELECT claim_id, item_id, claimed_by, claim_status FROM claim WHERE claim_id = %s FOR UPDATE",
        (claim_id,),
    )
    return cur.fetchone()


def _claim_item_id(cur, claim_id: int) -> dict:
    cur.execute("SELECT item_id, claimed_by FROM claim WHERE claim_id = %s", (claim_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFound("Claim not found")
    return row


def cancel_claim(cur, user: CurrentUser, claim_id: int) -> dict:
    head = _claim_item_id(cur, claim_id)
    if head["claimed_by"] != user.user_id and not user.is_admin:
        raise Forbidden("You can only cancel your own claims")
    lock_item(cur, head["item_id"])  # lock order: ITEM, then CLAIM
    claim = _claim_for_update(cur, claim_id)
    if claim["claim_status"] != "ACTIVE":
        raise Conflict(f"This claim is already {claim['claim_status'].lower()}")
    cur.execute(
        "UPDATE claim SET claim_status = 'CANCELLED', cancelled_at = now() WHERE claim_id = %s",
        (claim_id,),
    )
    # Back to FOUND. The reporter's contact details were never touched, so nothing needs
    # "restoring": the public listing reads reporter_phone/reporter_room again.
    cur.execute("UPDATE item SET status = 'FOUND' WHERE item_id = %s AND status = 'CLAIMED'", (claim["item_id"],))
    log.info("claim cancelled", extra={"claim_id": claim_id, "item_id": claim["item_id"], "user_id": user.user_id})
    return {"claim_id": claim_id, "item_id": claim["item_id"], "claim_status": "CANCELLED"}


def complete_claim(cur, user: CurrentUser, claim_id: int) -> dict:
    """The reporter confirms they handed the item over to the claimant."""
    head = _claim_item_id(cur, claim_id)
    item = lock_item(cur, head["item_id"])
    if item["uploaded_by"] != user.user_id and not user.is_admin:
        raise Forbidden("Only the person who reported this item can confirm the handover")
    claim = _claim_for_update(cur, claim_id)
    if claim["claim_status"] != "ACTIVE":
        raise Conflict(f"This claim is already {claim['claim_status'].lower()}")
    cur.execute(
        "UPDATE claim SET claim_status = 'COMPLETED', completed_at = now() WHERE claim_id = %s",
        (claim_id,),
    )
    # Physical custody moves to the claimant: this is the only write to current_holder.
    cur.execute(
        "UPDATE item SET status = 'RETURNED', current_holder = %s WHERE item_id = %s",
        (claim["claimed_by"], claim["item_id"]),
    )
    log.info("claim completed", extra={"claim_id": claim_id, "item_id": claim["item_id"]})
    return {"claim_id": claim_id, "item_id": claim["item_id"], "claim_status": "COMPLETED"}


# ---------------------------------------------------------------- items


def archive_item(cur, user: CurrentUser, item_id: int) -> dict:
    """Owner "delete": soft-archive so claim history and foreign keys stay intact."""
    item = lock_item(cur, item_id)
    if item is None or item["status"] == "ARCHIVED":
        raise NotFound("Item not found")
    if item["uploaded_by"] != user.user_id and not user.is_admin:
        raise Forbidden("Only the person who reported this item can delete it")
    if item["status"] == "CLAIMED" and expire_if_due(cur, item_id):
        item["status"] = "FOUND"
    if item["status"] == "CLAIMED":
        cur.execute(
            "SELECT expires_at FROM claim WHERE item_id = %s AND claim_status = 'ACTIVE'", (item_id,)
        )
        claim = cur.fetchone()
        when = f" It expires on {claim['expires_at']:%d %b %Y}." if claim and claim["expires_at"] else ""
        raise Conflict(
            "This item has an active claim, so it can't be deleted yet. Confirm the handover "
            "from My Reports, or wait until the claimant cancels or the claim expires." + when
        )
    cur.execute(
        """
        UPDATE item SET status = 'ARCHIVED', archived_at = now(), archived_by = %s
         WHERE item_id = %s RETURNING archived_at
        """,
        (user.user_id, item_id),
    )
    archived_at = cur.fetchone()["archived_at"]
    log.info("item archived", extra={"item_id": item_id, "user_id": user.user_id})
    return {"item_id": item_id, "status": "ARCHIVED", "archived_at": archived_at}


def hard_delete_item(cur, admin: CurrentUser, item_id: int) -> dict:
    """Admin-only permanent removal (e.g. abusive content). Requires the item to be
    archived first, deletes its claim history explicitly (no hidden cascades) and returns
    the image key so the caller can delete the object *after* the commit succeeds."""
    item = lock_item(cur, item_id)
    if item is None:
        raise NotFound("Item not found")
    if item["status"] != "ARCHIVED":
        raise Conflict("Archive the item before deleting it permanently")
    cur.execute("DELETE FROM claim WHERE item_id = %s", (item_id,))  # ID details cascade
    claims_deleted = cur.rowcount
    cur.execute("DELETE FROM item WHERE item_id = %s", (item_id,))
    log.warning(
        "item permanently deleted",
        extra={"item_id": item_id, "admin_user_id": admin.user_id, "claims_deleted": claims_deleted},
    )
    return {"item_id": item_id, "claims_deleted": claims_deleted, "image_key": item["image_key"]}


# ---------------------------------------------------------------- expiry sweep


def expire_due_claims(batch_size: int = 500) -> dict:
    """Expire every overdue ACTIVE claim. Safe to run concurrently and repeatedly.

    Each item is handled in its own short transaction with ``FOR UPDATE SKIP LOCKED``:
    an item that a user request is changing right now is skipped (that request already
    runs ``expire_if_due`` under the same lock) and picked up by the next run.
    """
    with transaction() as cur:
        cur.execute(
            """
            SELECT DISTINCT item_id FROM claim
             WHERE claim_status = 'ACTIVE' AND expires_at IS NOT NULL AND expires_at <= now()
             ORDER BY item_id LIMIT %s
            """,
            (batch_size,),
        )
        item_ids = [r["item_id"] for r in cur.fetchall()]
    expired = skipped = 0
    for item_id in item_ids:
        with transaction() as cur:
            if lock_item(cur, item_id, skip_locked=True) is None:
                skipped += 1
                continue
            if expire_if_due(cur, item_id):
                expired += 1
    return {"candidates": len(item_ids), "expired": expired, "skipped_locked": skipped}


_sweep_lock = threading.Lock()
_last_sweep = 0.0


def maybe_sweep() -> None:
    """Opportunistic, throttled sweep on read paths: a backstop so listings stay correct
    even if the scheduled job has not run. Never raises into the request."""
    global _last_sweep
    interval = get_settings().expiry_sweep_interval_seconds
    if time.monotonic() - _last_sweep < interval or not _sweep_lock.acquire(blocking=False):
        return
    try:
        _last_sweep = time.monotonic()
        expire_due_claims(batch_size=100)
    except Exception:
        log.exception("opportunistic expiry sweep failed")
    finally:
        _sweep_lock.release()
