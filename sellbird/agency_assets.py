"""Client-scoped local asset library with strict file validation."""
import hashlib
import os
import re
import uuid
from pathlib import Path

import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from sellbird.paths import PROJECT_ROOT
from sellbird.agency_storage import resolve_database_path

DB = PROJECT_ROOT / "data" / "sellbird.db"
_DEFAULT_DB = DB


def _db_path():
    return resolve_database_path(DB, _DEFAULT_DB)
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


async def _db():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path, timeout=15)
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
    CREATE TRIGGER IF NOT EXISTS trg_agency_asset_project_insert
    BEFORE INSERT ON agency_assets
    WHEN NEW.project_id IS NOT NULL AND NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'asset project must belong to its client'); END;
    CREATE TRIGGER IF NOT EXISTS trg_agency_asset_project_update
    BEFORE UPDATE OF project_id,client_id ON agency_assets
    WHEN NEW.project_id IS NOT NULL AND NOT EXISTS(
      SELECT 1 FROM agency_projects p
      WHERE p.id=NEW.project_id AND p.client_id=NEW.client_id
    )
    BEGIN SELECT RAISE(ABORT,'asset project must belong to its client'); END;
    CREATE TRIGGER IF NOT EXISTS trg_agency_asset_project_required_insert
    BEFORE INSERT ON agency_assets
    WHEN NEW.project_id IS NULL
    BEGIN SELECT RAISE(ABORT,'asset must reference a project'); END;
    CREATE TRIGGER IF NOT EXISTS trg_agency_asset_project_required_update
    BEFORE UPDATE OF project_id ON agency_assets
    WHEN NEW.project_id IS NULL
    BEGIN SELECT RAISE(ABORT,'asset must reference a project'); END;
    """)
    return db


def _asset_root():
    return _db_path().parent / "agency-assets"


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
    try:
        client_id = _strict_id(client_id, "client_id", required=True)
        project_id = _strict_id(project_id, "project_id", required=True)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, 400)
    db = await _db()
    try:
        project = await (await db.execute(
            "SELECT id,client_id FROM agency_projects WHERE id=?", (project_id,)
        )).fetchone()
        if not project:
            return JSONResponse({"success": False, "message": "Project not found."}, 404)
        if project["client_id"] != client_id:
            return JSONResponse({"success": False, "message": "Project does not belong to this client."}, 400)
        rows = await (await db.execute(
            """SELECT id,client_id,project_id,original_name,media_type,size_bytes,sha256,created_at
               FROM agency_assets WHERE client_id=? AND project_id=? ORDER BY created_at DESC""",
            (client_id, project_id)
        )).fetchall()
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
    try:
        client_id = _strict_id(form.get("client_id"), "client_id", required=True)
        project_id = _strict_id(form.get("project_id"), "project_id", required=True)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, 400)
    upload = form.get("file")
    if not client_id or not project_id or upload is None or not hasattr(upload, "read"):
        return JSONResponse({"success": False, "message": "client_id, project_id and a file are required."}, 400)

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
        project = await (await db.execute(
            "SELECT id,client_id FROM agency_projects WHERE id=?", (project_id,)
        )).fetchone()
        if not project:
            return JSONResponse({"success": False, "message": "Project not found."}, 404)
        if project["client_id"] != client_id:
            return JSONResponse({"success": False, "message": "Project does not belong to this client."}, 400)

        asset_id = _id()
        stored_name = project_id + "/" + asset_id + extension
        folder = _asset_root() / client_id / project_id
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / (asset_id + extension)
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
            (asset_id, client_id, project_id, original_name or ("asset" + extension),
             stored_name, media_type, len(content), hashlib.sha256(content).hexdigest(), _now())
        )
        await db.commit()
        return {
            "success": True,
            "asset": {
                "id": asset_id, "client_id": client_id, "project_id": project_id,
                "original_name": original_name or ("asset" + extension),
                "media_type": media_type, "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            },
            "message": "Stored locally in this client's asset library. Nothing was shared externally."
        }
    except BaseException:
        # Do not leave an orphaned file if the metadata write fails.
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
        client_root = (_asset_root() / row["client_id"]).resolve()
        candidate = client_root / row["stored_name"]
        if candidate.is_symlink():
            return JSONResponse({"success": False, "message": "Stored asset is unavailable."}, 404)
        path = candidate.resolve()
        if not path.is_relative_to(client_root) or not path.is_file():
            return JSONResponse({"success": False, "message": "Stored asset is unavailable."}, 404)
        # Verify the stored bytes before returning a client document. This
        # detects disk corruption or an unexpected local modification rather
        # than silently serving content that no longer matches its metadata.
        content = path.read_bytes()
        if (
            len(content) != row["size_bytes"]
            or hashlib.sha256(content).hexdigest() != row["sha256"]
        ):
            return JSONResponse(
                {"success": False, "message": "Stored asset failed its integrity check."},
                409,
            )
        return FileResponse(
            path, media_type=row["media_type"],
            filename=row["original_name"], content_disposition_type="attachment"
        )
    finally:
        await db.close()
