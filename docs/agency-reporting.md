# Agency operational overview

## What it reports
- Counts of agency clients, delivery projects, tasks, website drafts, proposals, invoices and uploaded assets.
- Counts grouped by lifecycle/status for clients, projects, tasks, milestones, websites, proposals, invoices and internal appointments.
- Overdue unfinished tasks based on their ISO due dates and the server's local calendar date.
- Approved (outstanding) and manually marked paid invoice totals grouped by currency.

## API
- GET /api/agency/reports/overview

The endpoint is read-only, uses the authenticated local dashboard database, and gracefully returns empty groups when optional agency tables have not been created yet. It does not query external systems or combine amounts across currencies.
