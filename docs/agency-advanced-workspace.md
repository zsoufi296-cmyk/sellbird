# Advanced agency workspace

This stage adds internal delivery and commercial records to the existing client,
project, task and website workspace.

## Milestones
- Project-linked milestones with due dates and pending / in-progress / blocked / done states.
- Internal tracking only; no client notifications.

## Service catalogue
- Reusable services with category, description, currency, minor-unit price and one-time/monthly/yearly billing.
- Services can be deactivated without deleting their history.

## Proposals
- Draft quotations linked to an agency client and optionally a project.
- Line items support quantity, unit price, calculated totals and optional service references.
- Draft / approved / rejected / expired are internal workflow states. Approval does not send the proposal.

## Client onboarding
- Per-client checklist items with todo / in-progress / blocked / done states.
- Completion timestamps are recorded locally.

## API
- GET/POST /api/agency/milestones; PATCH /api/agency/milestones/{id}
- GET/POST /api/agency/services; PATCH /api/agency/services/{id}
- GET/POST /api/agency/proposals; PATCH /api/agency/proposals/{id}
- GET/POST /api/agency/onboarding; PATCH /api/agency/onboarding/{id}

All routes use the dashboard's existing authentication middleware. They store data in
the existing SQLite database and do not send messages, publish websites, collect
payments, or book appointments. UI screens and automated test coverage remain follow-up
work; these endpoints have not yet been runtime-tested in this environment.
