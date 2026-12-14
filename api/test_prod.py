"""Behaviour that matters when DEMO_MODE is off: services fail honestly, nothing is faked."""
import json
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import OtpChallenge
from api import sms

GET = {"HTTP_HOST": "localhost"}


def post(client, path, body):
    return client.post("/api/v1/" + path, data=body, content_type="application/json", **GET)


class ProductionTests(TestCase):
    def consent(self):
        return post(self.client, "consent", {"policy_version": "1", "granted": True}).json()["consent_id"]

    @override_settings(DEMO_MODE=False, IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=False)
    def test_no_identity_service_is_503_not_a_fake_success(self):
        r = post(self.client, "auth/verify-cnic", {"consent_id": self.consent(), "cnic": "3520212345671", "mobile": "03001234567"})
        self.assertEqual((r.status_code, r.json()["code"]), (503, "service_unavailable"))

    @override_settings(DEMO_MODE=True, IDENTITY_BACKEND="mock", SMS_BACKEND="none", SHOW_DEV_OTP=False)
    def test_no_sms_provider_is_503_and_leaves_no_code(self):
        r = post(self.client, "auth/verify-cnic", {"consent_id": self.consent(), "cnic": "3520212345671", "mobile": "03001234567"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(OtpChallenge.objects.count(), 0)

    @override_settings(SMS_BACKEND="twilio", TWILIO_ACCOUNT_SID="ACx", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM="+15005550006")
    def test_twilio_request_shape(self):
        with mock.patch("api.sms.urllib.request.urlopen") as op:
            op.return_value.__enter__.return_value.read.return_value = b"{}"
            sms.send_sms("03001234567", "code 123456")
        req = op.call_args.args[0]
        self.assertIn("/Accounts/ACx/Messages.json", req.full_url)
        self.assertIn(b"To=%2B923001234567", req.data)
        self.assertTrue(req.headers["Authorization"].startswith("Basic "))

    @override_settings(SMS_BACKEND="twilio", TWILIO_ACCOUNT_SID="ACx", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM="+1500")
    def test_twilio_failure_becomes_unavailable(self):
        import urllib.error
        with mock.patch("api.sms.urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            with self.assertRaises(sms.SmsUnavailable):
                sms.send_sms("03001234567", "x")

    @override_settings(DEMO_MODE=False)
    def test_seed_demo_refuses_outside_demo_mode(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo")

    def test_health_and_config(self):
        self.assertEqual(self.client.get("/healthz", **GET).json(), {"status": "ok"})
        cfg = self.client.get("/api/v1/config", **GET).json()
        self.assertEqual((cfg["demo"], cfg["chance_thresholds"]), (False, {"safe": 75.0, "likely": 50.0, "reach": 25.0}))
        self.assertIn("catalog", cfg["not_ready"])
