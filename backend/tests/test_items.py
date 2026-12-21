import io
import os

from PIL import Image

from conftest import UPLOAD_DIR


def png_bytes(size=(32, 24)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def ids(res):
    return [i["item_id"] for i in res.json()]


# ------------------------------------------------------------------ create + list


def test_create_item_uses_session_identity(client, reporter, claimant, create_item, raw_db):
    item = create_item(reporter)
    assert item["is_owner"] is True
    assert item["reporter_name"] == "Riya Reporter"
    assert item["reporter_phone"] == "9876543210" and item["reporter_room"] == "VK-101"
    with raw_db.cursor() as cur:
        cur.execute("SELECT uploaded_by, current_holder, status FROM item WHERE item_id = %s", (item["item_id"],))
        assert cur.fetchone() == (reporter["user_id"], reporter["user_id"], "FOUND")
    listing = client.get("/api/items", headers=claimant["headers"]).json()
    assert listing[0]["is_owner"] is False


def test_create_item_with_image_stores_key_not_bytes(client, reporter, create_item, raw_db):
    item = create_item(reporter, files={"image": ("photo.png", png_bytes(), "image/png")})
    assert item["image_url"].startswith("/uploads/") and item["image_url"].endswith(".png")
    with raw_db.cursor() as cur:
        cur.execute("SELECT image_key, image_url FROM item WHERE item_id = %s", (item["item_id"],))
        key, url = cur.fetchone()
    assert url == f"/uploads/{key}"
    assert os.path.isfile(os.path.join(UPLOAD_DIR, key))


def test_image_type_is_decided_by_content_not_header(client, reporter):
    from conftest import ITEM_FORM

    fake = ("evil.jpg", b"<?php echo 'not an image'; ?>", "image/jpeg")
    res = client.post("/api/items", data=ITEM_FORM, files={"image": fake}, headers=reporter["headers"])
    assert res.status_code == 400 and "valid" in res.json()["detail"]
    gif = io.BytesIO()
    Image.new("RGB", (4, 4)).save(gif, format="GIF")
    res = client.post("/api/items", data=ITEM_FORM, files={"image": ("a.png", gif.getvalue(), "image/png")}, headers=reporter["headers"])
    assert res.status_code == 400


def test_image_size_limit(client, reporter):
    from conftest import ITEM_FORM

    big = os.urandom(210 * 1024)  # limit is 200 KB in tests
    res = client.post("/api/items", data=ITEM_FORM, files={"image": ("big.jpg", big, "image/jpeg")}, headers=reporter["headers"])
    assert res.status_code == 413


def test_uploaded_object_removed_when_db_insert_fails(client, reporter):
    from conftest import ITEM_FORM

    before = set(os.listdir(UPLOAD_DIR))
    res = client.post(
        "/api/items",
        data={**ITEM_FORM, "category_id": "999"},
        files={"image": ("p.png", png_bytes(), "image/png")},
        headers=reporter["headers"],
    )
    assert res.status_code == 400 and res.json()["detail"] == "Unknown category"
    assert set(os.listdir(UPLOAD_DIR)) == before


def test_item_validation(client, reporter):
    from conftest import ITEM_FORM

    for bad in ({"phone_number": "call me"}, {"item_name": "   "}, {"date_found": "2099-01-01"}, {"room_number": "x" * 30}):
        res = client.post("/api/items", data={**ITEM_FORM, **bad}, headers=reporter["headers"])
        assert res.status_code == 400, bad


def test_listing_filters_order_and_wildcard_escaping(client, reporter, create_item):
    a = create_item(reporter, item_name="Red umbrella", category_id="6")
    b = create_item(reporter, item_name="100% cotton scarf", category_id="3")
    h = reporter["headers"]
    assert ids(client.get("/api/items", headers=h)) == [b["item_id"], a["item_id"]]  # newest first
    assert ids(client.get("/api/items", params={"search": "umbrella"}, headers=h)) == [a["item_id"]]
    assert ids(client.get("/api/items", params={"search": "%"}, headers=h)) == [b["item_id"]]
    assert ids(client.get("/api/items", params={"category": "Wearables"}, headers=h)) == [b["item_id"]]
    assert ids(client.get("/api/items", params={"limit": 1, "offset": 1}, headers=h)) == [a["item_id"]]


def test_categories_endpoint(client):
    cats = client.get("/api/categories").json()
    assert [c["category_name"] for c in cats][:2] == ["Electronics", "ID Cards"]


# ------------------------------------------------------------------ delete (archive)


def test_owner_deletes_own_item(client, reporter, claimant, create_item, raw_db):
    item = create_item(reporter)
    res = client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"])
    assert res.status_code == 200 and res.json()["status"] == "ARCHIVED"
    assert item["item_id"] not in ids(client.get("/api/items", headers=claimant["headers"]))
    assert item["item_id"] not in ids(client.get("/api/items/mine", headers=reporter["headers"]))
    archived = client.get("/api/items/mine", params={"include_archived": True}, headers=reporter["headers"]).json()
    assert archived[0]["status"] == "ARCHIVED" and archived[0]["archived_at"]
    with raw_db.cursor() as cur:  # soft delete: row still exists
        cur.execute("SELECT status, archived_by FROM item WHERE item_id = %s", (item["item_id"],))
        assert cur.fetchone() == ("ARCHIVED", reporter["user_id"])


def test_other_user_cannot_delete(client, reporter, stranger, create_item):
    item = create_item(reporter)
    res = client.delete(f"/api/items/{item['item_id']}", headers=stranger["headers"])
    assert res.status_code == 403
    assert item["item_id"] in ids(client.get("/api/items", headers=stranger["headers"]))


def test_unauthenticated_cannot_delete(client, reporter, create_item):
    item = create_item(reporter)
    assert client.delete(f"/api/items/{item['item_id']}").status_code == 401


def test_delete_nonexistent_and_twice(client, reporter, create_item):
    assert client.delete("/api/items/424242", headers=reporter["headers"]).status_code == 404
    item = create_item(reporter)
    assert client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"]).status_code == 200
    assert client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"]).status_code == 404


def test_delete_blocked_while_claim_active_then_allowed(client, reporter, claimant, create_item, claim_item):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    res = client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"])
    assert res.status_code == 409 and "active claim" in res.json()["detail"]
    assert client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"]).status_code == 200
    assert client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"]).status_code == 200


def test_archived_item_cannot_be_claimed_and_history_is_kept(client, reporter, claimant, stranger, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"])
    client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"])
    assert claim_item(stranger, item["item_id"]).status_code == 404
    with raw_db.cursor() as cur:
        cur.execute(
            "SELECT c.claim_status, d.id_number FROM claim c JOIN claimant_id_details d USING (claim_id) WHERE c.item_id = %s",
            (item["item_id"],),
        )
        assert cur.fetchall() == [("CANCELLED", "2023A7PS0002H")]
    # The claimant's own history still shows the cancelled claim
    mine = client.get("/api/claims/my", headers=claimant["headers"]).json()
    assert [(c["claim_id"], c["claim_status"]) for c in mine] == [(claim["claim_id"], "CANCELLED")]


def test_returned_item_can_be_archived(client, reporter, claimant, create_item, claim_item):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    assert client.post(f"/api/claims/{claim['claim_id']}/complete", headers=reporter["headers"]).status_code == 200
    assert client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"]).status_code == 200


def test_admin_hard_delete_requires_archive_and_removes_image(client, reporter, claimant, admin, create_item, claim_item, raw_db):
    item = create_item(reporter, files={"image": ("p.png", png_bytes(), "image/png")})
    key = item["image_url"].rsplit("/", 1)[-1]
    claim = claim_item(claimant, item["item_id"]).json()
    client.delete(f"/api/claims/{claim['claim_id']}", headers=claimant["headers"])
    assert client.delete(f"/api/admin/items/{item['item_id']}", headers=reporter["headers"]).status_code == 403
    assert client.delete(f"/api/admin/items/{item['item_id']}", headers=admin["headers"]).status_code == 409
    client.delete(f"/api/items/{item['item_id']}", headers=reporter["headers"])
    res = client.delete(f"/api/admin/items/{item['item_id']}", headers=admin["headers"])
    assert res.status_code == 200 and res.json()["claims_deleted"] == 1 and res.json()["image_deleted"]
    assert not os.path.exists(os.path.join(UPLOAD_DIR, key))
    with raw_db.cursor() as cur:
        cur.execute("SELECT count(*) FROM claimant_id_details")
        assert cur.fetchone()[0] == 0


def test_item_with_claim_history_cannot_be_deleted_by_cascade(raw_db, reporter, claimant, create_item, claim_item):
    """FK is now RESTRICT: a raw DELETE cannot silently erase claim history."""
    import psycopg2
    import pytest

    item = create_item(reporter)
    claim_item(claimant, item["item_id"])
    with pytest.raises(psycopg2.errors.ForeignKeyViolation):
        with raw_db.cursor() as cur:
            cur.execute("DELETE FROM item WHERE item_id = %s", (item["item_id"],))
