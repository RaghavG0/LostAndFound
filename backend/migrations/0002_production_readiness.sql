-- 0002_production_readiness
--
-- Additive and non-destructive: no table, column or row is dropped or deleted.
-- Existing columns keep their values; backfills only write into NEW columns.
-- Runs inside a single transaction (migrate.py), so it applies completely or not at all.
-- Rollback SQL: docs/database_changes.md.

-- ---------------------------------------------------------------------------
-- 1. ITEM: immutable reporter contact (fixes the cancel-claim contact bug)
-- ---------------------------------------------------------------------------
ALTER TABLE item ADD COLUMN reporter_phone VARCHAR(20);
ALTER TABLE item ADD COLUMN reporter_room  VARCHAR(50);

-- holder_phone/holder_room still describe the reporter only where the item was never
-- taken over by a claimant (current_holder = uploaded_by). Everywhere else the original
-- values were overwritten by the old claim/cancel code and cannot be recovered, so the
-- new columns stay NULL and the UI falls back to the reporter's BITS email.
UPDATE item
   SET reporter_phone = holder_phone,
       reporter_room  = holder_room
 WHERE current_holder = uploaded_by;

COMMENT ON COLUMN item.reporter_phone IS 'Finder contact, set once at report time, never changed';
COMMENT ON COLUMN item.holder_phone   IS 'DEPRECATED: legacy mixed reporter/claimant contact; new code does not read it';
COMMENT ON COLUMN item.holder_room    IS 'DEPRECATED: see holder_phone';
COMMENT ON COLUMN item.current_holder IS 'Who physically has the item: the reporter until a handover is confirmed';

-- ---------------------------------------------------------------------------
-- 2. ITEM: soft delete (archive) + new RETURNED state + image key
-- ---------------------------------------------------------------------------
ALTER TABLE item ADD COLUMN archived_at TIMESTAMPTZ;
ALTER TABLE item ADD COLUMN archived_by INT;
ALTER TABLE item ADD COLUMN image_key   TEXT;

COMMENT ON COLUMN item.image_key IS 'Object-storage key (Cloudinary public_id). NULL for legacy /uploads images';

-- No code ever wrote ARCHIVED before, but if a row was set by hand, give it a timestamp
-- so the new consistency check holds.
UPDATE item SET archived_at = created_at WHERE status = 'ARCHIVED' AND archived_at IS NULL;

ALTER TABLE item DROP CONSTRAINT IF EXISTS chk_item_status;
ALTER TABLE item ADD CONSTRAINT chk_item_status
    CHECK (status IN ('FOUND', 'CLAIMED', 'RETURNED', 'ARCHIVED'));
ALTER TABLE item ADD CONSTRAINT chk_item_archived_at
    CHECK ((status = 'ARCHIVED') = (archived_at IS NOT NULL));

-- ---------------------------------------------------------------------------
-- 3. CLAIM: lifecycle status, timezone-safe timestamps, history instead of DELETE
-- ---------------------------------------------------------------------------
ALTER TABLE claim ADD COLUMN claim_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE';
ALTER TABLE claim ADD COLUMN claimed_at   TIMESTAMPTZ;
ALTER TABLE claim ADD COLUMN expires_at   TIMESTAMPTZ;
ALTER TABLE claim ADD COLUMN cancelled_at TIMESTAMPTZ;
ALTER TABLE claim ADD COLUMN expired_at   TIMESTAMPTZ;
ALTER TABLE claim ADD COLUMN completed_at TIMESTAMPTZ;

-- Existing rows: claimed_at from the old DATE column (midnight UTC).
-- expires_at is deliberately left NULL for pre-migration claims: the old app never
-- enforced expiry, and auto-expiring months-old claims would silently put long-collected
-- items back on the public list. These "legacy" claims stay ACTIVE until the claimant
-- cancels or the reporter confirms the handover. To opt them into expiry instead, run the
-- statement in docs/database_changes.md ("Legacy claims").
UPDATE claim SET claimed_at = claim_date::timestamp AT TIME ZONE 'UTC' WHERE claimed_at IS NULL;
ALTER TABLE claim ALTER COLUMN claimed_at SET DEFAULT now();
ALTER TABLE claim ALTER COLUMN claimed_at SET NOT NULL;

ALTER TABLE claim ADD CONSTRAINT chk_claim_status
    CHECK (claim_status IN ('ACTIVE', 'CANCELLED', 'EXPIRED', 'COMPLETED'));
ALTER TABLE claim ADD CONSTRAINT chk_claim_expires_after_claimed
    CHECK (expires_at IS NULL OR expires_at > claimed_at);

-- UNIQUE(item_id) allowed one claim row per item *ever*, which forced the old code to
-- DELETE cancelled claims. Replace it with "at most one live claim per item".
DO $$
DECLARE
    c text;
BEGIN
    SELECT con.conname INTO c
      FROM pg_constraint con
      JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
     WHERE con.conrelid = 'claim'::regclass
       AND con.contype = 'u'
       AND array_length(con.conkey, 1) = 1
       AND att.attname = 'item_id';
    IF c IS NOT NULL THEN
        EXECUTE format('ALTER TABLE claim DROP CONSTRAINT %I', c);
    END IF;
END $$;

CREATE UNIQUE INDEX uq_claim_live_per_item
    ON claim (item_id) WHERE claim_status IN ('ACTIVE', 'COMPLETED');

-- ---------------------------------------------------------------------------
-- 4. CLAIMANT_ID_DETAILS: enforce the documented 1:1 with CLAIM
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    dupes int;
BEGIN
    SELECT count(*) INTO dupes FROM (
        SELECT claim_id FROM claimant_id_details GROUP BY claim_id HAVING count(*) > 1
    ) d;
    IF dupes > 0 THEN
        RAISE EXCEPTION 'claimant_id_details has % claim(s) with more than one row; '
                        'resolve them manually before migrating (docs/database_changes.md)', dupes;
    END IF;
END $$;
ALTER TABLE claimant_id_details
    ADD CONSTRAINT uq_claimant_id_details_claim UNIQUE (claim_id);

-- ---------------------------------------------------------------------------
-- 5. Consistent referential actions
-- ---------------------------------------------------------------------------
-- Before: deleting a USER cascaded to their ITEMs and from there to other people's
-- CLAIMs, while CLAIM.claimed_by blocked the delete. Now nothing cascades into
-- history: users and items with history must be dealt with explicitly.
-- CLAIMANT_ID_DETAILS -> CLAIM keeps ON DELETE CASCADE (it is a weak entity of CLAIM).
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT con.conname, con.conrelid::regclass AS tbl
          FROM pg_constraint con
          JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
         WHERE con.contype = 'f'
           AND ((con.conrelid = 'item'::regclass  AND att.attname IN ('uploaded_by', 'current_holder'))
             OR (con.conrelid = 'claim'::regclass AND att.attname = 'item_id'))
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.tbl, r.conname);
    END LOOP;
END $$;

ALTER TABLE item ADD CONSTRAINT fk_item_user
    FOREIGN KEY (uploaded_by) REFERENCES "USER"(user_id) ON DELETE RESTRICT;
ALTER TABLE item ADD CONSTRAINT fk_current_item_user
    FOREIGN KEY (current_holder) REFERENCES "USER"(user_id) ON DELETE RESTRICT;
ALTER TABLE item ADD CONSTRAINT fk_item_archived_by
    FOREIGN KEY (archived_by) REFERENCES "USER"(user_id) ON DELETE SET NULL;
ALTER TABLE claim ADD CONSTRAINT fk_claim_item
    FOREIGN KEY (item_id) REFERENCES item(item_id) ON DELETE RESTRICT;

-- ---------------------------------------------------------------------------
-- 6. Indexes, each tied to a query in the code
-- ---------------------------------------------------------------------------
-- GET /api/items: WHERE status='FOUND' ORDER BY created_at DESC, item_id DESC LIMIT n
CREATE INDEX idx_item_found_recent ON item (created_at DESC, item_id DESC) WHERE status = 'FOUND';
-- FK lookups and claim history by item (the dropped UNIQUE used to provide this index)
CREATE INDEX idx_claim_item ON claim (item_id);
-- Expiry sweep: WHERE claim_status='ACTIVE' AND expires_at <= now()
CREATE INDEX idx_claim_active_expires ON claim (expires_at) WHERE claim_status = 'ACTIVE';
-- GET /api/claims: WHERE claimed_at >= now() - 30 days ORDER BY claimed_at DESC
CREATE INDEX idx_claim_claimed_at ON claim (claimed_at DESC);
-- Existing and still used: idx_item_uploaded_by (My Reports), idx_claim_claimed_by
-- (My Claims). idx_item_status and idx_claim_date are now unused by the API but kept;
-- dropping them is optional cleanup, not part of this migration.
