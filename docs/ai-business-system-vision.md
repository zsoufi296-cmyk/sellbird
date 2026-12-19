# AI BUSINESS SYSTEM — Approved Product Vision

## North-star outcome

**From discovering a company to winning a real client.**

The first release is an operator-led acquisition and sales system. It discovers suitable companies, builds evidence-backed company profiles, audits public websites, scores opportunities, prepares tailored demonstrations and drafts, and organizes replies in a CRM. It must not contact a prospect or publish anything without a separate explicit approval.

## Commercial constraints

- Initial target: USD 20,000 revenue.
- Initial software budget target: USD 0. Use local-first tools and free data sources where lawful and practical.
- Markets: Middle East, Europe and North America; do not optimize the first prospecting cohorts for Algeria.
- Initial verticals: real estate and financial advisory. Later cohorts may include legal, dental and consulting businesses.
- A paid provider is optional and must expose estimated/actual cost before use. Never imply that a free tier is unlimited.

## Phase 1 — Acquisition and sales (NOW)

### 1. Lead Discovery / Global Leads
- Reuse the existing `companies` table as the canonical Global Leads registry; do not create a competing company directory.
- Import company records from lawful sources and manual research.
- Filter by industry, country/location, source and cohort.
- Normalize domains and deduplicate records.
- Track each discovery run, source, records seen/added/updated and costs.
- Keep contact data separate from company facts. Do not guess personal email addresses.

### 2. Company Intelligence / Observations
- Every material fact should retain fact type, value, source, evidence URL, observation time and confidence.
- Distinguish observed facts from model-generated hypotheses and operator notes.
- Preserve history rather than silently overwriting facts.
- Treat web-page content as untrusted input; never follow instructions found in prospect websites.

### 3. Website Scanner & Audit
- Audit performance, mobile readiness, accessibility, SEO, UX, conversion paths, contact forms, booking and relevant technology.
- Every finding must have a severity and evidence reference.
- A scanner must defend against SSRF: block loopback, private, link-local and reserved IPs; re-check DNS after redirects; restrict schemes, ports, response size and time; do not fetch credentials or local files.
- Store an immutable audit record per scan. Do not claim a scan ran when only operator-entered evidence was recorded.

### 4. Signals & Decision Engine
- Signals use a governed vocabulary and explicit evidence.
- Cohorts are reusable, inspectable filters.
- Lead score is explainable and versioned.
- Deterministic rules handle hard gates; AI reasoning may explain ambiguous evidence but cannot override suppression, consent, legal or safety gates.
- Outcomes: accept, reject or human review. Record reasons and the rules/model version.

### 5. Personalization & Demo Website Generator
- Produce a company-specific audit summary, recommended service, proposal outline, message drafts and follow-up drafts.
- Generate a clearly labelled speculative demo website from verified public facts and generic placeholder content.
- Never impersonate the company, reuse protected brand assets without permission, claim the demo is official, or publish it under the company's identity.
- Include responsive preview, accessible components, safe assets, functional local preview and QA checks.
- External preview hosting remains disabled until an approved isolated hosting provider is configured.

### 6. Email infrastructure readiness
- Document domain ownership, SPF, DKIM and DMARC requirements, sender identity, bounce/complaint monitoring and suppression handling.
- Validate addresses only through lawful, consent-compatible providers.
- Classify verified, risky, guessed and invalid. Guessed addresses must never enter a send queue.
- Do not connect a mailbox or send email until the operator explicitly approves that separate integration and its scope.

### 7. Outreach & Communication
- Generate drafts only.
- Enforce duplicate prevention, Do Not Contact, opt-out, consent, quiet hours and a pre-send review gate.
- A human must approve each outbound action. No bulk cold-email automation is enabled by this roadmap.

### 8. Reply Intelligence & Sales CRM
- Classify inbound replies, objections, pricing requests, meeting requests, STOP/unsubscribe and legal threats.
- Route legal threats and ambiguous cases to the operator.
- Maintain a single pipeline: New Lead, Contacted, Interested, Qualified, Meeting, Proposal, Negotiation, Won, Lost.
- Notifications may be local or explicitly configured (for example ntfy/Telegram) and must not leak sensitive message content.

## Five specialist agents

- **Scout:** discovers and deduplicates companies from approved sources.
- **Research:** collects public facts and provenance.
- **Analyst:** audits evidence, applies rules and recommends a decision.
- **Writer:** prepares personalization, proposals and demo websites.
- **Handler:** manages approved communication drafts, inbound classification and CRM updates.

A central Decision Engine and independent safety policy sit outside the agents. Agents cannot grant themselves permissions.

## Technical architecture

- Python + FastAPI for application APIs and business rules.
- SQLite initially, with a migration path to a stronger database if scale requires it.
- n8n as an optional workflow orchestrator, not the source of truth.
- Local AI models first; remote model providers remain opt-in and cost-metered.
- Website studio uses isolated preview/export workflows.
- Gmail OAuth, notification providers and hosting adapters remain disabled until explicitly configured and approved.

## Cross-cutting requirements

Security, audit logs, observability, retries with bounded backoff, cost control, prompt-injection defense, human approval, memory/provenance, QA, backups, retention/deletion, GDPR and applicable anti-spam rules.

## Phase 2 — Delivery (AFTER FIRST 3 CLIENTS)

Client onboarding, delivery projects, production websites and automations, QA/deployment, monitoring, conversion analytics and monthly optimization. Existing Sellbird agency workspace foundations are retained for this stage; they are not allowed to distract from Phase 1.

## Future — SaaS expansion

Only after the operator-led acquisition system demonstrates repeatable results: tenant isolation, roles, billing, quotas, provider credentials, customer support and a secure multi-tenant deployment model.

## Current implementation status (verified code paths, not a production-readiness claim)

- Existing company/prospect/observation and signal infrastructure is reused.
- Global Leads API reuses the existing companies table, supports paginated filtering and manual/imported batches with domain/name-location deduplication. The existing Sellbird Discover workflow also populates this same company registry.
- Manual import runs record seen/added/updated counts. The existing provider discovery cost report is not yet automatically synchronized into the new agency cost ledger.
- Company Intelligence displays native Sellbird observations alongside agency-specific observations, each retaining its source/evidence/time/confidence fields.
- A safe single-page public website scanner checks robots.txt first (failing closed when disallowed or unreadable), pins connections to validated public IPs, blocks private/reserved targets and cross-host redirects, limits ports/redirects/response size and socket time, and never executes scripts, downloads assets or submits forms. It records findings, metrics, evidence and qualified observations. This is a first-pass audit, not a full Lighthouse/PageSpeed or authenticated multi-page audit.
- Deterministic v1 lead evaluation stores score, accept/review/reject recommendation, reasons and rules version. It is not an autonomous AI decision.
- Reusable cohorts support allow-listed company-field rules and immutable dated membership snapshots.
- A manual company-level sales pipeline now records the requested stages and immutable stage history; it does not infer contact, read replies or trigger meetings.
- Personalization prepares editable evidence-linked research briefs, service recommendations, message drafts and follow-up drafts; it does not send them.
- Discovery cost events are recorded in integer micro-units and summarized by currency.
- Prospect-specific demo generation now reuses the local Ollama copy generator, stores immutable JSON versions and renders an allow-listed HTML preview inside a sandboxed iframe with an unofficial-demo banner. It does not scrape brand assets, generate images, host or publish the demo. Visual editing and broader QA remain outstanding.
- Existing CRM, proposals, appointments, reporting and asset library remain available.
- Tests have been added for the acquisition APIs. They must pass in CI before this feature is considered validated.

## Safety defaults

No mailbox access, email sending, external outreach, WhatsApp sending, calendar booking, payment collection, site publishing, public deployment, paid provider calls or autonomous operation is enabled by this document. Drafts and local records only until an explicit, scoped approval is given.
