from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models

from .crypto import EncryptedTextField, lookup_hash

# 13 digits; dashes are stripped before saving (XXXXX-XXXXXXX-X on screen).
cnic_validator = RegexValidator(r"^\d{13}$", "CNIC / B-Form must be 13 digits.")


class User(AbstractUser):
    """Student account. Created after CNIC + OTP verification (flow step 2)."""

    cnic_enc = EncryptedTextField(null=True, blank=True)
    cnic_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)  # HMAC of the CNIC, for lookup
    is_b_form = models.BooleanField(default=False)  # under-18 students register with a B-Form
    mobile_enc = EncryptedTextField(null=True, blank=True)
    mobile_verified_at = models.DateTimeField(null=True, blank=True)

    def set_cnic(self, cnic: str):
        cnic = cnic.replace("-", "")
        cnic_validator(cnic)
        self.cnic_enc, self.cnic_hash = cnic, lookup_hash(cnic)


class Profile(models.Model):
    """Identity fetched from NADRA (not typed by the student) plus interests."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    full_name = models.CharField(max_length=200, blank=True)
    father_name = models.CharField(max_length=200, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    identity_verified_at = models.DateTimeField(null=True, blank=True)
    interest_fields = models.JSONField(default=list, blank=True)  # e.g. ["computing_it", "engineering"]
    questionnaire_answers = models.JSONField(default=dict, blank=True)
    notify_email = models.BooleanField(default=True)
    notify_sms = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class ConsentLog(models.Model):
    """Append-only record of consent given/withdrawn. Guardian fields are used when the student is under 18 (A1)."""

    class Kind(models.TextChoices):
        DATA_PROCESSING = "data_processing"
        GUARDIAN = "guardian"

    # null until the account exists: consent is recorded at step 1, before CNIC verification
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="consents", null=True, blank=True)
    kind = models.CharField(max_length=20, choices=Kind)
    granted = models.BooleanField()
    policy_version = models.CharField(max_length=20)
    student_consent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="guardian_rows")  # guardian row -> the student's consent it belongs to
    guardian_cnic_enc = EncryptedTextField(null=True, blank=True)
    guardian_mobile_enc = EncryptedTextField(null=True, blank=True)
    guardian_confirmed_at = models.DateTimeField(null=True, blank=True)  # set when the guardian's OTP is verified
    created_at = models.DateTimeField(auto_now_add=True)


class OtpChallenge(models.Model):
    """One OTP send. The code is stored hashed. Resend rules (E6: 60s gap, max 3) are enforced from these rows."""

    target_hash = models.CharField(max_length=64, db_index=True)  # lookup_hash(mobile)
    cnic_hash = models.CharField(max_length=64, blank=True)  # which pending signup this code belongs to
    cnic_enc = EncryptedTextField(null=True, blank=True)
    identity = models.JSONField(default=dict, blank=True)  # name, father_name, date_of_birth, verified
    mobile_enc = EncryptedTextField(null=True, blank=True)
    consent = models.ForeignKey(ConsentLog, on_delete=models.SET_NULL, null=True, blank=True)
    purpose = models.CharField(max_length=20)  # "student" | "guardian"
    code_hash = models.CharField(max_length=64)
    sent_count = models.PositiveSmallIntegerField(default=1)
    wrong_attempts = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)


class VerificationAttempt(models.Model):
    """CNIC verification tries. E1: 3 failures, then a 30-minute lock, derived from recent failed rows."""

    cnic_hash = models.CharField(max_length=64, db_index=True)
    succeeded = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)


class RateLimitBucket(models.Model):
    """Fixed-window counter for one rate limit. `key` is a keyed hash of scope + client, so no raw IPs, CNICs or numbers are stored."""

    key = models.CharField(max_length=64, unique=True)
    window_start = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)
