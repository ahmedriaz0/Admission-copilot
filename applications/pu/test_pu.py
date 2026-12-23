"""PU adapter against the local mock portal. All data is test data; nothing here contacts PU."""
import os
import subprocess
import sys
from unittest import mock
from urllib.parse import urlparse

from django.test import TestCase, override_settings

from api import test_flow
from applications.models import Application, AuditTrail
from applications.pu import adapter, requirements
from catalog.models import Program

ITEMS = {"email": "test.student@example.com", "postal_address": "House 1, Test Street, Lahore", "domicile_district": "Lahore"}
NOTE = "Mock submission: nothing was sent to PU"


class _Base(TestCase):
    setUpTestData = classmethod(test_flow.FlowTests.setUpTestData.__func__)
    call, login, fetch = test_flow.FlowTests.call, test_flow.FlowTests.login, test_flow.FlowTests.fetch

    def application(self, tok):
        self.fetch(tok)
        prog = Program.objects.get(name="BS Information Technology")
        s, a = self.call("post", "applications", {"program_id": prog.id}, tok)
        self.assertEqual(s, 201, a)
        return a

    def approve(self, tok, a):
        self.call("put", f"applications/{a['id']}/items", {"items": ITEMS}, tok)
        s, r = self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}, tok)
        self.assertEqual(s, 202, r)

    def portal(self, url, data):
        """Stands in for the HTTP hop: posts to the mock portal route through the test client."""
        r = self.client.post(urlparse(url).path, data=data, content_type="application/json", HTTP_HOST="localhost")
        return r.status_code, r.json()


@override_settings(DEMO_MODE=True, SHOW_DEV_OTP=True, IDENTITY_BACKEND="mock", SMS_BACKEND="console", PU_SUBMISSION_BACKEND="mock")
class MockPortalTests(_Base):
    def test_requirements_fill_from_the_profile_and_ask_only_for_what_is_missing(self):
        tok = self.login()
        a = self.application(tok)
        s, r = self.call("get", f"applications/{a['id']}/requirements", token=tok)
        self.assertEqual(s, 200)
        self.assertIn("NOT PU's real application form", r["notice"])
        by = {f["key"]: f for f in r["fields"]}
        self.assertEqual({k for k, f in by.items() if f["status"] == "filled"},
                         {"full_name", "father_name", "cnic", "date_of_birth", "mobile", "matric_marks", "inter_marks", "inter_group"})
        self.assertEqual(sorted(r["missing"]), ["domicile_district", "email", "postal_address"])
        self.assertIsNone(by["cnic"]["value"])  # the CNIC and mobile are never echoed here
        self.assertIsNone(by["mobile"]["value"])
        self.assertEqual(by["full_name"]["value"], "Ali Raza")

    def test_only_the_missing_items_can_be_answered_and_they_are_checked(self):
        tok = self.login()
        a = self.application(tok)
        url = f"applications/{a['id']}/items"
        s, r = self.call("put", url, {"items": {"email": "not-an-email"}}, tok)
        self.assertEqual((s, list(r["fields"])), (422, ["email"]))
        for key in ("full_name", "cnic", "unknown"):  # profile fields and unknown keys cannot be typed over
            self.assertEqual(self.call("put", url, {"items": {key: "x"}}, tok)[0], 422, key)
        s, r = self.call("put", url, {"items": {"email": " test.student@example.com "}}, tok)
        self.assertEqual((s, sorted(r["missing"])), (200, ["domicile_district", "postal_address"]))
        self.assertEqual(Application.objects.get(pk=a["id"]).extra, {"email": "test.student@example.com"})

    def test_approval_is_refused_until_the_items_are_filled(self):
        tok = self.login()
        a = self.application(tok)
        s, r = self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}, tok)
        self.assertEqual((s, r["code"]), (422, "missing_items"))
        self.assertEqual(Application.objects.get(pk=a["id"]).status, "awaiting_approval")

    def test_a_mock_submission_is_separate_from_a_real_one_and_says_so_everywhere(self):
        tok = self.login()
        a = self.application(tok)
        self.approve(tok, a)
        with mock.patch("applications.pu.adapter.http_post", side_effect=self.portal):
            s, r = self.call("post", f"applications/{a['id']}/mock-submit", token=tok)
        self.assertEqual(s, 200, r)
        self.assertEqual((r["status"], r["mode"], r["status_label"], r["note"]), ("approved", "mock", NOTE, NOTE))
        self.assertTrue(r["mock_submission"]["reference"].startswith("MOCK-PU-"))
        row = Application.objects.get(pk=a["id"])
        self.assertEqual((row.status, row.submitted_at, row.external_ref), ("approved", None, ""))  # never looks like a real submission
        self.assertTrue(row.mock_ref.startswith("MOCK-PU-"))
        self.assertTrue(AuditTrail.objects.filter(action="application.mock_submitted", metadata__mock=True).exists())
        for path in ("applications/list", f"applications/{a['id']}"):  # wherever the status appears
            _, body = self.call("get", path, token=tok)
            item = body[0] if isinstance(body, list) else body
            self.assertEqual(item["status_label"], NOTE)
        self.assertEqual(self.call("post", f"applications/{a['id']}/mock-submit", token=tok)[1]["code"], "already_mock_submitted")

    def test_mock_submission_needs_an_approved_application_and_complete_items(self):
        tok = self.login()
        a = self.application(tok)
        s, r = self.call("post", f"applications/{a['id']}/mock-submit", token=tok)
        self.assertEqual((s, r["code"]), (422, "not_approved"))

    def test_the_mock_portal_refuses_an_incomplete_form(self):
        prog = Program.objects.get(name="BS Information Technology")
        r = self.client.post("/mock-pu/applications", data={"program_id": prog.id, "fields": {"full_name": "Test"}}, content_type="application/json", HTTP_HOST="localhost")
        self.assertEqual((r.status_code, r.json()["code"]), (422, "missing_fields"))
        self.assertEqual(self.client.get("/mock-pu/", HTTP_HOST="localhost").status_code, 200)

    def test_the_data_pack_is_checked_against_the_field_list(self):
        tok = self.login()
        a = self.application(tok)
        self.approve(tok, a)
        res = self.client.get(f"/api/v1/applications/{a['id']}/datapack?format=pdf", HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {tok}")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Checked against the field list", res.content)


@override_settings(DEMO_MODE=True, IDENTITY_BACKEND="mock", SMS_BACKEND="console", SHOW_DEV_OTP=True)  # seeding needs demo mode; tests override it
class MockOnlyInDemoTests(_Base):
    @override_settings(DEMO_MODE=False, PU_SUBMISSION_BACKEND="mock")
    def test_mock_mode_is_refused_when_demo_mode_is_off(self):
        self.assertFalse(adapter.mock_enabled())
        for path, method in (("/mock-pu/", "get"), ("/mock-pu/applications", "post")):
            self.assertEqual(getattr(self.client, method)(path, HTTP_HOST="localhost").status_code, 404, path)
        with self.assertRaises(adapter.AdapterError) as e:
            adapter.submit(mock.Mock(), {}, "http://localhost/mock-pu", transport=mock.Mock())
        self.assertEqual(e.exception.code, "mock_disabled")

    @override_settings(DEMO_MODE=True, PU_SUBMISSION_BACKEND="disabled")
    def test_mock_mode_is_off_unless_the_backend_says_mock(self):
        tok = self.login()
        a = self.application(tok)
        self.approve(tok, a)
        s, r = self.call("post", f"applications/{a['id']}/mock-submit", token=tok)
        self.assertEqual((s, r["code"]), (403, "mock_disabled"))
        self.assertEqual(self.client.get("/mock-pu/", HTTP_HOST="localhost").status_code, 404)

    def test_the_settings_refuse_mock_without_demo_mode_and_any_live_value(self):
        base = {**os.environ, "DJANGO_DEBUG": "0", "DEMO_MODE": "0", "DJANGO_SECRET_KEY": "x" * 40, "IDENTITY_BACKEND": "none", "SMS_BACKEND": "none",
                "FIELD_ENCRYPTION_KEY": "Y2ktb25seS1mYWtlLWtleS1ub3Qtc2VjcmV0LTAwMDA=", "DJANGO_ALLOWED_HOSTS": "localhost"}
        for value, text in (("mock", "needs DEMO_MODE=1"), ("live", "live submission does not exist")):
            p = subprocess.run([sys.executable, "manage.py", "check"], env={**base, "PU_SUBMISSION_BACKEND": value}, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0, value)
            self.assertIn(text, p.stderr, value)


class AdapterUnitTests(TestCase):
    def test_the_client_never_leaves_this_machine(self):
        with mock.patch("applications.pu.adapter.urllib.request.urlopen") as op:
            for url in ("https://admissions.pu.edu.pk/apply", "http://192.168.1.5/mock-pu/applications", "http://localhost.evil.example/x"):
                with self.assertRaises(adapter.AdapterError) as e:
                    adapter.http_post(url, {"a": 1})
                self.assertEqual(e.exception.code, "not_local")
            op.assert_not_called()

    def test_the_field_list_is_generic_and_says_so(self):
        self.assertIn("NOT PU's real application form", requirements.NOTICE)
        self.assertIn("Mock", requirements.FORM_NAME)
