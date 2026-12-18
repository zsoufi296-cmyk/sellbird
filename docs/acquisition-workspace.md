# Acquisition workspace

The first acquisition foundation is implemented as a local, authenticated API.

## Current capabilities

- Global lead records with normalized domains and unique-domain duplicate prevention.
- Search and filtering by status, country, industry, and company/domain text.
- Evidence observations attached to a lead, including category, claim, supporting evidence, source URL, observed timestamp, confidence, and verification state.
- Deterministic baseline scoring that counts **verified** observations only.
- Explicit accept/reject/review decision records with a human-readable reason.
- Search-cost summary endpoint, currently reporting zero until a discovery adapter records runs.

## API

All endpoints are under `/api/acquisition` and inherit the dashboard's existing authentication guard.

- `GET /leads`
- `POST /leads`
- `PATCH /leads/{lead_id}`
- `GET /leads/{lead_id}/observations`
- `POST /leads/{lead_id}/observations`
- `POST /leads/{lead_id}/decision`
- `GET /costs`

Lead creation requires `company_name` and `domain`. The domain is normalized and unique. Contact data is stored as a JSON object but is not used to initiate contact.

Observation verification values are `unverified`, `verified`, and `disputed`. The baseline score uses verified signal categories only: website_gap (25), booking_gap (20), weak_mobile (15), weak_seo (12), active_ads (8), growth_signal (10), and contact_available (5), capped at 100. A score of 45 or higher yields an automated `accept` suggestion; lower scores remain `review`. This is a transparent starting rule, not an autonomous permission to contact a company. A human may record an explicit decision with a reason.

## Safety and limitations

- This module performs no web crawling, external search, email, messaging, publication, or paid API calls.
- No source connector is configured; discovery must be added as a separate adapter with source attribution, rate limits, legal review, and cost accounting.
- The score is deterministic and explainable; it does not claim to be an AI reasoning engine.
- The `/costs` endpoint summarizes the search-run ledger, which is initially empty.
- Contact data is not validated as deliverable and must not be treated as consent to outreach.
- Existing dashboard authentication protects every endpoint.
- Add migrations or schema versioning before production deployments with shared multi-process database access.

## Next build steps

1. Add a controlled source-adapter interface and search-run ledger writes.
2. Build company research ingestion with provenance and freshness tracking.
3. Add a website scanner that stores auditable findings rather than unsupported scores.
4. Expand the rules engine with cohort definitions, reason codes, and human review queues.
5. Add dashboard UI for Global Leads, observations, and decision explanations.
6. Add tests for provider failures, rate limits, data retention, and cost caps before connecting live sources.
