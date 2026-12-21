import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import Profile, User
from catalog.models import Program, University
from results.models import BoardResult

from .models import Application, AuditTrail
from .validation import validate_application_payload

SAMPLES = Path(__file__).resolve().parent.parent / "schemas" / "samples"


def sample(name):
    return json.loads((SAMPLES / name).read_text())


class SchemaTests(TestCase):
    def test_valid_sample_passes(self):
        validate_application_payload(sample("valid_application.json"))

    def test_missing_approval_fails(self):
        with self.assertRaisesMessage(ValidationError, "approval"):
            validate_application_payload(sample("invalid_missing_approval.json"))

    def test_dashed_cnic_fails(self):
        with self.assertRaisesMessage(ValidationError, "cnic"):
            validate_application_payload(sample("invalid_bad_cnic.json"))

    def test_approved_application_requires_valid_payload(self):
        u = University.objects.create(name="University of the Punjab", city="Lahore", sector="public", source_url="https://pu.edu.pk", last_verified_date="2026-07-01")
        p = Program.objects.create(university=u, name="BS CS", field="computing_it", weight_matric=0.1, weight_inter=0.9,
                                   source_url="https://pu.edu.pk", last_verified_date="2026-07-01")
        prof = Profile.objects.create(user=User.objects.create(username="s"))
        app = Application(profile=prof, program=p, status="approved", payload={})
        with self.assertRaises(ValidationError):
            app.full_clean()
        app.payload = sample("valid_application.json")
        app.full_clean()


class ModelRuleTests(TestCase):
    def test_audit_trail_is_immutable(self):
        row = AuditTrail.objects.create(action="application.approved", object_type="application", object_id="1")
        row.action = "x"
        with self.assertRaises(PermissionError):
            row.save()
        with self.assertRaises(PermissionError):
            row.delete()

    def test_one_result_per_level(self):
        prof = Profile.objects.create(user=User.objects.create(username="s"))
        kw = dict(profile=prof, level="matric_10", board="BISE Lahore", roll_number=1, year=2024)
        BoardResult.objects.create(**kw)
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            BoardResult.objects.create(**kw)
