"""Train and test the chance model. Real data by default; --synthetic (demo mode only) uses made-up merits."""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from catalog import chance
from catalog.models import ChanceModelFit, Merit


def real_series():
    """Open-category closing merits of real (non-demo) programs of the platform university."""
    series = {}
    qs = Merit.objects.filter(category="open", program__university__is_demo=False, program__university__name=settings.PLATFORM_UNIVERSITY)
    for pid, year, m in qs.values_list("program_id", "year", "closing_merit"):
        series.setdefault(pid, {})[year] = float(m)
    return series


def train_and_store(source):
    if source == "synthetic":
        series = chance.synthetic_series()
    else:
        series = real_series()
        if not series:
            raise chance.ModelError("There are no real closing merits in the catalog. Import them first (catalog/csv_templates/GUIDE.md).")
    out = chance.train(series, source, settings)
    svg = out.pop("svg")
    fit = ChanceModelFit.objects.create(**out)
    return fit, svg


class Command(BaseCommand):
    help = "Backtest on the latest year, then store the fitted model with its accuracy and reliability curve."

    def add_arguments(self, p):
        p.add_argument("--synthetic", action="store_true", help="Demo mode only: train on generated data, clearly labelled")
        p.add_argument("--report-dir", help="Write chance_model_report.md and reliability_curve.svg here")

    def handle(self, *a, **o):
        source = "synthetic" if o["synthetic"] else "real"
        if source == "synthetic" and not settings.DEMO_MODE:
            raise CommandError("Synthetic training is demo-only. Real data comes from the importer (D3.1).")
        try:
            fit, svg = train_and_store(source)
        except chance.ModelError as e:
            raise CommandError(f"Not trained: {e}")
        self.stdout.write(fit.report)
        if o["report_dir"]:
            d = Path(o["report_dir"])
            d.mkdir(parents=True, exist_ok=True)
            (d / "chance_model_report.md").write_text(fit.report, encoding="utf-8")
            (d / "reliability_curve.svg").write_text(svg, encoding="utf-8")
        if not fit.usable:
            raise CommandError("Trained, but calibration is too weak: the app will not use this fit.")
