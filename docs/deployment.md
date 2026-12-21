# Deployment

**Nothing in this document was applied to the live Vercel, Render or Cloudinary
accounts.** No dashboard access was available while preparing this branch, so no
production setting was inspected or changed and nothing was deployed. Everything below
marked *manual* has to be done by the account owner. What *was* verified locally is listed
at the end.

## Current production (from the repository only)

| Piece | What the repo shows | Unknown (dashboard only) |
|---|---|---|
| Frontend | Next.js 16 app in `bits-lost-found/`, domain `lost-and-found-bits.vercel.app` (from the old CORS list) | Root directory, Node version, env values |
| Backend | `backend/`, FastAPI, original start presumably `uvicorn main:app --host 0.0.0.0 --port $PORT` | Plan (free/paid), build/start commands, env values, Python version |
| Database | Render Postgres via `DATABASE_URL` | Plan, backups, connection limit, whether internal URL is used |

> **Check your Render Postgres plan.** Free Render Postgres databases expire 30 days after
> creation and have no backups (Render deletes them 14 days after expiry). If the
> database was created in February 2026 on the free plan, verify it still exists before
> anything else.

## 1. Cloudinary (manual, ~5 minutes)
1. Create a free account at cloudinary.com.
2. Dashboard → *API Keys* → copy the **API environment variable**
   (`cloudinary://<key>:<secret>@<cloud_name>`). This is a secret.
3. Optional: *Settings → Upload → Upload presets* are **not** needed (uploads are signed
   by the backend).

## 2. Database migration (manual, before deploying the backend)
Follow `docs/database_changes.md` → *Running it against production* (backup, `--status`,
apply). From your laptop use the **External Database URL** and `DB_SSLMODE=require`:

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pg_dump "$EXTERNAL_DATABASE_URL" -Fc -f ../lostandfound-$(date +%F).dump
DATABASE_URL="$EXTERNAL_DATABASE_URL" DB_SSLMODE=require python migrate.py --status
DATABASE_URL="$EXTERNAL_DATABASE_URL" DB_SSLMODE=require python migrate.py
```

On a paid Render web service you can later set **Pre-Deploy Command** = `python migrate.py`
so future migrations run automatically (it is idempotent and lock-protected).

## 3. Render web service (manual)

| Setting | Value |
|---|---|
| Root Directory | `backend` |
| Runtime | Python 3 (version pinned by `backend/.python-version` = 3.13) |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers` |
| Health Check Path | `/api/health` (liveness; deliberately does not touch the DB) |

Environment variables (Render → service → *Environment*):

| Variable | Value | Secret? |
|---|---|---|
| `ENVIRONMENT` | `production` | no |
| `DATABASE_URL` | the **Internal** Database URL (same region, no SSL needed) | yes |
| `GOOGLE_CLIENT_ID` | same client ID the frontend uses | no |
| `SESSION_SECRET` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` | **yes** |
| `CORS_ORIGINS` | `https://lost-and-found-bits.vercel.app` (add custom domains comma-separated) | no |
| `CORS_ORIGIN_REGEX` | optional, only to allow Vercel preview URLs, e.g. `^https://lost-and-found-bits-[a-z0-9-]+-<team>\.vercel\.app$` | no |
| `STORAGE_BACKEND` | `cloudinary` | no |
| `CLOUDINARY_URL` | from step 1 | **yes** |
| `ADMIN_EMAILS` | comma-separated BITS emails of admins (optional) | no |
| `DB_POOL_MAX` | `5` (keep `instances × DB_POOL_MAX` well under the DB plan's connection limit) | no |
| `LOG_LEVEL` | `INFO` | no |

The app **refuses to start** in production if `SESSION_SECRET` (≥ 32 chars),
`GOOGLE_CLIENT_ID`, `CORS_ORIGINS` or `CLOUDINARY_URL` is missing, if `CORS_ORIGINS`
contains `*`, or if `STORAGE_BACKEND=local`. A misconfiguration fails the deploy instead
of silently running insecurely.

After deploy, open `https://<service>.onrender.com/api/health/ready`. Expected:
`{"status":"ok","checks":{"database":"ok","schema_version":"0002_production_readiness","overdue_active_claims":0,"storage":"cloudinary:configured"}}`.

## 4. Render cron job for claim expiry (manual, paid: $1/month minimum)
New → Cron Job, same repo/branch:

| Setting | Value |
|---|---|
| Root Directory | `backend` |
| Build Command | `pip install -r requirements.txt` |
| Command | `python -m jobs.expire_claims` |
| Schedule | `0 * * * *` (hourly, UTC) |
| Env vars | `ENVIRONMENT=production`, `DATABASE_URL` (internal), `SESSION_SECRET`, `GOOGLE_CLIENT_ID`, `CORS_ORIGINS`, `STORAGE_BACKEND=cloudinary`, `CLOUDINARY_URL` (simplest: put them in a Render *Environment Group* shared by both services) |

Failure detection: the job exits with code 1 on any error, so the run shows as failed on
the cron job's *Runs* page (enable Render email notifications for failures). Independently,
`/api/health/ready` reports `overdue_active_claims`; anything above 0 for more than a couple
of hours means the job is not running.

If you stay on the free plan and skip the cron job, expiry still works: claims and deletes
expire overdue claims inline, and list endpoints run a throttled sweep. Only claims nobody
looks at stay `ACTIVE` past their deadline, which has no visible effect.

## 5. Migrate the legacy images (manual, after 1–3)
```bash
cd backend
DATABASE_URL="$EXTERNAL_DATABASE_URL" DB_SSLMODE=require STORAGE_BACKEND=cloudinary \
  CLOUDINARY_URL="cloudinary://..." python -m scripts.migrate_local_images          # dry run
... same env ... python -m scripts.migrate_local_images --apply
```
Rows listed under `missing_file` refer to images that were lost on Render's disk.

## 6. Vercel (manual)

| Setting | Value |
|---|---|
| Root Directory | `bits-lost-found` |
| Framework preset | Next.js (auto) |
| Install Command | default (`npm install`; `npm ci` also works) |
| Build Command | default (`next build`) |
| Output | default (`.next`) |
| Node.js version | 22.x |

Environment variables (both **public**, they are compiled into the browser bundle):

| Variable | Production | Preview |
|---|---|---|
| `NEXT_PUBLIC_API_BASE` | `https://<service>.onrender.com` (no trailing slash) | same, or a staging API |
| `NEXT_PUBLIC_GOOGLE_CLIENT_ID` | OAuth client ID | same |

No secret is used by the frontend, so nothing sensitive is behind `NEXT_PUBLIC_`. Preview
deployments get a different origin; they can only call the API if that origin is allowed
by `CORS_ORIGINS`/`CORS_ORIGIN_REGEX`, and Google sign-in only works there if the preview
origin is added to the OAuth client's *Authorized JavaScript origins*.

Removed from `next.config.ts`: a leftover debug `fetch()` to `http://127.0.0.1:7242/ingest/...`
that ran on every build, and link-local IPs in `allowedDevOrigins`. `next/image` remote
patterns are not needed because images use plain `<img>` with Cloudinary-resized URLs.

## 7. Google OAuth client (manual check)
Google Cloud Console → *APIs & Services → Credentials → OAuth client*: *Authorized
JavaScript origins* must contain `https://lost-and-found-bits.vercel.app` and
`http://localhost:3000`. No client secret is used anywhere (ID-token flow).

## Order of operations
1. Cloudinary account. 2. Backup + migrate DB. 3. Set Render env vars and deploy the
backend from this branch (or after merging). 4. Check `/api/health/ready`. 5. Deploy the
frontend. 6. Sign in, report an item with a photo, claim it from a second account, cancel,
delete. 7. Create the cron job. 8. Migrate legacy images.

Deploying the frontend before the backend breaks sign-in (it expects `access_token`);
deploying the backend first is safe, though signed-in users of the old frontend must sign in
again (their stored `{user_id, email}` has no token).

## Database connections
`db.py` keeps a pool of `DB_POOL_MAX` (default 5) per process, waits up to 10 s for a free
connection (then 503), discards broken connections, and sets `statement_timeout=10s`,
`lock_timeout=5s`, `timezone=UTC` on each connection. With one uvicorn worker that is 5
connections, far below Render Postgres limits. Use the internal URL in Render (no TLS
needed inside the private network); `DB_SSLMODE=require` for the external URL.

## Verified locally on this branch (not production)
* Backend starts with `ENVIRONMENT=production` + Cloudinary settings and
  `/api/health/ready` returns 200 with `storage: cloudinary:configured`.
* Missing production settings abort startup (`ConfigError`).
* Preflight from `https://lost-and-found-bits.vercel.app` → 200 with matching
  `Access-Control-Allow-Origin`; from another origin → 400 and no CORS header.
* `next build` succeeds with the documented env vars.
* Migration of a copy of the original schema with legacy data (test suite).
