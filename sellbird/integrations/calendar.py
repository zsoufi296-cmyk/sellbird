"""Cal.com API v2 integration.

Credentials are read from the server environment and are never exposed to the
browser. Booking is deliberately approval-gated: callers must pass
slot["approved"] is True after the operator has approved the exact slot.
"""
import logging
import os
from collections.abc import Mapping
from typing import Any

import httpx

logger = logging.getLogger("sellbird.calendar")

_API_BASE = "https://api.cal.com/v2"
_SLOTS_API_VERSION = "2024-09-04"
_BOOKINGS_API_VERSION = "2024-08-13"


class CalendarClient:
    """Server-side Cal.com client; safely unavailable until configured."""

    def __init__(
        self,
        api_key: str | None = None,
        event_type_id: str | int | None = None,
        timezone: str | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ):
        self.api_key = (api_key if api_key is not None else os.getenv("CAL_API_KEY", "")).strip()
        raw_event_type = event_type_id if event_type_id is not None else os.getenv("CAL_EVENT_TYPE_ID", "")
        self.event_type_id = str(raw_event_type).strip()
        self.timezone = (timezone if timezone is not None else os.getenv("CAL_TIMEZONE", "UTC")).strip() or "UTC"
        self._http_client = http_client

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.event_type_id.isdigit())

    def _headers(self, version: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "cal-api-version": version,
            "Content-Type": "application/json",
        }

    async def _request(self, method: str, path: str, *, version: str, **kwargs) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.request(
                method, f"{_API_BASE}{path}", headers=self._headers(version), **kwargs
            )
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.request(
                method, f"{_API_BASE}{path}", headers=self._headers(version), **kwargs
            )

    async def get_available_slots(self, date_range: Mapping[str, str]) -> list[dict]:
        """Fetch slots for {"start": ISO-8601, "end": ISO-8601}.

        An empty list means unavailable or unconfigured; it is never presented
        as proof that a calendar has no openings.
        """
        if not self.configured:
            logger.info("Cal.com is not configured; no external availability was fetched.")
            return []
        if not isinstance(date_range, Mapping):
            logger.warning("Calendar date_range must contain start and end.")
            return []
        start, end = date_range.get("start"), date_range.get("end")
        if not isinstance(start, str) or not isinstance(end, str) or not start or not end:
            logger.warning("Calendar date_range is missing ISO start/end values.")
            return []
        try:
            response = await self._request(
                "GET", "/slots", version=_SLOTS_API_VERSION,
                params={
                    "eventTypeId": self.event_type_id,
                    "start": start,
                    "end": end,
                    "timeZone": self.timezone,
                },
            )
            response.raise_for_status()
            payload = response.json()
            data = payload.get("data", {}) if isinstance(payload, dict) else {}
            slots: list[dict] = []
            if isinstance(data, list):
                slots = [item for item in data if isinstance(item, dict)]
            elif isinstance(data, dict):
                for day_slots in data.values():
                    if isinstance(day_slots, list):
                        slots.extend(item for item in day_slots if isinstance(item, dict))
            return slots
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            logger.warning("Cal.com availability request failed: %s", type(exc).__name__)
            return []

    async def book_meeting(self, prospect_email: str, slot: dict) -> bool:
        """Create a Cal.com booking only for an explicitly approved exact slot."""
        if not self.configured or not isinstance(prospect_email, str) or not prospect_email.strip():
            logger.warning("Cal.com booking is unavailable or the prospect email is invalid.")
            return False
        if not isinstance(slot, dict) or slot.get("approved") is not True:
            logger.warning("Cal.com booking requires explicit approval of the selected slot.")
            return False
        start = slot.get("start")
        name = slot.get("name")
        timezone = slot.get("timeZone") or self.timezone
        if not isinstance(start, str) or not start.strip() or not isinstance(name, str) or not name.strip():
            logger.warning("Cal.com booking requires start and attendee name.")
            return False
        payload: dict[str, Any] = {
            "eventTypeId": int(self.event_type_id),
            "start": start,
            "attendee": {
                "name": name.strip(),
                "email": prospect_email.strip(),
                "timeZone": timezone,
            },
            "metadata": {"source": "sellbird"},
        }
        try:
            response = await self._request(
                "POST", "/bookings", version=_BOOKINGS_API_VERSION, json=payload
            )
            response.raise_for_status()
            result = response.json()
            return isinstance(result, dict) and result.get("status") == "success"
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            logger.warning("Cal.com booking request failed: %s", type(exc).__name__)
            return False
