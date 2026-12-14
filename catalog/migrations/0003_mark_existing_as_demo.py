from django.db import migrations


def mark_demo(apps, schema_editor):
    # Before the CSV importer existed, the only way to get catalog rows was seed_demo, so every existing row is demo data.
    apps.get_model("catalog", "University").objects.update(is_demo=True)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_catalog_validation")]
    operations = [migrations.RunPython(mark_demo, migrations.RunPython.noop)]
