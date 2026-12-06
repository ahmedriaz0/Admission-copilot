# Admission Copilot

D1.1 Django schemas + JSON Schema (`schemas/`), D1.2 OpenAPI contract (`api/openapi.yaml`), and a first working
student flow: an API (`api/`) plus a single-page UI (`web/index.html`) covering the 11 steps of the user-flow document.

## Run the demo

    python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
    .venv/Scripts/python manage.py migrate
    .venv/Scripts/python manage.py seed_demo
    .venv/Scripts/python manage.py runserver

Open http://localhost:8000. Demo students are one click on step 2. API docs: `/api/docs/`. Tests: `python manage.py test`.

Everything the demo shows about universities (merits, fees, weights) is a placeholder, not official data. NADRA, SMS and
the gazette database are simulated (see the `shortcut:` notes in `api/views.py` and `api/engine.py`).

PostgreSQL: set `DB_ENGINE=postgres`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`. Set `FIELD_ENCRYPTION_KEY`
(base64 of 32 random bytes) and `DJANGO_SECRET_KEY` outside dev. `results.StudentResult` maps the gazette parser's
Supabase `student_results` table read-only.
