"""check_readiness and the student-facing not_ready list. All data here is fictional."""
import io

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import User
from api import readiness
from catalog.models import ChanceModelFit, Merit, Program, University

H = {"HTTP_HOST": "localhost"}
SRC = "https://fictional-uni.edu.pk/m"
SECRETS = dict(TWILIO_ACCOUNT_SID="ACsecretsid123", TWILIO_AUTH_TOKEN="tok-secret-value-456", TWILIO_FROM="+15005550006")
REAL = dict(DEMO_MODE=False, SMS_BACKEND="twilio", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=True, **SECRETS)


def real_program(name="P", years=(2023, 2024, 2025), demo=False):
    u, _ = University.objects.get_or_create(name=f"U demo={demo}", is_demo=demo, defaults=dict(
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
    def test_merit_depth_needs_fifteen_programs_with_three_open_years(self):
        for i in range(14):
            real_program(f"P{i}")
        real_program("short", years=(2024, 2025))
        self.assertEqual(self.states()["merit_depth"], "missing")
        real_program("P14")
        self.assertEqual(self.states()["merit_depth"], "ok")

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
