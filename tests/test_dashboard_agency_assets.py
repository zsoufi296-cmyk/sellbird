"""Protected API tests for client-scoped local agency assets."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_assets as assets
import sellbird.agency_advanced as advanced
import sellbird.agency_calendar as calendar
import sellbird.agency_finance as finance
import sellbird.dashboard as dash
from sellbird.models.client import Client
from sellbird.models.company import Company
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"
PNG = b"\x89PNG\r\n\x1a\n" + b"test-image-bytes"


@pytest.fixture
def asset_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(advanced, "DB", database)
    monkeypatch.setattr(calendar, "DB", database)
    monkeypatch.setattr(finance, "DB", database)
    monkeypatch.setattr(assets, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        company = await state.add_company(Company(name="Asset Test", domain="asset.example"))
        client_id = await state.add_client(Client(company_id=company, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Brand site"))
        other_company = await state.add_company(Company(name="Other Client", domain="other.example"))
        other_client_id = await state.add_client(Client(company_id=other_company, status="active"))
        other_project_id = await state.add_project(Project(client_id=other_client_id, name="Other site"))
        return client_id, project_id, other_client_id, other_project_id

    client_id, project_id, other_client_id, other_project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id": client_id, "project_id": project_id,
            "other_client_id": other_client_id, "other_project_id": other_project_id}


@pytest.fixture
def client(asset_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {asset_env['token']}"},
    ) as test:
        yield test


def test_asset_upload_list_and_download_are_client_scoped(client, asset_env):
    uploaded = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["project_id"],
    }, files={"file": ("brand-logo.png", PNG, "image/png")})
    assert uploaded.status_code == 200
    asset = uploaded.json()["asset"]
    assert asset["media_type"] == "image/png"
    assert asset["size_bytes"] == len(PNG)

    listed = client.get("/api/agency/assets?client_id=" + asset_env["client_id"])
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == asset["id"]

    downloaded = client.get(f"/api/agency/assets/{asset['id']}/download")
    assert downloaded.status_code == 200
    assert downloaded.content == PNG
    assert "attachment" in downloaded.headers.get("content-disposition", "")

    other_list = client.get("/api/agency/assets?client_id=" + asset_env["other_client_id"])
    assert other_list.json()["items"] == []
    mismatch = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["other_project_id"],
    }, files={"file": ("wrong-owner.png", PNG, "image/png")})
    assert mismatch.status_code == 400


def test_asset_upload_rejects_unsupported_or_mislabelled_files(client, asset_env):
    unsupported = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
    }, files={"file": ("logo.svg", b"<svg/>", "image/svg+xml")})
    assert unsupported.status_code == 415

    mislabelled = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
    }, files={"file": ("fake.png", b"not-a-png", "image/png")})
    assert mislabelled.status_code == 415

    oversized = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
    }, files={"file": ("large.pdf", b"%PDF-" + b"x" * (8 * 1024 * 1024 + 1), "application/pdf")})
    assert oversized.status_code == 413


def test_uploaded_asset_is_attached_only_to_its_exact_work_run(client,asset_env):
    service=client.post("/api/agency/services",json={
        "name":"Brand asset handling","category":"Delivery","currency":"USD","price_minor":5000,
    })
    assert service.status_code==200
    service_id=service.json()["item"]["id"]

    def assignment(client_id,project_id):
        result=client.post("/api/agency/client-services",json={
            "client_id":client_id,"project_id":project_id,"service_id":service_id,
        })
        assert result.status_code==200,result.text
        return result.json()["item"]["id"]

    assignment_a=assignment(asset_env["client_id"],asset_env["project_id"])
    assignment_b=assignment(asset_env["other_client_id"],asset_env["other_project_id"])

    def run(client_id,project_id,assignment_id,title):
        result=client.post("/api/agency/work-runs",json={
            "client_id":client_id,"project_id":project_id,"client_service_id":assignment_id,
            "run_type":"delivery","title":title,
        })
        assert result.status_code==200,result.text
        return result.json()["run"]["id"]

    run_a=run(asset_env["client_id"],asset_env["project_id"],assignment_a,"Client A asset run")
    run_b=run(asset_env["other_client_id"],asset_env["other_project_id"],assignment_b,"Client B asset run")

    wrong=client.post("/api/agency/assets",data={
        "client_id":asset_env["client_id"],"run_id":run_b,
    },files={"file":("wrong-owner.png",PNG,"image/png")})
    assert wrong.status_code==400

    uploaded=client.post("/api/agency/assets",data={
        "client_id":asset_env["client_id"],"run_id":run_a,
    },files={"file":("client-a-brief.png",PNG,"image/png")})
    assert uploaded.status_code==200,uploaded.text
    asset=uploaded.json()["asset"]
    assert asset["project_id"]==asset_env["project_id"]
    assert asset["run_id"]==run_a
    assert asset["artifact_id"]

    artifact_list=client.get(f"/api/agency/work-runs/{run_a}/artifacts").json()["items"]
    assert len(artifact_list)==1
    assert artifact_list[0]["artifact_type"]=="attachment"
    assert artifact_list[0]["record_id"]==asset["id"]
    assert client.get(f"/api/agency/work-runs/{run_b}/artifacts").json()["items"]==[]
