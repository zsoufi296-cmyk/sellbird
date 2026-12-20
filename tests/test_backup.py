import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from sellbird import backup


def _home(path: Path, *, env: str, value: str):
    path.mkdir(parents=True, exist_ok=True)
    (path / ".env").write_text(env)
    (path / "sellbird.yaml").write_text(value)
    (path / "prompts").mkdir(exist_ok=True)
    (path / "prompts" / "agency.md").write_text("private prompt")
    (path / "skills").mkdir(exist_ok=True)
    (path / "skills" / "workflow.md").write_text("workflow")
    (path / "data").mkdir(exist_ok=True)
    db = sqlite3.connect(path / "data" / "sellbird.db")
    db.execute("CREATE TABLE IF NOT EXISTS sample (value TEXT)")
    db.execute("INSERT INTO sample(value) VALUES (?)", (value,))
    db.commit()
    db.close()
    return path


def test_backup_create_verify_and_exclude_auth_tokens(tmp_path):
    home = _home(tmp_path / "home", env="API_KEY=secret", value="agency: true")
    (home / "data" / "dashboard-token").write_text("user-token")
    (home / "data" / "agent-token").write_text("agent-token")
    result = backup.create_backup(home)
    archive_path = Path(result["path"])

    assert archive_path.is_file()
    assert result["files"] >= 4
    verified = backup.verify_backup(archive_path)
    assert verified["valid"] is True
    assert verified["files"] == result["files"]
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        assert ".env" in names
        assert "data/sellbird.db" in names
        assert "data/dashboard-token" not in names
        assert "data/agent-token" not in names
        manifest = json.loads(archive.read("manifest.json"))
        assert all(item["sha256"] for item in manifest["files"])


def test_backup_uses_sqlite_snapshot_and_restores_state(tmp_path):
    source = _home(tmp_path / "source", env="A=1", value="source-state")
    archive = backup.create_backup(source)["path"]
    target = _home(tmp_path / "target", env="A=old", value="old-state")
    (target / "data" / "dashboard-token").write_text("keep-this-token")

    result = backup.restore_backup(target, archive)

    assert result["restored"] >= 4
    assert Path(result["safety_backup"]).is_file()
    assert (target / ".env").read_text() == "A=1"
    assert (target / "prompts" / "agency.md").read_text() == "private prompt"
    assert (target / "data" / "dashboard-token").read_text() == "keep-this-token"
    db = sqlite3.connect(target / "data" / "sellbird.db")
    assert db.execute("SELECT value FROM sample").fetchone()[0] == "source-state"
    db.close()



def test_verify_rejects_oversized_manifest(tmp_path):
    archive = tmp_path / "oversized-manifest.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        output.writestr("manifest.json", " " * (backup.MAX_MANIFEST_BYTES + 1))

    with pytest.raises(backup.BackupError, match="manifest exceeds"):
        backup.verify_backup(archive)


def test_verify_rejects_path_traversal(tmp_path):
    archive = tmp_path / "malicious.zip"
    manifest = {
        "format": "sellbird-backup",
        "version": backup.FORMAT_VERSION,
        "files": [{"path": "../outside.txt", "size": 1, "sha256": "0" * 64}],
    }
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("../outside.txt", "x")
        output.writestr("manifest.json", json.dumps(manifest))

    with pytest.raises(backup.BackupError, match="unsafe path"):
        backup.verify_backup(archive)


def test_verify_rejects_corrupt_file_checksum(tmp_path):
    home = _home(tmp_path / "home", env="A=1", value="state")
    archive = Path(backup.create_backup(home)["path"])
    with zipfile.ZipFile(archive, "a") as output:
        output.writestr("extra.txt", "not in manifest")
    with pytest.raises(backup.BackupError, match="do not match"):
        backup.verify_backup(archive)


def test_restore_refuses_symlink_destination(tmp_path):
    source = _home(tmp_path / "source", env="A=1", value="state")
    archive = backup.create_backup(source)["path"]
    target = tmp_path / "target"
    target.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (target / "data").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable on this runner")

    with pytest.raises(backup.BackupError, match="symbolic-link"):
        backup.restore_backup(target, archive)
    assert not (outside / "sellbird.db").exists()
