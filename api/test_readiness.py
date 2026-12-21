"""check_readiness and the student-facing not_ready list. All data here is fictional."""
import io

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from accounts.models import User
from api import readiness
from api.gazette_fixture import create_gazette, drop_gazette
from catalog.management.commands.seed_demo import GAZETTE
from catalog.models import ChanceModelFit, Merit, Program, University
from results import gazette

H = {"HTTP_HOST": "localhost"}
SRC = "https://fictional-uni.edu.pk/m"
SECRETS = dict(TWILIO_ACCOUNT_SID="ACsecretsid123", TWILIO_AUTH_TOKEN="tok-secret-value-456", TWILIO_FROM="+15005550006")
REAL = dict(DEMO_MODE=False, SMS_BACKEND="twilio", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=True, **SECRETS)


def real_program(name="P", years=(2023, 2024, 2025), demo=False):
    u, _ = University.objects.get_or_create(name="University of the Punjab", is_demo=demo, defaults=dict(
        city="X", sector="public", hec_recognised=True, source_url=SRC, last_verified_date="2026-01-01"))
    p = Program.objects.create(university=u, name=name, field="law", weight_matric=0.5, weight_inter=0.5, source_url=SRC, last_verified_date="2026-01-01")
    for y in years:
        Merit.objects.create(program=p, year=y, closing_merit=70, source_url=SRC, last_verified_date="2026-01-01")
    return p


class ReadinessTests(TestCase):
    def states(self):
        return {r["code"]: r["state"] for r in readiness.full_report()}

    @override_settings(DEMO_MODE=False, SMS_BACKEND="none", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=False)
    def test_unconfigured_real_mode_reports_everything_missing_for_students(self):
        r = self.client.get("/api/v1/config", **H).json()
        self.assertEqual(set(r["not_ready"]), {"identity", "sms", "catalog", "chance_model", "gazette"})

    @override_settings(**REAL)
    def test_configured_services_leave_only_data_missing(self):
        self.assertEqual(set(self.client.get("/api/v1/config", **H).json()["not_ready"]), {"catalog", "chance_model", "gazette"})
        real_program()
        self.assertNotIn("catalog", self.client.get("/api/v1/config", **H).json()["not_ready"])

    @override_settings(DEMO_MODE=False, SMS_BACKEND="twilio", TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="", TWILIO_FROM="", IDENTITY_BACKEND="nadra",
                       ALLOW_UNVERIFIED_IDENTITY=False)
    def test_incomplete_twilio_and_nadra_without_a_client_are_missing(self):
        s = {r["code"]: r for r in readiness.full_report()}
        self.assertEqual((s["sms"]["state"], s["identity"]["state"]), ("missing", "missing"))
        self.assertIn("TWILIO_ACCOUNT_SID", s["sms"]["detail"])

    @override_settings(DEMO_MODE=False)
    def test_demo_rows_do_not_count_as_real_data(self):
        for i in range(16):
            real_program(f"D{i}", demo=True)
        self.assertEqual(self.states()["catalog"], "missing")
        self.assertEqual(self.states()["merit_depth"], "missing")

    @override_settings(DEMO_MODE=False)
    def test_merit_depth_follows_the_real_training_rule(self):
        """30 past forecasts (a program with N years gives N-2), 10 programs with the latest year, and 3 years in all."""
        for i in range(15):
            real_program(f"A{i}", years=(2023, 2024, 2025))  # 15 programs x 3 years = only 15 forecasts
        s = {r["code"]: r for r in readiness.full_report()}["merit_depth"]
        self.assertEqual(s["state"], "missing")
        self.assertIn("15 of 30 past forecasts", s["detail"])
        for i in range(15):
            Merit.objects.create(program=Program.objects.get(name=f"A{i}"), year=2022, closing_merit=70, source_url=SRC, last_verified_date="2026-01-01")
        self.assertEqual(self.states()["merit_depth"], "ok")  # 15 programs x 4 years = 30 forecasts

    @override_settings(DEMO_MODE=False)
    def test_thirty_programs_with_three_years_is_enough_and_losing_a_year_breaks_it(self):
        for i in range(30):
            real_program(f"B{i}", years=(2023, 2024, 2025))
        self.assertEqual(self.states()["merit_depth"], "ok")
        Merit.objects.filter(year=2025).delete()  # nobody has the latest year any more: the latest year is now 2024
        self.assertEqual(self.states()["merit_depth"], "missing")  # only 2 years left

    @override_settings(DEMO_MODE=False)
    def test_only_a_real_usable_fit_counts_as_a_chance_model(self):
        mk = lambda **kw: ChanceModelFit.objects.create(params={}, metrics={}, report="", **kw)
        mk(data_source="synthetic", usable=True)
        mk(data_source="real", usable=False)
        self.assertEqual(self.states()["chance_model"], "missing")
        mk(data_source="real", usable=True)
        self.assertEqual(self.states()["chance_model"], "ok")

    @override_settings(DEMO_MODE=False)
    def test_a_key_that_does_not_open_the_data_is_reported(self):
        u = User(username="x")
        u.set_cnic("3520211122233")
        u.save()
        self.assertEqual(self.states()["key_matches_data"], "ok")
        with override_settings(FIELD_ENCRYPTION_KEY=b"\x07" * 32):
            self.assertEqual(self.states()["key_matches_data"], "missing")

    @override_settings(DEMO_MODE=True)
    def test_demo_mode_is_flagged_as_not_ready(self):
        self.assertEqual(self.states()["demo_mode"], "missing")

    @override_settings(**REAL)
    def test_command_lists_what_is_missing_and_never_prints_a_secret(self):
        out = io.StringIO()
        with self.assertRaisesRegex(CommandError, "Not ready: .*catalog"):
            call_command("check_readiness", stdout=out)
        text = out.getvalue()
        for secret in ("ACsecretsid123", "tok-secret-value-456", "+15005550006"):
            self.assertNotIn(secret, text)
        from django.conf import settings
        for secret in (settings.SECRET_KEY, __import__("base64").b64encode(settings.FIELD_ENCRYPTION_KEY).decode()):
            self.assertNotIn(secret, text)
        self.assertIn("[OK     ] sms", text)
        self.assertIn("[MISSING] chance_model", text)


@override_settings(DEMO_MODE=False, SMS_BACKEND="none", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=False)
class MissingGazetteTableTests(TestCase):
    """On PostgreSQL a failed query aborts the whole transaction (every later query then fails). Each probe must therefore run in its own
    savepoint, so a missing gazette table is just a 'not ready' item. These run inside the test's transaction, like a request would."""

    def setUp(self):
        drop_gazette()  # no student_results table at all

    def savepoints_around_the_failed_query(self, queries):
        """(a savepoint was opened, and later rolled back to): the failed query happened inside it."""
        sql = [q["sql"] for q in queries]
        i = next((n for n, q in enumerate(sql) if q.startswith("SAVEPOINT")), None)
        return i is not None, i is not None and any(q.startswith("ROLLBACK TO SAVEPOINT") for q in sql[i + 1:])

    def test_report_completes_and_later_queries_still_work(self):
        with CaptureQueriesContext(connection) as cap:
            report = {r["code"]: r["state"] for r in readiness.full_report()}
        self.assertEqual(report["gazette"], "missing")
        self.assertIn("catalog", report)  # the probes after the gazette one still ran
        self.assertIn("key_matches_data", report)
        self.assertEqual(self.savepoints_around_the_failed_query(cap.captured_queries), (True, True))
        self.assertEqual(University.objects.count(), 0)  # a plain query afterwards: the transaction is not broken

    def test_config_lists_gazette_and_the_rest_and_the_request_survives(self):
        r = self.client.get("/api/v1/config", **H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()["not_ready"]), {"identity", "sms", "catalog", "chance_model", "gazette"})
        self.assertEqual(Program.objects.count(), 0)

    def test_finding_a_result_without_the_table_raises_cleanly_and_leaves_the_transaction_usable(self):
        with CaptureQueriesContext(connection) as cap:
            with self.assertRaises(DatabaseError):
                gazette.find(1, 10, 2024, "BISE X")
        self.assertEqual(self.savepoints_around_the_failed_query(cap.captured_queries), (True, True))
        self.assertEqual(User.objects.count(), 0)

    def test_results_fetch_answers_503_and_the_transaction_survives(self):
        from django.core import signing
        from accounts.models import Profile
        p = Profile.objects.create(user=User.objects.create(username="gz"), full_name="A B", father_name="C D")
        tok = signing.dumps({"uid": p.user_id}, salt="auth")
        r = self.client.post("/api/v1/results/fetch", data={"exams": [{"level": "matric_10", "board": "BISE X", "roll_number": 1, "year": 2024}]},
                             content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {tok}", **H)
        self.assertEqual((r.status_code, r.json()["code"]), (503, "service_unavailable"))
        self.assertEqual(Profile.objects.count(), 1)


DEMO = dict(DEMO_MODE=True, DJANGO_DEBUG=True, SMS_BACKEND="console", IDENTITY_BACKEND="mock", ALLOW_UNVERIFIED_IDENTITY=True, SHOW_DEV_OTP=True)


@override_settings(**DEMO)
class DemoModeReadinessTests(TestCase):
    """In demo mode the student-facing 'not ready' list must name only what a demo run is really missing."""

    def not_ready(self):
        return set(self.client.get("/api/v1/config", **H).json()["not_ready"])

    def test_a_seeded_demo_run_reports_nothing_missing(self):
        call_command("seed_demo", verbosity=0)  # demo universities, programs, merits and the synthetic chance model
        create_gazette(GAZETTE)
        self.assertEqual(self.not_ready(), set())

    def test_an_empty_demo_run_reports_only_the_data_that_is_missing(self):
        create_gazette(GAZETTE)
        self.assertEqual(self.not_ready(), {"catalog", "chance_model"})  # never identity or sms: the simulations are the demo's services

    def test_the_command_passes_for_a_seeded_demo_and_fails_for_an_empty_one(self):
        create_gazette(GAZETTE)
        with self.assertRaisesRegex(CommandError, "Demo not ready: catalog, chance_model"):
            call_command("check_readiness", stdout=io.StringIO())
        call_command("seed_demo", verbosity=0)
        out = io.StringIO()
        call_command("check_readiness", stdout=out)  # does not raise
        self.assertIn("still see as missing in this demo: nothing.", out.getvalue())

    def test_the_strict_operator_report_still_says_demo_is_not_production_ready(self):
        call_command("seed_demo", verbosity=0)
        states = {r["code"]: r["state"] for r in readiness.full_report()}
        self.assertEqual((states["demo_mode"], states["identity"], states["sms"]), ("missing", "missing", "missing"))
