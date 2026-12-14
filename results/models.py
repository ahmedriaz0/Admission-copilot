from django.conf import settings
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver


class StudentResult(models.Model):
    """Read-only view of the gazette parser's Supabase table. The parser owns it; Django never migrates or writes it.

    father_name is declared here but the parser's table may not have the column yet; results/gazette.py checks before reading it.
    Per-subject marks: see docs/gazette_parser_contract.md.
    """

    roll_number = models.BigIntegerField()
    name = models.TextField(null=True)
    marks = models.IntegerField(null=True)
    father_name = models.TextField(null=True)  # column exists only once the parser ships it; see results/gazette.py
    board = models.TextField()
    group = models.TextField(null=True)
    class_level = models.IntegerField(db_column="class")  # 9, 10, 11 or 12
    year = models.IntegerField()
    created_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "student_results"


class StudentSubjectMark(models.Model):
    """Read-only view of the parser's per-subject table (docs/gazette_parser_contract.md). May not exist until the parser ships it."""

    result_id = models.BigIntegerField()  # student_results.id
    subject = models.TextField()
    marks = models.IntegerField(null=True)  # null = absent in this subject
    marks_total = models.IntegerField()

    class Meta:
        managed = False
        db_table = "student_subject_marks"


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
        REJECTED = "rejected"  # a reviewer found the entry did not match its evidence; ignored in every calculation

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
        CARD_UPLOADED = "card_uploaded"  # a student uploaded a result card for a self-reported result

    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="review_items")
    board_result = models.ForeignKey(BoardResult, on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.CharField(max_length=20, choices=Reason)
    detail = models.TextField(blank=True)
    decision = models.CharField(max_length=10, blank=True)  # verified | rejected | dismissed
    note = models.TextField(blank=True)  # reviewer's reason; deleted with the student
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


class ResultCard(models.Model):
    """An uploaded result card (PDF/JPG/PNG) backing a self-reported result. The file lives encrypted in private storage."""

    board_result = models.OneToOneField(BoardResult, on_delete=models.CASCADE, related_name="card")
    profile = models.ForeignKey("accounts.Profile", on_delete=models.CASCADE, related_name="result_cards")
    storage_name = models.CharField(max_length=32, unique=True)  # random hex; the file name on disk
    content_type = models.CharField(max_length=30)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)  # of the original file, to spot a swapped file later
    created_at = models.DateTimeField(auto_now_add=True)


@receiver(post_delete, sender=ResultCard)
def _remove_card_file(sender, instance, **kwargs):
    """Covers every way a card row can go: re-upload, deleting the result, deleting the account."""
    from . import storage
    transaction.on_commit(lambda: storage.remove(instance.storage_name))
