from django.conf import settings
from django.db import models


class StudentResult(models.Model):
    """Read-only view of the gazette parser's Supabase table. The parser owns it; Django never migrates or writes it.

    shortcut: father_name and per-subject marks are not extracted by the parser yet; add them here once D2.1 does.
    """

    roll_number = models.BigIntegerField()
    name = models.TextField(null=True)
    marks = models.IntegerField(null=True)
    board = models.TextField()
    group = models.TextField(null=True)
    class_level = models.IntegerField(db_column="class")  # 9, 10, 11 or 12
    year = models.IntegerField()
    created_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "student_results"


class BoardResult(models.Model):
    """One exam result linked to a student's profile (Matric 9/10, Inter Part I/II)."""

    class Level(models.TextChoices):
        MATRIC_9 = "matric_9"
        MATRIC_10 = "matric_10"
        INTER_1 = "inter_1"
        INTER_2 = "inter_2"

    class Source(models.TextChoices):
        GAZETTE = "gazette"  # matched to a parsed gazette record (the only editable-free source)
        SELF_REPORTED = "self_reported"  # A4 / E2: manual entry, pending verification

    class Status(models.TextChoices):
        VERIFIED = "verified"
        PROVISIONAL = "provisional"  # A2: Part-II awaited, estimates only
        PENDING_VERIFICATION = "pending_verification"

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="board_results")
    level = models.CharField(max_length=10, choices=Level)
    board = models.CharField(max_length=100)
    roll_number = models.BigIntegerField()
    year = models.PositiveSmallIntegerField()
    exam_group = models.CharField(max_length=50, blank=True)  # Pre-Medical, Pre-Engineering, ICS, I.Com, FA
    marks_obtained = models.PositiveIntegerField(null=True, blank=True)  # null while a result is awaited
    marks_total = models.PositiveIntegerField(null=True, blank=True)
    father_name = models.CharField(max_length=200, blank=True)  # filled once the parser extracts it
    source = models.CharField(max_length=20, choices=Source, default=Source.GAZETTE)
    status = models.CharField(max_length=24, choices=Status, default=Status.VERIFIED)
    gazette_record_id = models.BigIntegerField(null=True, blank=True)  # StudentResult.id; no FK, separate owner
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "level"], name="one_result_per_level")]


class SubjectMark(models.Model):
    board_result = models.ForeignKey(BoardResult, on_delete=models.CASCADE, related_name="subjects")
    subject = models.CharField(max_length=100)
    marks_obtained = models.PositiveIntegerField(null=True, blank=True)
    marks_total = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["board_result", "subject"], name="one_mark_per_subject")]


class ReviewItem(models.Model):
    """Manual review queue: E3 name mismatch, E2 uploaded result cards."""

    class Reason(models.TextChoices):
        NAME_MISMATCH = "name_mismatch"
        NOT_FOUND = "not_found"

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="review_items")
    board_result = models.ForeignKey(BoardResult, on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.CharField(max_length=20, choices=Reason)
    detail = models.TextField(blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class EntryTestScore(models.Model):
    """Flow step 7. A row with score=null means the test is 'pending'."""

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="entry_tests")
    test_name = models.CharField(max_length=50)  # ECAT, MDCAT, NAT, NTS, university-specific
    year = models.PositiveSmallIntegerField()
    score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    total = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "test_name", "year"], name="one_score_per_test")]
