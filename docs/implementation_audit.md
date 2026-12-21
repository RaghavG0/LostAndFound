# Implementation audit (before the upgrade)

This audit was written **before any code was changed**, against commit `f3dc17a`
("fixed vercel errors", 2026-03-01) on `main`. It compares three sources:

1. The repository itself (the ground truth).
2. The *Lost & Found — Interview Defense Handbook* (HTML), which also quotes the
   original project report and the "Feature Upgrade Guide".
3. The original project report, as quoted in the handbook. The standalone report
   file was not available to this audit, so report claims below are the ones the
   handbook quotes verbatim.

Everything marked **Confirmed** was verified by reading the code (file and line
references are to `f3dc17a`).

---

## 1. Current architecture

```mermaid
flowchart LR
    B[Browser<br/>Next.js 16 client components] -- "fetch() JSON / multipart<br/>no auth header" --> API[FastAPI on Render<br/>backend/main.py]
    B -- "Google Identity Services<br/>ID token (once, at login)" --> G[(Google)]
    API -- "verify ID token (login only)" --> G
    API -- "psycopg2.connect() per request" --> PG[(PostgreSQL on Render)]
    API -- "open(...,'wb')" --> FS[[Render container disk<br/>backend/uploads/ — ephemeral]]
    B -- "GET {API}/uploads/<file>" --> API
```

| Tier | Tech | Where | Notes |
|---|---|---|---|
| Frontend | Next.js 16.1.6, React 19, Tailwind 4, shadcn/ui | `bits-lost-found/` → Vercel | Every page is a `"use client"` component; no server components or API routes |
| Backend | FastAPI 0.128, psycopg2, google-auth | `backend/` → Render web service | Single 431-line `main.py`, no routers, no tests |
| Database | PostgreSQL | Render managed Postgres | Schema in `backend/schema.sql`, applied by hand |
| Images | Local disk | `backend/uploads/` on the Render instance | Served by `StaticFiles` mount |

Repository layout (excluding 47 shadcn `components/ui/*` files):

```
backend/   main.py auth.py db.py schema.sql requirements.txt uploads/(8 committed images)
bits-lost-found/
  src/app/        page.tsx (login) items/ add-item/ claims/ my-claims/ layout.tsx
  src/components/ Navbar ItemCard Filters GoogleLoginButton ui/*
  src/lib/        api.ts auth.ts utils.ts
  next.config.ts package.json ...
```

Git: one branch (`main`), 24 commits, remote `origin = github.com/RaghavG0/LostAndFound`.
No uncommitted changes in the fresh clone. No `.env`, credentials or keys were
found anywhere in the history (`git log -p --all` scanned for connection strings and
OAuth secrets).

## 2. Existing features

* Google sign-in restricted to `@hyderabad.bits-pilani.ac.in`, user row created on first login.
* Report a found item (name, description, category, date, location, reporter phone/room, optional JPG/PNG).
* Browse found items with search / category / "last N days" / location filters.
* Claim an item (ID number, room, phone). Item becomes `CLAIMED` and leaves the list.
* "My Claims" page with a **Remove** button (hard-deletes the claim, item returns to `FOUND`).
* "All Claims" page listing every claim with claimant ID number and phone.

Not present: deleting/archiving a reported item, a "my reported items" view, any
handover/collection confirmation, admin role, tests, migrations, logging, health check.

## 3. Existing API endpoints

| Method | Path | Auth | Body / params | Notes |
|---|---|---|---|---|
| POST | `/api/auth/google` | Google ID token in body | `{id_token}` | Returns `{user_id, email}`. **Only** place identity is verified |
| POST | `/api/items` | none | multipart incl. `user_id` | Trusts client `user_id` |
| GET | `/api/items` | none | `category, days, location, search` | Exposes reporter phone/room to anyone; no `ORDER BY`, no pagination |
| POST | `/api/claim` (singular) | none | JSON incl. `user_id` | Check-then-act race |
| GET | `/api/claims` | none | – | Returns every claimant's ID number + phone |
| GET | `/api/claims/my/{user_id}` | none | path `user_id` | IDOR: anyone can read anyone's claims |
| DELETE | `/api/claims/{claim_id}` | none | – | Anyone can cancel anyone's claim |
| GET | `/uploads/*` | none | – | Static files from local disk |

## 4. Existing database schema (`backend/schema.sql`)

```mermaid
erDiagram
    USER ||--o{ ITEM : "uploaded_by (ON DELETE CASCADE)"
    USER ||--o{ ITEM : "current_holder (ON DELETE CASCADE)"
    CATEGORY ||--o{ ITEM : category_id
    ITEM ||--o| CLAIM : "item_id UNIQUE (ON DELETE CASCADE)"
    USER ||--o{ CLAIM : "claimed_by (NO ACTION)"
    CLAIM ||--o{ CLAIMANT_ID_DETAILS : "claim_id (ON DELETE CASCADE, not unique)"
```

* `ITEM.status` CHECK in (`FOUND`,`CLAIMED`,`ARCHIVED`); `ARCHIVED` is never used by any code.
* `ITEM.holder_phone / holder_room / current_holder` — one set of columns used for
  two meanings (reporter contact vs. claimant contact).
* `CLAIM.item_id UNIQUE` — at most one claim row per item **ever**, so history cannot be kept.
* `CLAIM.claim_date DATE`, `expiry_date DATE DEFAULT CURRENT_DATE + 7` — dates depend on the
  DB session time zone; nothing reads `expiry_date`.
* `CLAIMANT_ID_DETAILS.claim_id` not unique — the report's 1:1 is not enforced.
* Indexes: `idx_item_status`, `idx_item_uploaded_by`, `idx_claim_claimed_by`, `idx_claim_date`.
* **`schema.sql` starts with `DROP TABLE ... CASCADE` for every table.** Running it against
  production wipes all data. There is no migration mechanism at all.

## 5. Current deployment configuration

| Item | Found in repo | Notes |
|---|---|---|
| Vercel project config | none (`vercel.json` absent) | Root directory must be `bits-lost-found` in the Vercel dashboard |
| Frontend env | `NEXT_PUBLIC_API_BASE`, `NEXT_PUBLIC_GOOGLE_CLIENT_ID` | Both public by design; no secrets in `NEXT_PUBLIC_*` |
| `next.config.ts` | `allowedDevOrigins` with link-local IPs; **a leftover debug `fetch()` to `http://127.0.0.1:7242/ingest/...`** that runs on every config load (build and dev) | Harmless in prod (fails silently) but is debugging residue |
| Render config | none (`render.yaml`, `Procfile`, `.python-version` absent) | Start/build commands live only in the dashboard |
| Backend env | `DATABASE_URL`, `GOOGLE_CLIENT_ID` | If `GOOGLE_CLIENT_ID` is unset, `verify_oauth2_token(..., None)` **skips the audience check** |
| DB connection | `psycopg2.connect(DATABASE_URL)` per request, closed in `finally` | No SSL setting, no timeout, no pool; DB outage surfaces as 500 |
| `requirements.txt` | duplicated unpinned + pinned list, `python-multipart==0.0.9` | 0.0.9 has published DoS advisories |
| Health check | none | Render cannot distinguish "up" from "DB down" |

Production domain from the code: `https://lost-and-found-bits.vercel.app`.
No access to the Vercel or Render dashboards was available, so **no production setting
could be verified** — see `docs/deployment.md`.

## 6. Confirmed bugs and missing features

| # | Finding | Severity | Evidence |
|---|---|---|---|
| 1 | No authentication after login: every endpoint trusts a client-supplied `user_id` (body, form or path) → impersonation and IDOR | Critical | `main.py` `add_item(user_id: int = Form)`, `ClaimRequest.user_id`, `get_my_claims(user_id)`, `remove_claim` has no owner check |
| 2 | Anyone can cancel anyone's claim | High | `remove_claim` |
| 3 | `GET /api/claims` returns every claimant's ID number, phone and room to anyone | High | `get_all_claims` |
| 4 | Check-then-act race in `claim_item` (plain `SELECT status`, then insert/update); loser gets an unhandled `IntegrityError` → 500 | High | `claim_item` |
| 5 | Cancelling a claim publishes the ex-claimant's phone/room as the "reporter" contact, and the listing shows the ex-claimant's **name** too (it joins `current_holder`) | Medium | `claim_item` overwrites holder_*; `remove_claim` writes the claim's values back; `get_items` joins `U.user_id = I.current_holder` |
| 6 | Claim expiry is stored but never enforced; a forgotten claim hides an item forever | Medium | no reader of `expiry_date` |
| 7 | Cancelling hard-deletes the claim (no history) | Medium | `DELETE FROM CLAIM` |
| 8 | Reporters cannot delete/archive their own listing | Feature gap | no endpoint |
| 9 | CORS allow-list defined but `allow_origins=["*"]` used with `allow_credentials=True`; the list also contains a trailing-slash origin that can never match | Medium | `main.py` lines 23–37 |
| 10 | Images on Render's ephemeral disk; anything uploaded after a deploy is lost on the next deploy/restart. The 8 files in `backend/uploads/` exist only because they were committed to git | Medium (ops) | `UPLOAD_DIR`, git tree |
| 11 | Image validation trusts the client `Content-Type`; extension taken from the client filename; no size limit | Medium | `add_item` |
| 12 | Reporter can claim their own item | Low | no check |
| 13 | "All Claims (Last 30 Days)" heading but the query has no date filter | Low | `claims/page.tsx`, `get_all_claims` |
| 14 | `isClaimed` branch in `ItemCard` is dead code (`status` never returned, and list is FOUND-only) | Hygiene | `ItemCard.tsx` |
| 15 | Categories hard-coded in the frontend (`CATEGORIES`) duplicating the DB table | Hygiene | `lib/api.ts` |
| 16 | Frontend discards backend error messages (`throw new Error("Failed to claim item")`) | Low | `lib/api.ts` |
| 17 | "Remove" on My Claims has no confirmation and no loading/disabled state | Low | `my-claims/page.tsx` |
| 18 | `getStoredUser()` called during render in client pages → hydration mismatch risk; `user` object recreated each render and used as an effect dependency (`my-claims`) → refetch loop risk | Low | `my-claims/page.tsx`, `Navbar.tsx` |
| 19 | `get_items` has no `ORDER BY`; result order is undefined | Low | `get_items` |
| 20 | Inconsistent FK actions: deleting a USER cascades to ITEM and on to CLAIM, while `CLAIM.claimed_by` blocks it | Design | `schema.sql` |
| 21 | `CLAIMANT_ID_DETAILS` 1:1 not enforced | Design | `schema.sql` |
| 22 | `schema.sql` is destructive (DROP TABLE) and there are no versioned migrations | Ops risk | `schema.sql` |
| 23 | Only `print()` logging, and the auth module prints every verified email | Low | `auth.py` |
| 24 | `GOOGLE_CLIENT_ID` unset ⇒ audience not checked (fails open) | Medium | `auth.py` |
| 25 | `next.config.ts` debug `fetch()` to a localhost ingest endpoint | Hygiene | `next.config.ts` |
| 26 | `recharts`, `vault` and ~40 shadcn components unused | Hygiene | `package.json` |

## 7. Discrepancies between documentation and repository

| Documentation says | Repository does |
|---|---|
| Report API table: `POST /api/claims` | Route is `POST /api/claim` |
| Report: "CORS allows requests only from specific frontend domains" | `allow_origins=["*"]` |
| Report: Google login as ongoing access control | Identity checked once; afterwards `user_id` is client-supplied |
| Report: "claims automatically expire after 7 days" | Expiry is stored, never enforced (report's own Limitations admits this) |
| Report: CLAIM ↔ CLAIMANT_ID_DETAILS is 1:1 | No `UNIQUE(claim_id)` |
| UI heading "All Claims (Last 30 Days)" | Unfiltered history |
| Handbook "Feature Upgrade Guide" phases 1–5 (FOR UPDATE, `claim_status`, `models.py`, pg_trgm, pool) | **None implemented** — handbook says so itself |
| Handbook proposes "lazy expiry" only | User brief asks for a real scheduled mechanism; both are combined below |

## 8. Implementation plan (in order)

1. **Foundation**: split `main.py` into routers/services while keeping `uvicorn main:app`
   working; `config.py` (env), `db.py` (pooled connections + transaction helper),
   structured logging, `/api/health`.
2. **Migrations**: tiny versioned SQL runner (`migrate.py`, `schema_migrations` table,
   advisory lock). `0001_baseline.sql` = original schema without DROPs (auto-baselined when
   tables already exist). `0002_production_readiness.sql` adds columns/constraints/indexes,
   backfills non-destructively, never drops data.
3. **Auth**: keep Google ID-token verification (fail closed on missing client ID, check
   `email_verified`), then issue a short-lived HS256 session JWT; `Authorization: Bearer`
   on every request; `get_current_user` dependency; ownership checks everywhere.
4. **Reporter vs claimant separation**: new immutable `reporter_phone/reporter_room`,
   `current_holder` only changes on confirmed handover, claimant contact only in CLAIM.
5. **Claim lifecycle**: `claim_status` (`ACTIVE/CANCELLED/EXPIRED/COMPLETED`), partial unique
   index (one live claim per item), `SELECT … FOR UPDATE` with a fixed lock order
   (ITEM → CLAIM), 409 on conflicts, soft cancel, handover confirmation by the reporter.
6. **Expiry**: timezone-safe `expires_at TIMESTAMPTZ`; idempotent `expire_due_claims()` run
   by a Render Cron Job, plus an inline check whenever an item row is locked (so correctness
   never depends on the job having run).
7. **Item deletion**: owner-only `DELETE /api/items/{id}` → soft archive (`ARCHIVED`,
   `deleted_at`, `deleted_by`); blocked with 409 while a live claim exists. Separate
   admin-only hard delete for archived items.
8. **Claims privacy**: redacted public claims feed; claimant sees own full details; reporter
   sees claimant contact + masked ID for handover; admin view explicit (`ADMIN_EMAILS`).
9. **CORS**: env-driven allow-list, no wildcard, preflight tested.
10. **Images**: Cloudinary (one provider) behind a small storage module, Pillow-based content
    validation, size/dimension limits, DB stores `image_key` + URL, cleanup on failure,
    migration script for the 8 legacy files, orphan cleanup script.
11. **Frontend**: authenticated API client with real error messages, delete flow with
    confirmation, "My Reports" page, categories from the API, fixed claims pages.
12. **Tests**: pytest against a real PostgreSQL test database (incl. concurrency and migration
    of a legacy schema), Vitest + Testing Library for the UI, `next build` + `tsc`.
13. **Docs** and push of `feature/production-readiness-and-item-management`.
