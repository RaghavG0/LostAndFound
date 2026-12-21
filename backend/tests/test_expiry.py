import psycopg2

from conftest import TEST_DB_URL
from services.claims import expire_due_claims


def _age_claim(raw_db, claim_id, hours=1):
    with raw_db.cursor() as cur:
        cur.execute(
            "UPDATE claim SET claimed_at = now() - interval '8 days', expires_at = now() - make_interval(hours => %s) WHERE claim_id=%s",
            (hours, claim_id),
        )


def _state(raw_db, claim_id):
    with raw_db.cursor() as cur:
        cur.execute(
            "SELECT c.claim_status, i.status, c.expired_at IS NOT NULL FROM claim c JOIN item i USING (item_id) WHERE claim_id=%s",
            (claim_id,),
        )
        return cur.fetchone()


def test_expiry_job_releases_item_and_is_idempotent(reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    assert expire_due_claims() == {"candidates": 0, "expired": 0, "skipped_locked": 0}  # not due yet
    _age_claim(raw_db, claim["claim_id"])
    assert expire_due_claims()["expired"] == 1
    assert _state(raw_db, claim["claim_id"]) == ("EXPIRED", "FOUND", True)
    assert expire_due_claims()["expired"] == 0  # second run changes nothing


def test_expired_item_reappears_and_can_be_claimed_again(client, reporter, claimant, stranger, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    _age_claim(raw_db, claim["claim_id"])
    # Inline path: claiming re-checks expiry under the item lock, no job needed.
    res = claim_item(stranger, item["item_id"])
    assert res.status_code == 201
    assert _state(raw_db, claim["claim_id"])[0] == "EXPIRED"
    # The expired claim can no longer be cancelled by the original claimant.
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"]).status_code == 409


def test_listing_sweeps_overdue_claims(client, reporter, claimant, stranger, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    _age_claim(raw_db, claim["claim_id"])
    listing = client.get("/api/items", headers=stranger["headers"]).json()
    assert [i["item_id"] for i in listing] == [item["item_id"]]


def test_delete_of_item_with_overdue_claim_expires_it_first(client, reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    _age_claim(raw_db, claim["claim_id"])
    assert client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"]).status_code == 200
    assert _state(raw_db, claim["claim_id"])[:2] == ("EXPIRED", "ARCHIVED")


def test_legacy_claims_without_deadline_never_auto_expire(reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    with raw_db.cursor() as cur:
        cur.execute("UPDATE claim SET claimed_at = now() - interval '200 days', expires_at = NULL WHERE claim_id=%s", (claim["claim_id"],))
    assert expire_due_claims()["expired"] == 0
    assert _state(raw_db, claim["claim_id"])[:2] == ("ACTIVE", "CLAIMED")


def test_job_skips_items_locked_by_a_request(reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    _age_claim(raw_db, claim["claim_id"])
    holder = psycopg2.connect(TEST_DB_URL)
    try:
        with holder.cursor() as cur:
            cur.execute("SELECT 1 FROM item WHERE item_id=%s FOR UPDATE", (item["item_id"],))
            result = expire_due_claims()  # must not block on the held lock
        assert result == {"candidates": 1, "expired": 0, "skipped_locked": 1}
    finally:
        holder.rollback()
        holder.close()
    assert expire_due_claims()["expired"] == 1


def test_timestamps_are_timezone_aware(reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    with raw_db.cursor() as cur:
        cur.execute("SET TIME ZONE 'Asia/Kolkata'")
        cur.execute("SELECT expires_at - claimed_at, pg_typeof(expires_at)::text FROM claim WHERE claim_id=%s", (claim["claim_id"],))
        delta, typ = cur.fetchone()
    assert delta.days == 7 and typ == "timestamp with time zone"
    assert claim["expires_at"].endswith("Z") or "+00:00" in claim["expires_at"]


def test_expiry_cli_exit_code(reporter, claimant, create_item, claim_item, raw_db):
    from jobs import expire_claims

    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    _age_claim(raw_db, claim["claim_id"])
    assert expire_claims.main() == 0
    assert _state(raw_db, claim["claim_id"])[0] == "EXPIRED"
