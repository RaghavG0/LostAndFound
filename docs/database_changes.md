# Database changes

Migrations live in `backend/migrations/` and are applied by `backend/migrate.py`
(table `schema_migrations`, advisory lock, one transaction per file, checksum check).

| Version | Content | Destructive? |
|---|---|---|
| `0001_baseline` | The original `schema.sql`, minus its `DROP TABLE` lines. On an existing database it is **recorded, not executed** ("baselined") | No |
| `0002_production_readiness` | Columns, constraints and indexes below | No data is deleted. See "What 0002 drops" |

`backend/schema.sql` no longer exists: it began with `DROP TABLE ... CASCADE` for every
table, so running it by mistake against production would have wiped all data. Its content
lives on as `0001_baseline.sql`.

## 0002 in detail

### ITEM
| Change | Why |
|---|---|
| `reporter_phone VARCHAR(20)`, `reporter_room VARCHAR(50)` | Immutable finder contact. Fixes the bug where cancelling a claim published the ex-claimant's contact |
| Backfill from `holder_*` **only where `current_holder = uploaded_by`** | Elsewhere the old code had overwritten the finder's details; they are unrecoverable, so the new columns stay NULL and the UI shows the finder's BITS email instead |
| `holder_phone/holder_room` kept, marked deprecated | Rollback safety: the new code still writes them at insert time but never reads them |
| `current_holder` semantics → physical custody | Changes only when the reporter confirms a handover |
| `archived_at TIMESTAMPTZ`, `archived_by INT → USER ON DELETE SET NULL` | Soft delete with audit (who and when). A bare `status='ARCHIVED'` cannot answer "when was this deleted?" and a retention purge needs the timestamp |
| `image_key TEXT` | Object-storage key (Cloudinary `public_id`), needed to delete the object |
| `chk_item_status`: `FOUND, CLAIMED, RETURNED, ARCHIVED` | `RETURNED` is new: a collected item must not reappear when a claim would otherwise "expire" |
| `chk_item_archived_at`: `(status='ARCHIVED') = (archived_at IS NOT NULL)` | Keeps status and timestamp consistent |

### CLAIM
| Change | Why |
|---|---|
| `claim_status` `ACTIVE/CANCELLED/EXPIRED/COMPLETED` (CHECK) | History instead of `DELETE` |
| `claimed_at`, `expires_at`, `cancelled_at`, `expired_at`, `completed_at` (TIMESTAMPTZ) | Timezone-safe; the old `DATE` columns depended on the DB session time zone. `claim_date`/`expiry_date` are still filled for compatibility |
| `chk_claim_expires_after_claimed` | Replaces the date-level check for the new columns |
| **Dropped** `UNIQUE(item_id)` (name looked up dynamically) → **added** partial unique index `uq_claim_live_per_item ON claim(item_id) WHERE claim_status IN ('ACTIVE','COMPLETED')` | The old constraint allowed one claim row per item *ever*. Now: any number of cancelled/expired claims, at most one live or completed |
| `fk_claim_item` now `ON DELETE RESTRICT` (was CASCADE) | Deleting an item can no longer silently erase claim history |

### CLAIMANT_ID_DETAILS
* `UNIQUE (claim_id)` (`uq_claimant_id_details_claim`) enforces the 1:1 the report describes.
  The migration first counts duplicates and **aborts with an explanation** if any exist
  instead of deleting rows.

### USER foreign keys
* `fk_item_user` (`uploaded_by`) and `fk_current_item_user` (`current_holder`): CASCADE →
  RESTRICT. Previously deleting a user cascaded into items and from there into *other
  people's* claims, while `claim.claimed_by` blocked the same delete. Now nothing cascades
  into history; `CLAIMANT_ID_DETAILS → CLAIM` keeps CASCADE because it is a weak entity.

### Indexes (each tied to a query)
| Index | Query |
|---|---|
| `idx_item_found_recent (created_at DESC, item_id DESC) WHERE status='FOUND'` | Public listing, newest first, paginated |
| `idx_claim_item (item_id)` | FK checks and claim history (the dropped UNIQUE used to provide this index) |
| `idx_claim_active_expires (expires_at) WHERE claim_status='ACTIVE'` | Expiry job / health check |
| `idx_claim_claimed_at (claimed_at DESC)` | Recent-claims feed (last 30 days) |
| kept: `idx_item_uploaded_by`, `idx_claim_claimed_by` | My Reports, My Claims |
| kept but now unused: `idx_item_status`, `idx_claim_date` | Can be dropped later; not worth a migration now |

Not added: a `pg_trgm` GIN index for `ILIKE '%term%'` search. With a few hundred rows a
sequential scan is faster than maintaining the index; revisit above roughly 10k items.

### What 0002 drops
Only constraints, never data: the old `UNIQUE(item_id)` on CLAIM (replaced by the partial
index in the same transaction), the old `chk_item_status` (replaced by a superset), and the
three foreign keys listed above (re-added with RESTRICT).

## Legacy claims (decision you may want to change)

Claims created before the migration get `expires_at = NULL`, meaning "no automatic
expiry". The old app never enforced expiry, and claims from earlier in 2026 are almost
certainly collected already; expiring them automatically would put those items back on the
public list. They stay `ACTIVE` until the claimant cancels or the reporter confirms the
handover in **My Reports**.

To opt the legacy claims into expiry instead (overdue ones are expired by the next job run):

```sql
UPDATE claim SET expires_at = expiry_date::timestamp AT TIME ZONE 'UTC'
 WHERE expires_at IS NULL AND claim_status = 'ACTIVE';
```

## Running it against production

1. **Back up first.** Paid Render Postgres plans have daily backups; also take a logical dump:
   `pg_dump "$EXTERNAL_DATABASE_URL" -Fc -f lostandfound-$(date +%F).dump`
   (Render's free Postgres has **no** backups at all, so this dump is the only copy.)
2. Preview: `cd backend && DATABASE_URL=... DB_SSLMODE=require python migrate.py --status`
   should print `would baseline existing schema as 0001_baseline` and `pending 0002_...`.
3. Apply: `python migrate.py`. It runs in one transaction; on any error nothing changes.
4. Deploy the new backend **after** the migration (the new code needs the new columns;
   the old code keeps working on the migrated schema, see rollback).

## Rollback

* **Code rollback** (most likely): redeploy the previous commit. The old code still works on
  the migrated schema because nothing it uses was removed and new rows still fill
  `holder_phone/holder_room`. Caveat: the old cancel code does `DELETE FROM claim`, which
  succeeds; the old claim code inserts without `claim_status`, which defaults to ACTIVE.
* **Schema rollback** (only if really needed): restore the dump from step 1, or run
  ```sql
  BEGIN;
  DROP INDEX uq_claim_live_per_item, idx_item_found_recent, idx_claim_item,
             idx_claim_active_expires, idx_claim_claimed_at;
  ALTER TABLE claimant_id_details DROP CONSTRAINT uq_claimant_id_details_claim;
  ALTER TABLE claim DROP CONSTRAINT chk_claim_status, DROP CONSTRAINT chk_claim_expires_after_claimed;
  ALTER TABLE item DROP CONSTRAINT chk_item_archived_at, DROP CONSTRAINT chk_item_status;
  ALTER TABLE item ADD CONSTRAINT chk_item_status CHECK (status IN ('FOUND','CLAIMED','ARCHIVED'));
  -- re-adding UNIQUE(item_id) on claim fails if an item now has more than one claim row;
  -- decide which history rows to keep first.
  DELETE FROM schema_migrations WHERE version = '0002_production_readiness';
  COMMIT;
  ```
  The added columns can stay; the old code ignores them. Items in `RETURNED` status would
  violate the old CHECK, so map them back to `CLAIMED` before re-adding it.
