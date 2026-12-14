# Admission Copilot

AI-assisted admission guidance for Pakistani students after Intermediate (FYDP-DIT, University of the Punjab).
Django + PostgreSQL backend, REST API (`api/openapi.yaml`, served at `/api/docs/`), single-page client (`web/index.html`).

## Production

    cp .env.example .env        # fill in secrets; see comments in the file
    docker compose up -d --build

The stack is Django (gunicorn) + PostgreSQL 16. Put HTTPS in front (Nginx / Render / Railway) and set `BEHIND_PROXY=1`.
Health: `GET /healthz`. The app refuses to start without `DJANGO_SECRET_KEY` and `FIELD_ENCRYPTION_KEY`.
**Back up `FIELD_ENCRYPTION_KEY` outside the database**: without it, stored CNICs and phone numbers are unrecoverable.

What production needs that this repo cannot provide:

| Need | Setting | Without it |
|---|---|---|
| SMS provider (Twilio) | `SMS_BACKEND=twilio`, `TWILIO_*` | signup returns 503 |
| NADRA identity service (needs an agreement with NADRA) | a client class in `api/identity.py`, `IDENTITY_BACKEND` | signup returns 503 |
| Gazette database (your parser's Supabase) | `GAZETTE_DB_*` (read-only role, `sslmode=require`) | result lookup returns 503 |
| Real university data (D3.1) | `python manage.py import_catalog --dir <folder>` or admin > Universities > Import from CSV; see `catalog/csv_templates/GUIDE.md` | no programs are shown |

Built: grounded chatbot in retrieval-only mode (D5; a language-model provider is not connected, see `docs/chatbot_providers.md`), guided-mode data pack (D6.3: PDF and JSON for submitting by hand), configurable recommendation weights with `manage.py recommend_sensitivity` (D4.2), per-subject gap-year plan (D4.3).
Not built yet: automatic submission to any university (needs written permission), the calibrated chance model's real data (import merits for 15+ programs with 3+ years each), verified required-documents lists (`docs/proposal_required_documents.md`). See `docs/known_limits.md`.

## Development

    .\dev.ps1        # DJANGO_DEBUG=1 turns on DEMO_MODE: simulated identity, console SMS, on-screen OTP, placeholder catalog

Tests: `python manage.py test` (CI runs them on PostgreSQL 16, see `.github/workflows/ci.yml`).
`seed_demo` and every simulation refuse to run unless `DEMO_MODE=1`, and `DEMO_MODE` cannot be on when `DJANGO_DEBUG=0`.

## Chance model (D4.1)
`python manage.py train_chance_model [--report-dir out/]` trains on the real open-category closing merits in the catalog, hides the
latest year, predicts it from earlier years, and stores the fit with accuracy, Brier score and a reliability curve. It needs
`CHANCE_MIN_TRAIN_FORECASTS` (default 30) past forecasts and `CHANCE_MIN_HOLDOUT_PROGRAMS` (default 10) programs with the latest year.
With no usable real fit, production shows no chances (it never guesses). `--synthetic` (demo mode only, run by `seed_demo`) trains on
generated data that is never served outside `DEMO_MODE`. Thresholds: `CHANCE_THRESHOLDS=75,50,25`.

## Identity, guardian consent, rate limits and result cards
- **Identity** (no default is chosen for you): `IDENTITY_BACKEND=none` + `ALLOW_UNVERIFIED_IDENTITY=1` = self-declared (labelled unverified); `IDENTITY_BACKEND=nadra` = NADRA only (503 until the client exists); both together = NADRA first, self-declared if NADRA does not know the CNIC. With neither set, signup returns 503. `mock` and the console SMS are refused outside demo mode.
- **Under 18** (judged from the identity's date of birth): a parent or guardian must confirm by OTP before the student can sign up or apply.
- **Rate limits** on consent, CNIC check, OTP entry/resend and SMS sends per mobile: `RATE_LIMITS` in `config/settings.py`. Behind Nginx set `BEHIND_PROXY=1` and make Nginx overwrite `X-Forwarded-For`.
- **Result cards** (PDF/JPG/PNG, `RESULT_CARD_MAX_BYTES`): stored AES-256-GCM encrypted under `PRIVATE_STORAGE_ROOT` (a private folder or Docker volume, never served). Deleted with the result or the account. Reviewers download from the Django admin. Back the folder up with `FIELD_ENCRYPTION_KEY`: without the key the files cannot be opened.
- Parser output spec: `docs/gazette_parser_contract.md`.

