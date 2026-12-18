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

The current development branch contains the first, deliberately small slice of
the roadmap:

- **Client foundation:** a client record linked one-to-one to an existing
  company, lifecycle status, internal notes, protected list/create/update API,
  and a dashboard register.
- **Project foundation:** delivery project records linked to agency clients,
  with planning/active/on-hold/completed/cancelled states, descriptions,
  target due dates, internal notes, protected API routes and a dashboard
  register.
- **Task foundation:** project-owned tasks with todo/in-progress/blocked/done/
  cancelled states, priority, due date, assignee label, internal notes, protected
  CRUD API routes and a dashboard task register.
- **Tests authored:** fictional-data persistence and dashboard API tests for
  the client and project foundations.
- **Website draft foundation:** project-owned website records, bounded editor
  JSON payloads, append-only version history, protected local APIs, and a
  dashboard register for creating drafts and viewing saved version summaries.
- **Website editor foundation:** GrapesJS 0.23.9 is pinned in
  `sellbird/web/package.json`; a local asset-vendoring script, editor shell,
  project JSON load/save, general-business/real-estate/consulting/dental starter
templates, multi-page editing, desktop/tablet/mobile device widths and static
multi-page ZIP export are implemented in the dashboard code. Run the setup in
  `sellbird/web/README.md` to install the browser bundles locally.

The website studio now has code for visual editing and HTML export, but the
local GrapesJS browser assets must be installed and the editor still needs a
real browser test. The product requirement remains real independent business
websites for each client. Customer review/approval, asset upload, AI brief-to-site
generation, domain routing, hosting and production deployment are not yet
implemented. The detailed multi-client website lifecycle and isolation
requirements are recorded in docs/website-builder-research.md. Service catalogues, proposals, onboarding checklists, milestones, invoicing
and client logins also remain future work. Tests have been authored but must pass
in a real test run before this work is considered validated.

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
