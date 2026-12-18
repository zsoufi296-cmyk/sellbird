"""Persistence and protected API tests for agency delivery projects."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def project_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", db)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(db))
        await state.init_db()
        company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
        client_id = await state.add_client(Client(company_id=company_id, status="active"))
        return client_id

    client_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id": client_id}


@pytest.fixture
def client(project_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {project_env['token']}"},
    ) as test_client:
        yield test_client


@pytest.mark.asyncio
async def test_project_persistence_lifecycle(tmp_path):
    state = StateManager(db_path=str(tmp_path / "projects.db"))
    await state.init_db()
    company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
    client_id = await state.add_client(Client(company_id=company_id))
    project_id = await state.add_project(Project(
        client_id=client_id, name="Website redesign", status="planning",
        description="Build a new marketing site",
    ))
    project = await state.get_project(project_id)
    assert project["company_name"] == "Acme"
    assert project["name"] == "Website redesign"
    updated = await state.update_project(
        project_id, status="active", due_date="2027-02-01", notes="Assets received"
    )
    assert updated["status"] == "active"
    assert updated["due_date"] == "2027-02-01"
    assert updated["notes"] == "Assets received"
    assert [p["id"] for p in await state.list_projects(status="active")] == [project_id]


def test_project_api_create_list_update(client, project_env):
    created = client.post("/api/agency/projects", json={
        "client_id": project_env["client_id"],
        "name": "Website redesign",
        "description": "New marketing website",
        "status": "planning",
        "due_date": "2027-02-01",
    })
    assert created.status_code == 201
    project = created.json()["project"]
    assert project["company_name"] == "Acme"
    assert project["name"] == "Website redesign"

    listed = client.get("/api/agency/projects?status=planning")
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()] == [project["id"]]

    updated = client.patch(f"/api/agency/projects/{project['id']}", json={
        "status": "active",
        "notes": "Kickoff completed",
    })
    assert updated.status_code == 200
    assert updated.json()["project"]["status"] == "active"
    assert updated.json()["project"]["notes"] == "Kickoff completed"


def test_project_api_rejects_invalid_input(client):
    assert client.post("/api/agency/projects", json={
        "client_id": "missing", "name": "Test",
    }).status_code == 404
    assert client.post("/api/agency/projects", json={
        "client_id": "missing", "name": "",
    }).status_code == 400
    assert client.get("/api/agency/projects?status=autopilot").status_code == 400
    assert client.post("/api/agency/projects", json={
        "client_id": "valid-client-placeholder", "name": "Bad date",
        "due_date": "next Tuesday",
    }).status_code == 400
    assert client.patch("/api/agency/projects/missing", json={
        "status": "active",
    }).status_code == 404


def test_project_model_rejects_unknown_status():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Project(client_id="client-1", name="Test", status="autopilot")
    with pytest.raises(ValidationError):
        Project(client_id="client-1", name="Test", due_date="next Tuesday")
