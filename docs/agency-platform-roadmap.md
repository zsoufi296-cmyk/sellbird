# Agency Platform Roadmap

This document describes how to evolve Sellbird from an outreach pipeline into a
small, operator-led AI agency workspace. It is a product direction, not a claim
that the features below already exist.

The guiding constraint is that the operator stays in control: the system may
research, prepare, draft, organize and recommend, but external actions such as
sending messages, publishing a website, booking a meeting, spending money or
changing a customer's production system require an explicit human approval.

## Product outcome

One workspace should take an agency from a new prospect to a delivered,
measurable client outcome:

1. Discover and qualify a company.
2. Track the company, people, conversations and opportunity in one CRM.
3. Prepare a tailored proposal and a clear scope of work.
4. On approval, create a client workspace and delivery checklist.
5. Build and review the agreed website or automation.
6. Test the work, obtain client approval and publish only after approval.
7. Track support, outcomes, renewals and invoices.

Sellbird already provides useful foundations for discovery, signal research,
people, conversations, pipeline stages, inbound leads, booking instructions,
social playbooks, a dashboard and an approval-oriented sending workflow. The
agency workspace should reuse those foundations rather than create a second,
competing CRM.

## Delivery principles

- **Local-first and low-cost:** keep the core usable on the operator's machine;
  make paid data and model providers optional and show costs before use.
- **Human approval by default:** no autonomous outreach, booking, publishing,
  purchases, invoice collection or production changes.
- **Tenant and client boundaries:** client records, credentials, files and
  generated assets must be scoped to the correct client workspace.
- **Evidence over guesses:** distinguish verified facts, inferred signals,
  model suggestions and operator-entered information in the UI and database.
- **Reversible changes:** prefer drafts, previews, staged deployments and
  explicit rollback paths.
- **Privacy by design:** never place real prospect/customer contact data,
  credentials, mailbox contents or client assets in tests, fixtures, logs or
  public repository content.

## Implementation status

The current development branch now contains a broad internal agency-workspace
foundation. These are implemented code paths and authored tests, not yet a
validated production release:

- **Client and project foundation:** agency client records linked to existing
  companies; delivery projects linked to clients; protected APIs and dashboard
  management.
- **Delivery execution:** project tasks, milestones, due dates, priorities,
  blockers and per-client onboarding checklists.
- **Commercial foundation:** reusable service catalogue, internal proposal
  drafts with calculated line items, invoice drafts with multiple line items
  and tax, invoice status tracking, and finance summaries grouped by currency.
  No proposal or invoice is sent and no payment is collected.
- **Internal scheduling:** client/project appointment plans with timezone-aware
  UTC storage, overlap checks and planned/completed/cancelled states. This is
  not connected to Google Calendar or another booking provider; it sends no
  invitations and creates no external booking.
- **Website studio:** project-owned website drafts, append-only version history,
  a GrapesJS visual editor integration, responsive device widths, multi-page
  editing and static ZIP export.
- **Local-model website copy generation:** an optional Ollama integration can
  use a model running on the same computer to generate structured copy and a
  four-page editable website draft. It requires Ollama and a local model to be
  installed; no hosted AI API is called by this feature.
- **Client asset library:** local client-scoped storage for PNG, JPEG, WEBP and
  PDF files, with 8 MiB upload limits, file-signature checks, random storage
  names, mandatory project ownership, project-specific storage paths and
  authenticated downloads. SVG and arbitrary HTML are rejected.
- **Reporting:** a read-only agency overview reports client, project, task, website,
  proposal, invoice and asset counts, overdue tasks, and currency-separated invoice totals.
- **Tests and documentation:** dedicated API tests and implementation notes
  have been added for the new agency modules.

**Validation status (2026-12-21):** commit
`602b5b8412afd09e5cc235c646fff1bd8d1516c6` on pull request #5 passed the
GitHub Actions matrix on Ubuntu, macOS and Windows with Python 3.11 and 3.12;
the full pytest suite passed in all six jobs. On Linux and macOS, the
installed-wheel packaging test and the Codex CLI surface test against
localhost mocks also passed. Subsequent commits add decision-freshness checks
at message queueing and the final sender gate; their full matrix is being
re-run and must pass before this branch is considered validated. This is
automated CI evidence, not a production certification: no real customer
mailbox, live provider, production deployment, payment flow or real Ollama
model call has been exercised. The GrapesJS/JSZip bundles are installed during
CI, but a real interactive browser acceptance test is still outstanding.
PR #5 remains unmerged; its branch changes must not be described as released
on the default branch.

The next major gaps are a secure client review portal and version-bound
approvals, printable proposal/invoice documents, calendar-provider availability
adapters, automation templates, role-based client/staff access, richer financial
and profitability reporting, and isolated hosting/domain deployment with
explicit approval and rollback. No external communications, calendar bookings,
website publishing, payment processing or autopilot have been enabled.

## AI Business System acquisition direction

The current product priority is the first eight acquisition and sales phases from
the approved AI Business System vision. The existing acquisition implementation
is the active foundation and reuses Sellbird's canonical `companies` records:

- **Global Leads:** authenticated company import, domain/name-location deduplication,
  search and filtering.
- **Company Intelligence:** observations with source name, evidence URL, confidence
  and observed timestamp.
- **Website Audit:** an operator-triggered, multi-page same-origin public HTML
  scanner (up to five pages) with robots.txt checks for discovered pages and
  redirect destinations, public-IP pinning, private-network blocking,
  cross-host redirect and HTTPS-downgrade protection, standard-port enforcement,
  bounded redirects, an overall time budget and response-size limits; it records
  metrics, findings and evidence.
- **Signals and Decision Engine:** deterministic, versioned rules with stored
  scores and reason codes. Decisions are recommendations only.
- **Cost Control:** discovery run ledger and micro-unit cost events, grouped by
  currency.
- **Acquisition UI:** Global Leads import, filters, evidence detail, scan,
  evaluation and cost overview are present in the dashboard.

The current scanner is a bounded structural multi-page audit, not a full
Lighthouse/PageSpeed, browser-rendered accessibility or performance audit.

The agency message workflow now requires the latest work-run qualification
decision to be an affirmative score of at least 60 under the current rules.
Queueing is blocked when newer evidence exists than that decision, and the
same decision/evidence check is repeated immediately before sending. Human
approval, verified recipient checks, STOP statuses and global suppression
checks remain separate mandatory gates; qualification never sends a message
by itself.

Live discovery is available through Sellbird's existing
`sellbird.collectors.discover` engine and dashboard endpoints
(`/api/discover/providers`, `/api/discover/estimate`, and
`/api/discover/run`). It writes to the same canonical `companies` table used
by Global Leads, so discovered businesses appear in the agency lead workspace
without a second import or duplicate CRM. The default OpenStreetMap/Overpass
provider is free and requires no API key; it uses geocoding, modest request
pacing, bounded result limits, provider-side error handling and source URLs.
Its coverage is limited to mapped physical premises and supported OSM tags,
so it is not a complete business directory and is weak for service-area
businesses. The tracked agency profile starts with selected launch cities
in the UAE, Saudi Arabia, Qatar, the UK, Germany, France, the Netherlands, the
US and Canada; these are search areas, not country-wide coverage. The initial
real-estate and financial-advisory ICPs map to `office=estate_agent`,
`shop=estate_agent`, `office=property_management` and
`office=financial_advisor` tags; actual coverage still depends on local
mapping quality. Paid SERP/listings providers are optional, and both the dashboard and CLI
now default the discovery spend cap to USD 0.00; paid runs require an
operator-supplied non-zero cap. Providers still enforce their own estimates
and budget checks.
their configured credentials and explicit spend cap. Discovery is operator-
initiated; no unattended scheduled discovery is enabled. The agency-specific
discovery ledger and reporting should continue to surface provider, query,
source, run status and cost consistently.

Saved cohorts with allow-listed AND filters and dated membership snapshots,
plus evidence-linked personalization briefs and editable message/follow-up
drafts, are present. The acquisition workflow now links private prospect
website demos to an exact client, project and website work run; cross-run
linking and unscoped client demos are rejected, and the demo can be recorded
as the website deliverable for that run. Work-run IDs are validated strictly
instead of silently trimmed or truncated. Configurable signal/rule authoring,
broader multi-source research automation and a unified multi-agent decision
orchestrator remain future work.

No email mailbox is accessed, no message is sent, no WhatsApp outreach is
performed, no website is published, and no paid discovery provider is enabled.

## Phased roadmap

### Phase 1 — Agency CRM foundation

Build on the existing company, prospect, conversation and deal records.

- Add an agency client record linked to the existing company record.
- Add client lifecycle states: lead, qualified, proposal, active, paused,
  completed and archived.
- Add service catalogue entries with editable scope, exclusions, price,
  delivery estimate and required client inputs.
- Add an opportunity-to-proposal workflow with a human-reviewed proposal
  draft and version history.
- Add client notes, next actions, owner and activity history.
- Keep existing Sellbird prospecting and suppression rules authoritative.

**Acceptance:** an operator can move a fictional lead into an active client,
prepare a proposal and see the complete activity history without sending
messages or creating external commitments.

### Phase 2 — Client onboarding and delivery workspace

- Create a workspace for each active client.
- Use reusable onboarding checklists for access, brand assets, content,
  integrations, approvals and launch requirements.
- Store files and configuration references with client-level access boundaries.
- A local asset library now supports validated client/project-scoped file storage;
  extend it with retention controls and stronger tenant permissions before client login.
- Add delivery projects, milestones, tasks, assignees, due dates and blockers.
- Record customer approvals as dated events with the exact artifact/version
  approved.

**Acceptance:** a fictional client can be onboarded and tracked from kickoff to
delivery, with no credentials stored in plain text and no cross-client data
leakage.

### Phase 3 — Website and automation studio

- Generate website drafts from an approved brief, brand kit and content.
- Provide a visual page editor, responsive preview, standalone export and
  immutable revision history before any deployment.
- Add asset management, customer review links and version-bound approvals.
- Add isolated hosting/domain adapters with explicit publish and rollback approvals.
- Add reusable automation templates for lead capture, CRM updates,
  appointment requests and customer follow-up.
- Require a test run with synthetic data before enabling an integration.
- Require explicit approval for production publishing, outbound messaging or
  changes to a customer's live systems.

**Acceptance:** an operator can create, preview, test and revise a demo website
and workflow using fictional data; publishing remains disabled until approved.

### Phase 4 — Scheduling and client communications

- Replace the calendar placeholder with provider adapters behind a common
  interface.
- Start with read-only availability checks and clearly labelled time zones.
- Treat a booking as a proposed action until the operator or client confirms
  it; never imply that a meeting is booked when it is only suggested.
- Add client-facing status updates as drafts with a human send action.
- Keep opt-outs, consent, quiet hours and suppression checks centralized.

**Acceptance:** availability can be displayed from a test provider, while
booking and outbound communication remain approval-gated.

### Phase 5 — Commercial operations and reporting

- Add estimates, invoices, payment status and recurring service records.
- Keep payment processing behind an explicitly configured provider; never
  store card data.
- Add project profitability, time/cost tracking and service outcome reporting.
- Export client records and provide a documented deletion/retention workflow.
- Add role-based access before supporting multiple staff or client logins.

**Acceptance:** a fictional client can have an estimate and invoice draft,
delivery costs and outcome metrics without charging a payment method.

## Suggested core domain model

Keep the existing prospecting entities and add agency entities only where the
concept is genuinely new:

- `Client`: a company relationship and lifecycle state.
- `Service`: a reusable offer, scope, exclusions and pricing rules.
- `Proposal`: versioned offer and approval state.
- `Project`: delivery workspace linked to a client and accepted proposal.
- `Task` and `Milestone`: delivery execution and progress.
- `Artifact`: versioned website, document, workflow or other deliverable.
- `Approval`: who approved what version, for which action and when.
- `Invoice`: amount, currency, due date and payment-provider reference.

Avoid duplicating `Company`, `Prospect`, `Conversation` or `Deal` until a
migration plan demonstrates that the existing models cannot support the need.

## Engineering order

1. Map the current models, state manager, dashboard routes and authorization
   boundaries before adding tables.
2. Write migration and model tests using fictional data.
3. Add API routes with ownership checks before adding dashboard controls.
4. Add dashboard screens only after the underlying workflow is testable.
5. Add provider adapters behind interfaces; mock them in the test suite.
6. Run the full test suite and inspect the complete diff before each release.

## Explicit non-goals

- No autonomous AI cold-calling.
- No automatic sending or publishing enabled by default.
- No storing customer passwords, payment-card details or raw API secrets in
  ordinary database fields.
- No scraping private accounts or bypassing access controls.
- No claim that a proposal, appointment, deployment or payment is complete
  until the relevant provider confirms it.
