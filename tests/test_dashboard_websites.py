"""Persistence and protected API tests for project-owned website drafts."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.website import Website, WebsiteVersion
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def website_env(tmp_path, monkeypatch):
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
def client(website_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {website_env['token']}"},
    ) as test_client:
        yield test_client


@pytest.mark.asyncio
async def test_website_versions_are_immutable_and_ordered(tmp_path):
    state = StateManager(db_path=str(tmp_path / "websites.db"))
    await state.init_db()
    company_id = await state.add_company(Company(name="Acme", domain="acme.example"))
    client_id = await state.add_client(Client(company_id=company_id))
    project_id = await state.add_project(Project(client_id=client_id, name="Website build"))
    website_id = await state.create_website(
        Website(project_id=project_id, name="Acme website"),
        {"pages": [{"name": "Home", "component": {"type": "wrapper"}}]},
    )
    v2 = await state.add_website_version(
        website_id, {"pages": [{"name": "Home", "component": {"type": "hero"}}]},
        "Added a hero section",
    )
    assert v2["version"] == 2
    versions = await state.get_website_versions(website_id)
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["project_data"]["pages"][0]["component"]["type"] == "hero"
    assert versions[1]["project_data"]["pages"][0]["component"]["type"] == "wrapper"
    assert (await state.get_website(website_id))["current_version"] == 2


def test_website_api_create_list_and_append_version(client, website_env):
    created = client.post("/api/agency/websites", json={
        "project_id": website_env["project_id"],
        "name": "Acme marketing site",
        "slug": "acme-marketing",
        "project_data": {"pages": [{"name": "Home"}]},
    })
    assert created.status_code == 201
    website = created.json()["website"]
    assert website["project_name"] == "Website build"
    assert website["current_version"] == 1

    listed = client.get("/api/agency/websites?project_id=" + website_env["project_id"])
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [website["id"]]

    saved = client.post(f"/api/agency/websites/{website['id']}/versions", json={
        "project_data": {"pages": [{"name": "Home", "content": "Updated"}]},
        "change_note": "Updated home page",
    })
    assert saved.status_code == 201
    assert saved.json()["version"]["version"] == 2

    versions = client.get(f"/api/agency/websites/{website['id']}/versions")
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [2, 1]
    assert "project_data" not in versions.json()[0]

    exact = client.get(f"/api/agency/websites/{website['id']}/versions/1")
    assert exact.status_code == 200
    assert exact.json()["project_data"] == {"pages": [{"name": "Home"}]}
    assert client.get(f"/api/agency/websites/{website['id']}/versions/99").status_code == 404


def test_website_api_rejects_invalid_or_unowned_records(client):
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "Orphan site",
    }).status_code == 404
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "",
    }).status_code == 400
    assert client.post("/api/agency/websites", json={
        "project_id": "missing", "name": "Unsafe slug", "slug": "../bad",
    }).status_code == 400
    assert client.get("/api/agency/websites/not-real/versions").status_code == 404
    assert client.post("/api/agency/websites/not-real/versions", json={
        "project_data": {"pages": []},
    }).status_code == 404


def test_website_version_rejects_non_json_and_oversized_data():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        WebsiteVersion(website_id="site-1", project_data={"bad": object()})
    with pytest.raises(ValidationError):
        WebsiteVersion(website_id="site-1", project_data={"html": "x" * 2_000_001})
