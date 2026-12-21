# BITS Hyderabad Lost & Found

A campus lost-and-found for BITS Pilani, Hyderabad. Students sign in with their BITS Google
account, report items they found (with a photo), browse and claim items, and the finder
confirms the handover.

**Stack:** Next.js 16 / React 19 (Vercel) · FastAPI + psycopg2, raw SQL (Render) ·
PostgreSQL (Render) · Cloudinary for images.

## Features
* Google sign-in restricted to `@hyderabad.bits-pilani.ac.in`, then a short-lived API session token
* Report found items with photo; search and filter listings
* Claim an item; the finder sees the claimant's contact and the last 4 characters of their ID
* **Delete your own listing** (soft archive, blocked while a claim is active)
* **My Reports**: your items, their claims, *Confirm handover*
* My Claims: pickup details, cancel with confirmation
* Claims expire automatically after 7 days if not collected
* Race-free claiming (`SELECT … FOR UPDATE`), full claim history

## Repository
```
backend/            FastAPI app (uvicorn main:app)
  routers/          HTTP endpoints        services/claims.py  claim/item state machine
  auth.py db.py storage.py config.py      migrate.py + migrations/  versioned SQL
  jobs/expire_claims.py (cron)            scripts/  image migration + orphan cleanup
  tests/            pytest suite (real PostgreSQL)
bits-lost-found/    Next.js frontend (src/app, src/components, src/lib/api.ts)
docs/               audit, architecture, database, images, deployment, testing, changelog
```

## Local development
```bash
# database
createdb lostandfound

# backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env           # set DATABASE_URL, GOOGLE_CLIENT_ID
python migrate.py
uvicorn main:app --reload --port 8000

# frontend
cd bits-lost-found
cp .env.example .env.local     # NEXT_PUBLIC_API_BASE=http://localhost:8000
npm install && npm run dev
```
Local development stores images in `backend/uploads/` (`STORAGE_BACKEND=local`); production
requires Cloudinary.

## Tests
```bash
cd backend && TEST_DATABASE_URL=postgresql://postgres@localhost/lostandfound_test python -m pytest
cd bits-lost-found && npm run typecheck && npm test && npm run build
```

## Documentation
| Doc | Content |
|---|---|
| [implementation_audit.md](docs/implementation_audit.md) | State of the code before the upgrade, bugs, doc/code discrepancies |
| [architecture.md](docs/architecture.md) | Components, auth, claim lifecycle, concurrency, diagrams |
| [database_changes.md](docs/database_changes.md) | Migrations, backup and rollback |
| [image_storage.md](docs/image_storage.md) | Cloudinary design, validation, cleanup, cost |
| [deployment.md](docs/deployment.md) | Exact Vercel / Render / cron / Cloudinary steps |
| [testing.md](docs/testing.md) | How to run tests and the latest results |
| [upgrade_changelog.md](docs/upgrade_changelog.md) | Everything that changed, API compatibility |

Originally built as a CS F212 (DBMS) course project; upgraded for production readiness in
December 2026.
