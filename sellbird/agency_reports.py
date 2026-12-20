"""Read-only operational reporting for the internal agency workspace."""
from datetime import date

import aiosqlite
from fastapi import APIRouter

from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
router = APIRouter(prefix="/api/agency", tags=["agency-reports"])


async def _table_exists(db, name):
    row = await (await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    )).fetchone()
    return row is not None


async def _counts(db, table, status_column="status"):
    if not await _table_exists(db, table):
        return {}
    rows = await (await db.execute(
        f"SELECT {status_column} AS status, COUNT(*) AS count FROM {table} GROUP BY {status_column}"
    )).fetchall()
    return {str(row["status"] or "unknown"): int(row["count"]) for row in rows}


@router.get("/reports/overview")
async def agency_report_overview():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
    db.row_factory = aiosqlite.Row
    try:
        clients = await _counts(db, "agency_clients")
        projects = await _counts(db, "agency_projects")
        tasks = await _counts(db, "agency_tasks")
        milestones = await _counts(db, "agency_milestones")
        websites = await _counts(db, "agency_websites")
        proposals = await _counts(db, "agency_proposals")
        invoices = await _counts(db, "agency_invoices")

        overdue_tasks = 0
        if await _table_exists(db, "agency_tasks"):
            row = await (await db.execute(
                """SELECT COUNT(*) AS count FROM agency_tasks
                   WHERE due_date!='' AND due_date<? AND status NOT IN ('done','cancelled')""",
                (date.today().isoformat(),)
            )).fetchone()
            overdue_tasks = int(row["count"])

        asset_count = 0
        if await _table_exists(db, "agency_assets"):
            row = await (await db.execute(
                "SELECT COUNT(*) AS count FROM agency_assets"
            )).fetchone()
            asset_count = int(row["count"])

        appointment_counts = await _counts(db, "agency_appointments")
        currency_totals = []
        if await _table_exists(db, "agency_invoices"):
            rows = await (await db.execute("""
                SELECT currency,
                  SUM(CASE WHEN status='approved' THEN total_minor ELSE 0 END) AS outstanding_minor,
                  SUM(CASE WHEN status='paid' THEN total_minor ELSE 0 END) AS paid_minor
                FROM agency_invoices GROUP BY currency ORDER BY currency
            """)).fetchall()
            currency_totals = [dict(row) for row in rows]

        def total(values):
            return sum(values.values())

        return {
            "totals": {
                "clients": total(clients), "projects": total(projects),
                "tasks": total(tasks), "websites": total(websites),
                "proposals": total(proposals), "invoices": total(invoices),
                "assets": asset_count, "overdue_tasks": overdue_tasks,
            },
            "by_status": {
                "clients": clients, "projects": projects, "tasks": tasks,
                "milestones": milestones, "websites": websites,
                "proposals": proposals, "invoices": invoices,
                "appointments": appointment_counts,
            },
            "invoice_totals_by_currency": currency_totals,
            "note": "Internal workspace counts only. Financial amounts remain separated by currency; no external systems are queried."
        }
    finally:
        await db.close()
