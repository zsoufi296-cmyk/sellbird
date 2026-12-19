"""Project task records for the agency delivery workspace."""

from datetime import date, datetime, timezone

from pydantic import BaseModel, Field, field_validator

TASK_STATUSES = ("todo", "in_progress", "blocked", "done", "cancelled")
TASK_PRIORITIES = ("low", "normal", "high", "urgent")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AgencyTask(BaseModel):
    id: str = ""
    project_id: str
    title: str
    description: str = ""
    status: str = "todo"
    priority: str = "normal"
    due_date: str = ""
    assigned_to: str = ""
    notes: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @field_validator("title")
    @classmethod
    def _title_required(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("task title is required")
        return value[:180]

    @field_validator("status")
    @classmethod
    def _valid_status(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in TASK_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(TASK_STATUSES))
        return value

    @field_validator("priority")
    @classmethod
    def _valid_priority(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in TASK_PRIORITIES:
            raise ValueError("priority must be one of: " + ", ".join(TASK_PRIORITIES))
        return value

    @field_validator("due_date")
    @classmethod
    def _valid_due_date(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            return ""
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("task due_date must use YYYY-MM-DD") from exc

    @field_validator("description")
    @classmethod
    def _description_limit(cls, value: str) -> str:
        return (value or "").strip()[:8000]

    @field_validator("assigned_to")
    @classmethod
    def _assignee_limit(cls, value: str) -> str:
        return (value or "").strip()[:180]

    @field_validator("notes")
    @classmethod
    def _notes_limit(cls, value: str) -> str:
        return (value or "").strip()[:4000]

    @staticmethod
    def clean_status(value: str) -> str:
        value = (value or "").strip().lower()
        if value not in TASK_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(TASK_STATUSES))
        return value

    @staticmethod
    def clean_priority(value: str) -> str:
        value = (value or "").strip().lower()
        if value not in TASK_PRIORITIES:
            raise ValueError("priority must be one of: " + ", ".join(TASK_PRIORITIES))
        return value

    @staticmethod
    def clean_date(value: str) -> str:
        value = (value or "").strip()
        if not value:
            return ""
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("task due_date must use YYYY-MM-DD") from exc
