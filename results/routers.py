from django.conf import settings


class GazetteRouter:
    """Reads of StudentResult go to the read-only gazette database when one is configured. Nothing is ever migrated there."""

    TABLES = ("student_results", "student_subject_marks")

    def db_for_read(self, model, **hints):
        if model._meta.db_table in self.TABLES and "gazette" in settings.DATABASES:
            return "gazette"

    def db_for_write(self, model, **hints):
        if model._meta.db_table in self.TABLES:
            raise RuntimeError(f"{model._meta.db_table} is read-only")

    def allow_migrate(self, db, app_label, **hints):
        if db == "gazette":
            return False
