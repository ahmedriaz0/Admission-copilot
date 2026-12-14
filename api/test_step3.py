"""Step 3: rate limits, guardian OTP, identity modes, result-card storage, father's-name matching, parser contract."""
import hashlib
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings

from accounts.models import ConsentLog, OtpChallenge, Profile, RateLimitBucket, User
from api.gazette_fixture import create_gazette
from catalog.management.commands.seed_demo import GAZETTE
from results import contract, storage
from results.models import BoardResult, ResultCard, ReviewItem

H = {"HTTP_HOST": "localhost"}
DEMO = dict(DEMO_MODE=True, SHOW_DEV_OTP=True, IDENTITY_BACKEND="mock", SMS_BACKEND="console", ALLOW_UNVERIFIED_IDENTITY=True)
PDF, PNG, JPG = b"%PDF-1.4 fake pdf body", b"\x89PNG\r\n\x1a\n fake png", b"\xff\xd8\xff\xe0 fake jpg"
YEAR = date.today().year


class Api(TestCase):
    def call(self, method, path, body=None, token=None, ip=None, **extra):
        kw = {**H, **extra}
        if token:
            kw["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        if ip:
            kw["REMOTE_ADDR"] = ip
        url = "/api/v1/" + path
        if method == "get":
            r = self.client.get(url, body or {}, **kw)
        elif method == "delete":
            r = self.client.delete(url, **kw)
        elif method == "upload":
            r = self.client.post(url, {"file": body} if body is not None else {}, **kw)
        else:
            r = getattr(self.client, method)(url, data=body or {}, content_type="application/json", **kw)
        return r.status_code, (r.json() if r.content and r["Content-Type"].startswith("application/json") else r)

    def consent(self, guardian=None, **kw):
        body = {"policy_version": "1", "granted": True}
        if guardian:
            body["guardian"] = guardian
        return self.call("post", "consent", body, **kw)

    def signup(self, cnic="3520212345671", mobile="03001234567", identity=None, guardian=None):
        s, c = self.consent(guardian)
        self.assertEqual(s, 201, c)
        body = {"consent_id": c["consent_id"], "cnic": cnic, "mobile": mobile, **(identity or {})}
        s, v = self.call("post", "auth/verify-cnic", body)
        return s, v, c

    def login(self, **kw):
        s, v, c = self.signup(**kw)
        self.assertEqual(s, 200, v)
        s, t = self.call("post", "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]})
        self.assertEqual(s, 200, t)
        return t["access_token"]


KID = {"name": "Kamran Test", "father_name": "Farooq Test", "date_of_birth": f"{YEAR - 15}-05-05"}
GUARD = {"cnic": "3520211111111", "mobile": "03007776666"}


# ---- rate limiting ---------------------------------------------------------------------------------------------------

@override_settings(**DEMO, RATE_LIMIT_ENABLED=True, RATE_LIMITS={
    "consent_ip": (3, 600), "cnic_ip": (2, 600), "cnic_target": (50, 3600), "otp_ip": (2, 600), "resend_ip": (2, 600), "sms_mobile": (2, 3600)})
class RateLimitTests(Api):
    def test_consent_is_limited_per_address_with_retry_after(self):
        for _ in range(3):
            self.assertEqual(self.consent(ip="10.0.0.1")[0], 201)
        s, b = self.consent(ip="10.0.0.1")
        self.assertEqual((s, b["code"]), (429, "rate_limited"))
        self.assertGreater(b["retry_after"], 0)
        raw = self.client.post("/api/v1/consent", data={}, content_type="application/json", REMOTE_ADDR="10.0.0.1", **H)
        self.assertEqual(raw.status_code, 429)
        self.assertGreater(int(raw["Retry-After"]), 0)
        self.assertEqual(self.consent(ip="10.0.0.2")[0], 201)  # someone else is unaffected

    def test_cnic_check_otp_entry_and_resend_are_limited(self):
        _, c = self.consent()
        body = {"consent_id": c["consent_id"], "cnic": "3520212345671", "mobile": "03001234567"}
        codes = [self.call("post", "auth/verify-cnic", body, ip="10.0.0.3")[0] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        codes = [self.call("post", "auth/verify-otp", {"challenge_id": 999, "code": "000000"}, ip="10.0.0.4")[0] for _ in range(3)]
        self.assertEqual(codes, [404, 404, 429])
        codes = [self.call("post", "auth/resend-otp", {"challenge_id": 999}, ip="10.0.0.5")[0] for _ in range(3)]
        self.assertEqual(codes, [404, 404, 429])

    def test_sms_to_one_mobile_is_capped_whoever_asks(self):
        _, c = self.consent()
        body = {"consent_id": c["consent_id"], "cnic": "3520212345671", "mobile": "03001234567"}
        codes = [self.call("post", "auth/verify-cnic", body, ip=f"10.1.0.{i}")[0] for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_forwarded_header_is_ignored_unless_behind_our_proxy(self):
        for i in range(3):
            self.consent(ip="10.0.0.9", HTTP_X_FORWARDED_FOR=f"1.2.3.{i}")
        self.assertEqual(self.consent(ip="10.0.0.9", HTTP_X_FORWARDED_FOR="9.9.9.9")[0], 429)  # spoofing did not dodge the limit
        with override_settings(BEHIND_PROXY=True):
            self.assertEqual(self.consent(ip="10.0.0.9", HTTP_X_FORWARDED_FOR="9.9.9.9")[0], 201)  # real client behind the proxy

    def test_nothing_identifying_is_stored_and_disabled_means_off(self):
        self.consent(ip="10.0.0.7")
        key = RateLimitBucket.objects.get().key
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        with override_settings(RATE_LIMIT_ENABLED=False):
            self.assertTrue(all(self.consent(ip="10.0.0.8")[0] == 201 for _ in range(6)))


# ---- guardian OTP ----------------------------------------------------------------------------------------------------

@override_settings(**DEMO)
class GuardianTests(Api):
    def test_consent_sends_a_guardian_code_to_the_guardians_phone(self):
        s, c = self.consent(GUARD)
        self.assertEqual((s, c["guardian_otp_required"]), (201, True))
        ch = OtpChallenge.objects.get(pk=c["guardian_challenge_id"])
        self.assertEqual((ch.purpose, ch.mobile_enc), ("guardian", "03007776666"))
        self.assertEqual(self.consent()[1]["guardian_otp_required"], False)

    def test_under_18_cannot_sign_up_without_a_confirmed_guardian(self):
        s, v, _ = self.signup(cnic="3520255500001", identity=KID)  # no guardian at all, and not ticking "under 18" changes nothing
        self.assertEqual((s, v["code"]), (422, "guardian_required"))
        s, c = self.consent(GUARD)  # guardian added but code not entered
        s, v = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520255500001", "mobile": "03001230000", **KID})
        self.assertEqual((s, v["code"]), (422, "guardian_required"))

    def test_full_flow_with_guardian_otp_creates_the_account_and_links_guardian(self):
        s, c = self.consent(GUARD)
        s, r = self.call("post", "auth/verify-otp", {"challenge_id": c["guardian_challenge_id"], "code": "000000"})
        self.assertEqual(s, 401)
        s, r = self.call("post", "auth/verify-otp", {"challenge_id": c["guardian_challenge_id"], "code": c["dev_otp"]})
        self.assertEqual((s, r), (200, {"guardian_confirmed": True}))
        s, v = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520255500001", "mobile": "03001230000", **KID})
        self.assertEqual(s, 200, v)
        s, t = self.call("post", "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]})
        self.assertEqual(s, 200)
        g = ConsentLog.objects.get(kind="guardian")
        self.assertEqual((g.user.profile.full_name, g.guardian_confirmed_at is not None), ("Kamran Test", True))
        # and the same minor can sign in again later without a new guardian code
        s, c2 = self.consent()
        s, v2 = self.call("post", "auth/verify-cnic", {"consent_id": c2["consent_id"], "cnic": "3520255500001", "mobile": "03001230000", **KID})
        self.assertEqual(s, 200, v2)

    def test_guardian_must_be_a_different_person(self):
        s, c = self.consent({"cnic": GUARD["cnic"], "mobile": "03001230000"})
        self.call("post", "auth/verify-otp", {"challenge_id": c["guardian_challenge_id"], "code": c["dev_otp"]})
        s, v = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520255500001", "mobile": "03001230000", **KID})
        self.assertEqual((s, v["code"]), (422, "invalid"))

    def test_adults_are_unaffected_and_minors_cannot_apply_without_guardian(self):
        self.login()  # Ali, an adult in the demo identities
        u = User.objects.create(username="kid")
        Profile.objects.create(user=u, full_name="Kid", date_of_birth=date(YEAR - 15, 1, 1))
        from django.core import signing
        tok = signing.dumps({"uid": u.id}, salt="auth")
        for path in ("applications",):
            s, b = self.call("post", path, {"program_id": 1}, tok)
            self.assertEqual((s, b["code"]), (403, "guardian_required"))
        s, b = self.call("post", "applications/1/approve", {}, tok)
        self.assertEqual((s, b["code"]), (403, "guardian_required"))

    def test_guardian_sms_failure_keeps_nothing(self):
        with override_settings(SMS_BACKEND="none"):
            s, b = self.consent(GUARD)
        self.assertEqual(s, 503)
        self.assertEqual((ConsentLog.objects.count(), OtpChallenge.objects.count()), (0, 0))


# ---- identity modes --------------------------------------------------------------------------------------------------

class IdentityModeTests(Api):
    ADULT = {"name": "Hina Test", "father_name": "Zahid Test", "date_of_birth": "2000-02-02"}

    @override_settings(DEMO_MODE=False, SHOW_DEV_OTP=True, SMS_BACKEND="twilio", IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=True,
                       TWILIO_ACCOUNT_SID="x", TWILIO_AUTH_TOKEN="y", TWILIO_FROM="+1")
    def test_self_declared_path_works_in_production_settings_without_nadra(self):
        from unittest import mock
        with mock.patch("api.views.send_sms"):
            s, v, _ = self.signup(cnic="3520211122233")
            self.assertEqual((s, v["code"]), (422, "identity_details_required"))
            s, v, _ = self.signup(cnic="3520211122233", identity=self.ADULT)
            self.assertEqual(s, 200, v)
            _, t = self.call("post", "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]})
        self.assertFalse(t["profile"]["identity_verified"])
        self.assertIsNone(Profile.objects.get().identity_verified_at)

    @override_settings(DEMO_MODE=False, IDENTITY_BACKEND="nadra", ALLOW_UNVERIFIED_IDENTITY=False)
    def test_nadra_only_is_503_until_a_client_exists(self):
        s, v, _ = self.signup()
        self.assertEqual((s, v["code"]), (503, "service_unavailable"))

    @override_settings(DEMO_MODE=False, IDENTITY_BACKEND="nadra", ALLOW_UNVERIFIED_IDENTITY=True)
    def test_nadra_down_does_not_silently_fall_back_to_self_declared(self):
        s, v, _ = self.signup(identity=self.ADULT)
        self.assertEqual(s, 503)

    @override_settings(DEMO_MODE=False, IDENTITY_BACKEND="none", ALLOW_UNVERIFIED_IDENTITY=False)
    def test_no_mode_chosen_is_503(self):
        self.assertEqual(self.signup(identity=self.ADULT)[0], 503)

    def test_simulations_cannot_be_enabled_in_production(self):
        env = {**os.environ, "DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": "x" * 50, "FIELD_ENCRYPTION_KEY": "A" * 43 + "=", "DEMO_MODE": "0"}
        for k, v in (("IDENTITY_BACKEND", "mock"), ("SMS_BACKEND", "console")):
            r = subprocess.run([sys.executable, "-c", "import config.settings"], capture_output=True, text=True, env={**env, k: v},
                               cwd=Path(__file__).resolve().parent.parent)
            self.assertIn("demo-only", r.stderr, (k, r.stderr[-300:]))


# ---- result cards ----------------------------------------------------------------------------------------------------

@override_settings(**DEMO, RESULT_CARD_MAX_BYTES=2000)
class ResultCardTests(Api):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_ctx = override_settings(PRIVATE_STORAGE_ROOT=Path(self.tmp.name))
        self.settings_ctx.enable()
        self.addCleanup(self.settings_ctx.disable)
        self.tok = self.login()
        _, r = self.call("post", "results/manual", {"level": "matric_10", "board": "BISE X", "roll_number": 1, "year": 2024,
                                                     "marks_obtained": 900, "marks_total": 1200}, self.tok)
        self.rid = r["id"]

    def up(self, data, name="card.pdf", rid=None, tok=None):
        return self.call("upload", f"results/{rid or self.rid}/card", SimpleUploadedFile(name, data), tok or self.tok)

    def files(self):
        return list((Path(self.tmp.name) / "result_cards").glob("*"))

    def test_pdf_jpg_png_are_accepted_and_come_back_identical(self):
        with self.captureOnCommitCallbacks(execute=True):
            for data, ctype in ((PDF, "application/pdf"), (JPG, "image/jpeg"), (PNG, "image/png")):
                s, b = self.up(data)
                self.assertEqual((s, b["content_type"]), (201, ctype))
                s, resp = self.call("get", f"results/{self.rid}/card", token=self.tok)
                self.assertEqual((s, resp.content, resp["Content-Type"], resp["X-Content-Type-Options"]), (200, data, ctype, "nosniff"))
                self.assertIn("attachment", resp["Content-Disposition"])
        self.assertEqual(len(self.files()), 1)  # each replacement removed the file before it

    def test_stored_file_is_encrypted_and_bound_to_its_name(self):
        self.up(PDF)
        f = self.files()[0]
        raw = f.read_bytes()
        self.assertNotIn(b"%PDF", raw)
        self.assertEqual(storage.load(f.name), PDF)
        other = f.parent / ("0" * 32)
        other.write_bytes(raw)  # same bytes under another name must not open
        with self.assertRaises(Exception):
            storage.load(other.name)

    def test_wrong_types_empty_and_oversize_are_refused(self):
        self.assertEqual(self.up(b"MZ\x90\x00 an exe renamed", "card.pdf")[0], 422)
        self.assertEqual(self.up(b"<html>x</html>", "card.png")[0], 422)
        self.assertEqual(self.up(b"", "card.pdf")[0], 422)
        self.assertEqual(self.up(PDF + b"x" * 3000)[0], 413)
        self.assertEqual(self.call("upload", f"results/{self.rid}/card", None, self.tok)[0], 422)
        self.assertEqual(self.files(), [])

    def test_only_the_owner_can_touch_a_card_and_login_is_required(self):
        self.up(PDF)
        other = self.login(cnic="3520298765431", mobile="03009998888")
        self.assertEqual(self.call("get", f"results/{self.rid}/card", token=other)[0], 404)
        self.assertEqual(self.call("delete", f"results/{self.rid}/card", token=other)[0], 404)
        self.assertEqual(self.call("get", f"results/{self.rid}/card")[0], 401)

    def test_verified_gazette_results_need_no_card(self):
        BoardResult.objects.filter(pk=self.rid).update(source="gazette", status="verified")
        self.assertEqual(self.up(PDF)[0], 409)

    def test_upload_queues_a_review_item_once_and_result_json_says_uploaded(self):
        self.up(PDF)
        self.up(PNG)
        self.assertEqual(ReviewItem.objects.filter(reason="card_uploaded").count(), 1)
        _, me = self.call("get", "me", token=self.tok)
        self.assertTrue(me["results"][0]["card_uploaded"])

    def test_deleting_a_card_removes_the_file(self):
        self.up(PDF)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.call("delete", f"results/{self.rid}/card", token=self.tok)[0], 204)
        self.assertEqual((self.files(), ResultCard.objects.count()), ([], 0))

    def test_deleting_the_account_deletes_every_card_file(self):
        self.up(PDF)
        _, r2 = self.call("post", "results/manual", {"level": "inter_1", "board": "BISE X", "roll_number": 2, "year": 2025, "marks_obtained": 400,
                                                      "marks_total": 550, "exam_group": "ICS"}, self.tok)
        self.up(PNG, rid=r2["id"])
        self.assertEqual(len(self.files()), 2)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.call("delete", "user/delete-account", token=self.tok)[0], 204)
        self.assertEqual((self.files(), ResultCard.objects.count(), User.objects.count()), ([], 0, 0))

    def test_deleting_the_result_deletes_its_card_file(self):
        self.up(PDF)
        with self.captureOnCommitCallbacks(execute=True):
            BoardResult.objects.filter(pk=self.rid).delete()
        self.assertEqual((ResultCard.objects.count(), self.files()), (0, []))

    def test_storage_is_private_not_under_static_or_web_folders(self):
        from django.conf import settings
        root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
        for public in (settings.STATIC_ROOT, settings.BASE_DIR / "web"):
            self.assertFalse(str(root).startswith(str(Path(public).resolve())))
        self.assertEqual(Path(__import__("config.settings", fromlist=["x"]).PRIVATE_STORAGE_ROOT).name, "private_storage")  # real default

    def test_reviewer_download_needs_permission(self):
        self.up(PDF)
        card = ResultCard.objects.get()
        url = f"/admin/results/resultcard/{card.pk}/download/"
        self.assertEqual(self.client.get(url, **H).status_code, 302)
        U = get_user_model()
        U.objects.create_user("clerk", password="pw-for-test-only-123", is_staff=True)  # staff but no permission
        self.client.login(username="clerk", password="pw-for-test-only-123")
        self.assertEqual(self.client.get(url, **H).status_code, 404)
        U.objects.create_superuser("boss", password="pw-for-test-only-123")
        self.client.login(username="boss", password="pw-for-test-only-123")
        r = self.client.get(url, **H)
        self.assertEqual((r.status_code, r.content), (200, PDF))


# ---- father's name matching ------------------------------------------------------------------------------------------

@override_settings(**DEMO)
class FatherNameTests(Api):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        create_gazette(GAZETTE)  # the stand-in table; seed_demo only builds it on SQLite

    def fetch(self, tok):
        return self.call("post", "results/fetch", {"exams": [{"level": "matric_10", "board": "BISE Lahore", "roll_number": 123456, "year": 2024}]}, tok)

    def add_father_column(self, father):
        with connection.cursor() as c:
            c.execute("ALTER TABLE student_results ADD COLUMN father_name text")
            c.execute("UPDATE student_results SET father_name = %s WHERE roll_number = 123456", [father])

    def test_without_the_column_only_the_name_is_compared(self):
        s, r = self.fetch(self.login())
        self.assertEqual(s, 200, r)
        self.assertEqual(BoardResult.objects.get().father_name, "")

    def test_with_the_column_the_fathers_name_must_match_too(self):
        self.add_father_column("Raza Ahmed")  # Ali Raza's father in the demo identity
        tok = self.login()
        s, r = self.fetch(tok)
        self.assertEqual(s, 200, r)
        self.assertEqual(BoardResult.objects.get().father_name, "Raza Ahmed")

    def test_a_different_father_goes_to_manual_review(self):
        self.add_father_column("Somebody Else")
        s, r = self.fetch(self.login())
        self.assertEqual((s, r["code"]), (422, "name_mismatch"))
        self.assertEqual(ReviewItem.objects.filter(reason="name_mismatch").count(), 1)
        self.assertEqual(BoardResult.objects.count(), 0)

    def test_spelling_and_spacing_differences_still_match(self):
        self.add_father_column("RAZA  AHMED.")
        self.assertEqual(self.fetch(self.login())[0], 200)


# ---- parser contract -------------------------------------------------------------------------------------------------

def good_record():
    return {"roll_number": 123456, "board": "BISE Lahore", "class_level": 11, "year": 2025, "name": "Ali Raza", "father_name": "Raza Ahmed",
            "group": "ICS", "result_status": "pass", "marks": 460, "marks_total": 550,
            "subjects": [{"subject": "English", "marks": 100, "marks_total": 150}, {"subject": "Physics", "marks": 180, "marks_total": 200},
                         {"subject": "Mathematics", "marks": 180, "marks_total": 200}]}


class ContractTests(TestCase):
    def test_good_record_passes(self):
        self.assertEqual(contract.validate_record(good_record()), [])

    def test_each_rule_is_enforced(self):
        def bad(**ch):
            r = {**good_record(), **ch}
            return contract.validate_record(r)
        self.assertTrue(bad(father_name=""))
        self.assertTrue(bad(father_name=None))
        self.assertTrue(bad(name=" Ali  Raza"))
        self.assertTrue(bad(class_level=13))
        self.assertTrue(bad(group="Arts"))  # not an Intermediate group
        self.assertTrue(bad(group=None))  # Inter needs a group
        self.assertTrue(bad(result_status="passed"))
        self.assertTrue(bad(marks=600))  # above the total
        self.assertTrue(bad(marks_total=0))
        self.assertTrue(bad(subjects=None))
        self.assertTrue(bad(roll_number="123456"))  # must be a number, not text
        self.assertTrue(bad(subjects=[{"subject": "English", "marks": 100, "marks_total": 150}] * 2))  # duplicate subject
        self.assertIn("add up", " ".join(bad(marks=459)))  # subject marks must sum to the total
        self.assertEqual(bad(class_level=10, group="Science", marks=460), [])  # Matric group is Science/Arts
        self.assertEqual(bad(class_level=10, group=None), [])
        absent = good_record()
        absent["subjects"][2]["marks"] = None  # absent in one subject: no sum check possible
        self.assertEqual(contract.validate_record(absent), [])
