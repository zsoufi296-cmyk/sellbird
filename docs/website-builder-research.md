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

## Current status

Research and the initial architecture decision are documented. No editor dependency has been installed, no website has been created or published, and no deployment credentials or providers have been configured. The next implementation slice is the website/version data model and local draft API, followed by the editor integration spike.
