"""One student walks the user-flow document's steps 1-10 through the schema."""
import json
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.crypto import lookup_hash
from accounts.models import ConsentLog, OtpChallenge, Profile, User, VerificationAttempt
from catalog.models import Merit, Program, University
from results.models import BoardResult, EntryTestScore, ReviewItem, SubjectMark

from .models import Application, AuditTrail, Reminder, Shortlist
from .tests import sample


class UserFlowTests(TestCase):
    def test_full_flow(self):
        now = timezone.now()
        # 1-2: consent, guardian consent, CNIC verification, OTP
        u = User(username="ali", is_b_form=True)
        u.set_cnic("3520212345671")
        u.save()
        ConsentLog.objects.create(user=u, kind="data_processing", granted=True, policy_version="1")
        ConsentLog.objects.create(user=u, kind="guardian", granted=True, policy_version="1",
                                  guardian_cnic_enc="3520298765431", guardian_mobile_enc="03001112222", guardian_confirmed_at=now)
        for _ in range(3):
            VerificationAttempt.objects.create(cnic_hash=lookup_hash("3520212345671"), succeeded=False)
        failures = VerificationAttempt.objects.filter(cnic_hash=u.cnic_hash, succeeded=False,
                                                       created_at__gte=now - timedelta(minutes=30)).count()
        self.assertEqual(failures, 3)  # E1: enough to derive the 30-minute lock
        OtpChallenge.objects.create(target_hash=lookup_hash("03001234567"), purpose="student", code_hash="x", expires_at=now)
        prof = Profile.objects.create(user=u, full_name="Ali Raza", father_name="Raza Ahmed", date_of_birth="2007-03-14",
                                      identity_verified_at=now, interest_fields=["computing_it"])

        # 3-4: results, subject marks, name mismatch goes to review, Part-II awaited stays provisional
        m = BoardResult.objects.create(profile=prof, level="matric_10", board="BISE Lahore", roll_number=123456, year=2024,
                                       marks_obtained=1010, marks_total=1200)
        SubjectMark.objects.create(board_result=m, subject="Physics", marks_obtained=80, marks_total=85)
        i2 = BoardResult.objects.create(profile=prof, level="inter_2", board="BISE Lahore", roll_number=765432, year=2026,
                                        status="provisional")
        self.assertIsNone(i2.marks_obtained)
        ReviewItem.objects.create(profile=prof, board_result=i2, reason="name_mismatch")

        # 7: entry test pending, then scored
        t = EntryTestScore.objects.create(profile=prof, test_name="NAT", year=2026)
        self.assertIsNone(t.score)
        t.score, t.total = 72, 100
        t.save()

        # 8-10: catalog, shortlist, reminder, approved application, audit trail
        uni = University.objects.create(name="University of the Punjab", city="Lahore", sector="public", hec_recognised=True,
                                        source_url="https://pu.edu.pk", last_verified_date="2026-07-01")
        prog = Program.objects.create(university=uni, name="BS CS", field="computing_it", required_groups=["ICS"],
                                      weight_matric=0.1, weight_inter=0.5, weight_test=0.4, required_test="NAT",
                                      source_url="https://pu.edu.pk", last_verified_date="2026-07-01")
        Merit.objects.create(program=prog, year=2025, closing_merit=78.5, source_url="https://pu.edu.pk", last_verified_date="2026-07-01")
        Shortlist.objects.create(profile=prof, program=prog)
        Reminder.objects.create(profile=prof, program=prog, channel="email", remind_at=now)
        app = Application(profile=prof, program=prog, status="approved", payload=sample("valid_application.json"), approved_at=now)
        app.full_clean()
        app.save()
        AuditTrail.objects.create(actor=u, action="application.approved", object_type="application", object_id=str(app.pk),
                                  metadata={"payload_cnic_last4": "5671"})

        # Right to delete: one delete wipes every student-owned row (audit rows keep no FK to personal data)
        u.delete()
        for model in (Profile, ConsentLog, BoardResult, SubjectMark, ReviewItem, EntryTestScore, Shortlist, Reminder, Application):
            self.assertEqual(model.objects.count(), 0, model.__name__)
        self.assertEqual(University.objects.count(), 1)
