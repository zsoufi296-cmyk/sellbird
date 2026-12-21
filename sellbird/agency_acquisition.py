"""Evidence-led acquisition workspace: leads, sourced facts, audits and cost control.

This module is local-first. Website scans are operator-initiated, public-only,
same-origin and tightly bounded. It never contacts, emails, books, publishes or
calls a paid provider. Discovery records are imported or entered by the operator.
"""
import csv
import io
import ipaddress
import json
import math
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from sellbird.agents.research import ResearchAgent
from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
router = APIRouter(prefix="/api/agency", tags=["agency-acquisition"])

MAX_BATCH = 100
MAX_COST_MICROS = 10_000_000_000
LEAD_RULES_VERSION = "rules-v2"


def _id():
    return uuid.uuid4().hex


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit=500):
    return str(value or "").strip()[:limit]


def _strict_lead_text(value, field, limit):
    """Reject overlong identity fields instead of truncating them into collisions."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > limit:
        raise ValueError(f"{field} must be at most {limit} characters")
    return value.strip()


def _strict_identifier(value, field, *, required=False):
    """Validate an opaque database identifier without coercion or truncation."""
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > 64:
        raise ValueError(f"{field} must be at most 64 characters")
    if value != value.strip() or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError(f"{field} contains invalid whitespace or characters")
    return value


def _strict_work_run_id(value, *, required=False):
    return _strict_identifier(value, "work_run_id", required=required)


def _domain(value):
    raw = _clean(value, 2048)
    if not raw:
        return ""
    candidate = raw if "://" in raw else "https://" + raw
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("website must be a valid http(s) URL or domain")
    if parsed.username or parsed.password:
        raise ValueError("website URL cannot contain credentials")
    host = parsed.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("website must use a public domain, not an IP literal")
    if host.startswith("www."):
        host = host[4:]
    if host == "localhost" or "." not in host:
        raise ValueError("website must use a public domain")
    return host.encode("idna").decode("ascii")


def _http_url(value, required=False):
    raw = _clean(value, 2048)
    if not raw and not required:
        return ""
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("evidence_url must be an absolute http(s) URL")
    if parsed.username or parsed.password:
        raise ValueError("evidence_url cannot contain credentials")
    return raw


async def _db():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_discovery_runs (
      id TEXT PRIMARY KEY, source TEXT NOT NULL, query TEXT NOT NULL DEFAULT '',
      work_run_id TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'completed', records_seen INTEGER NOT NULL DEFAULT 0,
      records_added INTEGER NOT NULL DEFAULT 0, records_updated INTEGER NOT NULL DEFAULT 0,
      started_at TEXT NOT NULL, completed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS agency_company_observations (
      id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      fact_type TEXT NOT NULL, value_text TEXT NOT NULL DEFAULT '',
      value_num REAL, source_name TEXT NOT NULL DEFAULT '',
      evidence_url TEXT NOT NULL DEFAULT '', confidence REAL NOT NULL,
      observed_at TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_obs_company
      ON agency_company_observations(company_id, observed_at DESC);
    CREATE TABLE IF NOT EXISTS agency_website_audits (
      id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      website TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
      score INTEGER, findings_json TEXT NOT NULL DEFAULT '[]',
      summary TEXT NOT NULL DEFAULT '', evidence_json TEXT NOT NULL DEFAULT '[]',
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_audits_company
      ON agency_website_audits(company_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS agency_lead_decisions (
      id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      decision TEXT NOT NULL, score INTEGER NOT NULL, reasons_json TEXT NOT NULL,
      rules_version TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_decisions_company
      ON agency_lead_decisions(company_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS agency_personalization_drafts (
      id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      service_recommendation TEXT NOT NULL, report_text TEXT NOT NULL,
      message_draft TEXT NOT NULL, follow_up_draft TEXT NOT NULL,
      evidence_json TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_personalization_company
      ON agency_personalization_drafts(company_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS agency_research_briefs (
      id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      version INTEGER NOT NULL, brief_json TEXT NOT NULL, created_at TEXT NOT NULL,
      UNIQUE(company_id, version)
    );
    CREATE INDEX IF NOT EXISTS idx_agency_research_company
      ON agency_research_briefs(company_id, version DESC);
    CREATE TABLE IF NOT EXISTS agency_cost_events (
      id TEXT PRIMARY KEY, run_id TEXT REFERENCES agency_discovery_runs(id) ON DELETE SET NULL,
      provider TEXT NOT NULL DEFAULT 'manual', operation TEXT NOT NULL,
      currency TEXT NOT NULL DEFAULT 'USD', amount_micros INTEGER NOT NULL,
      note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
      source_run_id TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS agency_discovery_run_items (
      id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES agency_discovery_runs(id) ON DELETE CASCADE,
      company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      source TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '',
      external_id TEXT NOT NULL DEFAULT '', query TEXT NOT NULL DEFAULT '',
      work_run_id TEXT NOT NULL DEFAULT '', imported_at TEXT NOT NULL,
      UNIQUE(run_id, company_id)
    );
    CREATE INDEX IF NOT EXISTS idx_agency_run_items_company
      ON agency_discovery_run_items(company_id, imported_at DESC);
    """)
    # Additive, backward-compatible discovery ownership columns. Legacy global
    # discovery history remains unscoped and is never silently assigned to a client run.
    for table in ("agency_discovery_runs", "agency_discovery_run_items"):
        columns = {row[1] for row in await (await db.execute(f"PRAGMA table_info({table})")).fetchall()}
        if "work_run_id" not in columns:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN work_run_id TEXT NOT NULL DEFAULT ''")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_agency_discovery_work_run ON agency_discovery_run_items(work_run_id, company_id, imported_at DESC)")

    # Additive, backward-compatible run ownership columns. Legacy company-level
    # records retain an empty work_run_id and are never silently assigned to a run.
    run_owned_tables = (
        "agency_company_observations", "agency_website_audits",
        "agency_lead_decisions", "agency_personalization_drafts",
        "agency_research_briefs",
    )
    for table in run_owned_tables:
        columns = {row[1] for row in await (await db.execute(f"PRAGMA table_info({table})")).fetchall()}
        if "work_run_id" not in columns:
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN work_run_id TEXT NOT NULL DEFAULT ''")
            except aiosqlite.OperationalError:
                # Another request may have completed the same additive migration.
                columns = {row[1] for row in await (await db.execute(f"PRAGMA table_info({table})")).fetchall()}
                if "work_run_id" not in columns:
                    raise
        await db.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_work_run ON {table}(work_run_id, company_id, created_at DESC)"
        )
    cost_columns = {row[1] for row in await (await db.execute("PRAGMA table_info(agency_cost_events)")).fetchall()}
    if "source_run_id" not in cost_columns:
        try:
            await db.execute("ALTER TABLE agency_cost_events ADD COLUMN source_run_id TEXT NOT NULL DEFAULT ''")
        except aiosqlite.OperationalError:
            # Another first request may have completed the same additive migration.
            cost_columns = {row[1] for row in await (await db.execute("PRAGMA table_info(agency_cost_events)")).fetchall()}
            if "source_run_id" not in cost_columns:
                raise
    await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_agency_cost_source_run ON agency_cost_events(source_run_id) WHERE source_run_id != ''")
    return db


async def _validate_work_run(db, work_run_id: str, company_id: str):
    """Return a client-scoped run or None; reject missing/cross-company links."""
    try:
        run_id = _strict_work_run_id(work_run_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    if not run_id:
        return None
    try:
        row = await (await db.execute(
            """SELECT r.id,r.client_id,r.project_id,r.client_service_id,r.service_id,
                      r.run_type,r.status,ac.company_id
               FROM agency_work_runs r
               JOIN agency_clients ac ON ac.id=r.client_id
               WHERE r.id=?""",
            (run_id,),
        )).fetchone()
    except aiosqlite.OperationalError:
        return JSONResponse({"error":"client work-run workspace is not initialized"},409)
    if not row:
        return JSONResponse({"error":"work run not found or is not linked to an agency client"},404)
    if row["company_id"] != company_id:
        return JSONResponse({"error":"work run belongs to a different company/client"},400)
    return dict(row)


def _work_run_filter(work_run_id: str, column: str = "work_run_id"):
    value = _strict_work_run_id(work_run_id)
    return (f" AND {column}=?", [value]) if value else ("", [])


async def validate_discovery_work_run(work_run_id: str):
    """Fail before any provider call unless this exact client operation is open."""
    try:
        run_id = _strict_work_run_id(work_run_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    if not run_id:
        return None
    db = await _db()
    try:
        row = await (await db.execute(
            "SELECT id,status FROM agency_work_runs WHERE id=?", (run_id,)
        )).fetchone()
        if not row:
            return JSONResponse({"error":"work run not found"},404)
        if row["status"] not in {"created","running"}:
            return JSONResponse({"error":"work run is closed; external discovery cannot start"},409)
        return dict(row)
    finally:
        await db.close()


async def attach_external_discovery_to_work_run(work_run_id: str, source_run_id: str,
                                                report_data: dict):
    """Persist one core collector run and its evidence as one client-owned report."""
    work_run_id = _strict_work_run_id(work_run_id, required=True)
    source_run_id = _strict_work_run_id(source_run_id, required=True)
    db = await _db()
    discovery_id = _id()
    stamp = _now()
    try:
        await db.execute("BEGIN IMMEDIATE")
        work_run = await (await db.execute(
            "SELECT id,client_id,project_id,client_service_id,service_id,status "
            "FROM agency_work_runs WHERE id=?", (work_run_id,)
        )).fetchone()
        if not work_run:
            raise ValueError("work run not found")
        if work_run["status"] not in {"created","running"}:
            raise ValueError("work run is closed; discovery results cannot be attached")
        prior_link = await (await db.execute(
            "SELECT run_id FROM agency_cost_events WHERE source_run_id=?", (source_run_id,)
        )).fetchone()
        if prior_link:
            prior_discovery = await (await db.execute(
                "SELECT id,work_run_id FROM agency_discovery_runs WHERE id=?", (prior_link["run_id"],)
            )).fetchone()
            if prior_discovery and prior_discovery["work_run_id"] == work_run_id:
                return {"discovery_run_id":prior_discovery["id"],"work_run_id":work_run_id,
                        "companies":0,"artifact_created":False,"already_linked":True}
            raise ValueError("this provider discovery run is already linked to a different client operation")
        rows = await (await db.execute(
            """SELECT DISTINCT c.id,c.name,c.domain,c.website,c.description,c.industry,
                      c.company_size,c.location,c.source,c.source_url,c.phone,c.external_id
               FROM companies c JOIN observations o ON o.company_id=c.id
               WHERE o.run_id=? ORDER BY c.name,c.id""",
            (source_run_id,)
        )).fetchall()
        companies = [dict(row) for row in rows]
        query = _clean(report_data.get("query"),500)
        provider = _clean(report_data.get("provider"),80) or "unknown"
        await db.execute(
            """INSERT INTO agency_discovery_runs
            (id,source,query,work_run_id,status,records_seen,records_added,records_updated,started_at,completed_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (discovery_id,provider,query,work_run_id,"completed",len(companies),
             int(report_data.get("new_companies") or 0),int(report_data.get("known_companies") or 0),stamp,stamp)
        )
        try:
            actual_cost = float(report_data.get("actual_cost") or 0.0)
        except (TypeError,ValueError):
            actual_cost = 0.0
        if actual_cost < 0 or not math.isfinite(actual_cost):
            raise ValueError("discovery report contains an invalid actual cost")
        await db.execute(
            """INSERT OR IGNORE INTO agency_cost_events
            (run_id,provider,operation,currency,amount_micros,note,created_at,source_run_id)
            VALUES(?,?,?,?,?,?,?,?)""",
            (discovery_id,provider,"external_discovery","USD",int(round(actual_cost*1_000_000)),
             "Linked to client work run "+work_run_id,stamp,source_run_id)
        )
        for company in companies:
            await db.execute(
                """INSERT OR IGNORE INTO agency_discovery_run_items
                (id,run_id,company_id,source,source_url,external_id,query,work_run_id,imported_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (_id(),discovery_id,company["id"],provider,company.get("source_url") or "",
                 company.get("external_id") or "",query,work_run_id,stamp)
            )
        brief = {
            "title":"External discovery report","work_run_id":work_run_id,
            "discovery_run_id":discovery_id,"source_run_id":source_run_id,
            "query":query,"source":provider,"summary":report_data,
            "companies":companies,
            "note":"Provider discovery results linked to this exact client operation. No company was contacted.",
        }
        await db.execute(
            """INSERT INTO agency_run_artifacts
            (id,run_id,client_id,project_id,client_service_id,service_id,
             artifact_type,artifact_key,record_id,content_json,created_at)
            VALUES(?,?,?,?,?,?,'research_report',?,'',?,?)""",
            (_id(),work_run_id,work_run["client_id"],work_run["project_id"],
             work_run["client_service_id"],work_run["service_id"],
             "external-discovery-"+discovery_id,json.dumps({"brief":brief},ensure_ascii=False),stamp)
        )
        await db.commit()
        return {"discovery_run_id":discovery_id,"work_run_id":work_run_id,
                "companies":len(companies),"artifact_created":True}
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


def _lead_dict(row):
    item = dict(row)
    return item


@router.get("/leads")
async def list_global_leads(q: str = "", industry: str = "", location: str = "",
                            source: str = "", work_run_id: str = "", limit: int = 100, offset: int = 0):
    db = await _db()
    try:
        # Agency clients are already in the delivery workspace, not acquisition
        # prospects. Keep them out of the global lead list even when a discovery
        # provider observes the same company during a client-scoped research run.
        clauses, params = [
            "NOT EXISTS (SELECT 1 FROM agency_clients ac WHERE ac.company_id=companies.id)"
        ], []
        q = _clean(q, 160)
        if q:
            clauses.append("(name LIKE ? OR domain LIKE ? OR website LIKE ?)")
            params.extend(["%" + q + "%"] * 3)
        for column, value in (("industry", industry), ("location", location), ("source", source)):
            value = _clean(value, 160)
            if value:
                clauses.append(f"{column} LIKE ?")
                params.append("%" + value + "%")
        try:
            work_run_id = _strict_work_run_id(work_run_id)
        except ValueError as exc:
            return JSONResponse({"error":str(exc)},400)
        if work_run_id:
            run = await (await db.execute(
                "SELECT id,status FROM agency_work_runs WHERE id=?", (work_run_id,)
            )).fetchone()
            if not run:
                return JSONResponse({"error":"work run not found"},404)
            clauses.append("EXISTS (SELECT 1 FROM agency_discovery_run_items dri WHERE dri.company_id=companies.id AND dri.work_run_id=?)")
            params.append(work_run_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        limit = max(1, min(int(limit), 500))
        offset = max(0, min(int(offset), 1_000_000))
        rows = await (await db.execute(
            "SELECT id,name,domain,website,description,industry,company_size,location,"
            "source,source_url,phone,external_id,created_at,updated_at FROM companies"
            + where + " ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset)
        )).fetchall()
        count = await (await db.execute(
            "SELECT COUNT(*) FROM companies" + where, tuple(params)
        )).fetchone()
        return {"items": [_lead_dict(row) for row in rows], "total": int(count[0]),
                "limit": limit, "offset": offset}
    finally:
        await db.close()


def _spreadsheet_safe_cell(value):
    text = str(value or "")
    if text.lstrip()[:1] in {"=","+","-","@","\t","\r"}:
        return "'" + text
    return text


@router.get("/leads/export.csv")
async def export_global_leads_csv(q: str = "", industry: str = "", location: str = "",
                                  source: str = "", limit: int = 10000):
    """Export company-level Global Leads only; formula-like cells are neutralized."""
    db = await _db()
    try:
        # Match the interactive lead list: existing agency clients are not
        # prospects and must not leak into a bulk acquisition export.
        clauses, params = [
            "NOT EXISTS (SELECT 1 FROM agency_clients ac WHERE ac.company_id=companies.id)"
        ], []
        q = _clean(q,160)
        if q:
            clauses.append("(name LIKE ? OR domain LIKE ? OR website LIKE ?)")
            params.extend(["%" + q + "%"] * 3)
        for column,value in (("industry",industry),("location",location),("source",source)):
            value = _clean(value,160)
            if value:
                clauses.append(f"{column} LIKE ?")
                params.append("%" + value + "%")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        total_row = await (await db.execute(
            "SELECT COUNT(*) FROM companies" + where,tuple(params)
        )).fetchone()
        total = int(total_row[0])
        limit = max(1,min(int(limit),10000))
        rows = await (await db.execute(
            "SELECT id,name,domain,website,industry,company_size,location,description,"
            "source,source_url,phone,external_id,created_at,updated_at FROM companies" +
            where + " ORDER BY updated_at DESC LIMIT ?",
            (*params,limit)
        )).fetchall()
        output = io.StringIO(newline="")
        writer = csv.writer(output,lineterminator="\r\n")
        headers = ["id","name","domain","website","industry","company_size","location",
                   "description","source","source_url","phone","external_id","created_at","updated_at"]
        writer.writerow(headers)
        for row in rows:
            writer.writerow([_spreadsheet_safe_cell(row[key]) for key in headers])
        return PlainTextResponse(
            output.getvalue(),media_type="text/csv",
            headers={
                "Content-Disposition":'attachment; filename="sellbird-global-leads.csv"',
                "Cache-Control":"no-store",
                "X-Export-Count":str(len(rows)),
                "X-Export-Total":str(total),
                "X-Export-Truncated":"true" if total > len(rows) else "false",
            }
        )
    finally:
        await db.close()


@router.get("/leads/{company_id}/contacts")
async def list_global_lead_contacts(company_id: str):
    """List linked people; imported contacts are never assumed email-verified."""
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        rows = await (await db.execute(
            """SELECT id,first_name,last_name,title,seniority,department,email,
                      email_status,phone,linkedin_url,source,source_url,status,
                      created_at,updated_at
               FROM prospects WHERE company_id=? ORDER BY updated_at DESC LIMIT 200""",
            (company_id,)
        )).fetchall()
        return {"items":[dict(row) for row in rows],"total":len(rows)}
    finally:
        await db.close()


@router.post("/leads/{company_id}/contacts")
async def create_global_lead_contact(company_id: str, request: Request):
    """Create a linked Sellbird prospect in guess state; never verifies or sends."""
    payload = await request.json()
    if not isinstance(payload,dict):
        return JSONResponse({"error":"request body must be an object"},400)
    first_name = _clean(payload.get("first_name"),100)
    last_name = _clean(payload.get("last_name"),100)
    title = _clean(payload.get("title"),120)
    email = _clean(payload.get("email"),254).lower()
    source = _clean(payload.get("source"),80) or "manual_research"
    seniority = _clean(payload.get("seniority"),32) or "individual"
    try:
        if not first_name or not last_name or not title:
            raise ValueError("first_name, last_name and title are required")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email):
            raise ValueError("a valid email address is required")
        if seniority not in {"c_suite","vp","director","manager","individual"}:
            raise ValueError("seniority must be c_suite, vp, director, manager or individual")
        source_url = _http_url(payload.get("source_url"),required=True)
        linkedin_url = _http_url(payload.get("linkedin_url")) if _clean(payload.get("linkedin_url"),500) else ""
        if linkedin_url and (urlsplit(linkedin_url).hostname or "").lower() not in {"linkedin.com","www.linkedin.com"}:
            raise ValueError("linkedin_url must point to linkedin.com")
    except (ValueError,TypeError) as exc:
        return JSONResponse({"error":str(exc)},400)

    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id,name,industry,company_size FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        existing = await (await db.execute(
            "SELECT id,company_id,email_status FROM prospects WHERE lower(email)=?", (email,)
        )).fetchone()
        if existing:
            if existing["company_id"] != company_id:
                return JSONResponse({"error":"email is already linked to a different company"},409)
            return {"success":True,"created":False,"contact_id":existing["id"],
                    "email_status":existing["email_status"] or "guess","note":"Existing contact reused; no email was sent."}
        if linkedin_url:
            existing = await (await db.execute(
                "SELECT id,company_id,email_status FROM prospects WHERE linkedin_url=?", (linkedin_url,)
            )).fetchone()
            if existing:
                if existing["company_id"] != company_id:
                    return JSONResponse({"error":"LinkedIn profile is already linked to a different company"},409)
                return {"success":True,"created":False,"contact_id":existing["id"],
                        "email_status":existing["email_status"] or "guess","note":"Existing contact reused; no email was sent."}
    finally:
        await db.close()

    from sellbird.models.prospect import Prospect
    from sellbird.state import StateManager
    state = StateManager(db_path=str(_db_path()))
    await state.init_db()
    contact = Prospect(
        id=_id(), company_id=company_id, first_name=first_name, last_name=last_name,
        title=title, email=email, email_status="guess", email_verified=False,
        phone=_clean(payload.get("phone"),80), linkedin_url=linkedin_url,
        seniority=seniority,
        department=_clean(payload.get("department"),80), source=source,
        source_url=source_url, status="new", company=company["name"],
        industry=company["industry"] or "", company_size=company["company_size"] or "",
    )
    candidate_id = contact.id
    contact_id = await state.add_prospect(contact,lead_source="other")
    saved_contact = await state.get_prospect(contact_id)
    if not saved_contact or saved_contact.company_id != company_id:
        return JSONResponse({"error":"email or LinkedIn profile is already linked to a different company"},409)
    return {"success":True,"created":contact_id == candidate_id,"contact_id":contact_id,
            "email_status":saved_contact.email_status if saved_contact and saved_contact.email_status else "guess",
            "note":"Contact linked to Sellbird; nothing was sent."}


async def _dns_records(name: str, record_type: str):
    """Return DNS answers, [] for a valid no-answer, or None when DNS is unavailable."""
    import dns.asyncresolver
    import dns.exception
    import dns.resolver
    try:
        answers = await dns.asyncresolver.resolve(name,record_type,lifetime=2.5)
        if record_type == "MX":
            return sorted({str(item.exchange).rstrip(".") or "." for item in answers})
        records = []
        for item in answers:
            parts = getattr(item,"strings",None)
            value = b"".join(parts).decode("utf-8",errors="replace") if parts is not None else str(item).strip('"')
            records.append(value)
        return records
    except (dns.resolver.NoAnswer,dns.resolver.NXDOMAIN):
        return []
    except (dns.exception.DNSException,OSError):
        return None


@router.get("/leads/{company_id}/email-readiness")
async def inspect_company_email_readiness(company_id: str):
    """Inspect public DNS mail-authentication records only; never sends email."""
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id,name,domain,website FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        try:
            domain = _domain(company["domain"] or company["website"])
        except ValueError as exc:
            return JSONResponse({"error":f"company domain is invalid: {exc}"},400)
    finally:
        await db.close()

    selectors = ("default","google","selector1","selector2","s1","s2","k1","mail")
    lookups = [
        _dns_records(domain,"MX"),
        _dns_records(domain,"TXT"),
        _dns_records(f"_dmarc.{domain}","TXT"),
        *[_dns_records(f"{selector}._domainkey.{domain}","TXT") for selector in selectors],
    ]
    results = await asyncio.gather(*lookups)
    mx_records, root_txt, dmarc_txt = results[:3]
    def valid_dkim_record(record):
        tags = {}
        for part in str(record).split(";"):
            if "=" in part:
                key,value = part.split("=",1)
                tags[key.strip().lower()] = value.strip()
        return bool(tags.get("p")) and tags.get("v","DKIM1").upper() == "DKIM1"
    dkim_found = [selector for selector,result in zip(selectors,results[3:])
                  if result and any(valid_dkim_record(record) for record in result)]
    spf_records = [item for item in (root_txt or []) if item.lower().startswith("v=spf1")]
    dmarc_records = [item for item in (dmarc_txt or []) if item.lower().startswith("v=dmarc1")]
    spf = "unavailable" if root_txt is None else "missing" if not spf_records else "multiple" if len(spf_records)>1 else "present"
    dmarc = "unavailable" if dmarc_txt is None else "missing" if not dmarc_records else "multiple" if len(dmarc_records)>1 else "present"
    dmarc_policy = ""
    if len(dmarc_records)==1:
        match = re.search(r"(?:^|;)\s*p\s*=\s*(none|quarantine|reject)",dmarc_records[0],re.I)
        dmarc_policy = match.group(1).lower() if match else "invalid_or_missing"
    spf_policy = ""
    if len(spf_records)==1:
        spf_policy = "hardfail" if re.search(r"(?:^|\s)-all(?:\s|$)",spf_records[0],re.I) else "softfail" if re.search(r"(?:^|\s)~all(?:\s|$)",spf_records[0],re.I) else "permissive_or_unknown"
    mx_status = "unavailable" if mx_records is None else "missing" if not mx_records else "null_mx" if "." in mx_records else "present"
    checks = {
        "mx":{"status":mx_status,"records":mx_records or []},
        "spf":{"status":spf,"records":spf_records,"policy":spf_policy},
        "dmarc":{"status":dmarc,"records":dmarc_records,"policy":dmarc_policy},
        "dkim":{"status":"unavailable" if all(item is None for item in results[3:]) else "selector_found" if dkim_found else "not_detected_among_common_selectors","selectors":dkim_found},
    }
    dns_unavailable = mx_records is None or root_txt is None or dmarc_txt is None or all(item is None for item in results[3:])
    ready = mx_status=="present" and spf=="present" and spf_policy in {"hardfail","softfail"} and dmarc=="present" and dmarc_policy in {"quarantine","reject"} and bool(dkim_found)
    return {
        "company_id":company_id,"domain":domain,
        "status":"dns_ready" if ready else "needs_review" if not dns_unavailable else "partial",
        "checks":checks,
        "note":"DNS-only inspection of MX, SPF, DMARC and common DKIM selectors. A missing common selector does not prove DKIM is absent. No mailbox was connected and no email was sent.",
    }


@router.post("/leads/import")
async def import_global_leads(request: Request):
    payload = await request.json()
    records = payload.get("leads") if isinstance(payload, dict) else None
    source = _clean(payload.get("source", "manual_import"), 80) if isinstance(payload, dict) else ""
    try:
        work_run_id = _strict_work_run_id(payload.get("work_run_id")) if isinstance(payload, dict) else ""
    except ValueError as exc:
        return JSONResponse({"error":str(exc)},400)
    if not isinstance(records, list) or not records or len(records) > MAX_BATCH:
        return JSONResponse({"error": f"leads must contain 1-{MAX_BATCH} records"}, 400)

    db = await _db()
    run_id, added, updated = _id(), 0, 0
    stamp = _now()
    # Keep identities created earlier in this same import batch visible even
    # when a provider supplies changing names or a record has no website.
    batch_by_domain = {}
    batch_by_external_id = {}
    batch_by_name_location = {}
    discovered_companies = []
    try:
        await db.execute("BEGIN IMMEDIATE")
        if work_run_id:
            work_run = await (await db.execute(
                "SELECT id,client_id,project_id,client_service_id,service_id,run_type,status FROM agency_work_runs WHERE id=?", (work_run_id,)
            )).fetchone()
            if not work_run:
                return JSONResponse({"error":"work run not found"},404)
            if work_run["status"] not in {"created","running"}:
                return JSONResponse({"error":"work run is closed; discovery results cannot be added"},409)
            if work_run["run_type"] != "research":
                return JSONResponse({"error":"lead discovery reports can only be attached to research work runs"},409)
        await db.execute(
            "INSERT INTO agency_discovery_runs(id,source,query,work_run_id,status,records_seen,started_at,completed_at) "
            "VALUES(?,?,?,?,'running',?,?,?)",
            (run_id, source or "manual_import", _clean(payload.get("query"), 500), work_run_id, len(records), stamp, stamp)
        )
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("each lead must be an object")
            name = _strict_lead_text(record.get("name"), "company name", 180)
            if not name:
                raise ValueError("each lead requires a company name")
            website = _strict_lead_text(record.get("website"), "website", 2048)
            supplied_domain = _strict_lead_text(record.get("domain"), "domain", 2048)
            domain = _domain(website or supplied_domain)
            if website and "://" not in website:
                website = "https://" + website
            location = _strict_lead_text(record.get("location"), "location", 180)
            industry = _clean(record.get("industry"), 120)
            company_size = _clean(record.get("company_size") or record.get("size"), 80)
            external_id = _strict_lead_text(record.get("external_id"), "external_id", 240)
            record_source = _clean(record.get("source"), 80) or source or "manual_import"
            source_url = _http_url(record.get("source_url"))

            by_domain = None
            if domain:
                by_domain = batch_by_domain.get(domain)
                if by_domain is None:
                    domain_matches = await (await db.execute(
                        "SELECT id,domain,external_id FROM companies "
                        "WHERE lower(CASE WHEN lower(domain) LIKE 'www.%' THEN substr(domain,5) ELSE domain END)=? "
                        "ORDER BY rowid LIMIT 2",
                        (domain,)
                    )).fetchall()
                    if len(domain_matches) > 1:
                        raise ValueError(
                            "multiple existing companies share this domain; resolve the duplicate records before importing"
                        )
                    by_domain = domain_matches[0] if domain_matches else None
            by_external_id = None
            if external_id:
                by_external_id = batch_by_external_id.get(external_id)
                if by_external_id is None:
                    external_matches = await (await db.execute(
                        "SELECT id,domain,external_id FROM companies WHERE external_id=? ORDER BY rowid LIMIT 2",
                        (external_id,)
                    )).fetchall()
                    if len(external_matches) > 1:
                        raise ValueError(
                            "multiple existing companies share this provider external_id; resolve the duplicate records before importing"
                        )
                    by_external_id = external_matches[0] if external_matches else None
            if by_domain and by_external_id and by_domain["id"] != by_external_id["id"]:
                raise ValueError("domain and external_id identify different existing companies")
            if by_domain and external_id and by_domain["external_id"] and by_domain["external_id"] != external_id:
                raise ValueError("domain is already linked to a different external_id")
            if by_external_id and domain and by_external_id["domain"] and by_external_id["domain"].lower().removeprefix("www.") != domain:
                raise ValueError("external_id is already linked to a different company domain")

            existing = by_domain or by_external_id
            # Name/location can enrich an identity-less legacy row, but must
            # never merge two companies that already have different domains or
            # provider IDs. The in-batch map contains only identity-less rows.
            name_fallback_key = (name.casefold(), location.casefold())
            matched_name_fallback = False
            if not existing and location:
                existing = batch_by_name_location.get(name_fallback_key)
                matched_name_fallback = bool(existing)
            if not existing and location:
                # Name + a non-empty exact location may enrich one legacy row
                # with no stronger identity. If the incoming record itself has
                # no strong identity, an existing domain/provider ID is an
                # ambiguity, not permission to create a second company.
                if not domain and not external_id:
                    candidates = await (await db.execute(
                        "SELECT id,domain,external_id FROM companies "
                        "WHERE lower(trim(name))=lower(trim(?)) "
                        "AND lower(trim(location))=lower(trim(?)) "
                        "ORDER BY rowid LIMIT 2", (name, location)
                    )).fetchall()
                    if len(candidates) > 1 or any(
                        row["domain"] or row["external_id"] for row in candidates
                    ):
                        raise ValueError(
                            "company name and location match an existing identified or ambiguous record; "
                            "provide the matching domain or provider external_id"
                        )
                    existing = candidates[0] if candidates else None
                else:
                    existing = await (await db.execute(
                        "SELECT id,domain,external_id FROM companies "
                        "WHERE lower(trim(name))=lower(trim(?)) "
                        "AND lower(trim(location))=lower(trim(?)) "
                        "AND COALESCE(domain,'')='' AND COALESCE(external_id,'')='' "
                        "ORDER BY rowid LIMIT 1", (name, location)
                    )).fetchone()
                matched_name_fallback = bool(existing)
            if not existing and not location:
                # A name alone is not a safe identity. Refuse ambiguous imports
                # rather than silently creating duplicates or merging distinct firms.
                same_name = await (await db.execute(
                    "SELECT id FROM companies WHERE lower(trim(name))=lower(trim(?)) "
                    "ORDER BY rowid LIMIT 1", (name,)
                )).fetchone()
                if same_name:
                    raise ValueError(
                        "company name already exists; provide a domain, provider external_id, "
                        "or non-empty location to safely identify it"
                    )

            description = _clean(record.get("description"), 2000)
            phone = _clean(record.get("phone"), 80)
            if existing:
                company_id = existing["id"]
                await db.execute(
                    """UPDATE companies SET
                    name=CASE WHEN ?='' THEN name ELSE ? END,
                    domain=CASE WHEN ?='' THEN domain ELSE ? END,
                    website=CASE WHEN ?='' THEN website ELSE ? END,
                    industry=CASE WHEN ?='' THEN industry ELSE ? END,
                    company_size=CASE WHEN ?='' THEN company_size ELSE ? END,
                    location=CASE WHEN ?='' THEN location ELSE ? END,
                    description=CASE WHEN ?='' THEN description ELSE ? END,
                    source=CASE WHEN ?='' THEN source ELSE ? END,
                    source_url=CASE WHEN ?='' THEN source_url ELSE ? END,
                    phone=CASE WHEN ?='' THEN phone ELSE ? END,
                    external_id=CASE WHEN ?='' THEN external_id ELSE ? END,
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (name,name,domain,domain,website,website,industry,industry,
                     company_size,company_size,location,location,description,description,
                     record_source,record_source,source_url,source_url,phone,phone,
                     external_id,external_id,company_id)
                )
                updated += 1
            else:
                company_id = _id()
                await db.execute(
                    """INSERT INTO companies
                    (id,name,domain,website,description,industry,company_size,location,
                     source,source_url,phone,external_id,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (company_id,name,domain,website,description,industry,company_size,location,
                     record_source,source_url,phone,external_id,stamp,stamp)
                )
                added += 1
            identity_row = {
                "id": company_id,
                "external_id": external_id or (existing["external_id"] if existing else ""),
                "domain": domain or (existing["domain"] if existing else ""),
            }
            if domain:
                batch_by_domain[domain] = identity_row
            if external_id:
                batch_by_external_id[external_id] = identity_row
            if matched_name_fallback and (domain or external_id):
                batch_by_name_location.pop(name_fallback_key, None)
            if not domain and not external_id and location:
                batch_by_name_location[name_fallback_key] = identity_row
            discovered_companies.append({
                "company_id":company_id,"name":name,"domain":domain,"website":website,
                "industry":industry,"location":location,"source":record_source,
                "source_url":source_url,"external_id":external_id,
            })
            await db.execute(
                """INSERT OR IGNORE INTO agency_discovery_run_items
                (id,run_id,company_id,source,source_url,external_id,query,work_run_id,imported_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (_id(),run_id,company_id,record_source,source_url,external_id,
                 _clean(payload.get("query"),500),work_run_id,_now())
            )
        await db.execute(
            "UPDATE agency_discovery_runs SET status='completed',records_added=?,records_updated=?,completed_at=? WHERE id=?",
            (added, updated, _now(), run_id)
        )
        if work_run_id:
            report = {
                "title":"External discovery report",
                "query":_clean(payload.get("query"),500),
                "source":source or "manual_import",
                "discovery_run_id":run_id,
                "work_run_id":work_run_id,
                "records_seen":len(discovered_companies),
                "records_added":added,
                "records_updated":updated,
                "companies":discovered_companies,
                "note":"Imported discovery evidence for this work run only. No company was contacted.",
            }
            await db.execute(
                """INSERT INTO agency_run_artifacts
                (id,run_id,client_id,project_id,client_service_id,service_id,
                 artifact_type,artifact_key,record_id,content_json,created_at)
                VALUES(?,?,?,?,?,?,'research_report',?,'',?,?)""",
                (_id(),work_run_id,work_run["client_id"],work_run["project_id"],
                 work_run["client_service_id"],work_run["service_id"],
                 "discovery-"+run_id,json.dumps({"brief":report},ensure_ascii=False),stamp)
            )
        await db.commit()
        return {"run_id": run_id, "work_run_id": work_run_id, "seen": len(records), "added": added, "updated": updated,
                "message": "Imported into Global Leads and linked to this exact work run. No company was contacted." if work_run_id else "Imported into Global Leads. No company was contacted."}
    except (ValueError, TypeError) as exc:
        await db.rollback()
        return JSONResponse({"error": str(exc)}, 400)
    finally:
        await db.close()


async def _research_contact_count(db, *, work_run_scoped: bool, company_id: str) -> int:
    """Return only contacts whose scope is valid for the requested report.

    The legacy prospects table is company-global, not work-run-owned, so it
    must never contribute to a client-operation research brief.
    """
    if work_run_scoped:
        return 0
    row = await (await db.execute(
        "SELECT COUNT(*) FROM prospects WHERE company_id=?", (company_id,)
    )).fetchone()
    return int(row[0])


@router.post("/leads/{company_id}/research")
async def build_company_research_brief(company_id: str, work_run_id: str = ""):
    """Build a versioned brief from this company and, when supplied, one exact work run."""
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        if run and run["status"] not in {"created", "running"}:
            return JSONResponse({"error":"work run is closed; its research brief cannot be changed"},409)
        if run and run["run_type"] != "research":
            return JSONResponse({"error":"research briefs require a research work run"},409)
        company = await (await db.execute(
            """SELECT id,name,domain,website,industry,company_size,location
               FROM companies WHERE id=?""",
            (company_id,)
        )).fetchone()
        if not company:
            await db.rollback()
            return JSONResponse({"error":"company not found"},404)
        if run:
            agency_rows = await (await db.execute(
                """SELECT fact_type,value_text,value_num,confidence,source_name,
                          evidence_url AS source_url,observed_at
                   FROM agency_company_observations
                   WHERE company_id=? AND work_run_id=?
                   ORDER BY observed_at DESC""",
                (company_id, run["id"])
            )).fetchall()
            # Core Sellbird observations are deliberately excluded here: their
            # run IDs belong to a different workflow and cannot be inferred to
            # belong to this client delivery operation.
            core_rows = []
            audit = await (await db.execute(
                """SELECT website,findings_json,created_at FROM agency_website_audits
                   WHERE company_id=? AND work_run_id=?
                   ORDER BY created_at DESC LIMIT 1""",
                (company_id, run["id"])
            )).fetchone()
        else:
            agency_rows = await (await db.execute(
                """SELECT fact_type,value_text,value_num,confidence,source_name,
                          evidence_url AS source_url,observed_at
                   FROM agency_company_observations
                   WHERE company_id=? AND work_run_id=''
                   ORDER BY observed_at DESC""",
                (company_id,)
            )).fetchall()
            core_rows = await (await db.execute(
                """SELECT signal_code AS fact_type,value_text,value_num,confidence,
                          collector AS source_name,evidence_url AS source_url,observed_at
                   FROM observations WHERE company_id=? AND prospect_id=''""",
                (company_id,)
            )).fetchall()
            audit = await (await db.execute(
                """SELECT website,findings_json,created_at FROM agency_website_audits
                   WHERE company_id=? AND work_run_id=''
                   ORDER BY created_at DESC LIMIT 1""",
                (company_id,)
            )).fetchone()
        scoped_contact_count = await _research_contact_count(
            db, work_run_scoped=bool(run), company_id=company_id
        )
        # Versions stay unique per company for the existing UNIQUE(company_id, version)
        # constraint; each version still carries its exact work_run_id for retrieval.
        version_row = await (await db.execute(
            "SELECT COALESCE(MAX(version),0)+1 FROM agency_research_briefs WHERE company_id=?",
            (company_id,)
        )).fetchone()
        version = int(version_row[0])
        brief = ResearchAgent.build_brief(
            dict(company),
            [dict(row) for row in agency_rows] + [dict(row) for row in core_rows],
            dict(audit) if audit else None,
            contact_count=scoped_contact_count,
        )
        brief_id = _id()
        stamp = _now()
        await db.execute(
            """INSERT INTO agency_research_briefs
            (id,company_id,version,brief_json,created_at,work_run_id)
            VALUES(?,?,?,?,?,?)""",
            (brief_id,company_id,version,json.dumps(brief,ensure_ascii=False),stamp,
             run["id"] if run else "")
        )
        if run:
            artifact_id = _id()
            artifact_content = json.dumps({
                "research_brief_id":brief_id,"version":version,"brief":brief,
                "review_status":"needs_operator_review",
            },ensure_ascii=False,separators=(",",":"))
            await db.execute(
                """INSERT INTO agency_run_artifacts
                (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
                 artifact_key,record_id,content_json,created_at)
                VALUES(?,?,?,?,?,?,'research_report',?,'',?,?)""",
                (artifact_id,run["id"],run["client_id"],run["project_id"],
                 run["client_service_id"],run["service_id"],f"research-brief-v{version}",artifact_content,stamp)
            )
        await db.commit()
        return {"brief_id":brief_id,"version":version,"work_run_id":run["id"] if run else "",**brief}
    except aiosqlite.IntegrityError as exc:
        await db.rollback()
        return JSONResponse({"error":"research brief could not be linked to the requested work run: "+str(exc)},409)
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


@router.get("/leads/{company_id}/research")
async def get_company_research_brief(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        row = await (await db.execute(
            """SELECT id,version,brief_json,created_at,work_run_id
               FROM agency_research_briefs
               WHERE company_id=? AND work_run_id=? ORDER BY version DESC LIMIT 1""",
            (company_id, run["id"] if run else "")
        )).fetchone()
        if not row:
            return JSONResponse({"error":"research brief not found"},404)
        try:
            brief = json.loads(row["brief_json"])
        except (TypeError,ValueError):
            return JSONResponse({"error":"saved research brief is unreadable"},500)
        return {"brief_id":row["id"],"version":row["version"],"created_at":row["created_at"],
                "work_run_id":row["work_run_id"],**brief}
    finally:
        await db.close()


@router.get("/leads/{company_id}/research/versions")
async def list_company_research_versions(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        rows = await (await db.execute(
            """SELECT id,version,brief_json,created_at,work_run_id FROM agency_research_briefs
               WHERE company_id=? AND work_run_id=? ORDER BY version DESC LIMIT 50""",
            (company_id, run["id"] if run else "")
        )).fetchall()
        items = []
        for row in rows:
            try:
                brief = json.loads(row["brief_json"])
                if not isinstance(brief,dict):
                    brief = {}
            except (TypeError,ValueError):
                brief = {}
            items.append({
                "brief_id":row["id"],"version":row["version"],
                "created_at":row["created_at"],"work_run_id":row["work_run_id"],
                "summary":_clean(brief.get("summary"),500),
                "audit_status":_clean(brief.get("audit_status"),24),
                "verified_fact_count":len(brief.get("verified_facts") or []),
                "unknown_count":len(brief.get("unknowns") or []),
            })
        return {"items":items,"total":len(items)}
    finally:
        await db.close()


@router.get("/leads/{company_id}/research/versions/{version}")
async def get_company_research_version(company_id: str, version: int, work_run_id: str = ""):
    db = await _db()
    try:
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        row = await (await db.execute(
            """SELECT id,version,brief_json,created_at,work_run_id FROM agency_research_briefs
               WHERE company_id=? AND version=? AND work_run_id=?""",
            (company_id,version,run["id"] if run else "")
        )).fetchone()
        if not row:
            return JSONResponse({"error":"research brief version not found"},404)
        try:
            brief = json.loads(row["brief_json"])
            if not isinstance(brief,dict):
                raise ValueError("saved research brief must be an object")
        except (TypeError,ValueError):
            return JSONResponse({"error":"saved research brief is unreadable"},500)
        return {"brief_id":row["id"],"version":row["version"],"created_at":row["created_at"],
                "work_run_id":row["work_run_id"],**brief}
    finally:
        await db.close()


@router.get("/leads/{company_id}/sources")
async def list_lead_sources(company_id: str):
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id,source,source_url,external_id,created_at,updated_at FROM companies WHERE id=?",
            (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error": "company not found"}, 404)
        rows = await (await db.execute(
            """SELECT id,run_id,source,source_url,external_id,query,imported_at
               FROM agency_discovery_run_items
               WHERE company_id=? ORDER BY imported_at DESC LIMIT 200""",
            (company_id,)
        )).fetchall()
        items = [{**dict(row), "origin": "import_history"} for row in rows]
        # Native Sellbird Discover has always written into the same companies
        # registry. Surface its existing source fields even for records created
        # before agency-level per-run provenance was introduced.
        native_source = str(company["source"] or "")
        native_url = str(company["source_url"] or "")
        if native_source and not any(
            item["source"] == native_source
            for item in items
        ):
            items.append({
                "id": "", "run_id": "", "source": native_source,
                "source_url": native_url, "external_id": company["external_id"] or "",
                "query": "", "imported_at": company["updated_at"] or company["created_at"] or "",
                "origin": "company_record",
            })
        items.sort(key=lambda item: str(item.get("imported_at") or ""), reverse=True)
        return {"items": items}
    finally:
        await db.close()


@router.get("/leads/{company_id}/observations")
async def list_observations(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        company = await (await db.execute("SELECT id FROM companies WHERE id=?", (company_id,))).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        rows = await (await db.execute(
            """SELECT * FROM agency_company_observations
               WHERE company_id=? AND work_run_id=? ORDER BY observed_at DESC LIMIT 500""",
            (company_id, run["id"] if run else "")
        )).fetchall()
        items = [{**dict(row), "origin":"agency"} for row in rows]
        if not run:
            core_rows = await (await db.execute(
                """SELECT id,signal_code AS fact_type,value_text,value_num,collector AS source_name,
                          evidence_url,confidence,observed_at
                   FROM observations WHERE company_id=? AND prospect_id='' ORDER BY observed_at DESC LIMIT 500""",
                (company_id,)
            )).fetchall()
            items.extend({**dict(row), "origin":"sellbird_signal"} for row in core_rows)
        items.sort(key=lambda item: str(item.get("observed_at") or ""), reverse=True)
        return {"items":items,"company_id":company_id,"work_run_id":run["id"] if run else ""}
    finally:
        await db.close()


@router.post("/leads/{company_id}/observations")
async def add_observation(company_id: str, request: Request):
    payload = await request.json()
    try:
        fact_type = _clean(payload.get("fact_type"), 80)
        source_name = _clean(payload.get("source_name"), 120)
        value_text = _clean(payload.get("value_text"), 4000)
        value_num = payload.get("value_num")
        confidence = float(payload.get("confidence", 1.0))
        if not fact_type or not source_name or (not value_text and value_num is None):
            raise ValueError("fact_type, source_name and a text or numeric value are required")
        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if value_num is not None:
            value_num = float(value_num)
            if value_num != value_num or value_num in (float("inf"), float("-inf")):
                raise ValueError("value_num must be finite")
        evidence_url = _http_url(payload.get("evidence_url"))
        observed_at = _clean(payload.get("observed_at"), 64) or _now()
        datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        work_run_id = _strict_work_run_id(payload.get("work_run_id"))
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error":str(exc)},400)
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        exists = await (await db.execute("SELECT id FROM companies WHERE id=?", (company_id,))).fetchone()
        if not exists:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db, work_run_id, company_id)
        if isinstance(run, JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"observations cannot be added to a closed work run"},409)
        item_id = _id()
        await db.execute(
            """INSERT INTO agency_company_observations
            (id,company_id,fact_type,value_text,value_num,source_name,evidence_url,confidence,
             observed_at,created_at,work_run_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (item_id,company_id,fact_type,value_text,value_num,source_name,
             evidence_url,confidence,observed_at,_now(),run["id"] if run else "")
        )
        await db.commit()
        return {"id":item_id,"success":True,"company_id":company_id,
                "work_run_id":run["id"] if run else ""}
    finally:
        await db.close()


@router.post("/leads/{company_id}/audits")
async def save_website_audit(company_id: str, request: Request):
    payload = await request.json()
    findings = payload.get("findings", [])
    evidence = payload.get("evidence", [])
    if not isinstance(findings, list) or len(findings) > 200 or not isinstance(evidence, list) or len(evidence) > 200:
        return JSONResponse({"error": "findings and evidence must be lists of at most 200 items"}, 400)
    try:
        score = payload.get("score")
        if score is not None and (isinstance(score, bool) or int(score) < 0 or int(score) > 100):
            raise ValueError("score must be an integer from 0 to 100")
        normalized_findings = []
        for finding in findings:
            if not isinstance(finding, dict):
                raise ValueError("each finding must be an object")
            normalized_findings.append({
                "category": _clean(finding.get("category"), 60),
                "severity": _clean(finding.get("severity"), 20),
                "title": _clean(finding.get("title"), 180),
                "detail": _clean(finding.get("detail"), 1200),
            })
        normalized_evidence = []
        for item in evidence:
            if not isinstance(item, dict):
                raise ValueError("each evidence item must be an object")
            normalized_evidence.append({
                "url": _http_url(item.get("url"), required=True),
                "description": _clean(item.get("description"), 500),
                "captured_at": _clean(item.get("captured_at"), 64) or _now(),
            })
        website = _clean(payload.get("website"), 2048)
        work_run_id = _strict_work_run_id(payload.get("work_run_id"))
        if website:
            _domain(website)
        else:
            raise ValueError("website is required")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        company = await (await db.execute(
            "SELECT id,website,domain FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error": "company not found"}, 404)
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"audits cannot be added to a closed work run"},409)
        registered_site = company["website"] or company["domain"] or ""
        if registered_site and _domain(registered_site) != _domain(website):
            return JSONResponse({"error":"audit website does not match the company's recorded domain"},400)
        audit_id = _id()
        stamp = _now()
        await db.execute(
            """INSERT INTO agency_website_audits
            (id,company_id,website,status,score,findings_json,summary,evidence_json,created_at,work_run_id)
            VALUES(?,?,?,'recorded',?,?,?,?,?,?)""",
            (audit_id,company_id,website,int(score) if score is not None else None,
             json.dumps(normalized_findings,ensure_ascii=False),
             _clean(payload.get("summary"),4000),
             json.dumps(normalized_evidence,ensure_ascii=False),stamp,run["id"] if run else "")
        )
        await db.commit()
        return {"id":audit_id,"success":True,"status":"recorded",
                "work_run_id":run["id"] if run else "",
                "note":"Audit evidence recorded; this endpoint does not crawl or fetch the website."}
    finally:
        await db.close()


@router.get("/leads/{company_id}/audits")
async def list_website_audits(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        rows = await (await db.execute(
            """SELECT * FROM agency_website_audits
               WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 100""",
            (company_id,run["id"] if run else "")
        )).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["findings"] = json.loads(item.pop("findings_json"))
            item["evidence"] = json.loads(item.pop("evidence_json"))
            items.append(item)
        return {"items":items,"company_id":company_id,"work_run_id":run["id"] if run else ""}
    finally:
        await db.close()


OBSERVATION_MAX_AGE_DAYS = 180


def _observation_sort_timestamp(observed_at) -> float:
    try:
        stamp = datetime.fromisoformat(str(observed_at).replace("Z","+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.timestamp()
    except (TypeError,ValueError,OverflowError,OSError):
        return float("-inf")


def _observation_is_fresh(observed_at) -> bool:
    try:
        stamp = datetime.fromisoformat(str(observed_at).replace("Z","+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - stamp).total_seconds()
        return -300 <= age_seconds <= OBSERVATION_MAX_AGE_DAYS * 86400
    except (TypeError,ValueError,OverflowError):
        return False


@router.post("/leads/{company_id}/evaluate")
async def evaluate_lead(company_id: str, work_run_id: str = ""):
    """Deterministic, explainable v1 rules. AI may advise later, never override gates."""
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        company = await (await db.execute(
            "SELECT id,name,website,industry,location FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"evaluation is unavailable for a closed work run"},409)
        observations = await (await db.execute(
            """SELECT fact_type,value_text,value_num,confidence,observed_at
               FROM agency_company_observations
               WHERE company_id=? AND work_run_id=? ORDER BY observed_at DESC""",
            (company_id,run["id"] if run else "")
        )).fetchall()
        if run:
            core_observations = []
        else:
            core_observations = await (await db.execute(
                """SELECT signal_code AS fact_type,value_text,value_num,confidence,observed_at
                   FROM observations WHERE company_id=? AND prospect_id='' ORDER BY observed_at DESC""",
                (company_id,)
            )).fetchall()
        # Repeated scans/runs update the evidence timeline, not the score by
        # multiplying the same signal. Keep only the latest fact per code.
        latest_by_fact = {}
        for item in sorted(
            [dict(row) for row in observations] + [dict(row) for row in core_observations],
            key=lambda row: _observation_sort_timestamp(row.get("observed_at")), reverse=True,
        ):
            key = str(item.get("fact_type") or "").strip().casefold()
            if key and key not in latest_by_fact:
                latest_by_fact[key] = item
        all_observations = list(latest_by_fact.values())
        fresh_observations = [item for item in all_observations if _observation_is_fresh(item.get("observed_at"))]
        stale_observation_count = len(all_observations) - len(fresh_observations)
        credible_observations = []
        for item in fresh_observations:
            try:
                confidence = float(item.get("confidence") or 0)
            except (TypeError,ValueError):
                confidence = 0
            if confidence >= 0.7:
                credible_observations.append(item)
        audit = await (await db.execute(
            """SELECT score,findings_json,created_at FROM agency_website_audits
               WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 1""",
            (company_id,run["id"] if run else "")
        )).fetchone()
        score, reasons = 0, []
        if company["website"]:
            score += 15; reasons.append({"rule":"has_website","points":15,"evidence":"Website recorded"})
        else:
            reasons.append({"rule":"no_website","points":-5,"evidence":"No website recorded"})
        if company["industry"]:
            score += 10; reasons.append({"rule":"industry_known","points":10,"evidence":company["industry"]})
        if company["location"]:
            score += 5; reasons.append({"rule":"location_known","points":5,"evidence":company["location"]})
        if credible_observations:
            research_points = min(20, len(credible_observations) * 4)
            score += research_points
            reasons.append({
                "rule":"research_depth","points":research_points,
                "evidence":f"{len(credible_observations)} observations with confidence >= 0.70",
            })
        elif all_observations:
            reasons.append({
                "rule":"research_depth","points":0,
                "evidence":f"{len(fresh_observations)} fresh observations recorded, none met the 0.70 confidence threshold",
            })
        if stale_observation_count:
            reasons.append({
                "rule":"stale_evidence","points":0,
                "evidence":f"{stale_observation_count} observations excluded because they are older than {OBSERVATION_MAX_AGE_DAYS} days or have no valid timestamp",
            })
        if audit and audit["score"] is not None and _observation_is_fresh(audit["created_at"]):
            gap = 100 - int(audit["score"])
            points = min(30, max(0, round(gap * 0.3)))
            score += points
            reasons.append({"rule":"website_audit_gap","points":points,"evidence":f"Latest audit score {audit['score']}/100"})
        elif audit:
            reasons.append({
                "rule":"stale_website_audit","points":0,
                "evidence":f"Latest website audit excluded because it is older than {OBSERVATION_MAX_AGE_DAYS} days or has no valid timestamp",
            })
        pain_codes = {"BOOKING_MISSING","NO_BOOKING","SLOW_SITE","POOR_MOBILE","WEAK_CONVERSION","NO_CONTACT_FORM"}
        high = []
        for observation in fresh_observations:
            code = str(observation["fact_type"]).upper()
            value_text = str(observation.get("value_text") or "").strip().lower()
            value_num = observation.get("value_num")
            try:
                positive = float(value_num) > 0 if value_num is not None else (
                    value_text not in {"", "0", "false", "no", "none", "not found"}
                )
            except (TypeError,ValueError):
                positive = False
            try:
                confidence = float(observation.get("confidence") or 0)
            except (TypeError,ValueError):
                confidence = 0
            if code in pain_codes and positive and confidence >= 0.7:
                high.append(observation)
        if high:
            score += min(20, len(high)*10)
            reasons.append({"rule":"verified_pain_signals","points":min(20,len(high)*10),"evidence":f"{len(high)} high-confidence pain signals"})
        score = max(0,min(100,score))
        decision = "accept" if score >= 60 else "review" if score >= 30 else "reject"
        if not company["website"] and not credible_observations:
            decision = "review"
        decision_id = _id()
        await db.execute(
            """INSERT INTO agency_lead_decisions
               (id,company_id,decision,score,reasons_json,rules_version,created_at,work_run_id)
               VALUES(?,?,?,?,?,?,?,?)""",
            (decision_id,company_id,decision,score,json.dumps(reasons,ensure_ascii=False),
             LEAD_RULES_VERSION,_now(),run["id"] if run else "")
        )
        await db.commit()
        return {"id":decision_id,"company_id":company_id,"work_run_id":run["id"] if run else "",
                "decision":decision,"score":score,"reasons":reasons,"rules_version":LEAD_RULES_VERSION,
                "fresh_observation_count":len(fresh_observations),
                "stale_observation_count":stale_observation_count,
                "note":"Decision is a recommendation for human review, not permission to contact the company."}
    finally:
        await db.close()


@router.get("/leads/{company_id}/decisions")
async def list_lead_decisions(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        rows = await (await db.execute(
            """SELECT * FROM agency_lead_decisions
               WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 100""",
            (company_id,run["id"] if run else "")
        )).fetchall()
        return {"items":[{**dict(row),"reasons":json.loads(row["reasons_json"])} for row in rows],
                "company_id":company_id,"work_run_id":run["id"] if run else ""}
    finally:
        await db.close()


@router.post("/discovery/costs")
async def record_discovery_cost(request: Request):
    payload = await request.json()
    try:
        currency = _clean(payload.get("currency","USD"),3).upper()
        if len(currency)!=3 or not currency.isascii() or not currency.isalpha():
            raise ValueError("currency must be a three-letter ISO-style code")
        amount = Decimal(str(payload.get("amount",0)))
        if not amount.is_finite() or amount < 0:
            raise ValueError("amount must be a finite non-negative number")
        micros = int((amount * 1_000_000).to_integral_value())
        if micros > MAX_COST_MICROS:
            raise ValueError("cost amount exceeds the supported limit")
        operation = _clean(payload.get("operation"),100)
        if not operation:
            raise ValueError("operation is required")
        run_id = _strict_identifier(payload.get("run_id"),"run_id")
    except (ValueError,TypeError,InvalidOperation) as exc:
        return JSONResponse({"error":str(exc)},400)
    db = await _db()
    try:
        if run_id and not await (await db.execute("SELECT id FROM agency_discovery_runs WHERE id=?",(run_id,))).fetchone():
            return JSONResponse({"error":"discovery run not found"},404)
        item_id = _id()
        await db.execute(
            "INSERT INTO agency_cost_events(id,run_id,provider,operation,currency,amount_micros,note,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (item_id,run_id or None,_clean(payload.get("provider","manual"),80),operation,currency,micros,_clean(payload.get("note"),500),_now())
        )
        await db.commit()
        return {"id":item_id,"amount":str(amount),"currency":currency,"success":True}
    finally:
        await db.close()


@router.post("/discovery/costs/sync")
async def sync_sellbird_discovery_costs():
    """Idempotently copy completed core Sellbird run costs into the agency ledger."""
    db = await _db()
    try:
        table = await (await db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'"
        )).fetchone()
        if not table:
            return {"synced":0,"skipped":0,"total_usd":"0","note":"Sellbird run ledger is not initialized."}
        rows = await (await db.execute(
            """SELECT id,stage,provider,records,cost_usd,status,started_at
               FROM runs WHERE status != 'running' AND cost_usd > 0
               ORDER BY started_at,id"""
        )).fetchall()
        await db.execute("BEGIN IMMEDIATE")
        synced, skipped, total = 0, 0, Decimal("0")
        for row in rows:
            try:
                amount = Decimal(str(row["cost_usd"]))
                if not amount.is_finite() or amount <= 0:
                    skipped += 1
                    continue
                micros = int((amount * 1_000_000).to_integral_value())
                if micros <= 0 or micros > MAX_COST_MICROS:
                    skipped += 1
                    continue
            except (InvalidOperation,TypeError,ValueError):
                skipped += 1
                continue
            run_id = _clean(row["id"],100)
            cursor = await db.execute(
                """INSERT OR IGNORE INTO agency_cost_events
                (id,run_id,provider,operation,currency,amount_micros,note,created_at,source_run_id)
                VALUES(?,NULL,?,?,'USD',?,?,?,?)""",
                (_id(),_clean(row["provider"],80) or "sellbird",
                 _clean(row["stage"],100) or "run",micros,
                 f"Imported from Sellbird run {run_id}; {int(row['records'] or 0)} records; status {_clean(row['status'],32)}",
                 _now(),run_id)
            )
            if cursor.rowcount:
                synced += 1
                total += amount
            else:
                skipped += 1
        await db.commit()
        return {
            "synced":synced,"skipped":skipped,"total_usd":str(total),
            "note":"Completed Sellbird run costs only. USD amounts are copied once by source run ID; no provider is called and no money is spent.",
        }
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


@router.get("/discovery/summary")
async def discovery_summary():
    db = await _db()
    try:
        runs = await (await db.execute(
            "SELECT COUNT(*) AS count,COALESCE(SUM(records_seen),0) AS seen,COALESCE(SUM(records_added),0) AS added,COALESCE(SUM(records_updated),0) AS updated FROM agency_discovery_runs"
        )).fetchone()
        costs = await (await db.execute(
            "SELECT currency,COUNT(*) AS events,SUM(amount_micros) AS amount_micros FROM agency_cost_events GROUP BY currency ORDER BY currency"
        )).fetchall()
        return {"runs":dict(runs),"costs_by_currency":[dict(row) for row in costs],
                "note":"Costs are grouped by currency; no currencies are combined."}
    finally:
        await db.close()


# ── Safe, bounded same-origin public website scanner ─────────────────────────
# The scanner pins the TCP connection to a previously validated public IP.
# It does not use environment proxies, follow cross-host redirects, submit forms,
# execute JavaScript, download assets, or access private/local network targets.
import asyncio
import http.client
import ipaddress
import socket
import ssl
import time
import urllib.robotparser
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

SCAN_MAX_BYTES = 2 * 1024 * 1024
SCAN_TIMEOUT_SECONDS = 8
SCAN_MAX_REDIRECTS = 3


def _resolve_public_host(host: str, port: int) -> str:
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("website host could not be resolved") from exc
    addresses = sorted({answer[4][0] for answer in answers})
    if not addresses:
        raise ValueError("website host has no address")
    parsed = []
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if not ip.is_global:
            raise ValueError("website resolves to a non-public IP address; scan blocked")
        parsed.append((ip.version, address))
    parsed.sort()
    return parsed[0][1]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, pinned_ip, timeout):
        super().__init__(host, port=port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_ip, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, pinned_ip, timeout, context):
        super().__init__(host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self):
        raw = socket.create_connection(
            (self._pinned_ip, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _set_scan_timeout(connection, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("website scan exceeded its total time limit")
    connection.timeout = remaining
    sock = getattr(connection, "sock", None)
    if sock is not None:
        sock.settimeout(remaining)


def _read_scan_body(response, connection, limit, deadline, label):
    """Read in bounded chunks against one total deadline, not a per-read timeout."""
    body = bytearray()
    while len(body) <= limit:
        _set_scan_timeout(connection, deadline)
        chunk = response.read1(min(64 * 1024, limit + 1 - len(body)))
        if not chunk:
            break
        body.extend(chunk)
        if len(body) > limit:
            raise ValueError(f"{label} exceeds the {limit // 1024} KB limit")
    return bytes(body)


def _fetch_robots(raw_url: str, deadline=None):
    """Fetch robots.txt through the same pinned-public-IP transport and fail closed."""
    parsed = urlsplit(raw_url)
    if parsed.username or parsed.password or not parsed.hostname:
        raise ValueError("robots check refuses credentials or invalid hosts")
    host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("robots check only supports standard public HTTP/HTTPS")
    expected_port = 443 if parsed.scheme == "https" else 80
    if parsed.port is not None and parsed.port != expected_port:
        raise ValueError("robots check only supports the standard port for its scheme")
    port = expected_port
    pinned_ip = _resolve_public_host(host, port)
    robots_url = f"{parsed.scheme}://{host}/robots.txt"
    connection = (
        _PinnedHTTPSConnection(host, port, pinned_ip, SCAN_TIMEOUT_SECONDS, ssl.create_default_context())
        if parsed.scheme == "https"
        else _PinnedHTTPConnection(host, port, pinned_ip, SCAN_TIMEOUT_SECONDS)
    )
    deadline = deadline or (time.monotonic() + SCAN_TIMEOUT_SECONDS)
    try:
        _set_scan_timeout(connection, deadline)
        connection.request("GET", "/robots.txt", headers={
            "User-Agent": "Sellbird-Site-Audit/1.0 (+operator-initiated; no tracking)",
            "Accept": "text/plain,*/*;q=0.1",
            "Accept-Encoding": "identity",
            "Connection": "close",
        })
        _set_scan_timeout(connection, deadline)
        response = connection.getresponse()
        if response.status in {404, 410}:
            return True, robots_url
        if response.status < 200 or response.status >= 300:
            raise ValueError(f"robots.txt returned HTTP {response.status}; scan blocked")
        content_type = (response.getheader("Content-Type") or "").lower()
        if content_type and "text/plain" not in content_type and "application/octet-stream" not in content_type:
            raise ValueError("robots.txt did not return plain text; scan blocked")
        encoding = (response.getheader("Content-Encoding") or "identity").lower()
        if encoding not in {"", "identity"}:
            raise ValueError("compressed robots.txt responses are not accepted")
        body = _read_scan_body(response, connection, 256 * 1024, deadline, "robots.txt")
        text = body.decode("utf-8", errors="replace")
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(text.splitlines())
        if not parser.can_fetch("Sellbird-Site-Audit", raw_url):
            raise ValueError("robots.txt disallows this page; scan blocked")
        return True, robots_url
    finally:
        connection.close()


def _fetch_public_html(raw_url: str, deadline=None):
    current = raw_url
    original_host = None
    https_required = False
    request_deadline = time.monotonic() + SCAN_TIMEOUT_SECONDS
    deadline = min(deadline, request_deadline) if deadline is not None else request_deadline
    for redirect_count in range(SCAN_MAX_REDIRECTS + 1):
        parsed = urlsplit(current)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("only public http(s) websites can be scanned")
        if https_required and parsed.scheme != "https":
            raise ValueError("HTTPS downgrade redirects are blocked")
        if parsed.scheme == "https":
            https_required = True
        if parsed.username or parsed.password:
            raise ValueError("website URL cannot contain credentials")
        host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if host in {"localhost", "localhost.localdomain"} or "." not in host:
            raise ValueError("local or single-label hostnames are blocked")
        if original_host is None:
            original_host = host
        elif host != original_host:
            raise ValueError("cross-host redirects are blocked")
        expected_port = 443 if parsed.scheme == "https" else 80
        if parsed.port is not None and parsed.port != expected_port:
            raise ValueError("only the standard port for the HTTP/HTTPS scheme is allowed")
        port = expected_port
        pinned_ip = _resolve_public_host(host, port)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        connection = (
            _PinnedHTTPSConnection(host, port, pinned_ip, SCAN_TIMEOUT_SECONDS, ssl.create_default_context())
            if parsed.scheme == "https"
            else _PinnedHTTPConnection(host, port, pinned_ip, SCAN_TIMEOUT_SECONDS)
        )
        try:
            _set_scan_timeout(connection, deadline)
            connection.request("GET", path, headers={
                "User-Agent": "Sellbird-Site-Audit/1.0 (+operator-initiated; no tracking)",
                "Accept": "text/html,application/xhtml+xml;q=0.9",
                "Accept-Encoding": "identity",
                "Connection": "close",
            })
            _set_scan_timeout(connection, deadline)
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location", "")
                if not location or redirect_count >= SCAN_MAX_REDIRECTS:
                    raise ValueError("website redirect limit reached or missing Location")
                next_url = urljoin(current, location)
                redirected = urlsplit(next_url)
                if redirected.scheme not in {"http","https"} or not redirected.hostname:
                    raise ValueError("website redirect target is not a valid public HTTP(S) URL")
                redirected_host = redirected.hostname.encode("idna").decode("ascii").lower().rstrip(".")
                if redirected_host != original_host:
                    raise ValueError("cross-host redirects are blocked")
                if https_required and redirected.scheme != "https":
                    raise ValueError("HTTPS downgrade redirects are blocked")
                redirect_allowed, _ = _fetch_robots(next_url, deadline=deadline)
                if not redirect_allowed:
                    raise ValueError("robots.txt disallows the redirect destination; scan blocked")
                current = next_url
                continue
            if response.status < 200 or response.status >= 300:
                raise ValueError(f"website returned HTTP {response.status}")
            content_type = (response.getheader("Content-Type") or "").lower()
            content_encoding = (response.getheader("Content-Encoding") or "identity").lower()
            if content_encoding not in {"", "identity"}:
                raise ValueError("compressed website responses are not accepted")
            if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
                raise ValueError("website response is not HTML")
            body = _read_scan_body(response, connection, SCAN_MAX_BYTES, deadline, "HTML response")
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                html = body.decode(charset, errors="replace")
            except LookupError:
                html = body.decode("utf-8", errors="replace")
            return current, html, response.status, len(body)
        finally:
            connection.close()
    raise ValueError("website redirect limit reached")


SCAN_MAX_PAGES = 5
SCAN_TOTAL_BUDGET_SECONDS = 40
SCAN_SKIP_EXTENSIONS = {
    ".7z",".avi",".css",".csv",".doc",".docx",".eot",".gif",".gz",".ico",
    ".jpeg",".jpg",".js",".json",".map",".mp3",".mp4",".pdf",".png",".ppt",
    ".pptx",".rar",".rss",".svg",".tar",".tgz",".ttf",".txt",".webm",".webp",
    ".woff",".woff2",".xls",".xlsx",".xml",".zip",
}


def _scan_page_key(value: str):
    parsed = urlsplit(value)
    return parsed._replace(path=parsed.path or "/",query="",fragment="").geturl()


def _extract_internal_page_links(page_url: str, html: str, limit: int = 40):
    """Extract a small set of same-origin HTML navigation links, never assets."""
    base = urlsplit(page_url)
    base_host = (base.hostname or "").lower().rstrip(".")
    base_port = base.port or (443 if base.scheme == "https" else 80)
    soup = BeautifulSoup(html, "html.parser")
    links, seen = [], set()
    for anchor in soup.find_all("a", href=True):
        raw_href = _clean(anchor.get("href"), 1000)
        if not raw_href or raw_href.startswith(("#","mailto:","tel:","javascript:","data:")):
            continue
        try:
            candidate = urlsplit(urljoin(page_url, raw_href))
            if candidate.scheme not in {"http","https"} or not candidate.hostname:
                continue
            host = candidate.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        except (ValueError,UnicodeError):
            continue
        try:
            port = candidate.port or (443 if candidate.scheme == "https" else 80)
        except ValueError:
            continue
        if host != base_host or port != base_port or candidate.username or candidate.password:
            continue
        if base.scheme == "https" and candidate.scheme != "https":
            continue
        path = candidate.path or "/"
        suffix = path.lower().rsplit("/",1)[-1]
        if "." in suffix and "." + suffix.rsplit(".",1)[-1] in SCAN_SKIP_EXTENSIONS:
            continue
        normalized = candidate._replace(path=candidate.path or "/",query="",fragment="").geturl()
        if normalized in seen or _scan_page_key(normalized) == _scan_page_key(page_url):
            continue
        seen.add(normalized)
        links.append(normalized)
        if len(links) >= limit:
            break
    return links


async def _scan_call_with_deadline(function, *args, overall_deadline, **kwargs):
    remaining = overall_deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("website scan exceeded its overall time budget")
    try:
        return await asyncio.wait_for(asyncio.to_thread(function,*args,**kwargs),timeout=remaining)
    except asyncio.TimeoutError as exc:
        # asyncio.wait_for owns this timeout; translate it consistently even
        # when the event loop wakes just before the monotonic deadline check.
        raise TimeoutError("website scan exceeded its overall time budget") from exc


async def _scan_public_site(raw_url: str):
    """Scan up to five same-origin HTML pages under one operator-initiated budget."""
    started = time.monotonic()
    deadline = started + SCAN_TOTAL_BUDGET_SECONDS
    queue, queued = [raw_url], {_scan_page_key(raw_url)}
    pages, skipped, evidence, scanned = [], [], [], set()
    while queue and len(pages) < SCAN_MAX_PAGES:
        if time.monotonic() >= deadline:
            skipped.append({"url":queue[0],"reason":"overall scan time budget reached"})
            break
        page_url = queue.pop(0)
        try:
            robots_allowed, robots_url = await _scan_call_with_deadline(
                _fetch_robots,page_url,overall_deadline=deadline,deadline=deadline
            )
            if not robots_allowed:
                raise ValueError("robots.txt disallows this page; scan blocked")
            evidence.append({"url":robots_url,"description":"robots.txt checked before scanning this page.","captured_at":_now()})
            page_started = time.monotonic()
            final_url, html, status_code, byte_count = await _scan_call_with_deadline(
                _fetch_public_html,page_url,overall_deadline=deadline,deadline=deadline
            )
            elapsed_ms = int((time.monotonic()-page_started)*1000)
            final_parts = urlsplit(final_url)
            final_url = final_parts._replace(path=final_parts.path or "/").geturl()
            final_key = _scan_page_key(final_url)
            if final_key in scanned:
                continue
            scanned.add(final_key)
            report = _analyse_html(final_url,html,elapsed_ms,byte_count)
            report["url"] = final_url
            report["http_status"] = status_code
            pages.append(report)
            evidence.append({"url":final_url,"description":"Fetched public HTML document; no scripts or assets executed.","captured_at":_now()})
            for link in _extract_internal_page_links(final_url,html):
                link_key = _scan_page_key(link)
                if link_key not in queued and len(queued) < 100:
                    queued.add(link_key)
                    queue.append(link)
        except (ValueError,OSError,ssl.SSLError,http.client.HTTPException,TimeoutError) as exc:
            if not pages:
                raise
            skipped.append({"url":page_url,"reason":_clean(exc,240)})
    if not pages:
        raise ValueError("no public HTML pages could be scanned")
    primary = pages[0]
    all_findings = []
    for page in pages:
        for finding in page["findings"]:
            all_findings.append({**finding,"page_url":page["url"]})
    for item in skipped:
        all_findings.append({
            "category":"coverage","severity":"info","title":"Page not scanned",
            "detail":item["reason"],"page_url":item["url"],
        })
    average_score = round(sum(page["score"] for page in pages)/len(pages))
    aggregate_metrics = dict(primary["metrics"])
    mobile_missing_pages = sum(
        1 for page in pages if not page["metrics"]["mobile_viewport"]
    )
    aggregate_metrics.update({
        "site_page_count":len(pages),
        "site_contact_path_detected":any(page["metrics"]["forms"] or page["metrics"]["contact_link"] for page in pages),
        "site_booking_link_detected":any(page["metrics"]["booking_link"] for page in pages),
        "site_mobile_viewport_missing_pages":mobile_missing_pages,
        "site_mobile_viewport_coverage_pct":round(100 * (len(pages)-mobile_missing_pages) / len(pages)),
        "site_total_html_bytes":sum(page["metrics"]["html_bytes"] for page in pages),
    })
    return {
        "score":average_score,
        "findings":all_findings,
        "summary":f"Multi-page scan: {len(pages)} pages scanned, {len(skipped)} skipped, {len(all_findings)} findings.",
        "metrics":aggregate_metrics,
        "pages":[{"url":page["url"],"http_status":page["http_status"],"score":page["score"],
                  "summary":page["summary"],"metrics":page["metrics"]} for page in pages],
        "evidence":evidence,
        "skipped_pages":skipped,
    }


def _analyse_html(final_url: str, html: str, elapsed_ms: int, byte_count: int):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    description = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    description_text = _clean(description.get("content", ""), 500) if description else ""
    viewport = soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})
    h1_count = len(soup.find_all("h1"))
    images = soup.find_all("img")
    missing_alt = sum(1 for image in images if not _clean(image.get("alt"), 500))
    forms = len(soup.find_all("form"))
    anchors = soup.find_all("a", href=True)
    link_text = " ".join(_clean(a.get_text(" ", strip=True), 160).lower() for a in anchors)
    hrefs = " ".join(_clean(a.get("href"), 500).lower() for a in anchors)
    contact_link = any(word in (link_text + " " + hrefs) for word in ("contact", "get in touch", "mailto:"))
    booking_link = any(word in (link_text + " " + hrefs) for word in (
        "book", "booking", "appointment", "calendly", "cal.com", "acuity", "schedule"
    ))
    robots = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    canonical = soup.find("link", attrs={"rel": re.compile("canonical", re.I)})
    lang = _clean((soup.html.get("lang") if soup.html else ""), 20)
    text_blob = html.lower()
    tech = []
    for name, pattern in (
        ("WordPress", r"wp-content|wp-includes"),
        ("Shopify", r"cdn\.shopify\.com|shopify"),
        ("Wix", r"wixstatic\.com|wix\.com"),
        ("Webflow", r"webflow\.com|website-files\.com"),
        ("HubSpot", r"js\.hs-scripts\.com|hubspot"),
        ("Google Analytics", r"googletagmanager\.com|google-analytics"),
        ("Meta Pixel", r"connect\.facebook\.net/.+fbevents"),
        ("Calendly", r"calendly\.com"),
    ):
        if re.search(pattern, text_blob):
            tech.append(name)

    findings = []
    score = 100

    def finding(category, severity, title_text, detail, penalty):
        nonlocal score
        findings.append({"category":category,"severity":severity,"title":title_text,"detail":detail})
        score -= penalty

    if not viewport:
        finding("mobile","high","Missing mobile viewport","No viewport meta tag was found in the HTML.",15)
    if not title:
        finding("seo","medium","Missing page title","The page has no HTML title element.",10)
    elif len(title) > 65:
        finding("seo","low","Long page title",f"Title contains {len(title)} characters.",3)
    if not description_text:
        finding("seo","medium","Missing meta description","No meta description was found.",8)
    if h1_count == 0:
        finding("content","medium","Missing main heading","No H1 heading was found.",8)
    elif h1_count > 1:
        finding("accessibility","low","Multiple H1 headings",f"Found {h1_count} H1 elements.",3)
    if images and missing_alt:
        penalty = min(10, round(10 * missing_alt / len(images)))
        finding("accessibility","medium","Images missing alternative text",
                f"{missing_alt} of {len(images)} images have no non-empty alt text.",penalty)
    if not forms and not contact_link:
        finding("conversion","high","No contact path detected",
                "No HTML form or obvious contact link was found on this page.",10)
    if not booking_link:
        finding("conversion","medium","No booking link detected",
                "No booking or appointment link was detected in page links.",7)
    if not canonical:
        finding("seo","low","No canonical URL","No canonical link element was found.",2)
    if not lang:
        finding("accessibility","low","Missing document language","The HTML element has no lang attribute.",3)
    if elapsed_ms > 2500:
        finding("performance","medium","Slow initial response",f"HTML response took {elapsed_ms} ms.",10)
    elif elapsed_ms > 1200:
        finding("performance","low","Elevated initial response time",f"HTML response took {elapsed_ms} ms.",5)
    if byte_count > 750_000:
        finding("performance","low","Large HTML document",f"HTML response was {byte_count} bytes.",5)
    if robots and "noindex" in _clean(robots.get("content"),200).lower():
        findings.append({"category":"seo","severity":"info","title":"Search indexing disabled","detail":"The robots meta tag contains noindex."})
    if tech:
        findings.append({"category":"technology","severity":"info","title":"Detected website technologies","detail":", ".join(tech)})
    return {
        "score": max(0,min(100,score)),
        "findings": findings,
        "summary": f"Single-page scan: {len(findings)} findings; {len(tech)} technology signatures; {elapsed_ms} ms response.",
        "metrics": {
            "response_ms": elapsed_ms, "html_bytes": byte_count, "title": title,
            "meta_description": description_text, "mobile_viewport": bool(viewport),
            "h1_count": h1_count, "images": len(images), "images_missing_alt": missing_alt,
            "forms": forms, "contact_link": contact_link, "booking_link": booking_link,
            "canonical": bool(canonical), "language": lang, "technologies": tech,
            "robots_noindex": bool(robots and "noindex" in _clean(robots.get("content"),200).lower()),
        },
    }


@router.post("/leads/{company_id}/scan")
async def scan_company_website(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id,name,website,domain FROM companies WHERE id=?", (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"website scans cannot be started for a closed work run"},409)
        raw_url = _clean(company["website"] or company["domain"],2048)
        if not raw_url:
            return JSONResponse({"error":"company has no recorded website"},400)
        if "://" not in raw_url:
            raw_url = "https://" + raw_url
    finally:
        await db.close()

    try:
        report = await _scan_public_site(raw_url)
    except (ValueError,OSError,ssl.SSLError,http.client.HTTPException,TimeoutError) as exc:
        return JSONResponse({"error":str(exc),"scan_status":"blocked_or_failed",
                             "note":"No form was submitted and no external contact was made."},400)

    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"work run was closed before the scan could be saved"},409)
        audit_id = _id()
        evidence = report.pop("evidence")
        skipped_pages = report.pop("skipped_pages")
        stamp = _now()
        await db.execute(
            """INSERT INTO agency_website_audits
            (id,company_id,website,status,score,findings_json,summary,evidence_json,created_at,work_run_id)
            VALUES(?,?,?,'scanned',?,?,?,?,?,?)""",
            (audit_id,company_id,report["pages"][0]["url"],report["score"],
             json.dumps(report["findings"],ensure_ascii=False),report["summary"],
             json.dumps(evidence,ensure_ascii=False),stamp,run["id"] if run else "")
        )
        metrics = report["metrics"]
        observations = [
            ("website_audit_score",str(report["score"]),float(report["score"])/100),
            ("poor_mobile",str(metrics["site_mobile_viewport_missing_pages"] > 0),0.98),
            ("booking_link_not_detected",str(not metrics["site_booking_link_detected"]),0.65),
            ("contact_path_not_detected",str(not metrics["site_contact_path_detected"]),0.65),
            ("website_pages_scanned",str(metrics["site_page_count"]),0.99),
        ]
        for fact_type,value,confidence in observations:
            await db.execute(
                """INSERT INTO agency_company_observations
                (id,company_id,fact_type,value_text,source_name,evidence_url,confidence,
                 observed_at,created_at,work_run_id)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (_id(),company_id,fact_type,value,"safe_public_site_scanner",
                 report["pages"][0]["url"],confidence,stamp,stamp,run["id"] if run else "")
            )
        await db.commit()
        return {"audit_id":audit_id,"company_id":company_id,
                "work_run_id":run["id"] if run else "","status":"scanned",
                "robots_checked":True,"http_status":report["pages"][0]["http_status"],**report,
                "skipped_pages":skipped_pages,
                "safety":"Up to five same-origin public HTML pages only. robots.txt was checked for each page; public IP pinning, same-host redirects, HTTPS downgrade protection, standard ports, bounded response sizes and per-request deadlines remain enforced. No scripts, assets, forms, login pages or private-network targets were accessed."}
    finally:
        await db.close()


# ── Saved cohorts: auditable, repeatable company segments ────────────────────
COHORT_FIELDS = {
    "industry": "industry",
    "location": "location",
    "source": "source",
    "company_size": "company_size",
    "domain": "domain",
    "name": "name",
    "website": "website",
}
COHORT_OPERATORS = {"equals", "contains", "in", "has_value"}


async def _ensure_cohorts(db):
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_cohorts (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
      rules_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS agency_cohort_snapshots (
      id TEXT PRIMARY KEY, cohort_id TEXT NOT NULL REFERENCES agency_cohorts(id) ON DELETE CASCADE,
      member_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS agency_cohort_members (
      snapshot_id TEXT NOT NULL REFERENCES agency_cohort_snapshots(id) ON DELETE CASCADE,
      company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      company_name TEXT NOT NULL, domain TEXT NOT NULL DEFAULT '',
      PRIMARY KEY(snapshot_id, company_id)
    );
    CREATE INDEX IF NOT EXISTS idx_agency_cohort_snapshots
      ON agency_cohort_snapshots(cohort_id, created_at DESC);
    """)


def _cohort_where(rules):
    if not isinstance(rules, list) or len(rules) > 20:
        raise ValueError("rules must be a list containing at most 20 conditions")
    # Cohorts feed prospecting, so companies already onboarded as clients
    # must never be included in a prospect audience.
    clauses, params = [
        "NOT EXISTS (SELECT 1 FROM agency_clients ac WHERE ac.company_id=companies.id)"
    ], []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("each cohort rule must be an object")
        field = _clean(rule.get("field"), 40)
        op = _clean(rule.get("operator"), 20)
        if field not in COHORT_FIELDS or op not in COHORT_OPERATORS:
            raise ValueError("unsupported cohort field or operator")
        column = COHORT_FIELDS[field]
        if op == "has_value":
            clauses.append(f"trim(COALESCE({column},'')) != ''")
            continue
        value = rule.get("value")
        if op == "in":
            if not isinstance(value, list) or not value or len(value) > 20:
                raise ValueError("the 'in' operator requires 1-20 values")
            clean_values = [_clean(item, 180) for item in value]
            if any(not item for item in clean_values):
                raise ValueError("cohort values cannot be empty")
            clauses.append(f"{column} IN ({','.join('?' for _ in clean_values)})")
            params.extend(clean_values)
        else:
            value = _clean(value, 180)
            if not value:
                raise ValueError("cohort rule value is required")
            if op == "equals":
                clauses.append(f"lower(trim(COALESCE({column},'')))=lower(trim(?))")
                params.append(value)
            else:
                clauses.append(f"{column} LIKE ? ESCAPE '\\'")
                escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                params.append("%" + escaped + "%")
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params


@router.get("/cohorts")
async def list_cohorts():
    db = await _db()
    try:
        await _ensure_cohorts(db)
        rows = await (await db.execute("""
            SELECT c.*, s.id AS latest_snapshot_id, s.member_count AS latest_member_count,
                   s.created_at AS latest_refreshed_at
            FROM agency_cohorts c
            LEFT JOIN agency_cohort_snapshots s ON s.id=(
              SELECT id FROM agency_cohort_snapshots WHERE cohort_id=c.id
              ORDER BY created_at DESC LIMIT 1
            )
            ORDER BY c.updated_at DESC
        """)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["rules"] = json.loads(item.pop("rules_json"))
            items.append(item)
        return {"items": items}
    finally:
        await db.close()


@router.post("/cohorts")
async def create_cohort(request: Request):
    try:
        payload = await request.json()
        name = _clean(payload.get("name"), 120)
        description = _clean(payload.get("description"), 1000)
        rules = payload.get("rules", [])
        where, params = _cohort_where(rules)
        if not name:
            raise ValueError("cohort name is required")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)
    cohort_id, stamp = _id(), _now()
    db = await _db()
    try:
        await _ensure_cohorts(db)
        await db.execute(
            "INSERT INTO agency_cohorts(id,name,description,rules_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (cohort_id, name, description, json.dumps(rules, ensure_ascii=False), stamp, stamp)
        )
        await db.commit()
        return {"id": cohort_id, "success": True,
                "message": "Cohort saved. Refresh it to create a dated membership snapshot."}
    finally:
        await db.close()


@router.post("/cohorts/{cohort_id}/refresh")
async def refresh_cohort(cohort_id: str):
    db = await _db()
    try:
        await _ensure_cohorts(db)
        cohort = await (await db.execute(
            "SELECT rules_json FROM agency_cohorts WHERE id=?", (cohort_id,)
        )).fetchone()
        if not cohort:
            return JSONResponse({"error": "cohort not found"}, 404)
        try:
            rules = json.loads(cohort["rules_json"])
            where, params = _cohort_where(rules)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return JSONResponse({"error": "stored cohort rules are invalid: " + str(exc)}, 400)
        await db.execute("BEGIN IMMEDIATE")
        rows = await (await db.execute(
            "SELECT id,name,domain FROM companies" + where + " ORDER BY lower(name),id",
            tuple(params)
        )).fetchall()
        snapshot_id, stamp = _id(), _now()
        await db.execute(
            "INSERT INTO agency_cohort_snapshots(id,cohort_id,member_count,created_at) VALUES(?,?,?,?)",
            (snapshot_id, cohort_id, len(rows), stamp)
        )
        await db.executemany(
            "INSERT INTO agency_cohort_members(snapshot_id,company_id,company_name,domain) VALUES(?,?,?,?)",
            [(snapshot_id, row["id"], row["name"], row["domain"] or "") for row in rows]
        )
        await db.execute("UPDATE agency_cohorts SET updated_at=? WHERE id=?", (stamp, cohort_id))
        await db.commit()
        return {"snapshot_id": snapshot_id, "member_count": len(rows),
                "created_at": stamp, "message": "Membership snapshot saved; no company was contacted."}
    finally:
        await db.close()


@router.get("/cohorts/{cohort_id}/members")
async def list_cohort_members(cohort_id: str, snapshot_id: str = ""):
    db = await _db()
    try:
        await _ensure_cohorts(db)
        cohort = await (await db.execute(
            "SELECT id FROM agency_cohorts WHERE id=?", (cohort_id,)
        )).fetchone()
        if not cohort:
            return JSONResponse({"error": "cohort not found"}, 404)
        if snapshot_id:
            snapshot = await (await db.execute(
                "SELECT id,member_count,created_at FROM agency_cohort_snapshots WHERE id=? AND cohort_id=?",
                (snapshot_id, cohort_id)
            )).fetchone()
        else:
            snapshot = await (await db.execute(
                "SELECT id,member_count,created_at FROM agency_cohort_snapshots WHERE cohort_id=? ORDER BY created_at DESC LIMIT 1",
                (cohort_id,)
            )).fetchone()
        if not snapshot:
            return {"snapshot": None, "items": []}
        rows = await (await db.execute(
            "SELECT company_id,company_name,domain FROM agency_cohort_members WHERE snapshot_id=? ORDER BY lower(company_name)",
            (snapshot["id"],)
        )).fetchall()
        return {"snapshot": dict(snapshot), "items": [dict(row) for row in rows]}
    finally:
        await db.close()


# Human-review personalization draft endpoints follow the saved-cohort API above.

@router.post("/leads/{company_id}/personalize")
async def create_lead_personalization(company_id: str, work_run_id: str = ""):
    """Create editable local drafts from recorded evidence; never sends anything."""
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        company = await (await db.execute(
            "SELECT id,name,website,industry,location,description FROM companies WHERE id=?",
            (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error":"company not found"},404)
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        if run and run["status"] not in {"created","running"}:
            return JSONResponse({"error":"personalization cannot be created for a closed work run"},409)
        observations = await (await db.execute(
            """SELECT fact_type,value_text,evidence_url,confidence,observed_at
               FROM agency_company_observations
               WHERE company_id=? AND work_run_id=? ORDER BY observed_at DESC LIMIT 30""",
            (company_id,run["id"] if run else "")
        )).fetchall()
        if run:
            core_observations = []
        else:
            core_observations = await (await db.execute(
                """SELECT signal_code AS fact_type,value_text,value_num,evidence_url,confidence,observed_at
                   FROM observations WHERE company_id=? AND prospect_id='' ORDER BY observed_at DESC LIMIT 30""",
                (company_id,)
            )).fetchall()
        audit = await (await db.execute(
            """SELECT score,summary,findings_json,evidence_json,created_at
               FROM agency_website_audits WHERE company_id=? AND work_run_id=?
               ORDER BY created_at DESC LIMIT 1""",
            (company_id,run["id"] if run else "")
        )).fetchone()
        decision = await (await db.execute(
            """SELECT decision,score,reasons_json,rules_version FROM agency_lead_decisions
               WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 1""",
            (company_id,run["id"] if run else "")
        )).fetchone()
        facts = [dict(item) for item in observations] + [dict(item) for item in core_observations]
        # Keep every fact in the evidence ledger, but only let reasonably
        # confident observations drive a commercial recommendation.
        actionable_types = {
            str(item["fact_type"]).lower()
            for item in facts
            if item.get("confidence") is not None and float(item["confidence"]) >= 0.7
        }
        recommendations = []
        if {"booking_missing","no_booking"} & actionable_types:
            recommendations.append("CRM and appointment-booking workflow")
        elif "booking_link_not_detected" in actionable_types:
            recommendations.append("Assess whether appointment booking would improve the customer journey")
        if "slow_site" in actionable_types:
            recommendations.append("Website speed optimization and performance improvements")
        if "poor_mobile" in actionable_types:
            recommendations.append("Responsive website redesign and mobile conversion optimization")
        if "website_audit_score" in actionable_types and not {"poor_mobile","slow_site"} & actionable_types:
            recommendations.append("Website quality and conversion optimization")
        if {"weak_conversion","no_contact_form"} & actionable_types:
            recommendations.append("Lead-capture forms and CRM follow-up")
        elif "contact_path_not_detected" in actionable_types:
            recommendations.append("Review contact and lead-capture paths on the full website")
        if not recommendations:
            recommendations.append("Discovery call and website/conversion assessment")
        service = "; ".join(dict.fromkeys(recommendations))
        evidence = []
        for fact in facts:
            evidence.append({
                "type":fact["fact_type"],"value":fact["value_text"] if fact.get("value_text") else fact.get("value_num"),
                "url":fact["evidence_url"],"confidence":fact["confidence"],
                "observed_at":fact["observed_at"],
            })
        if audit:
            evidence.extend(json.loads(audit["evidence_json"]))
        verified_names = ", ".join(sorted({item["type"] for item in evidence if item.get("type")}))
        company_name = company["name"]
        report = (
            f"Prospect research brief: {company_name}\\n"
            f"Recorded industry (not independently verified): {company['industry'] or 'Not recorded'}\\n"
            f"Recorded location (not independently verified): {company['location'] or 'Not recorded'}\\n"
            f"Website: {company['website'] or 'Not recorded'}\\n"
            f"Potential service fit: {service}\\n"
            f"Latest audit: {audit['summary'] if audit else 'No website audit recorded.'}\\n"
            f"Evidence types recorded: {verified_names or 'None'}\\n"
            "Verification note: confirm every factual claim against its linked source before using externally."
        )
        message = (
            f"Hello {company_name} team,\\n\\n"
            f"I was reviewing your public website and noticed a possible opportunity around {service.lower()}. "
            "I prepared a short, clearly-labelled concept showing how this could work for your business. "
            "If this is relevant, you can review it and decide whether a conversation would be useful.\\n\\n"
            "This is an editable draft. Verify the observations and personalize it before any use."
        )
        followup = (
            f"Hello {company_name} team,\\n\\n"
            "I wanted to follow up on the concept I prepared. If improving the website or lead-handling process "
            "is not a current priority, no problem. Please let me know if you would prefer no further contact."
        )
        item_id = _id()
        await db.execute(
            """INSERT INTO agency_personalization_drafts
            (id,company_id,service_recommendation,report_text,message_draft,follow_up_draft,evidence_json,created_at,work_run_id)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (item_id,company_id,service,report,message,followup,
             json.dumps(evidence,ensure_ascii=False),_now(),run["id"] if run else "")
        )
        if run:
            stamp = _now()
            bundle_content = json.dumps({
                "personalization_id":item_id,"service_recommendation":service,
                "report_text":report,"message_draft":message,"follow_up_draft":followup,
                "evidence":evidence,"review_status":"needs_operator_review",
            },ensure_ascii=False,separators=(",",":"))
            await db.execute(
                """INSERT INTO agency_run_artifacts
                (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
                 artifact_key,record_id,content_json,created_at)
                VALUES(?,?,?,?,?,?,'research_report',?,'',?,?)""",
                (_id(),run["id"],run["client_id"],run["project_id"],run["client_service_id"],
                 run["service_id"],"personalization-"+item_id,bundle_content,stamp)
            )
            # Only create a send-shaped draft when a contact belonging to this
            # company has a usable email. It remains a local draft, never queued.
            recipient = await (await db.execute(
                """SELECT id,email FROM prospects WHERE company_id=? AND trim(email)!=''
                   ORDER BY email_verified DESC,updated_at DESC LIMIT 1""",
                (company_id,)
            )).fetchone()
            if recipient:
                message_content = json.dumps({
                    "recipient_email":recipient["email"],"recipient_prospect_id":recipient["id"],
                    "subject":f"A researched idea for {company_name}",
                    "body":message,"status":"draft","attachment_ids":[],
                },ensure_ascii=False,separators=(",",":"))
                await db.execute(
                    """INSERT INTO agency_run_artifacts
                    (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
                     artifact_key,record_id,content_json,created_at)
                    VALUES(?,?,?,?,?,?,'message',?,'',?,?)""",
                    (_id(),run["id"],run["client_id"],run["project_id"],run["client_service_id"],
                     run["service_id"],"personalized-message-"+item_id,message_content,stamp)
                )
        await db.commit()
        return {
            "id":item_id,"company_id":company_id,"work_run_id":run["id"] if run else "",
            "service_recommendation":service,
            "report_text":report,"message_draft":message,"follow_up_draft":followup,
            "evidence":evidence,"decision":dict(decision) if decision else None,
            "note":"Saved as editable drafts only. Nothing was sent and no prospect was contacted."
        }
    finally:
        await db.close()


@router.get("/leads/{company_id}/personalizations")
async def list_lead_personalizations(company_id: str, work_run_id: str = ""):
    db = await _db()
    try:
        run = await _validate_work_run(db,work_run_id,company_id)
        if isinstance(run,JSONResponse):
            return run
        rows = await (await db.execute(
            """SELECT * FROM agency_personalization_drafts
               WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 50""",
            (company_id,run["id"] if run else "")
        )).fetchall()
        return {"items":[{**dict(row),"evidence":json.loads(row["evidence_json"])} for row in rows],
                "company_id":company_id,"work_run_id":run["id"] if run else ""}
    finally:
        await db.close()


@router.post("/work-runs/{run_id}/messages/{artifact_id}/queue")
async def queue_run_message_for_human_approval(run_id: str, artifact_id: str):
    """Place one completed-run message artifact into the native outbox for human review."""
    db = await _db()
    try:
        run = await (await db.execute(
            """SELECT r.id,r.client_id,r.project_id,r.client_service_id,r.service_id,r.status,
                      ac.company_id
               FROM agency_work_runs r JOIN agency_clients ac ON ac.id=r.client_id
               WHERE r.id=?""",
            (run_id,)
        )).fetchone()
        if not run:
            return JSONResponse({"error":"work run not found"},404)
        if run["status"] != "completed":
            return JSONResponse({"error":"a client message can only be queued after its work run is completed"},409)
        # A completed work run is not itself permission to contact a prospect.
        # Require the latest decision for this exact client operation to be an
        # affirmative, current-rules recommendation, and ensure no newer
        # evidence has appeared since that decision was recorded.
        decision = await (await db.execute(
            """SELECT decision,score,rules_version,created_at
               FROM agency_lead_decisions
               WHERE company_id=? AND work_run_id=?
               ORDER BY created_at DESC,id DESC LIMIT 1""",
            (run["company_id"],run_id)
        )).fetchone()
        if not decision or decision["decision"] != "accept" or int(decision["score"] or 0) < 60:
            return JSONResponse({"error":"a current affirmative lead decision is required before a client message can enter review"},409)
        if decision["rules_version"] != LEAD_RULES_VERSION:
            return JSONResponse({"error":"lead decision uses outdated rules; evaluate this work run again"},409)
        evidence_rows = await (await db.execute(
            """SELECT observed_at AS stamp FROM agency_company_observations
                WHERE company_id=? AND work_run_id=?
               UNION ALL
               SELECT created_at AS stamp FROM agency_website_audits
                WHERE company_id=? AND work_run_id=?""",
            (run["company_id"],run_id,run["company_id"],run_id)
        )).fetchall()
        latest_evidence_stamp = max(
            (_observation_sort_timestamp(row["stamp"]) for row in evidence_rows),
            default=float("-inf"),
        )
        decision_stamp = _observation_sort_timestamp(decision["created_at"])
        if latest_evidence_stamp > decision_stamp:
            return JSONResponse({"error":"new evidence was added after the lead decision; evaluate this work run again before queueing"},409)
        artifact = await (await db.execute(
            """SELECT content_json FROM agency_run_artifacts
               WHERE id=? AND run_id=? AND client_id=? AND project_id=?
                 AND client_service_id=? AND service_id=? AND artifact_type='message'""",
            (artifact_id,run_id,run["client_id"],run["project_id"],run["client_service_id"],run["service_id"])
        )).fetchone()
        if not artifact:
            return JSONResponse({"error":"message artifact does not belong to this exact client work run"},404)
        try:
            content = json.loads(artifact["content_json"])
        except (TypeError,ValueError):
            return JSONResponse({"error":"saved message artifact is unreadable"},500)
        if not isinstance(content,dict):
            return JSONResponse({"error":"saved message artifact is invalid"},500)
        recipient = _clean(content.get("recipient_email"),254).lower()
        subject = _clean(content.get("subject"),250)
        body = content.get("body")
        prospect_id = _strict_identifier(content.get("recipient_prospect_id"),"recipient_prospect_id")
        attachments = content.get("attachment_ids",[])
        if not recipient or not subject or not isinstance(body,str) or not body.strip():
            return JSONResponse({"error":"message requires a recipient, subject and body"},400)
        if attachments:
            return JSONResponse({"error":"email attachment delivery is not implemented yet; remove attachments before queueing"},409)
        if prospect_id:
            prospect = await (await db.execute(
                """SELECT id,email,email_verified,email_status,status FROM prospects
                   WHERE id=? AND company_id=?""",
                (prospect_id,run["company_id"])
            )).fetchone()
        else:
            # Manual drafts may carry only an email address. Resolve it strictly
            # inside this client's company; never search the global contact list.
            matches = await (await db.execute(
                """SELECT id,email,email_verified,email_status,status FROM prospects
                   WHERE company_id=? AND lower(trim(email))=? ORDER BY id LIMIT 2""",
                (run["company_id"],recipient)
            )).fetchall()
            prospect = matches[0] if len(matches)==1 else None
        if not prospect:
            return JSONResponse({"error":"recipient email does not resolve to exactly one contact belonging to this client"},400)
        prospect_id = prospect["id"]
        if str(prospect["email"] or "").strip().lower() != recipient:
            return JSONResponse({"error":"message recipient email does not match the linked contact"},400)
        if str(prospect["status"] or "").strip().lower() in {"replied","opted_out","lost","meeting","closed"}:
            return JSONResponse({"error":"recipient has a stop-contact status and cannot enter the outbox"},409)
        if not prospect["email_verified"]:
            return JSONResponse({"error":"recipient email must be verified before it can enter the send queue"},409)
        if str(prospect["email_status"] or "").strip().lower() not in {"verified","valid"}:
            return JSONResponse({"error":"recipient email status must be verified before queueing"},409)
        from sellbird.state import StateManager
        state = StateManager(db_path=str(_db_path()))
        await state.init_db()
        suppression = await state.is_suppressed(recipient)
        if suppression:
            return JSONResponse({"error":f"recipient is globally suppressed ({suppression}) and cannot enter the outbox"},409)
        existing = await (await db.execute(
            "SELECT id,status FROM outbox WHERE agency_message_artifact_id=?",
            (artifact_id,)
        )).fetchone()
        if existing:
            return JSONResponse({"error":"this message artifact has already been queued","outbox_id":existing["id"],"status":existing["status"]},409)
        outbox_id = await state.add_outbox_item(
            prospect_id=prospect_id,
            to_email=recipient,
            subject=subject,
            body=body,
            send_at=_now(),
            status="pending_review",
            kind="reply",
            approved_by="",
            agency_client_id=run["client_id"],
            agency_project_id=run["project_id"],
            agency_client_service_id=run["client_service_id"],
            agency_service_id=run["service_id"],
            agency_run_id=run_id,
            agency_message_artifact_id=artifact_id,
        )
        if not outbox_id:
            return JSONResponse({"error":"message is already queued or could not be staged"},409)
        return {
            "success":True,"outbox_id":outbox_id,"status":"pending_review",
            "message":"Queued for human approval only. Nothing was sent.",
            "work_run_id":run_id,"message_artifact_id":artifact_id,
        }
    finally:
        await db.close()
