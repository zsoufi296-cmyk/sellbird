# Open-source tooling decisions for AI Business System

This document records the tools evaluated for the zero-dollar, local-first architecture. A repository being public on GitHub does not automatically mean it is OSI open source, free for every commercial use, safe to run against arbitrary websites, or suitable as a core dependency.

## Website audit engine

### Selected for a later isolated worker: GoogleChrome/Lighthouse
- Repository: https://github.com/GoogleChrome/lighthouse
- License: Apache-2.0.
- Purpose: browser-based audits for performance, accessibility, SEO and best practices, with real browser measurements.
- Why not embedded in the current scanner: Lighthouse launches a browser and loads page resources. It must run behind a separate worker/container network policy, with the same public-IP/redirect restrictions, resource/time limits and robots policy. It is not safe to treat it as a simple in-process HTML parser.
- Current implementation: the lightweight scanner remains the first-pass metadata/HTML audit. It does not claim Core Web Vitals or Lighthouse scores.

## Workflow orchestration

### Optional: n8n
- Repository: https://github.com/n8n-io/n8n
- License: Sustainable Use License / n8n Enterprise License (fair-code; not a conventional OSI open-source license).
- Purpose: orchestrate multi-step workflows and integrations after the core API and safety gates are stable.
- Decision: keep Python/FastAPI and SQLite as the source of truth. n8n can later call narrow, permissioned Sellbird APIs. It must not own lead identity, evidence, scoring or approval state.
- Budget/licensing: self-hosting is not the same as unrestricted SaaS embedding. Review the Community License terms before any customer-facing or multi-tenant use.

## Website builder

### Existing choice: GrapesJS
- Repository: https://github.com/GrapesJS/grapesjs
- Existing integration: vendored browser editor for client website drafts and ZIP export.
- Decision: reuse this editor rather than add another page-builder framework. Prospect demo editing still needs a safe adapter to the prospect-demo version API.

## Local copy generation

### Existing choice: Ollama
- Local loopback only; no hosted model provider is called by the prospect demo generator.
- Model license is model-specific. Before commercial use, verify the selected model's license and attribution/redistribution requirements.
- Treat all prospect/company text as untrusted data. The generator prompt explicitly ignores embedded instructions; preview rendering independently allow-lists tags and attributes.

## Rejected for core integration at this stage

- Third-party audit CLIs that require hosted paid model APIs are not part of the $0 baseline.
- Any browser crawler that cannot run behind a strict egress policy is not allowed to scan arbitrary prospect URLs.
- No new workflow engine or agent framework is introduced before the five-agent responsibilities and API permissions are stable.
