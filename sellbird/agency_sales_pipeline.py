"""Company-level sales pipeline for the AI Business System.

Stages are operator-entered or advanced from recorded Sellbird contact
statuses and classified conversation activity. Historical activity can be
reconciled explicitly. This does not read inboxes, send messages, book
meetings or trigger external actions.
"""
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
router = APIRouter(prefix="/api/agency", tags=["agency-sales-pipeline"])

STAGES = (
    "new_lead", "contacted", "interested", "qualified",
    "meeting", "proposal", "negotiation", "won", "lost",
)
TRANSITIONS = {
    "new_lead": {"contacted", "interested", "qualified", "meeting", "lost"},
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
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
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


def _transition_path(start: str, target: str) -> list[str]:
    """Find a valid evidence-respecting path through governed CRM stages."""
    if start == target:
        return []
    preferred = {
        ("new_lead","proposal"): ["interested","proposal"],
        ("contacted","proposal"): ["interested","proposal"],
        ("new_lead","negotiation"): ["interested","proposal","negotiation"],
        ("contacted","negotiation"): ["interested","proposal","negotiation"],
        ("interested","negotiation"): ["proposal","negotiation"],
        ("meeting","negotiation"): ["proposal","negotiation"],
    }
    preferred_path = preferred.get((start,target))
    if preferred_path:
        current, valid = start, True
        for step in preferred_path:
            if step not in TRANSITIONS.get(current,set()):
                valid = False
                break
            current = step
        if valid and current == target:
            return preferred_path
    queue = [(start, [])]
    visited = {start}
    while queue:
        stage, path = queue.pop(0)
        for next_stage in STAGES:
            if next_stage not in TRANSITIONS.get(stage, set()) or next_stage in visited:
                continue
            next_path = path + [next_stage]
            if next_stage == target:
                return next_path
            visited.add(next_stage)
            queue.append((next_stage, next_path))
    return []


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
        total_row = await (await db.execute(
            "SELECT COUNT(*) AS total FROM companies c LEFT JOIN agency_sales_pipeline p ON c.id=p.company_id"
            + where, tuple(params)
        )).fetchone()
        return {"items":[dict(row) for row in rows],
                "total":int(total_row["total"]),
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
            "company_id": company_id, "stage": "new_lead",
            "next_action": "", "next_action_at": "", "notes": "", "updated_at": "",
        }
        return {"item":current,"history":[dict(event) for event in events],"stages":list(STAGES)}
    finally:
        await db.close()


@router.post("/leads/{company_id}/pipeline/sync-from-contacts")
async def sync_pipeline_from_contacts(company_id: str):
    """Reconcile CRM from historical contact statuses and classified conversations."""
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        company = await (await db.execute(
            "SELECT id FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            await db.rollback()
            return JSONResponse({"error":"company not found"},404)
        rows = await (await db.execute(
            "SELECT status,COUNT(*) AS count FROM prospects WHERE company_id=? GROUP BY status",
            (company_id,)
        )).fetchall()
        counts = {str(row["status"] or "new"):int(row["count"]) for row in rows}
        conversations = await (await db.execute(
            """SELECT c.intent,c.stage,COUNT(*) AS count
               FROM conversations c JOIN prospects p ON p.id=c.prospect_id
               WHERE p.company_id=? GROUP BY c.intent,c.stage""",
            (company_id,)
        )).fetchall()
        intent_counts, conversation_stage_counts = {}, {}
        for row in conversations:
            intent = str(row["intent"] or "")
            stage = str(row["stage"] or "")
            count = int(row["count"])
            if intent:
                intent_counts[intent] = intent_counts.get(intent,0) + count
            if stage:
                conversation_stage_counts[stage] = conversation_stage_counts.get(stage,0) + count

        candidates = []
        if counts.get("meeting",0) or counts.get("meeting_booked",0):
            candidates.append("meeting")
        if intent_counts.get("accepted_offer",0) or counts.get("accepted_offer",0):
            candidates.append("proposal")
        if any(conversation_stage_counts.get(stage,0) for stage in ("negotiating","closing")):
            candidates.append("negotiation")
        if (any(counts.get(status,0) for status in ("interested","replied","accepted_offer"))
                or any(intent_counts.get(intent,0) for intent in ("interested","objection","question"))):
            candidates.append("interested")
        if counts.get("contacted",0):
            candidates.append("contacted")
        total_contacts = sum(counts.values())
        terminal_contacts = counts.get("lost",0) + counts.get("opted_out",0)
        if total_contacts and terminal_contacts == total_contacts:
            candidates.append("lost")

        current = await (await db.execute(
            "SELECT * FROM agency_sales_pipeline WHERE company_id=?", (company_id,)
        )).fetchone()
        old_stage = current["stage"] if current else "new_lead"
        if old_stage in {"won","lost"}:
            await db.commit()
            return {"synced":False,"stage":old_stage,"contact_counts":counts,
                    "intent_counts":intent_counts,"conversation_stage_counts":conversation_stage_counts,
                    "note":"Existing terminal company stage was preserved; automatic sync never reopens Won or Lost."}
        rank = {stage:index for index,stage in enumerate(STAGES)}
        target = max(candidates,key=lambda stage:rank[stage]) if candidates else ""
        if not target or rank.get(target,-1) <= rank.get(old_stage,-1):
            await db.commit()
            return {"synced":False,"stage":old_stage,"contact_counts":counts,
                    "intent_counts":intent_counts,"conversation_stage_counts":conversation_stage_counts,
                    "note":"No newer recorded contact or conversation activity can advance the company stage."}
        path = _transition_path(old_stage,target)
        if not path:
            await db.commit()
            return {"synced":False,"stage":old_stage,"contact_counts":counts,
                    "intent_counts":intent_counts,"conversation_stage_counts":conversation_stage_counts,
                    "note":f"Stage transition {old_stage} to {target} requires manual review."}
        reason = "Reconciled from Sellbird contacts/conversations: " + ", ".join(
            [f"status:{key}={counts[key]}" for key in sorted(counts)] +
            [f"intent:{key}={intent_counts[key]}" for key in sorted(intent_counts)] +
            [f"conversation_stage:{key}={conversation_stage_counts[key]}" for key in sorted(conversation_stage_counts)]
        )
        stamp = _now()
        previous = old_stage
        for next_stage in path:
            await db.execute(
                """INSERT INTO agency_sales_stage_events
                (id,company_id,from_stage,to_stage,reason,created_at)
                VALUES(?,?,?,?,?,?)""",
                (_id(),company_id,previous,next_stage,reason,stamp)
            )
            previous = next_stage
        if current:
            await db.execute(
                "UPDATE agency_sales_pipeline SET stage=?,updated_at=? WHERE company_id=?",
                (target,stamp,company_id)
            )
        else:
            await db.execute(
                """INSERT INTO agency_sales_pipeline
                (id,company_id,stage,next_action,next_action_at,notes,updated_at,created_at)
                VALUES(?,?,?,'','','',?,?)""",
                (_id(),company_id,target,stamp,stamp)
            )
        await db.commit()
        return {"synced":True,"from_stage":old_stage,"stage":target,"stage_path":path,
                "contact_counts":counts,"intent_counts":intent_counts,
                "conversation_stage_counts":conversation_stage_counts,
                "note":"Company CRM reconciled from recorded Sellbird activity. No message was sent or meeting created."}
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
