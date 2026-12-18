"""Manual company-level sales pipeline for the AI Business System.

This records operator-entered CRM stages only. It does not read inboxes,
send messages, book meetings or trigger external actions.
"""
import uuid
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sellbird.paths import PROJECT_ROOT

DB = PROJECT_ROOT / "data" / "sellbird.db"
router = APIRouter(prefix="/api/agency", tags=["agency-sales-pipeline"])

STAGES = (
    "new_lead", "contacted", "interested", "qualified",
    "meeting", "proposal", "negotiation", "won", "lost",
)
TRANSITIONS = {
    "new_lead": {"contacted", "interested", "qualified", "lost"},
    "contacted": {"interested", "qualified", "meeting", "lost"},
    "interested": {"qualified", "meeting", "proposal", "lost"},
    "qualified": {"meeting", "proposal", "negotiation", "lost"},
    "meeting": {"proposal", "negotiation", "won", "lost"},
    "proposal": {"negotiation", "won", "lost"},
    "negotiation": {"won", "lost"},
    "won": set(),
    "lost": {"new_lead", "interested"},
}


def _id():
    return uuid.uuid4().hex


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit):
    return str(value or "").strip()[:limit]


async def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(DB, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_sales_pipeline (
      id TEXT PRIMARY KEY,
      company_id TEXT NOT NULL UNIQUE REFERENCES companies(id) ON DELETE CASCADE,
      stage TEXT NOT NULL,
      next_action TEXT NOT NULL DEFAULT '',
      next_action_at TEXT NOT NULL DEFAULT '',
      notes TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_sales_stage
      ON agency_sales_pipeline(stage, updated_at DESC);
    CREATE TABLE IF NOT EXISTS agency_sales_stage_events (
      id TEXT PRIMARY KEY,
      company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      from_stage TEXT NOT NULL,
      to_stage TEXT NOT NULL,
      reason TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_sales_events_company
      ON agency_sales_stage_events(company_id, created_at DESC);
    """)
    return db


def _parse_action_at(value):
    raw = _clean(value, 64)
    if not raw:
        return ""
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


@router.get("/pipeline")
async def list_sales_pipeline(stage: str = "", limit: int = 200):
    db = await _db()
    try:
        params = []
        where = ""
        if stage:
            if stage not in STAGES:
                return JSONResponse({"error":"unknown pipeline stage"},400)
            where = " WHERE COALESCE(p.stage,'new_lead')=?"
            params.append(stage)
        limit = max(1,min(int(limit),500))
        rows = await (await db.execute(
            """SELECT COALESCE(p.id,'') AS id,c.id AS company_id,
                      COALESCE(p.stage,'new_lead') AS stage,
                      COALESCE(p.next_action,'') AS next_action,
                      COALESCE(p.next_action_at,'') AS next_action_at,
                      COALESCE(p.notes,'') AS notes,
                      COALESCE(p.updated_at,c.updated_at) AS updated_at,
                      p.created_at,c.name,c.domain,c.website,c.industry,c.location
               FROM companies c LEFT JOIN agency_sales_pipeline p ON c.id=p.company_id"""
            + where + " ORDER BY COALESCE(p.updated_at,c.updated_at) DESC LIMIT ?",
            (*params,limit)
        )).fetchall()
        counts = await (await db.execute(
            """SELECT COALESCE(p.stage,'new_lead') AS stage,COUNT(*) AS count
               FROM companies c LEFT JOIN agency_sales_pipeline p ON c.id=p.company_id
               GROUP BY COALESCE(p.stage,'new_lead')"""
        )).fetchall()
        return {"items":[dict(row) for row in rows],
                "counts":{row["stage"]:row["count"] for row in counts},
                "stages":list(STAGES)}
    finally:
        await db.close()


@router.get("/leads/{company_id}/pipeline")
async def get_company_pipeline(company_id: str):
    db = await _db()
    try:
        company = await (await db.execute("SELECT id,name FROM companies WHERE id=?", (company_id,))).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        row = await (await db.execute(
            "SELECT * FROM agency_sales_pipeline WHERE company_id=?", (company_id,)
        )).fetchone()
        events = await (await db.execute(
            "SELECT * FROM agency_sales_stage_events WHERE company_id=? ORDER BY created_at DESC,rowid DESC LIMIT 100",
            (company_id,)
        )).fetchall()
        current = dict(row) if row else {
            "id":None,"company_id":company_id,"stage":"new_lead",
            "next_action":"","next_action_at":"","notes":"","created_at":None,"updated_at":None,
        }
        return {"item":current,"history":[dict(event) for event in events],"stages":list(STAGES)}
    finally:
        await db.close()


@router.put("/leads/{company_id}/pipeline")
async def update_company_pipeline(company_id: str, request: Request):
    payload = await request.json()
    if not isinstance(payload,dict):
        return JSONResponse({"error":"request body must be an object"},400)
    stage = _clean(payload.get("stage"),32)
    if stage not in STAGES:
        return JSONResponse({"error":"stage must be one of the supported sales stages"},400)
    try:
        next_action_at = _parse_action_at(payload.get("next_action_at"))
    except (ValueError,TypeError) as exc:
        return JSONResponse({"error":f"invalid next_action_at: {exc}"},400)
    next_action = _clean(payload.get("next_action"),500)
    notes = _clean(payload.get("notes"),4000)
    reason = _clean(payload.get("reason"),500)
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        company = await (await db.execute("SELECT id FROM companies WHERE id=?", (company_id,))).fetchone()
        if not company:
            await db.rollback()
            return JSONResponse({"error":"company not found"},404)
        current = await (await db.execute(
            "SELECT * FROM agency_sales_pipeline WHERE company_id=?", (company_id,)
        )).fetchone()
        stamp = _now()
        if current:
            old_stage = current["stage"]
            if stage != old_stage and stage not in TRANSITIONS[old_stage]:
                await db.rollback()
                return JSONResponse({"error":f"invalid stage transition: {old_stage} -> {stage}"},409)
            await db.execute(
                "UPDATE agency_sales_pipeline SET stage=?,next_action=?,next_action_at=?,notes=?,updated_at=? WHERE company_id=?",
                (stage,next_action,next_action_at,notes,stamp,company_id)
            )
            if stage != old_stage:
                await db.execute(
                    "INSERT INTO agency_sales_stage_events(id,company_id,from_stage,to_stage,reason,created_at) VALUES(?,?,?,?,?,?)",
                    (_id(),company_id,old_stage,stage,reason,stamp)
                )
        else:
            if stage != "new_lead":
                await db.rollback()
                return JSONResponse({"error":"a new company pipeline entry must start at new_lead"},409)
            await db.execute(
                "INSERT INTO agency_sales_pipeline(id,company_id,stage,next_action,next_action_at,notes,updated_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (_id(),company_id,stage,next_action,next_action_at,notes,stamp,stamp)
            )
            await db.execute(
                "INSERT INTO agency_sales_stage_events(id,company_id,from_stage,to_stage,reason,created_at) VALUES(?,?,?,?,?,?)",
                (_id(),company_id,"",stage,reason or "Initial pipeline entry",stamp)
            )
        await db.commit()
        return {"success":True,"company_id":company_id,"stage":stage,
                "next_action":next_action,"next_action_at":next_action_at,"updated_at":stamp,
                "note":"CRM stage saved manually. No communication or meeting was created."}
    finally:
        await db.close()
