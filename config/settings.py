"""Admission Copilot settings. Secrets come from the environment, never the repo."""
import base64
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Dev-only fallbacks so tests/migrations run out of the box; production must set both.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
SHOW_DEV_OTP = os.environ.get("SHOW_DEV_OTP", "1" if DEBUG else "0") == "1"  # stands in for an SMS gateway
ALLOW_UNVERIFIED_IDENTITY = os.environ.get("ALLOW_UNVERIFIED_IDENTITY", "1" if DEBUG else "0") == "1"  # demo only: lets non-demo CNICs self-declare
LOCKOUT_ENABLED = os.environ.get("LOCKOUT_ENABLED", "0" if DEBUG else "1") == "1"  # E1: 3 failed CNIC tries, then 30 minutes
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

# 32 random bytes, base64. Used for AES-256-GCM field encryption and HMAC lookup hashes.
FIELD_ENCRYPTION_KEY = base64.b64decode(
    os.environ.get("FIELD_ENCRYPTION_KEY", base64.b64encode(b"\x00" * 32).decode())
)
if not DEBUG and FIELD_ENCRYPTION_KEY == b"\x00" * 32:
    raise RuntimeError("Set FIELD_ENCRYPTION_KEY in production")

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

# SQLite by default so migrations are checkable without a server.
# DB_ENGINE=postgres uses the same models against PostgreSQL (the target).
if os.environ.get("DB_ENGINE") == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["DB_NAME"],
            "USER": os.environ["DB_USER"],
            "PASSWORD": os.environ["DB_PASSWORD"],
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "5432"),
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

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
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
