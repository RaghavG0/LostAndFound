"""Claim lifecycle, reporter-contact bug regression, and claims privacy."""


def _public_item(client, user, item_id):
    return next((i for i in client.get("/api/items", headers=user["headers"]).json() if i["item_id"] == item_id), None)


def test_report_claim_cancel_restores_reporter_then_reclaim(client, reporter, claimant, stranger, create_item, claim_item, raw_db):
    # 1. reporting
    item = create_item(reporter)
    original = _public_item(client, stranger, item["item_id"])
    assert (original["reporter_name"], original["reporter_phone"], original["reporter_room"]) == (
        "Riya Reporter", "9876543210", "VK-101")

    # 2. claim
    res = claim_item(claimant, item["item_id"])
    assert res.status_code == 201
    claim = res.json()
    assert claim["claim_status"] == "ACTIVE" and claim["expires_at"]
    assert _public_item(client, stranger, item["item_id"]) is None  # no longer listed

    # 3. cancellation
    res = client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"])
    assert res.status_code == 200 and res.json()["claim_status"] == "CANCELLED"

    # 4. reporter info is the reporter's, not the ex-claimant's (the original bug)
    again = _public_item(client, stranger, item["item_id"])
    assert (again["reporter_name"], again["reporter_phone"], again["reporter_room"]) == (
        "Riya Reporter", "9876543210", "VK-101")
    assert "9000000002" not in str(again) and "BM-202" not in str(again)
    with raw_db.cursor() as cur:
        cur.execute("SELECT current_holder, holder_phone, holder_room FROM item WHERE item_id=%s", (item["item_id"],))
        assert cur.fetchone() == (reporter["user_id"], "9876543210", "VK-101")

    # 5. subsequent claim by someone else succeeds; history has both claims
    res = claim_item(stranger, item["item_id"], phone_number="9111111111")
    assert res.status_code == 201
    with raw_db.cursor() as cur:
        cur.execute("SELECT claim_status FROM claim WHERE item_id=%s ORDER BY claim_id", (item["item_id"],))
        assert [r[0] for r in cur.fetchall()] == ["CANCELLED", "ACTIVE"]


def test_cannot_claim_claimed_item(reporter, claimant, stranger, create_item, claim_item):
    item = create_item(reporter)
    assert claim_item(claimant, item["item_id"]).status_code == 201
    res = claim_item(stranger, item["item_id"])
    assert res.status_code == 409 and "already been claimed" in res.json()["detail"]


def test_cannot_claim_own_or_missing_item(reporter, create_item, claim_item):
    item = create_item(reporter)
    assert claim_item(reporter, item["item_id"]).status_code == 403
    assert claim_item(reporter, 99999).status_code == 404


def test_claim_validation(reporter, claimant, create_item, claim_item):
    item = create_item(reporter)
    assert claim_item(claimant, item["item_id"], phone_number="abc").status_code == 422
    assert claim_item(claimant, item["item_id"], id_number="").status_code == 422


def test_legacy_singular_route_still_works(client, reporter, claimant, create_item):
    from conftest import CLAIM_BODY

    item = create_item(reporter)
    res = client.post("/api/claim", json={"item_id": item["item_id"], **CLAIM_BODY}, headers=claimant["headers"])
    assert res.status_code == 201


def test_only_claimant_can_cancel_and_only_once(client, reporter, claimant, stranger, create_item, claim_item):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=stranger["headers"]).status_code == 403
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=reporter["headers"]).status_code == 403
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"]).status_code == 200
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"]).status_code == 409
    assert client.delete("/api/claims/777", headers=claimant["headers"]).status_code == 404


def test_reporter_confirms_handover(client, reporter, claimant, stranger, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    assert client.post(f"/api/claims/{claim['claim_id']}/complete", headers=claimant["headers"]).status_code == 403
    assert client.post(f"/api/claims/{claim['claim_id']}/complete", headers=stranger["headers"]).status_code == 403
    res = client.post(f"/api/claims/{claim['claim_id']}/complete", headers=reporter["headers"])
    assert res.status_code == 200 and res.json()["claim_status"] == "COMPLETED"
    with raw_db.cursor() as cur:
        cur.execute("SELECT status, current_holder FROM item WHERE item_id=%s", (item["item_id"],))
        assert cur.fetchone() == ("RETURNED", claimant["user_id"])
    # completed claims cannot be cancelled, returned items cannot be claimed
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"]).status_code == 409
    assert claim_item(stranger, item["item_id"]).status_code == 409


def test_public_claims_feed_hides_sensitive_fields(client, reporter, claimant, stranger, create_item, claim_item):
    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    feed = client.get("/api/claims", headers=stranger["headers"]).json()
    assert len(feed) == 1
    entry = feed[0]
    assert entry["claimant_name"] == "Chetan Claimant" and entry["claim_status"] == "ACTIVE"
    for forbidden in ("id_number", "phone_number", "room_number"):
        assert forbidden not in entry
    assert "2023A7PS0002H" not in str(feed) and "9000000002" not in str(feed) and "BM-202" not in str(feed)
    assert entry["is_mine"] is False
    assert client.get("/api/claims", headers=claimant["headers"]).json()[0]["is_mine"] is True


def test_claimant_sees_own_details_and_pickup_contact(client, reporter, claimant, stranger, create_item, claim_item):
    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    mine = client.get("/api/claims/my", headers=claimant["headers"]).json()
    assert mine[0]["id_number"] == "2023A7PS0002H"
    assert (mine[0]["reporter_phone"], mine[0]["reporter_room"]) == ("9876543210", "VK-101")
    assert client.get("/api/claims/my", headers=stranger["headers"]).json() == []


def test_reporter_sees_claimant_contact_with_masked_id(client, reporter, claimant, stranger, create_item, claim_item):
    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    mine = client.get("/api/items/mine", headers=reporter["headers"]).json()
    c = mine[0]["claim"]
    assert c["claimant_name"] == "Chetan Claimant" and c["claimant_phone"] == "9000000002"
    assert c["claimant_id_number_masked"].endswith("002H") and "2023A7PS0002H" not in str(mine)
    assert client.get("/api/items/mine", headers=stranger["headers"]).json() == []


def test_admin_sees_full_claim_details(client, reporter, claimant, admin, create_item, claim_item):
    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    rows = client.get("/api/admin/claims", headers=admin["headers"]).json()
    assert rows[0]["id_number"] == "2023A7PS0002H"


def test_unique_violation_is_a_clean_409(client, reporter, claimant, stranger, create_item, claim_item, raw_db, monkeypatch):
    """Even if the row lock were bypassed, the partial unique index yields 409, not 500."""
    from services import claims as lifecycle

    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    with raw_db.cursor() as cur:  # simulate a stale read: item looks FOUND again
        cur.execute("UPDATE item SET status='FOUND' WHERE item_id=%s", (item["item_id"],))
    res = claim_item(stranger, item["item_id"])
    assert res.status_code == 409 and res.json()["detail"] == "This item was just claimed by someone else"
    with raw_db.cursor() as cur:
        cur.execute("SELECT count(*) FROM claim WHERE item_id=%s", (item["item_id"],))
        assert cur.fetchone()[0] == 1
