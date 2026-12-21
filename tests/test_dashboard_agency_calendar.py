"""Protected API tests for internal agency appointment planning."""
import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_advanced as advanced
import sellbird.agency_calendar as calendar
import sellbird.agency_finance as finance
import sellbird.dashboard as dash
from sellbird.models.client import Client
from sellbird.models.company import Company
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def calendar_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(advanced, "DB", database)
    monkeypatch.setattr(finance, "DB", database)
    monkeypatch.setattr(calendar, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        company = await state.add_company(Company(name="Calendar Test", domain="calendar.example"))
        client_id = await state.add_client(Client(company_id=company, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Website"))
        other_company = await state.add_company(Company(name="Other Calendar Client", domain="other-calendar.example"))
        other_client_id = await state.add_client(Client(company_id=other_company, status="active"))
        other_project_id = await state.add_project(Project(client_id=other_client_id, name="Other Website"))
        return client_id, project_id, other_client_id, other_project_id

    client_id, project_id, other_client_id, other_project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id": client_id, "project_id": project_id,
            "other_client_id": other_client_id, "other_project_id": other_project_id}


@pytest.fixture
def client(calendar_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {calendar_env['token']}"},
    ) as test:
        yield test


def test_internal_appointment_conflict_and_status(client, calendar_env):
    payload = {
        "client_id": calendar_env["client_id"],
        "project_id": calendar_env["project_id"],
        "title": "Project kickoff",
        "start_at": "2027-03-01T10:00:00+01:00",
        "end_at": "2027-03-01T11:00:00+01:00",
    }
    created = client.post("/api/agency/appointments", json=payload)
    assert created.status_code == 200
    appointment_id = created.json()["id"]
    assert created.json()["start_at"] == "2027-03-01T09:00:00+00:00"

    conflict = client.post("/api/agency/appointments", json={
        **payload,
        "start_at": "2027-03-01T09:30:00Z",
        "end_at": "2027-03-01T10:30:00Z",
    })
    assert conflict.status_code == 409

    listed = client.get("/api/agency/appointments?client_id=" + calendar_env["client_id"])
    assert len(listed.json()["items"]) == 1
    assert client.patch(f"/api/agency/appointments/{appointment_id}", json={
        "status": "cancelled"
    }).json()["status"] == "cancelled"

    allowed_after_cancel = client.post("/api/agency/appointments", json={
        **payload,
        "start_at": "2027-03-01T09:30:00Z",
        "end_at": "2027-03-01T10:30:00Z",
    })
    assert allowed_after_cancel.status_code == 200
    # Reopening the first cancelled appointment must not create a new overlap.
    assert client.patch(f"/api/agency/appointments/{appointment_id}", json={
        "status": "planned"
    }).status_code == 409


def test_appointment_database_trigger_rejects_cross_client_project(client, calendar_env):
    assert client.get("/api/agency/appointments").status_code == 200
    connection=sqlite3.connect(calendar.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="appointment project must belong to its client"):
            connection.execute(
                """INSERT INTO agency_appointments
                   (id,client_id,project_id,title,start_at,end_at,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                ("cross-client-appointment",calendar_env["client_id"],
                 calendar_env["other_project_id"],"Invalid cross-client appointment",
                 "2027-03-01T09:00:00+00:00","2027-03-01T10:00:00+00:00","now","now"),
            )
        connection.execute(
            """INSERT INTO agency_appointments
               (id,client_id,project_id,title,start_at,end_at,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("valid-appointment",calendar_env["client_id"],calendar_env["project_id"],
             "Valid appointment","2027-03-01T09:00:00+00:00",
             "2027-03-01T10:00:00+00:00","now","now"),
        )
        with pytest.raises(sqlite3.IntegrityError,match="appointment project must belong to its client"):
            connection.execute(
                "UPDATE agency_appointments SET project_id=? WHERE id=?",
                (calendar_env["other_project_id"],"valid-appointment"),
            )
    finally:
        connection.close()


def test_appointment_requires_timezone_and_valid_interval(client, calendar_env):
    base = {
        "client_id": calendar_env["client_id"], "title": "Review",
        "start_at": "2027-03-01T10:00:00", "end_at": "2027-03-01T11:00:00",
    }
    assert client.post("/api/agency/appointments", json=base).status_code == 400
    assert client.post("/api/agency/appointments", json={
        **base, "start_at": "2027-03-01T11:00:00Z", "end_at": "2027-03-01T10:00:00Z"
    }).status_code == 400
    assert client.post("/api/agency/appointments", json={
        **base, "start_at": "2027-03-01T10:00:00Z", "end_at": "2027-03-03T11:00:00Z"
    }).status_code == 400
    assert client.patch("/api/agency/appointments/missing", json={
        "status": "completed"
    }).status_code == 404


def test_completed_appointment_does_not_block_a_new_plan(client, calendar_env):
    base = {
        "client_id": calendar_env["client_id"],
        "title": "Completed review",
        "start_at": "2027-03-01T10:00:00Z",
        "end_at": "2027-03-01T11:00:00Z",
    }
    first = client.post("/api/agency/appointments", json=base)
    assert first.status_code == 200
    appointment_id = first.json()["id"]
    assert client.patch(f"/api/agency/appointments/{appointment_id}", json={
        "status": "completed"
    }).status_code == 200
    second = client.post("/api/agency/appointments", json={
        **base, "title": "Replacement plan"
    })
    assert second.status_code == 200


@pytest.mark.parametrize("bad_id", [" client ", "x" * 65, 123, "client/other"])
def test_appointment_rejects_malformed_client_identity(client, calendar_env, bad_id):
    payload = {
        "client_id": bad_id,
        "title": "Review",
        "start_at": "2027-03-01T10:00:00Z",
        "end_at": "2027-03-01T11:00:00Z",
    }
    assert client.post("/api/agency/appointments", json=payload).status_code == 400
    # Query parameters arrive as text over HTTP; an integer supplied by the test
    # client is serialized as "123", which is a syntactically valid opaque ID.
    if isinstance(bad_id, int):
        assert client.get("/api/agency/appointments", params={"client_id": bad_id}).status_code == 200
    else:
        assert client.get("/api/agency/appointments", params={"client_id": bad_id}).status_code == 400


@pytest.mark.parametrize("bad_id", [" " + "x", "x" * 65, 123, "project/other"])
def test_appointment_rejects_malformed_project_identity(client, calendar_env, bad_id):
    payload = {
        "client_id": calendar_env["client_id"],
        "project_id": bad_id,
        "title": "Review",
        "start_at": "2027-03-01T10:00:00Z",
        "end_at": "2027-03-01T11:00:00Z",
    }
    assert client.post("/api/agency/appointments", json=payload).status_code == 400


@pytest.mark.parametrize(
    ("bad_id", "expected_status"),
    [(" appointment ", 400), ("x" * 65, 400), ("appointment/other", 404)],
)
def test_appointment_rejects_malformed_appointment_identity(client, bad_id, expected_status):
    response = client.patch(f"/api/agency/appointments/{bad_id}", json={"status": "cancelled"})
    # A slash creates a different URL path and is rejected by routing before the handler.
    assert response.status_code == expected_status


@pytest.mark.parametrize("bad_time", [
    " 2027-03-01T10:00:00Z",
    "2027-03-01T10:00:00Z ",
    "2027-03-01T10:00:00Ztrailing",
    "x" * 65,
    123,
])
def test_appointment_rejects_unmodified_datetime_violations(client, calendar_env, bad_time):
    payload = {
        "client_id": calendar_env["client_id"],
        "title": "Review",
        "start_at": bad_time,
        "end_at": "2027-03-01T11:00:00Z",
    }
    assert client.post("/api/agency/appointments", json=payload).status_code == 400


@pytest.mark.parametrize("bad_status", ["plannedgarbage", " planned", "cancelled" + "x" * 30, 1, None])
def test_appointment_status_is_not_trimmed_or_truncated(client, calendar_env, bad_status):
    created = client.post("/api/agency/appointments", json={
        "client_id": calendar_env["client_id"],
        "title": "Status validation",
        "start_at": "2027-03-01T10:00:00Z",
        "end_at": "2027-03-01T11:00:00Z",
    })
    assert created.status_code == 200
    response = client.patch(
        f"/api/agency/appointments/{created.json()['id']}",
        json={"status": bad_status},
    )
    assert response.status_code == 400
