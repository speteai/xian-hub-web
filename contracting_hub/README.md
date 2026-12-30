# contracting_hub

## Purpose

This package is Xian Hub: the website, the catalog API, the domain services behind both,
persistence, linting and source-only Playground links.

## Contents

- `app.py` — the FastAPI application: website, static files and catalog API on one port.
- `web/` — the website.
  - `public.py`, `account.py`, `admin.py` — one function per page or form.
  - `session.py` — who is signed in, cookies, page guards and the protection of forms.
  - `render.py`, `labels.py`, `code.py`, `shelves.py` — templates, words, highlighted
    code and the lists of the start page.
  - `templates/` — Jinja2 templates; `parts.html`, `catalog.html`, `account.html` and
    `admin_parts.html` hold the shared pieces.
  - `static/` — `hub.css`, `hub.js`, fonts and the favicon.
- `api.py` — the read-only catalog API.
- `services/` — domain services for catalog, ratings, source imports, and
  curation workflows.
- `repositories/` — SQLite/FTS5-backed persistence for the services layer.
- `models/` — database models; schema changes go through `../migrations/`.
- `integrations/` — adapters for `xian-linter` and browser Playground links.
- `config.py`, `database.py`, `utils/` — settings, database sessions and helpers.

## Notes

- Contract versions are stored append-only; do not mutate published catalog
  rows outside the service layer.
- Product-scale systems should be modeled as package -> release -> artifact
  records, with package-release artifacts linking back to immutable contract
  versions. Importers should verify pinned owner-repo manifests before writing
  those records.
- Schema changes need an Alembic migration under `../migrations/`; run
  `uv run alembic upgrade head` rather than editing the database directly.

- A form posts, the server acts and answers with a redirect. A refused form comes back
  with status 422, the typed values and each error at its field.
- Every page works without `hub.js`, except the pages behind a mailed link: only a script
  can read the part of an address that is never sent to a server.

## Next

- Follow a page from its function in `web/` through `services/` and `repositories/`
  to see the layering.
