"""Private, verifiable local backups for Sellbird and the agency workspace.

Archives contain configuration (including .env), SQLite state, client assets,
prompts and skills. They are sensitive: files are created owner-readable only.
Dashboard/agent tokens and transient logs are deliberately excluded and will
be regenerated after a restore.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

FORMAT_VERSION = 1
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
ROOT_FILES = {
    ".env", ".env.example", "sellbird.yaml", "sellbird.local.yaml",
    "harvey.yaml", "harvey.local.yaml",
}
ROOT_DIRS = {"data", "prompts", "skills"}
EXCLUDED_DATA_NAMES = {
    "dashboard-token", "agent-token", "sellbird.pid", "sellbird.log",
}


class BackupError(ValueError):
    """A backup is invalid, unsafe, or could not be restored."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_archive_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise BackupError("backup contains an invalid path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BackupError("backup contains an unsafe path")
    if not (path.parts[0] in ROOT_FILES or path.parts[0] in ROOT_DIRS):
        raise BackupError("backup contains a path outside Sellbird's data folders")
    if len(path.parts) == 1 and path.parts[0] not in ROOT_FILES:
        raise BackupError("backup contains an invalid top-level file")
    return path


def _source_files(root: Path):
    for name in sorted(ROOT_FILES):
        path = root / name
        if path.is_file() and not path.is_symlink():
            yield path, name
    for dirname in sorted(ROOT_DIRS):
        base = root / dirname
        if not base.is_dir() or base.is_symlink():
            continue
        for current, dirs, files in os.walk(base, followlinks=False):
            current_path = Path(current)
            dirs[:] = sorted(
                name for name in dirs
                if not (current_path / name).is_symlink()
                and not (dirname == "data" and name == "backups")
            )
            for name in sorted(files):
                path = current_path / name
                if path.is_symlink() or not path.is_file():
                    continue
                if dirname == "data" and (
                    name in EXCLUDED_DATA_NAMES or name.endswith((".log", ".pid"))
                ):
                    continue
                yield path, path.relative_to(root).as_posix()


def _sqlite_snapshot(source: Path, destination: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(destination, timeout=30)
    try:
        src.backup(dst)
        dst.commit()
    except sqlite3.Error as exc:
        raise BackupError(f"could not snapshot SQLite database: {exc}") from exc
    finally:
        dst.close()
        src.close()



def _read_manifest(archive: zipfile.ZipFile) -> dict:
    """Read a bounded manifest from an untrusted ZIP archive."""
    try:
        info = archive.getinfo("manifest.json")
    except KeyError as exc:
        raise BackupError("backup has no manifest") from exc
    if info.file_size > MAX_MANIFEST_BYTES:
        raise BackupError("backup manifest exceeds the allowed size limit")
    with archive.open(info, "r") as source:
        raw = source.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise BackupError("backup manifest exceeds the allowed size limit")
    try:
        manifest = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BackupError(f"backup manifest is invalid: {exc}") from exc
    if not isinstance(manifest, dict):
        raise BackupError("backup manifest must be a JSON object")
    return manifest


def create_backup(root: str | Path, output: str | Path | None = None) -> dict:
    """Create an atomic ZIP backup and return its path, file count and size."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise BackupError("Sellbird home folder does not exist")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if output is None:
        output = root / "data" / "backups" / f"sellbird-{stamp}.zip"
    output = Path(output).expanduser()
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    else:
        output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.parent.is_symlink():
        raise BackupError("backup destination cannot be a symbolic link")
    temporary = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    records = []
    total = 0
    try:
        with tempfile.TemporaryDirectory(prefix="sellbird-backup-") as scratch:
            scratch_path = Path(scratch)
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for source, relative in _source_files(root):
                    archive_source = source
                    if relative == "data/sellbird.db":
                        archive_source = scratch_path / "sellbird.db"
                        _sqlite_snapshot(source, archive_source)
                    size = archive_source.stat().st_size
                    if size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
                        raise BackupError("backup exceeds the allowed size limit")
                    digest = _sha256(archive_source)
                    archive.write(archive_source, relative)
                    records.append({"path": relative, "size": size, "sha256": digest})
                    total += size
                manifest = {
                    "format": "sellbird-backup",
                    "version": FORMAT_VERSION,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "files": records,
                }
                manifest_bytes = json.dumps(
                    manifest, ensure_ascii=False, sort_keys=True, indent=2
                ).encode("utf-8")
                if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                    raise BackupError("backup manifest exceeds the allowed size limit")
                archive.writestr("manifest.json", manifest_bytes)
        os.replace(temporary, output)
        try:
            os.chmod(output, 0o600)
        except OSError:
            pass
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {"path": str(output), "files": len(records), "bytes": total}


def verify_backup(archive_path: str | Path) -> dict:
    """Validate archive paths, format, sizes and every file checksum."""
    archive_path = Path(archive_path).expanduser()
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or "manifest.json" not in names:
                raise BackupError("backup has duplicate entries or no manifest")
            manifest = _read_manifest(archive)
            if (
                manifest.get("format") != "sellbird-backup"
                or manifest.get("version") != FORMAT_VERSION
                or not isinstance(manifest.get("files"), list)
            ):
                raise BackupError("unsupported or invalid backup format")
            expected = {}
            total = 0
            for item in manifest["files"]:
                if not isinstance(item, dict):
                    raise BackupError("backup manifest contains an invalid file entry")
                path = _safe_archive_path(item.get("path"))
                size = item.get("size")
                digest = item.get("sha256")
                if (
                    not isinstance(size, int) or isinstance(size, bool)
                    or size < 0 or size > MAX_FILE_BYTES
                    or not isinstance(digest, str) or len(digest) != 64
                    or any(ch not in "0123456789abcdef" for ch in digest)
                ):
                    raise BackupError("backup manifest contains invalid file metadata")
                total += size
                if total > MAX_TOTAL_BYTES:
                    raise BackupError("backup exceeds the allowed total size")
                if path.as_posix() in expected:
                    raise BackupError("backup manifest contains duplicate paths")
                expected[path.as_posix()] = (size, digest)
            if set(names) != set(expected) | {"manifest.json"}:
                raise BackupError("backup entries do not match the manifest")
            for info in archive.infolist():
                if info.filename == "manifest.json":
                    continue
                mode = info.external_attr >> 16
                kind = stat.S_IFMT(mode)
                if info.is_dir() or stat.S_ISLNK(mode) or kind not in (0, stat.S_IFREG):
                    raise BackupError("backup contains a non-regular file")
                size, digest = expected[info.filename]
                if info.file_size != size:
                    raise BackupError("backup file size does not match its manifest")
                actual = hashlib.sha256()
                with archive.open(info, "r") as source:
                    for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
                        actual.update(chunk)
                if actual.hexdigest() != digest:
                    raise BackupError(f"backup checksum failed: {info.filename}")
            return {
                "valid": True,
                "created_at": manifest.get("created_at", ""),
                "files": len(expected),
                "bytes": total,
            }
    except BackupError:
        raise
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError, KeyError, TypeError, AttributeError) as exc:
        raise BackupError(f"could not verify backup: {exc}") from exc


def _target_path(root: Path, relative: str) -> Path:
    parts = _safe_archive_path(relative).parts
    target = root.joinpath(*parts)
    current = root
    for part in parts[:-1]:
        current = current / part
        if current.exists() and current.is_symlink():
            raise BackupError("restore destination contains a symbolic-link directory")
    if target.exists() and target.is_symlink():
        raise BackupError("restore destination contains a symbolic-link file")
    if not target.resolve(strict=False).is_relative_to(root):
        raise BackupError("restore destination escapes the Sellbird home folder")
    return target


def restore_backup(root: str | Path, archive_path: str | Path) -> dict:
    """Restore verified files, first creating a safety backup of current state.

    Existing files not present in the archive are left untouched. Tokens and
    transient logs are not restored. A safety backup is retained if a write
    fails partway through.
    """
    root = Path(root).expanduser().resolve()
    archive_path = Path(archive_path).expanduser().resolve()
    report = verify_backup(archive_path)
    if not root.is_dir():
        raise BackupError("Sellbird home folder does not exist")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safety_path = root / "data" / "backups" / f"pre-restore-{stamp}.zip"
    safety = create_backup(root, safety_path) if any(_source_files(root)) else None

    with tempfile.TemporaryDirectory(prefix="sellbird-restore-") as scratch:
        staging = Path(scratch)
        with zipfile.ZipFile(archive_path, "r") as archive:
            manifest = _read_manifest(archive)
            for item in manifest["files"]:
                relative = item["path"]
                target = _target_path(root, relative)
                staged = staging.joinpath(*_safe_archive_path(relative).parts)
                staged.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                written = 0
                with archive.open(relative, "r") as source, staged.open("wb") as destination:
                    for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
                        destination.write(chunk)
                        digest.update(chunk)
                        written += len(chunk)
                if written != item["size"] or digest.hexdigest() != item["sha256"]:
                    raise BackupError(f"backup changed during restore: {relative}")

        for item in manifest["files"]:
            relative = item["path"]
            target = _target_path(root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            staged = staging.joinpath(*_safe_archive_path(relative).parts)
            temporary = target.with_name(f".{target.name}.{os.getpid()}.restore")
            try:
                with staged.open("rb") as source, temporary.open("xb") as destination:
                    shutil.copyfileobj(source, destination, length=CHUNK_SIZE)
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)

    return {
        "restored": report["files"],
        "bytes": report["bytes"],
        "safety_backup": safety["path"] if safety else "",
    }
