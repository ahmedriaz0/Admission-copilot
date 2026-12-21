"""Is the app ready to run for real students? Reports names and states only, never a secret value.

Every probe that reads a table runs inside its own savepoint (transaction.atomic). On PostgreSQL a failed query aborts the whole
surrounding transaction, so without the savepoint one missing table would break every later query in the same request or test.

Used by `python manage.py check_readiness` (everything) and by GET /api/v1/config (the cheap student-facing subset)."""
import os
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection, router, transaction
from django.db.migrations.executor import MigrationExecutor

OK, WARN, MISSING = "ok", "warn", "missing"
# What a student can notice, by code. The UI turns each into a plain sentence.
STUDENT_CODES = ("identity", "sms", "catalog", "gazette", "chance_model")


def _c(code, state, detail, student=False):
    return {"code": code, "state": state, "detail": detail, "student": student}


def settings_checks():
    out = []
    out.append(_c("secret_key", MISSING if settings.SECRET_KEY == "dev-only-insecure-key" else OK,
                  "DJANGO_SECRET_KEY is the built-in development key" if settings.SECRET_KEY == "dev-only-insecure-key" else "DJANGO_SECRET_KEY is set"))
    zero = settings.FIELD_ENCRYPTION_KEY == b"\x00" * 32
    out.append(_c("encryption_key", MISSING if zero else OK, "FIELD_ENCRYPTION_KEY is the built-in all-zero development key" if zero else "FIELD_ENCRYPTION_KEY is set"))
    out.append(_c("debug", WARN if settings.DEBUG else OK, "DJANGO_DEBUG is on (fine for a local run, never in production)" if settings.DEBUG else "DJANGO_DEBUG is off"))
    out.append(_c("demo_mode", MISSING if settings.DEMO_MODE else OK, "DEMO_MODE is on: simulations and placeholder data are active" if settings.DEMO_MODE else "DEMO_MODE is off"))
    hosts = settings.ALLOWED_HOSTS
    bad = [h for h in hosts if "yourdomain" in h or "example" in h]
    local_only = set(hosts) <= {"localhost", "127.0.0.1", "[::1]"}
    out.append(_c("allowed_hosts", MISSING if bad else WARN if local_only and not settings.DEBUG else OK,
                  "DJANGO_ALLOWED_HOSTS still holds a placeholder name" if bad else
                  "DJANGO_ALLOWED_HOSTS is only localhost" if local_only else "DJANGO_ALLOWED_HOSTS names a real host"))
    pg = connection.vendor == "postgresql"
    out.append(_c("database", OK if pg else WARN, "PostgreSQL" if pg else f"{connection.vendor} (acceptable for a local run only)"))
    if not settings.DEBUG:
        out.append(_c("https", OK if settings.SECURE_SSL_REDIRECT else MISSING, "HTTPS redirect is on" if settings.SECURE_SSL_REDIRECT else "SECURE_SSL_REDIRECT is off"))
        out.append(_c("proxy", OK if settings.BEHIND_PROXY else WARN,
                      "BEHIND_PROXY is on (client IPs come from the proxy header)" if settings.BEHIND_PROXY
                      else "BEHIND_PROXY is off: behind Nginx every visitor would share one rate limit"))
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    try:
        root.mkdir(parents=True, exist_ok=True)
        ok = os.access(root, os.W_OK)
    except OSError:
        ok = False
    out.append(_c("card_storage", OK if ok else MISSING, "PRIVATE_STORAGE_ROOT exists and is writable" if ok else "PRIVATE_STORAGE_ROOT cannot be created or written"))
    out.append(_c("rate_limit", OK if settings.RATE_LIMIT_ENABLED else MISSING, "rate limiting is on" if settings.RATE_LIMIT_ENABLED else "RATE_LIMIT_ENABLED is off"))
    return out


def migrations_check():
    try:
        with transaction.atomic():
            ex = MigrationExecutor(connection)
            pending = ex.migration_plan(ex.loader.graph.leaf_nodes())
    except DatabaseError:
        return _c("migrations", MISSING, "the database cannot be read")
    return _c("migrations", MISSING if pending else OK, f"{len(pending)} migration(s) not applied: run python manage.py migrate" if pending else "all migrations applied")


def identity_check(demo=False):
    """demo=True judges a demo run by what a demo needs: the simulated identity is the intended service there."""
    nadra, selfd = settings.IDENTITY_BACKEND == "nadra", settings.ALLOW_UNVERIFIED_IDENTITY
    if settings.IDENTITY_BACKEND == "mock" and demo:
        return _c("identity", OK, "simulated identity (demo mode only)", True)
    if settings.IDENTITY_BACKEND == "mock":
        return _c("identity", MISSING, "IDENTITY_BACKEND=mock is a simulation", True)
    if selfd:
        return _c("identity", OK, "self-declared identity (labelled unverified)" + ("; NADRA slot is configured but has no client yet" if nadra else ""), True)
    if nadra:
        return _c("identity", MISSING, "IDENTITY_BACKEND=nadra but no NADRA client exists yet", True)
    return _c("identity", MISSING, "no identity mode chosen (set ALLOW_UNVERIFIED_IDENTITY=1 for self-declared)", True)


def sms_check(demo=False):
    b = settings.SMS_BACKEND
    if b == "console" and demo:
        return _c("sms", OK, "codes are shown on screen and in the server log (demo mode only)", True)
    if b == "console":
        return _c("sms", MISSING, "SMS_BACKEND=console only logs codes (demo)", True)
    if b != "twilio":
        return _c("sms", MISSING, "SMS_BACKEND is not twilio", True)
    missing = [n for n in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM") if not getattr(settings, n, "")]
    return _c("sms", MISSING if missing else OK, f"Twilio setting(s) empty: {', '.join(missing)}" if missing else "Twilio is configured (a test message is not sent)", True)


def gazette_check():
    from results.models import StudentResult
    try:
        with transaction.atomic(using=router.db_for_read(StudentResult) or "default"):  # the gazette may be a separate connection
            StudentResult.objects.values("id")[:1].exists()
        return _c("gazette", OK, "the gazette results table can be read", True)
    except DatabaseError:
        return _c("gazette", MISSING, "the gazette database cannot be reached or has no student_results table (students can still enter marks by hand)", True)


def catalog_checks(demo=False):
    with transaction.atomic():
        return _catalog_checks(demo)


def _catalog_checks(demo):
    """demo=True also counts the placeholder rows and the synthetic chance model, because that is what a demo run shows."""
    from catalog import chance
    from catalog.models import ChanceModelFit, Merit, Program, University
    from django.conf import settings
    skip = {"name": settings.PLATFORM_UNIVERSITY, **({} if demo else {"is_demo": False})}  # PU only
    unis = University.objects.filter(**skip).count()
    progs = Program.objects.filter(**{"university__" + k: v for k, v in skip.items()}).count()
    merits = Merit.objects.filter(**{"program__university__" + k: v for k, v in skip.items()}).count()
    series = {}  # the same series train_chance_model uses: open merits per program and year
    for pid, y, m in Merit.objects.filter(category="open", **{"program__university__" + k: v for k, v in skip.items()}).values_list("program_id", "year", "closing_merit"):
        series.setdefault(pid, {})[y] = float(m)
    yrs = sorted({y for by_year in series.values() for y in by_year})
    train = len(chance.forecast_rows(series, max_target=yrs[-2])) if len(yrs) >= 2 else 0  # a program with N years gives N-2 of these
    test = sum(r["target"] == yrs[-1] for r in chance.forecast_rows(series)) if yrs else 0
    need_train, need_test = settings.CHANCE_MIN_TRAIN_FORECASTS, settings.CHANCE_MIN_HOLDOUT_PROGRAMS
    depth_ok = len(yrs) >= 3 and train >= need_train and test >= need_test
    out = [_c("catalog", OK if unis and progs else MISSING, f"{unis} universities, {progs} programs, {merits} merits ({'demo rows included' if demo else 'real, non-demo'})" if unis and progs
              else "no universities and programs yet: run seed_demo" if demo else "no real universities and programs imported yet (see catalog/csv_templates/GUIDE.md)", True),
           _c("merit_depth", OK if depth_ok else MISSING,
               f"{train} of {need_train} past forecasts, {test} of {need_test} test programs, {len(yrs)} of 3 merit years "
               "(a program with N years gives N-2 forecasts: about 30 programs x 3 years or 15 programs x 4 years)")]
    fit = ChanceModelFit.objects.filter(usable=True, **({} if demo else {"data_source": "real"})).first()
    out.append(_c("chance_model", OK if fit else MISSING, ("a chance model is trained (synthetic data is allowed in demo mode)" if demo else "a real chance model is trained") if fit else ("no chance model yet: run train_chance_model --synthetic" if demo else "no real chance model yet: chances and recommendations return 503"), True))
    return out


def key_matches_data():
    """The strongest check that the key and the data belong together: open one encrypted value and one stored card."""
    from accounts.models import User
    from results.models import ResultCard
    from results import storage
    try:
        with transaction.atomic():
            if User.objects.exclude(cnic_enc=None).exists() is False and not ResultCard.objects.exists():
                return _c("key_matches_data", OK, "nothing encrypted yet to test against")
            u = User.objects.exclude(cnic_enc=None).first()
            if u:
                u.cnic_enc  # decrypts on load
            c = ResultCard.objects.first()
            if c:
                storage.load(c.storage_name)
    except Exception:
        return _c("key_matches_data", MISSING, "FIELD_ENCRYPTION_KEY / PRIVATE_STORAGE_ROOT do not open the stored data: wrong key, or the key and the data come from different backups")
    return _c("key_matches_data", OK, "the encryption key opens the stored data")


def full_report():
    out = settings_checks() + [migrations_check(), identity_check(), sms_check(), gazette_check()]  # gazette_check never raises
    try:
        out += catalog_checks()
    except DatabaseError:
        out.append(_c("database_read", MISSING, "tables could not be read (run migrate)"))
    out.append(key_matches_data())  # never raises
    return out


def student_not_ready():
    """Codes of things a student would run into. Cheap enough for /config; the slow ones are cached briefly."""
    def compute():
        demo = settings.DEMO_MODE  # a demo run is judged by what a demo needs (simulated identity, console SMS, demo rows)
        checks = [identity_check(demo), sms_check(demo)]
        try:
            checks += [gazette_check()] + catalog_checks(demo)
        except DatabaseError:
            checks.append(_c("catalog", MISSING, "", True))
        return [c["code"] for c in checks if c["student"] and c["state"] == MISSING]
    ttl = settings.READINESS_CACHE_SECONDS
    return cache.get_or_set("student_not_ready", compute, ttl) if ttl else compute()
