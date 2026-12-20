# Client work runs and artifact isolation

## Purpose

A work run is one separately identifiable operation for one agency client, one
delivery project and one service assignment. A client can have multiple projects,
multiple services per project and any number of runs. A run is never reused for a
later search or deliverable.

## Data model

- `agency_client_services` assigns a catalogue service to one client and project.
- `agency_work_runs` records each independent operation with a unique run ID,
  type, title, query, input, lifecycle status and timestamps.
- `agency_run_artifacts` attaches reports, websites, proposals, invoices,
  contracts, messages and attachments to the exact client, project, service
  assignment and run.
- Composite foreign keys and database constraints prevent a run from pointing
  to a project or service assignment belonging to a different client.
- Linked records (for example an invoice row or website row) can be assigned to
  only one work run. A repeated attempt to link the same record to a second run
  is rejected, including when two requests race.

## API workflow

1. Create a client and delivery project.
2. Create or activate a service in the catalogue.
3. Assign that service to the client's project using
   `POST /api/agency/client-services`.
4. Create a new independent operation using `POST /api/agency/work-runs`.
   The API verifies the client, project and service assignment together.
5. Add the output using `POST /api/agency/work-runs/{run_id}/artifacts`, or
   use the run-aware acquisition and delivery endpoints listed below.
6. Retrieve only that run's outputs with
   `GET /api/agency/work-runs/{run_id}/artifacts`.

The work-run dashboard provides client/project-specific selectors and run
actions. Each document form loads operations for its own selected client and
project; server-side ownership validation remains authoritative.

## Run-aware operations

The optional `run_id` query/body/form field is supported by:

- Company research brief, lead evaluation and personalization draft creation.
- Bounded public website scan.
- Local website draft creation and local Ollama website generation.
- Proposal, invoice and contract drafts.
- Client asset upload.

When supplied, the route validates the run's owning client and project and the
permitted run type before the underlying operation. The generated output is
then attached to that run. The APIs remain backward-compatible when `run_id`
is omitted; such records remain ordinary client/project records until linked.

The research brief and lead evaluation are local syntheses of evidence already
recorded in Sellbird. They do not represent a fresh web search. The website scan
is an operator-triggered, bounded public-site scan. The optional website copy
generator calls only a model served by local Ollama.

## Messaging and files

Message drafts are stored as run artifacts. Before a client-context email can
enter the sender path, the outbox gate checks the exact client, project, service,
run, message artifact, recipient contact, address, subject and body, as well as
human approval. An attachment must belong to the same run.

The current mail-provider interface is plain-text only. Therefore any
run-associated message that includes attachments is deliberately blocked from
sending; Sellbird will not silently drop files. No email, WhatsApp or social
message is sent by creating a work run or saving a message draft.

Client assets remain in the local client-scoped asset store. Supported uploads
are signature-checked PNG, JPEG, WEBP and PDF files up to 8 MiB. Uploading with
a run ID creates a same-run attachment artifact. An invalid or failed run link
causes the file and its metadata to be removed.

## Lifecycle and external actions

- Each operation starts as `created`; it can move to `running`, then to a
  terminal state.
- Research runs cannot be completed without a research-report artifact.
- Website runs cannot be completed without a website artifact.
- Automation runs cannot be completed without an automation artifact.
- Closed runs cannot accept additional artifacts.
- Website artifacts are drafts; no domain or hosting is connected and nothing
  is published.
- Proposals, invoices and contracts are internal drafts. Creating or approving
  them does not send them or collect money.
- Appointments remain local plans and do not create external calendar events.

## Validation

Fictional-data integration tests cover:
- Two separate clients and multiple runs for the same client.
- Research, evaluation, personalization and audit outputs attached to only the
  selected run.
- Wrong-client run IDs rejected at the API boundary.
- Proposal, contract, invoice, website and uploaded-file links verified against
  the selected client/project/run.
- Same-run message and attachment checks, with external sending held for files
  because the configured provider cannot send attachments.

These tests must pass in the repository's current CI matrix before this feature
is merged. CI success is not a substitute for browser QA, a security review of
a deployed environment, provider-specific acceptance testing or a production
deployment.
