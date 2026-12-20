"""Client-scoped local asset library with strict file validation."""
import hashlib
import os
import uuid
from pathlib import Path

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from sellbird.paths import PROJECT_ROOT

DB = PROJECT_ROOT / "data" / "sellbird.db"
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
router = APIRouter(prefix="/api/agency", tags=["agency-assets"])

ALLOWED = {
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".webp": ("image/webp", b"RIFF"),
    ".pdf": ("application/pdf", b"%PDF-"),
}


def _id():
    return uuid.uuid4().hex


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _clean(value, limit=180):
    return str(value or "").strip()[:limit]


async def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(DB, timeout=15)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS agency_assets (
      id TEXT PRIMARY KEY,
      client_id TEXT NOT NULL REFERENCES agency_clients(id) ON DELETE CASCADE,
      project_id TEXT REFERENCES agency_projects(id) ON DELETE SET NULL,
      original_name TEXT NOT NULL,
      stored_name TEXT NOT NULL UNIQUE,
      media_type TEXT NOT NULL,
      size_bytes INTEGER NOT NULL,
      sha256 TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_agency_assets_client
      ON agency_assets(client_id, created_at DESC);
    """)
    return db


def _asset_root():
    return DB.parent / "agency-assets"


def _sniff(extension, content):
    config = ALLOWED.get(extension)
    if not config:
        return None
    media_type, signature = config
    if extension == ".webp":
        if len(content) < 12 or content[:4] != b"RIFF" or content[8:12] != b"WEBP":
            return None
    elif not content.startswith(signature):
        return None
    return media_type


@router.get("/assets")
async def list_assets(client_id: str, project_id: str = ""):
    db = await _db()
    try:
        query = "SELECT id,client_id,project_id,original_name,media_type,size_bytes,sha256,created_at FROM agency_assets WHERE client_id=?"
        params = [client_id]
        if project_id:
            query += " AND project_id=?"
            params.append(project_id)
        query += " ORDER BY created_at DESC"
        rows = await (await db.execute(query, tuple(params))).fetchall()
        return {"items": [dict(row) for row in rows]}
    finally:
        await db.close()


@router.post("/assets")
async def upload_asset(request: Request):
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES + 128 * 1024:
                return JSONResponse({"success": False, "message": "Upload exceeds the 8 MB limit."}, 413)
        except ValueError:
            return JSONResponse({"success": False, "message": "Invalid content length."}, 400)
    try:
        form = await request.form()
    except Exception:
        return JSONResponse({"success": False, "message": "Send a multipart form with client_id and file."}, 400)
    client_id = _clean(form.get("client_id"), 64)
    project_id = _clean(form.get("project_id"), 64)
    run_id = _clean(form.get("run_id"), 64)
    upload = form.get("file")
    if not client_id or upload is None or not hasattr(upload, "read"):
        return JSONResponse({"success": False, "message": "client_id and a file are required."}, 400)

    if getattr(upload, "size", None) is not None and upload.size > MAX_UPLOAD_BYTES:
        await upload.close()
        return JSONResponse({"success": False, "message": "Upload exceeds the 8 MB limit."}, 413)
    original_name = Path(_clean(getattr(upload, "filename", ""), 180)).name
    extension = Path(original_name).suffix.lower()
    content = await upload.read(MAX_UPLOAD_BYTES + 1)
    await upload.close()
    if not content:
        return JSONResponse({"success": False, "message": "The uploaded file is empty."}, 400)
    if len(content) > MAX_UPLOAD_BYTES:
        return JSONResponse({"success": False, "message": "Upload exceeds the 8 MB limit."}, 413)
    media_type = _sniff(extension, content)
    if not media_type:
        return JSONResponse({"success": False, "message": "Only valid PNG, JPEG, WEBP and PDF files are accepted."}, 415)

    db = await _db()
    try:
        client = await (await db.execute(
            "SELECT id FROM agency_clients WHERE id=?", (client_id,)
        )).fetchone()
        if not client:
            return JSONResponse({"success": False, "message": "Client not found."}, 404)
        if run_id:
            from sellbird.agency_advanced import get_work_run_context
            try:
                run_context = await get_work_run_context(
                    run_id, client_id=client_id, project_id=project_id or "",
                    run_types={"research","website","automation","delivery","other"},
                )
            except LookupError as exc:
                return JSONResponse({"success":False,"message":str(exc)},404)
            except ValueError as exc:
                return JSONResponse({"success":False,"message":str(exc)},400)
            if not project_id:
                project_id = run_context["project_id"]
        if project_id:
            project = await (await db.execute(
                "SELECT id,client_id FROM agency_projects WHERE id=?", (project_id,)
            )).fetchone()
            if not project:
                return JSONResponse({"success": False, "message": "Project not found."}, 404)
            if project["client_id"] != client_id:
                return JSONResponse({"success": False, "message": "Project does not belong to this client."}, 400)

        asset_id = _id()
        stored_name = asset_id + extension
        folder = _asset_root() / client_id
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / stored_name
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        descriptor = os.open(destination, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

        await db.execute(
            """INSERT INTO agency_assets
            (id,client_id,project_id,original_name,stored_name,media_type,size_bytes,sha256,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (asset_id, client_id, project_id or None, original_name or ("asset" + extension),
             stored_name, media_type, len(content), hashlib.sha256(content).hexdigest(), _now())
        )
        await db.commit()
        artifact_id = ""
        if run_id:
            from sellbird.agency_advanced import append_run_artifact
            try:
                artifact_id = await append_run_artifact(
                    run_id, "attachment", artifact_key=f"asset-{asset_id}",
                    record_id=asset_id,
                    content={"asset_id":asset_id,"original_name":original_name,
                             "media_type":media_type,"size_bytes":len(content),
                             "sha256":hashlib.sha256(content).hexdigest()},
                    client_id=client_id,project_id=project_id,
                    run_types={"research","website","automation","delivery","other"},
                )
            except (LookupError,ValueError) as exc:
                await db.execute("DELETE FROM agency_assets WHERE id=?", (asset_id,))
                await db.commit()
                destination.unlink(missing_ok=True)
                return JSONResponse({"success":False,"message":str(exc)},409)
        return {
            "success": True,
            "asset": {
                "id": asset_id, "client_id": client_id, "project_id": project_id or None,
                "original_name": original_name or ("asset" + extension),
                "media_type": media_type, "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "run_id":run_id or None,"artifact_id":artifact_id or None,
            },
            "message": "Stored locally in this client's asset library. Nothing was shared externally."
        }
    except BaseException:
        # Roll back both metadata and bytes if a run link or metadata write fails.
        try:
            if "asset_id" in locals():
                await db.execute("DELETE FROM agency_assets WHERE id=?", (asset_id,))
                await db.commit()
        except Exception:
            pass
        try:
            if "destination" in locals():
                destination.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        await db.close()


@router.get("/assets/{asset_id}/download")
async def download_asset(asset_id: str):
    db = await _db()
    try:
        row = await (await db.execute(
            "SELECT * FROM agency_assets WHERE id=?", (asset_id,)
        )).fetchone()
        if not row:
            return JSONResponse({"success": False, "message": "Asset not found."}, 404)
        path = _asset_root() / row["client_id"] / row["stored_name"]
        if not path.is_file() or path.is_symlink():
            return JSONResponse({"success": False, "message": "Stored asset is unavailable."}, 404)
        return FileResponse(
            path, media_type=row["media_type"],
            filename=row["original_name"], content_disposition_type="attachment"
        )
    finally:
        await db.close()
