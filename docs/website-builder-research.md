# Website Builder Research and Integration Decision

This document records an initial source-code and license review for adding a real website creation studio to Sellbird. It is a decision record, not a claim that the editor has already been integrated.

## Product requirement

A website must be a first-class deliverable owned by an agency project and client. The operator must be able to create pages visually, edit content and styles, preview responsive layouts, save drafts, restore prior versions, export a build, and request approval. Publishing to a live domain must remain a separate, explicit, human-approved operation.

## GitHub projects reviewed

### 1. GrapesJS — recommended editor foundation

- Repository: https://github.com/GrapesJS/grapesjs
- License: BSD 3-Clause (per the upstream repository README).
- The project describes itself as an open-source web-builder framework intended for creating HTML templates.
- Its documented feature set includes blocks, style management, layer management, code viewing, asset management, local/remote storage, and plugins.
- It supports an embeddable editor initialized into a DOM container, which fits Sellbird's existing server-rendered HTML/vanilla-JavaScript dashboard better than adopting a full React application.
- The upstream Storage Manager persists a structured project JSON object. The documentation explicitly recommends relying on that JSON to reload a project, rather than treating exported HTML/CSS as the editor's persistence format.
- Documentation: https://grapesjs.com/docs/getting-started.html
- Storage documentation: https://grapesjs.com/docs/modules/Storage.html

**Decision:** Use GrapesJS core as the leading candidate for the embedded visual editor, subject to a pinned-version integration spike, security review, accessibility review, and dependency/license verification. Do not use a hosted Studio SDK or assume paid services are required.

### 2. Webstudio — strong standalone alternative, not the first integration choice

- Repository: https://github.com/webstudio-is/webstudio
- License: AGPL-3.0-or-later for the core; its README identifies an optional animation package with a separate proprietary EULA.
- It is a substantial open-source visual development platform and supports self-hosting.
- It is a better candidate if Sellbird later chooses to operate a separate website-building service, but embedding and maintaining the whole platform would add a large runtime, deployment, and licensing surface.

**Decision:** Do not embed or vendor Webstudio into the current Python dashboard in the first iteration. Re-evaluate only if the product needs a separate full visual-development environment and the AGPL obligations are acceptable.

### 3. Craft.js — flexible React editor framework

- Repository: https://github.com/prevwong/craft.js
- License: MIT.
- Its README describes a React-first set of building blocks for implementing a custom page editor, including drag-and-drop and editable components.
- It is not a ready-made complete website builder. Sellbird would need to build most of the editor interface, components, persistence, export, and publishing pipeline itself.

**Decision:** Keep as a fallback if the product later adopts React and needs a deeply custom editor. It is not the shortest safe path for the current dashboard.

### 4. Payload CMS — possible later content-management layer

- Repository: https://github.com/payloadcms/payload
- It is a Next.js-native open-source CMS and application framework.
- It would introduce a separate JavaScript/Next.js application architecture and is not required to deliver the first local website builder.

**Decision:** Do not add Payload to the current Python/SQLite core. Revisit only if client-facing content management becomes a separate product requirement.

## Proposed Sellbird architecture

1. **Client and project ownership:** each website belongs to exactly one agency project, and each project belongs to one agency client. Do not create a parallel CRM identity.
2. **Website record:** store project association, site name, slug, lifecycle state, primary locale, and timestamps.
3. **Versioned website artifact:** each saved draft stores the complete GrapesJS project JSON, a monotonically increasing version, creator/source metadata, and a human-readable change note. JSON is the editable source of truth.
4. **Generated output:** derive HTML/CSS and static assets from a selected saved version. Treat these as build outputs, never as the only editable source.
5. **Preview:** render a local preview from a draft/build in a restrictive sandbox. Do not execute arbitrary customer scripts in the dashboard's privileged origin.
6. **Assets:** store uploaded images and fonts under a website/project-scoped asset directory; validate type and size, generate safe names, and prevent path traversal.
7. **Approval gate:** record approval against an exact website version and build hash. Any later edit invalidates that approval.
8. **Publishing adapter:** initially disabled and absent from the default workflow. Later support explicit preview/staging and provider adapters, but require a separate confirmation for every production publish or rollback.
9. **AI generation:** AI may create an initial draft from an approved brief and brand assets. Generated output remains a draft and must be reviewed; never publish automatically.
10. **Cost control:** keep the editor and storage local-first. Make paid hosting, domains, image APIs, and model providers optional, with cost disclosure before use.

## Implementation sequence

- [ ] Add website and website-version data models linked to agency projects.
- [ ] Add SQLite migration and protected local API for creating/listing/updating website drafts and versions.
- [ ] Add a project-level Websites screen in the dashboard.
- [ ] Pin GrapesJS core to 0.23.9 and vendor/install it locally; do not depend on an unpinned CDN at runtime.
- [ ] Add a visual editor shell with a controlled local save/load adapter using project JSON.
- [ ] Add version history and restore-as-new-version (never overwrite history).
- [ ] Add safe preview and HTML/CSS export from a selected version.
- [ ] Add fictional-data tests for project isolation, version ordering, invalid payloads, and approval invalidation.
- [ ] Add a publishing adapter only after the draft/preview/version workflow is tested and reviewed.

## Security and governance requirements

- No customer credentials or provider secrets in website JSON, HTML, CSS, source control, or ordinary logs.
- Escape and validate metadata; treat uploaded assets and generated markup as untrusted.
- Never render a draft with access to the dashboard token or privileged application APIs.
- No external network calls, client contact, bookings, purchases, or production deployment as a side effect of saving or previewing.
- Publishing, domain changes, DNS changes, and live-site edits require explicit human confirmation.
- Keep tests and examples entirely fictional.


## Additional agency-platform comparison (2026-12-18)

A further review considered Primo because its upstream project explicitly targets
client-editable websites and describes multiple client sites managed from one
dashboard, with a domain connected to each site. It is MIT-licensed and
self-hostable. This makes it a useful reference for the client-facing editing
and multi-site operating model, but its Svelte/PocketBase-oriented application
is not a drop-in component for Sellbird's existing Python/FastAPI and
vanilla-JavaScript dashboard.

- Primo repository: https://github.com/primocms/primo
- Payload repository: https://github.com/payloadcms/payload
- GrapesJS repository: https://github.com/GrapesJS/grapesjs

Payload remains a possible future content-management layer, but adopting its
Next.js application architecture now would create a second application stack.
GrapesJS remains the preferred embedded editing engine for the first
integration because it is a framework intended to be embedded in an existing
CMS/application. Primo is a strong product/workflow reference, not a dependency
we should copy wholesale. Re-check upstream release versions and exact license
notices before pinning or vendoring any code.

## Required customer website product (not just an internal draft register)

The intended customer outcome is that each agency client receives an actual,
independent business website, not merely a record in the Sellbird dashboard.
The agency operator should be able to create and maintain many client sites
from one Sellbird workspace. Each site must have its own pages, assets,
branding, SEO metadata, preview URL, version history, approval state and
production domain configuration. A client-facing portal/editor can be added
later with strict client-scoped authorization; the initial operator studio
must not expose another client's records.

A complete delivery lifecycle is:

1. Create a site from a client/project brief and an industry template.
2. Generate editable pages and copy as a draft; AI output is never published
   automatically.
3. Edit pages visually, manage assets, and preview desktop/tablet/mobile.
4. Save immutable versions and restore an older version as a new version.
5. Export a static build and run validation (links, metadata, asset references,
   responsive checks and basic accessibility checks).
6. Share a review-only preview with the client and record approval against the
   exact version/build hash.
7. Configure a customer-owned domain and publish only after explicit operator
   approval; DNS changes and hosting costs must be disclosed and confirmed.
8. Support later edits, re-approval, rollback and a clear site handover/export.

### Multi-client isolation requirements

- A website is owned by one project; a project belongs to one agency client.
- Every website, version, asset, preview token, approval and deployment record
  must be scoped through that ownership chain.
- Never trust a client_id supplied by the browser when it can be derived from
  the website/project relationship.
- Use opaque identifiers, authorization checks on every read/write route,
  safe asset paths, upload type/size limits and short-lived preview access.
- Render customer HTML in an isolated origin/sandbox without dashboard cookies
  or bearer tokens. Never execute arbitrary site scripts in the dashboard
  origin.
- A changed version invalidates approval of an earlier version.
- Production publishing, domain/DNS changes and rollback remain separate
  explicit approval-gated actions.

### Revised implementation sequence

- [x] Website and immutable website-version records linked to projects.
- [x] Local draft APIs and dashboard register for website records/history.
- [x] Add a pinned GrapesJS dependency and local asset-vendoring script (no runtime CDN dependency).
- [x] Add the embedded editor shell, draft loading, version saving, responsive device widths and standalone HTML export.
- [x] Add editable starter-page structures for general business, real estate, consulting and dental clinic sites.
- [x] Add page creation/switching and export all pages as a static ZIP package.
- [x] Persist and reload GrapesJS project JSON through immutable website versions; never use HTML/CSS export as the sole editable source.
- [ ] Add page management, reusable industry templates, responsive preview,
      safe asset management and restore-as-new-version.
- [ ] Add static build/export and automated preflight validation.
- [ ] Add version-bound client review/approval records and a review-only URL.
- [ ] Add a separate, disabled-by-default publishing adapter and domain setup.
- [ ] Add client portal access only after authorization and tenant-isolation
      tests are in place.

## Current verified implementation boundary

The current branch has the website metadata/version tables, model validation,
protected local draft endpoints and a dashboard list/create/history screen.
The branch now contains the GrapesJS editor integration code, but the pinned
browser bundles must first be installed locally with the commands in
sellbird/web/README.md. The editor code has not yet been exercised in a browser.
Starter templates for general business, real estate, consulting and dental
clinic sites are available. An optional local-Ollama brief generator creates a
four-page editable draft from structured business details; it does not call a
hosted model API. Multi-page static ZIP export is available from the editor. A basic local,
client-scoped asset library now supports PNG/JPEG/WEBP/PDF upload and authenticated
download; direct integration with the GrapesJS Asset Manager is still pending.
Customer review portal, custom-domain routing, hosting adapter and production
publishing remain unimplemented. A draft record or local export is not a live
customer website. No customer site has been published.
