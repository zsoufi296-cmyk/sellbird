"""Protected API tests for the advanced internal agency workspace."""
import asyncio
import pytest
from fastapi.testclient import TestClient
import sellbird.dashboard as dash
import sellbird.agency_advanced as advanced
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN="http://127.0.0.1:5555"

@pytest.fixture
def advanced_env(tmp_path,monkeypatch):
    (tmp_path/"data").mkdir()
    database=tmp_path/"data"/"sellbird.db"
    monkeypatch.setattr(dash,"DB_PATH",database)
    monkeypatch.setattr(advanced,"DB",database)
    dash.token_store.configure(tmp_path/"data"/"dashboard-token")
    async def seed():
        state=StateManager(db_path=str(database))
        await state.init_db()
        company=await state.add_company(Company(name="Acme",domain="acme.example"))
        client_id=await state.add_client(Client(company_id=company,status="active"))
        project_id=await state.add_project(Project(client_id=client_id,name="Website build"))
        other_company=await state.add_company(Company(name="Other Client",domain="other.example"))
        other_client_id=await state.add_client(Client(company_id=other_company,status="active"))
        other_project_id=await state.add_project(Project(client_id=other_client_id,name="Other project"))
        return client_id,project_id,other_client_id,other_project_id
    client_id,project_id,other_client_id,other_project_id=asyncio.run(seed())
    return {"token":dash.token_store.get(),"client_id":client_id,"project_id":project_id,
            "other_client_id":other_client_id,"other_project_id":other_project_id}

@pytest.fixture
def client(advanced_env):
    with TestClient(dash.app,base_url=ORIGIN,headers={"Authorization":f"Bearer {advanced_env['token']}"}) as test:
        yield test

def test_advanced_agency_records_create_list_and_update(client,advanced_env):
    project=advanced_env["project_id"]
    client_id=advanced_env["client_id"]
    milestone=client.post("/api/agency/milestones",json={
        "project_id":project,"title":"Approve design","due_date":"2027-02-10"
    })
    assert milestone.status_code==200
    mid=milestone.json()["item"]["id"]
    assert client.patch(f"/api/agency/milestones/{mid}",json={"status":"done"}).json()["status"]=="done"
    assert client.get(f"/api/agency/milestones?project_id={project}").json()["items"][0]["status"]=="done"

    service=client.post("/api/agency/services",json={
        "name":"Website design","category":"Web","price_minor":150000,"currency":"USD"
    })
    assert service.status_code==200
    sid=service.json()["item"]["id"]
    assert client.patch(f"/api/agency/services/{sid}",json={"active":False}).json()["success"] is True
    assert client.get("/api/agency/services?active_only=true").json()["items"]==[]

    wrong_project=client.post("/api/agency/proposals",json={
        "client_id":client_id,"project_id":advanced_env["other_project_id"],"title":"Wrong project",
        "items":[{"description":"Work","quantity":1,"unit_price_minor":100}]
    })
    assert wrong_project.status_code==400

    proposal=client.post("/api/agency/proposals",json={
        "client_id":client_id,"project_id":project,"title":"Website proposal",
        "items":[{"description":"Design and build","quantity":2,"unit_price_minor":150000,"service_id":sid}]
    })
    assert proposal.status_code==200
    assert proposal.json()["total_minor"]==300000
    pid=proposal.json()["id"]
    assert client.patch(f"/api/agency/proposals/{pid}",json={"status":"approved"}).json()["status"]=="approved"
    assert client.get("/api/agency/proposals?client_id="+client_id).json()["items"][0]["status"]=="approved"

    onboarding=client.post("/api/agency/onboarding",json={
        "client_id":client_id,"title":"Collect brand assets","description":"Logo and colours"
    })
    assert onboarding.status_code==200
    oid=onboarding.json()["item"]["id"]
    assert client.patch(f"/api/agency/onboarding/{oid}",json={"status":"done"}).json()["status"]=="done"
    assert client.get("/api/agency/onboarding?client_id="+client_id).json()["items"][0]["status"]=="done"

def test_advanced_agency_api_rejects_invalid_records(client,advanced_env):
    assert client.post("/api/agency/proposals",json={"client_id":advanced_env["client_id"],"title":"Fractional minor unit","items":[{"description":"Work","quantity":1,"unit_price_minor":1.5}]}).status_code==400
    assert client.post("/api/agency/proposals",json={"client_id":advanced_env["client_id"],"title":"NaN quantity","items":[{"description":"Work","quantity":"NaN","unit_price_minor":100}]}).status_code==400
    assert client.post("/api/agency/milestones",json={"project_id":"missing","title":"Orphan"}).status_code==404
    assert client.post("/api/agency/milestones",json={"project_id":advanced_env["project_id"],"title":"Bad date","due_date":"next week"}).status_code==400
    assert client.post("/api/agency/services",json={"name":"Bad service","price_minor":-1}).status_code==400
    assert client.post("/api/agency/services",json={"name":"Fractional service","price_minor":1.5}).status_code==400
    assert client.post("/api/agency/services",json={"name":"Boolean service","price_minor":True}).status_code==400
    assert client.post("/api/agency/services",json={"name":"Bad currency","currency":"€€€"}).status_code==400
    service=client.post("/api/agency/services",json={"name":"EUR service","currency":"EUR","price_minor":100})
    assert service.status_code==200
    sid=service.json()["item"]["id"]
    assert client.patch(f"/api/agency/services/{sid}",json={"active":"false"}).status_code==400
    mismatch=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],"title":"Currency mismatch",
        "items":[{"description":"Work","unit_price_minor":100,"service_id":sid}],
    })
    assert mismatch.status_code==400
    missing=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],"title":"Unknown service",
        "items":[{"description":"Work","unit_price_minor":100,"service_id":"missing"}],
    })
    assert missing.status_code==404
    assert client.post("/api/agency/proposals",json={"client_id":"missing","title":"No client","items":[{"description":"Line","unit_price_minor":100}]}).status_code==404
    assert client.post("/api/agency/onboarding",json={"client_id":"missing","title":"Orphan"}).status_code==404
    assert client.patch("/api/agency/milestones/missing",json={"status":"done"}).status_code==404
