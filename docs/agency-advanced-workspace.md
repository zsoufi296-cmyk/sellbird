# Advanced agency workspace

This stage adds internal delivery and commercial records to the existing client,
project, task and website workspace.

## Milestones
- Project-linked milestones with due dates and pending / in-progress / blocked / done states.
- Internal tracking only; no client notifications.

## Service catalogue
- Reusable services with category, description, ISO-style three-letter currency, integer minor-unit price and one-time/monthly/yearly billing. Fractional or out-of-range minor-unit prices are rejected.
- Services can be deactivated without deleting their history.

## Proposals
- Draft quotations linked to an agency client and optionally a project.
- Line items support quantity, integer minor-unit prices and server-calculated totals using decimal arithmetic.
- A linked project must belong to the same client; referenced services must exist and use the proposal currency. Invalid quantities, fractional minor-unit prices, non-ASCII currency codes and excessive totals are rejected.
- Draft / approved / rejected / expired are internal workflow states. Approval does not send the proposal.

## Client onboarding
- Per-client checklist items with todo / in-progress / blocked / done states.
- Completion timestamps are recorded locally.

## API
- GET/POST /api/agency/milestones; PATCH /api/agency/milestones/{id}
- GET/POST /api/agency/services; PATCH /api/agency/services/{id}
- GET/POST /api/agency/proposals; PATCH /api/agency/proposals/{id}
- GET/POST /api/agency/onboarding; PATCH /api/agency/onboarding/{id}
- GET/POST /api/agency/invoices; PATCH /api/agency/invoices/{id}
- GET /api/agency/finance/summary
- GET/POST /api/agency/appointments; PATCH /api/agency/appointments/{id}

All routes use the dashboard's existing authentication middleware. They store data in
the existing SQLite database and do not send messages, publish websites, collect
payments, or book appointments. The client work-run model and exact artifact
linking are documented in `docs/agency-work-runs.md`. Run-aware proposal,
invoice and contract drafts are attached to the selected operation. The
additional integration tests are authored and must pass the current PR's CI
matrix before this integration can be merged.

## Dashboard screens

The Projects workspace now includes screens for:
- Creating, listing and updating milestones.
- Creating and activating/deactivating catalogue services.
- Creating multi-line proposal drafts and updating internal status.
- Creating and updating client onboarding checklist items.
- Creating multi-line invoice drafts and viewing currency-separated finance totals.
- Planning internal client appointments with overlap checks.

The dashboard currently uses USD for service, proposal and invoice entry forms. The API stores integer minor currency units; proposal and invoice forms support multiple line items. Printable proposal/invoice views can be saved as PDF through the browser print dialog. Formal PDF generation, client-facing approval, payment processing, AI-generated proposal content, and customer notifications are not implemented. Internal invoice drafts and currency-separated finance summaries are documented in `docs/agency-finance-workspace.md`.

## Validation

A dedicated API test module covers creation, listing and status updates for milestones, services, proposals and onboarding, plus invalid-reference, cross-client project ownership and invalid money-input cases. Tests are authored but require a CI or local run before they can be considered passing.
