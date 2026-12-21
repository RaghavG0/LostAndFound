"""Real concurrency: a live uvicorn server, parallel HTTP requests, real row locks."""
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn

from conftest import CLAIM_BODY


@pytest.fixture(scope="module")
def server():
    import main

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)


def _fire(base, requests_):
    barrier = threading.Barrier(len(requests_))

    def go(req):
        method, path, headers, body = req
        with httpx.Client(base_url=base, timeout=30) as c:
            barrier.wait()  # release all requests at the same instant
            return c.request(method, path, headers=headers, json=body)

    with ThreadPoolExecutor(max_workers=len(requests_)) as pool:
        return list(pool.map(go, requests_))


def test_competing_claims_only_one_wins(server, users, reporter, create_item, raw_db):
    item = create_item(reporter)
    contenders = [users.create(f"f2023c{i:03d}") for i in range(8)]
    responses = _fire(
        server,
        [("POST", "/api/claims", u["headers"], {"item_id": item["item_id"], **CLAIM_BODY}) for u in contenders],
    )
    codes = sorted(r.status_code for r in responses)
    assert codes == [201] + [409] * 7, [r.text for r in responses]
    # Every loser was turned away by the row lock + status re-check, not by the unique
    # index safety net (that path has a different message, see test_claims.py).
    assert {r.json()["detail"] for r in responses if r.status_code == 409} == {
        "This item has already been claimed by someone else"}
    with raw_db.cursor() as cur:
        cur.execute("SELECT count(*), count(*) FILTER (WHERE claim_status='ACTIVE') FROM claim WHERE item_id=%s", (item["item_id"],))
        assert cur.fetchone() == (1, 1)
        cur.execute("SELECT count(*) FROM claimant_id_details")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT status FROM item WHERE item_id=%s", (item["item_id"],))
        assert cur.fetchone()[0] == "CLAIMED"


def test_double_click_cancel_is_applied_once(server, reporter, claimant, create_item, claim_item, raw_db):
    item = create_item(reporter)
    claim = claim_item(claimant, item["item_id"]).json()
    responses = _fire(server, [("DELETE", f"/api/claims/{claim['claim_id']}", claimant["headers"], None)] * 4)
    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    with raw_db.cursor() as cur:
        cur.execute("SELECT claim_status FROM claim WHERE claim_id=%s", (claim["claim_id"],))
        assert cur.fetchone()[0] == "CANCELLED"


def test_claim_racing_owner_delete(server, reporter, claimant, create_item, raw_db):
    """Delete and claim at the same instant: either order is fine, but the end state must
    be consistent (never an ARCHIVED item with an ACTIVE claim)."""
    for _ in range(5):
        item = create_item(reporter)
        _fire(
            server,
            [
                ("DELETE", f"/api/items/{item['item_id']}", reporter["headers"], None),
                ("POST", "/api/claims", claimant["headers"], {"item_id": item["item_id"], **CLAIM_BODY}),
            ],
        )
        with raw_db.cursor() as cur:
            cur.execute(
                "SELECT i.status, count(c.*) FILTER (WHERE c.claim_status='ACTIVE') FROM item i "
                "LEFT JOIN claim c USING (item_id) WHERE i.item_id=%s GROUP BY i.status",
                (item["item_id"],),
            )
            status, active = cur.fetchone()
        assert (status, active) in {("ARCHIVED", 0), ("CLAIMED", 1)}
