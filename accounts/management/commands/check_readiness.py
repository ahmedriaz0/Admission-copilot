"""Reports whether the app is ready for real students. Prints names and states only, never a secret value. Exit code 1 if anything is missing.
In DEMO_MODE the strict list below is for information (a demo is never production-ready); the exit code then follows the student-facing list,
which is judged by what a demo needs."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api import readiness

MARK = {readiness.OK: "OK     ", readiness.WARN: "WARN   ", readiness.MISSING: "MISSING"}


class Command(BaseCommand):
    help = "Check settings, migrations, gazette connection, catalog data, chance model, SMS and identity."

    def handle(self, *a, **o):
        rows = readiness.full_report()
        for r in rows:
            self.stdout.write(f"[{MARK[r['state']]}] {r['code']:<17} {r['detail']}")
        missing = [r["code"] for r in rows if r["state"] == readiness.MISSING]
        warn = [r["code"] for r in rows if r["state"] == readiness.WARN]
        self.stdout.write(f"\n{len(rows) - len(missing) - len(warn)} ok, {len(warn)} warning(s), {len(missing)} missing.")
        if settings.DEMO_MODE:
            gaps = readiness.student_not_ready()
            self.stdout.write("")
            self.stdout.write("DEMO MODE: identity and SMS are simulated and the data is placeholder, so the strict list above is not the test here.")
            self.stdout.write("What a student would still see as missing in this demo: " + (", ".join(gaps) if gaps else "nothing."))
            if gaps:
                raise CommandError("Demo not ready: " + ", ".join(gaps) + " (run seed_demo and train_chance_model --synthetic)")
            return
        if missing:
            raise CommandError("Not ready: " + ", ".join(missing))
