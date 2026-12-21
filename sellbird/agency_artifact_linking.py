"""Atomic linking of commercial records to their exact agency work run."""
import re
import uuid
from datetime import datetime, timezone

import aiosqlite


def validate_work_run_id(value):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > 64 or value != value.strip() or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("work_run_id must be a valid unmodified identifier")
    return value


async def link_commercial_record(db, *, work_run_id, client_id, project_id, artifact_type, record_id):
    """Attach a just-created commercial row to a matching open run on the same DB transaction."""
    try:
        run = await (await db.execute(
            "SELECT * FROM agency_work_runs WHERE id=?", (work_run_id,)
        )).fetchone()
    except aiosqlite.OperationalError as exc:
        raise ValueError("work-run artifact storage is not initialized") from exc
    if not run:
        raise ValueError("work run not found")
    if run["status"] not in {"created", "running"}:
        raise ValueError("commercial records can only be attached to an open work run")
    if run["client_id"] != client_id or run["project_id"] != project_id:
        raise ValueError("work run does not belong to this exact client and project")
    if artifact_type not in {"proposal", "invoice", "contract"}:
        raise ValueError("unsupported commercial artifact type")
    if run["run_type"] != "delivery":
        raise ValueError("proposal, invoice and contract records can only be attached to delivery work runs")
    table = {"proposal": "agency_proposals", "invoice": "agency_invoices", "contract": "agency_contracts"}[artifact_type]
    try:
        row = await (await db.execute(
            f"SELECT client_id,project_id FROM {table} WHERE id=?", (record_id,)
        )).fetchone()
    except aiosqlite.OperationalError as exc:
        raise ValueError("commercial record storage is not initialized") from exc
    if not row or row["client_id"] != client_id or row["project_id"] != project_id:
        raise ValueError("commercial record ownership does not match the work run")
    artifact_id = uuid.uuid4().hex[:12]
    try:
        await db.execute(
            """INSERT INTO agency_run_artifacts
            (id,run_id,client_id,project_id,client_service_id,service_id,
             artifact_type,artifact_key,record_id,content_json,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (artifact_id, work_run_id, run["client_id"], run["project_id"],
             run["client_service_id"], run["service_id"], artifact_type,
             "record:" + record_id, record_id, "{}",
             datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"))
        )
    except aiosqlite.OperationalError as exc:
        raise ValueError("work-run artifact storage is not initialized") from exc
    return artifact_id
