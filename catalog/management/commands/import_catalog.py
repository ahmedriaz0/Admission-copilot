"""Import universities, programs and merits from CSV. See catalog/csv_templates/GUIDE.md."""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalog.importer import ORDER, import_files, reports_csv


class Command(BaseCommand):
    help = "Validate and import catalog CSV files. Nothing is written if any row is bad (unless --skip-bad-rows)."

    def add_arguments(self, p):
        p.add_argument("--dir", help="Folder holding universities.csv, programs.csv and merits.csv (any may be missing)")
        for k in ORDER:
            p.add_argument(f"--{k}", help=f"Path to {k}.csv")
        p.add_argument("--dry-run", action="store_true", help="Validate only; write nothing")
        p.add_argument("--skip-bad-rows", action="store_true", help="Import the good rows and report the bad ones")
        p.add_argument("--report", help="Write the problem list to this CSV file")

    def handle(self, *args, **o):
        paths = {k: o[k] for k in ORDER if o.get(k)}
        if o["dir"]:
            for k in ORDER:
                f = Path(o["dir"]) / f"{k}.csv"
                if f.exists():
                    paths.setdefault(k, str(f))
        if not paths:
            raise CommandError("Give --dir, or at least one of --universities / --programs / --merits.")
        files = {k: Path(v).read_text(encoding="utf-8-sig") for k, v in paths.items()}
        reports = import_files(files, dry_run=o["dry_run"], skip_bad=o["skip_bad_rows"])
        for r in reports:
            self.stdout.write(r.text())
        if o["report"]:
            Path(o["report"]).write_text(reports_csv(reports), encoding="utf-8")
        bad = sum(r.bad_rows for r in reports)
        if o["dry_run"]:
            self.stdout.write("Dry run: nothing was written.")
        elif bad and not o["skip_bad_rows"]:
            raise CommandError(f"{bad} bad row(s): nothing was imported. Fix the rows above and run again.")
        elif bad:
            self.stdout.write(f"Imported the good rows; {bad} bad row(s) were skipped.")
        else:
            self.stdout.write("Import complete.")
