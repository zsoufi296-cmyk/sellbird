# Local-model website generation

## What it does
- Accepts a business brief: brand, industry, audience, description, services, service area and call to action.
- Uses a user-selected Ollama model running on the same computer at `127.0.0.1:11434`.
- Defaults to `qwen2.5:3b`; the user must install Ollama and pull a model separately.
- Requests structured JSON copy only, validates and length-limits the fields, then builds a four-page GrapesJS project (Home, Services, About, Contact).
- Stores the result as website version 1 in the selected agency project.

## Local setup
1. Install Ollama from its official distribution.
2. Start the Ollama service.
3. Pull a model, for example: `ollama pull qwen2.5:3b`.
4. In Sellbird Website Studio, complete the brief and choose the same installed model name.
5. Generate the draft, open it in the visual editor, and review every statement.

## Privacy and safety
- The generator hardcodes the Ollama endpoint to loopback and disables proxy use for that request. It does not call a hosted AI API.
- No API key is needed. Model download is a separate user-initiated step.
- The model receives only the brief fields entered in the form.
- Model output is reduced to plain text fields and inserted as GrapesJS text components; it is not treated as executable HTML. Missing or empty required copy fields are rejected; the generator no longer fills them with generic placeholder marketing text.
- Service names are copied from the verified brief after generation; the model cannot add or rename services. Contact links are copied from the supplied verified email/phone, not model output.
- Generated claims may be wrong. Verify services, credentials, prices and location before any future publication. Public contact links are taken only from the operator-supplied email/phone fields; the model cannot invent contact channels.
- The feature creates a local editable draft only. It does not publish, deploy, buy a domain, send a message or contact a customer.

## API
- POST /api/agency/websites/generate
- Required: project_id, website name, business name, industry, business description, at least one verified service, and at least one verified public contact email or phone number.
- Optional: audience, location, the local model name and a custom call to action.
- Returns 503 when the local Ollama service is unavailable.

Tests stub the local model call and validate draft persistence, rejection of incomplete output, rejection of briefs without verified service inputs, and the requirement for a valid public contact channel. No actual local model call or browser generation has been run in this environment.
