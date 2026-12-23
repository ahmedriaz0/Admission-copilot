"""The whole student journey through the real HTTP API."""
from django.core.management import call_command
from django.test import TestCase, override_settings

from api.gazette_fixture import create_gazette
from catalog.management.commands.seed_demo import GAZETTE
from applications.models import AuditTrail
from accounts.models import User

H = "localhost"


@override_settings(DEMO_MODE=True, SHOW_DEV_OTP=True, IDENTITY_BACKEND="mock", SMS_BACKEND="console")
class FlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        create_gazette(GAZETTE)  # the stand-in table; seed_demo only builds it on SQLite

    def call(self, method, path, body=None, token=None, **q):
        kw = {"HTTP_HOST": H, "content_type": "application/json"}
        if token:
            kw["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        url = "/api/v1/" + path
        if method == "get":
            r = self.client.get(url, q, HTTP_HOST=H, **({"HTTP_AUTHORIZATION": kw["HTTP_AUTHORIZATION"]} if token else {}))
        else:
            r = getattr(self.client, method)(url, data=body if body is not None else {}, **kw)
        return r.status_code, (r.json() if r.content else None)

    def login(self, cnic="3520212345671"):
        _, c = self.call("post", "consent", {"policy_version": "1", "granted": True})
        s, v = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": cnic, "mobile": "03001234567"})
        self.assertEqual(s, 200, v)
        s, t = self.call("post", "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]})
        self.assertEqual(s, 200, t)
        return t["access_token"]

    def fetch(self, tok, roll=123456):
        return self.call("post", "results/fetch", {"exams": [
            {"level": "matric_10", "board": "BISE Lahore", "roll_number": roll, "year": 2024},
            {"level": "inter_1", "board": "BISE Lahore", "roll_number": 654321, "year": 2025},
            {"level": "inter_2", "board": "BISE Lahore", "roll_number": 765432, "year": 2026}]}, tok)

    def test_happy_path(self):
        tok = self.login()
        s, r = self.fetch(tok)
        self.assertEqual(s, 200, r)
        self.assertEqual(next(x for x in r["results"] if x["level"] == "matric_10")["percentage"], 84.17)  # matric 1010/1200
        s, i = self.call("put", "profile/interests", {"fields": ["computing_it", "engineering"]}, tok)
        self.assertEqual(i["eligible_fields"], ["computing_it"])  # ICS cannot do engineering
        self.assertIn("ICS", i["hidden_fields"][0]["reason"])
        s, unis = self.call("get", "universities", tok and None, token=tok, fields="computing_it")
        ids = ",".join(str(u["id"]) for u in unis)
        s, progs = self.call("get", "programs/explore", token=tok, university_ids=ids, fields="computing_it")
        self.assertTrue(progs and all(p["aggregate"] for p in progs))
        # entering a test score changes the chance for the NAT program
        nat = next(p for p in progs if p["required_test"] == "NAT")
        _, before = self.call("get", "programs/chances", token=tok, program_ids=str(nat["id"]))
        self.call("put", "entry-tests", {"tests": [{"test_name": "NAT", "year": 2026, "score": 90, "total": 100}]}, tok)
        _, after = self.call("get", "programs/chances", token=tok, program_ids=str(nat["id"]))
        self.assertTrue(before["chances"][0]["provisional"] and not after["chances"][0]["provisional"])
        self.assertGreater(after["chances"][0]["chance_high"], before["chances"][0]["chance_high"])
        s, recs = self.call("get", "recommendations", token=tok)
        self.assertTrue(all(r["reason"] for r in recs["recommendations"]))
        self.assertNotIn("Engineering Technology", str(recs))  # unaccredited is never recommended
        s, alt = self.call("get", "guidance/alternates", token=tok, program_id=str(nat["id"]))
        self.assertEqual(s, 200)
        # application: approval is required and recorded; tampered payload is refused
        s, a = self.call("post", "applications", {"program_id": nat["id"]}, tok)
        self.assertEqual((s, a["status"]), (201, "awaiting_approval"))
        self.assertEqual(self.call("post", f"applications/{a['id']}/approve", {"approved": False, "payload": a["payload"]}, tok)[0], 422)
        s, r = self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}, tok)
        self.assertEqual((s, r["code"], sorted(r["fields"]["items"])), (422, "missing_items", ["domicile_district", "email", "postal_address"]))
        self.call("put", f"applications/{a['id']}/items", {"items": {"email": "test.student@example.com", "postal_address": "House 1, Test Street, Lahore", "domicile_district": "Lahore"}}, tok)
        bad = {**a["payload"], "applicant": {**a["payload"]["applicant"], "full_name": "Someone Else"}}
        self.assertEqual(self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": bad}, tok)[1]["code"], "payload_mismatch")
        s, ok = self.call("post", f"applications/{a['id']}/approve", {"approved": True, "payload": a["payload"]}, tok)
        self.assertEqual((s, ok["status"]), (202, "approved"))
        self.assertEqual(AuditTrail.objects.filter(action="application.approved").count(), 1)
        self.assertEqual(self.call("post", "applications", {"program_id": nat["id"]}, tok)[1]["code"], "already_applied")
        self.assertEqual(self.call("get", f"applications/{a['id']}", token=tok)[0], 200)
        self.assertEqual(self.call("put", "shortlist", {"program_ids": [nat["id"]], "reminder_channels": ["email"]}, tok)[1], {"reminders_created": 1})
        self.assertEqual(self.call("get", "report", token=tok)[1]["programs"][0]["program"], "BS Computer Science")
        # right to erasure
        self.assertEqual(self.call("delete", "user/delete-account", token=tok)[0], 204)
        self.assertEqual(User.objects.count(), 0)

    def test_mobile_formats_accepted(self):
        _, c = self.call("post", "consent", {"policy_version": "1", "granted": True})
        for m in ("0300 1234567", "0300-1234567", "+92 300 1234567", "923001234567", "00923001234567"):
            s, r = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520212345671", "mobile": m})
            self.assertEqual(s, 200, m)
        s, r = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520212345671", "mobile": "12345"})
        self.assertEqual((s, "mobile" in r["fields"]), (422, True))

    @override_settings(ALLOW_UNVERIFIED_IDENTITY=True)
    def test_real_person_self_declared_with_manual_marks(self):
        _, c = self.call("post", "consent", {"policy_version": "1", "granted": True})
        body = {"consent_id": c["consent_id"], "cnic": "3520211112222", "mobile": "+92 300 7654321"}
        s, r = self.call("post", "auth/verify-cnic", body)
        self.assertEqual((s, r["code"]), (422, "identity_details_required"))
        s, v = self.call("post", "auth/verify-cnic", {**body, "name": "Hina Malik", "father_name": "Malik Aslam", "date_of_birth": "2008-05-01"})
        self.assertEqual(s, 200, v)
        _, t = self.call("post", "auth/verify-otp", {"challenge_id": v["challenge_id"], "code": v["dev_otp"]})
        tok = t["access_token"]
        self.assertFalse(t["profile"]["identity_verified"])
        base = {"board": "BISE Lahore", "year": 2025}
        for lv, roll, got, tot in (("matric_10", 1, 1000, 1200), ("inter_1", 2, 450, 550)):
            s, r = self.call("post", "results/manual", {**base, "level": lv, "roll_number": roll, "marks_obtained": got, "marks_total": tot, "exam_group": "ICS"}, tok)
            self.assertEqual((s, r["status"]), (201, "pending_verification"))
        self.assertEqual(self.call("post", "results/manual", {**base, "level": "inter_1", "roll_number": 2, "marks_obtained": 900, "marks_total": 550, "exam_group": "ICS"}, tok)[0], 422)
        self.call("put", "profile/interests", {"fields": ["computing_it"]}, tok)
        s, recs = self.call("get", "recommendations", token=tok)
        self.assertEqual(s, 200)
        _, me = self.call("get", "me", token=tok)
        self.assertEqual((me["profile"]["identity_verified"], me["percentages"]["provisional"]), (False, True))

    @override_settings(ALLOW_UNVERIFIED_IDENTITY=False)
    def test_unverified_identity_can_be_disabled(self):
        _, c = self.call("post", "consent", {"policy_version": "1", "granted": True})
        s, r = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520211112222", "mobile": "03007654321", "name": "X Y Z", "father_name": "A B C", "date_of_birth": "2008-05-01"})
        self.assertEqual((s, r["code"]), (403, "verification_failed"))

    def test_without_a_chance_model_only_chances_and_recommendations_return_503(self):
        from catalog.models import ChanceModelFit
        ChanceModelFit.objects.all().delete()
        tok = self.login()
        self.fetch(tok)
        self.call("put", "profile/interests", {"fields": ["computing_it"]}, tok)
        _, unis = self.call("get", "universities", token=tok, fields="computing_it")
        s, progs = self.call("get", "programs/explore", token=tok, university_ids=",".join(str(u["id"]) for u in unis), fields="computing_it")
        self.assertEqual(s, 200)
        self.assertTrue(progs and all(p["aggregate"] and p["fees"] and "deadline" in p for p in progs))
        for path, q in (("programs/chances", {"program_ids": str(progs[0]["id"])}), ("recommendations", {})):
            s, body = self.call("get", path, token=tok, **q)
            self.assertEqual((s, body["code"]), (503, "chance_model_unavailable"), path)
        self.assertEqual(self.call("get", "report", token=tok)[0], 200)

    def test_rows_of_another_university_never_reach_the_student(self):
        """Old rows of any other university stay in the database but are filtered out of every list, recommendation and answer."""
        from datetime import date

        from catalog.models import Merit, Program, University
        other = University.objects.create(name="Fiction Other Institute", city="Lahore", sector="public", hec_recognised=True, is_demo=True,
                                          source_url="https://pu.edu.pk", last_verified_date=date(2026, 12, 1))
        op = Program.objects.create(university=other, name="BS Fiction Computing", field="computing_it", required_groups=["ICS"],
                                    weight_matric=0.1, weight_inter=0.9, fee_per_semester=11111, source_url="https://pu.edu.pk",
                                    last_verified_date=date(2026, 12, 1))
        for y, m in ((2023, 60.0), (2024, 61.0), (2025, 62.0)):
            Merit.objects.create(program=op, year=y, category="open", closing_merit=m, source_url="https://pu.edu.pk", last_verified_date=date(2026, 12, 1))
        tok = self.login()
        self.fetch(tok)
        self.call("put", "profile/interests", {"fields": ["computing_it"]}, tok)
        _, unis = self.call("get", "universities", token=tok, fields="computing_it")
        self.assertEqual([u["name"] for u in unis], ["University of the Punjab"])
        _, progs = self.call("get", "programs/explore", token=tok, university_ids=f"{other.id},{unis[0]['id']}", fields="computing_it")
        self.assertTrue(progs and all(p["university"] == "University of the Punjab" for p in progs))
        s, recs = self.call("get", "recommendations", token=tok)
        self.assertEqual(s, 200)
        self.assertNotIn("Fiction Other", str(recs))
        s, body = self.call("post", "applications", {"program_id": op.id}, tok)
        self.assertEqual((s, body["code"]), (404, "not_found"))
        s, ans = self.call("post", "chatbot/query", {"question": "What is the fee per semester for BS Fiction Computing at Fiction Other Institute?"}, tok)
        self.assertNotIn("11,111", str(ans))
        self.assertNotIn("Fiction Other", str(ans.get("sources")))

    def test_non_hec_university_is_never_recommended(self):
        from catalog.models import University
        University.objects.filter(name="University of the Punjab").update(hec_recognised=False)
        tok = self.login()
        self.fetch(tok)
        self.call("put", "profile/interests", {"fields": ["computing_it"]}, tok)
        _, recs = self.call("get", "recommendations", token=tok)
        self.assertNotIn("University of the Punjab", str(recs))
        _, unis = self.call("get", "universities", token=tok, fields="computing_it")
        _, progs = self.call("get", "programs/explore", token=tok, university_ids=",".join(str(u["id"]) for u in unis), fields="computing_it")
        self.assertTrue(any("not HEC-recognised" in (p["warning"] or "") for p in progs))

    def test_name_mismatch_goes_to_review(self):
        tok = self.login("3520255555551")  # Usman claims Ali's matric roll
        s, r = self.fetch(tok, roll=123456)
        self.assertEqual((s, r["code"]), (422, "name_mismatch"))

    @override_settings(LOCKOUT_ENABLED=True, ALLOW_UNVERIFIED_IDENTITY=False)
    def test_preconditions(self):
        self.assertEqual(self.call("get", "recommendations")[0], 401)
        self.assertEqual(self.call("post", "consent", {"policy_version": "1", "granted": False})[0], 422)
        _, c = self.call("post", "consent", {"policy_version": "1", "granted": True})
        for left in (2, 1, 0):
            s, r = self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520200000000", "mobile": "03001234567"})
            self.assertEqual((s, r.get("attempts_left")), (403, left))
        self.assertEqual(self.call("post", "auth/verify-cnic", {"consent_id": c["consent_id"], "cnic": "3520200000000", "mobile": "03001234567"})[1]["code"], "locked")

    def test_provisional_when_part2_awaited(self):
        tok = self.login("3520298765431")
        self.call("post", "results/fetch", {"exams": [
            {"level": "matric_10", "board": "BISE Lahore", "roll_number": 223344, "year": 2024},
            {"level": "inter_1", "board": "BISE Lahore", "roll_number": 334455, "year": 2025}]}, tok)
        s, i = self.call("put", "profile/interests", {"fields": ["natural_sciences", "computing_it"]}, tok)
        self.assertEqual(i["eligible_fields"], ["natural_sciences"])
        self.assertIn("Pre-Medical", i["hidden_fields"][0]["reason"])
        _, me = self.call("get", "me", token=tok)
        self.assertTrue(me["percentages"]["provisional"])
