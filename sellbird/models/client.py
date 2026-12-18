"""Agency client relationship linked to an existing company."""

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator

CLIENT_STATUSES = (
    "lead", "qualified", "proposal", "active", "paused", "completed", "archived",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Client(BaseModel):
    id: str = ""
    company_id: str
    status: str = "lead"
    notes: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @field_validator("status")
    @classmethod
    def _valid_status(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in CLIENT_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(CLIENT_STATUSES))
        return value

    @staticmethod
    def clean_status(value: str) -> str:
        value = (value or "").strip().lower()
        if value not in CLIENT_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(CLIENT_STATUSES))
        return value
)
