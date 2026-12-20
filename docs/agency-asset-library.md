# Client asset library

## Supported files
- PNG, JPEG, WEBP and PDF only.
- Maximum file size: 8 MiB per upload.
- File type is checked from its signature, not trusted from the browser MIME type.
- SVG and arbitrary HTML are intentionally rejected.
- Each stored object receives a random server-generated filename; the original filename is metadata only.

## Storage and access
- Files are stored locally under the dashboard database directory in `agency-assets/<client-id>/`.
- Metadata is stored in the local `agency_assets` table and linked to a client and optionally a project.
- Project ownership is checked against the selected client.
- Download uses the authenticated dashboard API and sends files as attachments; no public static path is exposed.
- Files are never sent to a hosted storage service or embedded in public website builds.

## API
- GET /api/agency/assets?client_id=...&project_id=...
- POST /api/agency/assets (multipart fields: client_id, optional project_id, file)
- GET /api/agency/assets/{id}/download

The upload parser uses `python-multipart`. Tests use fictional client data and small signature-valid fixtures. The repository's GitHub Actions matrix runs the full test suite on Ubuntu, macOS and Windows with Python 3.11 and 3.12; verify the latest pull-request run before release.
