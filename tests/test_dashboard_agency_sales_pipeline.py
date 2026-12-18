"""Company-level manual sales pipeline tests; no outbound actions."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
import sellbird.agency_sales_pipeline as pipeline
from sellbird.models.company import Company
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def pipeline_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(pipeline, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        return await state.add_company(Company(
            name="Pipeline Test Studio", domain="pipeline.example",
            website="https://pipeline.example", industry="Consulting"
        ))

    return {"token": dash.token_store.get(), "company_id": asyncio.run(seed())}


@pytest.fixture
def client(pipeline_env):
    with TestClient(
        dash.app, base_url=ORIGIN,
        headers={"Authorization": f"Bearer {pipeline_env['token']}"},
    ) as test:
        yield test


def test_manual_pipeline_transitions_and_immutable_history(client, pipeline_env):
    company_id = pipeline_env["company_id"]
    initial = client.get(f"/api/agency/leads/{company_id}/pipeline").json()
    assert initial["item"]["stage"] == "new_lead"
    assert initial["history"] == []

    created = client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage":"new_lead"})
    assert created.status_code == 200

    invalid = client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage":"won"})
    assert invalid.status_code == 409

    contacted = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage":"contacted", "next_action":"Review response manually",
        "next_action_at":"2026-12-20T10:00:00+01:00",
        "notes":"Operator-entered status only", "reason":"Manual update",
    })
    assert contacted.status_code == 200
    assert contacted.json()["next_action_at"] == "2026-12-20T09:00:00"

    interested = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage":"interested", "next_action":"Prepare discovery questions",
        "reason":"Prospect expressed interest",
    })
    assert interested.status_code == 200

    current = client.get(f"/api/agency/leads/{company_id}/pipeline").json()
    assert current["item"]["stage"] == "interested"
    assert [event["to_stage"] for event in current["history"]] == ["interested","contacted","new_lead"]
    assert "No communication" in interested.json()["note"]


def test_pipeline_list_filters_and_rejects_unknown_stages(client, pipeline_env):
    company_id = pipeline_env["company_id"]
    client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage":"new_lead"})
    result = client.get("/api/agency/pipeline?stage=new_lead")
    assert result.status_code == 200
    assert result.json()["items"][0]["company_id"] == company_id
    assert result.json()["counts"]["new_lead"] == 1
    assert client.get("/api/agency/pipeline?stage=sent").status_code == 400


def test_pipeline_requires_existing_company(client):
    response = client.put("/api/agency/leads/not-a-company/pipeline", json={"stage":"new_lead"})
    assert response.status_code == 404


def test_untracked_global_leads_appear_in_new_lead_stage(client, pipeline_env):
    result = client.get("/api/agency/pipeline?stage=new_lead")
    assert result.status_code == 200
    assert [item["company_id"] for item in result.json()["items"]] == [pipeline_env["company_id"]]
    assert result.json()["counts"]["new_lead"] == 1
