# Agency finance workspace

## Invoice drafts
- Create an internal invoice draft linked to an existing agency client and optionally a project and proposal.
- Supports multiple line items, decimal quantities, integer minor-unit prices, tax amount, currency, issue date, due date and notes.
- Totals are calculated server-side and stored in integer minor currency units.
- A project must belong to the selected client; an attached proposal must belong to the same client and use the same currency.
- Statuses are draft, approved, paid and void. Paid is a manually maintained bookkeeping label, not a payment processor result. Void invoices cannot be reopened; paid invoices cannot be changed back to an unpaid state.

## Finance summary
- Groups invoice counts and amounts by currency; it never adds USD, EUR or other currencies together.
- Shows draft, outstanding (approved), paid and void counts, plus approved and paid totals.

## API
- GET/POST /api/agency/invoices
- PATCH /api/agency/invoices/{id}
- GET /api/agency/finance/summary

All endpoints use the dashboard's existing authentication middleware and the local SQLite database. They do not send invoices, email clients, create payment links, collect money, or connect to financial accounts.

## Validation status
A test module covers invoice creation, multi-line totals, status transitions, summary grouping and invalid input. Tests are authored but have not yet been executed in this environment.

## Printable drafts
The dashboard includes a local print view for proposal and invoice drafts. The browser's print dialog can save a copy as PDF. The printed document is visibly marked "INTERNAL DRAFT · NOT SENT"; this is not a tax-compliance invoice, e-signature, delivery receipt or proof of payment.
