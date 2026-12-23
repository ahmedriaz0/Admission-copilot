"""D6.3 guided-mode data pack. Fictional data throughout."""
import json
import re
from datetime import date, timedelta

from django.core import signing
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import ConsentLog, Profile, User
from api import chatbot
from applications.models import Application, AuditTrail
from applications.payload import full, strip
from applications.validation import validate_application_payload
from catalog.models import Program, University
from results.models import BoardResult

ITEMS = {"email": "test.student@example.com", "postal_address": "House 1, Test Street, Lahore", "domicile_district": "Lahore"}  # the answers the mock PU field list asks from the student (test data)
H = {"HTTP_HOST": "localhost"}
SRC = "https://fiction.edu.pk/admissions"
CNIC, MOBILE = "3520212345671", "03001234567"


def pdf_text(pdf):
    """Readable text of an uncompressed reportlab PDF: the (..) Tj runs, joined, with PDF escapes undone."""
    bs = chr(92)  # a literal backslash, written this way to keep the regex readable
    runs = re.findall(rb"[(]((?:[^()" + bs.encode() * 2 + rb"]|" + bs.encode() * 2 + rb".)*)[)] Tj", pdf)
    return re.sub(bs * 2 + "(.)", r"\1", b" ".join(runs).decode("latin-1"))


@override_settings(DEMO_MODE=False, RATE_LIMIT_ENABLED=False)
class DataPackTests(TestCase):
    def setUp(self):
        self.u = User(username="dp", mobile_enc="03001234567")
        self.u.set_cnic("3520212345671")
        self.u.save()
        self.prof = Profile.objects.create(user=self.u, full_name="Fic Student", father_name="Fic Father", date_of_birth=date(2000, 1, 1))
        for lvl, roll, got, tot, yr in (("matric_10", 11, 900, 1100, 2022), ("inter_1", 22, 420, 550, 2024), ("inter_2", 23, 400, 550, 2025)):
            BoardResult.objects.create(profile=self.prof, level=lvl, board="BISE Fiction", roll_number=roll, year=yr, marks_obtained=got,
                                       marks_total=tot, exam_group="ICS", source="gazette" if lvl == "matric_10" else "self_reported",
                                       status="verified" if lvl == "matric_10" else "pending_verification")
        uni = University.objects.create(name="University of the Punjab", city="Lahore", sector="public", hec_recognised=True, source_url=SRC,
                                        last_verified_date=date(2026, 3, 1))
        self.prog = Program.objects.create(university=uni, name="BS Fiction", field="computing_it", weight_matric=0.4, weight_inter=0.6,
                                           fee_per_semester=45000, deadline=date.today() + timedelta(days=60), source_url=SRC + "/fees",
                                           last_verified_date=date(2026, 3, 1))

    def hdr(self, user=None):
        return {"HTTP_AUTHORIZATION": "Bearer " + signing.dumps({"uid": (user or self.u).pk}, salt="auth"), **H}

    def call(self, method, path, body=None, user=None):
        kw = {"data": json.dumps(body), "content_type": "application/json"} if body is not None else {}
        return getattr(self.client, method)("/api/v1/" + path, **kw, **self.hdr(user))

    def approved(self):
        a = self.call("post", "applications", {"program_id": self.prog.id}).json()
        self.assertEqual(self.call("put", f"applications/{a['id']}/items", {"items": ITEMS}).status_code, 200)
        self.assertEqual(self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}).status_code, 202)
        return a["id"]

    def test_only_approved_applications(self):
        a = self.call("post", "applications", {"program_id": self.prog.id}).json()
        for fmt in ("pdf", "json"):
            r = self.call("get", f"applications/{a['id']}/datapack?format={fmt}")
            self.assertEqual((r.status_code, r.json()["code"]), (422, "not_approved"))
        self.call("post", f"applications/{a['id']}/withdraw")
        self.assertEqual(self.call("get", f"applications/{a['id']}/datapack").status_code, 422)

    def test_json_is_the_approved_payload_and_validates_against_the_schema(self):
        i = self.approved()
        r = self.call("get", f"applications/{i}/datapack?format=json")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/json"))
        data = json.loads(r.content)
        validate_application_payload(data)  # the existing JSON Schema
        self.assertEqual(data, self.call("get", f"applications/{i}").json()["payload"])  # the approved payload, numbers read from the user record
        self.assertEqual(data["applicant"]["cnic"], "3520212345671")
        self.assertEqual((r["Cache-Control"], r["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertIn("attachment", r["Content-Disposition"])

    def test_pdf_has_details_fees_source_and_instructions(self):
        i = self.approved()
        r = self.call("get", f"applications/{i}/datapack")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(r.content.startswith(b"%PDF"))
        text = pdf_text(r.content)
        for needle in ("Fic Student", "35202-1234567-1", "BS Fiction", "900 out of 1100", "PKR 45,000", SRC, "Nothing has been submitted",
                       "official portal", "typed in by you; entered by you, not yet verified", "from the official gazette; verified",
                       "we do not hold a verified list of required documents"):
            self.assertIn(needle, text, needle)

    def test_no_adapter_and_nothing_is_submitted(self):
        i = self.approved()
        self.call("get", f"applications/{i}/datapack")
        a = Application.objects.get(pk=i)
        self.assertEqual((a.status, a.mode, a.submitted_at, a.external_ref), ("approved", "data_pack", None, ""))
        self.assertTrue(AuditTrail.objects.filter(action="application.datapack", object_id=str(i)).exists())

    def test_unverified_fee_is_not_printed(self):
        i = self.approved()
        Program.objects.filter(pk=self.prog.pk).update(source_url="https://example.com/x")
        text = pdf_text(self.call("get", f"applications/{i}/datapack").content)
        self.assertNotIn("PKR 45,000", text)
        self.assertIn("No verified figures", text)

    def test_changed_records_after_approval_block_the_pack(self):
        i = self.approved()
        BoardResult.objects.filter(profile=self.prof, level="matric_10").update(marks_obtained=1000)
        r = self.call("get", f"applications/{i}/datapack?format=json")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "payload_stale"))

    def test_minor_without_confirmed_guardian_is_refused(self):
        i = self.approved()
        Profile.objects.filter(pk=self.prof.pk).update(date_of_birth=date.today() - timedelta(days=365 * 16))
        r = self.call("get", f"applications/{i}/datapack")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "guardian_required"))
        ConsentLog.objects.create(user=self.u, kind="guardian", granted=True, policy_version="1", guardian_confirmed_at=timezone.now())
        self.assertEqual(self.call("get", f"applications/{i}/datapack").status_code, 409)  # allowed past the gate; payload now stale (age)

    def test_other_students_cannot_download_it_and_login_is_required(self):
        i = self.approved()
        other = User.objects.create(username="o")
        Profile.objects.create(user=other, full_name="Other")
        self.assertEqual(self.call("get", f"applications/{i}/datapack", user=other).status_code, 403)
        self.assertEqual(self.client.get(f"/api/v1/applications/{i}/datapack", **H).status_code, 401)
        self.assertEqual(self.call("get", "applications/99999/datapack").status_code, 404)

    def test_bad_format_and_method(self):
        i = self.approved()
        self.assertEqual(self.call("get", f"applications/{i}/datapack?format=docx").status_code, 422)
        self.assertEqual(self.call("post", f"applications/{i}/datapack", {}).status_code, 405)

    def test_non_latin_names_print_safely_and_stay_exact_in_json(self):
        Profile.objects.filter(pk=self.prof.pk).update(full_name="علی رضا")
        i = self.approved()
        self.assertTrue(self.call("get", f"applications/{i}/datapack").content.startswith(b"%PDF"))
        self.assertEqual(json.loads(self.call("get", f"applications/{i}/datapack?format=json").content)["applicant"]["full_name"], "علی رضا")

    def test_pack_is_erased_with_the_student(self):
        i = self.approved()
        self.call("delete", "user/delete-account")
        self.assertFalse(Application.objects.filter(pk=i).exists())

    def test_spec_matches_live_responses(self):
        from api.tests import SPEC, check
        op = SPEC["paths"]["/applications/{id}/datapack"]["get"]
        self.assertTrue({"200", "401", "403", "404", "409", "422"} <= set(op["responses"]))
        self.assertIn("format", [p.get("name") for p in op["parameters"]])
        i = self.approved()
        r = self.call("get", f"applications/{i}/datapack?format=json")
        check(op["responses"]["200"]["content"]["application/json"]["schema"], r.json(), "json 200")
        check(op["responses"]["200"]["content"]["application/json"]["schema"],
              op["responses"]["200"]["content"]["application/json"]["example"], "json example")
        r = self.call("get", f"applications/{i}/datapack?format=x")
        check(SPEC["components"]["schemas"]["Error"], r.json(), "422")
        BoardResult.objects.filter(profile=self.prof, level="matric_10").update(marks_obtained=1000)
        r = self.call("get", f"applications/{i}/datapack")
        self.assertEqual(r.status_code, 409)
        check(SPEC["components"]["schemas"]["Error"], r.json(), "409")

    # ---- the stored snapshot never holds a CNIC or mobile number (they live only, encrypted, on the user record) ----

    def raw_payloads(self):
        with connection.cursor() as c:
            c.execute("select payload from applications_application")
            return " ".join(str(r[0]) for r in c.fetchall())

    def test_no_cnic_or_mobile_in_the_database_row_at_any_stage(self):
        a = self.call("post", "applications", {"program_id": self.prog.id}).json()  # draft/awaiting approval
        for secret in (CNIC, MOBILE, "3520212345671"[:5] + "-" + CNIC[5:12]):
            self.assertNotIn(secret, self.raw_payloads())
        self.call("put", f"applications/{a['id']}/items", {"items": ITEMS})
        self.assertEqual(self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}).status_code, 202)
        stored = Application.objects.get(pk=a["id"]).payload
        self.assertNotIn("cnic", stored["applicant"])
        self.assertNotIn("mobile", stored["applicant"])
        for secret in (CNIC, MOBILE):
            self.assertNotIn(secret, self.raw_payloads())
        self.assertEqual(set(stored["identity_hashes"]), {"cnic", "mobile"})

    def test_the_student_still_sees_the_numbers_in_the_api_and_the_pack(self):
        i = self.approved()
        applicant = self.call("get", f"applications/{i}").json()["payload"]["applicant"]
        self.assertEqual((applicant["cnic"], applicant["mobile"]), (CNIC, MOBILE))
        self.assertEqual(self.call("get", f"applications/{i}").json()["missing_fields"], [])
        self.assertEqual(json.loads(self.call("get", f"applications/{i}/datapack?format=json").content)["applicant"]["mobile"], MOBILE)
        self.assertIn("35202-1234567-1", pdf_text(self.call("get", f"applications/{i}/datapack").content))

    def test_a_changed_mobile_after_approval_is_still_noticed(self):
        i = self.approved()
        u = User.objects.get(pk=self.u.pk)
        u.mobile_enc = "03111111111"
        u.save()
        r = self.call("get", f"applications/{i}/datapack?format=json")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "payload_stale"))

    def test_the_hashes_are_keyed_not_plain(self):
        import hashlib
        h = strip(self.call("post", "applications", {"program_id": self.prog.id}).json()["payload"])["identity_hashes"]
        self.assertNotEqual(h["cnic"], hashlib.sha256(CNIC.encode()).hexdigest())
        self.assertNotEqual(h["cnic"], User.objects.get(pk=self.u.pk).cnic_hash)  # not equal to the lookup hash on the user either

    # ---- migration 0002 ----

    def migration(self):
        import importlib
        return importlib.import_module("applications.migrations.0002_strip_identifiers_from_payload")

    def legacy_application(self):
        i = self.approved()
        a = Application.objects.get(pk=i)
        legacy = full(a)  # the old shape: plain numbers inside the stored payload
        Application.objects.filter(pk=i).update(payload=legacy)
        return i

    def test_old_rows_lose_the_numbers_and_stay_valid_and_not_stale(self):
        from django.apps import apps
        i = self.legacy_application()
        self.assertIn(CNIC, str(Application.objects.get(pk=i).payload))
        self.migration().forwards(apps, None)
        self.assertNotIn(CNIC, str(Application.objects.get(pk=i).payload))
        self.assertNotIn(MOBILE, str(Application.objects.get(pk=i).payload))
        self.assertEqual(self.call("get", f"applications/{i}/datapack?format=json").status_code, 200)  # not stale
        self.migration().forwards(apps, None)  # running it again changes nothing
        self.assertEqual(self.call("get", f"applications/{i}/datapack?format=json").status_code, 200)

    def test_reverse_copies_the_numbers_back_from_the_current_user_record(self):
        from django.apps import apps
        i = self.approved()
        self.migration().backwards(apps, None)
        p = Application.objects.get(pk=i).payload
        self.assertEqual((p["applicant"]["cnic"], p["applicant"]["mobile"]), (CNIC, MOBILE))
        self.assertNotIn("identity_hashes", p)
