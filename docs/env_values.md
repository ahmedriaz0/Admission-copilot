# `.env` values: local run versus production

Names only. Never put values in this file, in a ticket or in chat. `python manage.py check_readiness` tells you which of these
are still wrong without printing any value.

Real environment variables always win over `.env`, so a deployed server can override a file.

## Demo-only things that now refuse to run outside demo mode

- `SMS_BACKEND=console` (prints codes to the log) and `IDENTITY_BACKEND=mock` (three fake people) stop the app from starting when `DEMO_MODE=0` (outside tests).
- `DEMO_MODE=1` with `DJANGO_DEBUG=0` also stops the app from starting.
- `SHOW_DEV_OTP` (the code appears in the API response) defaults to off when `DEMO_MODE=0`. Never set it in production.

## The real configuration (what you run from now on)

Both a local real run and production use `DEMO_MODE=0`, self-declared identity, Twilio SMS and imported real data.

| Name | Local real run | Production |
|---|---|---|
| `DEMO_MODE` | `0` | `0` |
| `DJANGO_DEBUG` | `1` (so http://localhost works; admin login needs it) | `0` |
| `DJANGO_SECRET_KEY` | any long random value, your own | long random value, different from local, in a secret store |
| `FIELD_ENCRYPTION_KEY` | your own key. Keep it: changing it makes stored data unreadable | production key, backed up separately (see the security checklist) |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` (**currently a placeholder `yourdomain.pk` in your `.env`**, so the server rejects localhost) | the real domain name(s) |
| `CSRF_TRUSTED_ORIGINS` | leave empty | `https://` + the real domain |
| `DB_ENGINE` | `postgres` (docker compose) or leave unset for SQLite | `postgres` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_SSLMODE` | local database | production database; `DB_SSLMODE=require` if it is not on the same private network |
| `GAZETTE_DB_HOST`, `GAZETTE_DB_NAME`, `GAZETTE_DB_USER`, `GAZETTE_DB_PASSWORD`, `GAZETTE_DB_PORT`, `GAZETTE_DB_SSLMODE` | the parser's Supabase, read-only role | same; `GAZETTE_DB_SSLMODE=require` |
| `IDENTITY_BACKEND` | `none` | `none` (NADRA slot: `nadra`, not usable yet and never a fallback) |
| `ALLOW_UNVERIFIED_IDENTITY` | `1` | `1` (this is the pilot's self-declared mode; there is no default, you must set it) |
| `SMS_BACKEND` | `twilio` (**your `.env` selects it but `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN` are empty, so signup returns 503 until you fill them**) | `twilio` |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM` | your Twilio trial or live account | live account |
| `SHOW_DEV_OTP` | unset (never `1` for a real run) | unset |
| `LOCKOUT_ENABLED` | unset (on by default) | unset |
| `RATE_LIMIT_ENABLED` | unset (on by default) | unset |
| `BEHIND_PROXY` | unset | `1` when Nginx or a platform router is in front (needed for correct client addresses and HTTPS detection) |
| `SECURE_SSL_REDIRECT` | not used while `DJANGO_DEBUG=1` | unset (on by default) |
| `SECURE_HSTS_SECONDS` | not used while `DJANGO_DEBUG=1` | leave the default (one year) once HTTPS works everywhere |
| `PRIVATE_STORAGE_ROOT` | a folder outside `web/` and `staticfiles/` (default `private_storage/` in the repo, git-ignored) | a mounted volume, backed up with the key |
| `RESULT_CARD_MAX_BYTES` | default 5 MB | default; keep Nginx `client_max_body_size` above it |
| `CHANCE_THRESHOLDS`, `CHANCE_MIN_TRAIN_FORECASTS`, `CHANCE_MIN_HOLDOUT_PROGRAMS`, `CHANCE_MAX_ECE`, `CHANCE_SIGMA_FLOOR`, `CHANCE_MAX_STALE_YEARS` | defaults (75,50,25; 30; 10; 0.10; 1.0; 2) | defaults unless the panel decides otherwise |
| `CHATBOT_BACKEND`, `CHATBOT_LLM_PROVIDER` | `retrieval` (default, no key). `llm` answers 503 until a provider is built (see `chatbot_providers.md`) | same |
| `RECOMMEND_WEIGHT_CHANCE`, `RECOMMEND_WEIGHT_FIT` | `0.6` and `0.4` (default). Must each be 0 to 1 and add up to 1, or the app refuses to start | same, unless the expert panel decides otherwise (run `manage.py recommend_sensitivity` first) |
| `LOG_LEVEL` | `INFO` | `INFO` |

## Test-only

Automated tests use override settings and ignore `.env`. Demo mode (`DEMO_MODE=1`) remains available only as a test fixture and for
the `seed_demo` command; do not use it for anything a student sees.
