"""Persistence and protected API tests for agency project tasks."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.task import AgencyTask
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def task_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", db)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(db))
        await state.init_db()
        company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
        client_id = await state.add_client(Client(company_id=company_id, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Website build"))
        return project_id

    project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "project_id": project_id}


@pytest.fixture
def client(task_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {task_env['token']}"},
    ) as test_client:
        yield test_client


@pytest.mark.asyncio
async def test_task_persistence_and_priority_order(tmp_path):
    state = StateManager(db_path=str(tmp_path / "tasks.db"))
    await state.init_db()
    company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
    client_id = await state.add_client(Client(company_id=company_id))
    project_id = await state.add_project(Project(client_id=client_id, name="Site build"))
    normal_id = await state.add_agency_task(AgencyTask(
        project_id=project_id, title="Write page copy", priority="normal"
    ))
    urgent_id = await state.add_agency_task(AgencyTask(
        project_id=project_id, title="Fix launch blocker", priority="urgent",
        due_date="2027-01-15"
    ))
    tasks = await state.list_agency_tasks(project_id=project_id)
    assert [task["id"] for task in tasks] == [urgent_id, normal_id]
    updated = await state.update_agency_task(
        urgent_id, status="in_progress", assigned_to="Agency operator",
        notes="Waiting for approved content",
    )
    assert updated["status"] == "in_progress"
    assert updated["assigned_to"] == "Agency operator"


def test_task_api_create_list_update(client, task_env):
    created = client.post("/api/agency/tasks", json={
        "project_id": task_env["project_id"],
        "title": "Build home page",
        "description": "Create the first page",
        "priority": "high",
        "due_date": "2027-01-15",
        "assigned_to": "Designer",
    })
    assert created.status_code == 201
    task = created.json()["task"]
    assert task["project_name"] == "Website build"
    assert task["company_name"] == "Acme"
    assert task["priority"] == "high"

    listed = client.get("/api/agency/tasks?project_id=" + task_env["project_id"])
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [task["id"]]

    updated = client.patch(f"/api/agency/tasks/{task['id']}", json={
        "status": "done", "notes": "Reviewed internally",
    })
    assert updated.status_code == 200
    assert updated.json()["task"]["status"] == "done"
    assert updated.json()["task"]["notes"] == "Reviewed internally"


def test_task_api_rejects_invalid_input(client, task_env):
    assert client.post("/api/agency/tasks", json={
        "project_id": "missing", "title": "Orphan task",
    }).status_code == 404
    assert client.post("/api/agency/tasks", json={
        "project_id": task_env["project_id"], "title": "",
    }).status_code == 400
    assert client.post("/api/agency/tasks", json={
        "project_id": task_env["project_id"], "title": "Bad priority",
        "priority": "emergency",
    }).status_code == 400
    assert client.post("/api/agency/tasks", json={
        "project_id": task_env["project_id"], "title": "Bad date",
        "due_date": "tomorrow",
    }).status_code == 400
    assert client.patch("/api/agency/tasks/missing", json={
        "status": "done",
    }).status_code == 404
    assert client.get("/api/agency/tasks?status=autopilot").status_code == 400
