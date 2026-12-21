"""Prospect-specific, unofficial demo websites generated with a local model only.

These are private drafts for internal review. No demo is published, hosted, or
represented as an official website of the prospect.
"""
import asyncio
import html
import json
import re
import uuid
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path
from sellbird import agency_site_generator as site_generator

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
router = APIRouter(prefix="/api/agency", tags=["agency-prospect-demos"])
MAX_PROJECT_BYTES = 2_000_000


def _id():
    return uuid.uuid4().hex


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit=1000):
    return " ".join(str(value or "").split())[:limit]

def _strict_work_run_id(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > 64 or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("work_run_id must be a valid string of at most 64 characters")
    return value

async def _agency_client_link(db, company_id):
    exists = await (await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_clients'"
    )).fetchone()
    if not exists:
        return None
    return await (await db.execute(
        "SELECT id FROM agency_clients WHERE company_id=? ORDER BY created_at LIMIT 1",
        (company_id,)
    )).fetchone()


async def _agency_work_run(db, work_run_id):
    exists = await (await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_work_runs'"
    )).fetchone()
    if not exists:
        return None
    return await (await db.execute(
        "SELECT id,client_id,project_id,run_type,status FROM agency_work_runs WHERE id=?",
        (work_run_id,)
    )).fetchone()


async def _db():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_prospect_demos (
      id TEXT PRIMARY KEY,
      company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
      project_id TEXT NOT NULL DEFAULT '',
      work_run_id TEXT NOT NULL DEFAULT '',
      name TEXT NOT NULL,
      model TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'draft',
      current_version INTEGER NOT NULL DEFAULT 1,
      brief_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_prospect_demos_company
      ON agency_prospect_demos(company_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS agency_prospect_demo_versions (
      id TEXT PRIMARY KEY,
      demo_id TEXT NOT NULL REFERENCES agency_prospect_demos(id) ON DELETE CASCADE,
      version INTEGER NOT NULL,
      project_data_json TEXT NOT NULL,
      change_note TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      UNIQUE(demo_id, version)
    );
    """)
    columns = {row["name"] for row in await (await db.execute(
        "PRAGMA table_info(agency_prospect_demos)"
    )).fetchall()}
    if "project_id" not in columns:
        await db.execute("ALTER TABLE agency_prospect_demos ADD COLUMN project_id TEXT NOT NULL DEFAULT ''")
    if "work_run_id" not in columns:
        await db.execute("ALTER TABLE agency_prospect_demos ADD COLUMN work_run_id TEXT NOT NULL DEFAULT ''")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_agency_prospect_demos_run ON agency_prospect_demos(work_run_id,company_id,created_at DESC)")
    run_table = await (await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_work_runs'"
    )).fetchone()
    if run_table:
        await db.executescript("""
        CREATE TRIGGER IF NOT EXISTS trg_agency_prospect_demo_run_insert
        BEFORE INSERT ON agency_prospect_demos
        WHEN NEW.work_run_id!='' AND NOT EXISTS(
          SELECT 1 FROM agency_work_runs r
          JOIN agency_clients c ON c.id=r.client_id
          WHERE r.id=NEW.work_run_id AND r.project_id=NEW.project_id
            AND c.company_id=NEW.company_id
        )
        BEGIN SELECT RAISE(ABORT,'prospect demo must belong to the exact client project and work run'); END;
        CREATE TRIGGER IF NOT EXISTS trg_agency_prospect_demo_run_update
        BEFORE UPDATE OF company_id,project_id,work_run_id ON agency_prospect_demos
        WHEN NEW.work_run_id!='' AND NOT EXISTS(
          SELECT 1 FROM agency_work_runs r
          JOIN agency_clients c ON c.id=r.client_id
          WHERE r.id=NEW.work_run_id AND r.project_id=NEW.project_id
            AND c.company_id=NEW.company_id
        )
        BEGIN SELECT RAISE(ABORT,'prospect demo must belong to the exact client project and work run'); END;
        CREATE TRIGGER IF NOT EXISTS trg_agency_prospect_demo_scope_immutable
        BEFORE UPDATE OF company_id,project_id,work_run_id ON agency_prospect_demos
        WHEN OLD.company_id!=NEW.company_id OR OLD.project_id!=NEW.project_id
          OR OLD.work_run_id!=NEW.work_run_id
        BEGIN SELECT RAISE(ABORT,'prospect demo client, project and work run identity is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS trg_agency_prospect_demo_client_run_required_insert
        BEFORE INSERT ON agency_prospect_demos
        WHEN EXISTS(SELECT 1 FROM agency_clients c WHERE c.company_id=NEW.company_id)
          AND (NEW.work_run_id='' OR NOT EXISTS(
            SELECT 1 FROM agency_work_runs r
            JOIN agency_clients c ON c.id=r.client_id
            WHERE r.id=NEW.work_run_id AND r.project_id=NEW.project_id
              AND c.company_id=NEW.company_id AND r.run_type='website'
          ))
        BEGIN SELECT RAISE(ABORT,'client website demo requires its exact website work run'); END;
        CREATE TRIGGER IF NOT EXISTS trg_agency_prospect_demo_client_run_required_update
        BEFORE UPDATE OF company_id,project_id,work_run_id ON agency_prospect_demos
        WHEN EXISTS(SELECT 1 FROM agency_clients c WHERE c.company_id=NEW.company_id)
          AND (NEW.work_run_id='' OR NOT EXISTS(
            SELECT 1 FROM agency_work_runs r
            JOIN agency_clients c ON c.id=r.client_id
            WHERE r.id=NEW.work_run_id AND r.project_id=NEW.project_id
              AND c.company_id=NEW.company_id AND r.run_type='website'
          ))
        BEGIN SELECT RAISE(ABORT,'client website demo requires its exact website work run'); END;
        """)
    await db.commit()
    return db


def _text_nodes_only(node, depth=0, budget=None):
    """Preserve inert text from deeply nested trees without recursive rendering."""
    remaining = budget if isinstance(budget, list) else [5000]
    output = []
    stack = [node]
    while stack and remaining[0] > 0:
        current = stack.pop()
        remaining[0] -= 1
        if isinstance(current, list):
            stack.extend(reversed(current[:5000]))
        elif isinstance(current, dict):
            if current.get("type") == "textnode":
                output.append(html.escape(_clean(current.get("content"), 12000)))
            else:
                children = current.get("components", [])
                if isinstance(children, (list, dict)):
                    stack.append(children)
    return "".join(output)


def _safe_node(node, depth=0, budget=None):
    """Render bounded, allow-listed GrapesJS JSON nodes as inert HTML."""
    if budget is None:
        budget = [5000]
    if budget[0] <= 0:
        return ""
    if depth > 20:
        return _text_nodes_only(node)
    budget[0] -= 1
    if isinstance(node, list):
        return "".join(_safe_node(item, depth + 1, budget) for item in node[:5000])
    if isinstance(node, str):
        return html.escape(node)
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "textnode":
        return html.escape(_clean(node.get("content"), 12000))
    if node.get("type") == "text":
        return _safe_node(node.get("components", []), depth + 1, budget)
    tag = str(node.get("tagName") or "div").lower()
    allowed_tags = {
        "main", "header", "footer", "section", "article", "div", "span",
        "h1", "h2", "h3", "h4", "p", "a", "ul", "ol", "li", "strong",
        "em", "blockquote", "nav",
    }
    if tag not in allowed_tags:
        return ""
    attrs = []
    raw_attrs = node.get("attributes") if isinstance(node.get("attributes"), dict) else {}
    for key in ("class", "id"):
        value = _clean(raw_attrs.get(key), 180)
        if value:
            attrs.append(f' {key}="{html.escape(value, quote=True)}"')
    href = _clean(raw_attrs.get("href"), 300)
    if tag == "a":
        safe_fragment = href.startswith("#") and not href.startswith("#//")
        safe_email = href.startswith("mailto:") and bool(
            site_generator.EMAIL_RE.fullmatch(href[7:])
        )
        safe_phone = href.startswith("tel:") and bool(
            site_generator.PHONE_RE.fullmatch(href[4:])
        )
        if safe_fragment or safe_email or safe_phone:
            attrs.append(f' href="{html.escape(href, quote=True)}"')
    children = node.get("components", [])
    inner = _safe_node(children, depth + 1, budget)
    if tag in {"img", "input", "meta", "link"}:
        return ""
    return f"<{tag}{''.join(attrs)}>{inner}</{tag}>"


def _render_preview(name, project_data):
    pages = project_data.get("pages") if isinstance(project_data, dict) else []
    if not isinstance(pages, list) or not pages or not isinstance(pages[0], dict):
        raise ValueError("demo version has no valid pages")
    body = _safe_node(pages[0].get("component", {}))
    title = html.escape(_clean(name, 180) or "Concept demo")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none';">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f7fb;color:#182033;font:16px/1.6 system-ui,sans-serif}}
.notice{{padding:10px 18px;background:#fff3cd;color:#624d03;text-align:center;font-size:13px;border-bottom:1px solid #ead9a0}}
main{{max-width:1100px;margin:0 auto;padding:28px 22px}}header{{font-weight:700;margin-bottom:24px}}
.hero{{padding:72px 28px;border-radius:22px;background:linear-gradient(135deg,#16213e,#315b82);color:#fff}}
h1{{font-size:clamp(2rem,5vw,4rem);line-height:1.08;margin:0 0 18px}}h2{{font-size:2rem;margin:30px 0 18px}}
p{{max-width:70ch}}a{{display:inline-block;color:inherit}}.hero a{{margin-top:18px;padding:12px 20px;border-radius:9px;background:#fff;color:#16213e;text-decoration:none;font-weight:700}}
.service-card{{display:inline-block;vertical-align:top;width:min(31%,320px);min-height:90px;margin:1%;padding:18px;border:1px solid #dce3ed;border-radius:14px;background:white}}
footer{{margin-top:40px;padding:28px;background:#e9eef6;border-radius:16px}}
@media(max-width:700px){{main{{padding:16px}}.hero{{padding:42px 20px}}.service-card{{width:100%;margin:8px 0}}}}
</style>
</head>
<body>
<div class="notice">UNOFFICIAL CONCEPT DEMO · NOT AFFILIATED WITH OR APPROVED BY THE COMPANY · DRAFT CONTENT MUST BE VERIFIED</div>
{body}
</body></html>"""


@router.post("/leads/{company_id}/demos/generate")
async def generate_prospect_demo(company_id: str, request: Request):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        return JSONResponse({"error": "request body must be an object"}, 400)
    try:
        work_run_id = _strict_work_run_id(payload.get("work_run_id"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        company = await (await db.execute(
            "SELECT id,name,website,industry,location,description FROM companies WHERE id=?",
            (company_id,)
        )).fetchone()
        if not company:
            return JSONResponse({"error": "company not found"}, 404)
        client_link = await _agency_client_link(db, company_id)
        run = None
        if work_run_id:
            run = await _agency_work_run(db, work_run_id)
            if not run:
                return JSONResponse({"error": "work run not found"}, 404)
            if not client_link or run["client_id"] != client_link["id"]:
                return JSONResponse({"error": "work run does not belong to this company's client"}, 400)
            if run["run_type"] != "website":
                return JSONResponse({"error": "private prospect demos must be created in a website work run"}, 400)
            if run["status"] not in {"created", "running"}:
                return JSONResponse({"error": "website demos cannot be added to a closed work run"}, 409)
        elif client_link:
            return JSONResponse({"error": "work_run_id is required for a client-specific website demo"}, 400)
        services = payload.get("services", [])
        if not isinstance(services, list) or not 1 <= len(services) <= 8:
            return JSONResponse({"error": "provide 1 to 8 verified business services"}, 400)
        services = [_clean(item, 180) for item in services if _clean(item, 180)]
        brief = {
            "business_name": _clean(company["name"], 180),
            "industry": _clean(payload.get("industry") or company["industry"], 100),
            "audience": _clean(payload.get("audience"), 500),
            "description": _clean(payload.get("description") or company["description"], 1800),
            "services": services,
            "location": _clean(payload.get("location") or company["location"], 180),
            "contact_email": _clean(payload.get("contact_email"), 254),
            "contact_phone": _clean(payload.get("contact_phone"), 32),
            "call_to_action": _clean(payload.get("call_to_action") or "Request information", 80),
        }
        if not brief["industry"] or not brief["description"]:
            return JSONResponse({"error": "provide a verified industry and business description"}, 400)
        if not brief["contact_email"] and not brief["contact_phone"]:
            return JSONResponse({"error": "provide a verified public contact email or phone number"}, 400)
        model = _clean(payload.get("model") or "qwen2.5:3b", 100)
    finally:
        await db.close()

    try:
        copy = await asyncio.to_thread(site_generator.generate_site_copy, brief, model)
        project_data = site_generator.build_project_data(brief, copy)
        encoded = json.dumps(project_data, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_PROJECT_BYTES:
            raise ValueError("generated demo exceeded the 2 MB project limit")
    except site_generator.LocalModelUnavailable as exc:
        return JSONResponse({"error": str(exc), "code": "local_model_unavailable"}, 503)
    except (ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, 400)

    db = await _db()
    try:
        demo_id, version_id, stamp = _id(), _id(), _now()
        name = f"{brief['business_name']} · Concept demo"
        await db.execute(
            """INSERT INTO agency_prospect_demos
            (id,company_id,project_id,work_run_id,name,model,status,current_version,brief_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,'draft',1,?,?,?)""",
            (demo_id,company_id,run["project_id"] if run else "",work_run_id,name,model,
             json.dumps(brief,ensure_ascii=False),stamp,stamp)
        )
        await db.execute(
            """INSERT INTO agency_prospect_demo_versions
            (id,demo_id,version,project_data_json,change_note,created_at)
            VALUES(?,?,1,?,?,?)""",
            (version_id,demo_id,encoded,"Generated locally from the reviewed prospect brief",stamp)
        )
        await db.commit()
        return {
            "success": True, "demo": {"id":demo_id,"company_id":company_id,"project_id":run["project_id"] if run else "", "work_run_id":work_run_id,"name":name,
                "model":model,"status":"draft","current_version":1,"created_at":stamp},
            "version": {"id":version_id,"version":1},
            "note":"Private local concept draft only. No hosting, publication, contact or external AI call occurred."
        }
    finally:
        await db.close()


@router.get("/leads/{company_id}/demos")
async def list_prospect_demos(company_id: str, work_run_id: str = ""):
    try:
        work_run_id = _strict_work_run_id(work_run_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    db = await _db()
    try:
        client_link = await _agency_client_link(db, company_id)
        if client_link:
            if not work_run_id:
                return JSONResponse({"error": "work_run_id is required to list client-specific website demos"}, 400)
            run = await _agency_work_run(db, work_run_id)
            if not run or run["client_id"] != client_link["id"]:
                return JSONResponse({"error": "work run does not belong to this company's client"}, 400)
        elif work_run_id:
            return JSONResponse({"error": "global prospect demos cannot be listed under a client work run"}, 400)
        rows = await (await db.execute(
            "SELECT id,company_id,project_id,work_run_id,name,model,status,current_version,created_at,updated_at "
            "FROM agency_prospect_demos WHERE company_id=? AND work_run_id=? ORDER BY created_at DESC LIMIT 50",
            (company_id,work_run_id)
        )).fetchall()
        return {"items":[dict(row) for row in rows]}
    finally:
        await db.close()


@router.get("/demos/{demo_id}/versions")
async def list_prospect_demo_versions(demo_id: str):
    db = await _db()
    try:
        exists = await (await db.execute(
            "SELECT id FROM agency_prospect_demos WHERE id=?", (demo_id,)
        )).fetchone()
        if not exists:
            return JSONResponse({"error":"demo not found"},404)
        rows = await (await db.execute(
            "SELECT id,version,change_note,created_at FROM agency_prospect_demo_versions "
            "WHERE demo_id=? ORDER BY version DESC LIMIT 100",
            (demo_id,)
        )).fetchall()
        return {"items":[dict(row) for row in rows]}
    finally:
        await db.close()


@router.get("/demos/{demo_id}/versions/{version}")
async def get_prospect_demo_version(demo_id: str, version: int):
    db = await _db()
    try:
        row = await (await db.execute(
            """SELECT v.id,v.demo_id,v.version,v.project_data_json,v.change_note,v.created_at,
                      d.company_id,d.name,d.status
               FROM agency_prospect_demo_versions v JOIN agency_prospect_demos d ON d.id=v.demo_id
               WHERE v.demo_id=? AND v.version=?""",
            (demo_id,version)
        )).fetchone()
        if not row:
            return JSONResponse({"error":"demo version not found"},404)
        item = dict(row)
        item["project_data"] = json.loads(item.pop("project_data_json"))
        return item
    finally:
        await db.close()


@router.get("/demos/{demo_id}/preview")
async def preview_prospect_demo(demo_id: str, version: int = 0, page: int = 0):
    db = await _db()
    try:
        demo = await (await db.execute(
            "SELECT id,name,current_version FROM agency_prospect_demos WHERE id=?", (demo_id,)
        )).fetchone()
        if not demo:
            return JSONResponse({"error":"demo not found"},404)
        version = int(version or demo["current_version"])
        row = await (await db.execute(
            "SELECT project_data_json FROM agency_prospect_demo_versions WHERE demo_id=? AND version=?",
            (demo_id,version)
        )).fetchone()
        if not row:
            return JSONResponse({"error":"demo version not found"},404)
        project_data = json.loads(row["project_data_json"])
        pages = project_data.get("pages") if isinstance(project_data,dict) else []
        if not isinstance(pages,list) or page < 0 or page >= len(pages):
            return JSONResponse({"error":"requested demo page does not exist"},400)
        selected_page = pages[page]
        if not isinstance(selected_page, dict):
            return JSONResponse({"error":"demo page must be an object"},400)
        try:
            rendered = _render_preview(demo["name"],{"pages":[selected_page]})
        except ValueError as exc:
            return JSONResponse({"error":str(exc)},400)
        return {"demo_id":demo_id,"version":version,"html":rendered,
                "page_index":page,"page_name":_clean(selected_page.get("name"),100),
                "page_count":len(pages),
                "note":"Sandboxed preview only. This is not a published website."}
    finally:
        await db.close()


@router.get("/demos/{demo_id}/qa")
async def qa_prospect_demo(demo_id: str, version: int = 0):
    """Run local structural QA on a saved demo version; never publishes it."""
    db = await _db()
    try:
        demo = await (await db.execute(
            "SELECT id,name,current_version FROM agency_prospect_demos WHERE id=?", (demo_id,)
        )).fetchone()
        if not demo:
            return JSONResponse({"error":"demo not found"},404)
        selected_version = int(version or demo["current_version"])
        row = await (await db.execute(
            "SELECT project_data_json FROM agency_prospect_demo_versions WHERE demo_id=? AND version=?",
            (demo_id,selected_version)
        )).fetchone()
        if not row:
            return JSONResponse({"error":"demo version not found"},404)
        project_data = json.loads(row["project_data_json"])
    finally:
        await db.close()

    pages = project_data.get("pages") if isinstance(project_data,dict) else None
    if not isinstance(pages,list) or not 1 <= len(pages) <= 20:
        return {"demo_id":demo_id,"version":selected_version,"status":"blocked",
                "findings":[{"severity":"error","code":"INVALID_PAGE_SET","detail":"Expected 1-20 page objects."}],
                "note":"Local QA only. No deployment or publication was attempted."}
    findings, page_results = [], []
    contact_page = False
    for index,page in enumerate(pages):
        if not isinstance(page,dict):
            findings.append({"severity":"error","code":"INVALID_PAGE","page":index,"detail":"Page entry is not an object."})
            continue
        page_name = _clean(page.get("name"),100) or f"Page {index+1}"
        contact_page = contact_page or "contact" in page_name.lower()
        try:
            rendered = _render_preview(demo["name"],{"pages":[page]})
        except (ValueError,TypeError,AttributeError) as exc:
            findings.append({"severity":"error","code":"RENDER_FAILED","page":page_name,"detail":str(exc)[:240]})
            continue
        has_h1 = "<h1" in rendered.lower()
        if not has_h1:
            findings.append({"severity":"warning","code":"MISSING_PRIMARY_HEADING","page":page_name,
                             "detail":"No H1 heading was found in the safe rendered page."})
        if "<script" in rendered.lower() or "javascript:" in rendered.lower():
            findings.append({"severity":"error","code":"UNSAFE_MARKUP","page":page_name,
                             "detail":"Unsafe script or link content survived the preview renderer."})
        page_results.append({"name":page_name,"has_h1":has_h1,"rendered_bytes":len(rendered.encode("utf-8"))})
    if not contact_page:
        findings.append({"severity":"warning","code":"CONTACT_PAGE_MISSING",
                         "detail":"No page is named Contact; verify a clear contact path before delivery."})
    findings.append({"severity":"info","code":"INTERACTIVE_FORMS_DISABLED",
                     "detail":"The prospect demo sandbox intentionally disables form submission and external scripts."})
    errors = sum(1 for item in findings if item["severity"]=="error")
    warnings = sum(1 for item in findings if item["severity"]=="warning")
    status = "blocked" if errors else "passed_with_warnings" if warnings else "passed"
    return {
        "demo_id":demo_id,"version":selected_version,"status":status,
        "page_count":len(pages),"pages":page_results,"findings":findings,
        "note":"Structural QA of a private local preview only. This is not a live-site, accessibility, performance or deployment certification.",
    }


@router.post("/demos/{demo_id}/versions")
async def save_prospect_demo_version(demo_id: str, request: Request):
    payload = await request.json()
    project_data = payload.get("project_data") if isinstance(payload,dict) else None
    pages = project_data.get("pages") if isinstance(project_data,dict) else None
    if (not isinstance(pages,list) or not 1 <= len(pages) <= 20
            or any(not isinstance(page,dict) for page in pages)):
        return JSONResponse({"error":"project_data must contain 1-20 page objects"},400)
    encoded = json.dumps(project_data,ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_PROJECT_BYTES:
        return JSONResponse({"error":"project data exceeds the 2 MB limit"},413)
    db = await _db()
    try:
        await db.execute("BEGIN IMMEDIATE")
        demo = await (await db.execute(
            "SELECT id,current_version FROM agency_prospect_demos WHERE id=?", (demo_id,)
        )).fetchone()
        if not demo:
            return JSONResponse({"error":"demo not found"},404)
        version = int(demo["current_version"]) + 1
        version_id, stamp = _id(), _now()
        await db.execute(
            "INSERT INTO agency_prospect_demo_versions(id,demo_id,version,project_data_json,change_note,created_at) VALUES(?,?,?,?,?,?)",
            (version_id,demo_id,version,encoded,_clean(payload.get("change_note") or "Saved local demo revision",500),stamp)
        )
        await db.execute(
            "UPDATE agency_prospect_demos SET current_version=?,updated_at=? WHERE id=?",
            (version,stamp,demo_id)
        )
        await db.commit()
        return {"success":True,"version":{"id":version_id,"version":version},
                "note":"Saved a private local revision. Nothing was published."}
    finally:
        await db.close()
