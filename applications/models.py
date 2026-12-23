from django.conf import settings
from django.db import models

from . import payload as snapshot
from .validation import validate_application_payload


class Application(models.Model):
    """Django-side tracker for one application. The auto-apply service (D6.1) keeps its own encrypted copy."""

    class Status(models.TextChoices):
        DRAFT = "draft"
        AWAITING_APPROVAL = "awaiting_approval"
        APPROVED = "approved"
        SUBMITTED = "submitted"
        FAILED = "failed"
        WITHDRAWN = "withdrawn"

    class Mode(models.TextChoices):
        AUTO = "auto"  # not used: there is no automatic submission. Kept so old rows stay valid.
        DATA_PACK = "data_pack"  # guided mode: the student submits on the official portal
        MOCK = "mock"  # demo only: submitted to the local mock portal. Nothing was sent to PU.

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="applications")
    program = models.ForeignKey("catalog.Program", on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    mode = models.CharField(max_length=10, choices=Mode, default=Mode.DATA_PACK)
    payload = models.JSONField(default=dict)
    approved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    external_ref = models.CharField(max_length=100, blank=True)
    extra = models.JSONField(default=dict, blank=True)  # answers to the items the profile does not hold (applications/pu/requirements.py)
    mock_ref = models.CharField(max_length=60, blank=True)  # reference from the local mock portal; never a real PU reference
    mock_submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        # Only approved or later applications carry a complete payload.
        if self.status not in (self.Status.DRAFT, self.Status.AWAITING_APPROVAL, self.Status.WITHDRAWN):
            validate_application_payload(snapshot.full(self))


class Shortlist(models.Model):
    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="shortlist")
    program = models.ForeignKey("catalog.Program", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "program"], name="one_shortlist_entry")]


class Reminder(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email"
        SMS = "sms"

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="reminders")
    program = models.ForeignKey("catalog.Program", on_delete=models.CASCADE)
    channel = models.CharField(max_length=5, choices=Channel)
    remind_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)


class AuditTrail(models.Model):
    """Immutable log: rows can be added, never changed or deleted through the ORM."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=50)  # e.g. "application.approved", "application.submitted"
    object_type = models.CharField(max_length=50)
    object_id = models.CharField(max_length=50)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError("AuditTrail rows are immutable")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditTrail rows are immutable")
