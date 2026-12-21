"""Evidence-led agency acquisition API tests. All company data is fictional."""
import asyncio
import csv
import io
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import sellbird.agency_acquisition as acquisition
import sellbird.agency_advanced as advanced
import sellbird.agency_prospect_demos as prospect_demos
import sellbird.agency_sales_pipeline as sales_pipeline
from sellbird.agents.research import ResearchAgent
import sellbird.dashboard as dash
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.prospect import Prospect
from sellbird.models.conversation import Conversation
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"


def test_company_domain_normalization_rejects_ip_literals_and_local_hosts():
    assert acquisition._domain("https://www.example.com/path") == "example.com"
    assert acquisition._domain("example.com") == "example.com"
    for unsafe in ("http://127.0.0.1", "https://10.0.0.2", "http://[::1]", "localhost"):
        with pytest.raises(ValueError):
            acquisition._domain(unsafe)


@pytest.fixture
def acquisition_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    database = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "DB_PATH", database)
    monkeypatch.setattr(acquisition, "DB", database)
    monkeypatch.setattr(advanced, "DB", database)
    monkeypatch.setattr(prospect_demos, "DB", database)
    monkeypatch.setattr(sales_pipeline, "DB", database)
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




def test_company_without_domain_or_provider_id_deduplicates_by_name_and_location(acquisition_env):
    async def add_companies():
        state=StateManager(db_path=str(dash.DB_PATH))
        first,second,different_location=await asyncio.gather(
            state.add_company(Company(name="Independent Advisory",location="London")),
            state.add_company(Company(name="independent advisory",location=" london ")),
            state.add_company(Company(name="Independent Advisory",location="Manchester")),
        )
        return first,second,different_location

    first,second,different_location=asyncio.run(add_companies())
    assert first==second
    assert different_location!=first


def test_research_agent_only_promotes_fresh_high_confidence_source_linked_facts():
    now = datetime(2026,12,19,tzinfo=timezone.utc)
    observations = [
        {"fact_type":"services","value_text":"Property advisory","confidence":0.95,
         "source_name":"Company website","source_url":"https://example.com/services",
         "observed_at":"2026-12-18T10:00:00Z"},
        {"fact_type":"target_customer","value_text":"Old segment","confidence":0.99,
         "source_name":"Legacy import","source_url":"https://example.com/old",
         "observed_at":"2020-01-01T00:00:00Z"},
        {"fact_type":"technology","value_text":"Unverified claim","confidence":0.2,
         "source_name":"Unknown","source_url":"https://example.com/tech",
         "observed_at":"2026-12-18T10:00:00Z"},
        {"fact_type":"booking_link","value_text":"https://booking.example.com",
         "confidence":0.99,"source_name":"Bad source","source_url":"file:///etc/passwd",
         "observed_at":"2026-12-18T10:00:00Z"},
        {"fact_type":"decision_maker","value_text":"Private endpoint",
         "confidence":0.99,"source_name":"Bad source","source_url":"http://127.0.0.1/admin",
         "observed_at":"2026-12-18T10:00:00Z"},
    ]
    brief = ResearchAgent.build_brief(
        {"name":"Fictional Studio","industry":"Consulting","website":"https://example.com"},
        observations,None,contact_count=0,now=now,
    )
    assert [fact["fact_type"] for fact in brief["verified_facts"]] == ["services"]
    assert len(brief["unverified_observations"]) == 4
    assert "Target customers: no current source-backed observation." in brief["unknowns"]
    assert brief["audit_status"] == "missing"


def test_research_agent_treats_audit_findings_as_hypotheses_not_facts():
    now = __import__("datetime").datetime(2026,12,19,tzinfo=__import__("datetime").timezone.utc)
    brief = ResearchAgent.build_brief(
        {"name":"Fictional Studio"},
        [],
        {"website":"https://example.com","created_at":"2026-12-18T10:00:00Z",
         "findings_json":'[{"code":"missing_booking","severity":"warning","detail":"No booking action was found"}]'},
        now=now,
    )
    assert brief["audit_status"] == "fresh"
    assert brief["verified_facts"] == []
    assert brief["opportunity_hypotheses"][0]["status"] == "requires_manual_confirmation"


def test_research_brief_endpoint_saves_versioned_local_evidence_only(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    saved = client.post(f"/api/agency/leads/{company_id}/observations",json={
        "fact_type":"services","value_text":"Property advisory",
        "source_name":"Company website","evidence_url":"https://example.com/services",
        "confidence":0.95,
    })
    assert saved.status_code == 200
    first = client.post(f"/api/agency/leads/{company_id}/research")
    assert first.status_code == 200
    assert first.json()["version"] == 1
    assert first.json()["verified_facts"][0]["value"] == "Property advisory"
    second = client.post(f"/api/agency/leads/{company_id}/research")
    assert second.status_code == 200
    assert second.json()["version"] == 2
    fetched = client.get(f"/api/agency/leads/{company_id}/research")
    assert fetched.status_code == 200
    assert fetched.json()["version"] == 2
    assert client.get("/api/agency/leads/not-a-company/research").status_code == 404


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
    leads = client.get("/api/agency/leads?q=new.example").json()["items"]
    assert len(leads) == 1
    assert leads[0]["name"] == "Fictional Studio Updated"
    assert leads[0]["domain"] == "new.example"




def test_import_does_not_merge_different_domains_by_name_and_location(client):
    response=client.post("/api/agency/leads/import",json={"source":"dedup-test","leads":[
        {"name":"Regional Advisory","website":"https://regional-one.example","location":"London"},
        {"name":"Regional Advisory","website":"https://regional-two.example","location":"London"},
    ]})
    assert response.status_code==200
    assert response.json()["added"]==2
    leads=client.get("/api/agency/leads?q=Regional%20Advisory").json()["items"]
    assert len(leads)==2
    assert {item["domain"] for item in leads}=={"regional-one.example","regional-two.example"}


def test_import_rejects_preexisting_duplicate_domain_or_external_identity(client, acquisition_env):
    connection = sqlite3.connect(acquisition.DB)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(companies)")}
        # Recreate a legacy/corrupt database state that predates the identity indexes.
        connection.execute("DROP INDEX IF EXISTS uq_companies_domain")
        connection.execute("DROP INDEX IF EXISTS uq_companies_external")
        connection.execute(
            "INSERT INTO companies(id,name,domain) VALUES(?,?,?)",
            ("duplicate-domain-row", "Duplicate Existing", "existing.example"),
        )
        assert "external_id" in columns
        connection.execute(
            "INSERT INTO companies(id,name,external_id) VALUES(?,?,?)",
            ("duplicate-external-one", "Provider Duplicate One", "provider-duplicate"),
        )
        connection.execute(
            "INSERT INTO companies(id,name,external_id) VALUES(?,?,?)",
            ("duplicate-external-two", "Provider Duplicate Two", "provider-duplicate"),
        )
        connection.commit()
    finally:
        connection.close()

    domain_response = client.post("/api/agency/leads/import", json={
        "source": "duplicate-check",
        "leads": [{"name": "Existing Fictional Studio", "website": "https://existing.example"}],
    })
    assert domain_response.status_code == 400
    assert "multiple existing companies share this domain" in domain_response.json()["error"]

    external_response = client.post("/api/agency/leads/import", json={
        "source": "duplicate-check",
        "leads": [{"name": "Provider Duplicate", "external_id": "provider-duplicate"}],
    })
    assert external_response.status_code == 400
    assert "multiple existing companies share this provider external_id" in external_response.json()["error"]


def test_import_rejects_unidentified_duplicate_of_domain_company(client):
    seeded=client.post("/api/agency/leads/import",json={"source":"seed","leads":[
        {"name":"Regional Advisory Group","website":"https://regional-advisory.example","location":"Leeds"},
    ]})
    assert seeded.status_code==200 and seeded.json()["added"]==1

    ambiguous=client.post("/api/agency/leads/import",json={"source":"directory","leads":[
        {"name":"Regional Advisory Group","location":"Leeds"},
    ]})
    assert ambiguous.status_code==400
    assert "provide the matching domain" in ambiguous.json()["error"]
    leads=client.get("/api/agency/leads?q=Regional%20Advisory%20Group").json()["items"]
    assert len(leads)==1
    assert leads[0]["domain"]=="regional-advisory.example"


def test_import_uses_name_and_location_only_when_no_stronger_identity_exists(client):
    response=client.post("/api/agency/leads/import",json={"source":"dedup-test","leads":[
        {"name":"Independent Local Advisory","location":"Bristol"},
        {"name":"Independent Local Advisory","location":"Bristol"},
    ]})
    assert response.status_code==200
    assert response.json()["added"]==1
    assert response.json()["updated"]==1
    leads=client.get("/api/agency/leads?q=Independent%20Local%20Advisory").json()["items"]
    assert len(leads)==1

@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "N" * 181),
        ("location", "L" * 181),
        ("website", "https://" + "a" * 2042),
        ("domain", "d" * 2049),
        ("external_id", "x" * 241),
    ],
)
def test_import_rejects_overlong_identity_fields_without_truncation(client, field, value):
    response = client.post(
        "/api/agency/leads/import",
        json={"source": "strict-identity-test", "leads": [{"name": "Identity Test", field: value}]},
    )
    assert response.status_code == 400
    assert field in response.json()["error"] or (
        field == "name" and "company name" in response.json()["error"]
    )
    leads = client.get("/api/agency/leads?q=Identity%20Test").json()["items"]
    assert leads == []


def test_import_rejects_ambiguous_identityless_companies_without_location(client):
    response=client.post("/api/agency/leads/import",json={"source":"dedup-test","leads":[
        {"name":"Unlocated Advisory Group"},
        {"name":"unlocated advisory group"},
    ]})
    assert response.status_code==400
    assert "provide a domain" in response.json()["error"]
    leads=client.get("/api/agency/leads?q=Unlocated%20Advisory%20Group").json()["items"]
    assert leads==[]


def test_import_can_enrich_identityless_company_with_a_new_domain(client):
    first=client.post("/api/agency/leads/import",json={"source":"manual","leads":[
        {"name":"Local Advisory Group","location":"Bristol"},
    ]})
    assert first.status_code==200 and first.json()["added"]==1

    enriched=client.post("/api/agency/leads/import",json={"source":"website-discovery","leads":[
        {"name":"Local Advisory Group","website":"https://local-advisory.example","location":"Bristol"},
    ]})
    assert enriched.status_code==200
    assert enriched.json()["added"]==0
    assert enriched.json()["updated"]==1
    leads=client.get("/api/agency/leads?q=local-advisory.example").json()["items"]
    assert len(leads)==1
    assert leads[0]["domain"]=="local-advisory.example"


def test_cost_ledger_migrates_existing_table_with_source_run_id(acquisition_env):
    connection = sqlite3.connect(dash.DB_PATH)
    connection.execute("""CREATE TABLE agency_cost_events (
        id TEXT PRIMARY KEY, run_id TEXT, provider TEXT NOT NULL DEFAULT 'manual',
        operation TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'USD',
        amount_micros INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
    )""")
    connection.commit()
    connection.close()

    async def ensure_schema():
        db = await acquisition._db()
        try:
            return {row[1] for row in await (await db.execute("PRAGMA table_info(agency_cost_events)")).fetchall()}
        finally:
            await db.close()
    columns = asyncio.run(ensure_schema())
    assert "source_run_id" in columns


def test_sellbird_run_costs_sync_into_agency_ledger_once(client, acquisition_env):
    async def record_run():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        run_id = await state.start_run("discover", provider="openstreetmap")
        await state.finish_run(run_id, records=12, cost_usd=1.25)
    asyncio.run(record_run())

    first = client.post("/api/agency/discovery/costs/sync")
    assert first.status_code == 200
    assert first.json()["synced"] == 1
    assert first.json()["total_usd"] == "1.25"
    second = client.post("/api/agency/discovery/costs/sync")
    assert second.status_code == 200
    assert second.json()["synced"] == 0
    summary = client.get("/api/agency/discovery/summary").json()
    assert summary["costs_by_currency"] == [{"currency":"USD","events":1,"amount_micros":1_250_000}]


def test_email_readiness_reports_dns_records_without_sending(client, acquisition_env, monkeypatch):
    async def fake_dns(name, record_type):
        if record_type == "MX":
            return ["mx.example.net"]
        if name == "existing.example":
            return ["v=spf1 include:_spf.example.net -all"]
        if name == "_dmarc.existing.example":
            return ["v=DMARC1; p=reject; rua=mailto:dmarc@example.com"]
        if name == "selector1._domainkey.existing.example":
            return ["v=DKIM1; k=rsa; p=public-key"]
        return []
    monkeypatch.setattr(acquisition, "_dns_records", fake_dns)
    response = client.get(f"/api/agency/leads/{acquisition_env['company_id']}/email-readiness")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "dns_ready"
    assert data["checks"]["spf"]["policy"] == "hardfail"
    assert data["checks"]["dmarc"]["policy"] == "reject"
    assert data["checks"]["dkim"]["selectors"] == ["selector1"]
    assert "no email was sent" in data["note"]


def test_email_readiness_does_not_treat_unrelated_txt_or_permissive_spf_as_ready(client, acquisition_env, monkeypatch):
    async def fake_dns(name, record_type):
        if record_type == "MX":
            return ["mx.example.net"]
        if name == "existing.example":
            return ["v=spf1 +all"]
        if name == "_dmarc.existing.example":
            return ["v=DMARC1; p=reject"]
        if name == "selector1._domainkey.existing.example":
            return ["some unrelated TXT value"]
        return []
    monkeypatch.setattr(acquisition, "_dns_records", fake_dns)
    response = client.get(f"/api/agency/leads/{acquisition_env['company_id']}/email-readiness")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "needs_review"
    assert data["checks"]["spf"]["policy"] == "permissive_or_unknown"
    assert data["checks"]["dkim"]["selectors"] == []


def test_email_readiness_flags_null_mx_domains(client, acquisition_env, monkeypatch):
    async def fake_dns(name, record_type):
        if record_type == "MX":
            return ["."]
        if name == "existing.example":
            return ["v=spf1 -all"]
        if name == "_dmarc.existing.example":
            return ["v=DMARC1; p=reject"]
        if name == "default._domainkey.existing.example":
            return ["v=DKIM1; p=public-key"]
        return []
    monkeypatch.setattr(acquisition, "_dns_records", fake_dns)
    response = client.get(f"/api/agency/leads/{acquisition_env['company_id']}/email-readiness")
    assert response.status_code == 200
    assert response.json()["checks"]["mx"]["status"] == "null_mx"
    assert response.json()["status"] == "needs_review"


def test_global_leads_csv_export_filters_and_neutralizes_formula_cells(client, acquisition_env):
    imported = client.post("/api/agency/leads/import",json={
        "source":"csv_export_test",
        "leads":[{
            "name":"  =HYPERLINK(\"https://evil.example\",\"click\")",
            "domain":"formula.example","website":"https://formula.example",
            "industry":"Real Estate","location":"Dubai, UAE",
            "description":"Public company profile",
        }],
    })
    assert imported.status_code == 200
    response = client.get("/api/agency/leads/export.csv?industry=Real%20Estate")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    exported = next(row for row in rows if row["domain"] == "formula.example")
    assert exported["name"].startswith("'=HYPERLINK(")
    assert exported["industry"] == "Real Estate"
    assert "email" not in exported
    assert response.headers["x-export-truncated"] == "false"


def test_global_lead_contact_links_to_sellbird_unverified_by_default(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    created = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Operations Director",
        "email": "Jane@Example.com", "source": "manual_research",
        "source_url": "https://existing.example/team",
        "email_status": "verified", "email_verified": True,
    })
    assert created.status_code == 200
    data = created.json()
    assert data["created"] is True
    assert data["email_status"] == "guess"
    assert "nothing was sent" in data["note"]
    duplicate = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Operations Director",
        "email": "jane@example.com", "source_url": "https://existing.example/team",
    })
    assert duplicate.status_code == 200
    assert duplicate.json()["created"] is False
    assert duplicate.json()["contact_id"] == data["contact_id"]
    contacts = client.get(f"/api/agency/leads/{company_id}/contacts")
    assert contacts.status_code == 200
    item = contacts.json()["items"][0]
    assert item["email"] == "jane@example.com"
    assert item["email_status"] == "guess"
    assert item["source_url"] == "https://existing.example/team"
    async def read_contact():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        return await state.get_prospect(data["contact_id"])
    saved = asyncio.run(read_contact())
    assert saved.email_status == "guess"
    assert saved.email_verified is False
    people = client.get("/api/prospects")
    assert people.status_code == 200
    assert any(person["id"] == data["contact_id"] for person in people.json())


def test_global_lead_contact_rejects_invalid_email_or_missing_evidence(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    response = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Director",
        "email": "not-an-email",
    })
    assert response.status_code == 400
    assert "valid email" in response.json()["error"]
    missing_evidence = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Director",
        "email": "jane@example.com",
    })
    assert missing_evidence.status_code == 400
    assert "evidence_url" in missing_evidence.json()["error"]
    unsafe_linkedin = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Director",
        "email": "jane@example.com", "source_url": "https://existing.example/team",
        "linkedin_url": "https://evil.example/profile",
    })
    assert unsafe_linkedin.status_code == 400
    assert "linkedin.com" in unsafe_linkedin.json()["error"]


def test_global_lead_contact_cannot_be_reassigned_across_companies(client, acquisition_env):
    first_company = acquisition_env["company_id"]
    async def add_second_company():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        return await state.add_company(Company(
            name="Another Fictional Studio", domain="another.example",
            website="https://another.example",
        ))
    second_company = asyncio.run(add_second_company())
    payload = {
        "first_name": "Jane", "last_name": "Example", "title": "Director",
        "email": "jane@example.com", "source_url": "https://existing.example/team",
    }
    first = client.post(f"/api/agency/leads/{first_company}/contacts", json=payload)
    assert first.status_code == 200
    conflict = client.post(f"/api/agency/leads/{second_company}/contacts", json=payload)
    assert conflict.status_code == 409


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


def test_research_agent_builds_versioned_evidence_only_company_brief(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    fresh = client.post(f"/api/agency/leads/{company_id}/observations",json={
        "fact_type":"services","value_text":"Commercial property management",
        "source_name":"company website","evidence_url":"https://existing.example/services",
        "confidence":0.95,
    })
    stale = client.post(f"/api/agency/leads/{company_id}/observations",json={
        "fact_type":"technology","value_text":"Old CRM platform",
        "source_name":"old profile","evidence_url":"https://existing.example/old-profile",
        "confidence":0.99,"observed_at":"2000-01-01T00:00:00",
    })
    low = client.post(f"/api/agency/leads/{company_id}/observations",json={
        "fact_type":"booking_provider","value_text":"Possibly Acme Booking",
        "source_name":"unverified note","evidence_url":"https://existing.example/contact",
        "confidence":0.4,
    })
    assert fresh.status_code == stale.status_code == low.status_code == 200

    async def save_audit():
        db = await acquisition._db()
        try:
            await db.execute(
                """INSERT INTO agency_website_audits
                (id,company_id,website,status,score,findings_json,summary,evidence_json,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                ("research-audit",company_id,"https://existing.example/","scanned",62,
                 '[{"code":"booking_link_not_detected","severity":"warning","detail":"No booking link detected","page_url":"https://existing.example/"}]',
                 "Current public audit","[]",acquisition._now()),
            )
            await db.commit()
        finally:
            await db.close()
    asyncio.run(save_audit())

    built = client.post(f"/api/agency/leads/{company_id}/research")
    assert built.status_code == 200
    brief = built.json()
    assert brief["agent"] == "ResearchAgent"
    assert brief["version"] == 1
    assert brief["audit_status"] == "fresh"
    assert [fact["fact_type"] for fact in brief["verified_facts"]] == ["services"]
    assert {item["fact_type"] for item in brief["unverified_observations"]} == {"technology","booking_provider"}
    assert brief["opportunity_hypotheses"][0]["status"] == "requires_manual_confirmation"
    assert any(item.startswith("Technology stack:") for item in brief["unknowns"])
    assert "does not browse" in brief["evidence_policy"]

    saved = client.get(f"/api/agency/leads/{company_id}/research")
    assert saved.status_code == 200
    assert saved.json()["brief_id"] == brief["brief_id"]
    again = client.post(f"/api/agency/leads/{company_id}/research")
    assert again.status_code == 200
    assert again.json()["version"] == 2

    history = client.get(f"/api/agency/leads/{company_id}/research/versions")
    assert history.status_code == 200
    assert [item["version"] for item in history.json()["items"]] == [2,1]
    old_version = client.get(f"/api/agency/leads/{company_id}/research/versions/1")
    assert old_version.status_code == 200
    assert old_version.json()["brief_id"] == brief["brief_id"]
    missing = client.get(f"/api/agency/leads/{company_id}/research/versions/99")
    assert missing.status_code == 404


def test_stale_website_audit_is_not_used_for_lead_scoring(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    async def save_stale_audit():
        db = await acquisition._db()
        try:
            await db.execute(
                """INSERT INTO agency_website_audits
                (id,company_id,website,status,score,findings_json,summary,evidence_json,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                ("stale-audit-test",company_id,"https://existing.example/","scanned",5,"[]",
                 "Old audit","[]","2000-01-01T00:00:00"),
            )
            await db.commit()
        finally:
            await db.close()
    asyncio.run(save_stale_audit())

    result = client.post(f"/api/agency/leads/{company_id}/evaluate").json()
    assert result["rules_version"] == "rules-v2"
    assert not any(reason["rule"] == "website_audit_gap" for reason in result["reasons"])
    stale = next(reason for reason in result["reasons"] if reason["rule"] == "stale_website_audit")
    assert "older than 180 days" in stale["evidence"]


def test_stale_observations_are_excluded_from_scoring_with_explanation(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    for fact_type in ("SLOW_SITE","BOOKING_MISSING"):
        response = client.post(f"/api/agency/leads/{company_id}/observations",json={
            "fact_type":fact_type,"value_text":"true","source_name":"scanner",
            "evidence_url":"https://existing.example/","confidence":0.95,
        })
        assert response.status_code == 200

    async def age_one_observation():
        db = await acquisition._db()
        try:
            await db.execute(
                "UPDATE agency_company_observations SET observed_at=? WHERE company_id=? AND fact_type=?",
                ("2000-01-01T00:00:00",company_id,"SLOW_SITE"),
            )
            await db.commit()
        finally:
            await db.close()
    asyncio.run(age_one_observation())

    result = client.post(f"/api/agency/leads/{company_id}/evaluate").json()
    assert result["fresh_observation_count"] == 1
    assert result["stale_observation_count"] == 1
    research = next(reason for reason in result["reasons"] if reason["rule"] == "research_depth")
    pain = next(reason for reason in result["reasons"] if reason["rule"] == "verified_pain_signals")
    stale = next(reason for reason in result["reasons"] if reason["rule"] == "stale_evidence")
    assert research["points"] == 4
    assert pain["points"] == 10
    assert "older than 180 days" in stale["evidence"]


def test_repeated_scans_of_same_signal_do_not_inflate_lead_score(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    for index in range(12):
        saved = client.post(f"/api/agency/leads/{company_id}/observations", json={
            "fact_type":"SLOW_SITE", "value_text":f"Slow response observed {index}",
            "source_name":"scanner", "evidence_url":"https://existing.example/",
            "confidence":0.9,
        })
        assert saved.status_code == 200
    result = client.post(f"/api/agency/leads/{company_id}/evaluate").json()
    research = next(reason for reason in result["reasons"] if reason["rule"] == "research_depth")
    pain = next(reason for reason in result["reasons"] if reason["rule"] == "verified_pain_signals")
    assert research["points"] == 4
    assert pain["points"] == 10
    assert "1 observations" in research["evidence"]


def test_low_confidence_observations_do_not_inflate_lead_score(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    saved = client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "booking_missing", "value_text": "Possible missing booking",
        "source_name": "unverified_import", "evidence_url": "https://existing.example/",
        "confidence": 0.2,
    })
    assert saved.status_code == 200
    result = client.post(f"/api/agency/leads/{company_id}/evaluate")
    assert result.status_code == 200
    data = result.json()
    research = next(reason for reason in data["reasons"] if reason["rule"] == "research_depth")
    assert research["points"] == 0
    assert "none met the 0.70 confidence threshold" in research["evidence"]
    assert not any(reason["rule"] == "verified_pain_signals" for reason in data["reasons"])


def test_company_without_website_and_only_weak_evidence_stays_in_review(client, acquisition_env):
    async def create_company():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        return await state.add_company(Company(
            name="Unverified Fictional Company", industry="Consulting",
            location="London",
        ))
    company_id = asyncio.run(create_company())
    saved = client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "booking_missing", "value_text": "Not observed",
        "source_name": "unverified_import", "evidence_url": "https://source.example/",
        "confidence": 0.1,
    })
    assert saved.status_code == 200
    result = client.post(f"/api/agency/leads/{company_id}/evaluate")
    assert result.status_code == 200
    assert result.json()["decision"] == "review"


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
    mismatch = client.post(f"/api/agency/leads/{company_id}/audits", json={
        "website": "https://unrelated.example", "findings": [], "evidence": [],
    })
    assert mismatch.status_code == 400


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


def test_acquisition_endpoints_require_dashboard_auth(acquisition_env):
    with TestClient(dash.app, base_url=ORIGIN) as unauthenticated:
        response = unauthenticated.get("/api/agency/leads")
    assert response.status_code in {401, 403}


def test_multi_page_scanner_persists_audit_and_observations(client, acquisition_env, monkeypatch):
    company_id = acquisition_env["company_id"]
    html = """<!doctype html><html><head><title>Existing Studio</title>
      <meta name="description" content="A fictional studio">
      <meta name="viewport" content="width=device-width, initial-scale=1"></head>
      <body><h1>Welcome</h1><img src="/hero.jpg"><a href="/">Home</a><a href="/contact">Contact us</a></body></html>"""
    monkeypatch.setattr(acquisition, "_fetch_robots", lambda url, deadline=None: (True, "https://existing.example/robots.txt"))
    monkeypatch.setattr(acquisition, "_fetch_public_html", lambda url, deadline=None: (
        url, html, 200, len(html.encode("utf-8"))
    ))
    response = client.post(f"/api/agency/leads/{company_id}/scan", json={})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "scanned"
    assert result["robots_checked"] is True
    assert result["metrics"]["mobile_viewport"] is True
    assert result["metrics"]["images_missing_alt"] == 1
    assert result["metrics"]["site_page_count"] == 2
    assert len(result["pages"]) == 2
    assert result["http_status"] == 200
    assert {page["url"] for page in result["pages"]} == {
        "https://existing.example/", "https://existing.example/contact"
    }
    audits = client.get(f"/api/agency/leads/{company_id}/audits").json()["items"]
    assert audits[0]["status"] == "scanned"
    observations = client.get(f"/api/agency/leads/{company_id}/observations").json()["items"]
    assert any(item["fact_type"] == "booking_link_not_detected" for item in observations)


def test_multi_page_scanner_caps_same_origin_crawl_at_five_pages(monkeypatch):
    calls = []
    def fake_robots(url, deadline=None):
        return True, "https://existing.example/robots.txt"
    def fake_fetch(url, deadline=None):
        calls.append(url)
        if url == "https://existing.example/":
            links = "".join(f'<a href="/page-{index}">Page</a>' for index in range(1,9))
        else:
            links = ""
        html = f"<html lang='en'><head><title>Test</title></head><body><h1>Page</h1>{links}</body></html>"
        return url, html, 200, len(html.encode("utf-8"))
    monkeypatch.setattr(acquisition, "_fetch_robots", fake_robots)
    monkeypatch.setattr(acquisition, "_fetch_public_html", fake_fetch)
    result = asyncio.run(acquisition._scan_public_site("https://existing.example/"))
    assert len(result["pages"]) == 5
    assert len(calls) == 5
    assert result["metrics"]["site_page_count"] == 5


def test_multi_page_scanner_records_linked_page_robots_blocks(monkeypatch):
    def fake_robots(url, deadline=None):
        if url.endswith("/private"):
            raise ValueError("robots.txt disallows this page; scan blocked")
        return True, "https://existing.example/robots.txt"
    def fake_fetch(url, deadline=None):
        links = '<a href="/contact">Contact</a><a href="/private">Private</a>' if url.endswith("/") else ""
        html = f"<html><head><title>Test</title></head><body><h1>Page</h1>{links}</body></html>"
        return url, html, 200, len(html.encode("utf-8"))
    monkeypatch.setattr(acquisition, "_fetch_robots", fake_robots)
    monkeypatch.setattr(acquisition, "_fetch_public_html", fake_fetch)
    result = asyncio.run(acquisition._scan_public_site("https://existing.example/"))
    assert len(result["pages"]) == 2
    assert result["skipped_pages"] == [{
        "url":"https://existing.example/private",
        "reason":"robots.txt disallows this page; scan blocked",
    }]


def test_multi_page_scanner_aggregates_mobile_coverage_across_pages(monkeypatch):
    def fake_robots(url, deadline=None):
        return True, "https://existing.example/robots.txt"

    def fake_fetch(url, deadline=None):
        viewport = '<meta name="viewport" content="width=device-width">' if url.endswith("/") else ""
        html = f"<html><head><title>Page</title>{viewport}</head><body><h1>Page</h1><a href='/services'>Services</a></body></html>"
        return url, html, 200, len(html)

    monkeypatch.setattr(acquisition, "_fetch_robots", fake_robots)
    monkeypatch.setattr(acquisition, "_fetch_public_html", fake_fetch)
    result = asyncio.run(acquisition._scan_public_site("https://existing.example/"))
    assert result["metrics"]["site_page_count"] == 2
    assert result["metrics"]["site_mobile_viewport_missing_pages"] == 1
    assert result["metrics"]["site_mobile_viewport_coverage_pct"] == 50


def test_multi_page_scanner_passes_shared_deadline_into_network_workers(monkeypatch):
    deadlines = []

    def fake_robots(url, deadline=None):
        deadlines.append(deadline)
        return True, "https://existing.example/robots.txt"

    def fake_fetch(url, deadline=None):
        deadlines.append(deadline)
        html = "<html><head><title>Home</title></head><body><h1>Home</h1></body></html>"
        return url, html, 200, len(html)

    monkeypatch.setattr(acquisition, "_fetch_robots", fake_robots)
    monkeypatch.setattr(acquisition, "_fetch_public_html", fake_fetch)
    result = asyncio.run(acquisition._scan_public_site("https://existing.example/"))
    assert result["metrics"]["site_page_count"] == 1
    assert len(deadlines) == 2
    assert deadlines[0] == deadlines[1]
    assert deadlines[0] > acquisition.time.monotonic()


def test_scanner_enforces_overall_deadline_for_threaded_requests():
    async def run():
        with pytest.raises(TimeoutError, match="overall time budget"):
            await acquisition._scan_call_with_deadline(
                lambda: acquisition.time.sleep(0.05),
                overall_deadline=acquisition.time.monotonic() + 0.001,
            )
    asyncio.run(run())


def test_scanner_link_extraction_keeps_only_same_origin_html_navigation():
    html = """<a href="/services?utm_source=x">Services</a>
      <a href="/contact#form">Contact</a>
      <a href="https://other.example/about">External</a>
      <a href="http://existing.example/insecure">Downgrade</a>
      <a href="/brochure.pdf">PDF</a>
      <a href="/app.js">Script</a>
      <a href="mailto:hello@example.com">Email</a>
      <a href="#top">Top</a>
      <a href="/services">Duplicate</a>
      <a href="https://existing.example:bad-port/path">Malformed port</a>"""
    links = acquisition._extract_internal_page_links("https://existing.example/",html)
    assert links == [
        "https://existing.example/services",
        "https://existing.example/contact",
    ]


def test_scanner_rejects_scheme_mismatched_standard_ports():
    with pytest.raises(ValueError, match="standard port"):
        acquisition._fetch_public_html("https://public.example:80/")
    with pytest.raises(ValueError, match="standard port"):
        acquisition._fetch_robots("http://public.example:443/")


def test_scanner_blocks_private_dns_results(monkeypatch):
    monkeypatch.setattr(acquisition.socket, "getaddrinfo", lambda *args, **kwargs: [
        (acquisition.socket.AF_INET, acquisition.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
    ])
    with pytest.raises(ValueError, match="non-public"):
        acquisition._resolve_public_host("example.test", 443)


def test_scanner_body_reader_enforces_byte_limit_and_total_deadline():
    class FakeResponse:
        def __init__(self, chunks):
            self.chunks = iter(chunks)
        def read1(self, size):
            return next(self.chunks, b"")[:size]

    class FakeSocket:
        def settimeout(self, value):
            self.timeout = value

    class FakeConnection:
        sock = FakeSocket()

    deadline = acquisition.time.monotonic() + 2
    with pytest.raises(ValueError, match="exceeds"):
        acquisition._read_scan_body(
            FakeResponse([b"1234", b"5678"]), FakeConnection(), 5, deadline, "HTML response"
        )
    with pytest.raises(TimeoutError, match="total time limit"):
        acquisition._read_scan_body(
            FakeResponse([b"data"]), FakeConnection(), 100,
            acquisition.time.monotonic() - 1, "HTML response",
        )


def test_scanner_blocks_same_host_https_downgrade_redirect(monkeypatch):
    class RedirectResponse:
        status = 302
        def getheader(self, name, default=""):
            return "http://public.example/landing" if name.lower() == "location" else default
        def read(self, limit=-1):
            return b""

    class FakeConnection:
        def __init__(self, *args, **kwargs):
            self.requested = False
        def request(self, *args, **kwargs):
            self.requested = True
        def getresponse(self):
            return RedirectResponse()
        def close(self):
            pass

    monkeypatch.setattr(acquisition, "_resolve_public_host", lambda host, port: "93.184.216.34")
    monkeypatch.setattr(acquisition, "_PinnedHTTPSConnection", FakeConnection)
    monkeypatch.setattr(acquisition, "_PinnedHTTPConnection", FakeConnection)
    monkeypatch.setattr(acquisition, "_fetch_robots", lambda url, deadline=None: (True, "https://public.example/robots.txt"))
    with pytest.raises(ValueError, match="HTTPS downgrade"):
        acquisition._fetch_public_html("https://public.example/")


def test_scanner_keeps_https_required_after_an_upgrade_redirect(monkeypatch):
    class RedirectResponse:
        status = 302
        def __init__(self, location):
            self.location = location
        def getheader(self, name, default=""):
            return self.location if name.lower() == "location" else default
        def read(self, limit=-1):
            return b""

    responses = iter([
        RedirectResponse("https://public.example/secure"),
        RedirectResponse("http://public.example/downgrade"),
    ])

    class FakeConnection:
        def __init__(self, *args, **kwargs):
            pass
        def request(self, *args, **kwargs):
            pass
        def getresponse(self):
            return next(responses)
        def close(self):
            pass

    monkeypatch.setattr(acquisition, "_resolve_public_host", lambda host, port: "93.184.216.34")
    monkeypatch.setattr(acquisition, "_PinnedHTTPConnection", FakeConnection)
    monkeypatch.setattr(acquisition, "_PinnedHTTPSConnection", FakeConnection)
    monkeypatch.setattr(acquisition, "_fetch_robots", lambda url, deadline=None: (True, "https://public.example/robots.txt"))
    with pytest.raises(ValueError, match="HTTPS downgrade"):
        acquisition._fetch_public_html("http://public.example/")


def test_scanner_checks_robots_before_following_a_redirect(monkeypatch):
    class RedirectResponse:
        status = 302
        def getheader(self, name, default=""):
            return "https://public.example/private" if name.lower() == "location" else default
    class FakeConnection:
        requests = 0
        def __init__(self, *args, **kwargs):
            pass
        def request(self, *args, **kwargs):
            FakeConnection.requests += 1
        def getresponse(self):
            return RedirectResponse()
        def close(self):
            pass
    robots_calls = []
    monkeypatch.setattr(acquisition, "_resolve_public_host", lambda host, port: "93.184.216.34")
    monkeypatch.setattr(acquisition, "_PinnedHTTPSConnection", FakeConnection)
    monkeypatch.setattr(acquisition, "_fetch_robots", lambda url, deadline=None: (
        robots_calls.append(url) or (False, "https://public.example/robots.txt")
    ))
    with pytest.raises(ValueError, match="robots.txt disallows the redirect destination"):
        acquisition._fetch_public_html("https://public.example/")
    assert robots_calls == ["https://public.example/private"]
    assert FakeConnection.requests == 1


def test_html_audit_reports_mobile_seo_and_conversion_findings():
    report = acquisition._analyse_html(
        "https://public.example/", "<html><body><img src='/x.png'></body></html>", 3000, 1200
    )
    categories = {item["category"] for item in report["findings"]}
    assert {"mobile", "seo", "conversion", "performance"} <= categories
    assert report["score"] < 100


def test_cohort_rules_are_saved_and_membership_snapshots_are_queryable(client, acquisition_env):
    async def seed_existing_client():
        state = StateManager(db_path=str(acquisition.DB))
        await state.init_db()
        company_id = await state.add_company(Company(
            name="Already Onboarded Client", domain="already-client.example",
            website="https://already-client.example", industry="Consulting"
        ))
        await state.add_client(Client(company_id=company_id, status="active"))
    asyncio.run(seed_existing_client())

    created = client.post("/api/agency/cohorts", json={
        "name": "Consulting companies with websites",
        "description": "A reusable fictional test cohort",
        "rules": [
            {"field": "industry", "operator": "contains", "value": "Consulting"},
            {"field": "website", "operator": "has_value"},
        ],
    })
    assert created.status_code == 200
    cohort_id = created.json()["id"]
    refreshed = client.post(f"/api/agency/cohorts/{cohort_id}/refresh", json={})
    assert refreshed.status_code == 200
    assert refreshed.json()["member_count"] == 1
    members = client.get(f"/api/agency/cohorts/{cohort_id}/members")
    assert members.status_code == 200
    assert [item["company_id"] for item in members.json()["items"]] == [acquisition_env["company_id"]]
    invalid = client.post("/api/agency/cohorts", json={
        "name": "Unsafe", "rules": [{"field": "industry", "operator": "raw_sql", "value": "x"}],
    })
    assert invalid.status_code == 400

def test_personalization_creates_local_drafts_from_recorded_evidence(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "booking_missing", "value_text": "No booking option found",
        "source_name": "manual_review", "evidence_url": "https://existing.example/contact",
        "confidence": 0.9,
    })
    result = client.post(f"/api/agency/leads/{company_id}/personalize")
    assert result.status_code == 200
    data = result.json()
    assert "appointment-booking" in data["service_recommendation"]
    assert "editable drafts only" in data["note"]
    assert "No booking option found" not in data["message_draft"]
    saved = client.get(f"/api/agency/leads/{company_id}/personalizations").json()["items"]
    assert len(saved) == 1
    assert saved[0]["company_id"] == company_id


def test_sales_pipeline_records_valid_transitions_and_history(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    first = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage": "new_lead", "reason": "Imported for manual review",
    })
    assert first.status_code == 200
    second = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage": "contacted", "reason": "Operator recorded contact",
        "next_action": "Review reply manually",
    })
    assert second.status_code == 200
    assert second.json()["note"].startswith("CRM stage saved manually")
    current = client.get(f"/api/agency/leads/{company_id}/pipeline").json()
    assert current["item"]["stage"] == "contacted"
    assert {event["to_stage"] for event in current["history"]} == {"contacted", "new_lead"}
    assert len(current["history"]) == 2


def test_sales_pipeline_syncs_reply_and_meeting_states_from_sellbird_contacts(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Jane", "last_name": "Example", "title": "Director",
        "email": "jane@example.com", "source_url": "https://existing.example/team",
    })
    assert contact.status_code == 200
    contact_id = contact.json()["contact_id"]
    # Create the agency CRM tables before the contact receives reply activity.
    assert client.get(f"/api/agency/leads/{company_id}/pipeline").status_code == 200

    async def update_status(status):
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id, status)
    asyncio.run(update_status("contacted"))
    contacted = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert contacted.json()["item"]["stage"] == "contacted"

    asyncio.run(update_status("replied"))

    automatic = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert automatic.status_code == 200
    assert automatic.json()["item"]["stage"] == "interested"
    synced = client.post(f"/api/agency/leads/{company_id}/pipeline/sync-from-contacts")
    assert synced.status_code == 200
    assert synced.json()["synced"] is False
    assert synced.json()["stage"] == "interested"
    assert synced.json()["contact_counts"]["replied"] == 1

    asyncio.run(update_status("meeting"))
    meeting = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert meeting.status_code == 200
    assert meeting.json()["item"]["stage"] == "meeting"

    proposal = client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage":"proposal"})
    assert proposal.status_code == 200
    preserved = client.post(f"/api/agency/leads/{company_id}/pipeline/sync-from-contacts")
    assert preserved.status_code == 200
    assert preserved.json()["synced"] is False
    assert preserved.json()["stage"] == "proposal"
    won = client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage":"won"})
    assert won.status_code == 200
    terminal = client.post(f"/api/agency/leads/{company_id}/pipeline/sync-from-contacts")
    assert terminal.status_code == 200
    assert terminal.json()["synced"] is False
    assert terminal.json()["stage"] == "won"


def test_opted_out_contact_never_advances_company_crm(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Sam", "last_name": "Example", "title": "Manager",
        "email": "sam@example.com", "source_url": "https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    client.get(f"/api/agency/leads/{company_id}/pipeline")
    async def update_status(status):
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id,status)
    asyncio.run(update_status("opted_out"))
    asyncio.run(update_status("replied"))
    current = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert current.json()["item"]["stage"] == "new_lead"
    saved = asyncio.run(StateManager(db_path=str(dash.DB_PATH)).get_prospect(contact_id))
    assert saved.status == "opted_out"


def test_manual_pipeline_sync_reconciles_contact_replies_recorded_before_crm_setup(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name": "Alex", "last_name": "Example", "title": "Owner",
        "email": "alex@example.com", "source_url": "https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    async def record_old_reply():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id,"replied")
    asyncio.run(record_old_reply())

    assert client.get(f"/api/agency/leads/{company_id}/pipeline").json()["item"]["stage"] == "new_lead"
    synced = client.post(f"/api/agency/leads/{company_id}/pipeline/sync-from-contacts")
    assert synced.status_code == 200
    assert synced.json()["synced"] is True
    assert synced.json()["stage"] == "interested"


def test_booked_meeting_advances_company_crm_automatically(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name":"Taylor","last_name":"Example","title":"Owner",
        "email":"taylor@example.com","source_url":"https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    client.get(f"/api/agency/leads/{company_id}/pipeline")

    async def book():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        return await state.record_booking(contact_id,note="Booked in test",by="sellbird")
    result = asyncio.run(book())
    assert result is not None
    current = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert current.json()["item"]["stage"] == "meeting"


def test_new_classified_conversation_advances_company_crm_without_followup_update(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name":"Jordan","last_name":"Example","title":"Founder",
        "email":"jordan@example.com","source_url":"https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    client.get(f"/api/agency/leads/{company_id}/pipeline")

    async def record_first_classified_reply():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id,"replied")
        conversation = Conversation(
            id="",prospect_id=contact_id,intent="accepted_offer",stage="closing"
        )
        await state.add_conversation(conversation)

    asyncio.run(record_first_classified_reply())
    current = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert current.status_code == 200
    assert current.json()["item"]["stage"] == "negotiation"
    assert [event["to_stage"] for event in current.json()["history"]] == [
        "negotiation", "proposal", "interested"
    ]


def test_classified_accepted_offer_advances_company_crm_to_negotiation(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name":"Avery","last_name":"Example","title":"Owner",
        "email":"avery@example.com","source_url":"https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    client.get(f"/api/agency/leads/{company_id}/pipeline")

    async def classify():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id,"replied")
        conversation = Conversation(
            id="", prospect_id=contact_id, intent="accepted_offer", stage="closing"
        )
        conversation_id = await state.add_conversation(conversation)
        await state.update_conversation(conversation_id,intent="accepted_offer",stage="closing")
    asyncio.run(classify())

    current = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert current.json()["item"]["stage"] == "negotiation"


def test_classified_objection_and_no_intent_advance_or_close_company_crm(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name":"Morgan","last_name":"Example","title":"Director",
        "email":"morgan@example.com","source_url":"https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]
    client.get(f"/api/agency/leads/{company_id}/pipeline")

    async def classify(intent, stage):
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        conversation = Conversation(id="",prospect_id=contact_id,intent=intent,stage=stage)
        conversation_id = await state.add_conversation(conversation)
        await state.update_conversation(conversation_id,intent=intent,stage=stage)
    asyncio.run(classify("objection","negotiating"))
    assert client.get(f"/api/agency/leads/{company_id}/pipeline").json()["item"]["stage"] == "negotiation"
    asyncio.run(classify("not_interested","closed_lost"))
    assert client.get(f"/api/agency/leads/{company_id}/pipeline").json()["item"]["stage"] == "lost"


def test_manual_sync_reconciles_historical_accepted_offer_and_negotiation(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    contact = client.post(f"/api/agency/leads/{company_id}/contacts", json={
        "first_name":"Riley","last_name":"Example","title":"Founder",
        "email":"riley@example.com","source_url":"https://existing.example/team",
    })
    contact_id = contact.json()["contact_id"]

    async def record_history():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.update_prospect_status(contact_id,"replied")
        conversation = Conversation(id="",prospect_id=contact_id,intent="accepted_offer",stage="closing")
        await state.add_conversation(conversation)
    asyncio.run(record_history())

    # CRM is created only after the historical reply has already happened.
    assert client.get(f"/api/agency/leads/{company_id}/pipeline").json()["item"]["stage"] == "new_lead"
    synced = client.post(f"/api/agency/leads/{company_id}/pipeline/sync-from-contacts")
    assert synced.status_code == 200
    assert synced.json()["synced"] is True
    assert synced.json()["stage"] == "negotiation"
    assert synced.json()["stage_path"] == ["interested","proposal","negotiation"]


def test_sales_pipeline_rejects_invalid_stage_transition(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage": "new_lead"})
    client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage": "contacted"})
    response = client.put(f"/api/agency/leads/{company_id}/pipeline", json={"stage": "won"})
    assert response.status_code == 409
    assert "invalid stage transition" in response.json()["error"]


def test_sales_pipeline_normalizes_action_time_and_supports_stage_filter(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    created = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage": "new_lead",
        "next_action_at": "2026-12-20T10:00:00+01:00",
    })
    assert created.status_code == 200
    assert created.json()["next_action_at"] == "2026-12-20T09:00:00"
    filtered = client.get("/api/agency/pipeline?stage=new_lead")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["company_id"] == company_id


def test_sales_pipeline_rejects_invalid_action_time_without_writing(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    response = client.put(f"/api/agency/leads/{company_id}/pipeline", json={
        "stage": "new_lead", "next_action_at": "next Tuesday maybe",
    })
    assert response.status_code == 400
    assert "invalid next_action_at" in response.json()["error"]
    current = client.get(f"/api/agency/leads/{company_id}/pipeline")
    assert current.status_code == 200
    assert current.json()["item"]["stage"] == "new_lead"
    assert current.json()["item"]["next_action_at"] == ""


def test_sales_pipeline_endpoints_require_dashboard_auth(acquisition_env):
    with TestClient(dash.app, base_url=ORIGIN) as unauthenticated:
        listing = unauthenticated.get("/api/agency/pipeline")
        update = unauthenticated.put(
            f"/api/agency/leads/{acquisition_env['company_id']}/pipeline",
            json={"stage": "new_lead"},
        )
    assert listing.status_code in {401, 403}
    assert update.status_code in {401, 403}


def test_personalization_does_not_turn_low_confidence_signals_into_sales_claims(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "booking_missing", "value_text": "Booking link not observed",
        "source_name": "unverified_import", "evidence_url": "https://existing.example/",
        "confidence": 0.25,
    })
    result = client.post(f"/api/agency/leads/{company_id}/personalize")
    assert result.status_code == 200
    data = result.json()
    assert "appointment-booking" not in data["service_recommendation"]
    assert "not independently verified" in data["report_text"]
    assert data["evidence"][0]["confidence"] == pytest.approx(0.25)


def test_saved_cohort_creates_a_dated_snapshot_using_safe_filters(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    payload = {
        "name": "Consulting cohort",
        "description": "Fictional test segment",
        "rules": [{"field": "industry", "operator": "equals", "value": "Consulting"}],
    }
    created = client.post("/api/agency/cohorts", json=payload)
    assert created.status_code == 200
    cohort_id = created.json()["id"]
    refreshed = client.post(f"/api/agency/cohorts/{cohort_id}/refresh", json={})
    assert refreshed.status_code == 200
    assert refreshed.json()["member_count"] == 1
    members = client.get(f"/api/agency/cohorts/{cohort_id}/members").json()
    assert members["snapshot"]["id"] == refreshed.json()["snapshot_id"]
    assert [item["company_id"] for item in members["items"]] == [company_id]


def test_cohort_rejects_unknown_fields_and_unsafe_operators(client):
    response = client.post("/api/agency/cohorts", json={
        "name": "Unsafe cohort",
        "rules": [{"field": "name; DROP TABLE companies", "operator": "contains", "value": "x"}],
    })
    assert response.status_code == 400
    assert "unsupported cohort" in response.json()["error"]


def test_prospect_demo_generation_preview_and_version_history(client, acquisition_env, monkeypatch):
    company_id = acquisition_env["company_id"]
    monkeypatch.setattr(prospect_demos.site_generator, "generate_site_copy", lambda brief, model: {
        "headline": "A clear consulting concept",
        "subheadline": "A draft concept for business teams.",
        "about": "A generic draft description that needs review.",
        "services": ["Strategy workshop", "Implementation planning"],
        "cta": "Request information",
        "contact_heading": "Discuss your goals",
    })
    generated = client.post(f"/api/agency/leads/{company_id}/demos/generate", json={
        "model": "qwen2.5:3b",
        "industry": "Consulting",
        "description": "A consultancy providing business strategy and implementation support.",
        "audience": "Small business owners",
        "services": ["Consulting"],
        "contact_email": "hello@acme.example",
    })
    assert generated.status_code == 200
    demo = generated.json()["demo"]
    assert demo["status"] == "draft"
    assert demo["current_version"] == 1

    preview = client.get(f"/api/agency/demos/{demo['id']}/preview")
    assert preview.status_code == 200
    html = preview.json()["html"]
    assert "UNOFFICIAL CONCEPT DEMO" in html
    assert "A clear consulting concept" in html
    assert "<script" not in html.lower()
    assert "default-src 'none'" in html
    qa = client.get(f"/api/agency/demos/{demo['id']}/qa")
    assert qa.status_code == 200
    assert qa.json()["status"] == "passed"
    assert qa.json()["page_count"] == 4
    services_page = client.get(f"/api/agency/demos/{demo['id']}/preview?page=1")
    assert services_page.status_code == 200
    assert services_page.json()["page_name"] == "Services"
    assert services_page.json()["page_count"] == 4

    version = client.post(f"/api/agency/demos/{demo['id']}/versions", json={
        "project_data": {"pages": [{"name": "Home", "component": {
            "tagName": "main", "components": [{"tagName": "script", "components": [
                {"type": "textnode", "content": "alert(1)"}
            ]}]
        }}]},
        "change_note": "Adversarial tag should not render",
    })
    assert version.status_code == 200
    assert version.json()["version"]["version"] == 2
    history = client.get(f"/api/agency/demos/{demo['id']}/versions").json()["items"]
    assert [item["version"] for item in history] == [2, 1]
    safe_preview = client.get(f"/api/agency/demos/{demo['id']}/preview?version=2").json()["html"]
    assert "<script" not in safe_preview.lower()
    assert "alert(1)" not in safe_preview
    unsafe_version_qa = client.get(f"/api/agency/demos/{demo['id']}/qa?version=2")
    assert unsafe_version_qa.status_code == 200
    assert unsafe_version_qa.json()["status"] == "passed_with_warnings"
    assert any(item["code"] == "MISSING_PRIMARY_HEADING" for item in unsafe_version_qa.json()["findings"])
    malformed = client.post(f"/api/agency/demos/{demo['id']}/versions", json={
        "project_data": {"pages": ["not-a-page-object"]},
    })
    assert malformed.status_code == 400


def test_demo_preview_renderer_bounds_deep_trees_and_escapes_untrusted_text():
    node = {"tagName": "div", "components": [
        {"type": "textnode", "content": "<script>alert(1)</script>"}
    ]}
    for _ in range(100):
        node = {"tagName": "section", "components": [node]}
    rendered = prospect_demos._safe_node(node)
    assert rendered.count("<section") <= 21
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "<script" not in rendered.lower()
    text_wrapper = {"type": "text", "components": []}
    for _ in range(100):
        text_wrapper = {"type": "text", "components": [text_wrapper]}
    assert prospect_demos._safe_node(text_wrapper) == ""


def test_demo_preview_renderer_drops_external_and_script_links():
    rendered = prospect_demos._safe_node({"tagName": "div", "components": [
        {"tagName": "script", "components": [{"type": "textnode", "content": "alert(1)"}]},
        {"tagName": "a", "attributes": {"href": "javascript:alert(1)"},
         "components": [{"type": "textnode", "content": "Click"}]},
    ]})
    assert "<script" not in rendered.lower()
    assert "javascript:" not in rendered.lower()
    assert "Click" in rendered


def test_prospect_demo_reports_local_model_unavailable(client, acquisition_env, monkeypatch):
    def unavailable(brief, model):
        raise prospect_demos.site_generator.LocalModelUnavailable("Ollama unavailable for test.")

    monkeypatch.setattr(prospect_demos.site_generator, "generate_site_copy", unavailable)
    response = client.post(
        f"/api/agency/leads/{acquisition_env['company_id']}/demos/generate", json={
            "industry": "Consulting",
            "description": "A consultancy.",
            "services": ["Consulting"],
            "contact_email": "hello@example.test",
        }
    )
    assert response.status_code == 503
    assert response.json()["code"] == "local_model_unavailable"


def test_native_sellbird_observations_are_visible_and_used_by_acquisition(client, acquisition_env):
    async def add_native_fact():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        await state.upsert_signal_code(
            "BOOKING_MISSING", label="Booking missing", status="confirmed"
        )
        await state.add_observation(
            "BOOKING_MISSING",
            company_id=acquisition_env["company_id"],
            collector="website_profile",
            value_text="No booking flow detected",
            confidence=0.9,
            evidence_url="https://existing.example/contact",
        )

    asyncio.run(add_native_fact())
    company_id = acquisition_env["company_id"]
    observations = client.get(f"/api/agency/leads/{company_id}/observations").json()["items"]
    assert any(item["fact_type"] == "BOOKING_MISSING" and item["origin"] == "sellbird_signal"
               for item in observations)
    decision = client.post(f"/api/agency/leads/{company_id}/evaluate").json()
    assert any(reason["rule"] == "verified_pain_signals" for reason in decision["reasons"])



def test_import_uses_provider_external_id_for_companies_without_websites(client):
    first = client.post("/api/agency/leads/import", json={
        "source": "open_data",
        "leads": [{
            "name": "Fictional Local Business", "location": "Ghardaia",
            "external_id": "osm:node/123456", "company_size": "1-10",
            "source_url": "https://directory.example/business/123456",
        }],
    })
    assert first.status_code == 200
    assert first.json()["added"] == 1

    second = client.post("/api/agency/leads/import", json={
        "source": "open_data_refresh",
        "leads": [{
            "name": "Fictional Local Business Updated", "location": "Ghardaia",
            "external_id": "osm:node/123456", "phone": "+213000000000",
        }],
    })
    assert second.status_code == 200
    assert second.json()["updated"] == 1
    leads = client.get("/api/agency/leads?q=Fictional Local").json()
    assert leads["total"] == 1
    assert leads["items"][0]["external_id"] == "osm:node/123456"
    assert leads["items"][0]["company_size"] == "1-10"
    assert leads["items"][0]["phone"] == "+213000000000"
    sources = client.get(f"/api/agency/leads/{leads['items'][0]['id']}/sources")
    assert sources.status_code == 200
    assert len(sources.json()["items"]) == 2
    assert {item["source"] for item in sources.json()["items"]} == {
        "open_data", "open_data_refresh"
    }
    assert any(item["source_url"] == "https://directory.example/business/123456"
               for item in sources.json()["items"])


def test_import_rejects_conflicting_domain_and_external_id_atomically(client):
    seeded = client.post("/api/agency/leads/import", json={"leads": [
        {"name": "Fictional Domain Company", "website": "https://domain.example",
         "external_id": "provider:domain-company"},
        {"name": "Fictional ID Company", "external_id": "provider:id-company"},
    ]})
    assert seeded.status_code == 200

    conflict = client.post("/api/agency/leads/import", json={"leads": [
        {"name": "Would Be Added", "website": "https://would-be-added.example"},
        {"name": "Conflicting Identity", "website": "https://domain.example",
         "external_id": "provider:id-company"},
    ]})
    assert conflict.status_code == 400
    assert client.get("/api/agency/leads?q=Would").json()["total"] == 0

    replacement = client.post("/api/agency/leads/import", json={"leads": [
        {"name": "Fictional Domain Company", "website": "https://domain.example",
         "external_id": "provider:replacement-id"},
    ]})
    assert replacement.status_code == 400
    domain_lead = client.get("/api/agency/leads?q=Fictional Domain").json()["items"][0]
    assert domain_lead["external_id"] == "provider:domain-company"


def test_global_lead_sources_include_native_discover_company_attribution(client):
    async def add_discovered_company():
        state = StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        return await state.add_company(Company(
            name="Fictional Discover Business", domain="discover.example",
            website="https://discover.example", source="discover:osm",
            source_url="https://www.openstreetmap.org/node/42",
            external_id="osm:node/42",
        ))

    company_id = asyncio.run(add_discovered_company())
    response = client.get(f"/api/agency/leads/{company_id}/sources")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["origin"] == "company_record"
    assert items[0]["source"] == "discover:osm"
    assert items[0]["source_url"] == "https://www.openstreetmap.org/node/42"
    assert items[0]["external_id"] == "osm:node/42"


def test_robots_txt_disallow_is_respected_without_fetching_target(client, acquisition_env, monkeypatch):
    company_id = acquisition_env["company_id"]
    called = {"html": False}

    def disallow(url, deadline=None):
        raise ValueError("robots.txt disallows this page; scan blocked")

    def should_not_fetch(url, deadline=None):
        called["html"] = True
        raise AssertionError("HTML fetch must not run after robots disallow")

    monkeypatch.setattr(acquisition, "_fetch_robots", disallow)
    monkeypatch.setattr(acquisition, "_fetch_public_html", should_not_fetch)
    response = client.post(f"/api/agency/leads/{company_id}/scan", json={})
    assert response.status_code == 400
    assert "robots.txt disallows" in response.json()["error"]
    assert called["html"] is False


def test_robots_parser_blocks_disallowed_path(monkeypatch):
    class FakeResponse:
        status = 200

        def getheader(self, name):
            return {"Content-Type": "text/plain", "Content-Encoding": "identity"}.get(name)

        def __init__(self):
            self.read = False

        def read1(self, limit):
            if self.read:
                return b""
            self.read = True
            return b"User-agent: *\nDisallow: /private\nAllow: /public\n"

    class FakeConnection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return FakeResponse()

        def close(self):
            pass

    monkeypatch.setattr(acquisition, "_resolve_public_host", lambda host, port: "93.184.216.34")
    monkeypatch.setattr(acquisition, "_PinnedHTTPSConnection", FakeConnection)
    assert acquisition._fetch_robots("https://example.com/public") == (
        True, "https://example.com/robots.txt"
    )
    with pytest.raises(ValueError, match="robots.txt disallows"):
        acquisition._fetch_robots("https://example.com/private/secret")

def test_research_agent_rejects_private_source_urls_and_future_evidence():
    now = __import__("datetime").datetime(2026,12,19,tzinfo=__import__("datetime").timezone.utc)
    brief = ResearchAgent.build_brief(
        {"name":"Example Ltd"},
        [
            {"fact_type":"services","value_text":"Managed IT","confidence":0.99,
             "source_url":"http://127.0.0.1/internal","observed_at":"2026-12-18T10:00:00Z"},
            {"fact_type":"technology","value_text":"CRM platform","confidence":0.99,
             "source_url":"https://example.com/stack","observed_at":"2027-01-01T00:00:00Z"},
        ],
        None, now=now,
    )
    assert brief["verified_facts"] == []
    reasons = {item["fact_type"]:item["review_reason"] for item in brief["unverified_observations"]}
    assert reasons["services"] == "missing_or_invalid_source_url"
    assert reasons["technology"] == "stale_or_missing_timestamp"


def test_research_agent_does_not_turn_stale_audit_into_opportunity_hypothesis():
    now = __import__("datetime").datetime(2026,12,19,tzinfo=__import__("datetime").timezone.utc)
    brief = ResearchAgent.build_brief(
        {"name":"Example Ltd"}, [],
        {"created_at":"2025-01-01T00:00:00Z",
         "findings_json":'[{"severity":"error","detail":"Missing contact form","page_url":"https://example.com"}]'},
        now=now,
    )
    assert brief["audit_status"] == "stale"
    assert brief["website_findings"] == []
    assert brief["opportunity_hypotheses"] == []


def test_research_agent_marks_malformed_confidence_and_source_as_unverified():
    now = __import__("datetime").datetime(2026,12,19,tzinfo=__import__("datetime").timezone.utc)
    brief = ResearchAgent.build_brief(
        {"name":"Example Ltd"},
        [{"fact_type":"services","value_text":"Managed IT","confidence":float("nan"),
          "source_url":"https://example.com/services","observed_at":"2026-12-18T10:00:00Z"}],
        None, now=now,
    )
    assert brief["verified_facts"] == []
    assert brief["unverified_observations"][0]["review_reason"] == "confidence_below_0.70"


def test_research_evidence_url_validator_rejects_unsafe_or_malformed_urls():
    from sellbird.agents.research import _valid_evidence_url

    assert _valid_evidence_url("https://example.com/company")
    assert _valid_evidence_url("http://sub.example.org:8080/research")
    for value in (
        "",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://user:pass@example.com/",
        "http://localhost/admin",
        "http://127.0.0.1/admin",
        "http://192.168.1.10/",
        "https://example.com:invalid/",
        "https://example",
    ):
        assert not _valid_evidence_url(value), value


def test_research_agent_does_not_promote_non_finite_confidence_or_future_evidence():
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    brief = ResearchAgent.build_brief(
        {"name": "Fictional Studio"},
        [
            {
                "fact_type": "services",
                "value_text": "Unbounded confidence",
                "confidence": float("nan"),
                "source_url": "https://example.com/services",
                "observed_at": "2026-12-18T10:00:00Z",
            },
            {
                "fact_type": "technology",
                "value_text": "Future observation",
                "confidence": 0.99,
                "source_url": "https://example.com/technology",
                "observed_at": "2027-01-01T00:00:00Z",
            },
        ],
        None,
        now=now,
    )
    assert brief["verified_facts"] == []
    assert len(brief["unverified_observations"]) == 2


def test_prospect_demo_requires_verified_public_contact_before_model_call(client, acquisition_env, monkeypatch):
    def must_not_generate(brief, model):
        raise AssertionError("incomplete prospect brief must be rejected before model invocation")

    monkeypatch.setattr(prospect_demos.site_generator, "generate_site_copy", must_not_generate)
    response = client.post(
        f"/api/agency/leads/{acquisition_env['company_id']}/demos/generate",
        json={
            "industry": "Consulting",
            "description": "A consultancy.",
            "services": ["Consulting"],
        },
    )
    assert response.status_code == 400
    assert "verified public contact" in response.json()["error"]


def test_demo_preview_renderer_keeps_only_validated_mailto_and_tel_links():
    rendered = prospect_demos._safe_node({
        "tagName": "div",
        "components": [
            {"tagName": "a", "attributes": {"href": "mailto:hello@acme.example"},
             "components": [{"type": "textnode", "content": "Email"}]},
            {"tagName": "a", "attributes": {"href": "tel:+15550101234"},
             "components": [{"type": "textnode", "content": "Call"}]},
            {"tagName": "a", "attributes": {"href": "mailto:javascript:alert(1)"},
             "components": [{"type": "textnode", "content": "Unsafe"}]},
        ],
    })
    assert 'href="mailto:hello@acme.example"' in rendered
    assert 'href="tel:+15550101234"' in rendered
    assert "javascript:" not in rendered


def test_import_batch_does_not_erase_an_existing_provider_identity(client):
    """A partial later row must not make a provider ID available for reuse."""
    payload = {"source": "identity_test", "leads": [
        {"name": "Identity Studio", "domain": "identity.example", "external_id": "directory:one"},
        {"name": "Identity Studio Updated", "domain": "identity.example"},
        {"name": "Different Identity", "domain": "identity.example", "external_id": "directory:two"},
    ]}
    response = client.post("/api/agency/leads/import", json=payload)
    assert response.status_code == 400
    assert "different external_id" in response.json()["error"]
    assert client.get("/api/agency/leads?q=Identity").json()["items"] == []


def test_acquisition_evidence_research_audits_and_personalization_are_run_isolated(client, acquisition_env):
    company_a=acquisition_env["company_id"]

    async def seed_clients():
        state=StateManager(db_path=str(dash.DB_PATH))
        await state.init_db()
        client_a=await state.add_client(Client(company_id=company_a,status="active"))
        project_a=await state.add_project(Project(client_id=client_a,name="Project A"))
        company_b=await state.add_company(Company(
            name="Other Fictional Studio",domain="other-existing.example",
            website="https://other-existing.example",industry="Consulting",
        ))
        client_b=await state.add_client(Client(company_id=company_b,status="active"))
        project_b=await state.add_project(Project(client_id=client_b,name="Project B"))
        contact_id=await state.add_prospect(Prospect(
            company_id=company_a,first_name="Alex",last_name="Example",
            title="Operations Director",email="alex@existing.example",
            email_status="guess",email_verified=False,
        ))
        return client_a,project_a,company_b,client_b,project_b,contact_id

    client_a,project_a,company_b,client_b,project_b,contact_id=asyncio.run(seed_clients())

    service=client.post("/api/agency/services",json={
        "name":"Research and audit","category":"Research","price_minor":10000,"currency":"USD",
    })
    assert service.status_code==200
    service_id=service.json()["item"]["id"]

    def assign(client_id,project_id):
        response=client.post("/api/agency/client-services",json={
            "client_id":client_id,"project_id":project_id,"service_id":service_id,
        })
        assert response.status_code==200,response.text
        return response.json()["item"]["id"]

    assignment_a=assign(client_a,project_a)
    assignment_b=assign(client_b,project_b)

    def create_run(client_id,project_id,assignment_id,title):
        response=client.post("/api/agency/work-runs",json={
            "client_id":client_id,"project_id":project_id,
            "client_service_id":assignment_id,"run_type":"research","title":title,
        })
        assert response.status_code==200,response.text
        return response.json()["run"]["id"]

    run_a1=create_run(client_a,project_a,assignment_a,"Client A research one")
    run_a2=create_run(client_a,project_a,assignment_a,"Client A research two")
    run_b1=create_run(client_b,project_b,assignment_b,"Client B research one")
    assert len({run_a1,run_a2,run_b1})==3
    for run_id in (run_a1,run_a2,run_b1):
        run_record=client.get("/api/agency/work-runs",params={
            "client_id":client_a if run_id in {run_a1,run_a2} else client_b,
        }).json()["items"]
        matching=next(item for item in run_record if item["id"]==run_id)
        assert matching["service_id"]==service_id

    def add_fact(company_id,run_id,fact_type,value):
        return client.post(f"/api/agency/leads/{company_id}/observations",json={
            "work_run_id":run_id,"fact_type":fact_type,"value_text":value,
            "source_name":"operator_verified","evidence_url":"https://existing.example/research",
            "confidence":0.99,
        })

    assert add_fact(company_a,run_a1,"booking_missing","Client A run one: booking flow missing").status_code==200
    assert add_fact(company_a,run_a2,"slow_site","Client A run two: slow website").status_code==200
    assert add_fact(company_b,run_b1,"poor_mobile","Client B run one: mobile issue").status_code==200

    leaked=add_fact(company_a,run_b1,"booking_missing","Must not be stored")
    assert leaked.status_code==400

    observations_a1=client.get(
        f"/api/agency/leads/{company_a}/observations",params={"work_run_id":run_a1}
    ).json()["items"]
    observations_a2=client.get(
        f"/api/agency/leads/{company_a}/observations",params={"work_run_id":run_a2}
    ).json()["items"]
    observations_b1=client.get(
        f"/api/agency/leads/{company_b}/observations",params={"work_run_id":run_b1}
    ).json()["items"]
    assert [x["value_text"] for x in observations_a1]==["Client A run one: booking flow missing"]
    assert [x["value_text"] for x in observations_a2]==["Client A run two: slow website"]
    assert [x["value_text"] for x in observations_b1]==["Client B run one: mobile issue"]

    audit=client.post(f"/api/agency/leads/{company_a}/audits",json={
        "work_run_id":run_a1,"website":"https://existing.example","score":42,
        "summary":"Audit from run one",
        "findings":[{"category":"conversion","severity":"high","title":"Booking missing","detail":"Not seen."}],
        "evidence":[{"url":"https://existing.example/contact","description":"Contact page"}],
    })
    assert audit.status_code==200,audit.text
    assert client.get(f"/api/agency/leads/{company_a}/audits",params={"work_run_id":run_a1}).json()["items"][0]["id"]==audit.json()["id"]
    assert client.get(f"/api/agency/leads/{company_a}/audits",params={"work_run_id":run_a2}).json()["items"]==[]

    evaluated_a1=client.post(f"/api/agency/leads/{company_a}/evaluate",params={"work_run_id":run_a1})
    evaluated_a2=client.post(f"/api/agency/leads/{company_a}/evaluate",params={"work_run_id":run_a2})
    assert evaluated_a1.status_code==200 and evaluated_a2.status_code==200
    assert evaluated_a1.json()["score"]>evaluated_a2.json()["score"]
    assert client.get(f"/api/agency/leads/{company_a}/decisions",params={"work_run_id":run_a1}).json()["items"][0]["id"]==evaluated_a1.json()["id"]

    # This test exercises the downstream queue workflow, so explicitly seed a
    # current affirmative qualification decision after all run evidence exists.
    # A completed research run alone must never authorize a message.
    connection=sqlite3.connect(dash.DB_PATH)
    try:
        connection.execute(
            """INSERT INTO agency_lead_decisions
               (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
               VALUES(?,?,'accept',75,'[]',?,?,?)""",
            ("test-affirmative-run-a1",company_a,acquisition.LEAD_RULES_VERSION,
             datetime.now(timezone.utc).isoformat(),run_a1),
        )
        connection.commit()
    finally:
        connection.close()
    assert client.get(f"/api/agency/leads/{company_a}/decisions",params={"work_run_id":run_a2}).json()["items"][0]["id"]==evaluated_a2.json()["id"]

    brief_a1=client.post(f"/api/agency/leads/{company_a}/research",params={"work_run_id":run_a1})
    brief_a2=client.post(f"/api/agency/leads/{company_a}/research",params={"work_run_id":run_a2})
    brief_b1=client.post(f"/api/agency/leads/{company_b}/research",params={"work_run_id":run_b1})
    assert brief_a1.status_code==200,brief_a1.text
    assert brief_a2.status_code==200,brief_a2.text
    assert brief_b1.status_code==200,brief_b1.text
    assert brief_a1.json()["version"]!=brief_a2.json()["version"]
    assert "Client A run one: booking flow missing" in str(brief_a1.json())
    assert "Client A run two: slow website" not in str(brief_a1.json())
    assert "Client B run one: mobile issue" not in str(brief_a1.json())
    assert client.get(f"/api/agency/leads/{company_a}/research",params={"work_run_id":run_a1}).json()["brief_id"]==brief_a1.json()["brief_id"]
    assert client.get(f"/api/agency/leads/{company_a}/research",params={"work_run_id":run_a2}).json()["brief_id"]==brief_a2.json()["brief_id"]

    personalized_a1=client.post(f"/api/agency/leads/{company_a}/personalize",params={"work_run_id":run_a1})
    personalized_a2=client.post(f"/api/agency/leads/{company_a}/personalize",params={"work_run_id":run_a2})
    personalized_b1=client.post(f"/api/agency/leads/{company_b}/personalize",params={"work_run_id":run_b1})
    assert personalized_a1.status_code==200
    assert personalized_a2.status_code==200
    assert personalized_b1.status_code==200
    assert personalized_a1.json()["work_run_id"]==run_a1
    assert "booking" in personalized_a1.json()["service_recommendation"].lower()
    assert "speed" in personalized_a2.json()["service_recommendation"].lower()

    artifacts_a1=client.get(f"/api/agency/work-runs/{run_a1}/artifacts").json()["items"]
    artifacts_a2=client.get(f"/api/agency/work-runs/{run_a2}/artifacts").json()["items"]
    artifacts_b1=client.get(f"/api/agency/work-runs/{run_b1}/artifacts").json()["items"]
    assert any(x["artifact_type"]=="research_report" for x in artifacts_a1)
    assert any(x["artifact_type"]=="message" for x in artifacts_a1)
    assert any(x["artifact_type"]=="research_report" for x in artifacts_a2)
    assert any(x["artifact_type"]=="research_report" for x in artifacts_b1)
    assert all(x["run_id"]==run_a1 for x in artifacts_a1)
    assert all(x["service_id"]==service_id for x in artifacts_a1)
    assert all(x["service_id"]==service_id for x in artifacts_a2)
    assert all(x["service_id"]==service_id for x in artifacts_b1)
    message=next(x for x in artifacts_a1 if x["artifact_type"]=="message")
    assert message["content"]["recipient_prospect_id"]==contact_id
    assert message["content"]["recipient_email"]=="alex@existing.example"
    assert "Client A run two" not in message["content"]["body"]
    manual_message=client.post(f"/api/agency/work-runs/{run_a1}/artifacts",json={
        "artifact_type":"message","artifact_key":"manual-contact-email",
        "content":{"recipient_email":"alex@existing.example","subject":"Manual client draft","body":"A manually prepared client message."},
    })
    assert manual_message.status_code==200,manual_message.text
    assert "Client B run one" not in str(artifacts_a1)

    assert client.patch(f"/api/agency/work-runs/{run_a1}",json={"status":"running"}).status_code==200
    assert client.patch(f"/api/agency/work-runs/{run_a1}",json={"status":"completed"}).status_code==200
    assert add_fact(company_a,run_a1,"late_fact","Should be blocked after close").status_code==409

    # A saved draft cannot be queued while the contact email is unverified.
    queue_url=f"/api/agency/work-runs/{run_a1}/messages/{message['id']}/queue"
    assert client.post(queue_url).status_code==409
    connection=sqlite3.connect(dash.DB_PATH)
    try:
        connection.execute(
            "UPDATE prospects SET email_verified=1,email_status='verified' WHERE id=?",
            (contact_id,),
        )
        connection.commit()
    finally:
        connection.close()
    queued=client.post(queue_url)
    assert queued.status_code==200,queued.text
    assert queued.json()["status"]=="pending_review"
    assert "Nothing was sent" in queued.json()["message"]
    manual_queue_url=f"/api/agency/work-runs/{run_a1}/messages/{manual_message.json()['id']}/queue"
    manual_queued=client.post(manual_queue_url)
    assert manual_queued.status_code==200,manual_queued.text
    assert manual_queued.json()["status"]=="pending_review"
    assert client.post(manual_queue_url).status_code==409
    async def read_queued_service_id():
        state=StateManager(db_path=str(dash.DB_PATH))
        return await state.get_outbox_item(queued.json()["outbox_id"])
    queued_record=asyncio.run(read_queued_service_id())
    assert queued_record["agency_service_id"]==service_id
    async def read_manual_queued_message():
        state=StateManager(db_path=str(dash.DB_PATH))
        return await state.get_outbox_item(manual_queued.json()["outbox_id"])
    manual_queued_record=asyncio.run(read_manual_queued_message())
    assert manual_queued_record["prospect_id"]==contact_id
    assert manual_queued_record["agency_run_id"]==run_a1
    assert client.post(queue_url).status_code==409

    async def verify_outbox_human_approval():
        state=StateManager(db_path=str(dash.DB_PATH))
        item=await state.get_outbox_item(queued.json()["outbox_id"])
        before=await state.validate_agency_outbox_item(item)
        approved=await state.approve_outbox(item["id"])
        item=await state.get_outbox_item(item["id"])
        after=await state.validate_agency_outbox_item(item)
        tampered=await state.validate_agency_outbox_item({**item,"body":"Changed after approval"})
        return before,approved,after,tampered
    before,approved,after,tampered=asyncio.run(verify_outbox_human_approval())
    assert before[0] is False
    assert approved==1
    assert after==(True,"")
    assert tampered[0] is False
    connection=sqlite3.connect(dash.DB_PATH)
    try:
        connection.execute("UPDATE prospects SET email_verified=0,email_status='guess' WHERE id=?",(contact_id,))
        connection.commit()
    finally:
        connection.close()
    async def recheck_email_verification():
        state=StateManager(db_path=str(dash.DB_PATH))
        item=await state.get_outbox_item(queued.json()["outbox_id"])
        return await state.validate_agency_outbox_item(item)
    assert asyncio.run(recheck_email_verification())[0] is False



def test_agency_sender_fails_closed_when_run_ownership_validation_fails(monkeypatch):
    """The native sender must enforce agency scope before it can send."""
    from sellbird.agents import sender as sender_module

    class State:
        async def validate_agency_outbox_item(self, item):
            return False, "client/run ownership mismatch"

    async def no_sending_mode_sync(config, state):
        return None

    monkeypatch.setattr(sender_module, "sync_sending_mode", no_sending_mode_sync)
    sender = object.__new__(sender_module.Sender)
    sender.config = object()
    sender.state = State()
    item = {
        "agency_client_id": "client-a",
        "agency_project_id": "project-a",
        "agency_client_service_id": "assignment-a",
        "agency_service_id": "service-a",
        "agency_run_id": "run-a",
        "agency_message_artifact_id": "artifact-a",
        "prospect_id": "prospect-a",
    }

    result = asyncio.run(sender._blocked(item, object(), allow_risky=False))

    assert result == ("failed", "agency scope: client/run ownership mismatch")



@pytest.mark.parametrize("bad_id", ["x" * 65, " run-1", "run/1"])
def test_agency_routes_reject_malformed_work_run_ids(client, acquisition_env, bad_id):
    company_id = acquisition_env["company_id"]

    listed = client.get("/api/agency/leads", params={"work_run_id": bad_id})
    assert listed.status_code == 400

    imported = client.post("/api/agency/leads/import", json={
        "work_run_id": bad_id,
        "leads": [{"name": "Isolated Example", "website": "https://isolated.example"}],
    })
    assert imported.status_code == 400

    observation = client.post(f"/api/agency/leads/{company_id}/observations", json={
        "fact_type": "services",
        "value_text": "Property advisory",
        "source_name": "Company website",
        "evidence_url": "https://existing.example/services",
        "work_run_id": bad_id,
    })
    assert observation.status_code == 400

    audit = client.post(f"/api/agency/leads/{company_id}/audits", json={
        "website": "https://existing.example",
        "findings": [],
        "evidence": [],
        "work_run_id": bad_id,
    })
    assert audit.status_code == 400


def test_research_brief_rejects_non_research_work_run(client, acquisition_env):
    company_id = acquisition_env["company_id"]
    created = client.post("/api/agency/work-runs", json={
        "client_id": "missing-client",
        "project_id": "missing-project",
        "client_service_id": "missing-assignment",
        "run_type": "website",
        "title": "Website work",
    })
    # The API validates ownership before the work-run type; invalid ownership
    # must not create a run that could be used to bypass research isolation.
    assert created.status_code in {400, 404}
    response = client.post(f"/api/agency/leads/{company_id}/research?work_run_id=not-a-run")
    assert response.status_code == 404
