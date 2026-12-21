"""Delete Cloudinary objects that no ITEM row references (orphans).

Orphans can appear when the API process dies between uploading an image and committing
the row, or when an object delete after a hard delete fails.

    python -m scripts.cleanup_orphan_images              # dry run: list orphans
    python -m scripts.cleanup_orphan_images --apply      # delete them

Only objects under CLOUDINARY_FOLDER and older than --min-age-hours (default 24) are
considered, so an upload that is in flight right now is never touched.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from config import get_settings
from db import transaction
from storage import delete_quietly, get_storage


def list_objects(prefix: str):
    import cloudinary.api

    cursor = None
    while True:
        page = cloudinary.api.resources(
            type="upload", resource_type="image", prefix=prefix, max_results=500, next_cursor=cursor
        )
        yield from page.get("resources", [])
        cursor = page.get("next_cursor")
        if not cursor:
            return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--min-age-hours", type=int, default=24)
    args = parser.parse_args(argv)

    if get_storage().name != "cloudinary":
        print("STORAGE_BACKEND is not cloudinary; nothing to do")
        return 0
    with transaction() as cur:
        cur.execute("SELECT image_key FROM item WHERE image_key IS NOT NULL")
        referenced = {r["image_key"] for r in cur.fetchall()}

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.min_age_hours)
    orphans = []
    for res in list_objects(get_settings().cloudinary_folder + "/"):
        created = datetime.fromisoformat(res["created_at"].replace("Z", "+00:00"))
        if res["public_id"] not in referenced and created < cutoff:
            orphans.append(res["public_id"])

    print(f"referenced={len(referenced)} orphans={len(orphans)}")
    for key in orphans:
        print(("deleting " if args.apply else "orphan ") + key)
        if args.apply:
            delete_quietly(key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
