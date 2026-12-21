"""Move legacy local images (/uploads/<file>) to object storage.

    python -m scripts.migrate_local_images                 # dry run (default): report only
    python -m scripts.migrate_local_images --apply         # upload + update rows
    python -m scripts.migrate_local_images --apply --source-dir /path/to/uploads

For every ITEM whose image_url starts with ``/uploads/``:
  1. find the file in --source-dir (default: backend/uploads, i.e. the files committed to git);
  2. validate it with the same checks as new uploads;
  3. upload it, then verify the object is reachable over HTTPS (HTTP 200);
  4. update that one row (image_url, image_key) in its own transaction, only if the row
     still points at the same legacy path.

Local files are never deleted by this script. Rows whose file is missing are reported
and left unchanged: those images cannot be recovered and are not pretended to be migrated.
Re-running is safe: migrated rows no longer match ``/uploads/%``.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

import requests

from config import get_settings
from db import transaction
from storage import StorageError, ImageValidationError, delete_quietly, get_storage, validate_image

log = logging.getLogger("migrate_local_images")


def _verify_public(url: str) -> bool:
    if url.startswith("/"):
        return True  # local backend (development) — nothing to fetch
    try:
        return requests.head(url, timeout=10, allow_redirects=True).status_code == 200
    except requests.RequestException:
        return False


def migrate(source_dir: str, apply: bool) -> dict:
    storage = get_storage()
    if apply and storage.name == "local":
        raise SystemExit("Refusing to 'migrate' into local storage; set STORAGE_BACKEND=cloudinary")
    with transaction() as cur:
        cur.execute("SELECT item_id, image_url FROM item WHERE image_url LIKE %s ORDER BY item_id", ("/uploads/%",))
        rows = cur.fetchall()

    report = {"rows": len(rows), "migrated": 0, "missing_file": [], "invalid": [], "failed": [], "would_migrate": 0}
    for row in rows:
        name = os.path.basename(row["image_url"])  # basename() strips any path tricks
        path = os.path.join(source_dir, name)
        if not os.path.isfile(path):
            report["missing_file"].append(row["item_id"])
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        try:
            image = validate_image(data)
        except ImageValidationError:
            report["invalid"].append(row["item_id"])
            continue
        if not apply:
            report["would_migrate"] += 1
            continue
        try:
            stored = storage.upload(image)
        except StorageError:
            report["failed"].append(row["item_id"])
            continue
        if not _verify_public(stored.url):
            delete_quietly(stored.key)
            report["failed"].append(row["item_id"])
            continue
        with transaction() as cur:
            cur.execute(
                "UPDATE item SET image_url = %s, image_key = %s WHERE item_id = %s AND image_url = %s",
                (stored.url, stored.key, row["item_id"], row["image_url"]),
            )
            updated = cur.rowcount
        if updated:
            report["migrated"] += 1
        else:  # row changed meanwhile; do not leave an orphan
            delete_quietly(stored.key)
    return report


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Migrate legacy /uploads images to object storage")
    parser.add_argument("--apply", action="store_true", help="actually upload and update rows")
    parser.add_argument("--source-dir", default=get_settings().local_upload_dir)
    args = parser.parse_args(argv)
    report = migrate(args.source_dir, args.apply)
    for key, value in report.items():
        print(f"{key}: {value}")
    if report["missing_file"]:
        print("NOTE: rows listed under missing_file keep their old URL; their files no longer exist.")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
