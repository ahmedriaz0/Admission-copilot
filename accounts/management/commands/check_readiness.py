"""Reports whether the app is ready for real students. Prints names and states only, never a secret value. Exit code 1 if anything is missing."""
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
        if missing:
            raise CommandError("Not ready: " + ", ".join(missing))
