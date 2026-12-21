"""Internal agency invoice drafts and financial summaries.

These records are bookkeeping aids only: no invoices are sent and no payments
are collected or initiated by this module.
"""
import json
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path
from sellbird.agency_artifact_linking import link_commercial_record, validate_work_run_id

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
router = APIRouter(prefix="/api/agency", tags=["agency-finance"])


def _id():
    return uuid.uuid4().hex[:12]


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit=500):
    return str(value or "").strip()[:limit]


def _strict_id(value, field, *, required=False):
    """Validate opaque ownership IDs without trimming or truncating them."""
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError(f"{field} must be a string of at most 64 characters")
    if value != value.strip() or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError(f"{field} contains invalid whitespace or characters")
    return value


def _date(value):
    # Validate the complete supplied value; never coerce, trim, or truncate it.
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("date must be a string in the exact YYYY-MM-DD format")
    if value:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("date must use the exact YYYY-MM-DD format")
    return value


def _minor(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("amount must be a valid decimal number")
    if not amount.is_finite() or amount < 0 or amount > Decimal("999999999999"):
        raise ValueError("amount must be between 0 and 999999999999")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


async def _db():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_invoices (
      id TEXT PRIMARY KEY,
      invoice_number TEXT NOT NULL UNIQUE,
      client_id TEXT NOT NULL REFERENCES agency_clients(id),
      project_id TEXT REFERENCES agency_projects(id),
      proposal_id TEXT,
      title TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'draft',
      currency TEXT NOT NULL DEFAULT 'USD',
      subtotal_minor INTEGER NOT NULL DEFAULT 0,
      tax_minor INTEGER NOT NULL DEFAULT 0,
      total_minor INTEGER NOT NULL DEFAULT 0,
      items_json TEXT NOT NULL DEFAULT '[]',
      issue_date TEXT NOT NULL DEFAULT '',
      due_date TEXT NOT NULL DEFAULT '',
      notes TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_invoice_client
      ON agency_invoices(client_id, created_at DESC);
    CREATE TRIGGER IF NOT EXISTS trg_agency_invoice_project_insert
    BEFORE INSERT ON agency_invoices
    WHEN NEW.project_id IS NULL OR NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'invoice must reference a project belonging to its client'); END;
    CREATE TRIGGER IF NOT EXISTS trg_agency_invoice_project_update
    BEFORE UPDATE OF project_id,client_id ON agency_invoices
    WHEN NEW.project_id IS NULL OR NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'invoice must reference a project belonging to its client'); END;
    CREATE INDEX IF NOT EXISTS idx_agency_invoice_status
      ON agency_invoices(status, currency);
    """)
    proposal_table = await (await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_proposals'"
    )).fetchone()
    if proposal_table:
        await db.executescript("""
        CREATE TRIGGER IF NOT EXISTS trg_agency_invoice_proposal_project_insert
        BEFORE INSERT ON agency_invoices
        WHEN NEW.proposal_id IS NOT NULL AND NOT EXISTS(
          SELECT 1 FROM agency_proposals p
          WHERE p.id=NEW.proposal_id AND p.client_id=NEW.client_id
            AND p.project_id=NEW.project_id
        )
        BEGIN SELECT RAISE(ABORT,'invoice proposal must belong to the same client project'); END;
        CREATE TRIGGER IF NOT EXISTS trg_agency_invoice_proposal_project_update
        BEFORE UPDATE OF proposal_id,project_id,client_id ON agency_invoices
        WHEN NEW.proposal_id IS NOT NULL AND NOT EXISTS(
          SELECT 1 FROM agency_proposals p
          WHERE p.id=NEW.proposal_id AND p.client_id=NEW.client_id
            AND p.project_id=NEW.project_id
        )
        BEGIN SELECT RAISE(ABORT,'invoice proposal must belong to the same client project'); END;
        """)
    return db


async def _exists(db, table, record_id):
    row = await (await db.execute(
        f"SELECT id FROM {table} WHERE id=?", (record_id,)
    )).fetchone()
    return row is not None


def _normalize_items(items):
    if not isinstance(items, list) or not items or len(items) > 100:
        raise ValueError("1 to 100 invoice line items are required")
    normalized = []
    subtotal = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each invoice line must be an object")
        description = _clean(item.get("description"), 500)
        if not description:
            raise ValueError("each invoice line needs a description")
        try:
            quantity = Decimal(str(item.get("quantity", 1)))
            unit_value = Decimal(str(item.get("unit_price_minor", 0)))
            if not unit_value.is_finite() or unit_value != unit_value.to_integral_value():
                raise ValueError("unit price must be an integer minor-unit amount")
            unit_minor = int(unit_value)
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("invalid quantity or unit price")
        if not quantity.is_finite() or quantity <= 0 or quantity > 100000:
            raise ValueError("quantity must be greater than 0 and at most 100000")
        if unit_minor < 0 or unit_minor > 999999999999:
            raise ValueError("unit price is outside the allowed range")
        line_total = int((quantity * unit_minor).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        ))
        subtotal += line_total
        if subtotal > 999999999999:
            raise ValueError("invoice total is too large")
        normalized.append({
            "description": description,
            "quantity": str(quantity),
            "unit_price_minor": unit_minor,
            "line_total_minor": line_total,
        })
    return normalized, subtotal


@router.get("/invoices")
async def list_invoices(client_id: str = "", project_id: str = "", status: str = ""):
    try:
        client_id = _strict_id(client_id, "client_id") if client_id else ""
        project_id = _strict_id(project_id, "project_id") if project_id else ""
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        clauses, params = [], []
        if client_id:
            clauses.append("i.client_id=?")
            params.append(client_id)
        if project_id:
            clauses.append("i.project_id=?")
            params.append(project_id)
        if status:
            if status not in {"draft", "approved", "paid", "void"}:
                return JSONResponse({"error": "invalid invoice status"}, 400)
            clauses.append("i.status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = await (await db.execute(
            "SELECT i.*, c.name AS client_name FROM agency_invoices i "
            "JOIN agency_clients ac ON ac.id=i.client_id "
            "JOIN companies c ON c.id=ac.company_id" + where +
            " ORDER BY i.created_at DESC", tuple(params)
        )).fetchall()
        return {"items": [dict(row) for row in rows]}
    finally:
        await db.close()


@router.post("/invoices")
async def create_invoice(request: Request):
    payload = await request.json()
    title = _clean(payload.get("title"), 180)
    currency = _clean(payload.get("currency", "USD"), 3).upper()
    try:
        client_id = _strict_id(payload.get("client_id"), "client_id", required=True)
        project_id = _strict_id(payload.get("project_id"), "project_id", required=True)
        proposal_id = _strict_id(payload.get("proposal_id"), "proposal_id")
        work_run_id = validate_work_run_id(payload.get("work_run_id"))
        if not title or len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise ValueError("client, title and a three-letter currency are required")
        items, subtotal = _normalize_items(payload.get("items"))
        tax_minor = _minor(payload.get("tax_amount", "0"))
        if subtotal + tax_minor > 999999999999:
            raise ValueError("invoice total is too large")
        issue_date = _date(payload.get("issue_date"))
        due_date = _date(payload.get("due_date"))
        if issue_date and due_date and due_date < issue_date:
            raise ValueError("due_date cannot be earlier than issue_date")
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)

    db = await _db()
    try:
        if not await _exists(db, "agency_clients", client_id):
            return JSONResponse({"error": "client not found"}, 404)
        if not project_id:
            return JSONResponse({"error": "project_id is required for every invoice"}, 400)
        row = await (await db.execute(
            "SELECT id,client_id FROM agency_projects WHERE id=?", (project_id,)
        )).fetchone()
        if not row:
            return JSONResponse({"error": "project not found"}, 404)
        if row["client_id"] != client_id:
            return JSONResponse({"error": "project does not belong to this client"}, 400)
        if proposal_id:
            proposal_table = await (await db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_proposals'"
            )).fetchone()
            if not proposal_table:
                return JSONResponse({"error": "proposal not found"}, 404)
            row = await (await db.execute(
                "SELECT id,client_id,project_id,currency FROM agency_proposals WHERE id=?",
                (proposal_id,)
            )).fetchone()
            if not row:
                return JSONResponse({"error": "proposal not found"}, 404)
            if row["client_id"] != client_id:
                return JSONResponse({"error": "proposal does not belong to this client"}, 400)
            if row["project_id"] != project_id:
                return JSONResponse({"error": "proposal must belong to the invoice project"}, 400)
            if row["currency"] != currency:
                return JSONResponse({"error": "proposal currency does not match invoice currency"}, 400)

        invoice_id = _id()
        stamp = _now()
        await db.execute("BEGIN IMMEDIATE")
        invoice_number = "DRAFT-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + invoice_id[:6].upper()
        await db.execute(
            """INSERT INTO agency_invoices
            (id,invoice_number,client_id,project_id,proposal_id,title,status,currency,
             subtotal_minor,tax_minor,total_minor,items_json,issue_date,due_date,notes,created_at,updated_at)
            VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?)""",
            (invoice_id, invoice_number, client_id, project_id or None,
             proposal_id or None, title, currency, subtotal, tax_minor,
             subtotal + tax_minor, json.dumps(items), issue_date, due_date,
             _clean(payload.get("notes"), 5000), stamp, stamp)
        )
        if work_run_id:
            await link_commercial_record(db, work_run_id=work_run_id, client_id=client_id,
                                         project_id=project_id, artifact_type="invoice", record_id=invoice_id)
        await db.commit()
        return {
            "id": invoice_id, "invoice_number": invoice_number, "status": "draft",
            "work_run_id": work_run_id or None,
            "currency": currency, "subtotal_minor": subtotal,
            "tax_minor": tax_minor, "total_minor": subtotal + tax_minor,
            "message": "Saved as an internal draft. Nothing was sent and no payment was requested."
        }
    except (ValueError, aiosqlite.IntegrityError) as exc:
        await db.rollback()
        return JSONResponse({"error": str(exc)}, 400)
    finally:
        await db.close()


@router.patch("/invoices/{invoice_id}")
async def update_invoice(invoice_id: str, request: Request):
    payload = await request.json()
    db = await _db()
    try:
        old = await (await db.execute(
            "SELECT * FROM agency_invoices WHERE id=?", (invoice_id,)
        )).fetchone()
        if not old:
            return JSONResponse({"error": "invoice not found"}, 404)
        status = _clean(payload.get("status", old["status"]), 20)
        if status not in {"draft", "approved", "paid", "void"}:
            return JSONResponse({"error": "invalid invoice status"}, 400)
        allowed_transitions = {
            "draft": {"draft", "approved", "void"},
            "approved": {"approved", "paid", "void"},
            # Paid invoices require a separate refund/credit-note workflow;
            # this status cannot be reversed by a generic edit.
            "paid": {"paid"},
            "void": {"void"},
        }
        if status not in allowed_transitions[old["status"]]:
            return JSONResponse({
                "error": f"invoice cannot transition from {old['status']} to {status}"
            }, 400)
        notes = _clean(payload.get("notes", old["notes"]), 5000)
        await db.execute(
            "UPDATE agency_invoices SET status=?,notes=?,updated_at=? WHERE id=?",
            (status, notes, _now(), invoice_id)
        )
        await db.commit()
        return {
            "success": True, "status": status,
            "message": "Internal bookkeeping status only; no payment was collected and no client was notified."
        }
    finally:
        await db.close()


@router.get("/finance/summary")
async def finance_summary():
    db = await _db()
    try:
        rows = await (await db.execute("""
            SELECT currency,
              COUNT(*) AS invoice_count,
              SUM(CASE WHEN status='draft' THEN 1 ELSE 0 END) AS draft_count,
              SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) AS outstanding_count,
              SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) AS paid_count,
              SUM(CASE WHEN status='void' THEN 1 ELSE 0 END) AS void_count,
              SUM(CASE WHEN status='approved' THEN total_minor ELSE 0 END) AS outstanding_minor,
              SUM(CASE WHEN status='paid' THEN total_minor ELSE 0 END) AS paid_minor
            FROM agency_invoices GROUP BY currency ORDER BY currency
        """)).fetchall()
        return {"currencies": [dict(row) for row in rows],
                "note": "Totals are grouped by currency and reflect manually maintained internal statuses."}
    finally:
        await db.close()
