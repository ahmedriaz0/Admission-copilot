"""Chance model (D4.1). All merits here are made up; they only exercise the maths and the production guards."""
import io
from datetime import date

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from api import engine
from . import chance
from .management.commands.train_chance_model import train_and_store
from .models import ChanceModelFit, Merit, Program, University, active_fit

SRC = "https://fictional-uni.edu.pk/m"
YEAR = date.today().year - 1


def make_fit(source="real", sigma=2.0, beta=0.5, usable=True):
    return ChanceModelFit.objects.create(data_source=source, params={"beta": beta, "sigma": sigma, "n_forecasts": 99},
                                         metrics={"holdout_year": 2025}, report="r", usable=usable)


def make_program(merits, uni_demo=False, name="BS Fiction"):
    u, _ = University.objects.get_or_create(name=f"Fiction Uni demo={uni_demo}", is_demo=uni_demo, defaults=dict(
        city="X", sector="public", hec_recognised=True, source_url=SRC, last_verified_date="2026-01-01"))
    p = Program.objects.create(university=u, name=name, field="law", weight_matric=0.5, weight_inter=0.5, source_url=SRC,
                               last_verified_date="2026-01-01")
    for y, m in merits.items():
        Merit.objects.create(program=p, year=y, closing_merit=m, source_url=SRC, last_verified_date="2026-01-01")
    return p


class MathTests(TestCase):
    def test_probability_is_monotone_and_never_certain(self):
        ps = [chance.probability(a, 80, 2) for a in (60, 78, 80, 82, 100)]
        self.assertEqual(ps, sorted(ps))
        self.assertEqual((ps[0], ps[-1]), (0.05, 0.95))
        self.assertAlmostEqual(chance.probability(80, 80, 2), 0.5)

    def test_beta_is_learned_from_a_rising_trend(self):
        series = {i: {y: 60 + i + 2 * (y - 2020) for y in range(2020, 2026)} for i in range(15)}
        _, m = chance.backtest(series, 0.5, 10, 5)
        self.assertGreater(m["train_params"]["beta"], 0.95)
        self.assertLess(m["merit_mae_model"], 0.01)

    def test_holdout_year_never_touches_the_training_fit(self):
        base = chance.synthetic_series(programs=20)
        _, m1 = chance.backtest(base, 1.0, 10, 5)
        shocked = {k: {**v, 2025: v[2025] + 30} for k, v in base.items()}  # wreck the hidden year
        _, m2 = chance.backtest(shocked, 1.0, 10, 5)
        self.assertEqual(m1["train_params"], m2["train_params"])
        self.assertEqual(m1["train_years"], [2020, 2021, 2022, 2023, 2024])
        self.assertGreater(m2["merit_mae_model"], m1["merit_mae_model"] + 20)  # and the test score notices

    def test_refuses_without_enough_data(self):
        with self.assertRaisesRegex(chance.ModelError, "at least 3 years"):
            chance.backtest({1: {2024: 70, 2025: 71}}, 1.0, 1, 1)
        with self.assertRaisesRegex(chance.ModelError, "past forecasts"):
            chance.backtest(chance.synthetic_series(programs=3), 1.0, 30, 1)
        with self.assertRaisesRegex(chance.ModelError, "required to test"):
            chance.backtest(chance.synthetic_series(programs=3), 1.0, 5, 10)

    def test_report_holds_accuracy_and_reliability_and_labels_synthetic(self):
        out = chance.train(chance.synthetic_series(), "synthetic", __import__("django.conf").conf.settings)
        for needle in ("SYNTHETIC DATA", "Accuracy at the 50% line", "Brier", "Reliability curve", "Share actually admitted"):
            self.assertIn(needle, out["report"])
        self.assertIn("SYNTHETIC", out["svg"])
        self.assertEqual(len(out["metrics"]["reliability"]), 10)


class ProductionGuardTests(TestCase):
    def setUp(self):
        self.p = make_program({YEAR - 2: 70, YEAR - 1: 72, YEAR: 74})

    @override_settings(DEMO_MODE=False)
    def test_no_fit_means_no_chance(self):
        self.assertIsNone(engine.chance(self.p, 75))

    @override_settings(DEMO_MODE=False)
    def test_synthetic_fit_is_never_served_in_production(self):
        make_fit("synthetic")
        self.assertIsNone(active_fit())
        self.assertIsNone(engine.chance(self.p, 75))

    @override_settings(DEMO_MODE=True)
    def test_synthetic_fit_is_served_in_demo_and_labelled(self):
        make_fit("synthetic")
        self.assertIn("synthetic", engine.chance(self.p, 75)["reason"])

    @override_settings(DEMO_MODE=False)
    def test_real_fit_is_served_and_unusable_fit_is_not(self):
        bad = make_fit("real", usable=False)
        self.assertIsNone(engine.chance(self.p, 75))
        bad.delete()
        make_fit("real")
        c = engine.chance(self.p, 75)
        self.assertNotIn("synthetic", c["reason"])
        self.assertLessEqual(c["chance_low"], c["chance_mid"])
        self.assertLessEqual(c["chance_mid"], c["chance_high"])

    @override_settings(DEMO_MODE=False)
    def test_stale_merits_give_no_chance(self):
        make_fit("real")
        old = make_program({2015: 70, 2016: 71}, name="Old")
        self.assertIsNone(engine.chance(old, 75))

    @override_settings(DEMO_MODE=False)
    def test_quota_merits_are_ignored(self):
        make_fit("real")
        q = make_program({YEAR: 60}, name="Quota only")
        Merit.objects.filter(program=q).update(category="rural")
        self.assertIsNone(engine.chance(q, 75))

    @override_settings(DEMO_MODE=True)
    def test_synthetic_training_refused_outside_demo(self):
        with override_settings(DEMO_MODE=False), self.assertRaisesRegex(CommandError, "demo-only"):
            call_command("train_chance_model", synthetic=True, stdout=io.StringIO())


@override_settings(DEMO_MODE=True)
class BehaviourTests(TestCase):
    def setUp(self):
        make_fit("real", sigma=2.0, beta=0.0)
        self.p = make_program({YEAR - 1: 70, YEAR: 70})  # forecast 70, sigma 2

    def test_chance_rises_with_aggregate_and_gives_a_range(self):
        lo, hi = engine.chance(self.p, 66), engine.chance(self.p, 74)
        self.assertLess(lo["chance_mid"], 50)
        self.assertGreater(hi["chance_mid"], 50)
        self.assertGreater(hi["chance_high"] - hi["chance_low"], 0)
        self.assertIn("points", hi["reason"])

    def test_unknown_inputs_widen_the_range(self):
        sure, unsure = engine.chance(self.p, 70, 0.0), engine.chance(self.p, 70, 8.0)
        self.assertGreater(unsure["chance_high"] - unsure["chance_low"], sure["chance_high"] - sure["chance_low"])
        self.assertIn("still an estimate", unsure["reason"])

    def test_thresholds_are_configurable_and_validated(self):
        self.assertEqual([engine.category(x) for x in (80, 60, 30, 10)], ["safe", "likely", "reach", "unlikely"])
        with override_settings(CHANCE_THRESHOLDS=(90, 60, 30)):
            self.assertEqual([engine.category(x) for x in (80, 60, 30, 10)], ["likely", "likely", "reach", "unlikely"])
        import subprocess, sys
        r = subprocess.run([sys.executable, "-c", "import config.settings"], capture_output=True, text=True,
                           env={**__import__("os").environ, "CHANCE_THRESHOLDS": "50,75,25", "DJANGO_DEBUG": "1"})
        self.assertIn("CHANCE_THRESHOLDS", r.stderr)

    def test_gap_year_target_lands_on_the_likely_line(self):
        ev = {"aggregate": 66.0, "chance": engine.chance(self.p, 66)}
        from accounts.models import Profile, User
        prof = Profile.objects.create(user=User.objects.create(username="g"))
        gap = engine.gap_year(prof, self.p, ev)
        again = engine.chance(self.p, 66 + gap["aggregate_gap"])
        self.assertAlmostEqual(again["chance_mid"], engine.thresholds()[1], delta=1.5)


class TrainCommandTests(TestCase):
    def real_data(self, programs=14):
        for key, by_year in chance.synthetic_series(programs=programs).items():
            make_program({y: m for y, m in by_year.items()}, name=key)

    @override_settings(DEMO_MODE=False)
    def test_real_training_needs_real_merits(self):
        with self.assertRaisesRegex(CommandError, "no real closing merits"):
            call_command("train_chance_model", stdout=io.StringIO())

    @override_settings(DEMO_MODE=False, CHANCE_MIN_TRAIN_FORECASTS=30)
    def test_too_little_data_is_refused_not_defaulted(self):
        self.real_data(programs=3)
        with self.assertRaisesRegex(CommandError, "Not trained"):
            call_command("train_chance_model", stdout=io.StringIO())
        self.assertEqual(ChanceModelFit.objects.count(), 0)

    @override_settings(DEMO_MODE=False, CHANCE_MAX_ECE=0.5)
    def test_real_training_stores_a_real_fit_and_it_serves(self):
        self.real_data()
        fit, svg = train_and_store("real")
        self.assertEqual((fit.data_source, fit.usable), ("real", True))
        self.assertNotIn("SYNTHETIC", fit.report)
        self.assertEqual(active_fit().pk, fit.pk)

    @override_settings(DEMO_MODE=False, CHANCE_MAX_ECE=0.001)
    def test_poorly_calibrated_fit_is_stored_but_not_served(self):
        self.real_data()
        fit, _ = train_and_store("real")
        self.assertFalse(fit.usable)
        self.assertIn("NOT USABLE", fit.report)
        self.assertIsNone(active_fit())

    @override_settings(DEMO_MODE=True)
    def test_seed_demo_creates_a_synthetic_fit_and_replaces_it(self):
        call_command("seed_demo", verbosity=0)
        call_command("seed_demo", verbosity=0)
        self.assertEqual(list(ChanceModelFit.objects.values_list("data_source", flat=True)), ["synthetic"])
