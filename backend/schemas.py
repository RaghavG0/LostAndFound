"""Request and response models.

Response models double as a privacy filter: FastAPI drops any field a model does not
declare, so a query that selects too much cannot leak it (e.g. ``PublicClaim`` has no
ID-number or phone field at all).
"""
from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]{6,18}[0-9]$")


def clean_phone(value: str) -> str:
    value = value.strip()
    if not PHONE_RE.match(value):
        raise ValueError("Enter a valid phone number (digits, spaces, dashes, optional leading +)")
    return value


def mask_id_number(value: str | None) -> str | None:
    if not value:
        return None
    visible = value[-4:] if len(value) > 4 else value[-1:]
    return "•" * (len(value) - len(visible)) + visible


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")


# ------------------------------------------------------------------ requests


class GoogleLoginRequest(_In):
    id_token: str = Field(min_length=20, max_length=4096)


class ClaimRequest(_In):
    item_id: int = Field(gt=0)
    id_number: str = Field(min_length=3, max_length=50)
    room_number: str = Field(min_length=1, max_length=50)
    phone_number: str
    # Legacy field: ignored for identity; rejected if it disagrees with the session.
    user_id: int | None = None

    @field_validator("phone_number")
    @classmethod
    def _valid_phone(cls, value: str) -> str:
        return clean_phone(value)


# ------------------------------------------------------------------ responses


class UserOut(BaseModel):
    user_id: int
    email: str
    name: str
    is_admin: bool


class AuthOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: int
    user: UserOut
    # Kept for backward compatibility with the original response shape.
    user_id: int
    email: str


class CategoryOut(BaseModel):
    category_id: int
    category_name: str


class ItemOut(BaseModel):
    item_id: int
    item_name: str
    description: str | None
    location_found: str
    date_found: date
    image_url: str | None
    thumbnail_url: str | None
    category_id: int
    category_name: str
    status: str
    created_at: datetime
    reporter_name: str
    reporter_phone: str | None
    reporter_room: str | None
    reporter_email: str | None = None  # only when phone/room are unknown (legacy rows)
    is_owner: bool


class ClaimForReporter(BaseModel):
    """What a reporter needs to verify the claimant at handover: contact + masked ID."""

    claim_id: int
    claim_status: str
    claimant_name: str
    claimant_email: str
    claimant_phone: str
    claimant_room: str
    claimant_id_number_masked: str | None
    claimed_at: datetime
    expires_at: datetime | None


class MyItemOut(ItemOut):
    archived_at: datetime | None
    claim: ClaimForReporter | None


class PublicClaim(BaseModel):
    claim_id: int
    item_id: int
    item_name: str
    image_url: str | None
    thumbnail_url: str | None
    claimant_name: str
    claim_status: str
    claim_date: date
    claimed_at: datetime
    expires_at: datetime | None
    is_mine: bool


class MyClaim(BaseModel):
    claim_id: int
    item_id: int
    item_name: str
    image_url: str | None
    thumbnail_url: str | None
    claim_status: str
    claim_date: date
    claimed_at: datetime
    expires_at: datetime | None
    phone_number: str
    room_number: str
    id_number: str | None  # the claimant's own submission
    reporter_name: str
    # Pickup details are only returned while the claim is ACTIVE.
    reporter_phone: str | None
    reporter_room: str | None
    reporter_email: str | None


class AdminClaim(BaseModel):
    claim_id: int
    item_id: int
    item_name: str
    item_status: str
    claimant_name: str
    claimant_email: str
    id_number: str | None
    phone_number: str
    room_number: str
    claim_status: str
    claimed_at: datetime
    expires_at: datetime | None


class ClaimResult(BaseModel):
    claim_id: int
    item_id: int
    claim_status: str
    claimed_at: datetime | None = None
    expires_at: datetime | None = None
    status: str = "ok"


class ArchiveResult(BaseModel):
    item_id: int
    status: str
    archived_at: datetime
