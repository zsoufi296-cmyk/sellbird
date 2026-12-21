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
                rf"""\b{attribute}="\s*([A-Za-z_$][\w$]*)\s*\(""",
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


def test_invoice_and_contract_forms_require_a_project_owned_by_selected_client():
    html = (ROOT / "sellbird" / "web" / "index.html").read_text(encoding="utf-8")
    javascript = (ROOT / "sellbird" / "web" / "app.js").read_text(encoding="utf-8")

    for form in ("invoice", "contract"):
        client_select = re.search(
            rf'<select class="form-input" id="{form}-client"([^>]*)>', html
        )
        project_select = re.search(
            rf'<select class="form-input" id="{form}-project"([^>]*)>', html
        )
        assert client_select and "required" in client_select.group(1)
        assert project_select and "required" in project_select.group(1)
        assert re.search(rf'onchange="refreshAgency{form.title()}ProjectOptions\(\)(?:;|")', client_select.group(1))

    assert "p.client_id===clientId" in javascript
    assert "const project_id=document.getElementById('invoice-project').value;" in javascript
    assert "const project_id=document.getElementById('contract-project').value;" in javascript
    assert "if(!client_id||!project_id" in javascript


def test_discovery_import_can_be_scoped_to_an_open_client_operation():
    html = (ROOT / "sellbird" / "web" / "index.html").read_text(encoding="utf-8")
    javascript = (ROOT / "sellbird" / "web" / "app.js").read_text(encoding="utf-8")

    assert 'id="agency-acq-work-run"' in html
    assert "work_run_id: document.getElementById('agency-acq-work-run')?.value || ''" in javascript
    assert "function discoverBody()" in javascript
    assert "runs.items.filter(run=>['created','running'].includes(run.status))" in javascript
    assert "fillSelect('agency-acq-work-run'" in javascript
