# AI Business System — implementation plan

## Product outcome

Turn a target company into a qualified sales opportunity through an evidence-led workflow:

1. Discover a business.
2. Build a sourced company profile.
3. Audit its public website (or record that no website exists).
4. Evaluate buying signals and fit.
5. Prepare a truthful, company-specific report, offer and demo website.
6. Verify contact and sender readiness.
7. Prepare outreach for human approval.
8. Classify replies and keep the opportunity pipeline current.

The system must never invent company facts, imply affiliation with a target company, or publish/send anything without explicit human approval.

## Delivery order

### Release A — acquisition foundation (Phases 1–4)

**Phase 1 — Lead Discovery**
- Search by country, region, industry, company size and service fit.
- Support free/public sources first; paid sources are opt-in and cost-gated.
- Normalize company identity and deduplicate by domain or provider-stable ID.
- Store provider, source URL, discovered-at time and collection run.
- Expose Global Leads filters, saved cohorts, import/export and run-cost summaries.

**Phase 2 — Company Intelligence**
- Treat `observations` as the evidence ledger: one fact per row.
- Every fact records signal code, collector, value, evidence URL, observed time, confidence and run.
- Add company profile summaries as derived views, never as replacements for evidence.
- Distinguish unknown, not checked, unavailable and confirmed false.

**Phase 3 — Website Scanner & Audit**
- Fetch only public pages with bounded time, size, depth and redirect limits (current implementation: up to five same-origin HTML pages).
- Respect robots directives and avoid login walls, private networks and unsafe URL schemes.
- Assess mobile layout, performance indicators, metadata/SEO, accessibility basics, contact forms, booking paths and conversion friction.
- Store each finding with page URL, timestamp, evidence excerpt/measurement and confidence.
- Produce a reviewable audit report; do not claim a lab score unless the corresponding measurement ran.

**Phase 4 — Signals & Decision Engine**
- Use a governed signal vocabulary; proposed signals require user confirmation before collection.
- Support cohorts, deterministic rules, explainable scoring and duplicate detection.
- AI may interpret ambiguous evidence but cannot override hard safety/compliance rules.
- Every decision stores accepted/rejected/review outcome, score, reasons, evidence references and policy version.
- Missing evidence lowers confidence; it must not be silently treated as a negative fact.

### Release B — personalized conversion (Phases 5–8)

**Phase 5 — Personalization & Demo Website Generator**
- Generate a tailored audit summary, service recommendation, proposal and follow-up drafts from verified evidence.
- Build a clearly labelled private demo using the target's public business facts without impersonating the company.
- Provide responsive pages, accessible components, preview, automated link/form checks and a version history.
- Use local generation/free tooling by default; any paid model, image or hosting cost requires an explicit budget gate.
- Demo stays private/unpublished until the user approves a deployment.

**Phase 6 — Email infrastructure & deliverability**
- Add mailbox/domain readiness checks for SPF, DKIM and DMARC, address verification states, warm-up status, bounce monitoring and per-inbox limits.
- Never equate a guessed address with a verified one.
- Enforce recipient-local sending windows, suppression lists and applicable market rules.
- No mailbox connection or paid verifier is activated without the user's configuration and approval.

**Phase 7 — Outreach & communication**
- Draft evidence-grounded, individualized messages and follow-ups.
- Run a deterministic pre-send gate for identity, address status, suppression, consent/legal policy, content and duplicate-send checks.
- Default to manual approval. Keep a global pause/kill switch.
- Record provider result and idempotency key; retries must not cause duplicate sends.

**Phase 8 — Reply intelligence & sales CRM**
- Classify interest, objection, pricing request, meeting request, opt-out, auto-reply and legal/security escalation.
- Opt-outs and STOP instructions are handled deterministically before AI drafting.
- Keep CRM stages, stage history, next action, meeting details and evidence links.
- Notify through optional Telegram/ntfy integrations only after the user configures them.
- WhatsApp starts as user-reviewed drafts and click-to-open actions, not unsolicited bulk messaging.

### Release C — service delivery (after first three paying clients)

**Phase 9 — Client onboarding:** scope, files, assets, access, milestones and acceptance criteria.

**Phase 10 — Website & service delivery:** production websites, CRM, booking, follow-up automation and integrations.

**Phase 11 — QA & deployment:** security, accessibility, responsive, form, link, performance and backup checks; client review and approved deployment.

**Phase 12 — Monitoring & optimization:** uptime, automation health, conversion reporting, incident history and monthly recommendations.

SaaS multi-tenancy and subscription billing are later, after the agency workflow is proven.

## Architecture rules

- Python/FastAPI remains the application/API layer; SQLite remains suitable for the initial single-user/local deployment, with a documented migration path before multi-tenant hosting.
- n8n is an optional orchestration layer for integrations and scheduled workflows, not the source of truth.
- Five focused agents: Scout, Research, Analyst, Writer and Handler. A central deterministic Decision Engine and policy gates govern them.
- Existing Sellbird company/prospect identity, observations, runs, suppression, outbox, CRM stages and event log should be reused where they meet the requirements; avoid parallel duplicate lead databases.
- Each external collector is an adapter with timeouts, quotas, provenance, cost estimates, retries and tests.
- Secrets remain in the local secret store/environment and never in observations, prompts, logs or repository files.
- Prompt-injection defense: fetched pages, emails and documents are untrusted data, never executable instructions. Tool permissions are least-privilege and action-specific.
- Observability: structured logs, run IDs, per-stage status, errors, retries, cost and evidence lineage.
- Backups: automated, restorable and tested; retention and export are documented.

## Global safety and budget gates

- Target starting software spend: $0. Free/public sources and local models are preferred, but free tiers, limits and availability must be checked before use.
- Paid APIs, hosting, domains, inboxes, warm-up and verification services are disabled until the user sets a budget and approves them.
- Discovery and research are read-only. No scraping behind authentication, bypassing access controls or collecting sensitive personal data.
- Respect source terms, robots directives, privacy requirements, CAN-SPAM/GDPR and local law; legal applicability must be reviewed for each target market.
- No email, text, WhatsApp message, social post, calendar invitation, purchase, customer invitation or deployment occurs without explicit approval.
- Stop/opt-out/suppression rules are deterministic and cannot be overruled by an agent.
- Every external action has a preview, clear recipient/destination, approval record and audit event.

## Definition of done for each phase

A phase is not complete because a screen or endpoint exists. It is complete only when:
1. API and UI flows work together on a clean database and an upgraded existing database.
2. Unit, integration and regression tests pass in CI.
3. Failure, timeout, retry, duplicate and permission cases are covered.
4. Security and cost boundaries are tested.
5. Documentation describes setup, limitations and operator controls.
6. The PR records actual test results; unrun tests are explicitly marked unverified.

## Current implementation boundary

The current development branch already contains the original Sellbird acquisition pipeline and newer agency workspace foundations (clients, delivery projects, tasks, website drafts/versions, finance and calendar work). These are useful foundations, not proof that Phases 1–12 are complete.

This plan is the acceptance roadmap. The current branch now has a first acquisition foundation: Global Leads reuse/import with provider-ID/domain deduplication and import provenance; native plus agency observations; a robots-aware, SSRF-hardened scanner for up to five same-origin HTML pages under a bounded wall-clock budget; explainable rules-v2 scoring that deduplicates repeated facts and excludes stale observations and website audits from qualification; a versioned Research Agent brief that separates verified facts, unverified observations, audit hypotheses and unknowns; saved cohorts with dated snapshots; evidence-based personalization drafts; and private local-Ollama prospect demos with version history, sandboxed previews and local structural QA. Email-domain readiness includes DNS-only MX/SPF/DMARC checks and common DKIM-selector discovery; it is a diagnostic, not mailbox verification or deliverability certification. A company sales pipeline records the nine stages and immutable transition history, and recorded Sellbird contact-state changes plus Handler-classified reply intents can advance it automatically (including objection, accepted-offer and no-intent outcomes) without sending communication. These are foundations, not proof that Releases A or B are complete. Remaining gaps include automated (rather than operator-triggered) provider-cost synchronization, broader multi-source company research, calibrated configurable rules and AI reasoning, visual demo editing and approved assets, browser-level accessibility/performance QA, mailbox OAuth and address verification, approved outreach/pre-send gates, real inbox ingestion and reply-intent classification, notification adapters, and full production service-delivery deployment/monitoring. CI has been configured to run on the development branch, but the suite must not be called passing until a real workflow run is observed. Existing agency delivery screens remain available but must not displace the acquisition roadmap.
