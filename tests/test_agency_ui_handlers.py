"""Agency workspace browser controls must resolve to implemented handlers."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_inline_dashboard_handlers_exist():
    html = (ROOT / "sellbird" / "web" / "index.html").read_text(encoding="utf-8")
    javascript = (ROOT / "sellbird" / "web" / "app.js").read_text(encoding="utf-8")
    handlers = set()
    for source in (html, javascript):
        for attribute in ("onclick", "onchange", "oninput", "onsubmit"):
            handlers.update(re.findall(
                rf"\\b{attribute}=[\\\"']\\s*([A-Za-z_$][\\w$]*)\\s*\\(",
                source,
                flags=re.IGNORECASE,
            ))
    functions = set(re.findall(
        r"(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(",
        javascript,
    ))
    missing = sorted(name for name in handlers if name not in functions and name != "if")
    assert not missing, f"Dashboard HTML references missing JavaScript handlers: {missing}"


def test_agency_client_and_project_screens_have_loaders():
    javascript = (ROOT / "sellbird" / "web" / "app.js").read_text(encoding="utf-8")
    for name in ("loadAgencyClients", "loadAgencyProjects", "loadCompanies", "showAgencyWebsiteVersions", "addAgencyClient",
                 "addAgencyProject", "addAgencyTask"):
        assert re.search(rf"(?:async\s+)?function\s+{name}\s*\(", javascript), name
