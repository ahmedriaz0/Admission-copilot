"""Sensitivity report for the recommendation weights (D4.2), for the expert panel.

Part 1 needs no data: what the interest-fit weight is worth in chance points. Part 2 needs the real catalog and a trained chance
model: it ranks the programs for a grid of hypothetical students under several weight pairs and shows how much the top picks move.
The hypothetical students are created inside a transaction that is rolled back; nothing is kept."""
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from api import engine
from catalog.models import FIELDS, GROUPS, Program

WEIGHTS = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]  # chance weight; the interest weight is 1 minus it
LEVELS = [60, 70, 80, 90]  # Matric and Intermediate percentage of each hypothetical student


class Rollback(Exception):
    pass


def worth(w_chance):
    """Chance points an out-of-interest program must lead by to outrank an in-interest one with the same everything else."""
    return None if w_chance >= 1 else round(100 * (1 - w_chance) * (engine.FIT_MATCH - engine.FIT_OTHER) / w_chance, 1)


def students_and_candidates(limit):
    """Yield candidate lists for hypothetical students (temporary rows). Interest = one field at a time."""
    from accounts.models import Profile, User
    from results.models import BoardResult
    programs = list(Program.visible.select_related("university").prefetch_related("merits"))
    out = []
    try:
        with transaction.atomic():
            n = 0
            for group in GROUPS:
                for level in LEVELS:
                    for field, _ in FIELDS:
                        if n >= limit:
                            raise Rollback
                        n += 1
                        u = User.objects.create(username=f"sens{n}")
                        prof = Profile.objects.create(user=u, full_name="Sensitivity", father_name="Sensitivity", date_of_birth=date(2006, 1, 1),
                                                      interest_fields=[field])
                        for lv, yr in (("matric_10", 2023), ("inter_1", 2024), ("inter_2", 2025)):
                            BoardResult.objects.create(profile=prof, level=lv, board="X", roll_number=n, year=yr, exam_group=group,
                                                       marks_obtained=level * 10, marks_total=1000, source="gazette", status="verified")
                        cands = engine.candidates(prof, programs)
                        if cands:
                            out.append({"group": group, "level": level, "field": field, "cands": cands})
            raise Rollback
    except Rollback:
        pass
    return out


def overlap(a, b, k):
    return len({r["program"].id for r in a[:k]} & {r["program"].id for r in b[:k]}) / k


def report(students):
    base_w = settings.RECOMMEND_WEIGHT_CHANCE
    L = ["# Recommendation weights: sensitivity report", "",
         f"Current setting: chance weight {settings.RECOMMEND_WEIGHT_CHANCE:g}, interest-fit weight {settings.RECOMMEND_WEIGHT_FIT:g} "
         "(`RECOMMEND_WEIGHT_CHANCE`, `RECOMMEND_WEIGHT_FIT`; they must add up to 1).", "",
         "score = chance weight x (chance % / 100) + interest weight x fit, where fit is "
         f"{engine.FIT_MATCH:g} if the program's field is one the student chose and {engine.FIT_OTHER:g} if not.", "",
         "## 1. What the weights mean (no data needed)", "",
         "An in-interest program beats an out-of-interest one unless the other has a higher chance by more than this many percentage points:", "",
         "| Chance weight | Interest weight | Interest match is worth (chance points) |", "|---|---|---|"]
    for w in WEIGHTS:
        L.append(f"| {w:g}{' (current)' if abs(w - base_w) < 1e-9 else ''} | {1 - w:g} | "
                 f"{worth(w) if worth(w) is not None else 'nothing (interests ignored)'} |")
    L += ["", "Read: at the current setting a student's stated interest can outweigh a chance difference of "
          f"{worth(base_w)} points. Raise the chance weight to favour programs the student is likely to get into; raise the interest weight "
          "to favour what they said they like even when the odds are lower.", ""]
    if not students:
        return "\n".join(L + ["## 2. Effect on real rankings", "",
                              "**Not available:** there are no eligible programs with a trained chance model to rank. Import real merits "
                              "(15+ programs, 3+ years each), train the model, and run this command again.", ""])
    # The weights only matter when a student has at least four eligible programs, some in and some out of their interest.
    informative = [s for s in students if len(s["cands"]) >= 4 and 0 < sum(c["fit"] == engine.FIT_MATCH for c in s["cands"]) < len(s["cands"])]
    L += ["## 2. Effect on rankings", "",
          f"{len(students)} hypothetical students were generated (every Intermediate group, Matric and Intermediate at {LEVELS} %, one interest "
          "field at a time) and ranked against the programs in the catalog. "
          f"**{len(informative)}** of them have at least four eligible programs, some in and some out of their interest; only those are counted "
          "below, because for the others the weights cannot change anything. Compared with the current setting.", ""]
    if not informative:
        return "\n".join(L + ["**No hypothetical student qualifies:** the catalog is too small or too narrow to show an effect. Import more "
                              "programs across fields and groups and run this again.", ""])
    students = informative
    base = [engine.rank(s["cands"]) for s in students]
    L += ["| Chance weight | Same top-1 | Top-3 overlap | Top-3 in student's interest | Mean chance of top-3 (%) | Mean score gap, 1st to 4th |",
          "|---|---|---|---|---|---|"]
    rows = []
    for w in WEIGHTS:
        rk = [engine.rank(s["cands"], w, 1 - w) for s in students]
        top1 = sum(a[0]["program"].id == b[0]["program"].id for a, b in zip(rk, base)) / len(rk)
        o3 = sum(overlap(a, b, min(3, len(a), len(b))) for a, b in zip(rk, base)) / len(rk)
        fit3 = sum(sum(r["fit"] == engine.FIT_MATCH for r in a[:3]) / len(a[:3]) for a in rk) / len(rk)
        ch3 = sum(sum(r["chance"]["chance_mid"] for r in a[:3]) / len(a[:3]) for a in rk) / len(rk)
        spread = sum(a[0]["score"] - a[3]["score"] for a in rk) / len(rk)
        L.append(f"| {w:g}{' (current)' if abs(w - base_w) < 1e-9 else ''} | {100 * top1:.0f}% | {100 * o3:.0f}% | "
                 f"{100 * fit3:.0f}% | {ch3:.0f} | {spread:.3f} |")
    L += ["", "How to read: *Same top-1* and the overlaps are against the current setting (100% = nothing changes). *Top-3 in student's interest* "
          "falls as the chance weight rises; *Mean chance of top-3* rises with it. Pick the weights whose trade-off the panel is "
          "comfortable defending. These are hypothetical students, not real applicants: use the table to see direction and size, not "
          "as accuracy.", ""]
    return "\n".join(L)


class Command(BaseCommand):
    help = "Report how the recommendation weights change the rankings (for the expert panel)."

    def add_arguments(self, p):
        p.add_argument("--report-dir", help="Also write recommend_sensitivity.md here")
        p.add_argument("--students", type=int, default=180, help="At most this many hypothetical students (default 180)")

    def handle(self, *a, **o):
        students = students_and_candidates(o["students"]) if engine.model_ready() else []
        text = report(students)
        self.stdout.write(text)
        if o.get("report_dir"):
            d = Path(o["report_dir"])
            d.mkdir(parents=True, exist_ok=True)
            (d / "recommend_sensitivity.md").write_text(text, encoding="utf-8")
