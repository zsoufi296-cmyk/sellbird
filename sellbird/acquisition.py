"""Evidence-led lead acquisition foundation.

Local records only: this module never scrapes, contacts, emails, publishes, or
calls paid services. External discovery adapters can be added behind explicit
source and cost controls later.
"""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sellbird.paths import PROJECT_ROOT

DB = PROJECT_ROOT / "data" / "sellbird.db"
router = APIRouter(prefix="/api/acquisition", tags=["acquisition"])
STATUSES = {"new", "researching", "qualified", "rejected", "review", "contacted", "won", "lost"}
DECISIONS = {"accept", "reject", "review"}
MAX_TEXT = 4000


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _id():
    return uuid.uuid4().hex


def _text(value, limit=500):
    return str(value or "").strip()[:limit]


def _domain(value):
    raw = _text(value, 500).lower()
    if not raw:
        return ""
    parsed = urlsplit(raw if "://" in raw else "//" + raw)
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or "." not in host or len(host) > 253:
        raise ValueError("a valid company domain is required")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("invalid internationalized domain") from exc
    if not re.fullmatch(r"[a-z0-9.-]+", host) or ".." in host:
        raise ValueError("invalid company domain")
    return host


async def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(DB, timeout=20)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS acquisition_leads (
      id TEXT PRIMARY KEY,
      company_name TEXT NOT NULL,
      domain TEXT NOT NULL UNIQUE COLLATE NOCASE,
      country TEXT NOT NULL DEFAULT '',
      industry TEXT NOT NULL DEFAULT '',
      website_url TEXT NOT NULL DEFAULT '',
      contact_data_json TEXT NOT NULL DEFAULT '{}',
      status TEXT NOT NULL DEFAULT 'new',
      score INTEGER NOT NULL DEFAULT 0,
      decision TEXT NOT NULL DEFAULT 'review',
      decision_reason TEXT NOT NULL DEFAULT '',
      source TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_acq_leads_status_score
      ON acquisition_leads(status, score DESC);
    CREATE INDEX IF NOT EXISTS idx_acq_leads_country_industry
      ON acquisition_leads(country, industry);
    CREATE TABLE IF NOT EXISTS acquisition_observations (
      id TEXT PRIMARY KEY,
      lead_id TEXT NOT NULL REFERENCES acquisition_leads(id) ON DELETE CASCADE,
      category TEXT NOT NULL,
      claim TEXT NOT NULL,
      evidence TEXT NOT NULL DEFAULT '',
      source_url TEXT NOT NULL DEFAULT '',
      observed_at TEXT NOT NULL,
      confidence REAL NOT NULL,
      verification_status TEXT NOT NULL DEFAULT 'unverified',
      content_hash TEXT NOT NULL,
      created_at TEXT NOT NULL,
      UNIQUE(lead_id, content_hash)
    );
    CREATE INDEX IF NOT EXISTS idx_acq_observations_lead
      ON acquisition_observations(lead_id, observed_at DESC);
    CREATE TABLE IF NOT EXISTS acquisition_search_runs (
      id TEXT PRIMARY KEY,
      source TEXT NOT NULL,
      query_label TEXT NOT NULL DEFAULT '',
      country TEXT NOT NULL DEFAULT '',
      industry TEXT NOT NULL DEFAULT '',
      records_found INTEGER NOT NULL DEFAULT 0,
      estimated_cost_usd REAL NOT NULL DEFAULT 0,
      actual_cost_usd REAL NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'planned',
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_acq_search_runs_created
      ON acquisition_search_runs(created_at DESC);
    """)
    return db


def _score(observations):
    """Transparent baseline score; AI reasoning is intentionally not trusted here."""
    score = 0
    reasons = []
    weights = {
        "website_gap": 25,
        "booking_gap": 20,
        "weak_mobile": 15,
        "weak_seo": 12,
        "active_ads": 8,
        "growth_signal": 10,
        "contact_available": 5,
    }
    for item in observations:
        if item["verification_status"] != "verified":
            continue
        weight = weights.get(item["category"], 0)
        if weight:
            score += weight
            reasons.append(item["category"])
    return min(score, 100), reasons


@router.get("/leads")
async def list_leads(status: str = "", country: str = "", industry: str = "",
                     q: str = "", limit: int = 100, offset: int = 0):
    if status and status not in STATUSES:
        return JSONResponse({"error": "invalid lead status"}, 400)
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    clauses, params = [], []
    for column, value in (("status", status), ("country", country), ("industry", industry)):
        if value:
            clauses.append(f"{column}=?")
            params.append(_text(value, 120))
    if q.strip():
        clauses.append("(company_name LIKE ? OR domain LIKE ?)")
        params.extend([f"%{_text(q, 120)}%", f"%{_text(q, 120)}%"])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    db = await _db()
    try:
        rows = await (await db.execute(
            "SELECT * FROM acquisition_leads" + where +
            " ORDER BY score DESC, updated_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset)
        )).fetchall()
        total = await (await db.execute(
            "SELECT COUNT(*) FROM acquisition_leads" + where, tuple(params)
        )).fetchone()
        return {"items": [dict(row) for row in rows], "total": total[0],
                "limit": limit, "offset": offset}
    finally:
        await db.close()


@router.post("/leads")
async def create_lead(request: Request):
    try:
        payload = await request.json()
        name = _text(payload.get("company_name"), 180)
        domain = _domain(payload.get("domain") or payload.get("website_url"))
        if not name or not domain:
            raise ValueError("company_name and domain are required")
        contacts = payload.get("contact_data", {})
        if not isinstance(contacts, dict):
            raise ValueError("contact_data must be an object")
        if len(json.dumps(contacts, ensure_ascii=True)) > 12000:
            raise ValueError("contact_data is too large")
        status = _text(payload.get("status") or "new", 30)
        if status not in STATUSES:
            raise ValueError("invalid lead status")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)

    lead_id, stamp = _id(), _now()
    db = await _db()
    try:
        await db.execute(
            """INSERT INTO acquisition_leads
            (id,company_name,domain,country,industry,website_url,contact_data_json,
             status,source,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (lead_id, name, domain, _text(payload.get("country"), 100),
             _text(payload.get("industry"), 120),
             _text(payload.get("website_url") or ("https://" + domain), 500),
             json.dumps(contacts, ensure_ascii=True), status,
             _text(payload.get("source"), 180), stamp, stamp)
        )
        await db.commit()
        return {"success": True, "id": lead_id, "status": status,
                "message": "Saved locally; no company was contacted."}
    except aiosqlite.IntegrityError:
        existing = await (await db.execute(
            "SELECT id FROM acquisition_leads WHERE domain=?", (domain,)
        )).fetchone()
        return JSONResponse({"error": "duplicate company domain",
                             "existing_lead_id": existing["id"] if existing else None}, 409)
    finally:
        await db.close()


@router.patch("/leads/{lead_id}")
async def update_lead(lead_id: str, request: Request):
    try:
        payload = await request.json()
        status = _text(payload.get("status"), 30)
        if status not in STATUSES:
            raise ValueError("a valid status is required")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        cur = await db.execute(
            "UPDATE acquisition_leads SET status=?,updated_at=? WHERE id=?",
            (status, _now(), lead_id)
        )
        await db.commit()
        if not cur.rowcount:
            return JSONResponse({"error": "lead not found"}, 404)
        return {"success": True, "status": status}
    finally:
        await db.close()


@router.get("/leads/{lead_id}/observations")
async def list_observations(lead_id: str):
    db = await _db()
    try:
        lead = await (await db.execute(
            "SELECT id FROM acquisition_leads WHERE id=?", (lead_id,)
        )).fetchone()
        if not lead:
            return JSONResponse({"error": "lead not found"}, 404)
        rows = await (await db.execute(
            "SELECT * FROM acquisition_observations WHERE lead_id=? ORDER BY observed_at DESC",
            (lead_id,)
        )).fetchall()
        return {"items": [dict(row) for row in rows]}
    finally:
        await db.close()


@router.post("/leads/{lead_id}/observations")
async def add_observation(lead_id: str, request: Request):
    try:
        payload = await request.json()
        category = _text(payload.get("category"), 80)
        claim = _text(payload.get("claim"), MAX_TEXT)
        evidence = _text(payload.get("evidence"), MAX_TEXT)
        source_url = _text(payload.get("source_url"), 1000)
        confidence = float(payload.get("confidence", 0.5))
        verification = _text(payload.get("verification_status") or "unverified", 20)
        if not category or not claim:
            raise ValueError("category and claim are required")
        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if verification not in {"unverified", "verified", "disputed"}:
            raise ValueError("invalid verification_status")
        if source_url and not source_url.startswith(("https://", "http://")):
            raise ValueError("source_url must use HTTP or HTTPS")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    stamp = _now()
    digest = hashlib.sha256(
        json.dumps([category, claim, evidence, source_url], ensure_ascii=True).encode()
    ).hexdigest()
    db = await _db()
    try:
        lead = await (await db.execute(
            "SELECT id FROM acquisition_leads WHERE id=?", (lead_id,)
        )).fetchone()
        if not lead:
            return JSONResponse({"error": "lead not found"}, 404)
        observation_id = _id()
        await db.execute(
            """INSERT INTO acquisition_observations
            (id,lead_id,category,claim,evidence,source_url,observed_at,confidence,
             verification_status,content_hash,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (observation_id, lead_id, category, claim, evidence, source_url,
             _text(payload.get("observed_at"), 80) or stamp, confidence,
             verification, digest, stamp)
        )
        rows = await (await db.execute(
            "SELECT category,verification_status FROM acquisition_observations WHERE lead_id=?",
            (lead_id,)
        )).fetchall()
        score, reasons = _score(rows)
        decision = "accept" if score >= 45 else "review"
        reason = "Verified signals: " + (", ".join(reasons) if reasons else "none")
        await db.execute(
            "UPDATE acquisition_leads SET score=?,decision=?,decision_reason=?,updated_at=? WHERE id=?",
            (score, decision, reason, stamp, lead_id)
        )
        await db.commit()
        return {"success": True, "id": observation_id, "score": score,
                "decision": decision, "reason": reason,
                "message": "Evidence saved. Scoring uses verified observations only."}
    except aiosqlite.IntegrityError:
        return JSONResponse({"error": "duplicate observation"}, 409)
    finally:
        await db.close()


@router.post("/leads/{lead_id}/decision")
async def set_decision(lead_id: str, request: Request):
    try:
        payload = await request.json()
        decision = _text(payload.get("decision"), 20)
        reason = _text(payload.get("reason"), 1000)
        if decision not in DECISIONS or not reason:
            raise ValueError("decision and reason are required")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        cur = await db.execute(
            "UPDATE acquisition_leads SET decision=?,decision_reason=?,updated_at=? WHERE id=?",
            (decision, reason, _now(), lead_id)
        )
        await db.commit()
        if not cur.rowcount:
            return JSONResponse({"error": "lead not found"}, 404)
        return {"success": True, "decision": decision,
                "message": "Decision recorded locally; no outreach action was triggered."}
    finally:
        await db.close()


@router.get("/costs")
async def acquisition_costs():
    db = await _db()
    try:
        row = await (await db.execute(
            """SELECT COUNT(*) AS runs, COALESCE(SUM(records_found),0) AS records,
               COALESCE(SUM(estimated_cost_usd),0) AS estimated_usd,
               COALESCE(SUM(actual_cost_usd),0) AS actual_usd
               FROM acquisition_search_runs"""
        )).fetchone()
        return {"totals": dict(row), "currency": "USD",
                "note": "No discovery provider is connected; no search costs have been incurred by this module."}
    finally:
        await db.close()
