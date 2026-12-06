from django.db import models


class Sourced(models.Model):
    """Business rule 5: every merit, fee and deadline links to an official source with a last-verified date."""

    source_url = models.URLField()
    last_verified_date = models.DateField()

    class Meta:
        abstract = True


class University(Sourced):
    class Sector(models.TextChoices):
        PUBLIC = "public"
        PRIVATE = "private"

    name = models.CharField(max_length=200, unique=True)
    city = models.CharField(max_length=100)
    sector = models.CharField(max_length=10, choices=Sector)
    hec_recognised = models.BooleanField(default=False)
    hostel_available = models.BooleanField(default=False)


class Program(Sourced):
    class Accreditation(models.TextChoices):
        NOT_REQUIRED = "not_required"
        ACCREDITED = "accredited"
        NOT_ACCREDITED = "not_accredited"  # never recommended; shown with a warning

    university = models.ForeignKey(University, on_delete=models.CASCADE, related_name="programs")
    name = models.CharField(max_length=200)  # e.g. BS Computer Science
    field = models.CharField(max_length=50)  # broad field: engineering, medical_allied, computing_it, ...
    accreditation_body = models.CharField(max_length=10, blank=True)  # PEC, PMDC, NCEAC, PBC
    accreditation_status = models.CharField(max_length=20, choices=Accreditation, default=Accreditation.NOT_REQUIRED)
    required_groups = models.JSONField(default=list)  # Inter groups allowed, e.g. ["Pre-Engineering", "ICS"]
    min_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Merit formula: aggregate = w_matric*matric% + w_inter*inter% + w_test*test% (weights sum to 1)
    weight_matric = models.DecimalField(max_digits=4, decimal_places=3)
    weight_inter = models.DecimalField(max_digits=4, decimal_places=3)
    weight_test = models.DecimalField(max_digits=4, decimal_places=3, default=0)
    required_test = models.CharField(max_length=50, blank=True)  # ECAT, MDCAT, NAT... blank if none
    seats = models.PositiveIntegerField(null=True, blank=True)
    fee_admission = models.PositiveIntegerField(null=True, blank=True)  # PKR
    fee_per_semester = models.PositiveIntegerField(null=True, blank=True)
    fee_hostel = models.PositiveIntegerField(null=True, blank=True)
    deadline = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["university", "name"], name="one_program_name_per_university")]


class Merit(Sourced):
    """Closing merit for one program, year and category (open merit or a quota)."""

    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="merits")
    year = models.PositiveSmallIntegerField()
    category = models.CharField(max_length=50, default="open")
    closing_merit = models.DecimalField(max_digits=6, decimal_places=3)
    seats = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["program", "year", "category"], name="one_merit_per_year_category")]
