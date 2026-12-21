# Architecture (after the upgrade)

Status legend used across `docs/`: **[original]** existed before this branch,
**[new]** implemented and tested on this branch, **[proposed]** not implemented.

## System overview

```mermaid
flowchart LR
    subgraph Browser
      UI[Next.js 16 client pages<br/>Vercel]
    end
    G[(Google Identity)]
    subgraph Render
      API[FastAPI web service<br/>uvicorn main:app]
      CRON[Cron job<br/>python -m jobs.expire_claims]
    end
    PG[(Render PostgreSQL)]
    CDN[(Cloudinary<br/>storage + CDN)]

    UI -- "1. Google ID token (once)" --> G
    UI -- "2. POST /api/auth/google" --> API
    API -- "verify signature/aud/iss/exp" --> G
    UI -- "3. Bearer session token on every call" --> API
    API -- "pooled psycopg2, row locks" --> PG
    API -- "validated image bytes" --> CDN
    UI -- "img src = CDN URL (resized, f_auto)" --> CDN
    CRON -- "expire overdue claims" --> PG
```

* Frontend, backend and database stay as they were: Next.js on Vercel, FastAPI + raw
  SQL/psycopg2 on Render, PostgreSQL on Render. No ORM, no Redis, no queue. **[original]**
* Backend split from one 431-line `main.py` into `routers/` (HTTP), `services/claims.py`
  (all state transitions), `auth.py`, `db.py`, `storage.py`, `config.py`. **[new]**

## Backend modules

| Module | Responsibility |
|---|---|
| `main.py` | App, CORS, request-id + error/slow-request logging, exception → HTTP mapping |
| `config.py` | All env settings; refuses unsafe production config (wildcard CORS, local storage, short secret) |
| `db.py` | Bounded connection pool (waits instead of failing), UTC + statement/lock timeouts, `transaction()` |
| `auth.py` | Google token verification, session JWT, `get_current_user`, `require_admin` |
| `services/claims.py` | Claim/item state machine, row locking, expiry |
| `routers/*.py` | Thin HTTP layer: validation, response models (privacy filter) |
| `storage.py` | Byte-level image validation, Cloudinary / local storage |
| `migrate.py` + `migrations/` | Versioned SQL migrations |
| `jobs/expire_claims.py` | Scheduled expiry entry point |
| `scripts/` | One-off image migration and orphan cleanup |

## Authentication flow **[new]**

```mermaid
sequenceDiagram
    participant B as Browser
    participant G as Google
    participant A as FastAPI
    participant D as Postgres
    B->>G: Sign in (GIS button)
    G-->>B: ID token (JWT, aud = our client id)
    B->>A: POST /api/auth/google {id_token}
    A->>G: verify signature (cached JWKS), iss, aud, exp, email_verified
    A->>A: domain == hyderabad.bits-pilani.ac.in ?
    A->>D: INSERT ... ON CONFLICT (email) DO UPDATE (upsert user)
    A-->>B: {access_token (HS256, 12h), expires_at, user}
    B->>A: GET /api/items  Authorization: Bearer <token>
    A->>A: verify signature, exp, iss, aud (algorithm pinned)
    A->>D: SELECT user (token for a deleted user is rejected)
    A-->>B: data scoped to that user
```

Why a bearer token instead of a cookie: Vercel (`*.vercel.app`) and Render
(`*.onrender.com`) are different *sites*, so a session cookie would be a third-party
cookie, which Safari blocks and Chrome restricts. A header token also has no CSRF
surface. Trade-off: it lives in `localStorage`, so an XSS bug could read it; the token
is short-lived (12 h) and React escapes output by default. **[proposed]** If the app moves
to a shared custom domain (e.g. `app.example.edu` + `api.example.edu`), switch to an
`HttpOnly; Secure; SameSite=Lax` cookie.

Authorization rules (enforced in the API, not just hidden in the UI):

| Action | Who |
|---|---|
| Create item / claim | any signed-in user (identity from token; a mismatching legacy `user_id` → 403) |
| Claim | not the item's reporter |
| Delete (archive) item | the reporter (or admin) |
| Cancel claim | the claimant (or admin) |
| Confirm handover | the item's reporter (or admin) |
| See claimant contact + masked ID | the item's reporter |
| See full ID numbers | the claimant (own claim) and admins |
| Hard delete, full claims export | admins (`ADMIN_EMAILS`) |

## Claim lifecycle **[new]**

```mermaid
stateDiagram-v2
    [*] --> FOUND: report
    FOUND --> CLAIMED: claim (ACTIVE claim row)
    CLAIMED --> FOUND: claimant cancels (CANCELLED)\nor deadline passes (EXPIRED)
    CLAIMED --> RETURNED: reporter confirms handover (COMPLETED)
    FOUND --> ARCHIVED: reporter deletes
    RETURNED --> ARCHIVED: reporter deletes
    CLAIMED --> CLAIMED: delete refused (409)
```

Claim rows are never deleted by the app; the status column records what happened.

## Concurrency: claim request flow **[new]**

```mermaid
sequenceDiagram
    participant U1 as Request A
    participant U2 as Request B
    participant D as Postgres
    U1->>D: BEGIN; SELECT ... FROM item WHERE item_id=7 FOR UPDATE
    U2->>D: BEGIN; SELECT ... FROM item WHERE item_id=7 FOR UPDATE (blocks)
    U1->>D: status FOUND -> INSERT claim, INSERT id details, UPDATE item CLAIMED
    U1->>D: COMMIT (lock released)
    D-->>U2: row now has status CLAIMED
    U2->>D: ROLLBACK
    U2-->>U2: HTTP 409 "already been claimed"
```

* Pessimistic locking fits: claims are rare, contention is per item, and a blocked
  request waits milliseconds. Optimistic versioning would need retry logic for no gain.
* **One lock order everywhere: ITEM row first, then CLAIM rows.** Claim, cancel,
  complete, archive, hard delete and the expiry job all follow it, so they cannot deadlock.
* `lock_timeout = 5s` and `statement_timeout = 10s` per connection: a stuck lock
  produces a 409 "please retry", never a hung request.
* Safety net: partial unique index `uq_claim_live_per_item`. If it ever fires, the API
  returns 409 with a distinct message; the concurrency test asserts it is *not* hit,
  proving the lock (not the constraint) resolved the race.

## Expiry **[new]**

* Every new claim stores `expires_at = now() + CLAIM_TTL_DAYS` (TIMESTAMPTZ, DB clock).
* Three paths, all idempotent and all under the item lock:
  1. **Render Cron Job** `python -m jobs.expire_claims` (hourly). Uses
     `FOR UPDATE SKIP LOCKED`, so it never waits on, or races, a user request.
  2. **Inline:** claim and delete call `expire_if_due()` after locking the item, so an
     overdue claim never blocks a new claimant even if the job has not run.
  3. **Opportunistic sweep** on list endpoints, at most once a minute per process: keeps
     listings correct on Render's free tier where cron may not be configured.
* Failure detection: the job exits non-zero on error (Render marks the run failed);
  `/api/health/ready` reports `overdue_active_claims` (overdue by more than 2 h), which
  should always be 0 if the job is healthy.

## Image upload flow **[new]**

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant C as Cloudinary
    participant D as Postgres
    B->>A: multipart POST /api/items (≤ 5 MB)
    A->>A: stream with size cap; Pillow verify(); format ∈ {JPEG, PNG, WebP}; pixel cap
    A->>C: upload as lost-and-found/items/<uuid4hex> (overwrite=false, max 1600px)
    C-->>A: public_id, secure_url
    A->>D: INSERT item (image_key, image_url)
    alt insert fails
        A->>C: destroy(public_id)  (no orphan)
    end
    A-->>B: item JSON with image_url + thumbnail_url (CDN transformations)
```

Details: `docs/image_storage.md`.

## Observability **[new]**

* One-line JSON logs to stdout (Render log stream), with `request_id` echoed in the
  `X-Request-ID` response header and in every error body.
* Logged: 4xx/5xx responses, requests slower than 1 s, state changes (claim created,
  cancelled, expired, item archived), unhandled exceptions with stack traces.
* Never logged: tokens (a redaction filter strips JWT-shaped strings), ID numbers, phone
  numbers, query strings.
* **[proposed]** Sentry (free tier) for exception alerting; a Render log stream to a log
  service; uptime monitor on `/api/health/ready`.
