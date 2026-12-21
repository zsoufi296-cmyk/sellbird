"""Protected API tests for the advanced internal agency workspace."""
import asyncio
import json
import sqlite3
import pytest
from fastapi.testclient import TestClient
import sellbird.dashboard as dash
import sellbird.agency_advanced as advanced
import sellbird.agency_acquisition as acquisition
import sellbird.agency_assets as assets
import sellbird.agency_prospect_demos as demos
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.prospect import Prospect
from sellbird.state import StateManager

ORIGIN="http://127.0.0.1:5555"

def test_existing_run_artifact_table_migrates_prospect_demo_type(tmp_path,monkeypatch):
    database=tmp_path/"legacy.db"
    connection=sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE agency_clients(id TEXT PRIMARY KEY,company_id TEXT,created_at TEXT)")
        connection.execute("CREATE TABLE agency_projects(id TEXT PRIMARY KEY,client_id TEXT)")
        connection.execute("""CREATE TABLE agency_run_artifacts(
            id TEXT PRIMARY KEY,run_id TEXT NOT NULL,client_id TEXT NOT NULL,
            project_id TEXT NOT NULL,client_service_id TEXT NOT NULL,service_id TEXT NOT NULL,
            artifact_type TEXT NOT NULL CHECK(artifact_type IN
             ('research_report','website','proposal','invoice','contract','message','attachment','automation','other')),
            artifact_key TEXT NOT NULL,record_id TEXT NOT NULL DEFAULT '',
            content_json TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL,
            UNIQUE(run_id,artifact_type,artifact_key),
            FOREIGN KEY(run_id,client_id,project_id,client_service_id,service_id)
             REFERENCES agency_work_runs(id,client_id,project_id,client_service_id,service_id) ON DELETE CASCADE
        )""")
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(advanced,"_db_path",lambda:database)

    async def migrate_and_read():
        db=await advanced.dbopen()
        try:
            schema=await (await db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='agency_run_artifacts'"
            )).fetchone()
            foreign_keys=await (await db.execute("PRAGMA foreign_key_list(agency_run_artifacts)")).fetchall()
            return schema["sql"],[row["table"] for row in foreign_keys]
        finally:
            await db.close()

    schema,foreign_tables=asyncio.run(migrate_and_read())
    assert "'prospect_demo'" in schema
    assert "agency_work_runs" in foreign_tables


@pytest.fixture
def advanced_env(tmp_path,monkeypatch):
    (tmp_path/"data").mkdir()
    database=tmp_path/"data"/"sellbird.db"
    monkeypatch.setattr(dash,"DB_PATH",database)
    monkeypatch.setattr(advanced,"DB",database)
    monkeypatch.setattr(acquisition,"DB",database)
    monkeypatch.setattr(acquisition,"_DEFAULT_DB",database)
    monkeypatch.setattr(assets,"DB",database)
    monkeypatch.setattr(demos,"DB",database)
    dash.token_store.configure(tmp_path/"data"/"dashboard-token")
    async def seed():
        state=StateManager(db_path=str(database))
        await state.init_db()
        company=await state.add_company(Company(name="Acme",domain="acme.example"))
        client_id=await state.add_client(Client(company_id=company,status="active"))
        project_id=await state.add_project(Project(client_id=client_id,name="Website build"))
        second_project_id=await state.add_project(Project(client_id=client_id,name="Automation"))
        prospect_id=await state.add_prospect(Prospect(
            company_id=company,first_name="Client",last_name="Contact",
            email="client@example.com",title="Owner",status="new",
        ))
        other_company=await state.add_company(Company(name="Other Client",domain="other.example"))
        other_client_id=await state.add_client(Client(company_id=other_company,status="active"))
        other_project_id=await state.add_project(Project(client_id=other_client_id,name="Other project"))
        return company,client_id,project_id,second_project_id,other_client_id,other_project_id,prospect_id
    company,client_id,project_id,second_project_id,other_client_id,other_project_id,prospect_id=asyncio.run(seed())
    return {"token":dash.token_store.get(),"company_id":company,"client_id":client_id,"project_id":project_id,
            "second_project_id":second_project_id,"other_client_id":other_client_id,
            "other_project_id":other_project_id,"prospect_id":prospect_id}

@pytest.fixture
def client(advanced_env):
    with TestClient(dash.app,base_url=ORIGIN,headers={"Authorization":f"Bearer {advanced_env['token']}"}) as test:
        yield test

def test_proposal_milestone_and_onboarding_reject_truncated_scope_ids(client,advanced_env):
    oversized_project=advanced_env["project_id"]+"x"*64
    proposal=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],
        "project_id":oversized_project,
        "title":"Must not truncate project identity",
        "items":[{"description":"Work","quantity":1,"unit_price_minor":100}],
    })
    assert proposal.status_code==400
    assert "project_id" in proposal.json()["error"]

    invalid_service=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "title":"Must reject malformed service identity",
        "items":[{"description":"Work","quantity":1,"unit_price_minor":100,"service_id":"s"*65}],
    })
    assert invalid_service.status_code==400
    assert "service_id" in invalid_service.json()["error"]

    milestone=client.post("/api/agency/milestones",json={
        "project_id":oversized_project,"title":"Must not truncate project identity",
    })
    assert milestone.status_code==400
    assert "project_id" in milestone.json()["error"]

    onboarding=client.post("/api/agency/onboarding",json={
        "client_id":advanced_env["client_id"]+"x"*64,
        "title":"Must not truncate client identity",
    })
    assert onboarding.status_code==400
    assert "client_id" in onboarding.json()["error"]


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
    assert client.patch(f"/api/agency/proposals/{pid}",json={"status":"draft"}).status_code==400
    assert client.patch(f"/api/agency/proposals/{pid}",json={"status":"rejected"}).status_code==400
    assert client.patch(f"/api/agency/proposals/{pid}",json={"status":"expired"}).json()["status"]=="expired"
    assert client.patch(f"/api/agency/proposals/{pid}",json={"status":"approved"}).status_code==400
    assert client.get("/api/agency/proposals?client_id="+client_id).json()["items"][0]["status"]=="expired"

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
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "title":"Unknown service",
        "items":[{"description":"Work","unit_price_minor":100,"service_id":"missing"}],
    })
    assert missing.status_code==404
    assert client.post("/api/agency/proposals",json={"client_id":"missing","project_id":advanced_env["project_id"],"title":"No client","items":[{"description":"Line","unit_price_minor":100}]}).status_code==404
    assert client.post("/api/agency/onboarding",json={"client_id":"missing","title":"Orphan"}).status_code==404
    assert client.patch("/api/agency/milestones/missing",json={"status":"done"}).status_code==404



def test_proposal_requires_project_and_database_rejects_unscoped_proposals(client,advanced_env):
    missing=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],
        "title":"Unscoped proposal",
        "items":[{"description":"Work","quantity":1,"unit_price_minor":100}],
    })
    assert missing.status_code==400
    assert "project_id is required" in missing.json()["error"]

    assert client.get("/api/agency/proposals").status_code==200
    connection=sqlite3.connect(dash.DB_PATH)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="proposal must reference a project belonging to its client"):
            connection.execute(
                """INSERT INTO agency_proposals
                   (id,client_id,project_id,title,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                ("unscoped-proposal",advanced_env["client_id"],None,"Unscoped","now","now"),
            )
    finally:
        connection.close()


def test_proposal_database_trigger_rejects_cross_client_project(client,advanced_env):
    # Initialize the proposal schema and its database-level ownership triggers.
    assert client.get("/api/agency/proposals").status_code == 200
    connection=sqlite3.connect(advanced.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="proposal must reference a project belonging to its client"):
            connection.execute(
                """INSERT INTO agency_proposals
                   (id,client_id,project_id,title,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                ("cross-client-proposal",advanced_env["client_id"],
                 advanced_env["other_project_id"],"Invalid cross-client proposal","now","now"),
            )
        connection.execute(
            """INSERT INTO agency_proposals
               (id,client_id,project_id,title,created_at,updated_at)
               VALUES(?,?,?,?,?,?)""",
            ("valid-proposal",advanced_env["client_id"],advanced_env["project_id"],
             "Valid proposal","now","now"),
        )
        with pytest.raises(sqlite3.IntegrityError,match="proposal must reference a project belonging to its client"):
            connection.execute(
                "UPDATE agency_proposals SET project_id=? WHERE id=?",
                (advanced_env["other_project_id"],"valid-proposal"),
            )
    finally:
        connection.close()


def test_contract_draft_review_manual_acceptance_and_immutability(client,advanced_env):
    created=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "title":"Website services agreement",
        "currency":"USD",
        "amount_minor":450000,
        "terms":"Scope, delivery milestones and payment schedule.",
    })
    assert created.status_code==200
    contract_id=created.json()["item"]["id"]
    assert created.json()["item"]["status"]=="draft"
    assert "No contract was sent or signed." in created.json()["message"]

    assert client.patch(f"/api/agency/contracts/{contract_id}",json={
        "status":"accepted","accepted_by":"Client representative",
        "acceptance_note":"Acceptance recorded by the operator after checking the signed copy."
    }).status_code==400
    review=client.patch(f"/api/agency/contracts/{contract_id}",json={"status":"review"})
    assert review.status_code==200
    accepted=client.patch(f"/api/agency/contracts/{contract_id}",json={
        "status":"accepted","accepted_by":"Client representative",
        "acceptance_note":"Signed copy checked and stored offline."
    })
    assert accepted.status_code==200
    assert "not an electronic signature" in accepted.json()["message"]
    accepted_record=client.get("/api/agency/contracts?client_id="+advanced_env["client_id"]).json()["items"][0]
    original_acceptance=(accepted_record["accepted_by"],accepted_record["acceptance_note"],accepted_record["accepted_at"])
    for mutation in (
        {"title":"Changed after acceptance"},
        {"accepted_by":"Different person"},
        {"acceptance_note":"Rewritten evidence"},
        {"status":"accepted"},
        {},
    ):
        immutable=client.patch(f"/api/agency/contracts/{contract_id}",json=mutation)
        assert immutable.status_code==400
    unchanged=client.get("/api/agency/contracts?client_id="+advanced_env["client_id"]).json()["items"][0]
    assert (unchanged["accepted_by"],unchanged["acceptance_note"],unchanged["accepted_at"])==original_acceptance
    assert unchanged["status"]=="accepted"

    # Database-level guard: bypassing the API must not rewrite or delete acceptance evidence.
    connection=sqlite3.connect(dash.DB_PATH)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="accepted contracts are immutable"):
            connection.execute(
                "UPDATE agency_contracts SET accepted_by='Tampered' WHERE id=?",
                (contract_id,),
            )
        with pytest.raises(sqlite3.IntegrityError,match="accepted contracts cannot be deleted"):
            connection.execute("DELETE FROM agency_contracts WHERE id=?",(contract_id,))
    finally:
        connection.close()


def test_contract_rejects_cross_client_projects_and_invalid_currency(client,advanced_env):
    missing_project=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],
        "title":"Missing project","amount_minor":100,
    })
    assert missing_project.status_code==400
    assert "project" in missing_project.json()["error"]

    wrong=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["other_project_id"],
        "title":"Wrong project","amount_minor":100
    })
    assert wrong.status_code==400
    invalid=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],"title":"Bad currency",
        "currency":"€€€","amount_minor":100
    })
    assert invalid.status_code==400
    assert client.get("/api/agency/contracts?client_id="+advanced_env["client_id"]).json()["items"]==[]


def test_work_run_rejects_overlong_ownership_identifiers(client,advanced_env):
    response=client.post("/api/agency/work-runs",json={
        "client_id":advanced_env["client_id"]+"x"*64,
        "project_id":advanced_env["project_id"],
        "client_service_id":"missing",
        "run_type":"research","title":"Malformed ownership ID",
    })
    assert response.status_code==400
    assert "client_id" in response.json()["error"]


def test_client_scoped_service_runs_and_artifacts_are_isolated(client,advanced_env):
    a=client.post("/api/agency/services",json={
        "name":"Research package","category":"Research","price_minor":10000,"currency":"USD"
    })
    assert a.status_code==200
    service_id=a.json()["item"]["id"]

    assignment_a=client.post("/api/agency/client-services",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "service_id":service_id,
    })
    assert assignment_a.status_code==200
    assignment_a_id=assignment_a.json()["item"]["id"]

    assignment_b=client.post("/api/agency/client-services",json={
        "client_id":advanced_env["other_client_id"],
        "project_id":advanced_env["other_project_id"],
        "service_id":service_id,
    })
    assert assignment_b.status_code==200
    assignment_b_id=assignment_b.json()["item"]["id"]

    wrong_assignment=client.post("/api/agency/work-runs",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "client_service_id":assignment_b_id,
        "run_type":"research","title":"Cross-client attempt",
    })
    assert wrong_assignment.status_code==400

    def create_run(title):
        return client.post("/api/agency/work-runs",json={
            "client_id":advanced_env["client_id"],
            "project_id":advanced_env["project_id"],
            "client_service_id":assignment_a_id,
            "run_type":"research","title":title,
            "query":"Company-specific research",
        })

    first=create_run("Research run one")
    second=create_run("Research run two")
    assert first.status_code==200 and second.status_code==200
    first_id=first.json()["run"]["id"]
    second_id=second.json()["run"]["id"]
    assert first_id!=second_id

    # Artifact categories must match the kind of operation, not merely its client/project.
    wrong_report=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"automation","record_id":"",
        "content":{"summary":"This is not an automation run."},
    })
    assert wrong_report.status_code==400
    delivery=client.post("/api/agency/work-runs",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "client_service_id":assignment_a_id,
        "run_type":"delivery","title":"Commercial delivery operation",
    })
    assert delivery.status_code==200
    delivery_id=delivery.json()["run"]["id"]
    wrong_delivery_report=client.post(f"/api/agency/work-runs/{delivery_id}/artifacts",json={
        "artifact_type":"research_report","record_id":"",
        "content":{"summary":"Wrong operation type."},
    })
    assert wrong_delivery_report.status_code==400

    # The database itself rejects the same mismatch, even if an API check is bypassed.
    connection=sqlite3.connect(advanced.DB)
    try:
        run_scope=connection.execute(
            "SELECT client_id,project_id,client_service_id,service_id FROM agency_work_runs WHERE id=?",
            (delivery_id,),
        ).fetchone()
        with pytest.raises(sqlite3.IntegrityError,match="artifact type must match the work run type"):
            connection.execute(
                """INSERT INTO agency_run_artifacts
                   (id,run_id,client_id,project_id,client_service_id,service_id,
                    artifact_type,artifact_key,record_id,content_json,created_at)
                   VALUES(?,?,?,?,?,?,'research_report','wrong-type','','{}','2026-12-21T00:00:00')""",
                ("wrong-type-artifact",delivery_id,*run_scope),
            )
    finally:
        connection.close()

    # Work-run ownership and operation identity cannot be rewritten directly in SQLite.
    connection=sqlite3.connect(advanced.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="work run identity is immutable"):
            connection.execute(
                "UPDATE agency_work_runs SET run_type='delivery' WHERE id=?",
                (first_id,),
            )
    finally:
        connection.close()

    bad_message_contact_id=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","record_id":"",
        "content":{
            "recipient_email":"client@example.com","subject":"Scope check",
            "body":"This must be rejected before linking a contact.",
            "recipient_prospect_id":"p"*65,
        },
    })
    assert bad_message_contact_id.status_code==400
    assert "recipient_prospect_id" in bad_message_contact_id.json()["error"]

    bad_record_id=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"website","record_id":"w"*65,
    })
    assert bad_record_id.status_code==400
    assert "record_id" in bad_record_id.json()["error"]

    connection=sqlite3.connect(advanced.DB)
    try:
        company_id=connection.execute(
            "SELECT company_id FROM agency_clients WHERE id=?",
            (advanced_env["client_id"],),
        ).fetchone()[0]
    finally:
        connection.close()

    # Imported external discovery records belong only to the exact client work run.
    discovered_a=client.post("/api/agency/leads/import",json={
        "source":"test-provider","query":"specialist firms in Austin","work_run_id":first_id,
        "leads":[{"name":"Run One Prospect","website":"https://run-one-prospect.example",
                  "location":"Austin, TX","industry":"Professional services",
                  "source_url":"https://provider.example/result/one"}],
    })
    assert discovered_a.status_code==200
    assert discovered_a.json()["work_run_id"]==first_id
    discovered_b=client.post("/api/agency/leads/import",json={
        "source":"test-provider","query":"specialist firms in Boston","work_run_id":second_id,
        "leads":[{"name":"Run Two Prospect","website":"https://run-two-prospect.example",
                  "location":"Boston, MA","industry":"Professional services",
                  "source_url":"https://provider.example/result/two"}],
    })
    assert discovered_b.status_code==200
    discovery_artifacts_a=client.get(f"/api/agency/work-runs/{first_id}/artifacts").json()["items"]
    discovery_artifacts_b=client.get(f"/api/agency/work-runs/{second_id}/artifacts").json()["items"]
    discovery_report_a=next(item for item in discovery_artifacts_a if item["artifact_key"].startswith("discovery-"))
    discovery_report_b=next(item for item in discovery_artifacts_b if item["artifact_key"].startswith("discovery-"))
    assert discovery_report_a["content"]["brief"]["work_run_id"]==first_id
    assert discovery_report_a["content"]["brief"]["companies"][0]["name"]=="Run One Prospect"
    assert discovery_report_b["content"]["brief"]["work_run_id"]==second_id
    assert discovery_report_b["content"]["brief"]["companies"][0]["name"]=="Run Two Prospect"

    async def seed_core_discovery():
        state=StateManager(db_path=str(advanced.DB))
        await state.init_db()
        from sellbird.signals import seed_signal_catalog
        await seed_signal_catalog(state)
        core_run_id=await state.start_run("discover",provider="test-provider")
        await state.add_observation("FOUND_IN_SERP",company_id=company_id,
                                    value_text="Acme appeared in a scoped provider search",
                                    collector="test-provider",run_id=core_run_id)
        return core_run_id
    core_run_id=asyncio.run(seed_core_discovery())
    attached=asyncio.run(acquisition.attach_external_discovery_to_work_run(
        first_id,core_run_id,{"provider":"test-provider","query":"Acme in the target market","new_companies":1}
    ))
    assert attached["work_run_id"]==first_id
    assert attached["artifact_created"] is True
    connection=sqlite3.connect(advanced.DB)
    try:
        cost=connection.execute(
            "SELECT provider,operation,amount_micros,source_run_id FROM agency_cost_events WHERE source_run_id=?",
            (core_run_id,),
        ).fetchone()
    finally:
        connection.close()
    assert cost==("test-provider","external_discovery",0,core_run_id)
    linked_artifacts=client.get(f"/api/agency/work-runs/{first_id}/artifacts").json()["items"]
    linked_report=next(item for item in linked_artifacts if item["artifact_key"].startswith("external-discovery-"))
    assert linked_report["content"]["brief"]["source_run_id"]==core_run_id
    assert linked_report["content"]["brief"]["companies"][0]["name"]=="Acme"
    repeated_link=asyncio.run(acquisition.attach_external_discovery_to_work_run(
        first_id,core_run_id,{"provider":"test-provider","query":"Acme in the target market"}
    ))
    assert repeated_link["already_linked"] is True
    with pytest.raises(ValueError,match="already linked to a different client operation"):
        asyncio.run(acquisition.attach_external_discovery_to_work_run(
            second_id,core_run_id,{"provider":"test-provider","query":"Acme in the target market"}
        ))

    first_discovery=client.get(f"/api/agency/leads?work_run_id={first_id}").json()["items"]
    second_discovery=client.get(f"/api/agency/leads?work_run_id={second_id}").json()["items"]
    assert [item["name"] for item in first_discovery]==["Run One Prospect"]
    assert [item["name"] for item in second_discovery]==["Run Two Prospect"]
    # The bulk export must use the same client exclusion as the interactive list.
    exported_leads=client.get("/api/agency/leads/export.csv")
    assert exported_leads.status_code==200
    assert "Run One Prospect" in exported_leads.text
    assert "Run Two Prospect" in exported_leads.text
    assert "Acme" not in exported_leads.text
    assert client.post("/api/agency/leads/import",json={
        "source":"test-provider","work_run_id":"missing-run",
        "leads":[{"name":"Orphan Prospect","website":"https://orphan-prospect.example"}],
    }).status_code==404
    assert client.post("/api/discover/run",json={
        "provider":"osm","work_run_id":"missing-run",
    }).status_code==404

    # An empty research run cannot complete before its required report exists.
    empty_run=create_run("Empty research run")
    assert empty_run.status_code==200
    empty_id=empty_run.json()["run"]["id"]
    assert client.patch(f"/api/agency/work-runs/{empty_id}",json={"status":"running"}).status_code==200
    assert client.patch(f"/api/agency/work-runs/{empty_id}",json={"status":"completed"}).status_code==409

    for run_id,fact in ((first_id,"Run one private finding"),(second_id,"Run two private finding")):
        observation=client.post(f"/api/agency/leads/{company_id}/observations",json={
            "fact_type":"services","value_text":fact,"source_name":"Company website",
            "evidence_url":"https://acme.example/services","confidence":0.95,
            "work_run_id":run_id,
        })
        assert observation.status_code==200
        brief=client.post(
            f"/api/agency/leads/{company_id}/research?work_run_id={run_id}"
        )
        assert brief.status_code==200
        assert brief.json()["work_run_id"]==run_id
        assert fact in [item["value"] for item in brief.json()["verified_facts"]]

    first_brief=client.get(
        f"/api/agency/leads/{company_id}/research?work_run_id={first_id}"
    ).json()
    second_brief=client.get(
        f"/api/agency/leads/{company_id}/research?work_run_id={second_id}"
    ).json()
    assert "Run one private finding" in [item["value"] for item in first_brief["verified_facts"]]
    assert "Run two private finding" not in [item["value"] for item in first_brief["verified_facts"]]
    assert "Run two private finding" in [item["value"] for item in second_brief["verified_facts"]]
    assert "Run one private finding" not in [item["value"] for item in second_brief["verified_facts"]]

    assert client.get("/api/agency/work-runs?client_id="+advanced_env["client_id"]).json()["total"]==4
    assert client.get("/api/agency/work-runs?client_id="+advanced_env["other_client_id"]).json()["total"]==0

    uploaded=client.post("/api/agency/assets",data={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
    },files={"file":("brief.png",b"\x89PNG\r\n\x1a\nfixture","image/png")})
    assert uploaded.status_code==200
    asset_id=uploaded.json()["asset"]["id"]

    attachment=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"attachment","artifact_key":"brief-image","record_id":asset_id,
    })
    assert attachment.status_code==200
    attachment_id=attachment.json()["id"]
    foreign_attachment=client.post(f"/api/agency/work-runs/{second_id}/artifacts",json={
        "artifact_type":"attachment","artifact_key":"foreign-attachment","record_id":asset_id,
    })
    assert foreign_attachment.status_code==409

    report=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"research_report","artifact_key":"final-report",
        "content":{"title":"Acme report","findings":["Verified item"],"company":"Client A"},
    })
    assert report.status_code==200

    oversized_subject=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message",
        "content":{"recipient_email":"client@example.com","subject":"S"*251,"body":"Draft"},
    })
    assert oversized_subject.status_code==400
    oversized_body=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message",
        "content":{"recipient_email":"client@example.com","subject":"Draft","body":"B"*30001},
    })
    assert oversized_body.status_code==400
    message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"intro-email",
        "content":{"recipient_email":"client@example.com","subject":"Research summary","body":"A client-specific draft.","attachment_ids":[attachment_id]},
    })
    assert message.status_code==200
    wrong_attachment=client.post(f"/api/agency/work-runs/{second_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"wrong-attachment",
        "content":{"recipient_email":"client@example.com","subject":"Wrong run","body":"Draft","attachment_ids":[attachment_id]},
    })
    assert wrong_attachment.status_code==400
    duplicate=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"intro-email",
        "content":{"recipient_email":"client@example.com","subject":"Duplicate","body":"Draft"},
    })
    assert duplicate.status_code==409
    plain_message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"plain-email",
        "content":{"recipient_email":"client@example.com","subject":"Research summary","body":"A client-specific draft."},
    })
    assert plain_message.status_code==200

    queue_message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"queue-approval-email",
        "content":{"recipient_email":"client@example.com","subject":"Approval draft","body":"A separate client-specific draft."},
    })
    assert queue_message.status_code==200

    stop_message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"stop-status-email",
        "content":{"recipient_email":"client@example.com","subject":"Stop status test","body":"This must not enter the outbox."},
    })
    assert stop_message.status_code==200

    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"status":"running"}).status_code==200
    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"status":"completed","result_summary":"Report prepared"}).status_code==200
    closed_discovery=asyncio.run(acquisition.validate_discovery_work_run(first_id))
    assert closed_discovery.status_code==409

    first_artifacts=client.get(f"/api/agency/work-runs/{first_id}/artifacts").json()["items"]
    second_artifacts=client.get(f"/api/agency/work-runs/{second_id}/artifacts").json()["items"]
    assert {x["artifact_type"] for x in first_artifacts}=={"attachment","research_report","message"}
    assert {x["artifact_type"] for x in second_artifacts}=={"research_report"}
    assert all(x["run_id"]==first_id for x in first_artifacts)
    assert all(x["run_id"]==second_id for x in second_artifacts)
    second_brief_artifact=next(item for item in second_artifacts if item["artifact_key"].startswith("research-brief-v"))
    second_report=second_brief_artifact["content"]["brief"]["verified_facts"]
    assert "Run two private finding" in [item["value"] for item in second_report]
    assert "Run one private finding" not in [item["value"] for item in second_report]
    saved_messages=[x for x in first_artifacts if x["artifact_type"]=="message"]
    assert saved_messages and all(x["content"]["status"]=="draft" for x in saved_messages)
    assert any(x["content"]["body"]=="A client-specific draft." for x in saved_messages)
    assert any(x["content"]["body"]=="A separate client-specific draft." for x in saved_messages)
    assert client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"other","content":{"late":"write"}
    }).status_code==409

    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute(
            "UPDATE prospects SET email_verified=1,email_status='verified' WHERE id=?",
            (advanced_env["prospect_id"],),
        )
        connection.commit()
    finally:
        connection.close()

    unqualified_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{queue_message.json()['id']}/queue"
    )
    assert unqualified_queue.status_code==409
    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute(
            """INSERT INTO agency_lead_decisions
               (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
               VALUES('decision-reject',?,'reject',10,'[]','rules-v2','9999-01-01T00:00:00',?)""",
            (advanced_env["company_id"],first_id),
        )
        connection.commit()
    finally:
        connection.close()
    rejected_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{queue_message.json()['id']}/queue"
    )
    assert rejected_queue.status_code==409
    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute(
            """INSERT INTO agency_lead_decisions
               (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
               VALUES('decision-accept',?,'accept',75,'[]','rules-v2','9999-01-02T00:00:00',?)""",
            (advanced_env["company_id"],first_id),
        )
        connection.commit()
    finally:
        connection.close()

    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute(
            """INSERT INTO agency_company_observations
               (id,company_id,fact_type,value_text,value_num,source_name,evidence_url,confidence,observed_at,created_at,work_run_id)
               VALUES('late-evidence',?,'services','New evidence',NULL,'test','https://acme.example/services',0.9,
                      '9999-01-03T00:00:00','9999-01-03T00:00:00',?)""",
            (advanced_env["company_id"],first_id),
        )
        connection.commit()
    finally:
        connection.close()
    stale_decision_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{queue_message.json()['id']}/queue"
    )
    assert stale_decision_queue.status_code==409
    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute(
            """INSERT INTO agency_lead_decisions
               (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
               VALUES('decision-refreshed',?,'accept',75,'[]','rules-v2','9999-01-04T00:00:00',?)""",
            (advanced_env["company_id"],first_id),
        )
        connection.commit()
    finally:
        connection.close()

    async def add_global_suppression():
        state=StateManager(db_path=str(advanced.DB))
        await state.add_suppression("address","client@example.com","manual","test")
        return await state.list_suppressions()
    suppressions=asyncio.run(add_global_suppression())
    blocked_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{queue_message.json()['id']}/queue"
    )
    assert blocked_queue.status_code==409
    assert "globally suppressed" in blocked_queue.json()["error"]
    asyncio.run(StateManager(db_path=str(advanced.DB)).remove_suppression(suppressions[0]["id"]))
    queued=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{queue_message.json()['id']}/queue"
    )
    assert queued.status_code==200
    assert queued.json()["status"]=="pending_review"
    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute("UPDATE prospects SET status='opted_out' WHERE id=?",(advanced_env["prospect_id"],))
        connection.commit()
    finally:
        connection.close()
    blocked_stop=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{stop_message.json()['id']}/queue"
    )
    assert blocked_stop.status_code==409
    connection=sqlite3.connect(advanced.DB)
    try:
        connection.execute("UPDATE prospects SET status='new' WHERE id=?",(advanced_env["prospect_id"],))
        connection.commit()
    finally:
        connection.close()

    async def queue_and_validate():
        state=StateManager(db_path=str(advanced.DB))
        common={
            "prospect_id":advanced_env["prospect_id"],
            "to_email":"client@example.com",
            "send_at":"2027-01-01T10:00:00",
            "status":"approved","kind":"reply","approved_by":"you",
            "agency_client_id":advanced_env["client_id"],
            "agency_project_id":advanced_env["project_id"],
            "agency_client_service_id":assignment_a_id,
            "agency_service_id":service_id,
            "agency_run_id":first_id,
        }
        with_attachment_id=await state.add_outbox_item(
            **common,subject="Research summary",body="A client-specific draft.",
            agency_message_artifact_id=message.json()["id"],
        )
        attached=await state.get_outbox_item(with_attachment_id)
        attachment_verdict=await state.validate_agency_outbox_item(attached)
        plain_id=await state.add_outbox_item(
            **common,subject="Research summary",body="A client-specific draft.",
            agency_message_artifact_id=plain_message.json()["id"],
        )
        plain_item=await state.get_outbox_item(plain_id)
        valid=await state.validate_agency_outbox_item(plain_item)
        await state.add_suppression("domain","example.com","late-domain-block","test-after-queue")
        late_suppressed=await state.validate_agency_outbox_item(plain_item)
        suppressions=await state.list_suppressions()
        late_suppression_id=next(item["id"] for item in suppressions if item["value"]=="example.com")
        await state.remove_suppression(late_suppression_id)
        connection=sqlite3.connect(advanced.DB)
        try:
            connection.execute(
                """INSERT INTO agency_lead_decisions
                   (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
                   VALUES('decision-revoked',?,'reject',5,'[]','rules-v2','9999-01-05T00:00:00',?)""",
                (advanced_env["company_id"],first_id),
            )
            connection.commit()
        finally:
            connection.close()
        revoked=await state.validate_agency_outbox_item(plain_item)
        connection=sqlite3.connect(advanced.DB)
        try:
            connection.execute(
                """INSERT INTO agency_lead_decisions
                   (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
                   VALUES('decision-restored',?,'accept',75,'[]','rules-v2','9999-01-06T00:00:00',?)""",
                (advanced_env["company_id"],first_id),
            )
            connection.commit()
        finally:
            connection.close()
        refreshed=await state.validate_agency_outbox_item(plain_item)
        mismatched=await state.validate_agency_outbox_item({**plain_item,"subject":"Changed after approval"})
        return attachment_verdict,valid,revoked,refreshed,mismatched,late_suppressed
    attachment_verdict,valid,revoked,refreshed,mismatched,late_suppressed=asyncio.run(queue_and_validate())
    assert attachment_verdict[0] is False
    assert "plain-text only" in attachment_verdict[1]
    assert valid==(True,"")
    assert late_suppressed[0] is False and "globally suppressed" in late_suppressed[1]
    assert revoked[0] is False and "affirmative lead decision" in revoked[1]
    assert refreshed==(True,"")
    assert mismatched[0] is False



@pytest.mark.parametrize("bad_date",[
    "2027-04-02garbage","2027-04-020","20270202","2027-02-30",
])
def test_milestones_reject_noncanonical_dates(client,advanced_env,bad_date):
    response=client.post("/api/agency/milestones",json={
        "project_id":advanced_env["project_id"],"title":"Bad date","due_date":bad_date,
    })
    assert response.status_code==400


def test_contract_rejects_proposal_from_another_project_of_same_client(client,advanced_env):
    proposal=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["second_project_id"],
        "title":"Automation proposal",
        "currency":"USD",
        "items":[{"description":"Automation setup","quantity":1,"unit_price_minor":100}],
    })
    assert proposal.status_code==200

    contract=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "proposal_id":proposal.json()["id"],
        "title":"Website contract",
        "currency":"USD",
        "amount_minor":100,
    })
    assert contract.status_code==400
    assert "proposal must belong to the contract project" in contract.json()["error"]

    valid_contract=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "title":"Unlinked website contract",
        "currency":"USD",
        "amount_minor":100,
    })
    assert valid_contract.status_code==200
    connection=sqlite3.connect(advanced.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError,match="contract proposal must belong to the same client project"):
            connection.execute(
                "UPDATE agency_contracts SET proposal_id=? WHERE id=?",
                (proposal.json()["id"],valid_contract.json()["item"]["id"]),
            )
    finally:
        connection.close()

def test_prospect_website_demo_is_scoped_to_exact_work_run(client,advanced_env,monkeypatch):
    monkeypatch.setattr(demos.site_generator,"generate_site_copy",lambda brief,model:{})
    monkeypatch.setattr(demos.site_generator,"build_project_data",lambda brief,copy:{"pages":[],"styles":""})
    service=client.post("/api/agency/services",json={"name":"Website demo","price_minor":100})
    assert service.status_code==200
    service_id=service.json()["item"]["id"]
    assignment=client.post("/api/agency/client-services",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "service_id":service_id,
    })
    assert assignment.status_code==200
    assignment_id=assignment.json()["item"]["id"]

    def create_run(title,run_type="website"):
        response=client.post("/api/agency/work-runs",json={
            "client_id":advanced_env["client_id"],
            "project_id":advanced_env["project_id"],
            "client_service_id":assignment_id,
            "run_type":run_type,
            "title":title,
        })
        assert response.status_code==200
        return response.json()["run"]["id"]

    run_a=create_run("Website demo A")
    run_b=create_run("Website demo B")
    research_run=create_run("Research-only run","research")
    connection=sqlite3.connect(advanced.DB)
    try:
        company_id=connection.execute(
            "SELECT company_id FROM agency_clients WHERE id=?",
            (advanced_env["client_id"],),
        ).fetchone()[0]
    finally:
        connection.close()

    payload={
        "work_run_id":run_a,
        "industry":"Advisory",
        "description":"Independent advisory services for local businesses.",
        "services":["Financial planning"],
        "contact_email":"hello@acme.example",
    }
    missing_run=client.post(f"/api/agency/leads/{company_id}/demos/generate",json={
        **payload,"work_run_id":""
    })
    assert missing_run.status_code==400
    wrong_type=client.post(f"/api/agency/leads/{company_id}/demos/generate",json={**payload,"work_run_id":research_run})
    assert wrong_type.status_code==400
    created=client.post(f"/api/agency/leads/{company_id}/demos/generate",json=payload)
    assert created.status_code==200
    demo_id=created.json()["demo"]["id"]
    assert created.json()["demo"]["work_run_id"]==run_a
    assert created.json()["demo"]["project_id"]==advanced_env["project_id"]

    assert client.get(f"/api/agency/leads/{company_id}/demos").status_code==400
    listed=client.get(f"/api/agency/leads/{company_id}/demos?work_run_id={run_a}")
    assert listed.status_code==200
    assert [item["id"] for item in listed.json()["items"]]==[demo_id]
    other_run_list=client.get(f"/api/agency/leads/{company_id}/demos?work_run_id={run_b}")
    assert other_run_list.status_code==200
    assert other_run_list.json()["items"]==[]

    linked=client.post(f"/api/agency/work-runs/{run_a}/artifacts",json={
        "artifact_type":"prospect_demo","record_id":demo_id,
    })
    assert linked.status_code==200
    assert client.patch(f"/api/agency/work-runs/{run_a}",json={"status":"running"}).status_code==200
    completed=client.patch(f"/api/agency/work-runs/{run_a}",json={"status":"completed"})
    assert completed.status_code==200
    cross_run=client.post(f"/api/agency/work-runs/{run_b}/artifacts",json={
        "artifact_type":"prospect_demo","record_id":demo_id,
    })
    assert cross_run.status_code==400
    connection=sqlite3.connect(advanced.DB)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO agency_prospect_demos
                   (id,company_id,project_id,work_run_id,name,model,brief_json,created_at,updated_at)
                   VALUES('unscoped-demo',?,?, '', 'Unscoped', 'test', '{}', '2027-01-01', '2027-01-01')""",
                (company_id,advanced_env["project_id"]),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE agency_prospect_demos SET work_run_id=? WHERE id=?",
                (run_b,demo_id),
            )
    finally:
        connection.close()

def test_agency_list_filters_reject_overlong_ownership_identifiers(client, advanced_env):
    client_id = advanced_env["client_id"]
    project_id = advanced_env["project_id"]
    oversized = "x" * 65

    assert client.get("/api/agency/milestones?project_id=" + oversized).status_code == 400
    assert client.get("/api/agency/proposals?client_id=" + oversized).status_code == 400
    assert client.get("/api/agency/onboarding?client_id=" + oversized).status_code == 400
    assert client.get("/api/agency/contracts?client_id=" + oversized).status_code == 400
    assert client.get("/api/agency/client-services?client_id=" + oversized).status_code == 400
    assert client.get("/api/agency/client-services?client_id=" + client_id
                      + "&project_id=" + oversized).status_code == 400
    assert client.get("/api/agency/work-runs?client_id=" + oversized).status_code == 400
    assert client.get("/api/agency/work-runs?client_id=" + client_id
                      + "&project_id=" + oversized).status_code == 400
    assert client.get("/api/agency/work-runs?client_id=" + client_id
                      + "&client_service_id=" + oversized).status_code == 400


def test_research_brief_and_discovery_report_require_research_run_type(client,advanced_env):
    service=client.post("/api/agency/services",json={
        "name":"Research and website service","category":"Research","price_minor":10000,"currency":"USD"
    })
    assert service.status_code==200
    assignment=client.post("/api/agency/client-services",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "service_id":service.json()["item"]["id"],
    })
    assert assignment.status_code==200
    assignment_id=assignment.json()["item"]["id"]
    website_run=client.post("/api/agency/work-runs",json={
        "client_id":advanced_env["client_id"],
        "project_id":advanced_env["project_id"],
        "client_service_id":assignment_id,
        "run_type":"website","title":"Website delivery",
    })
    assert website_run.status_code==200
    run_id=website_run.json()["run"]["id"]
    company_id=advanced_env["company_id"]

    brief=client.post(f"/api/agency/leads/{company_id}/research?work_run_id={run_id}")
    assert brief.status_code==409
    assert "research work run" in brief.json()["error"]

    imported=client.post("/api/agency/leads/import",json={
        "work_run_id":run_id,
        "source":"test",
        "leads":[{"name":"Isolated Test Company","website":"https://isolated.example"}],
    })
    assert imported.status_code==409
    assert "research work runs" in imported.json()["error"]



def test_research_work_runs_keep_observations_audits_and_reports_isolated(client,advanced_env):
    service=client.post("/api/agency/services",json={
        "name":"Scoped research","category":"Research","price_minor":10000,"currency":"USD"
    })
    assert service.status_code==200
    service_id=service.json()["item"]["id"]

    def assign(client_id,project_id):
        response=client.post("/api/agency/client-services",json={
            "client_id":client_id,"project_id":project_id,"service_id":service_id,
        })
        assert response.status_code==200
        return response.json()["item"]["id"]

    assignment_a=assign(advanced_env["client_id"],advanced_env["project_id"])
    assignment_b=assign(advanced_env["client_id"],advanced_env["project_id"])
    other_assignment=assign(advanced_env["other_client_id"],advanced_env["other_project_id"])

    def create_run(client_id,project_id,assignment_id,title):
        response=client.post("/api/agency/work-runs",json={
            "client_id":client_id,"project_id":project_id,
            "client_service_id":assignment_id,"run_type":"research","title":title,
        })
        assert response.status_code==200
        return response.json()["run"]["id"]

    run_a=create_run(advanced_env["client_id"],advanced_env["project_id"],assignment_a,"Research A")
    run_b=create_run(advanced_env["client_id"],advanced_env["project_id"],assignment_b,"Research B")
    other_run=create_run(advanced_env["other_client_id"],advanced_env["other_project_id"],other_assignment,"Other client research")
    company_a=advanced_env["company_id"]
    connection=sqlite3.connect(advanced.DB)
    try:
        other_company=connection.execute(
            "SELECT company_id FROM agency_clients WHERE id=?",
            (advanced_env["other_client_id"],),
        ).fetchone()[0]
    finally:
        connection.close()

    def add_evidence(company_id,run_id,token):
        observation=client.post(f"/api/agency/leads/{company_id}/observations",json={
            "fact_type":"service_detail","value_text":token,
            "source_name":"isolated-test","evidence_url":"https://example.com/evidence",
            "confidence":0.99,"work_run_id":run_id,
        })
        assert observation.status_code==200
        audit=client.post(f"/api/agency/leads/{company_id}/audits",json={
            "website":"https://"+("acme.example" if company_id==company_a else "other.example"),
            "summary":token+" audit summary",
            "findings":[{"category":"content","severity":"warning","title":token+" audit finding","detail":token+" audit detail"}],
            "evidence":[{"url":"https://example.com/evidence","description":token}],
            "work_run_id":run_id,
        })
        assert audit.status_code==200

    add_evidence(company_a,run_a,"RUN_A_ONLY_FACT_91")
    add_evidence(company_a,run_b,"RUN_B_ONLY_FACT_72")
    add_evidence(other_company,other_run,"OTHER_CLIENT_ONLY_FACT_53")

    def build(company_id,run_id):
        response=client.post(f"/api/agency/leads/{company_id}/research?work_run_id={run_id}")
        assert response.status_code==200, response.text
        return response.json()

    assert client.patch(f"/api/agency/work-runs/{run_a}",json={"status":"running"}).status_code==200
    auto_completed=client.patch(f"/api/agency/work-runs/{run_a}",json={"status":"completed"})
    assert auto_completed.status_code==200, auto_completed.text
    auto_read=client.get(f"/api/agency/leads/{company_a}/research?work_run_id={run_a}")
    assert auto_read.status_code==200
    brief_a=auto_read.json()
    brief_b=build(company_a,run_b)
    brief_other=build(other_company,other_run)
    serialized_a=json.dumps(brief_a,ensure_ascii=False)
    serialized_b=json.dumps(brief_b,ensure_ascii=False)
    serialized_other=json.dumps(brief_other,ensure_ascii=False)
    assert "RUN_A_ONLY_FACT_91" in serialized_a
    assert "RUN_B_ONLY_FACT_72" not in serialized_a
    assert "OTHER_CLIENT_ONLY_FACT_53" not in serialized_a
    assert "RUN_B_ONLY_FACT_72" in serialized_b
    assert "RUN_A_ONLY_FACT_91" not in serialized_b
    assert "OTHER_CLIENT_ONLY_FACT_53" not in serialized_b
    assert "OTHER_CLIENT_ONLY_FACT_53" in serialized_other
    assert "RUN_A_ONLY_FACT_91" not in serialized_other
    assert "RUN_B_ONLY_FACT_72" not in serialized_other

    for run_id,brief in ((run_a,brief_a),(run_b,brief_b),(other_run,brief_other)):
        artifacts=client.get(f"/api/agency/work-runs/{run_id}/artifacts")
        assert artifacts.status_code==200
        reports=[item for item in artifacts.json()["items"] if item["artifact_type"]=="research_report"]
        assert len(reports)==1
        assert reports[0]["content"]["research_brief_id"]==brief["brief_id"]
        if run_id==run_a:
            assert reports[0]["content"]["generated_by"]=="work_run_completion"

    # A report cannot be read through a different client's company identity.
    cross_client=client.get(f"/api/agency/leads/{company_a}/research?work_run_id={other_run}")
    assert cross_client.status_code==400

    # Completion generated the run-owned report atomically; closed runs reject further evidence/report writes.
    closed_write=client.post(f"/api/agency/leads/{company_a}/research?work_run_id={run_a}")
    assert closed_write.status_code==409
