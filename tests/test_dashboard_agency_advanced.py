"""Protected API tests for the advanced internal agency workspace."""
import asyncio
import aiosqlite
import pytest
from fastapi.testclient import TestClient
import sellbird.dashboard as dash
import sellbird.agency_advanced as advanced
import sellbird.agency_assets as assets
import sellbird.agency_finance as finance
from sellbird.models.company import Company
from sellbird.models.client import Client
from sellbird.models.project import Project
from sellbird.models.prospect import Prospect
from sellbird.state import StateManager

ORIGIN="http://127.0.0.1:5555"

@pytest.fixture
def advanced_env(tmp_path,monkeypatch):
    (tmp_path/"data").mkdir()
    database=tmp_path/"data"/"sellbird.db"
    monkeypatch.setattr(dash,"DB_PATH",database)
    monkeypatch.setattr(advanced,"DB",database)
    monkeypatch.setattr(assets,"DB",database)
    monkeypatch.setattr(finance,"DB",database)
    dash.token_store.configure(tmp_path/"data"/"dashboard-token")
    async def seed():
        state=StateManager(db_path=str(database))
        await state.init_db()
        company=await state.add_company(Company(name="Acme",domain="acme.example"))
        client_id=await state.add_client(Client(company_id=company,status="active"))
        project_id=await state.add_project(Project(client_id=client_id,name="Website build"))
        prospect_id=await state.add_prospect(Prospect(
            company_id=company,first_name="Client",last_name="Contact",
            email="client@example.com",title="Owner",status="new",email_verified=True,email_status="verified",
        ))
        other_company=await state.add_company(Company(name="Other Client",domain="other.example"))
        other_client_id=await state.add_client(Client(company_id=other_company,status="active"))
        other_project_id=await state.add_project(Project(client_id=other_client_id,name="Other project"))
        return client_id,project_id,other_client_id,other_project_id,prospect_id
    client_id,project_id,other_client_id,other_project_id,prospect_id=asyncio.run(seed())
    return {"token":dash.token_store.get(),"client_id":client_id,"project_id":project_id,
            "other_client_id":other_client_id,"other_project_id":other_project_id,
            "prospect_id":prospect_id}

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

    assert client.patch(f"/api/agency/services/{sid}",json={"active":True}).json()["success"] is True
    assignment=client.post("/api/agency/client-services",json={
        "client_id":client_id,"project_id":project,"service_id":sid
    })
    assert assignment.status_code==200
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
    assert client.post("/api/agency/proposals",json={"client_id":"missing","title":"No client","items":[{"description":"Line","unit_price_minor":100}]}).status_code==404
    assert client.post("/api/agency/onboarding",json={"client_id":"missing","title":"Orphan"}).status_code==404
    assert client.patch("/api/agency/milestones/missing",json={"status":"done"}).status_code==404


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


def test_contract_rejects_cross_client_projects_and_invalid_currency(client,advanced_env):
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

    # Commercial artifacts must retain the exact assigned catalogue service.
    proposal=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "title":"Service A proposal",
        "items":[{"description":"Research","quantity":1,"unit_price_minor":10000,"service_id":service_id}],
    })
    assert proposal.status_code==200

    other_service=client.post("/api/agency/services",json={
        "name":"Other service","category":"Automation","currency":"USD","price_minor":20000,
    })
    assert other_service.status_code==200
    other_service_id=other_service.json()["item"]["id"]
    other_assignment=client.post("/api/agency/client-services",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "service_id":other_service_id,
    })
    assert other_assignment.status_code==200
    other_proposal=client.post("/api/agency/proposals",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "title":"Other service proposal",
        "items":[{"description":"Automation","quantity":1,"unit_price_minor":20000,"service_id":other_service_id}],
    })
    assert other_proposal.status_code==200

    invoice=client.post("/api/agency/invoices",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "title":"Service A invoice",
        "items":[{"description":"Research","quantity":1,"unit_price_minor":10000,"service_id":service_id}],
    })
    assert invoice.status_code==200
    unassigned_invoice=client.post("/api/agency/invoices",json={
        "client_id":advanced_env["other_client_id"],"project_id":advanced_env["other_project_id"],
        "title":"Unassigned service invoice",
        "items":[{"description":"Research","quantity":1,"unit_price_minor":10000,"service_id":service_id}],
    })
    assert unassigned_invoice.status_code==400

    contract=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "proposal_id":proposal.json()["id"],"title":"Service A contract",
        "currency":"USD","amount_minor":10000,
    })
    assert contract.status_code==200
    wrong_contract=client.post("/api/agency/contracts",json={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
        "proposal_id":other_proposal.json()["id"],"title":"Other service contract",
        "currency":"USD","amount_minor":20000,
    })
    assert wrong_contract.status_code==200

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

    async def mutate_run_identity():
        state=StateManager(db_path=str(advanced.DB))
        async with state._connect() as db:
            await db.execute("UPDATE agency_work_runs SET service_id=? WHERE id=?",(other_service_id,first_id))
    with pytest.raises(aiosqlite.IntegrityError,match="identity is immutable"):
        asyncio.run(mutate_run_identity())

    proposal_link=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"proposal","artifact_key":"service-a-proposal","record_id":proposal.json()["id"],
    })
    assert proposal_link.status_code==200
    async def mutate_saved_artifact():
        state=StateManager(db_path=str(advanced.DB))
        async with state._connect() as db:
            await db.execute(
                "UPDATE agency_run_artifacts SET content_json='{}' WHERE run_id=? AND record_id=?",
                (first_id,proposal.json()["id"]),
            )
    with pytest.raises(aiosqlite.IntegrityError,match="artifacts are immutable"):
        asyncio.run(mutate_saved_artifact())

    wrong_proposal_link=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"proposal","artifact_key":"wrong-service-proposal","record_id":other_proposal.json()["id"],
    })
    assert wrong_proposal_link.status_code==400
    invoice_link=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"invoice","artifact_key":"service-a-invoice","record_id":invoice.json()["id"],
    })
    assert invoice_link.status_code==200
    contract_link=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"contract","artifact_key":"service-a-contract","record_id":contract.json()["item"]["id"],
    })
    assert contract_link.status_code==200
    wrong_contract_link=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"contract","artifact_key":"wrong-service-contract","record_id":wrong_contract.json()["item"]["id"],
    })
    assert wrong_contract_link.status_code==400

    assert client.get("/api/agency/work-runs?client_id="+advanced_env["client_id"]).json()["total"]==2
    assert client.get("/api/agency/work-runs?client_id="+advanced_env["other_client_id"]).json()["total"]==0

    uploaded=client.post("/api/agency/assets",data={
        "client_id":advanced_env["client_id"],"project_id":advanced_env["project_id"],
    },files={"file":("brief.png",b"\x89PNG\r\n\x1a\nfixture","image/png")})
    assert uploaded.status_code==200
    asset_id=uploaded.json()["asset"]["id"]

    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"status":"running"}).status_code==200
    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"status":"completed"}).status_code==409
    async def bypass_completion_guard():
        state=StateManager(db_path=str(advanced.DB))
        async with state._connect() as db:
            await db.execute("UPDATE agency_work_runs SET status='completed' WHERE id=?",(first_id,))
    with pytest.raises(aiosqlite.IntegrityError,match="completion requires"):
        asyncio.run(bypass_completion_guard())
    attachment=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"attachment","artifact_key":"brief-image","record_id":asset_id,
    })
    assert attachment.status_code==200
    attachment_id=attachment.json()["id"]
    foreign_attachment=client.post(f"/api/agency/work-runs/{second_id}/artifacts",json={
        "artifact_type":"attachment","artifact_key":"foreign-attachment","record_id":asset_id,
    })
    assert foreign_attachment.status_code==400

    report=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"research_report","artifact_key":"final-report",
        "content":{"title":"Acme report","findings":["Verified item"],"company":"Client A"},
    })
    assert report.status_code==200
    message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"intro-email",
        "content":{"recipient_email":"client@example.com","recipient_prospect_id":advanced_env["prospect_id"],"subject":"Research summary","body":"A client-specific draft.","attachment_ids":[attachment_id]},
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
        "content":{"recipient_email":"client@example.com","recipient_prospect_id":advanced_env["prospect_id"],"subject":"Research summary","body":"A client-specific draft."},
    })
    assert plain_message.status_code==200

    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"status":"completed","result_summary":"Report prepared"}).status_code==200
    assert client.patch(f"/api/agency/work-runs/{first_id}",json={"result_summary":"Rewrite after close"}).status_code==400
    async def mutate_terminal_run():
        state=StateManager(db_path=str(advanced.DB))
        async with state._connect() as db:
            await db.execute("UPDATE agency_work_runs SET result_summary='direct mutation' WHERE id=?",(first_id,))
    with pytest.raises(aiosqlite.IntegrityError,match="terminal work runs"):
        asyncio.run(mutate_terminal_run())

    first_artifacts=client.get(f"/api/agency/work-runs/{first_id}/artifacts").json()["items"]
    second_artifacts=client.get(f"/api/agency/work-runs/{second_id}/artifacts").json()["items"]
    assert {x["artifact_type"] for x in first_artifacts}=={"attachment","research_report","message","proposal","invoice","contract"}
    assert second_artifacts==[]
    saved_message=next(x for x in first_artifacts if x["artifact_type"]=="message")
    assert saved_message["content"]["status"]=="draft"
    assert "A client-specific draft" in saved_message["content"]["body"]
    assert client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"other","content":{"late":"write"}
    }).status_code==409

    async def direct_late_artifact_insert():
        state=StateManager(db_path=str(advanced.DB))
        async with state._connect() as db:
            await db.execute("""INSERT INTO agency_run_artifacts
                (id,run_id,client_id,project_id,client_service_id,service_id,
                 artifact_type,artifact_key,record_id,content_json,created_at)
                VALUES(?,?,?,?,?,?,'other','direct-late','','{}','2026-12-20')""",
                ("direct-late",first_id,advanced_env["client_id"],advanced_env["project_id"],
                 assignment_a_id,service_id))
    with pytest.raises(aiosqlite.IntegrityError,match="closed work runs"):
        asyncio.run(direct_late_artifact_insert())

    attachment_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{message.json()['id']}/queue"
    )
    assert attachment_queue.status_code==400
    assert "text-only" in attachment_queue.json()["error"]
    queued=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{plain_message.json()['id']}/queue"
    )
    assert queued.status_code==200
    assert queued.json()["status"]=="pending_review"
    assert queued.json()["approved_by"]==""
    assert "Nothing was sent" in queued.json()["message"]
    duplicate_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{plain_message.json()['id']}/queue"
    )
    assert duplicate_queue.status_code==409
    alternate_message=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"alternate-email",
        "content":{"recipient_email":"client@example.com","recipient_prospect_id":advanced_env["prospect_id"],
                   "subject":"Another outreach attempt","body":"A second draft for the same contact."},
    })
    assert alternate_message.status_code==200
    duplicate_contact=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{alternate_message.json()['id']}/queue"
    )
    assert duplicate_contact.status_code==409

    from sellbird.state import StateManager
    async def queue_and_validate():
        state=StateManager(db_path=str(advanced.DB))
        approved=await state.approve_outbox(queued.json()["outbox_item_id"])
        item=await state.get_outbox_item(queued.json()["outbox_item_id"])
        valid=await state.validate_agency_outbox_item(item)
        mismatched=await state.validate_agency_outbox_item({**item,"subject":"Changed after approval"})
        return approved,valid,mismatched,item
    approved,valid,mismatched,queued_item=asyncio.run(queue_and_validate())
    assert approved==1
    assert queued_item["approved_by"]=="you"
    assert queued_item["agency_service_id"]==service_id
    assert valid==(True,"")
    assert mismatched[0] is False

    async def mark_uncertain_failure():
        state=StateManager(db_path=str(advanced.DB))
        await state.update_outbox_item(
            queued_item["id"],status="failed",
            error="may have gone out: provider connection dropped after submit",
        )
    asyncio.run(mark_uncertain_failure())
    retry_draft=client.post(f"/api/agency/work-runs/{first_id}/artifacts",json={
        "artifact_type":"message","artifact_key":"retry-after-uncertain-send",
        "content":{"recipient_email":"client@example.com","recipient_prospect_id":advanced_env["prospect_id"],
                   "subject":"Retry attempt","body":"Do not send twice."},
    })
    assert retry_draft.status_code==200
    retry_queue=client.post(
        f"/api/agency/work-runs/{first_id}/messages/{retry_draft.json()['id']}/queue"
    )
    assert retry_queue.status_code==409



@pytest.mark.parametrize("bad_date",[
    "2027-04-02garbage","2027-04-020","20270202","2027-02-30",
])
def test_milestones_reject_noncanonical_dates(client,advanced_env,bad_date):
    response=client.post("/api/agency/milestones",json={
        "project_id":advanced_env["project_id"],"title":"Bad date","due_date":bad_date,
    })
    assert response.status_code==400



def test_legacy_run_artifact_table_upgrades_without_losing_rows(advanced_env):
    from sellbird import agency_advanced as module

    async def seed_and_rebuild():
        db = await module.dbopen()
        service_id = "legacy-service"
        await db.execute(
            """INSERT INTO agency_services
               (id,name,description,category,currency,price_minor,billing_type,active,created_at,updated_at)
               VALUES(?,?, '', 'Research','USD',1000,'one_time',1,'2026-12-20','2026-12-20')""",
            (service_id, "Legacy migration service"),
        )
        assignment_id = "legacy-assignment"
        await db.execute(
            """INSERT INTO agency_client_services
               (id,client_id,project_id,service_id,active,created_at,updated_at)
               VALUES(?,?,?, ?,1,'2026-12-20','2026-12-20')""",
            (assignment_id, advanced_env["client_id"], advanced_env["project_id"], service_id),
        )

        # Replace both tables with their earlier schema before invoking the
        # current migration. This simulates an operator upgrading an existing DB.
        await db.execute("DROP TABLE agency_run_artifacts")
        for trigger in (
            "trg_agency_work_run_active_service",
            "trg_agency_work_run_company",
            "trg_agency_work_run_service",
        ):
            await db.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        await db.execute("DROP TABLE agency_work_runs")
        await db.executescript("""
            CREATE TABLE agency_work_runs(
              id TEXT PRIMARY KEY,
              client_id TEXT NOT NULL,
              project_id TEXT NOT NULL,
              client_service_id TEXT NOT NULL,
              run_type TEXT NOT NULL CHECK(run_type IN ('research','website','automation','delivery','other')),
              title TEXT NOT NULL,
              query TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'created' CHECK(status IN ('created','running','completed','failed','cancelled')),
              input_json TEXT NOT NULL DEFAULT '{}',
              result_summary TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              started_at TEXT NOT NULL DEFAULT '',
              completed_at TEXT NOT NULL DEFAULT '',
              UNIQUE(id,client_id,project_id,client_service_id),
              FOREIGN KEY(project_id,client_id) REFERENCES agency_projects(id,client_id),
              FOREIGN KEY(client_service_id,client_id,project_id)
                REFERENCES agency_client_services(id,client_id,project_id)
            );
            CREATE TABLE agency_run_artifacts(
              id TEXT PRIMARY KEY,
              run_id TEXT NOT NULL,
              client_id TEXT NOT NULL,
              project_id TEXT NOT NULL,
              client_service_id TEXT NOT NULL,
              artifact_type TEXT NOT NULL CHECK(artifact_type IN
                ('research_report','website','proposal','invoice','contract','message','attachment','automation','other')),
              artifact_key TEXT NOT NULL,
              record_id TEXT NOT NULL DEFAULT '',
              content_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              UNIQUE(run_id,artifact_type,artifact_key),
              FOREIGN KEY(run_id,client_id,project_id,client_service_id)
                REFERENCES agency_work_runs(id,client_id,project_id,client_service_id) ON DELETE CASCADE
            );
        """)
        run_id = "legacy-migration-run"
        await db.execute(
            """INSERT INTO agency_work_runs
               (id,client_id,project_id,client_service_id,run_type,title,status,created_at)
               VALUES(?,?,?,?, 'research','Legacy migration','created','2026-12-20')""",
            (run_id, advanced_env["client_id"], advanced_env["project_id"], assignment_id),
        )
        await db.execute(
            """INSERT INTO agency_run_artifacts
               (id,run_id,client_id,project_id,client_service_id,artifact_type,artifact_key,record_id,content_json,created_at)
               VALUES('legacy-artifact',?,?,?,?, 'research_report','old-report','','{"kept":true}','2026-12-20')""",
            (run_id, advanced_env["client_id"], advanced_env["project_id"], assignment_id),
        )
        await db.commit()
        await db.close()

        upgraded = await module.dbopen()
        rows = await (await upgraded.execute(
            "SELECT * FROM agency_run_artifacts WHERE run_id=?", (run_id,)
        )).fetchall()
        run_row = await (await upgraded.execute(
            "SELECT * FROM agency_work_runs WHERE id=?", (run_id,)
        )).fetchone()
        columns = {row[1] for row in await (await upgraded.execute(
            "PRAGMA table_info(agency_run_artifacts)"
        )).fetchall()}
        await upgraded.execute(
            """INSERT INTO agency_run_artifacts
               (id,run_id,client_id,project_id,client_service_id,service_id,
                artifact_type,artifact_key,record_id,content_json,created_at)
               VALUES(?,?,?,?,?,?,'research_brief','new-brief','','{}','2026-12-20')""",
            ("new-artifact",run_id,advanced_env["client_id"],advanced_env["project_id"],assignment_id,service_id),
        )
        await upgraded.commit()
        fk_errors = await (await upgraded.execute("PRAGMA foreign_key_check")).fetchall()
        await upgraded.close()
        return rows, run_row, columns, fk_errors

    rows, run_row, columns, fk_errors = asyncio.run(seed_and_rebuild())
    assert len(rows) == 1
    assert rows[0]["id"] == "legacy-artifact"
    assert rows[0]["service_id"] == "legacy-service"
    assert run_row["subject_company_id"]
    assert run_row["service_id"] == "legacy-service"
    assert "service_id" in columns
    assert fk_errors == []



def test_interrupted_artifact_table_swap_restores_staged_rows(advanced_env):
    from sellbird import agency_advanced as module

    async def simulate_interrupted_swap():
        db = await module.dbopen()
        service_id = "recovery-service"
        await db.execute(
            """INSERT INTO agency_services
               (id,name,description,category,currency,price_minor,billing_type,active,created_at,updated_at)
               VALUES(?,?, '', 'Research','USD',1000,'one_time',1,'2026-12-20','2026-12-20')""",
            (service_id,"Recovery test service"),
        )
        assignment_id = "recovery-assignment"
        await db.execute(
            """INSERT INTO agency_client_services
               (id,client_id,project_id,service_id,active,created_at,updated_at)
               VALUES(?,?,?, ?,1,'2026-12-20','2026-12-20')""",
            (assignment_id,advanced_env["client_id"],advanced_env["project_id"],service_id),
        )
        client_row = await (await db.execute(
            "SELECT company_id FROM agency_clients WHERE id=?",
            (advanced_env["client_id"],),
        )).fetchone()
        run_id = "recovery-run"
        await db.execute(
            """INSERT INTO agency_work_runs
               (id,client_id,subject_company_id,project_id,client_service_id,service_id,
                run_type,title,status,input_json,created_at)
               VALUES(?,?,?,?,?,?,'research','Recovery test','created','{}','2026-12-20')""",
            (run_id,advanced_env["client_id"],client_row["company_id"],
             advanced_env["project_id"],assignment_id,service_id),
        )
        await db.execute(
            """INSERT INTO agency_run_artifacts
               (id,run_id,client_id,project_id,client_service_id,service_id,
                artifact_type,artifact_key,record_id,content_json,created_at)
               VALUES(?,?,?,?,?,?,'research_report','recovery-report','','{"preserved":true}','2026-12-20')""",
            ("recovery-artifact",run_id,advanced_env["client_id"],advanced_env["project_id"],assignment_id,service_id),
        )
        await db.commit()
        await db.execute("""
            CREATE TABLE agency_run_artifacts__new AS
            SELECT * FROM agency_run_artifacts
        """)
        staged_count = (await (await db.execute(
            "SELECT COUNT(*) FROM agency_run_artifacts__new"
        )).fetchone())[0]
        await db.execute("DROP TABLE agency_run_artifacts")
        await db.commit()
        await db.close()

        recovered = await module.dbopen()
        restored_count = (await (await recovered.execute(
            "SELECT COUNT(*) FROM agency_run_artifacts"
        )).fetchone())[0]
        staging = await (await recovered.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_run_artifacts__new'"
        )).fetchone()
        preserved = await (await recovered.execute(
            "SELECT content_json,service_id FROM agency_run_artifacts WHERE id='recovery-artifact'"
        )).fetchone()
        integrity = await (await recovered.execute("PRAGMA integrity_check")).fetchone()
        await recovered.close()
        return staged_count,restored_count,staging,integrity[0],preserved

    staged_count,restored_count,staging,integrity,preserved=asyncio.run(simulate_interrupted_swap())
    assert staged_count==restored_count==1
    assert staging is None
    assert integrity=="ok"
    assert preserved["service_id"]=="recovery-service"
    assert preserved["content_json"]=='{"preserved":true}'


def test_client_contact_listing_exposes_email_verification_state(client,advanced_env):
    response=client.get("/api/agency/leads/"+advanced_env["company_id"]+"/contacts")
    assert response.status_code==200
    contact=next(item for item in response.json()["items"] if item["id"]==advanced_env["prospect_id"])
    assert contact["email_verified"] is True
    assert contact["email_status"]=="verified"
