"""Catalog import rules. Every university and number here is fictional test data."""
import csv
import io
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from .importer import COLUMNS, import_files, reports_csv
from .models import Merit, Program, University

SRC = "https://fictional-uni.edu.pk/admissions"
TEMPLATES = Path(__file__).resolve().parent / "csv_templates"


def make_csv(kind, *rows, drop=(), **overrides):
    """Build CSV text from dict rows, filling defaults for any column not given."""
    defaults = {
        "universities": dict(name="Fictional University", city="Lahore", sector="public", hec_recognised="yes", hostel_available="no",
                             source_url=SRC, last_verified_date="2026-11-01"),
        "programs": dict(university="Fictional University", name="BS Testing", field="computing_it", accreditation_status="accredited",
                         accreditation_body="NCEAC", required_groups="ICS;Pre-Engineering", min_percentage="60", weight_matric="0.10",
                         weight_inter="0.50", weight_test="0.40", required_test="NAT", seats="50", fee_admission="1000",
                         fee_per_semester="2000", fee_hostel="", deadline="2027-01-31", source_url=SRC, last_verified_date="2026-11-01"),
        "merits": dict(university="Fictional University", program="BS Testing", year="2025", category="", closing_merit="80.5",
                       seats="", source_url=SRC, last_verified_date="2026-11-01"),
    }[kind]
    cols = [c for c in COLUMNS[kind] if c not in drop]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows or [{}]:
        row = {**defaults, **overrides, **r}
        w.writerow([row.get(c, "") for c in cols])
    return buf.getvalue()


def run(files, **kw):
    return import_files(files, **kw)


def problems(reports):
    return [(p[0], p[2], p[3]) for r in reports for p in r.problems]


class ImporterTests(TestCase):
    def full(self):
        return {"universities": make_csv("universities"), "programs": make_csv("programs"), "merits": make_csv("merits")}

    def test_good_files_import_and_reimport_updates(self):
        reps = run(self.full())
        self.assertEqual([(r.created, r.updated, r.imported) for r in reps], [(1, 0, True)] * 3)
        p = Program.objects.get()
        self.assertEqual((str(p.weight_test), p.required_groups, p.university.is_demo), ("0.400", ["ICS", "Pre-Engineering"], False))
        self.assertEqual(Merit.objects.get().category, "open")
        reps = run(self.full())
        self.assertEqual([(r.created, r.updated) for r in reps], [(0, 1)] * 3)
        self.assertEqual((University.objects.count(), Program.objects.count(), Merit.objects.count()), (1, 1, 1))

    def test_every_row_needs_source_and_verification_date(self):
        for kind in ("universities", "programs", "merits"):
            for col in ("source_url", "last_verified_date"):
                files = self.full()
                files[kind] = make_csv(kind, **{col: ""})
                found = problems(run(files, dry_run=True))
                self.assertIn(col, [f for _, f, _ in found], f"{kind}.{col}")

    def test_bad_values_are_rejected_with_reasons(self):
        cases = [
            ("universities", dict(source_url="https://example.com/x"), "source_url", "placeholder"),
            ("universities", dict(source_url="ftp://x.edu.pk"), "source_url", ""),
            ("universities", dict(last_verified_date="2999-01-01"), "last_verified_date", "future"),
            ("universities", dict(last_verified_date="01/11/2026"), "last_verified_date", "YYYY-MM-DD"),
            ("universities", dict(sector="semi"), "sector", "public or private"),
            ("universities", dict(hec_recognised="maybe"), "hec_recognised", "yes or no"),
            ("programs", dict(accreditation_body=""), "accreditation_body", "must name the accrediting body"),
            ("programs", dict(accreditation_body="XYZ"), "accreditation_body", ""),
            ("programs", dict(accreditation_status="not_required"), "accreditation_status", "council body"),
            ("programs", dict(weight_matric="0.5"), "weight_matric", "add up to 1"),
            ("programs", dict(weight_matric="10", weight_inter="50", weight_test="40"), "weight_matric", "fractions"),
            ("programs", dict(required_test=""), "required_test", "needs the test name"),
            ("programs", dict(weight_matric="0.5", weight_inter="0.5", weight_test="0"), "weight_test", "needs a weight"),
            ("programs", dict(required_groups="Arts"), "required_groups", "Groups must be"),
            ("programs", dict(field="astrology"), "field", ""),
            ("programs", dict(university="Nowhere University"), "university", "not in the catalog"),
            ("programs", dict(seats="many"), "seats", "whole number"),
            ("merits", dict(closing_merit="120"), "closing_merit", ""),
            ("merits", dict(year="2999"), "year", "future"),
            ("merits", dict(program="No Such Program"), "program", "not in the catalog"),
        ]
        for kind, override, fld, text in cases:
            files = self.full()
            files[kind] = make_csv(kind, **override)
            reps = run(files, dry_run=True)
            hits = [m for _, f, m in problems(reps) if f == fld]
            self.assertTrue(hits, f"{kind} {override} was accepted")
            self.assertTrue(any(text.lower() in m.lower() for m in hits), f"{kind} {override}: {hits}")

    def test_one_bad_row_imports_nothing_by_default(self):
        files = {"universities": make_csv("universities", {}, {"name": "Second University", "sector": "nope"})}
        reps = run(files)
        self.assertEqual((University.objects.count(), reps[0].imported, reps[0].bad_rows), (0, False, 1))

    def test_skip_bad_rows_imports_the_good_ones(self):
        files = {"universities": make_csv("universities", {}, {"name": "Second University", "sector": "nope"})}
        reps = run(files, skip_bad=True)
        self.assertEqual((University.objects.count(), reps[0].imported), (1, True))

    def test_dry_run_writes_nothing(self):
        reps = run(self.full(), dry_run=True)
        self.assertEqual(University.objects.count(), 0)
        self.assertEqual([r.created for r in reps], [1, 1, 1])  # reports what it would do
        self.assertIn("would be created", reps[0].text())

    def test_duplicate_rows_and_header_problems(self):
        reps = run({"universities": make_csv("universities", {}, {})}, dry_run=True)
        self.assertIn("duplicate of line 2", reps[0].problems[0][3])
        reps = run({"universities": make_csv("universities", drop=("source_url",))}, dry_run=True)
        self.assertIn("Required column is missing", reps[0].problems[0][3])
        reps = run({"universities": "name,city,sector,hec_recognised,hostel_available,source_url,last_verified_date,colour\n"}, dry_run=True)
        self.assertIn("Unknown column", reps[0].problems[0][3])

    def test_reports_name_line_and_reason(self):
        reps = run({"universities": make_csv("universities", sector="nope")}, dry_run=True)
        self.assertIn("line 2 (Fictional University): sector", reps[0].text())
        rows = list(csv.reader(io.StringIO(reports_csv(reps))))
        self.assertEqual((rows[0], rows[1][:2]), (["file", "line", "row", "field", "problem"], ["universities.csv", "2"]))

    def test_demo_rows_are_never_touched(self):
        demo = University.objects.create(name="Fictional University", city="Karachi", sector="private", is_demo=True,
                                         source_url=SRC, last_verified_date="2026-01-01")
        run(self.full())
        demo.refresh_from_db()
        self.assertEqual((demo.city, University.objects.count()), ("Karachi", 2))  # real row created next to it

    def test_templates_only_fail_because_of_the_example_marker(self):
        files = {k: (TEMPLATES / f"{k}.csv").read_text(encoding="utf-8") for k in COLUMNS}
        reps = run(files, dry_run=True)
        self.assertTrue(all(r.rows == 1 for r in reps))
        self.assertTrue(all("placeholder" in m for _, f, m in problems(reps) if f == "source_url"))
        self.assertTrue(all(f in ("source_url", "university", "program") for _, f, _ in problems(reps)))


class CommandTests(TestCase):
    def write(self, d, name, text):
        (Path(d) / name).write_text(text, encoding="utf-8")

    def test_command_imports_dir_and_writes_report(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "universities.csv", make_csv("universities"))
            self.write(d, "programs.csv", make_csv("programs"))
            call_command("import_catalog", dir=d, stdout=io.StringIO())
            self.assertEqual(Program.objects.count(), 1)

    def test_command_fails_loudly_on_bad_rows_and_writes_report(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "universities.csv", make_csv("universities", sector="nope"))
            with self.assertRaises(CommandError):
                call_command("import_catalog", dir=d, report=str(Path(d) / "p.csv"), stdout=io.StringIO())
            self.assertIn("sector", (Path(d) / "p.csv").read_text())
            self.assertEqual(University.objects.count(), 0)


class AdminTests(TestCase):
    def test_import_page_requires_staff_and_runs_import(self):
        self.assertEqual(self.client.get("/admin/catalog/university/import-csv/", HTTP_HOST="localhost").status_code, 302)
        User = get_user_model()
        User.objects.create_superuser("boss", password="pw-for-test-only-123")
        self.client.login(username="boss", password="pw-for-test-only-123")
        r = self.client.post("/admin/catalog/university/import-csv/", HTTP_HOST="localhost", data={
            "kind": "universities", "file": SimpleUploadedFile("u.csv", make_csv("universities").encode()), "dry_run": ""})
        self.assertContains(r, "1 created")
        self.assertEqual(University.objects.count(), 1)
        self.assertEqual(self.client.get("/admin/catalog/university/", HTTP_HOST="localhost").status_code, 200)
        self.assertEqual(self.client.get("/admin/catalog/university/import-csv/template/programs/", HTTP_HOST="localhost").status_code, 200)


class VisibilityTests(TestCase):
    def setUp(self):
        for demo in (True, False):
            u = University.objects.create(name=f"U demo={demo}", city="X", sector="public", is_demo=demo, hec_recognised=True,
                                          source_url=SRC, last_verified_date="2026-01-01")
            Program.objects.create(university=u, name="P", field="law", weight_matric=0.5, weight_inter=0.5,
                                   source_url=SRC, last_verified_date="2026-01-01")

    @override_settings(DEMO_MODE=False)
    def test_production_hides_demo_rows(self):
        self.assertEqual([p.university.is_demo for p in Program.visible.all()], [False])

    @override_settings(DEMO_MODE=True)
    def test_demo_mode_shows_all(self):
        self.assertEqual(Program.visible.count(), 2)

    def test_seed_demo_rows_are_flagged(self):
        with override_settings(DEMO_MODE=True):
            call_command("seed_demo", verbosity=0)
        self.assertFalse(University.objects.filter(is_demo=False).exclude(name__startswith="U demo").exists())
        self.assertTrue(University.objects.filter(name="UET Lahore", is_demo=True).exists())


class AliasTests(TestCase):
    def test_aliases_import_update_clear_and_validate(self):
        run(self.files(aliases="PU; Punjab University"))
        self.assertEqual(University.objects.get().aliases, ["PU", "Punjab University"])
        run(self.files(aliases=""))
        self.assertEqual(University.objects.get().aliases, [])  # a blank cell clears them
        bad = problems(run(self.files(aliases="ok;bad<script>"), dry_run=True))
        self.assertIn("aliases", [f for _, f, _ in bad])

    def files(self, **uni):
        return {"universities": make_csv("universities", **uni)}

    def test_old_files_without_the_column_still_import(self):
        reps = run({"universities": make_csv("universities", drop=("aliases",))})
        self.assertEqual(reps[0].created, 1)
