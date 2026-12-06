# Admission Copilot

D1.1: Django models, migrations and JSON Schema (see `schemas/`).

    python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
    python manage.py migrate && python manage.py test

Defaults to SQLite. For PostgreSQL set `DB_ENGINE=postgres`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`.
Set `FIELD_ENCRYPTION_KEY` (base64 of 32 random bytes) and `DJANGO_SECRET_KEY` outside dev.
`results.StudentResult` is an unmanaged, read-only mapping of the gazette parser's Supabase `student_results` table.

D1.2: `api/openapi.yaml` is the API contract. Run the server and open `/api/docs/` (ReDoc). `python manage.py test` validates it.
