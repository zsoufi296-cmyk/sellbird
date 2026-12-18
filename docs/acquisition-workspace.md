# AI Business System — acquisition workspace

This workspace implements the first local-first acquisition workflow using Sellbird's existing `companies` table as the canonical Global Leads registry. It deliberately does not create a second company/lead identity store.

## Available workflow

1. Use Sellbird's existing Discover workflow to find companies from configured sources, or import up to 100 company records per batch.
2. Reuse the existing companies table as Global Leads; deduplicate imported records by normalized domain, with a name/location fallback.
3. Search and filter the canonical company list, and save rule-based cohorts with dated membership snapshots.
4. Review native Sellbird observations alongside agency-specific provenance-aware observations.
5. Run a safe, operator-initiated single-page public website scan.
6. Save audit findings, metrics and evidence; create an editable company-specific research brief and message/follow-up drafts.
7. Evaluate the company with deterministic, versioned rules and inspect the reason codes.
8. Prepare evidence-linked research briefs and editable message/follow-up drafts.
9. Generate a prospect-specific unofficial demo website using local Ollama, store immutable versions and preview it in a sandboxed iframe.
10. Record discovery costs and view totals grouped by currency.

## Authenticated API

All routes are under `/api/agency` and inherit the dashboard authentication middleware.

- `GET /leads` — query Global Leads by name, industry, location and source.
- `POST /leads/import` — import a batch of 1–100 fictional or operator-supplied company records.
- `GET /leads/{company_id}/observations`
- `POST /leads/{company_id}/observations`
- `GET /leads/{company_id}/audits`
- `POST /leads/{company_id}/audits` — record a manually prepared audit.
- `POST /leads/{company_id}/scan` — scan one public HTML page.
- `POST /leads/{company_id}/evaluate` — run deterministic rules.
- `GET /leads/{company_id}/decisions`
- `POST /leads/{company_id}/personalize`
- `GET /leads/{company_id}/personalizations`
- `POST /leads/{company_id}/demos/generate`
- `GET /leads/{company_id}/demos`
- `GET /demos/{demo_id}/versions/{version}`
- `GET /demos/{demo_id}/preview`
- `POST /demos/{demo_id}/versions`
- `GET /cohorts`
- `POST /cohorts`
- `POST /cohorts/{cohort_id}/refresh`
- `GET /cohorts/{cohort_id}/members`
- `POST /discovery/costs`
- `GET /discovery/summary`
- `GET /cohorts`
- `POST /cohorts`
- `POST /cohorts/{cohort_id}/refresh`
- `GET /cohorts/{cohort_id}/members`
- `POST /leads/{company_id}/personalize`
- `GET /leads/{company_id}/personalizations`

## Global Leads import

The acquisition dashboard accepts a local CSV upload (up to 1 MiB and 100 companies per batch) as well as the existing JSON import. CSV parsing happens in the browser; supported headers include `name`/`company`/`company_name`, `website`, `domain`, `industry`, `location`, `description`, `source_url` and `phone`. Quoted commas, escaped quotes and CRLF line endings are supported. The parsed records use the same authenticated import endpoint, transaction, deduplication and validation as JSON imports. The CSV file is not uploaded or stored separately.

## Website scanner safety

The scanner fetches one public HTML document only. It pins the outbound connection to a validated public IP, blocks non-public IP addresses, disables proxy use, limits redirects to the same hostname, allows only standard HTTP/HTTPS ports, applies an eight-second timeout and a two-megabyte response limit, and does not execute JavaScript, fetch page assets, submit forms, or access authenticated pages. It records the scan as evidence and creates observations. It does not contact the company.

The audit is intentionally a technical first-pass, not a full Lighthouse/PageSpeed, Core Web Vitals, accessibility, or SEO crawler report. A single-page scan cannot establish site-wide quality or reliably identify the presence/absence of every conversion tool.

## Decision engine

The current evaluator is deterministic and explainable. It stores a decision snapshot, score, reason codes and rules version. A recommendation is not permission to contact a company. Scores should be calibrated against a labelled sample before being used to prioritize real outreach.

## Cost control

Discovery costs are recorded as integer micro-units and grouped by currency; different currencies are never added together. Manual cost records can be entered now. Provider integrations and automated cost ingestion are not connected.

## Current limitations

- The existing Sellbird Discover workflow supplies company discovery adapters; provider readiness and paid-provider cost estimates remain in that workflow. The new acquisition cost ledger does not yet ingest those provider run costs automatically.
- Company intelligence combines existing Sellbird observations with agency observations; broad multi-source research automation beyond the existing profile stage is not yet implemented.
- Cohorts support saved AND-conditions over allow-listed company fields and immutable dated membership snapshots; complex nested logic and a visual rule builder remain future work.
- Website scanning is a single-page technical audit, not a full multi-page crawler or Lighthouse replacement.
- The AI reasoning layer is not yet connected to the deterministic rules.
- Personalization produces editable evidence-linked briefs and message drafts only; it does not send them.
- Prospect demo websites use the existing text-only local Ollama generator, immutable JSON versions and an allow-listed HTML renderer in a sandboxed iframe. They are private drafts with an explicit unofficial-demo banner; no assets are scraped, no images are generated, and nothing is hosted or published.
- No mailbox is accessed, no email is sent or read, no WhatsApp message is sent, no site is published, and no paid service is called by this acquisition workspace.

## Next engineering steps

1. Add signal definitions and configurable, versioned rules with test fixtures.
2. Add multi-source company research ingestion with source attribution and freshness.
3. Extend audits with safe page selection and optional Lighthouse-compatible local reports.
4. Extend the local demo generator with visual editing, image generation/approved assets, automated QA and a stronger responsive preview; keep publication disabled.
5. Add notifications through an explicitly selected local/push channel, keeping external communication disabled.
