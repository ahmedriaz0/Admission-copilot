"""D8.1: erasing a student leaves nothing behind, and personal data never reaches the logs."""
import io
import logging
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.erasure import purge_stale
from accounts.models import ConsentLog, OtpChallenge, RateLimitBucket, VerificationAttempt
from applications.models import AuditTrail
from config.logging_redact import RedactingFormatter, redact

H = {"HTTP_HOST": "localhost"}
CNIC, MOBILE, GCNIC, GMOBILE = "3520277788891", "03005550123", "3520211122233", "03007770456"
NAME, FATHER = "Zainab Privacytest", "Qadir Privacytest"
KID_DOB = f"{date.today().year - 15}-04-04"
PDF = b"%PDF-1.4 privacy test card"
TWILIO = dict(DEMO_MODE=False, SHOW_DEV_OTP=True, SMS_BACKEND="twilio", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=True,
              TWILIO_ACCOUNT_SID="ACx", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM="+15005550006", RATE_LIMIT_ENABLED=True)


def post(client, path, body, tok=None):
    kw = dict(H, **({"HTTP_AUTHORIZATION": f"Bearer {tok}"} if tok else {}))
    return client.post("/api/v1/" + path, data=body, content_type="application/json", **kw)


@override_settings(**TWILIO)
class PrivacyTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ctx = override_settings(PRIVATE_STORAGE_ROOT=Path(self.tmp.name))
        ctx.enable()
        self.addCleanup(ctx.disable)

    def journey(self):
        """A minor with a guardian: signup, manual result, card, shortlist-free application data not needed."""
        with mock.patch("api.views.send_sms"):
            c = post(self.client, "consent", {"policy_version": "1", "granted": True, "guardian": {"cnic": GCNIC, "mobile": GMOBILE}}).json()
            post(self.client, "auth/verify-otp", {"challenge_id": c["guardian_challenge_id"], "code": c["dev_otp"]})
            v = post(self.client, "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": CNIC, "mobile": MOBILE, "name": NAME,
                                                        "father_name": FATHER, "date_of_birth": KID_DOB}).json()
            tok = post(self.client, "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]}).json()["access_token"]
        r = post(self.client, "results/manual", {"level": "matric_10", "board": "BISE X", "roll_number": 424242, "year": 2024,
                                                  "marks_obtained": 987, "marks_total": 1200}, tok).json()
        self.client.post(f"/api/v1/results/{r['id']}/card", {"file": SimpleUploadedFile("c.pdf", PDF)}, HTTP_AUTHORIZATION=f"Bearer {tok}", **H)
        return tok

    def test_erasure_leaves_no_row_and_no_file_in_any_store(self):
        tok = self.journey()
        from accounts.crypto import lookup_hash
        self.assertTrue(RateLimitBucket.objects.filter(key=lookup_hash(f"rl:sms_mobile:{MOBILE}")).exists())  # there is something to erase
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.delete("/api/v1/user/delete-account", HTTP_AUTHORIZATION=f"Bearer {tok}", **H).status_code, 204)
        leftovers = {m._meta.label: m.objects.count() for m in apps.get_models()
                     if m._meta.managed and m._meta.app_label in ("accounts", "results", "applications") and m._meta.label not in ("applications.AuditTrail", "accounts.User", "accounts.RateLimitBucket") and m.objects.exists()}
        self.assertEqual(leftovers, {})
        # counters keyed to the student's CNIC or mobile are gone; the rest are keyed to the requester's IP (not student data, expire in minutes)
        from accounts.crypto import lookup_hash
        mine = {lookup_hash(f"rl:cnic_target:{lookup_hash(CNIC)}"), lookup_hash(f"rl:sms_mobile:{MOBILE}"), lookup_hash(f"rl:sms_mobile:{GMOBILE}")}
        self.assertFalse(RateLimitBucket.objects.filter(key__in=mine).exists())
        self.assertEqual(apps.get_model("accounts.User").objects.count(), 0)
        self.assertEqual(list((Path(self.tmp.name) / "result_cards").glob("*")), [])

    def test_audit_rows_that_survive_contain_no_personal_data(self):
        tok = self.journey()
        from results.models import ReviewItem
        from results import review
        from django.contrib.auth import get_user_model
        boss = get_user_model().objects.create_superuser("boss", password="pw-for-test-only-123")
        review.decide(ReviewItem.objects.get(), boss, "verified")
        post(self.client, "user/delete-account", {}, tok)  # POST is not allowed; use DELETE below
        self.client.delete("/api/v1/user/delete-account", HTTP_AUTHORIZATION=f"Bearer {tok}", **H)
        dump = " ".join(f"{a.action} {a.object_type} {a.object_id} {a.metadata}" for a in AuditTrail.objects.all())
        for secret in (CNIC, MOBILE, GCNIC, GMOBILE, NAME, FATHER, "987", "424242"):
            self.assertNotIn(secret, dump)

    def test_otp_challenge_does_not_keep_identity_after_use(self):
        self.journey()
        used = OtpChallenge.objects.filter(consumed_at__isnull=False, purpose="student").get()
        self.assertEqual((used.identity, used.cnic_enc), ({}, None))

    def test_purge_removes_only_stale_rows(self):
        self.journey()
        before = OtpChallenge.objects.count()
        self.assertEqual(sum(purge_stale().values()), 0)  # everything is fresh
        OtpChallenge.objects.update(expires_at=timezone.now() - timedelta(days=2))
        old = ConsentLog.objects.create(kind="data_processing", granted=True, policy_version="1")
        ConsentLog.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=9))
        done = purge_stale()
        self.assertEqual((done["otp_challenges"], done["abandoned_consents"]), (before, 1))
        self.assertTrue(ConsentLog.objects.filter(user__isnull=False).exists())  # real consents are kept
        out = io.StringIO()
        call_command("purge_stale", stdout=out)
        self.assertIn("otp_challenges", out.getvalue())

    def test_no_cnic_phone_name_marks_or_otp_reach_the_logs(self):
        stream = io.StringIO()
        h = logging.StreamHandler(stream)
        h.setFormatter(RedactingFormatter("%(name)s %(levelname)s %(message)s"))
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(h)
        root.setLevel(logging.DEBUG)
        self.addCleanup(lambda: (root.removeHandler(h), root.setLevel(old_level)))
        with self.assertLogs(level="DEBUG"):  # make sure logging is live
            logging.getLogger("probe").info("probe")
        tok = self.journey()
        import urllib.error
        with mock.patch("api.sms.urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            post(self.client, "consent", {"policy_version": "1", "granted": True, "guardian": {"cnic": GCNIC, "mobile": GMOBILE}})
        self.client.delete("/api/v1/user/delete-account", HTTP_AUTHORIZATION=f"Bearer {tok}", **H)
        logs = stream.getvalue()
        for secret in (CNIC, MOBILE, GCNIC, GMOBILE, NAME, FATHER, "987", "424242"):
            self.assertNotIn(secret, logs)


class RedactionTests(TestCase):
    def test_masks_cnic_phone_otp_and_database_row_dumps(self):
        text = ("cnic 35202-7778889-1 and 3520277788891, phones 0300 5550123, +92 300 5550123, 923005550123; "
                "Your Admission Copilot code is 482913; DETAIL:  Failing row contains (1, Ali Raza, 900).")
        out = redact(text)
        for leak in ("7778889", "5550123", "482913", "Ali Raza", "900)"):
            self.assertNotIn(leak, out)
        self.assertIn("[cnic]", out)
        self.assertIn("[phone]", out)

    def test_leaves_ordinary_text_alone(self):
        self.assertEqual(redact("Unprocessable Content: /api/v1/applications/12/approve"), "Unprocessable Content: /api/v1/applications/12/approve")

    def test_formatter_also_masks_tracebacks(self):
        try:
            raise ValueError("bad value 03005550123")
        except ValueError:
            import sys
            rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
        self.assertNotIn("5550123", RedactingFormatter("%(message)s").format(rec))
