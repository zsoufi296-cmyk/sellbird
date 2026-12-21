"""Protected API tests for internal agency invoice drafts and summaries."""
import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_advanced as advanced
import sellbird.agency_finance as finance
import sellbird.dashboard as dash
from sellbird.models.client import Client
from sellbird.models.company import Company
from sellbird.models.project import Project
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def finance_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(advanced, "DB", database)
    monkeypatch.setattr(finance, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        company = await state.add_company(Company(name="Finance Test", domain="finance.example"))
        client_id = await state.add_client(Client(company_id=company, status="active"))
        project_id = await state.add_project(Project(client_id=client_id, name="Website"))
        second_project_id = await state.add_project(Project(client_id=client_id, name="Automation"))
        return client_id, project_id, second_project_id

    client_id, project_id, second_project_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "client_id": client_id, "project_id": project_id,
            "second_project_id": second_project_id}


@pytest.fixture
def client(finance_env):
    with TestClient(
        dash.app,
        base_url=ORIGIN,
        headers={"Authorization": f"Bearer {finance_env['token']}"},
    ) as test:
        yield test


def test_invoice_draft_and_finance_summary(client, finance_env):
    created = client.post("/api/agency/invoices", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Website delivery",
        "currency": "USD",
        "items": [
            {"description": "Design", "quantity": 1, "unit_price_minor": 120000},
            {"description": "Development", "quantity": 2, "unit_price_minor": 80000},
        ],
        "tax_amount": "20.00",
        "issue_date": "2027-02-01",
        "due_date": "2027-03-01",
    })
    assert created.status_code == 200
    body = created.json()
    assert body["status"] == "draft"
    assert body["subtotal_minor"] == 280000
    assert body["tax_minor"] == 2000
    assert body["total_minor"] == 282000

    listed = client.get("/api/agency/invoices?client_id=" + finance_env["client_id"])
    assert listed.status_code == 200
    assert listed.json()["items"][0]["invoice_number"] == body["invoice_number"]
    assert listed.json()["items"][0]["issue_date"] == "2027-02-01"
    assert listed.json()["items"][0]["due_date"] == "2027-03-01"

    invoice_id = body["id"]
    approved = client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "approved"})
    assert approved.json()["status"] == "approved"
    summary = client.get("/api/agency/finance/summary").json()["currencies"]
    assert summary == [{
        "currency": "USD", "invoice_count": 1, "draft_count": 0,
        "outstanding_count": 1, "paid_count": 0, "void_count": 0,
        "outstanding_minor": 282000, "paid_minor": 0,
    }]

    paid = client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "paid"})
    assert paid.json()["status"] == "paid"
    assert client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "draft"}).status_code == 400
    assert client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "void"}).status_code == 400


def test_invoice_validation_and_client_project_ownership(client, finance_env):
    base = {
        "client_id": finance_env["client_id"], "project_id": finance_env["project_id"],
        "title": "Invalid test",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
    }
    assert client.post("/api/agency/invoices", json={**base, "items": []}).status_code == 400
    assert client.post("/api/agency/invoices", json={**base, "due_date": "tomorrow"}).status_code == 400
    assert client.post("/api/agency/invoices", json={
        **base, "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 1.5}]
    }).status_code == 400
    assert client.post("/api/agency/invoices", json={
        **base, "proposal_id": "missing"
    }).status_code == 404
    assert client.post("/api/agency/invoices", json={
        **base, "client_id": "missing"
    }).status_code == 404
    assert client.patch("/api/agency/invoices/missing", json={"status": "paid"}).status_code == 404
    assert client.get("/api/agency/invoices?status=unknown").status_code == 400


def test_invoice_requires_a_project_belonging_to_the_client(client, finance_env):
    base = {
        "client_id": finance_env["client_id"],
        "title": "Project-scoped invoice",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
    }
    missing = client.post("/api/agency/invoices", json=base)
    assert missing.status_code == 400
    assert "project_id is required" in missing.json()["error"]

    wrong_project = client.post("/api/agency/invoices", json={
        **base, "project_id": "not-this-clients-project",
    })
    assert wrong_project.status_code == 404


def test_invoice_due_date_cannot_precede_issue_date(client, finance_env):
    response = client.post("/api/agency/invoices", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Date validation",
        "issue_date": "2027-04-02",
        "due_date": "2027-04-01",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
    })
    assert response.status_code == 400
    assert "earlier than issue_date" in response.json()["error"]


def test_invoice_cannot_skip_approval_or_reopen_void(client, finance_env):
    created = client.post("/api/agency/invoices", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Lifecycle",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
    }).json()
    invoice_id = created["id"]
    assert client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "paid"}).status_code == 400
    assert client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "void"}).status_code == 200
    assert client.patch(f"/api/agency/invoices/{invoice_id}", json={"status": "draft"}).status_code == 400



@pytest.mark.parametrize("bad_date", [
    "2027-04-02garbage",
    "2027-04-02extra",
    "2027-04-020",
    "2027-02-30",
    " 2027-04-02",
    "2027-04-02 ",
    " ",
])
@pytest.mark.parametrize("date_field", ["issue_date", "due_date"])
def test_invoice_rejects_noncanonical_or_trailing_date_data(client, finance_env, bad_date, date_field):
    payload = {
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Strict date validation",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
        date_field: bad_date,
    }
    response = client.post("/api/agency/invoices", json=payload)
    assert response.status_code == 400


def test_invoice_rejects_proposal_from_another_project_of_same_client(client, finance_env):
    proposal = client.post("/api/agency/proposals", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["second_project_id"],
        "title": "Automation proposal",
        "currency": "USD",
        "items": [{"description": "Automation setup", "quantity": 1, "unit_price_minor": 100}],
    })
    assert proposal.status_code == 200

    invoice = client.post("/api/agency/invoices", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "proposal_id": proposal.json()["id"],
        "title": "Website invoice",
        "currency": "USD",
        "items": [{"description": "Website work", "quantity": 1, "unit_price_minor": 100}],
    })
    assert invoice.status_code == 400
    assert "proposal must belong to the invoice project" in invoice.json()["error"]

    valid_invoice = client.post("/api/agency/invoices", json={
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Unlinked website invoice",
        "currency": "USD",
        "items": [{"description": "Website work", "quantity": 1, "unit_price_minor": 100}],
    })
    assert valid_invoice.status_code == 200
    connection = sqlite3.connect(finance.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="invoice proposal must belong to the same client project"):
            connection.execute(
                "UPDATE agency_invoices SET proposal_id=? WHERE id=?",
                (proposal.json()["id"], valid_invoice.json()["id"]),
            )
    finally:
        connection.close()


def test_invoice_rejects_overlong_ownership_identifiers(client, finance_env):
    base = {
        "client_id": finance_env["client_id"],
        "project_id": finance_env["project_id"],
        "title": "Strict ownership IDs",
        "items": [{"description": "Work", "quantity": 1, "unit_price_minor": 100}],
    }
    assert client.post("/api/agency/invoices", json={
        **base, "client_id": finance_env["client_id"] + "x" * 64,
    }).status_code == 400
    assert client.post("/api/agency/invoices", json={
        **base, "project_id": finance_env["project_id"] + "x" * 64,
    }).status_code == 400


def test_invoice_list_rejects_overlong_ownership_identifiers(client, finance_env):
    bad_client = client.get(
        "/api/agency/invoices?client_id=" + finance_env["client_id"] + "x" * 64
    )
    assert bad_client.status_code == 400
    assert "client_id" in bad_client.json()["error"]

    bad_project = client.get(
        "/api/agency/invoices?project_id=" + finance_env["project_id"] + "x" * 64
    )
    assert bad_project.status_code == 400
    assert "project_id" in bad_project.json()["error"]
