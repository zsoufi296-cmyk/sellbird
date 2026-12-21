import aiosqlite
import pytest

from sellbird.agency_artifact_linking import link_commercial_record


async def _db():
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    await db.executescript("""
    CREATE TABLE agency_work_runs (
      id TEXT PRIMARY KEY, client_id TEXT, project_id TEXT,
      client_service_id TEXT, service_id TEXT, run_type TEXT, status TEXT
    );
    CREATE TABLE agency_proposals (id TEXT PRIMARY KEY, client_id TEXT, project_id TEXT);
    CREATE TABLE agency_invoices (id TEXT PRIMARY KEY, client_id TEXT, project_id TEXT);
    CREATE TABLE agency_contracts (id TEXT PRIMARY KEY, client_id TEXT, project_id TEXT);
    CREATE TABLE agency_run_artifacts (
      id TEXT PRIMARY KEY, run_id TEXT, client_id TEXT, project_id TEXT,
      client_service_id TEXT, service_id TEXT, artifact_type TEXT,
      artifact_key TEXT, record_id TEXT, content_json TEXT, created_at TEXT,
      UNIQUE(run_id, artifact_type, artifact_key),
      UNIQUE(artifact_type, record_id)
    );
    INSERT INTO agency_work_runs VALUES
      ('run-1','client-1','project-1','assignment-1','service-1','delivery','running');
    INSERT INTO agency_proposals VALUES ('proposal-1','client-1','project-1');
    INSERT INTO agency_invoices VALUES ('invoice-1','client-1','project-1');
    INSERT INTO agency_contracts VALUES ('contract-1','client-1','project-1');
    """)
    return db


@pytest.mark.asyncio
async def test_proposal_invoice_and_contract_link_to_exact_run():
    db = await _db()
    for kind, record_id in (
        ("proposal", "proposal-1"),
        ("invoice", "invoice-1"),
        ("contract", "contract-1"),
    ):
        await link_commercial_record(
            db, work_run_id="run-1", client_id="client-1",
            project_id="project-1", artifact_type=kind, record_id=record_id,
        )
    rows = await (await db.execute(
        "SELECT artifact_type,record_id,run_id FROM agency_run_artifacts ORDER BY artifact_type"
    )).fetchall()
    assert [(r["artifact_type"], r["record_id"], r["run_id"]) for r in rows] == [
        ("contract", "contract-1", "run-1"),
        ("invoice", "invoice-1", "run-1"),
        ("proposal", "proposal-1", "run-1"),
    ]
    await db.close()


@pytest.mark.asyncio
async def test_link_rejects_wrong_client_project_and_closed_run():
    db = await _db()
    with pytest.raises(ValueError, match="exact client and project"):
        await link_commercial_record(
            db, work_run_id="run-1", client_id="client-2",
            project_id="project-2", artifact_type="proposal", record_id="proposal-1",
        )
    await db.execute("UPDATE agency_work_runs SET status='completed' WHERE id='run-1'")
    with pytest.raises(ValueError, match="open work run"):
        await link_commercial_record(
            db, work_run_id="run-1", client_id="client-1",
            project_id="project-1", artifact_type="proposal", record_id="proposal-1",
        )
    await db.close()


@pytest.mark.asyncio
async def test_commercial_records_reject_non_delivery_work_runs():
    db = await _db()
    await db.execute("UPDATE agency_work_runs SET run_type='research' WHERE id='run-1'")
    with pytest.raises(ValueError, match="only be attached to delivery work runs"):
        await link_commercial_record(
            db, work_run_id="run-1", client_id="client-1",
            project_id="project-1", artifact_type="invoice", record_id="invoice-1",
        )
    count = await (await db.execute("SELECT COUNT(*) FROM agency_run_artifacts")).fetchone()
    assert count[0] == 0
    await db.close()
