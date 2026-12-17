from django.db import migrations

from applications.payload import strip


def forwards(apps, schema_editor):
    """Replace the plain CNIC and mobile in every stored payload by keyed hashes (computed first, from the stored values, so old
    applications are not seen as 'changed')."""
    Application = apps.get_model("applications", "Application")
    for a in Application.objects.all():
        if "cnic" in a.payload.get("applicant", {}) and "identity_hashes" not in a.payload:
            Application.objects.filter(pk=a.pk).update(payload=strip(a.payload))


def backwards(apps, schema_editor):
    """Not an exact undo: the plain numbers are gone, so they are copied back from the student's CURRENT encrypted record."""
    Application = apps.get_model("applications", "Application")
    for a in Application.objects.select_related("profile__user"):
        p = a.payload
        if p.pop("identity_hashes", None) is not None:
            u = a.profile.user
            p["applicant"]["cnic"], p["applicant"]["mobile"] = u.cnic_enc, u.mobile_enc
            Application.objects.filter(pk=a.pk).update(payload=p)


class Migration(migrations.Migration):
    dependencies = [("applications", "0001_initial"), ("accounts", "0005_rate_limit_bucket")]
    operations = [migrations.RunPython(forwards, backwards)]
