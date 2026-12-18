"""Evidence-led agency acquisition API tests. All company data is fictional."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_acquisition as acquisition
import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


@pytest.fixture
def acquisition_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(acquisition, "DB", database)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def seed():
        state = StateManager(db_path=str(database))
        await state.init_db()
        return await state.add_company(Company(
            name="Existing Fictional Studio", domain="existing.example",
            website="https://existing.example", industry="Consulting"
        ))

    company_id = asyncio.run(seed())
    return {"token": dash.token_store.get(), "company_id": company_id}


@pytest.fixture
def client(acquisition_env):
    with TestClient(
        dash.app, base_url=ORIGIN,
        headers={"Authorization": f"Bearer {acquisition_env['token']}"},
    ) as test:
        yield test


def test_import_deduplicates_by_domain_and_updates_existing_company(client):
    payload = {"source": "manual_test", "leads": [
        {"name": "Fictional Studio", "website": "https://new.example/path", "industry": "Real Estate"},
        {"name": "Fictional Studio Updated", "domain": "NEW.EXAMPLE", "location": "London"},
    ]}
    response = client.post("/api/agency/leads/import", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["seen"] == 2
    assert data["added"] == 1
    assert data["updated"] == 1
    leads = client.get("/api/agency/leads?q=Fictional").json()["items"]
    assert len(leads) == 1
    assert leads[0]["name"] == "Fictional Studio Updated"
    assert leads[0]["domain"] == "new.example"


def test_observations_are_provenance_aware_and_feed_explainable_scoring(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    response = client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "booking_missing", "value_text": "No booking flow found on contact page",
        "source_name": "manual_review", "evidence_url": "https://existing.example/contact",
        "confidence": 0.92,
    })
    assert response.status_code == 200
    observations = client.get(f"/api/agency/leads/{company_id}/observations").json()["items"]
    assert observations[0]["evidence_url"] == "https://existing.example/contact"
    assert observations[0]["confidence"] == pytest.approx(0.92)

    result = client.post(f"/api/agency/leads/{company_id}/evaluate").json()
    assert result["decision"] in {"accept", "review", "reject"}
    assert result["score"] >= 0
    assert any(reason["rule"] == "verified_pain_signals" for reason in result["reasons"])
    assert "not permission to contact" in result["note"]


def test_audit_records_evidence_but_does_not_fetch_the_site(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    response = client.post(f"/api/agency/leads/{company_id}/audits", json={
        "website": "https://existing.example",
        "score": 42,
        "summary": "Fictional audit evidence",
        "findings": [{"category": "conversion", "severity": "high",
                      "title": "No booking CTA", "detail": "No booking action was found."}],
        "evidence": [{"url": "https://existing.example/contact", "description": "Contact page review"}],
    })
    assert response.status_code == 200
    audit = client.get(f"/api/agency/leads/{company_id}/audits").json()["items"][0]
    assert audit["score"] == 42
    assert audit["findings"][0]["title"] == "No booking CTA"
    assert "does not crawl" in response.json()["note"]


def test_cost_control_groups_currency_and_rejects_invalid_values(client):
    good = client.post("/api/agency/discovery/costs", json={
        "provider": "manual", "operation": "sample_lookup", "amount": "0.25", "currency": "USD"
    })
    assert good.status_code == 200
    bad = client.post("/api/agency/discovery/costs", json={
        "operation": "bad", "amount": "NaN", "currency": "USD"
    })
    assert bad.status_code == 400
    summary = client.get("/api/agency/discovery/summary").json()
    assert summary["costs_by_currency"][0]["currency"] == "USD"
    assert summary["costs_by_currency"][0]["amount_micros"] == 250000


def test_import_rejects_invalid_website_without_partial_writes(client):
    response = client.post("/api/agency/leads/import", json={"leads": [
        {"name": "Valid Fictional Company", "website": "https://valid.example"},
        {"name": "Invalid Fictional Company", "website": "file:///etc/passwd"},
    ]})
    assert response.status_code == 400
    assert client.get("/api/agency/leads?q=Valid").json()["total"] == 0


def test_acquisition_endpoints_require_dashboard_auth():
    with TestClient(dash.app, base_url=ORIGIN) as unauthenticated:
        response = unauthenticated.get("/api/agency/leads")
    assert response.status_code in {401, 403}
