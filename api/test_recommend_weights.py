"""D4.2: recommendation weights live in settings, must sum to 1, and the sensitivity report works. Fictional data."""
import os
import subprocess
import sys
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import Profile, User
from api import engine
from api.test_gap_plan import SRC, YEAR, fit
from catalog.models import Merit, Program, University
from results.models import BoardResult

BASE = Path(__file__).resolve().parent.parent


def settings_error(chance, fit_w):
    """Import settings in a fresh process with these weights; return (exit code, stderr)."""
    code = "import sys, os; sys.argv=['manage.py','test']; os.environ['DJANGO_SETTINGS_MODULE']='config.settings'; from django.conf import settings; settings.RECOMMEND_WEIGHT_CHANCE"
    env = {**os.environ, "RECOMMEND_WEIGHT_CHANCE": chance, "RECOMMEND_WEIGHT_FIT": fit_w}
    p = subprocess.run([sys.executable, "-c", code], cwd=BASE, env=env, capture_output=True, text=True)
    return p.returncode, p.stderr


def make_catalog(extra=0):
    u = University.objects.create(name="University of the Punjab", city="X", sector="public", hec_recognised=True, source_url=SRC, last_verified_date=date(2026, 1, 1))
    progs = {}
    more = [(f"BS Extra {i}", ("law", "agriculture")[i % 2], 60.0 + 3 * i) for i in range(extra)]
    for name, field, merit in (("BS Hard Dream", "law", 95.0), ("BS Easy Other", "agriculture", 50.0), ("BS Easy Same", "law", 55.0), *more):
        p = Program.objects.create(university=u, name=name, field=field, weight_matric=0.4, weight_inter=0.6, source_url=SRC,
                                   last_verified_date=date(2026, 1, 1))
        for y in (YEAR - 1, YEAR):
            Merit.objects.create(program=p, year=y, closing_merit=merit, source_url=SRC, last_verified_date=date(2026, 1, 1))
        progs[name] = p
    return progs


def student(interests):
    prof = Profile.objects.create(user=User.objects.create(username=f"w{User.objects.count()}"), full_name="Fic", father_name="Fic",
                                  date_of_birth=date(2000, 1, 1), interest_fields=interests)
    for lvl, yr in (("matric_10", 2022), ("inter_1", 2024), ("inter_2", 2025)):
        BoardResult.objects.create(profile=prof, level=lvl, board="B", roll_number=1, year=yr, exam_group="ICS", marks_obtained=800, marks_total=1000,
                                   source="gazette", status="verified")
    return prof


@override_settings(DEMO_MODE=False)
class WeightTests(TestCase):
    def setUp(self):
        fit(sigma=2.0)
        self.progs = make_catalog()

    def test_defaults_are_sixty_forty_and_scores_use_them(self):
        from django.conf import settings
        self.assertEqual((settings.RECOMMEND_WEIGHT_CHANCE, settings.RECOMMEND_WEIGHT_FIT), (0.6, 0.4))
        self.assertEqual(engine.score(80.0, 1.0), round(0.6 * 0.8 + 0.4 * 1.0, 3))
        self.assertEqual(engine.score(80.0, 0.3), round(0.6 * 0.8 + 0.4 * 0.3, 3))

    def test_changing_the_weights_changes_the_ranking(self):
        prof = student(["law"])
        progs = Program.visible.select_related("university").prefetch_related("merits")
        by_default = [r["program"].name for r in engine.recommend(prof, progs)]
        with override_settings(RECOMMEND_WEIGHT_CHANCE=0.05, RECOMMEND_WEIGHT_FIT=0.95):
            interest_first = [r["program"].name for r in engine.recommend(prof, progs)]
        with override_settings(RECOMMEND_WEIGHT_CHANCE=1.0, RECOMMEND_WEIGHT_FIT=0.0):
            chance_only = [r["program"].name for r in engine.recommend(prof, progs)]
        self.assertEqual(by_default[0], "BS Easy Same")  # likely to get in AND in interest
        self.assertEqual(interest_first[0], "BS Easy Same")
        self.assertEqual(interest_first[1], "BS Hard Dream")  # an unlikely in-interest program outranks an easy out-of-interest one
        self.assertEqual(chance_only[-1], "BS Hard Dream")
        self.assertNotEqual(interest_first, chance_only)

    def test_weights_must_each_be_in_range_and_add_up_to_one(self):
        self.assertEqual(settings_error("0.5", "0.5")[0], 0)
        self.assertEqual(settings_error("0.7", "0.3")[0], 0)
        for a, b in (("0.7", "0.7"), ("0.5", "0.4"), ("1.2", "-0.2"), ("0.6", "x")):
            code, err = settings_error(a, b)
            self.assertNotEqual(code, 0, (a, b))
        self.assertIn("add up to 1", settings_error("0.7", "0.7")[1])


@override_settings(DEMO_MODE=False)
class SensitivityReportTests(TestCase):
    def run_report(self, **kw):
        out = StringIO()
        call_command("recommend_sensitivity", stdout=out, **kw)
        return out.getvalue()

    def test_analytic_part_needs_no_data(self):
        text = self.run_report()
        self.assertIn("Not available", text)  # no model, no catalog: said plainly, not faked
        self.assertIn("| 0.6 (current) | 0.4 | 46.7 |", text)  # 0.4 x 0.7 / 0.6 = 46.7 chance points

    def test_a_catalog_too_small_to_show_an_effect_says_so(self):
        fit(sigma=2.0)
        make_catalog()
        text = self.run_report(students=20)
        self.assertIn("No hypothetical student qualifies", text)

    def test_empirical_part_with_data_and_nothing_is_kept(self):
        fit(sigma=2.0)
        make_catalog(extra=4)
        before = (User.objects.count(), Profile.objects.count(), BoardResult.objects.count())
        text = self.run_report(students=20)
        self.assertNotIn("Not available", text)
        row = [ln for ln in text.splitlines() if ln.startswith("| 0.6 (current)") and "%" in ln][0]
        self.assertTrue(row.startswith("| 0.6 (current) | 100% | 100% |"), row)  # the current setting agrees with itself
        self.assertEqual(before, (User.objects.count(), Profile.objects.count(), BoardResult.objects.count()))

    def test_writes_report_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.run_report(report_dir=d)
            self.assertIn("sensitivity", (Path(d) / "recommend_sensitivity.md").read_text(encoding="utf-8").lower())
