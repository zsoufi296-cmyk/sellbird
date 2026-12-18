# Sellbird dashboard website editor assets

The website studio uses the open-source GrapesJS editor. The dependency is
pinned to `0.23.9` (BSD-3-Clause) and is served locally by Sellbird; the
dashboard does not fetch editor JavaScript or CSS from a CDN at runtime.

From the repository root, run:

```bash
cd sellbird/web
npm install
npm run vendor:grapesjs
```

Then restart the Sellbird dashboard and open **Website studio → Edit website**.
The vendoring script copies only the required browser bundles (GrapesJS and
JSZip) and any GrapesJS icon fonts into `sellbird/web/vendor/`, which is
included in Python package data. Keep those
generated files in the distribution when building a wheel or installer.

The editor currently supports visual page editing, multiple pages,
desktop/tablet/mobile canvas widths, industry starter templates, immutable
project JSON version saves, and multi-page static ZIP export. It does not publish sites, configure domains, upload assets to a
customer host, or provide client logins. Those are separate delivery features
and remain disabled/unimplemented until approval, isolation and deployment
controls are implemented.

GrapesJS project JSON is the editable source of truth. ZIP export is a
delivery artifact and should not be used as the only backup. External image
URLs and form actions still need review and configuration before hosting.
