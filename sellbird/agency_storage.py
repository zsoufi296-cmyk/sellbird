"""Workspace-aware paths for agency SQLite data."""

from pathlib import Path

from sellbird.workspace_home import current_home


def resolve_database_path(configured_path: Path, default_path: Path) -> Path:
    """Use a test/explicit DB override, otherwise the active workspace DB."""
    configured = Path(configured_path)
    if configured != Path(default_path):
        return configured
    return Path(current_home().db_path)
