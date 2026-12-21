"""Internal agency appointment planning; no external calendar or booking side effects."""
import re
import uuid
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
router = APIRouter(prefix="/api/agency", tags=["agency-calendar"])


def _id():
    return uuid.uuid4().hex[:12]


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit=500):
    return str(value or "").strip()[:limit]


def _strict_id(value, field, *, required=False):
    """Validate opaque IDs without coercion, trimming, or truncation."""
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if (not isinstance(value, str) or len(value) > 64
            or value != value.strip()
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)):
        raise ValueError(f"{field} must be an unmodified identifier of at most 64 characters")
    return value


def _instant(value):
    if not isinstance(value, str) or not value or len(value) > 64 or value != value.strip():
        raise ValueError("date-times must be unmodified ISO strings with a timezone offset")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("date-times must include a timezone offset")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


async def _db():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_appointments (
      id TEXT PRIMARY KEY,
      client_id TEXT NOT NULL REFERENCES agency_clients(id) ON DELETE CASCADE,
      project_id TEXT REFERENCES agency_projects(id) ON DELETE SET NULL,
      title TEXT NOT NULL,
      description TEXT NOT NULL DEFAULT '',
      start_at TEXT NOT NULL,
      end_at TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'planned',
      notes TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_appointments_time
      ON agency_appointments(start_at, end_at, status);
    CREATE TRIGGER IF NOT EXISTS trg_agency_appointment_project_insert
    BEFORE INSERT ON agency_appointments
    WHEN NEW.project_id IS NOT NULL AND NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'appointment project must belong to its client'); END;
    CREATE TRIGGER IF NOT EXISTS trg_agency_appointment_project_update
    BEFORE UPDATE OF project_id,client_id ON agency_appointments
    WHEN NEW.project_id IS NOT NULL AND NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'appointment project must belong to its client'); END;
    """)
    return db


@router.get("/appointments")
async def list_appointments(client_id: str = "", from_at: str = "", to_at: str = ""):
    try:
        client_id = _strict_id(client_id, "client_id")
        start = _instant(from_at) if from_at else ""
        end = _instant(to_at) if to_at else ""
        if start and end and end <= start:
            raise ValueError("to_at must be later than from_at")
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        clauses, params = [], []
        if client_id:
            clauses.append("a.client_id=?")
            params.append(client_id)
        if start:
            clauses.append("a.end_at>?")
            params.append(start)
        if end:
            clauses.append("a.start_at<?")
            params.append(end)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = await (await db.execute(
            "SELECT a.*,c.name AS client_name FROM agency_appointments a "
            "JOIN agency_clients ac ON ac.id=a.client_id "
            "JOIN companies c ON c.id=ac.company_id" + where +
            " ORDER BY a.start_at", tuple(params)
        )).fetchall()
        return {"items": [dict(row) for row in rows]}
    finally:
        await db.close()


@router.post("/appointments")
async def create_appointment(request: Request):
    payload = await request.json()
    title = _clean(payload.get("title"), 180)
    try:
        client_id = _strict_id(payload.get("client_id"), "client_id", required=True)
        project_id = _strict_id(payload.get("project_id"), "project_id")
        start = _instant(payload.get("start_at"))
        end = _instant(payload.get("end_at"))
        if end <= start:
            raise ValueError("end_at must be later than start_at")
        start_dt = datetime.fromisoformat(start)
        end_dt = datetime.fromisoformat(end)
        if (end_dt - start_dt).total_seconds() > 24 * 60 * 60:
            raise ValueError("appointment duration cannot exceed 24 hours")
        if not client_id or not title:
            raise ValueError("client and title are required")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)

    db = await _db()
    try:
        # Serialize overlap checks so simultaneous requests cannot reserve the same slot.
        await db.execute("BEGIN IMMEDIATE")
        client = await (await db.execute(
            "SELECT id FROM agency_clients WHERE id=?", (client_id,)
        )).fetchone()
        if not client:
            await db.rollback()
            return JSONResponse({"error": "client not found"}, 404)
        if project_id:
            project = await (await db.execute(
                "SELECT id,client_id FROM agency_projects WHERE id=?", (project_id,)
            )).fetchone()
            if not project:
                await db.rollback()
                return JSONResponse({"error": "project not found"}, 404)
            if project["client_id"] != client_id:
                await db.rollback()
                return JSONResponse({"error": "project does not belong to this client"}, 400)
        conflict = await (await db.execute(
            """SELECT id,title,start_at,end_at FROM agency_appointments
               WHERE status='planned' AND start_at<? AND end_at>? LIMIT 1""",
            (end, start)
        )).fetchone()
        if conflict:
            await db.rollback()
            return JSONResponse({
                "error": "time conflict with an existing planned appointment",
                "conflict": dict(conflict)
            }, 409)
        appointment_id = _id()
        stamp = _now()
        await db.execute(
            """INSERT INTO agency_appointments
            (id,client_id,project_id,title,description,start_at,end_at,status,notes,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,'planned',?,?,?)""",
            (appointment_id, client_id, project_id or None, title,
             _clean(payload.get("description"), 4000), start, end,
             _clean(payload.get("notes"), 4000), stamp, stamp)
        )
        await db.commit()
        return {
            "id": appointment_id, "status": "planned",
            "start_at": start, "end_at": end,
            "message": "Saved as an internal appointment plan. No calendar invite or booking was created."
        }
    finally:
        await db.close()


@router.patch("/appointments/{appointment_id}")
async def update_appointment(appointment_id: str, request: Request):
    payload = await request.json()
    try:
        appointment_id = _strict_id(appointment_id, "appointment_id", required=True)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    status = payload.get("status", "")
    if not isinstance(status, str) or status not in {"planned", "completed", "cancelled"}:
        return JSONResponse({"error": "invalid appointment status"}, 400)
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute(
            "SELECT id,start_at,end_at FROM agency_appointments WHERE id=?", (appointment_id,)
        )).fetchone()
        if not row:
            await db.rollback()
            return JSONResponse({"error": "appointment not found"}, 404)
        if status == "planned":
            conflict = await (await db.execute(
                """SELECT id,title FROM agency_appointments
                   WHERE id!=? AND status='planned' AND start_at<? AND end_at>? LIMIT 1""",
                (appointment_id, row["end_at"], row["start_at"])
            )).fetchone()
            if conflict:
                await db.rollback()
                return JSONResponse({
                    "error": "time conflict with an existing planned appointment",
                    "conflict": dict(conflict)
                }, 409)
        await db.execute(
            "UPDATE agency_appointments SET status=?,updated_at=? WHERE id=?",
            (status, _now(), appointment_id)
        )
        await db.commit()
        return {
            "success": True, "status": status,
            "message": "Internal calendar status only; no external calendar was changed."
        }
    finally:
        await db.close()
