import re
from datetime import date
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

# Broad fields of study shown to students (flow step 5).
FIELDS = [
    ("engineering", "Engineering"), ("medical_allied", "Medical & Allied Health"), ("computing_it", "Computing & IT"),
    ("business_commerce", "Business & Commerce"), ("natural_sciences", "Natural Sciences"),
    ("social_sciences", "Social Sciences"), ("arts_humanities", "Arts & Humanities"), ("law", "Law"), ("agriculture", "Agriculture"),
]
# Intermediate groups the gazette parser reports. An empty list on a program means "any group".
GROUPS = ["Pre-Medical", "Pre-Engineering", "ICS", "I.Com", "FA"]
# Council accreditation bodies: PEC engineering, PMDC medical/dental, NCEAC computing, PBC law.
BODIES = [("PEC", "PEC"), ("PMDC", "PMDC"), ("NCEAC", "NCEAC"), ("PBC", "PBC")]
# Hosts that mean "someone forgot to put the real link in".
PLACEHOLDER_HOSTS = ("example.com", "example.org", "example.net", "example.edu.pk", "localhost")
WEIGHT_TOLERANCE = 0.001


def check_source_url(url):
    host = (urlparse(url).hostname or "").lower()
    if urlparse(url).scheme not in ("http", "https") or not host:
        raise ValidationError("source_url must be an http(s) link.")
    if host.endswith(PLACEHOLDER_HOSTS) or host.endswith((".invalid", ".example", ".test")):
        raise ValidationError("source_url is a placeholder. Use the official page the figure came from.")


class Sourced(models.Model):
    """Business rule 5: every merit, fee and deadline links to an official source with a last-verified date."""

    source_url = models.URLField(max_length=500)
    last_verified_date = models.DateField()

    class Meta:
        abstract = True

    def clean(self):
        errors = {}
        if self.source_url:
            try:
                check_source_url(self.source_url)
            except ValidationError as e:
                errors["source_url"] = e.messages
        if self.last_verified_date and self.last_verified_date > date.today():
            errors["last_verified_date"] = "Verification date cannot be in the future."
        if errors:
            raise ValidationError(errors)


class University(Sourced):
    class Sector(models.TextChoices):
        PUBLIC = "public"
        PRIVATE = "private"

    name = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    sector = models.CharField(max_length=10, choices=Sector)
    hec_recognised = models.BooleanField(default=False)
    hostel_available = models.BooleanField(default=False)
    # Short names students use ("PU", "Punjab University"). Used by the chatbot to recognise the university; never shown as facts.
    aliases = models.JSONField(default=list, blank=True, help_text='List of short names, e.g. ["PU", "Punjab University"].')
    # Placeholder rows created by seed_demo. Only visible when DEMO_MODE is on; the importer never touches them.
    is_demo = models.BooleanField(default=False, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["name", "is_demo"], name="one_university_name_per_kind")]
        verbose_name_plural = "universities"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        a = self.aliases
        if not isinstance(a, list) or any(not isinstance(x, str) or not x.strip() or len(x) > 40 or not re.fullmatch(r"[\w .&'-]+", x) for x in a):
            raise ValidationError({"aliases": "Aliases must be a list of short names (letters, digits, spaces, . & ' -; at most 40 characters)."})


class VisibleProgramManager(models.Manager):
    """Programs a student may see: PU only, and demo rows only in DEMO_MODE."""

    def get_queryset(self):
        qs = super().get_queryset().filter(university__name=settings.PLATFORM_UNIVERSITY)
        return qs if settings.DEMO_MODE else qs.filter(university__is_demo=False)


class Program(Sourced):
    class Accreditation(models.TextChoices):
        NOT_REQUIRED = "not_required"
        ACCREDITED = "accredited"
        NOT_ACCREDITED = "not_accredited"  # never recommended; shown with a warning

    university = models.ForeignKey(University, on_delete=models.CASCADE, related_name="programs")
    name = models.CharField(max_length=200)  # e.g. BS Computer Science
    field = models.CharField(max_length=50, choices=FIELDS)
    accreditation_body = models.CharField(max_length=10, blank=True, choices=BODIES)
    accreditation_status = models.CharField(max_length=20, choices=Accreditation, default=Accreditation.NOT_REQUIRED)
    required_groups = models.JSONField(default=list, blank=True)  # subset of GROUPS; empty = any group
    min_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                         validators=[MinValueValidator(0), MaxValueValidator(100)])
    # Merit formula: aggregate = w_matric*matric% + w_inter*inter% + w_test*test% (weights sum to 1)
    weight_matric = models.DecimalField(max_digits=4, decimal_places=3, validators=[MinValueValidator(0), MaxValueValidator(1)])
    weight_inter = models.DecimalField(max_digits=4, decimal_places=3, validators=[MinValueValidator(0), MaxValueValidator(1)])
    weight_test = models.DecimalField(max_digits=4, decimal_places=3, default=0, validators=[MinValueValidator(0), MaxValueValidator(1)])
    required_test = models.CharField(max_length=50, blank=True)  # ECAT, MDCAT, NAT... blank if none
    seats = models.PositiveIntegerField(null=True, blank=True)
    fee_admission = models.PositiveIntegerField(null=True, blank=True)  # PKR
    fee_per_semester = models.PositiveIntegerField(null=True, blank=True)
    fee_hostel = models.PositiveIntegerField(null=True, blank=True)
    deadline = models.DateField(null=True, blank=True)

    objects = models.Manager()
    visible = VisibleProgramManager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["university", "name"], name="one_program_name_per_university")]

    def __str__(self):
        return f"{self.name}, {self.university}"

    def clean(self):
        super().clean()
        errors = {}
        total = float(self.weight_matric or 0) + float(self.weight_inter or 0) + float(self.weight_test or 0)
        if self.weight_matric is not None and self.weight_inter is not None and abs(total - 1) > WEIGHT_TOLERANCE:
            errors["weight_matric"] = f"Matric, Inter and test weights must add up to 1 (they add up to {total:g})."
        if float(self.weight_test or 0) > 0 and not self.required_test:
            errors["required_test"] = "A test weight needs the test name (for example ECAT)."
        if float(self.weight_test or 0) == 0 and self.required_test:
            errors["weight_test"] = "A required test needs a weight above 0."
        if self.accreditation_status == self.Accreditation.ACCREDITED and not self.accreditation_body:
            errors["accreditation_body"] = "Accredited programs must name the accrediting body (PEC, PMDC, NCEAC or PBC)."
        if self.accreditation_status == self.Accreditation.NOT_REQUIRED and self.accreditation_body:
            errors["accreditation_status"] = "A program with a council body cannot be 'not_required'; use accredited or not_accredited."
        groups = self.required_groups
        if not isinstance(groups, list) or any(g not in GROUPS for g in groups):
            errors["required_groups"] = f"Groups must be a list drawn from {', '.join(GROUPS)}."
        if errors:
            raise ValidationError(errors)


class Merit(Sourced):
    """Closing merit for one program, year and category (open merit or a quota)."""

    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="merits")
    year = models.PositiveSmallIntegerField(validators=[MinValueValidator(2000)])
    category = models.CharField(max_length=50, default="open")
    closing_merit = models.DecimalField(max_digits=6, decimal_places=3, validators=[MinValueValidator(0), MaxValueValidator(100)])
    seats = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["program", "year", "category"], name="one_merit_per_year_category")]

    def clean(self):
        super().clean()
        if self.year and self.year > date.today().year:
            raise ValidationError({"year": "Merit year cannot be in the future."})


class ChanceModelFit(models.Model):
    """One trained chance model (see catalog/chance.py). Real fits come from real merits; synthetic fits exist only for demo mode."""

    class Source(models.TextChoices):
        REAL = "real"
        SYNTHETIC = "synthetic"

    created_at = models.DateTimeField(auto_now_add=True)
    data_source = models.CharField(max_length=10, choices=Source)
    params = models.JSONField()  # beta, sigma, n_forecasts
    metrics = models.JSONField()  # hold-out accuracy, Brier, calibration, reliability table
    report = models.TextField()
    usable = models.BooleanField(help_text="False when hold-out calibration failed; unusable fits are never served.")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.data_source} fit {self.created_at:%Y-%m-%d} (holdout {self.metrics.get('holdout_year')})"


def active_fit():
    """The fit the app may use right now. Synthetic fits are only ever served in DEMO_MODE."""
    qs = ChanceModelFit.objects.filter(usable=True)
    if not settings.DEMO_MODE:
        qs = qs.filter(data_source=ChanceModelFit.Source.REAL)
    return qs.first()
