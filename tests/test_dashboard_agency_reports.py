"""Read-only operational overview tests for the agency workspace."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_advanced as advanced
import sellbird.agency_calendar as calendar
import sellbird.agency_finance as finance
import sellbird.agency_reports as reports
import sellbird.dashboard as dash
from sellbird.models.client import Client
from sellbird.models.company import Company
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def report_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(advanced, "DB", database)
    monkeypatch.setattr(calendar, "DB", database)
    monkeypatch.setattr(finance, "DB", database)
    monkeypatch.setattr(reports, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        company_id = await state.add_company(Company(name="Report Test", domain="report.example"))
        client_id = await state.add_client(Client(company_id=company_id, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Report project"))
        return client_id, project_id

    client_id, project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id": client_id, "project_id": project_id}


@pytest.fixture
def client(report_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {report_env['token']}"},
    ) as test:
        yield test


def test_agency_overview_reports_counts_and_currency_separately(client, report_env):
    response = client.get("/api/agency/reports/overview")
    assert response.status_code == 200
    data = response.json()
    assert data["totals"]["clients"] == 1
    assert data["totals"]["projects"] == 1
    assert data["by_status"]["clients"] == {"active": 1}
    assert data["by_status"]["projects"] == {"planning": 1}
    assert data["totals"]["overdue_tasks"] == 0
    assert data["invoice_totals_by_currency"] == []
    assert "no external systems" in data["note"]
