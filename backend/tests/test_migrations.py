"""Migrate a copy of the *original* production schema (commit f3dc17a) with legacy data,
including rows corrupted by the old cancel bug, and check nothing is lost."""
from pathlib import Path

import psycopg2
import pytest

import migrate
from conftest import TEST_DB_URL, recreate_database

LEGACY_SCHEMA = (Path(__file__).parent / "fixtures" / "legacy_schema_f3dc17a.sql").read_text()
LEGACY_URL = TEST_DB_URL.rsplit("/", 1)[0] + "/lostandfound_legacy_test"


def _legacy_db(extra_sql: str = "") -> None:
    recreate_database("lostandfound_legacy_test")
    conn = psycopg2.connect(LEGACY_URL)
    with conn, conn.cursor() as cur:
        cur.execute(LEGACY_SCHEMA)
        cur.execute(
            """
            INSERT INTO "USER" (name, email, bits_id) VALUES
              ('Finder', 'f1@hyderabad.bits-pilani.ac.in', 'f1'),
              ('Claimer', 'f2@hyderabad.bits-pilani.ac.in', 'f2');
            -- 1: untouched FOUND item
            INSERT INTO ITEM (item_name, location_found, date_found, image_url, uploaded_by, current_holder, holder_phone, holder_room, category_id)
              VALUES ('Bottle', 'Library', '2026-02-01', '/uploads/a.jpg', 1, 1, '111', 'R-1', 1);
            -- 2: currently claimed (old code overwrote holder_* with the claimant's details)
            INSERT INTO ITEM (item_name, location_found, date_found, status, uploaded_by, current_holder, holder_phone, holder_room, category_id)
              VALUES ('Watch', 'Gym', '2026-02-02', 'CLAIMED', 1, 2, '222', 'R-2', 3);
            INSERT INTO CLAIM (item_id, claimed_by, claim_date, expiry_date, room_number, phone_number)
              VALUES (2, 2, '2026-02-03', '2026-02-10', 'R-2', '222');
            INSERT INTO CLAIMANT_ID_DETAILS (claim_id, id_number) VALUES (1, 'ID-2');
            -- 3: FOUND again after a cancelled claim: shows the ex-claimant's contact (the bug)
            INSERT INTO ITEM (item_name, location_found, date_found, uploaded_by, current_holder, holder_phone, holder_room, category_id)
              VALUES ('Keys', 'Mess', '2026-02-04', 1, 2, '222', 'R-2', 6);
            """
        )
        cur.execute(extra_sql or "SELECT 1")
    conn.close()


def _rows(sql, params=()):
    conn = psycopg2.connect(LEGACY_URL)
    with conn, conn.cursor() as cur:
        cur.execute(sql, params)
        out = cur.fetchall()
    conn.close()
    return out


def test_legacy_database_is_baselined_and_upgraded_without_data_loss():
    _legacy_db()
    applied = migrate.run({"dsn": LEGACY_URL})
    assert applied == ["0002_production_readiness"]
    assert _rows("SELECT version, baselined FROM schema_migrations ORDER BY version") == [
        ("0001_baseline", True), ("0002_production_readiness", False)]

    # all rows preserved, old columns untouched
    assert _rows("SELECT item_id, status, holder_phone, holder_room, current_holder FROM item ORDER BY item_id") == [
        (1, "FOUND", "111", "R-1", 1), (2, "CLAIMED", "222", "R-2", 2), (3, "FOUND", "222", "R-2", 2)]
    # reporter contact backfilled only where it is trustworthy
    assert _rows("SELECT item_id, reporter_phone, reporter_room FROM item ORDER BY item_id") == [
        (1, "111", "R-1"), (2, None, None), (3, None, None)]
    # legacy claim: ACTIVE, claimed_at from the old date, no automatic expiry
    assert _rows("SELECT claim_status, claimed_at::date::text, expires_at FROM claim") == [("ACTIVE", "2026-02-03", None)]
    assert _rows("SELECT id_number FROM claimant_id_details") == [("ID-2",)]

    # new constraints exist and work
    names = {r[0] for r in _rows("SELECT conname FROM pg_constraint WHERE conrelid IN ('item'::regclass,'claim'::regclass,'claimant_id_details'::regclass)")}
    assert {"chk_claim_status", "chk_item_archived_at", "uq_claimant_id_details_claim", "fk_claim_item"} <= names
    assert "claim_item_id_key" not in names
    indexes = {r[0] for r in _rows("SELECT indexname FROM pg_indexes WHERE tablename IN ('item','claim')")}
    assert {"uq_claim_live_per_item", "idx_item_found_recent", "idx_claim_active_expires", "idx_claim_item"} <= indexes
    fk = _rows("SELECT confdeltype FROM pg_constraint WHERE conname IN ('fk_item_user','fk_claim_item')")
    assert {r[0] for r in fk} == {"r"}  # RESTRICT

    # idempotent
    assert migrate.run({"dsn": LEGACY_URL}) == []


def test_history_now_allowed_but_only_one_live_claim():
    _legacy_db()
    migrate.run({"dsn": LEGACY_URL})
    conn = psycopg2.connect(LEGACY_URL)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("UPDATE claim SET claim_status='CANCELLED' WHERE claim_id=1")
        cur.execute("INSERT INTO claim (item_id, claimed_by, room_number, phone_number) VALUES (2, 2, 'R', '1')")
        with pytest.raises(psycopg2.errors.UniqueViolation):
            cur.execute("INSERT INTO claim (item_id, claimed_by, room_number, phone_number) VALUES (2, 2, 'R', '1')")
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute("UPDATE claim SET claim_status='LOST' WHERE claim_id=1")
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute("UPDATE item SET status='ARCHIVED' WHERE item_id=1")  # needs archived_at
    conn.close()


def test_failed_migration_rolls_back_completely():
    # Two ID rows for one claim violate the new 1:1 rule: migration must refuse and change nothing.
    _legacy_db("INSERT INTO CLAIMANT_ID_DETAILS (claim_id, id_number) VALUES (1, 'DUP')")
    with pytest.raises(psycopg2.errors.RaiseException):
        migrate.run({"dsn": LEGACY_URL})
    cols = {r[0] for r in _rows("SELECT column_name FROM information_schema.columns WHERE table_name='item'")}
    assert "reporter_phone" not in cols
    assert _rows("SELECT version FROM schema_migrations") == [("0001_baseline",)]
    assert _rows("SELECT count(*) FROM claimant_id_details") == [(2,)]


def test_modified_applied_migration_is_detected(tmp_path):
    _legacy_db()
    migrate.run({"dsn": LEGACY_URL})
    for f in migrate.MIGRATIONS_DIR.glob("*.sql"):
        (tmp_path / f.name).write_text(f.read_text())
    (tmp_path / "0002_production_readiness.sql").write_text("-- edited\nSELECT 1;")
    with pytest.raises(migrate.MigrationError):
        migrate.run({"dsn": LEGACY_URL}, directory=tmp_path)


def test_local_image_migration_dry_run_reports_missing_files(reporter, create_item, raw_db, tmp_path, monkeypatch):
    """The 8 committed legacy images are found; a row whose file is gone is reported,
    never 'migrated'. Dry run changes nothing. (--apply needs Cloudinary credentials.)"""

    from PIL import Image

    from scripts import migrate_local_images as mli

    Image.new("RGB", (5, 5)).save(tmp_path / "present.jpg", format="JPEG")
    (tmp_path / "corrupt.jpg").write_bytes(b"not an image")
    item = create_item(reporter)
    with raw_db.cursor() as cur:
        for name in ("present.jpg", "corrupt.jpg", "gone.jpg", "../../etc/passwd"):
            cur.execute(
                "INSERT INTO item (item_name, location_found, date_found, image_url, uploaded_by, current_holder, category_id) "
                "VALUES ('x', 'y', '2026-01-01', %s, %s, %s, 1)",
                (f"/uploads/{name}", reporter["user_id"], reporter["user_id"]),
            )
    report = mli.migrate(str(tmp_path), apply=False)
    assert report["rows"] == 4 and report["would_migrate"] == 1
    assert len(report["missing_file"]) == 2 and len(report["invalid"]) == 1 and report["migrated"] == 0
    with raw_db.cursor() as cur:
        cur.execute("SELECT count(*) FROM item WHERE image_url LIKE '/uploads/%%'")
        assert cur.fetchone()[0] == 4
    with __import__("pytest").raises(SystemExit):
        mli.migrate(str(tmp_path), apply=True)  # refuses to "migrate" into local storage
