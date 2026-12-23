"""Admission Copilot settings. Secrets and switches come from the environment, never the repo.

Production is the default: DJANGO_DEBUG=0 and DEMO_MODE=0. Local development sets DJANGO_DEBUG=1 (which turns DEMO_MODE
on) to get the simulated identity service, console SMS and on-screen OTP. See .env.example.
"""
import base64
import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = "test" in sys.argv


def _load_dotenv(path):
    """KEY=VALUE lines from .env; real environment variables win. Skipped under tests so they stay self-contained."""
    if TESTING or not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if value and value[0] in "\"'" and value.count(value[0]) >= 2:
            value = value[1:value.index(value[0], 1)]
        else:
            value = re.split(r"\s+#", value)[0].strip()
        os.environ.setdefault(key.strip(), value)


_load_dotenv(BASE_DIR / ".env")


def env_bool(name, default):
    return os.environ.get(name, "1" if default else "0").lower() in ("1", "true", "yes")


DEBUG = env_bool("DJANGO_DEBUG", False)
# DEMO_MODE switches on simulations. It must be off in production.
DEMO_MODE = env_bool("DEMO_MODE", DEBUG)
if DEMO_MODE and not DEBUG and not TESTING:
    raise RuntimeError("DEMO_MODE must not be enabled when DJANGO_DEBUG=0")

# PU submission. There is no live value: we have no permission from PU, so nothing is ever sent to PU's portal.
# "mock" talks to the local mock portal with test data and is allowed only in DEMO_MODE; real students use the guided data pack.
PU_SUBMISSION_BACKEND = os.environ.get("PU_SUBMISSION_BACKEND", "mock" if DEMO_MODE else "disabled")  # disabled | mock
if PU_SUBMISSION_BACKEND not in ("disabled", "mock"):
    raise RuntimeError("PU_SUBMISSION_BACKEND must be 'disabled' or 'mock'; live submission does not exist")
if PU_SUBMISSION_BACKEND == "mock" and not DEMO_MODE and not TESTING:
    raise RuntimeError("PU_SUBMISSION_BACKEND=mock needs DEMO_MODE=1; mock submission must never run in production")

SHOW_DEV_OTP = env_bool("SHOW_DEV_OTP", DEMO_MODE)  # returns the OTP in the API response; demo only
ALLOW_UNVERIFIED_IDENTITY = env_bool("ALLOW_UNVERIFIED_IDENTITY", DEMO_MODE)  # lets unknown CNICs self-declare; demo only
LOCKOUT_ENABLED = env_bool("LOCKOUT_ENABLED", not DEMO_MODE)  # E1: 3 failed CNIC tries, then 30 minutes
IDENTITY_BACKEND = os.environ.get("IDENTITY_BACKEND", "mock" if DEMO_MODE else "none")  # mock | none (real NADRA client TBD)
SMS_BACKEND = os.environ.get("SMS_BACKEND", "console" if DEMO_MODE else "none")  # console | twilio | none

# Guards: simulated services can never be switched on in production.
if not DEMO_MODE and not TESTING and (IDENTITY_BACKEND == "mock" or SMS_BACKEND == "console"):
    raise RuntimeError("IDENTITY_BACKEND=mock and SMS_BACKEND=console are demo-only; they fake success.")
# Identity for the pilot: NADRA (IDENTITY_BACKEND=nadra, once a client exists), self-declared (IDENTITY_BACKEND=none plus
# ALLOW_UNVERIFIED_IDENTITY=1), or both (NADRA first, self-declared when NADRA does not know the CNIC). With neither, signup returns 503.

# Rate limits: (max requests, window in seconds). Counted in the database so they hold across gunicorn workers.
RATE_LIMIT_ENABLED = env_bool("RATE_LIMIT_ENABLED", not TESTING)
RATE_LIMITS = {
    "consent_ip": (20, 600),     # consent and guardian-OTP requests per client address
    "cnic_ip": (15, 600),        # CNIC checks per client address
    "cnic_target": (6, 3600),    # CNIC checks per CNIC, whoever asks
    "otp_ip": (30, 600),         # code entries per client address
    "resend_ip": (10, 600),      # resend requests per client address
    "sms_mobile": (5, 3600),     # SMS codes sent to one mobile number (student or guardian)
    "chat_user": (30, 600),      # chatbot questions per signed-in student
}

# Chatbot (D5). "retrieval" (default) answers from verified catalog rows and needs no key. "llm" only rephrases those rows and
# needs a provider registered in api/chatbot.py PROVIDERS (none yet): until then it answers 503, never silently falls back.
CHATBOT_BACKEND = os.environ.get("CHATBOT_BACKEND", "retrieval")
CHATBOT_LLM_PROVIDER = os.environ.get("CHATBOT_LLM_PROVIDER", "")
CHATBOT_MAX_QUESTION = 1000

# This platform serves one university. Rows of any other university stay in the database but never reach students, the API or the chatbot.
PLATFORM_UNIVERSITY = "University of the Punjab"
CHATBOT_MAX_FACTS = 8

# Uploaded result cards: private folder (never under static/media), encrypted, size-limited.
PRIVATE_STORAGE_ROOT = Path(os.environ.get("PRIVATE_STORAGE_ROOT", BASE_DIR / "private_storage"))
RESULT_CARD_MAX_BYTES = int(os.environ.get("RESULT_CARD_MAX_BYTES", 5 * 1024 * 1024))

# Chance model (D4.1). Thresholds are lower bounds in percent for Safe, Likely, Reach; below the last is Unlikely.
CHANCE_THRESHOLDS = tuple(float(x) for x in os.environ.get("CHANCE_THRESHOLDS", "75,50,25").split(","))
if len(CHANCE_THRESHOLDS) != 3 or not 0 < CHANCE_THRESHOLDS[2] < CHANCE_THRESHOLDS[1] < CHANCE_THRESHOLDS[0] < 100:
    raise RuntimeError("CHANCE_THRESHOLDS must be three descending percentages between 0 and 100, e.g. 75,50,25")
CHANCE_MIN_TRAIN_FORECASTS = int(os.environ.get("CHANCE_MIN_TRAIN_FORECASTS", "30"))  # past forecasts needed to train
CHANCE_MIN_HOLDOUT_PROGRAMS = int(os.environ.get("CHANCE_MIN_HOLDOUT_PROGRAMS", "10"))  # programs needed to test on the latest year
CHANCE_MAX_ECE = float(os.environ.get("CHANCE_MAX_ECE", "0.10"))  # a fit that is less reliable than this is not served
# Recommendation score (D4.2) = chance weight x chance + interest weight x interest fit. They must add up to 1; the expert panel can
# change them here (see `manage.py recommend_sensitivity` for what a change does to the rankings).
RECOMMEND_WEIGHT_CHANCE = float(os.environ.get("RECOMMEND_WEIGHT_CHANCE", "0.6"))
RECOMMEND_WEIGHT_FIT = float(os.environ.get("RECOMMEND_WEIGHT_FIT", "0.4"))
if not (0 <= RECOMMEND_WEIGHT_CHANCE <= 1 and 0 <= RECOMMEND_WEIGHT_FIT <= 1) or abs(RECOMMEND_WEIGHT_CHANCE + RECOMMEND_WEIGHT_FIT - 1) > 1e-9:
    raise RuntimeError("RECOMMEND_WEIGHT_CHANCE and RECOMMEND_WEIGHT_FIT must each be between 0 and 1 and add up to 1 "
                       f"(they add up to {RECOMMEND_WEIGHT_CHANCE + RECOMMEND_WEIGHT_FIT:g}).")
READINESS_CACHE_SECONDS = 0 if TESTING else 30  # how long /config may reuse the readiness result
CHANCE_SIGMA_FLOOR = float(os.environ.get("CHANCE_SIGMA_FLOOR", "1.0"))  # merit points; stops over-confidence on small samples
CHANCE_MAX_STALE_YEARS = int(os.environ.get("CHANCE_MAX_STALE_YEARS", "2"))  # no chance if a program's newest merit is older
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM = os.environ.get("TWILIO_FROM", "")  # a Twilio number or messaging service sender id

_insecure_ok = DEBUG or TESTING
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or ("dev-only-insecure-key" if _insecure_ok else None)
if not SECRET_KEY:
    raise RuntimeError("Set DJANGO_SECRET_KEY")

# 32 random bytes, base64. Used for AES-256-GCM field encryption and HMAC lookup hashes.
# Losing this key makes every stored CNIC/phone unreadable; back it up outside the database.
_key = os.environ.get("FIELD_ENCRYPTION_KEY") or (base64.b64encode(b"\x00" * 32).decode() if _insecure_ok else None)
if not _key:
    raise RuntimeError("Set FIELD_ENCRYPTION_KEY (base64 of 32 random bytes)")
FIELD_ENCRYPTION_KEY = base64.b64decode(_key)
if len(FIELD_ENCRYPTION_KEY) != 32:
    raise RuntimeError("FIELD_ENCRYPTION_KEY must decode to exactly 32 bytes")

ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

BEHIND_PROXY = env_bool("BEHIND_PROXY", False)  # a reverse proxy we control terminates TLS and sets X-Forwarded-*

if not DEBUG:
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not TESTING)
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    if BEHIND_PROXY:  # TLS terminated by Nginx / a platform router
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "accounts",
    "results",
    "catalog",
    "applications",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


def _pg(prefix):
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ[prefix + "NAME"], "USER": os.environ[prefix + "USER"], "PASSWORD": os.environ[prefix + "PASSWORD"],
        "HOST": os.environ.get(prefix + "HOST", "localhost"), "PORT": os.environ.get(prefix + "PORT", "5432"),
        "CONN_MAX_AGE": 60,
        "OPTIONS": {"sslmode": os.environ.get(prefix + "SSLMODE", "prefer")},
    }


# PostgreSQL is the target. SQLite is only a convenience for quick local runs.
if os.environ.get("DB_ENGINE") == "postgres":
    DATABASES = {"default": _pg("DB_")}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": os.environ.get("SQLITE_PATH", BASE_DIR / "db.sqlite3")}}

# The gazette parser's Supabase Postgres (student_results). Read-only; Django never migrates it.
# Supabase needs GAZETTE_DB_SSLMODE=require; use a database role that can only SELECT on student_results.
if os.environ.get("GAZETTE_DB_HOST") and not DEMO_MODE:  # a demo never reads the real gazette; seed_demo builds a stand-in table
    DATABASES["gazette"] = _pg("GAZETTE_DB_")
DATABASE_ROUTERS = ["results.routers.GazetteRouter"]

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Karachi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"redacted": {"()": "config.logging_redact.RedactingFormatter", "format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "redacted"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
