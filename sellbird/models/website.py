"""Versioned website drafts owned by an agency delivery project."""

import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator

WEBSITE_STATUSES = ("draft", "ready", "archived")
MAX_PROJECT_DATA_BYTES = 2_000_000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Website(BaseModel):
    id: str = ""
    project_id: str
    name: str
    slug: str = ""
    status: str = "draft"
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @field_validator("name")
    @classmethod
    def _name_required(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("website name is required")
        return value[:180]

    @field_validator("slug")
    @classmethod
    def _slug_safe(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value and (len(value) > 100 or not all(c.isalnum() or c == "-" for c in value)):
            raise ValueError("slug may contain only letters, numbers and hyphens")
        return value

    @field_validator("status")
    @classmethod
    def _valid_status(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in WEBSITE_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(WEBSITE_STATUSES))
        return value

    @staticmethod
    def clean_status(value: str) -> str:
        value = (value or "").strip().lower()
        if value not in WEBSITE_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(WEBSITE_STATUSES))
        return value


class WebsiteVersion(BaseModel):
    website_id: str
    project_data: dict[str, Any]
    change_note: str = ""

    @field_validator("project_data")
    @classmethod
    def _bounded_json_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("project_data must be a JSON object")
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("project_data must contain JSON-compatible values") from exc
        if len(encoded.encode("utf-8")) > MAX_PROJECT_DATA_BYTES:
            raise ValueError("project_data exceeds the 2 MB limit")
        return value

    @field_validator("change_note")
    @classmethod
    def _note_limit(cls, value: str) -> str:
        return (value or "").strip()[:500]
