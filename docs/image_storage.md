# Image storage

## What the code did before **[original]**
`add_item` wrote the upload to `backend/uploads/<uuid>.<client extension>` on the Render
instance and stored `/uploads/<file>` in `item.image_url`; FastAPI served it via
`StaticFiles`. The type check trusted the browser's `Content-Type`, there was no size
limit, and Render's filesystem is ephemeral, so every image uploaded in production was
lost on the next deploy, restart or (on the free plan) spin-down. The only images that
survive are the 8 files that happen to be committed to git under `backend/uploads/`.

## Provider choice: Cloudinary **[new]**

| | Cloudinary | Amazon S3 | Cloudflare R2 |
|---|---|---|---|
| Setup | one `CLOUDINARY_URL` env var | bucket, IAM user/policy, CORS, CloudFront for a CDN | bucket, API token, public bucket or Worker |
| CDN | built in | separate (CloudFront) | built in (r2.dev / custom domain) |
| Resize / thumbnails / WebP-AVIF | URL parameters (`c_fill,w_640,f_auto,q_auto`) | needs Lambda or a service | needs Cloudflare Images or a Worker |
| Free tier | 25 credits/month (1 credit = 1 GB storage **or** 1 GB delivery **or** 1,000 transformations) | 12-month trial only | 10 GB storage, zero egress |
| Python | official SDK | boto3 | boto3 (S3 API) |

Cloudinary wins for this app because it removes the two things we would otherwise have to
build: thumbnails/compression and a CDN. A campus lost-and-found stores a few hundred
images of a few hundred KB each, far below the free allowance. If the app ever grows past
it, R2 (zero egress) is the natural move, and `storage.py` keeps that change to one class.

## Data flow and what PostgreSQL stores

`Browser → FastAPI → Cloudinary`. PostgreSQL stores only:

| Column | Example |
|---|---|
| `item.image_key` | `lost-and-found/items/3f2c9a0e8b8d4b4f9a1c0d2e6f7a8b9c` (Cloudinary `public_id`) |
| `item.image_url` | `https://res.cloudinary.com/<cloud>/image/upload/v1734770000/lost-and-found/items/3f2c….jpg` |

No image bytes are stored in the database. Width, height, format and size are known at
upload time but not stored: nothing reads them, and Cloudinary keeps them.

API responses add a derived `thumbnail_url` (`c_fill,g_auto,w_640,h_480,f_auto,q_auto`)
for cards, and `image_url` is delivered with `c_limit,w_1600,h_1600,f_auto,q_auto` for the
preview. `f_auto` serves WebP/AVIF to browsers that support it; `q_auto` picks the
compression. The frontend uses `<img loading="lazy" decoding="async" width height>` so
off-screen cards do not download.

Direct browser-to-Cloudinary signed uploads were considered and rejected: they would need
a signature endpoint, an extra round trip, and a second validation path, to save a few
hundred KB of bandwidth through Render per report.

## Upload safety
* Size: the request body is read in 64 KB chunks and rejected with **413** past
  `MAX_UPLOAD_BYTES` (default 5 MB; Cloudinary free accepts 10 MB).
* Type: decided from the bytes with Pillow (`Image.open` + `verify()`); only JPEG, PNG and
  WebP. The client's filename and `Content-Type` are ignored. GIFs, SVGs (XSS risk), PHP
  disguised as `.jpg`, and truncated files are rejected with **400**.
* Decompression bombs: `MAX_IMAGE_PIXELS` (40 MP) and a 10,000 px dimension cap.
* Names: `<folder>/<uuid4 hex>`, generated server-side, `overwrite=false`. No user input
  reaches the key, so path traversal is impossible; `LocalStorage` additionally rejects
  any key containing `..`, a leading `/` or unusual characters.
* Stored size: an incoming transformation caps the stored original at 1600 px.
  Cloudinary drops embedded metadata (EXIF, including GPS) from transformed images by
  default; confirm once with a test upload after configuring the account (not verifiable
  from this environment without credentials).

## Lifecycle and cleanup

| Event | Object |
|---|---|
| Upload succeeds, DB insert fails | deleted immediately (`delete_quietly`) |
| Owner deletes (archives) the item | **kept**: archive is a soft delete; the image is part of the record and is no longer listed anywhere public |
| Admin hard-deletes an archived item | deleted after the DB commit succeeds; if that fails it becomes an orphan |
| Process crash between upload and commit | orphan |

Orphans are removed by `python -m scripts.cleanup_orphan_images --apply` (dry run without
`--apply`). It lists objects under `CLOUDINARY_FOLDER`, compares them with
`item.image_key`, and deletes unreferenced objects older than 24 h. Run it occasionally by
hand, or as a weekly Render cron job if orphans ever show up.

**[proposed]** A retention policy that hard-deletes archived items and their images after
N months.

Cloudinary URLs are public but unguessable. That is acceptable for photos meant to be
shown to every signed-in student. For sensitive categories (photographed ID cards),
**[proposed]** upload with `type="authenticated"` and serve signed URLs.

## Migrating the existing local images
`python -m scripts.migrate_local_images` (dry run) then `--apply`:
1. selects items whose `image_url` starts with `/uploads/`;
2. looks for the file in `backend/uploads/` (or `--source-dir`); only the basename is used;
3. validates the bytes like a new upload;
4. uploads, then checks the CDN URL answers HTTP 200;
5. updates that one row in its own transaction, only if it still has the old URL.

Local files are never deleted by the script. Rows whose file no longer exists are listed
under `missing_file` and keep their old URL: those images were lost when Render's disk
was reset and **cannot be recovered**. After a successful run, the 8 tracked files and the
`/uploads` static mount can be removed in a later release.

## Cost notes
Per report: one upload (~0.2–2 MB before the 1600 px cap), one thumbnail transformation
the first time it is viewed (then cached at the CDN), delivery ~50–150 KB per view thanks
to `f_auto,q_auto`. Even 1,000 reports and 50,000 card views a month stay well inside 25
credits. Watch *Usage* in the Cloudinary console; transformations count only once per
unique variant, so do not generate per-request random sizes.
