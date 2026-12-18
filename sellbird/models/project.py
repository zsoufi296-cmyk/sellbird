"""Delivery project belonging to an agency client."""

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator

PROJECT_STATUSES = ("planning", "active", "on_hold", "completed", "cancelled")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Project(BaseModel):
    id: str = ""
    client_id: str
    name: str
    description: str = ""
    status: str = "planning"
    start_date: str = ""
    due_date: str = ""
    notes: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @field_validator("name")
    @classmethod
    def _name_required(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("project name is required")
        return value[:180]

    @field_validator("status")
    @classmethod
    def _valid_status(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in PROJECT_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(PROJECT_STATUSES))
        return value

    @staticmethod
    def clean_status(value: str) -> str:
        value = (value or "").strip().lower()
        if value not in PROJECT_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(PROJECT_STATUSES))
        return value
