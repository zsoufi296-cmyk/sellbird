"""Protected dashboard API for the agency client workspace."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def client_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", db)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(db))
        await state.init_db()
        company_id = await state.add_company(
            Company(name="Acme Studio", domain="acme.example")
        )
        return company_id

    company_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "company_id": company_id}


@pytest.fixture
def client(client_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {client_env['token']}"},
    ) as test_client:
        yield test_client


def test_agency_client_api_create_list_and_update(client, client_env):
    created = client.post("/api/agency/clients", json={
        "company_id": client_env["company_id"],
        "status": "qualified",
        "notes": "Discovery call completed",
    })
    assert created.status_code == 201
    record = created.json()["client"]
    assert record["company_name"] == "Acme Studio"
    assert record["status"] == "qualified"

    duplicate = client.post("/api/agency/clients", json={
        "company_id": client_env["company_id"],
    })
    assert duplicate.status_code == 409

    listed = client.get("/api/agency/clients?status=qualified")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [record["id"]]

    updated = client.patch(f"/api/agency/clients/{record['id']}", json={
        "status": "active",
        "notes": "Project accepted",
    })
    assert updated.status_code == 200
    assert updated.json()["client"]["status"] == "active"
    assert updated.json()["client"]["notes"] == "Project accepted"


def test_agency_client_api_rejects_invalid_and_missing_data(client, client_env):
    assert client.post("/api/agency/clients", json={}).status_code == 400
    assert client.post("/api/agency/clients", json={
        "company_id": "x" * 65,
    }).status_code == 400
    assert client.post("/api/agency/clients", json={
        "company_id": " " + client_env["company_id"],
    }).status_code == 400
    assert client.post("/api/agency/clients", json={
        "company_id": client_env["company_id"] + "x" * 64,
    }).status_code == 400
    assert client.post("/api/agency/clients", json={
        "company_id": "not-a-company",
    }).status_code == 404
    assert client.get("/api/agency/clients?status=autopilot").status_code == 400
    assert client.patch("/api/agency/clients/missing", json={
        "status": "active",
    }).status_code == 404
    assert client.patch("/api/agency/clients/missing", json={}).status_code == 400


def test_agency_project_task_and_website_apis_reject_malformed_scope_ids(client, client_env):
    created = client.post("/api/agency/clients", json={
        "company_id": client_env["company_id"],
    })
    assert created.status_code == 201
    client_id = created.json()["client"]["id"]

    bad_project = client.post("/api/agency/projects", json={
        "client_id": client_id + "x" * 64,
        "name": "Must reject malformed client scope",
    })
    assert bad_project.status_code == 400

    project = client.post("/api/agency/projects", json={
        "client_id": client_id,
        "name": "Valid project",
    })
    assert project.status_code == 201
    project_id = project.json()["project"]["id"]

    bad_task = client.post("/api/agency/tasks", json={
        "project_id": project_id + "x" * 64,
        "title": "Must reject malformed project scope",
    })
    assert bad_task.status_code == 400

    bad_website = client.post("/api/agency/websites", json={
        "project_id": project_id + "x" * 64,
        "name": "Must reject malformed project scope",
        "slug": "bad-scope",
        "project_data": {"pages": []},
    })
    assert bad_website.status_code == 400

    bad_patch = client.patch(f"/api/agency/projects/{project_id}{'x' * 64}", json={
        "notes": "Must not match a truncated project ID",
    })
    assert bad_patch.status_code == 400


def test_agency_client_api_requires_dashboard_token(client_env):
    with TestClient(dash.app, base_url=ORIGIN) as locked:
        response = locked.get("/api/agency/clients")
    assert response.status_code in (401, 403)
