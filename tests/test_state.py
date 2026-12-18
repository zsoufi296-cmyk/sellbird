"""Tests for state management (SQLite operations)."""

import asyncio
import tempfile
import os

import pytest
import pytest_asyncio

from sellbird.state import StateManager
from sellbird.models.prospect import Prospect
from sellbird.models.company import Company
from sellbird.models.client import Client


@pytest_asyncio.fixture
async def state():
    """Create a StateManager with a temp database."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        sm = StateManager(db_path)
        await sm.init_db()
        yield sm


@pytest.mark.asyncio
async def test_add_and_get_company(state):
    company = Company(name="Acme", domain="acme.com", industry="SaaS")
    company_id = await state.add_company(company)
    assert company_id

    fetched = await state.get_company_by_domain("acme.com")
    assert fetched is not None
    assert fetched.name == "Acme"


@pytest.mark.asyncio
async def test_company_exists(state):
    company = Company(name="Acme", domain="acme.com")
    await state.add_company(company)
    assert await state.company_exists("acme.com")
    assert not await state.company_exists("notreal.com")


@pytest.mark.asyncio
async def test_add_and_get_prospect(state):
    p = Prospect(
        first_name="Jane", last_name="Doe", email="jane@acme.com",
        title="VP Sales", status="new",
    )
    prospect_id = await state.add_prospect(p)
    assert prospect_id

    assert await state.prospect_exists(email="jane@acme.com")
    assert not await state.prospect_exists(email="nobody@acme.com")


@pytest.mark.asyncio
async def test_get_prospect_by_email(state):
    p = Prospect(
        first_name="Jane", last_name="Doe", email="jane@acme.com",
        title="VP Sales",
    )
    await state.add_prospect(p)

    found = await state.get_prospect_by_email("jane@acme.com")
    assert found is not None
    assert found.first_name == "Jane"

    not_found = await state.get_prospect_by_email("nobody@acme.com")
    assert not_found is None


@pytest.mark.asyncio
async def test_prospect_status_update(state):
    p = Prospect(first_name="Jane", last_name="Doe", email="jane@acme.com", title="VP")
    pid = await state.add_prospect(p)
    await state.update_prospect_status(pid, "contacted")

    prospects = await state.get_prospects_by_status("contacted")
    assert len(prospects) == 1
    assert prospects[0].status == "contacted"


@pytest.mark.asyncio
async def test_status_update_cannot_move_an_opted_out_contact_back_to_replied(state):
    prospect_id = await state.add_prospect(Prospect(
        first_name="Opted", last_name="Out", email="opted@example.com", title="Owner"
    ))
    await state.update_prospect_status(prospect_id,"opted_out")
    await state.update_prospect_status(prospect_id,"replied")
    saved = await state.get_prospect(prospect_id)
    assert saved.status == "opted_out"


@pytest.mark.asyncio
async def test_status_update_cannot_move_a_booked_meeting_back_to_replied(state):
    prospect_id = await state.add_prospect(Prospect(
        first_name="Meeting", last_name="Booked", email="meeting@example.com", title="Owner"
    ))
    await state.update_prospect_status(prospect_id,"meeting")
    await state.update_prospect_status(prospect_id,"replied")
    saved = await state.get_prospect(prospect_id)
    assert saved.status == "meeting"


@pytest.mark.asyncio
async def test_usage_tracking(state):
    """Usage increment should use UPSERT, not insert duplicate rows."""
    await state.increment_usage()
    await state.increment_usage()
    await state.increment_usage()

    count = await state.get_usage_today()
    assert count == 3


@pytest.mark.asyncio
async def test_reply_deduplication(state):
    assert not await state.is_reply_processed("reply-123")
    await state.mark_reply_processed("reply-123")
    assert await state.is_reply_processed("reply-123")
    # Marking again should not error
    await state.mark_reply_processed("reply-123")


@pytest.mark.asyncio
async def test_contacts_for_company(state):
    company = Company(name="Acme", domain="acme.com")
    cid = await state.add_company(company)

    p1 = Prospect(first_name="Jane", last_name="Doe", email="jane@acme.com", title="VP", company_id=cid)
    p2 = Prospect(first_name="John", last_name="Doe", email="john@acme.com", title="Dir", company_id=cid)
    await state.add_prospect(p1)
    await state.add_prospect(p2)

    contacts = await state.get_contacts_for_company(cid)
    assert len(contacts) == 2


@pytest.mark.asyncio
async def test_agency_client_lifecycle(state):
    company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
    client_id = await state.add_client(Client(company_id=company_id, status="qualified"))
    created = await state.get_client(client_id)
    assert created["company_name"] == "Acme"
    assert created["status"] == "qualified"

    updated = await state.update_client(client_id, status="active", notes="Kickoff approved")
    assert updated["status"] == "active"
    assert updated["notes"] == "Kickoff approved"
    assert [c["id"] for c in await state.list_clients(status="active")] == [client_id]


@pytest.mark.asyncio
async def test_agency_client_rejects_unknown_status():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Client(company_id="company-1", status="autopilot")


@pytest.mark.asyncio
async def test_agency_client_requires_existing_company(state):
    with pytest.raises(ValueError, match="existing company"):
        await state.add_client(Client(company_id="missing-company"))
