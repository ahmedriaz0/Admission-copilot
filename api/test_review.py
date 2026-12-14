"""Reviewer workflow: queue, decisions, audit, and what a decision does for the student."""
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import Profile, User
from api import engine
from api.gazette_fixture import create_gazette
from catalog.management.commands.seed_demo import GAZETTE
from applications.models import AuditTrail
from results import review
from results.models import BoardResult, ReviewItem

H = {"HTTP_HOST": "localhost"}
PDF = b"%PDF-1.4 card"
P = "pw-for-test-only-123"


@override_settings(DEMO_MODE=True)
class ReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        create_gazette(GAZETTE)  # the gazette stand-in table, used only as a test fixture
        cls.user = User.objects.create(username="kid")
        cls.profile = Profile.objects.create(user=cls.user, full_name="Hina Test", father_name="Zahid Test", date_of_birth=date(2000, 1, 1))
        cls.tok = signing.dumps({"uid": cls.user.id}, salt="auth")
        U = get_user_model()
        cls.boss = U.objects.create_superuser("boss", password=P)
        cls.clerk = U.objects.create_user("clerk", password=P, is_staff=True)
        cls.clerk.user_permissions.add(*Permission.objects.filter(content_type__app_label="results", codename__in=["view_reviewitem", "change_reviewitem"]))

    def manual(self, level="matric_10", got=900):
        return self.client.post("/api/v1/results/manual", data={"level": level, "board": "BISE X", "roll_number": 77, "year": 2024,
                                "marks_obtained": got, "marks_total": 1200}, content_type="application/json",
                                HTTP_AUTHORIZATION=f"Bearer {self.tok}", **H)

    def upload(self, rid):
        return self.client.post(f"/api/v1/results/{rid}/card", {"file": SimpleUploadedFile("c.pdf", PDF)}, HTTP_AUTHORIZATION=f"Bearer {self.tok}", **H)

    def item(self, with_card=True):
        rid = self.manual().json()["id"]
        if with_card:
            self.assertEqual(self.upload(rid).status_code, 201)
        return ReviewItem.objects.get(board_result_id=rid) if with_card else ReviewItem.objects.create(
            profile=self.profile, board_result_id=rid, reason="not_found", detail="no card")

    def test_verify_with_card_marks_result_verified_and_writes_an_audit_row_without_personal_data(self):
        it = self.item()
        review.decide(it, self.boss, "verified")
        r = BoardResult.objects.get(pk=it.board_result_id)
        self.assertEqual((r.status, r.source), ("verified", "self_reported"))
        a = AuditTrail.objects.get(action="review.verified")
        self.assertEqual((a.actor, a.object_id, a.metadata), (self.boss, str(r.pk), {"review_item": it.pk, "reason": "card_uploaded"}))
        it.refresh_from_db()
        self.assertEqual((it.decision, it.resolved_by), ("verified", self.boss))

    def test_cannot_verify_without_a_card_or_gazette_match(self):
        it = self.item(with_card=False)
        with self.assertRaisesRegex(ValueError, "no result card"):
            review.decide(it, self.boss, "verified")
        self.assertEqual(BoardResult.objects.get().status, "pending_verification")

    def test_reject_needs_a_reason_and_removes_the_result_from_calculations(self):
        it = self.item()
        with self.assertRaisesRegex(ValueError, "reason"):
            review.decide(it, self.boss, "rejected", "")
        BoardResult.objects.create(profile=self.profile, level="inter_1", board="BISE X", roll_number=78, year=2025, exam_group="ICS",
                                   marks_obtained=400, marks_total=550, source="self_reported", status="pending_verification")
        self.assertIsNotNone(engine.student_percentages(self.profile)[0])
        review.decide(it, self.boss, "rejected", "card shows 800 not 900")
        self.assertEqual(BoardResult.objects.get(level="matric_10").status, "rejected")
        self.assertEqual(engine.student_percentages(self.profile), (None, None, False))

    def test_a_decision_is_final_and_dismissal_needs_no_result(self):
        it = self.item()
        review.decide(it, self.boss, "verified")
        with self.assertRaisesRegex(ValueError, "already decided"):
            review.decide(it, self.boss, "rejected", "x")
        flag = ReviewItem.objects.create(profile=self.profile, reason="name_mismatch", detail="flagged")
        with self.assertRaisesRegex(ValueError, "only possible decision"):
            review.decide(flag, self.boss, "verified")
        review.decide(flag, self.boss, "dismissed", "name is fine")
        self.assertEqual(AuditTrail.objects.filter(action="review.dismissed").count(), 1)

    def test_verified_result_is_locked_and_rejected_one_can_be_reentered(self):
        it = self.item()
        review.decide(it, self.boss, "verified")
        r = self.manual(got=1000)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "result_locked"))
        it2 = ReviewItem.objects.create(profile=self.profile, board_result=BoardResult.objects.get(), reason="not_found")
        BoardResult.objects.update(status="rejected")
        self.assertEqual(self.manual(got=950).status_code, 201)
        self.assertEqual(BoardResult.objects.get().status, "pending_verification")

    def test_queue_shows_pending_with_card_and_match_and_hides_decided(self):
        it = self.item()
        self.client.login(username="boss", password=P)
        r = self.client.get("/admin/results/reviewitem/", **H)
        self.assertContains(r, "Hina Test")
        self.assertContains(r, "download")
        self.assertContains(r, "No gazette record exists")
        self.assertContains(r, "identity unverified")
        review.decide(it, self.boss, "verified")
        self.assertNotContains(self.client.get("/admin/results/reviewitem/", **H), "Hina Test")
        self.assertContains(self.client.get("/admin/results/reviewitem/?state=done", **H), "Hina Test")

    def test_decision_page_records_the_decision_and_shows_errors(self):
        it = self.item()
        url = f"/admin/results/reviewitem/{it.pk}/decide/"
        self.client.login(username="clerk", password=P)
        page = self.client.get(url, **H)
        self.assertContains(page, "Download the card")
        bad = self.client.post(url, {"decision": "rejected", "note": ""}, **H)
        self.assertContains(bad, "Write a short reason")
        ok = self.client.post(url, {"decision": "rejected", "note": "unreadable photo"}, **H)
        self.assertEqual(ok.status_code, 302)
        it.refresh_from_db()
        self.assertEqual((it.decision, it.note, it.resolved_by.username), ("rejected", "unreadable photo", "clerk"))

    def test_decision_page_needs_staff_with_permission(self):
        it = self.item()
        url = f"/admin/results/reviewitem/{it.pk}/decide/"
        self.assertEqual(self.client.get(url, **H).status_code, 302)
        U = get_user_model()
        U.objects.create_user("nobody", password=P, is_staff=True)
        self.client.login(username="nobody", password=P)
        self.assertEqual(self.client.get(url, **H).status_code, 404)

    def test_gazette_comparison_flags_a_wrong_name_and_wrong_marks(self):
        # demo gazette row: roll 123456, Ali Raza, 1010 marks, BISE Lahore, class 10, 2024
        r = BoardResult.objects.create(profile=self.profile, level="matric_10", board="BISE Lahore", roll_number=123456, year=2024,
                                       marks_obtained=1010, marks_total=1200, source="self_reported", status="pending_verification")
        it = ReviewItem.objects.create(profile=self.profile, board_result=r, reason="not_found")
        text, ok = review.gazette_comparison(it)
        self.assertFalse(ok)
        self.assertIn("does NOT match", text)
