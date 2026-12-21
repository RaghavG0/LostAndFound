"""Image validation and object storage.

Production storage is Cloudinary (see docs/image_storage.md for why). The data path is

    Browser --multipart--> FastAPI (validate bytes) --upload--> Cloudinary
                                     \\--> PostgreSQL stores image_key + secure URL

PostgreSQL never stores image bytes. ``LocalStorage`` exists only for local development
and tests; ``config.py`` refuses it in production because Render's disk is ephemeral.
"""
from __future__ import annotations

import io
import logging
import os
import re
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from config import get_settings

log = logging.getLogger(__name__)

# Pillow format name -> (extension, MIME type). Decided from the bytes, never from the
# client's filename or Content-Type header.
ALLOWED_FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}
MAX_DIMENSION = 10_000
_READ_CHUNK = 64 * 1024
_SAFE_KEY = re.compile(r"^[A-Za-z0-9/_-]+(\.[a-z0-9]{2,5})?$")


class ImageValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class StorageError(RuntimeError):
    pass


@dataclass(frozen=True)
class ValidatedImage:
    data: bytes
    extension: str
    mime_type: str
    width: int
    height: int


@dataclass(frozen=True)
class StoredImage:
    key: str
    url: str


async def read_upload_limited(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an upload without ever buffering more than ``max_bytes + 1 chunk``."""
    buf = io.BytesIO()
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        buf.write(chunk)
        if buf.tell() > max_bytes:
            raise ImageValidationError(
                f"Image is too large (max {max_bytes // (1024 * 1024)} MB)", status_code=413
            )
    return buf.getvalue()


def validate_image(data: bytes) -> ValidatedImage:
    if not data:
        raise ImageValidationError("Uploaded image is empty")
    Image.MAX_IMAGE_PIXELS = get_settings().max_image_pixels  # decompression-bomb guard
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            probe.verify()  # structural check of the whole file
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise ImageValidationError("File is not a valid JPG, PNG or WebP image")
    if fmt not in ALLOWED_FORMATS:
        raise ImageValidationError("Only JPG, PNG and WebP images are allowed")
    if width > MAX_DIMENSION or height > MAX_DIMENSION or width < 1 or height < 1:
        raise ImageValidationError("Image dimensions are out of range")
    ext, mime = ALLOWED_FORMATS[fmt]
    return ValidatedImage(data=data, extension=ext, mime_type=mime, width=width, height=height)


def new_object_name() -> str:
    """Server-generated, unguessable, path-free object name."""
    return uuid.uuid4().hex


class ImageStorage(Protocol):
    name: str

    def upload(self, image: ValidatedImage) -> StoredImage: ...

    def delete(self, key: str) -> None: ...

    def thumbnail_url(self, url: str | None) -> str | None: ...

    def display_url(self, url: str | None) -> str | None: ...

    def is_configured(self) -> bool: ...


class CloudinaryStorage:
    """Cloudinary: storage + CDN + on-the-fly resizing/format negotiation."""

    name = "cloudinary"
    _THUMB = "c_fill,g_auto,w_640,h_480,f_auto,q_auto"
    _DISPLAY = "c_limit,w_1600,h_1600,f_auto,q_auto"

    def __init__(self, folder: str):
        import cloudinary  # imported lazily so local dev needs no credentials

        self._folder = folder
        # The SDK reads CLOUDINARY_URL=cloudinary://<key>:<secret>@<cloud_name> itself.
        cloudinary.config(secure=True)
        self._cloudinary = cloudinary

    def is_configured(self) -> bool:
        cfg = self._cloudinary.config()
        return bool(cfg.cloud_name and cfg.api_key and cfg.api_secret)

    def upload(self, image: ValidatedImage) -> StoredImage:
        import cloudinary.uploader

        public_id = f"{self._folder}/{new_object_name()}"
        try:
            result = cloudinary.uploader.upload(
                io.BytesIO(image.data),
                public_id=public_id,
                resource_type="image",
                overwrite=False,
                unique_filename=False,
                use_filename=False,
                # Incoming transformation: store at most 1600px on the long side.
                transformation=[{"width": 1600, "height": 1600, "crop": "limit"}],
                tags=["lost-and-found"],
            )
        except Exception as exc:  # SDK raises cloudinary.exceptions.Error and network errors
            raise StorageError("Image upload to Cloudinary failed") from exc
        return StoredImage(key=result["public_id"], url=result["secure_url"])

    def delete(self, key: str) -> None:
        import cloudinary.uploader

        try:
            result = cloudinary.uploader.destroy(key, resource_type="image", invalidate=True)
        except Exception as exc:
            raise StorageError("Image delete on Cloudinary failed") from exc
        if result.get("result") not in {"ok", "not found"}:
            raise StorageError(f"Unexpected Cloudinary delete result: {result.get('result')}")

    def _with_transform(self, url: str | None, transform: str) -> str | None:
        if not url or "res.cloudinary.com" not in url or "/image/upload/" not in url:
            return url
        return url.replace("/image/upload/", f"/image/upload/{transform}/", 1)

    def thumbnail_url(self, url: str | None) -> str | None:
        return self._with_transform(url, self._THUMB)

    def display_url(self, url: str | None) -> str | None:
        return self._with_transform(url, self._DISPLAY)


class LocalStorage:
    """Development/test only. Writes into LOCAL_UPLOAD_DIR, served at /uploads."""

    name = "local"

    def __init__(self, directory: str):
        self._dir = os.path.abspath(directory)
        os.makedirs(self._dir, exist_ok=True)

    def is_configured(self) -> bool:
        return os.path.isdir(self._dir)

    def _path(self, key: str) -> str:
        if not _SAFE_KEY.match(key) or ".." in key:
            raise StorageError("Unsafe object key")
        path = os.path.abspath(os.path.join(self._dir, key))
        if os.path.commonpath([path, self._dir]) != self._dir:
            raise StorageError("Unsafe object key")
        return path

    def upload(self, image: ValidatedImage) -> StoredImage:
        key = f"{new_object_name()}.{image.extension}"
        with open(self._path(key), "xb") as fh:
            fh.write(image.data)
        return StoredImage(key=key, url=f"/uploads/{key}")

    def delete(self, key: str) -> None:
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            pass

    def thumbnail_url(self, url: str | None) -> str | None:
        return url

    def display_url(self, url: str | None) -> str | None:
        return url


@lru_cache(maxsize=1)
def get_storage() -> ImageStorage:
    s = get_settings()
    if s.storage_backend == "cloudinary":
        return CloudinaryStorage(s.cloudinary_folder)
    return LocalStorage(s.local_upload_dir)


def delete_quietly(key: str | None) -> bool:
    """Best-effort delete used for cleanup paths; failures are logged, never raised."""
    if not key:
        return True
    try:
        get_storage().delete(key)
        return True
    except Exception:
        log.exception("image cleanup failed", extra={"image_key": key})
        return False
