"""Protected API tests for client-scoped local agency assets."""
import asyncio
import sqlite3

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
    connection = sqlite3.connect(assets.DB)
    try:
        stored_name = connection.execute(
            "SELECT stored_name FROM agency_assets WHERE id=?", (asset["id"],)
        ).fetchone()[0]
    finally:
        connection.close()
    assert stored_name.startswith(asset_env["project_id"] + "/")
    assert (assets._asset_root() / asset_env["client_id"] / stored_name).is_file()

    listed = client.get("/api/agency/assets?client_id=" + asset_env["client_id"] + "&project_id=" + asset_env["project_id"])
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == asset["id"]
    missing_project = client.get("/api/agency/assets?client_id=" + asset_env["client_id"])
    assert missing_project.status_code == 400
    malformed_client = client.get(
        "/api/agency/assets?client_id=" + asset_env["client_id"] + "x" * 64
        + "&project_id=" + asset_env["project_id"]
    )
    assert malformed_client.status_code == 400
    malformed_project = client.get(
        "/api/agency/assets?client_id=" + asset_env["client_id"]
        + "&project_id=" + asset_env["project_id"] + "x" * 64
    )
    assert malformed_project.status_code == 400
    wrong_project = client.get(
        "/api/agency/assets?client_id=" + asset_env["client_id"] +
        "&project_id=" + asset_env["other_project_id"]
    )
    assert wrong_project.status_code == 400

    downloaded = client.get(f"/api/agency/assets/{asset['id']}/download")
    assert downloaded.status_code == 200
    assert downloaded.content == PNG
    assert "attachment" in downloaded.headers.get("content-disposition", "")

    other_list = client.get("/api/agency/assets?client_id=" + asset_env["other_client_id"] + "&project_id=" + asset_env["other_project_id"])
    assert other_list.json()["items"] == []
    mismatch = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["other_project_id"],
    }, files={"file": ("wrong-owner.png", PNG, "image/png")})
    assert mismatch.status_code == 400


def test_asset_database_trigger_rejects_cross_client_project(client, asset_env):
    assert client.get("/api/agency/assets?client_id=" + asset_env["client_id"]).status_code == 400
    assert client.get("/api/agency/assets?client_id=" + asset_env["client_id"] + "&project_id=" + asset_env["project_id"]).status_code == 200
    connection=sqlite3.connect(assets.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="asset project must belong to its client"):
            connection.execute(
                """INSERT INTO agency_assets
                   (id,client_id,project_id,original_name,stored_name,media_type,size_bytes,sha256,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                ("cross-client-asset",asset_env["client_id"],asset_env["other_project_id"],
                 "bad.png","cross-client-asset.png","image/png",len(PNG),"0"*64,"now"),
            )
        connection.execute(
            """INSERT INTO agency_assets
               (id,client_id,project_id,original_name,stored_name,media_type,size_bytes,sha256,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("valid-asset",asset_env["client_id"],asset_env["project_id"],
             "valid.png","valid-asset.png","image/png",len(PNG),"0"*64,"now"),
        )
        with pytest.raises(sqlite3.IntegrityError,match="asset must reference a project"):
            connection.execute(
                """INSERT INTO agency_assets
                   (id,client_id,project_id,original_name,stored_name,media_type,size_bytes,sha256,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                ("unscoped-asset",asset_env["client_id"],None,
                 "unscoped.png","unscoped.png","image/png",len(PNG),"0"*64,"now"),
            )
        with pytest.raises(sqlite3.IntegrityError,match="asset project must belong to its client"):
            connection.execute(
                "UPDATE agency_assets SET project_id=? WHERE id=?",
                (asset_env["other_project_id"],"valid-asset"),
            )
    finally:
        connection.close()


def test_asset_download_rejects_modified_or_corrupt_content(client, asset_env):
    uploaded = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["project_id"],
    }, files={"file": ("brand-logo.png", PNG, "image/png")})
    assert uploaded.status_code == 200
    asset_id = uploaded.json()["asset"]["id"]

    connection = sqlite3.connect(assets.DB)
    try:
        row = connection.execute(
            "SELECT client_id,stored_name FROM agency_assets WHERE id=?", (asset_id,)
        ).fetchone()
    finally:
        connection.close()
    stored_path = assets._asset_root() / row[0] / row[1]
    stored_path.write_bytes(PNG + b"tampered")

    response = client.get(f"/api/agency/assets/{asset_id}/download")
    assert response.status_code == 409
    assert "integrity" in response.json()["message"].lower()



def test_asset_upload_requires_project_scope(client, asset_env):
    response = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
    }, files={"file": ("brand-logo.png", PNG, "image/png")})
    assert response.status_code == 400
    assert "project_id" in response.json()["message"]


def test_asset_upload_rejects_unsupported_or_mislabelled_files(client, asset_env):
    unsupported = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["project_id"],
    }, files={"file": ("logo.svg", b"<svg/>", "image/svg+xml")})
    assert unsupported.status_code == 415

    mislabelled = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["project_id"],
    }, files={"file": ("fake.png", b"not-a-png", "image/png")})
    assert mislabelled.status_code == 415

    oversized = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"],
        "project_id": asset_env["project_id"],
    }, files={"file": ("large.pdf", b"%PDF-" + b"x" * (8 * 1024 * 1024 + 1), "application/pdf")})
    assert oversized.status_code == 413


def test_asset_upload_rejects_overlong_ownership_identifiers(client, asset_env):
    response = client.post("/api/agency/assets", data={
        "client_id": asset_env["client_id"] + "x" * 64,
        "project_id": asset_env["project_id"],
    }, files={"file": ("brand-logo.png", PNG, "image/png")})
    assert response.status_code == 400
    assert "client_id" in response.json()["message"]
