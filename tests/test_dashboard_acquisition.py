"""Tests for evidence-led acquisition records and deterministic qualification."""
import pytest
from fastapi.testclient import TestClient

import sellbird.acquisition as acquisition
import sellbird.dashboard as dash


@pytest.fixture
def api(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(acquisition, "DB", tmp_path / "data" / "acquisition.db")
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")
    with TestClient(
        dash.app,
        base_url="http://127.0.0.1:5555",
        headers={"Authorization": f"Bearer {dash.token_store.get()}"},
    ) as client:
        yield client


def test_lead_create_normalizes_domain_and_rejects_duplicate(api):
    first = api.post("/api/acquisition/leads", json={
        "company_name": "Example Co", "domain": "https://www.example.com/about",
        "country": "United States", "industry": "Real Estate",
    })
    assert first.status_code == 200
    assert api.get("/api/acquisition/leads").json()["items"][0]["domain"] == "www.example.com"
    duplicate = api.post("/api/acquisition/leads", json={
        "company_name": "Duplicate", "domain": "www.example.com",
    })
    assert duplicate.status_code == 409
    assert duplicate.json()["existing_lead_id"] == first.json()["id"]


def test_only_verified_observations_influence_score(api):
    lead = api.post("/api/acquisition/leads", json={
        "company_name": "Audit Target", "domain": "audit-target.example",
    }).json()
    url = f"/api/acquisition/leads/{lead['id']}/observations"
    unverified = api.post(url, json={
        "category": "website_gap", "claim": "No conversion path",
        "confidence": 0.9, "verification_status": "unverified",
    })
    assert unverified.status_code == 200
    assert unverified.json()["score"] == 0
    verified = api.post(url, json={
        "category": "website_gap", "claim": "No conversion path",
        "evidence": "Audit screenshot reference", "source_url": "https://audit.example/evidence",
        "confidence": 1, "verification_status": "verified",
    })
    assert verified.status_code == 200
    assert verified.json()["score"] == 25
    assert verified.json()["decision"] == "review"


def test_invalid_observation_and_manual_decision_are_validated(api):
    lead = api.post("/api/acquisition/leads", json={
        "company_name": "Validation Target", "domain": "validation.example",
    }).json()
    url = f"/api/acquisition/leads/{lead['id']}"
    bad = api.post(url + "/observations", json={
        "category": "booking_gap", "claim": "Missing booking",
        "confidence": 1.5, "verification_status": "verified",
    })
    assert bad.status_code == 400
    decision = api.post(url + "/decision", json={
        "decision": "accept", "reason": "Reviewed evidence manually",
    })
    assert decision.status_code == 200
    saved = api.get("/api/acquisition/leads").json()["items"][0]
    assert saved["decision"] == "accept"
    assert saved["decision_reason"] == "Reviewed evidence manually"


def test_invalid_domain_is_rejected(api):
    response = api.post("/api/acquisition/leads", json={
        "company_name": "Bad Domain", "domain": "https://",
    })
    assert response.status_code == 400
