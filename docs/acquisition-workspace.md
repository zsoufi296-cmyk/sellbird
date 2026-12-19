# AI Business System — acquisition workspace

This local-first workspace uses Sellbird's existing \`companies\` table as the canonical Global Leads registry. It does not create a second company identity store.

## Operator workflow

1. Use Sellbird's existing Discover workflow to find companies from configured sources, or import up to 100 company records from CSV/JSON; export the filtered company list as a spreadsheet-safe CSV (up to 10,000 rows).
2. Review the unified Global Leads list and filter by name/domain, industry, location and source.
3. Save reusable AND-rule cohorts and refresh them to create dated membership snapshots.
4. Review native Sellbird observations alongside agency-specific facts with source, evidence URL, timestamp and confidence.
5. Run an operator-initiated, bounded same-origin public website scan (up to five HTML pages).
6. Evaluate the company using deterministic, explainable rules-v2; repeated facts are deduplicated and observations/audits older than 180 days (or missing a valid timestamp) are excluded from qualification scoring.
7. Build a versioned Research Agent brief from existing source-linked observations and website audits; facts, hypotheses and unknowns remain separate.
8. Prepare editable evidence-linked message/follow-up drafts. Only observations with confidence ≥0.70 drive specific commercial recommendations; lower-confidence facts remain visible in the evidence ledger but do not drive the offer. The Research Agent lists missing facts as unknowns rather than filling gaps. Prior brief versions can be listed and reopened without overwriting their saved evidence.
9. Generate an unofficial prospect-specific demo website with local Ollama only after supplying a verified industry, description, services and at least one verified public contact email or phone; incomplete briefs are rejected rather than filled with generic placeholder copy. Preview its pages in a sandboxed iframe.
10. Record manual discovery costs, sync completed Sellbird run costs idempotently and view totals grouped by currency.

No step sends a message, books a meeting, publishes a website or calls a hosted AI service.

## Authenticated API

All routes are under \`/api/agency\` and inherit dashboard authentication.

- \`GET /leads\` — query Global Leads by name/domain/website, industry, location and source.
- `GET /leads/export.csv` — export filtered company-level fields; formula-like cells are neutralized, contact personal data is excluded, and the response reports truncation.
- `GET /leads/{company_id}/contacts` and `POST /leads/{company_id}/contacts` — link researched people to the existing Sellbird prospect registry. New emails are always stored as `guess` (unverified); source URL is required, duplicates cannot silently move between companies, and no message is sent.
- `GET /leads/{company_id}/email-readiness` — operator-triggered DNS-only MX/SPF/DMARC inspection plus common DKIM selector checks. DKIM selector absence is reported as not detected, not proof of absence. The ready state requires a public MX record, a single SPF record with a restrictive `-all` or `~all` policy, DMARC `quarantine`/`reject`, and a recognized DKIM1 record at a common selector. This is DNS-only and does not prove mailbox ownership, inbox placement or sender reputation; no mailbox connection or email send occurs.
- \`POST /leads/import\` — transactionally import 1–100 records, deduplicated by normalized domain or name/location.
- \`GET /leads/{company_id}/observations\`
- \`POST /leads/{company_id}/observations\`
- `POST /leads/{company_id}/research` / `GET /leads/{company_id}/research` — build and retrieve versioned evidence briefs from current observations and audits; no browsing or AI provider is called.
- `GET /leads/{company_id}/research/versions` and `GET /leads/{company_id}/research/versions/{version}` — list and retrieve immutable brief history.
  - The first Research Agent keeps facts, unverified observations, audit-derived hypotheses and unknowns separate. A fact is promoted only when it has confidence ≥0.70, a syntactically valid HTTP(S) evidence URL (localhost and non-public IP literals are rejected) and a timestamp within 180 days. Audit warnings are opportunities to investigate, not verified company facts. Brief versions are stored locally; this agent makes no network or paid-model calls.
- \`GET /leads/{company_id}/audits\`
- \`POST /leads/{company_id}/audits\` — record a manually prepared audit for the company's registered domain.
- `POST /leads/{company_id}/scan` — scan up to five same-origin public HTML pages under a 40-second overall budget.
- \`POST /leads/{company_id}/evaluate\` — deterministic rules-v2 evaluation.
- \`GET /leads/{company_id}/decisions\`
- \`POST /leads/{company_id}/personalize\`
- \`GET /leads/{company_id}/personalizations\`
- \`POST /leads/{company_id}/demos/generate\`
- \`GET /leads/{company_id}/demos\`
- \`GET /demos/{demo_id}/versions\`
- \`GET /demos/{demo_id}/versions/{version}\`
- `GET /demos/{demo_id}/preview?version=1&page=0`
- `GET /demos/{demo_id}/qa?version=1` — local structural QA of the saved demo; it does not certify accessibility, performance or deployment.
- \`POST /demos/{demo_id}/versions\` — save a private local JSON revision.
- \`GET /cohorts\`
- \`POST /cohorts\`
- \`POST /cohorts/{cohort_id}/refresh\`
- \`GET /cohorts/{cohort_id}/members\`
- `POST /discovery/costs/sync` — idempotently copy completed Sellbird run costs into the agency USD ledger; no provider is called.
- \`POST /discovery/costs\`
- \`GET /discovery/summary\`
- \`GET /pipeline\`
- \`GET /leads/{company_id}/pipeline\`
- \`PUT /leads/{company_id}/pipeline\` — authenticated manual stage and next-action updates with validated transitions, UTC-normalized action times, and append-only stage history. Stages are `new_lead`, `contacted`, `interested`, `qualified`, `meeting`, `proposal`, `negotiation`, `won`, and `lost`; saving a stage never sends a message or creates a meeting.
- `POST /leads/{company_id}/pipeline/sync-from-contacts` — reconcile the company stage from existing Sellbird contact statuses and classified conversation intents, using valid intermediate CRM transitions when historical activity is ahead of the current stage. New contact activity advances the CRM automatically when Sellbird records `contacted`, `replied`/`interested`, or `meeting`; Handler-classified objections/questions map to `interested`, accepted offers map to `proposal` unless the recorded conversation is already negotiating/closing (then `negotiation`), and explicit no/unsubscribe intents map to `lost`. It never moves a stage backwards or reopens `won`/`lost`. No message or meeting is created by the CRM sync.

## Global Leads import and source discovery

The acquisition screen accepts CSV (up to 1 MiB and 100 companies per batch) and JSON. CSV parsing occurs locally in the browser; supported headers include \`name\`/\`company\`/\`company_name\`, \`website\`, \`domain\`, \`industry\`, \`location\`, \`description\`, \`source_url\` and \`phone\`. Quoted commas, escaped quotes and CRLF line endings are supported. The CSV file is not uploaded or stored separately. Imports resolve identity by normalized domain, then provider-stable external_id, with a name/location fallback; conflicting identity claims reject the entire batch rather than partially importing it. Company size, phone and record-level source labels are retained. Every import also creates a per-company source-history row (run, source, source URL, provider ID, query and timestamp), available from GET /api/agency/leads/{company_id}/sources. This preserves provenance across repeated imports instead of relying only on the company's latest source fields.

Sellbird's existing Discover workflow remains the provider-based source discovery entry point and writes into the same companies registry. Provider availability and cost estimates remain in that workflow. The operator can sync completed core Sellbird run costs into the agency USD ledger; source run IDs make the operation idempotent. No provider is invoked by the sync. The Discover spend cap defaults to $0; paid providers remain blocked unless the operator intentionally raises the cap.

## Company intelligence and cohorts

Agency observations store fact type, value, numeric value when applicable, source name, evidence URL, confidence, observed time and creation time. The API also reads native Sellbird observations, so existing website-profile research is not duplicated. Observations are appended rather than silently overwritten.

Cohorts use allow-listed fields and operators, parameterized SQL and AND logic. Refreshing a cohort creates an immutable dated membership snapshot. Nested boolean logic and a visual rule builder remain future work.

## Website scanner safety and scope

The scanner checks the same host's robots.txt before each discovered page and every same-host redirect destination, and fails closed when access is disallowed or the policy cannot be safely read (404/410 means no robots file). It follows same-origin HTML navigation links and scans at most five pages. It resolves the hostname, rejects non-public IP addresses, pins each TCP connection to the validated public IP, disables proxy use, blocks cross-host redirects and HTTPS-to-HTTP downgrade redirects, allows only standard HTTP/HTTPS ports, enforces an eight-second per-request ceiling and propagates one shared absolute 40-second overall deadline through robots checks, page requests, redirects and body reads, plus a two-megabyte HTML response limit, and rejects compressed responses. It does not execute JavaScript, fetch assets, submit forms, access authenticated pages or contact the company.

The scan records HTML-derived findings, metrics, evidence and carefully qualified observations across up to five same-origin HTML pages. Mobile viewport coverage is aggregated across the scanned pages rather than inferred from the home page alone. It follows internal navigation links only, skips common asset/document extensions, enforces per-page robots checks and reports pages skipped by safety or time limits. It is a technical first-pass, not a full Lighthouse/PageSpeed, Core Web Vitals or accessibility certification.

## Decision engine and personalization

The current evaluator is deterministic and explainable. It stores a score, accept/review/reject recommendation, reason codes and rules version. It can use native Sellbird observations and high-confidence explicit pain signals. The recommendation is not permission to contact a company; scores need calibration against labelled examples before operational use.

Personalization prepares an evidence-linked research brief, service-fit recommendation, message draft and follow-up draft. These are editable text only. Nothing is sent.

## Prospect demo websites

The generator reuses the local Ollama website-copy generator. It stores immutable JSON versions and can preview each generated page in a sandboxed iframe. Preview HTML is rendered through a strict tag/attribute allow-list, unsupported tags and their descendants are dropped, and a restrictive Content Security Policy plus an unofficial-concept banner is included. Preview rendering uses an HTML tag/attribute allowlist and caps saved projects at 20 page objects and the rendered component tree at 5,000 nodes and 40 nesting levels.

Demos are private drafts, not official company websites. No protected brand assets are scraped, no images are generated, no external assets or scripts are loaded, and no hosting or publication is available. The generator requires Ollama running locally (default model \`qwen2.5:3b\`); no hosted model provider is called. Visual editing, approved image assets and broader QA remain future work.

## Cost control

Agency discovery costs are stored as integer micro-units and grouped by currency; currencies are never combined. Manual cost records are supported. Provider integrations remain controlled by the existing Discover configuration and cost cap; run-cost ingestion is now available as an operator-triggered, idempotent sync. Local Ollama generation has no hosted API charge; hardware/electricity cost is not measured.

## Current limitations and next engineering steps

- Broad multi-source company intelligence beyond existing Sellbird discovery/profile stages is not yet automated.
- The deterministic decision engine is explainable and records reasons. Only observations with confidence >= 0.70 contribute to research-depth and verified-pain scoring; low-confidence observations remain visible but do not inflate the score. A company with no recorded website and no qualifying observations stays in human review rather than being automatically rejected. An AI reasoning layer is not yet connected and cannot override safety gates.
- Scanner scope is capped at five same-origin HTML pages with a 40-second orchestration budget; Lighthouse-compatible reports and browser-based accessibility/performance audits remain future work.
- Demo visual editing and approved image generation/assets remain future work. Local structural QA checks saved pages and safe rendering; browser end-to-end, accessibility and performance QA remain outstanding.
- DNS-only email readiness is available; mailbox OAuth, address verification, bounce monitoring, inbox placement and recipient-local send windows remain outstanding. Reply-intent classification and notification adapters are still outstanding. The Phase 8 sales pipeline automatically advances from recorded contact status changes, with a manual reconciliation action for historical records. Real-time inbox ingestion and company-level reply-intent classification are still outstanding.
- No mailbox is accessed, no email is read or sent, no WhatsApp message is sent, no calendar is booked, no site is published and no paid provider is called by this acquisition workspace.
- Python tests have been authored but are not considered passing until executed in CI or a local runtime. Browser end-to-end tests remain outstanding.
