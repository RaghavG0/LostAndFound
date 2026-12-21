# Upgrade changelog — `feature/production-readiness-and-item-management`

Base: `main` @ `f3dc17a`. Nothing was merged into `main` or deployed.

## Security
* **Authentication after login.** The API now issues a signed, 12-hour session token after
  verifying the Google ID token; every endpoint except health/categories/login requires
  it and derives the user from it. Client-supplied `user_id` is ignored for identity and
  rejected (403) if it disagrees. Fixes impersonation and the `/api/claims/my/{user_id}` IDOR.
* Google verification fails closed when `GOOGLE_CLIENT_ID` is missing (it previously
  skipped the audience check), checks `email_verified`, and matches the email domain exactly.
* Authorization on every user-specific action: only the claimant cancels, only the
  reporter deletes or confirms handover, admins via explicit `ADMIN_EMAILS`.
* Claims privacy: the campus-wide feed no longer returns ID numbers, phones or rooms;
  claimants see their own details; reporters see claimant contact and the last 4 ID
  characters; full IDs only for the claimant and admins. Response models enforce this.
* CORS: explicit env-configured allow-list, no wildcard, no credentials, preflight tested.
* Uploads validated by content (Pillow), size-capped, server-generated names.
* No tokens, ID numbers or phone numbers in logs.
* Removed the unused `vault` npm package (an unrelated password-manager CLI with an install
  script that pulled a 2012 GitHub tarball) and unused `recharts`.

## Features
* **Delete your own found-item listing** (soft archive) from the item card or the new
  **My Reports** page, with confirmation, loading state and clear errors. Blocked while a
  claim is active.
* **My Reports** page: your items, their status, who claimed them (contact + masked ID),
  **Confirm handover** button.
* Claim history kept (cancel no longer deletes rows); claim statuses shown everywhere.
* Real claim expiry (cron job + inline + throttled sweep).
* Admin endpoints: full claims export, permanent delete of archived items, manual expiry run.
* Images on Cloudinary with CDN thumbnails; legacy-image migration and orphan cleanup scripts.

## Bug fixes
* Check-then-act race in claiming → `SELECT … FOR UPDATE`, status re-checked under the lock,
  409 instead of 500.
* Cancelling a claim published the ex-claimant's phone/room (and name) as the reporter's.
* Expiry date stored but never enforced.
* Reporter could claim their own item.
* "All Claims (Last 30 Days)" showed all history; now really 30 days.
* `<Toaster/>` was never mounted, so **no toast (including every error message) was ever
  visible** in the original app.
* Frontend discarded the server's error messages.
* Dead `isClaimed` branch removed; categories fetched from the API instead of a hard-coded copy.
* Listing had no `ORDER BY`; now newest first with pagination (`limit`/`offset`, "Load more").
* `%`/`_` in search text acted as wildcards.
* Hydration-unsafe `localStorage` reads during render; `my-claims` effect depended on an
  object recreated every render.
* Leftover debug `fetch()` to `127.0.0.1:7242` in `next.config.ts`.
* `schema.sql` started with `DROP TABLE`s → replaced by versioned, non-destructive migrations.

## Database
See `docs/database_changes.md`: reporter contact columns, archive columns, `RETURNED`
status, claim status + TIMESTAMPTZ lifecycle columns, partial unique index for one live
claim per item, `UNIQUE(claim_id)` on ID details, RESTRICT instead of CASCADE into history,
four query-driven indexes.

## Operations
* Pooled DB connections with timeouts; 503 (not 500) when the DB is unavailable.
* JSON logs with request ids; `/api/health` and `/api/health/ready`.
* Startup refuses unsafe production config.
* CI workflow (backend tests on Postgres 16, frontend typecheck/tests/build).

## API compatibility
| Old | New |
|---|---|
| `POST /api/claim` | `POST /api/claims` (old path still served) |
| `GET /api/claims/my/{user_id}` | `GET /api/claims/my` (old path served, must match session) |
| `DELETE /api/claims/{id}` hard delete | same path, now sets `CANCELLED` |
| `POST /api/auth/google` → `{user_id, email}` | adds `access_token`, `expires_at`, `user` (old keys kept) |
| `GET /api/items` public | requires sign-in; adds `status`, `thumbnail_url`, `is_owner`, `category_id`, `created_at` |
| `GET /api/claims` with ID numbers | redacted fields + `claim_status`, `is_mine` |
| — | `GET /api/categories`, `GET /api/items/mine`, `DELETE /api/items/{id}`, `POST /api/claims/{id}/complete`, `GET /api/auth/me`, `/api/admin/*`, `/api/health`, `/api/health/ready` |

Breaking for old clients: every data endpoint now needs the bearer token, so the old
frontend cannot be used against the new backend (deploy both).

## Proposed, not implemented
Rate limiting on login/claim (e.g. slowapi), Sentry, HttpOnly cookie sessions on a shared
custom domain, encryption of stored ID numbers and a retention policy for them, authenticated
(signed) delivery for ID-card photos, retention purge of archived items, pg_trgm search
index once the table is large, removal of ~40 unused shadcn components, Playwright e2e tests.
