# Testing

The original repository had no tests. Everything below was added on this branch.

## How to run

Backend (needs a PostgreSQL server; the test database is dropped and recreated, and the
suite refuses to run unless the database name contains `test`):

```bash
cd backend
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://postgres@localhost:5432/lostandfound_test
python -m pytest
```

Frontend:

```bash
cd bits-lost-found
npm ci
npm run typecheck && npm test
NEXT_PUBLIC_API_BASE=http://localhost:8000 NEXT_PUBLIC_GOOGLE_CLIENT_ID=x npm run build
```

CI (`.github/workflows/ci.yml`) runs both on every push with a `postgres:16` service.

## Results (local run, 2026-12-21, PostgreSQL 16.15, Python 3.13, Node 22)

| Suite | Result |
|---|---|
| Backend `pytest` | **84 passed, 0 failed** (≈4 s) |
| Frontend `vitest` | **21 passed, 0 failed** |
| `tsc --noEmit` | 0 errors |
| `next build` | success, 7 routes prerendered |
| ESLint on every file added/changed in this branch | 0 problems |
| ESLint on the whole project | 4 errors + 3 warnings, all in **pre-existing, unchanged** template files (`components/ui/sidebar.tsx`, `command.tsx`, `textarea.tsx`, `tailwind.config.ts`, `postcss.config.mjs`, `hooks/use-toast.ts`) |

The concurrency tests were run 5 extra times in a row with no failure. As a control, the
`FOR UPDATE` was temporarily removed: the same test then produced a unique-index violation
(the race is real), and with the lock restored it produced none.

## What is covered

### Backend (`backend/tests/`)
| File | Tests | Covers |
|---|---|---|
| `test_auth.py` | 24 | Google login (audience passed, domain allow-list incl. look-alike domain, `email_verified`, invalid token, fail-closed without client ID), user upsert, `/me`; **all 12 protected endpoints return 401 without a token**; expired, forged, `alg=none` and tampered tokens; token of a deleted user; client-supplied `user_id` impersonation (403); legacy `/claims/my/{id}` IDOR (403); admin-only routes |
| `test_items.py` | 17 | Create with session identity; image stored as key/URL, not bytes; type decided by content (PHP-as-JPG, GIF rejected); 413 size limit; uploaded object removed when the DB insert fails; field validation; filters, ordering, pagination, `%` escaping; categories; **delete: owner OK, other user 403, unauthenticated 401, nonexistent 404, twice 404, active claim 409 then OK after cancel**; archived item not claimable and claim history kept; returned item archivable; admin hard delete (requires archive, removes image and claim history); FK RESTRICT blocks raw cascading delete |
| `test_claims.py` | 12 | **report → claim → cancel → reporter contact restored → second claim**; claim conflicts (409), own item (403), missing item (404), validation (422); legacy `/api/claim` route; only claimant cancels, only once; handover confirmation (reporter only, item `RETURNED`, custody moves); public feed hides ID/phone/room; claimant sees own ID + pickup contact; reporter sees masked ID; admin sees full ID; unique-index safety net returns 409 |
| `test_expiry.py` | 8 | Job expires overdue claims and is idempotent; inline expiry on a new claim; listing sweep; delete of an item with an overdue claim; legacy claims (NULL deadline) never auto-expire; job skips rows locked by a request (`SKIP LOCKED`) and never blocks; TIMESTAMPTZ / 7-day delta in another session time zone; CLI exit code |
| `test_concurrency.py` | 3 | Live uvicorn server + 8 simultaneous claims → exactly one 201 and seven 409 from the lock path, one claim row, one ID row; 4 simultaneous cancels → one 200; delete racing a claim → never an archived item with an active claim |
| `test_migrations.py` | 5 | Copy of the **original schema** (`f3dc17a`) with legacy rows incl. the corrupted cancel case → baselined, upgraded, no data lost, correct backfill, constraints/indexes/RESTRICT present, idempotent re-run; partial unique index and checks behave; a failing migration rolls back completely; edited applied migration detected; legacy image migration dry run (found / missing / corrupt / path-trick rows) |
| `test_platform.py` | 14 | CORS preflight for production and localhost origins, unknown origin refused, `*` rejected by config, trailing slash normalised; production config guards; health and readiness; DB outage → 503 with request id; token redaction in logs; masking / phone helpers; image validation incl. decompression-bomb cap; local storage path traversal; Cloudinary delivery URLs; Cloudinary upload/delete calls (stubbed SDK) |
| `test_contract.py` | 1 | Every `request()` path + method in `src/lib/api.ts` exists on the backend |

### Frontend (`bits-lost-found/src/__tests__/`)
| File | Tests | Covers |
|---|---|---|
| `ItemCard.test.tsx` | 7 | Ownership visibility (Delete only for the reporter, Claim only for others); legacy contact fallback; delete confirmation text, loading state, disabled while pending, repeated clicks ignored, item removed on success; "Keep listing" does nothing; server 409 message shown and card kept; claim 409 → message + list refresh, no `user_id` sent |
| `api.test.ts` | 9 | Bearer header and JSON body; frontend URLs/methods; backend `detail` surfaced; FastAPI 422 arrays readable; network failure message; 401 clears the session; friendly 5xx; expired stored session; image URL resolution |
| `pages.test.tsx` | 5 | Redirect without session; loading → empty state; error state with retry; My Reports disables delete while a claim is active and shows the masked ID; empty state |

## Not run / not verifiable here
* **Cloudinary upload/delete against the real service**: no credentials in this environment
  (and its API host is not reachable from it). The SDK calls are tested with a stub;
  `scripts/migrate_local_images.py --apply` and `cleanup_orphan_images.py` were not run.
* **Real Google sign-in**: Google's verifier is replaced by a stub in tests; the token
  library itself (`google-auth`) is unchanged from the original code.
* **Production Vercel/Render/Postgres**: no access; nothing was deployed or migrated.
  See `docs/deployment.md`.
* **Browser end-to-end tests** (Playwright against a running stack) were not written; the
  UI is covered by component tests plus a manual `curl` smoke run of the API (health,
  preflight, 401, create with image, image served, delete, second delete 404).
* GitHub Actions: the workflow is added; its first run happens on push (result reported
  separately, not assumed here).
