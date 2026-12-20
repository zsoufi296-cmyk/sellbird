# AI Business System — launch and verification runbook

This is the repeatable first-run procedure for the agency workspace. It does not
connect a mailbox, send outreach, publish a website, deploy infrastructure or
spend money.

## 1. Requirements

- Python 3.11 or newer.
- Node.js 20 or newer and npm (to build the pinned GrapesJS/JSZip browser assets).
- Git.
- Ollama and the selected local model only if you want local AI website copy.
- A Claude or Codex CLI installation only if you want Sellbird's core agents to
  run. The agency workspace and free OSM discovery do not require paid search
  credentials.

## 2. Install from the repository root

```bash
python3 -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

npm install --prefix sellbird/web
npm run --prefix sellbird/web vendor:grapesjs
```

The Docker image builds the browser assets itself. Docker Compose bind-mounts the
checkout, so follow `docs/docker.md` and generate the assets in the checkout
before starting Compose.

## 3. Verify the installation before starting the app

```bash
node --check sellbird/web/app.js
python -m compileall -q sellbird
python -m pytest -q
```

The installed-wheel test and the scripted Codex CLI surface test are also
run by CI on Ubuntu and macOS after browser assets are built (the Codex CLI
test is intentionally skipped on Windows):

```bash
SELLBIRD_PACKAGE_TESTS=1 python -m pytest -q tests/test_packaging.py
SELLBIRD_CODEX_CLI_TESTS=1 python -m pytest -q tests/test_codex_cli_surface.py
```

Do not treat the application as verified unless these commands complete
successfully in the target environment. The GitHub Actions matrix must also be
green before merging the pull request. Read the latest run for the current
commit; a queued, cancelled, startup-failed or partially completed matrix is
not a passing result. Keep the pull request in draft until every required job
and the installed-wheel check have passed.

## 4. GitHub Actions troubleshooting

The `tests` workflow is stored at `.github/workflows/tests.yml` in the
repository root. It runs for pull requests, pushes to `main`, and can be
started manually from the Actions page with the branch selector set to the
active pull-request source branch. The development branch is tested through
its pull-request event to avoid running the same six-job matrix twice on every
commit.

If no run appears after a push or pull-request update:

1. Open **Actions → tests** and confirm the workflow is enabled.
2. Check **Settings → Actions → General** for repository workflow restrictions.
3. If GitHub shows an approval banner for a fork or first-time contributor,
   approve the workflow run from GitHub's UI.
4. Use **Run workflow** on the pull-request branch to make a manual diagnostic
   run. Do not treat an empty run list as a passing result.

Keep the pull request in draft until the full matrix and packaging checks pass.

## 5. Confirm the agency profile

The tracked `sellbird.yaml` contains the current agency service profile,
initial ICPs and selected launch cities. Before any real outreach:

- Replace the working sender identity with the legal business name, real sender
  name and a mailbox the business controls.
- Confirm the actual service scope, package prices and target titles.
- Add the real booking method only after a calendar has been configured.
- Set the correct postal address and opt-out wording required for the sender's
  jurisdictions.
- Keep `channels.email.enabled: false` until the mailbox, sender domain,
  verification, compliance and approval process are deliberately configured.
  Keep `require_approval: true`.

A blank sender email is intentional; it is not a usable sender identity.

## 6. First free discovery run

The default discovery provider is OpenStreetMap/Overpass. It needs no API key
and the dashboard, CLI, discovery engine and prospecting pipeline all default
to a USD 0.00 spend cap.

```bash
sellbird signals --confirm free
sellbird discover --estimate
sellbird discover
```

The initial profile searches selected launch cities for real-estate and
financial-advisory offices. OSM only covers mapped physical premises and is
not a complete business directory. A zero-cost result is not proof that a
market has no businesses.

## 7. Start the local workspace

```bash
sellbird dashboard
```

Open the private loopback link printed by the dashboard. Create a client and
delivery project before creating a client website. The visual editor starts
with blank pages rather than invented sample copy.

If you have already installed and authenticated a Claude or Codex CLI, you may
start the core agent loop in a second terminal with `sellbird run`. Keep the
tracked email channel disabled; the loop can perform free research and draft
work without outbound sending.

For local AI copy generation, install Ollama and pull the selected model:

```bash
ollama pull qwen2.5:3b
```

Ensure the Ollama service is running locally (start it with `ollama serve` if
it is not already running), then select `qwen2.5:3b` in the website generator.

Enter a verified business name, industry, description, services and at least
one verified public contact email or phone. Incomplete briefs and incomplete
model output are rejected. Review every generated statement before any future
publication. Website drafts and prospect concept demos remain private.

## 8. Isolated client operations

Before starting delivery work, create one agency client from the canonical company
record, create its project, add the relevant service to the service catalogue, and
assign that service to the selected client project. Use fictional/test company and
contact records when validating isolation; do not use one customer's real records
to test another customer's workspace.

In **Independent client work runs**, create a new operation for each separate
research question, website audit, website build or delivery task. Do not reuse a
previous run for a new search. Each operation has its own `run_id` and is bound
to one client, one project and one client-service assignment.

The normal local workflow is:

1. Create a separate Research run.
2. Start it, then use **Scan website** to save a bounded public-site audit to that
   run. The scanner stays within its existing public-only, same-origin and
   robots-aware limits.
3. Use **Build research brief** to create a versioned evidence brief from that
   run's observations and audit. Older company-level records remain unscoped;
   they are not silently assigned to a new run.
4. Use **Evaluate** and **Create drafts** to save a decision and editable,
   evidence-linked message drafts against that same run.
5. Link an existing website, proposal, invoice, contract or asset only when it
   belongs to the same client and project. The link endpoint rejects records
   owned by another client/project.
6. Complete the run only after its required output exists. A research run needs
   a research-report artifact before it can be completed.

The API accepts `work_run_id` on research, observation, website-audit,
evaluation and personalization endpoints. Live provider discovery (`POST /api/discover/run`) and external discovery
imports both accept `work_run_id`. A live provider run is linked only after
its collector run finishes; its discovered companies and a dedicated report
artifact are attached to that exact client operation. Imported records are
likewise linked to that operation, and `GET /api/agency/leads?work_run_id=<id>`
returns only results linked to that run. The discovery screen uses the optional
client-operation selector populated by the Independent client work runs panel.
A discovery run without a work-run ID remains a Global Leads operation and is
not silently assigned to a client. Closed or unknown work runs are rejected
before provider work begins. When `work_run_id` is omitted from the other
research endpoints, they use the legacy company-level workspace only; they do
not merge it with run-scoped records.

### Message approval and sending boundary

A personalized email starts as a saved draft. Queueing it requires a completed
run and a linked contact whose email is marked verified. For a manually written
draft, Sellbird resolves the recipient only within the current client's company;
the email must identify exactly one contact in that company. Queueing only
creates a **pending-review** outbox entry. You must separately approve that exact
outbox item before the native sender can consider it.

At send time, Sellbird rechecks the client, project, service assignment, run,
message artifact, recipient contact, email verification, subject and body.
A mismatch fails closed. Re-queueing the same message artifact is rejected.
The current provider interface is plain-text only; messages with attachments
are deliberately blocked rather than silently sent without their files.

This does not configure a mailbox, enable the email channel, bypass opt-outs,
or authorize autopilot. Before any real outreach, complete the sender identity,
mailbox, domain authentication, address verification and jurisdiction-specific
compliance checks in section 5. Keep approval required.

## 9. Local backup and restore

Create and verify a private local backup before important changes:

```bash
sellbird backup create
sellbird backup verify data/backups/<backup-file>.zip
```

The archive includes the local database (using SQLite's online backup API),
client assets, configuration, prompts and skills. It can include `.env` and
API credentials: keep the ZIP private and do not commit it or upload it to a
public service. Dashboard/agent tokens and transient logs are excluded.

To restore, stop the dashboard and heartbeat first, then use the exact archive
you reviewed:

```bash
sellbird backup verify /path/to/backup.zip
sellbird backup restore /path/to/backup.zip --yes
```

Restore verifies every file checksum and rejects unsafe archive paths. Before
overwriting anything, it creates a safety backup of the current home folder.
Files absent from the archive are left untouched. Restart the dashboard after
restore; access tokens are regenerated, so unlock links from before the restore
will no longer work. Keep a second copy of important backups on storage you
control; the local backup directory is not an off-device disaster-recovery copy.

## 10. What this runbook does not authorize

- Connecting to or reading a mailbox.
- Sending email, WhatsApp or social messages.
- Enabling autopilot.
- Booking real appointments or creating external calendar events.
- Publishing a client website, changing DNS or deploying hosting.
- Buying a paid search provider, model, domain or other service.

Those require separate operator decisions and credentials. No production
launch is complete until the tests, browser QA, compliance review and
deployment checks have all passed.
