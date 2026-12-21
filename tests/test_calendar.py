import json

import httpx
import pytest

from sellbird.integrations.calendar import CalendarClient


@pytest.mark.asyncio
async def test_calcom_availability_uses_v2_and_flattens_day_slots():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        return httpx.Response(200, json={
            "status": "success",
            "data": {
                "2027-01-04": [{"start": "2027-01-04T09:00:00Z"}],
                "2027-01-05": [{"start": "2027-01-05T10:00:00Z"}],
            },
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = CalendarClient("cal_test_secret", 123, "Europe/Paris", http_client=http)
        slots = await client.get_available_slots({
            "start": "2027-01-04T00:00:00Z",
            "end": "2027-01-06T00:00:00Z",
        })

    assert len(slots) == 2
    assert "eventTypeId=123" in seen["url"]
    assert "timeZone=Europe%2FParis" in seen["url"]
    assert seen["headers"]["cal-api-version"] == "2024-09-04"
    assert seen["headers"]["Authorization"] == "Bearer cal_test_secret"


@pytest.mark.asyncio
async def test_calcom_unconfigured_returns_no_slots_without_network():
    client = CalendarClient("", "", http_client=None)
    assert await client.get_available_slots({
        "start": "2027-01-04T00:00:00Z",
        "end": "2027-01-05T00:00:00Z",
    }) == []


@pytest.mark.asyncio
async def test_calcom_booking_requires_explicit_operator_approval():
    def handler(request):
        raise AssertionError("unapproved booking must not make a network request")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = CalendarClient("cal_test_secret", 123, http_client=http)
        assert not await client.book_meeting(
            "prospect@example.com",
            {"start": "2027-01-04T09:00:00Z", "name": "Prospect"},
        )


@pytest.mark.asyncio
async def test_calcom_booking_sends_approved_attendee_and_event_type():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["headers"] = request.headers
        return httpx.Response(201, json={"status": "success", "data": {"uid": "booking-1"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = CalendarClient("cal_test_secret", 123, "UTC", http_client=http)
        ok = await client.book_meeting(
            "prospect@example.com",
            {
                "approved": True,
                "start": "2027-01-04T09:00:00Z",
                "name": "Prospect",
                "timeZone": "Europe/Paris",
            },
        )

    assert ok is True
    assert seen["body"]["eventTypeId"] == 123
    assert seen["body"]["attendee"] == {
        "name": "Prospect",
        "email": "prospect@example.com",
        "timeZone": "Europe/Paris",
    }
    assert seen["headers"]["cal-api-version"] == "2024-08-13"
