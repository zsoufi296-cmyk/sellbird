# Client-Scoped Work Runs

Status: implementation on `work/client-run-acquisition-link`; full CI validation is still pending.

This document describes the run-isolation foundation added after the agency CRM baseline. It is not a production-readiness certification.

## Identity model

A work run has its own immutable `run_id` and records all of these identities:

- `client_id`: the agency client workspace.
- `subject_company_id`: the exact company record owned by that client.
- `project_id`: the client's delivery project.
- `client_service_id`: the service assignment for this client and project.
- `service_id`: the actual catalogue service, stored explicitly rather than inferred later.
- `run_type`: research, website, automation, delivery, or other.

The database checks that the company belongs to the client, the project belongs to the client, and the assigned service belongs to that same client and project. The run's identity fields are immutable after creation.

A client may have multiple projects, catalogue service assignments, and independent runs. Repeating the same search creates a new run rather than overwriting the earlier result.

## Output ownership

`agency_run_artifacts` records the exact run, client, project, service assignment, and catalogue service for each output. It supports research briefs and reports, website audits, prospect demo sites, qualification decisions, personalization drafts, proposals, invoices, contracts, messages, attachments, automation outputs, and other run-specific results.

Where an output references an existing record, its owner and project are checked before the link is created. Service-specific proposals and invoices must have line items that all match the work run's catalogue service. A contract may be attached only through a proposal for that same client, project, and service.

Output records are immutable once stored. New demo revisions and research versions are appended as new artifact records. Closed runs cannot receive new research or delivery outputs; a completed run may receive only an append-only message draft.

## Evidence and costs

New company observations, website audits, research briefs, qualification decisions, personalization drafts, and prospect demo sites can carry a `run_id`. Run-aware list endpoints filter on that ID. Existing company-wide records remain readable with an empty run ID; the migration does not guess which historical run they belonged to.

Client work-run costs are stored separately from the global discovery ledger. The API rejects an event that tries to claim both a global discovery run and a client work run. Cost totals remain grouped by currency.

## Message approval boundary

A message draft belongs to one completed run and names one saved prospect contact. Queueing checks that:

- The prospect belongs to the exact client company.
- The email address equals the prospect's stored address.
- The prospect email is marked verified.
- The subject and body match the saved message artifact.
- The message is attached to the exact run, service and project.

Queueing places the item in the internal outbox as `pending_review`; it does not send it. A human must approve it. The sender revalidates ownership and content before sending. Messages are text-only through the current provider interface; attachments are rejected rather than silently dropped. A second message to a contact is blocked while a prior message is pending, approved, sending, sent, or in an uncertain-send state.

External sending remains subject to the existing email channel configuration and safety gates. No email provider was connected or enabled by this work.

## Database migration

The changes use additive columns for run lineage. The earlier artifact table's SQLite `CHECK` constraint is rebuilt when needed, preserving existing records. If an interrupted table swap left a staging table, the migration attempts to restore staged rows and fails closed on conflicting records.

The outbox receives client, project, service, run, and message-artifact identifiers, plus database uniqueness guards against duplicate client-contact sends. Existing non-agency Sellbird outbox items keep their existing path.

## Main API paths

- `POST /api/agency/client-services` — assign a catalogue service to a client project.
- `POST /api/agency/work-runs` — create a distinct work run.
- `GET /api/agency/work-runs?client_id=...` — list only that client's runs.
- `POST /api/agency/leads/{company_id}/observations` — record evidence with a run ID.
- `POST /api/agency/leads/{company_id}/scan?run_id=...` — run the bounded public website audit for that run.
- `POST /api/agency/leads/{company_id}/research?run_id=...` — build a brief only from evidence associated with that run.
- `POST /api/agency/leads/{company_id}/evaluate?run_id=...` — store a run-specific qualification decision.
- `POST /api/agency/leads/{company_id}/personalize?run_id=...` — generate run-specific editable drafts.
- `POST /api/agency/work-runs/{run_id}/messages/{artifact_id}/queue` — queue an eligible message for human approval only.
- `GET /api/agency/work-runs/{run_id}/costs` — view that run's costs by currency.

All endpoints remain behind the authenticated local dashboard API.

## Explicitly not included

This layer is not a client login portal, hosted multi-tenant service, deployment/hosting adapter, external calendar booking, payment processor, or autonomous outreach system. Website publication, payment collection, and external actions still require separate integrations and explicit operator approval.

## Validation status

Regression tests were added for two-client isolation, two independent runs for one client, evidence/report/audit/decision/personalization boundaries, service-specific commercial outputs, cost attribution, duplicate/uncertain email attempts, direct SQLite ownership guards, and legacy schema recovery.

The repository's Actions test workflow has not yet produced a run for this PR. Keep the PR unmerged until the full CI matrix has run and passed; do not interpret a missing run as a pass.
