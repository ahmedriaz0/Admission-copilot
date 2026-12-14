"""Aggregate, chance, recommendation and alternates logic.

Chance (D4.1) comes from the fitted model in catalog/chance.py (stored as ChanceModelFit). With no usable fit there is no
chance at all: nothing is invented. Recommendation weights are placeholders until the expert panel sets them (D4.2).
"""
import math
from datetime import date
from statistics import NormalDist

from django.conf import settings

from catalog import chance as model
from catalog.models import active_fit

TOTALS = {"matric_9": 1100, "matric_10": 1200, "inter_1": 550, "inter_2": 550}
DEFAULT_TEST_PCT = 60.0  # assumed score when a required test is not taken; always labelled an estimate
TEST_SD = 15.0  # points: how far a not-yet-taken entry test may land from the assumed score
PART2_SD = 5.0  # points: how far an unannounced Part-II percentage may land from Part-I
HIDDEN_REASON = {"medical_allied": "MBBS and allied health need the Pre-Medical group"}


def pct(a, b):
    return round(100 * a / b, 2)


def student_percentages(profile):
    """Returns (matric%, inter%, provisional) from the profile's linked gazette results."""
    rs = {r.level: r for r in profile.board_results.exclude(status="rejected")}
    matric = rs.get("matric_10")
    i1, i2 = rs.get("inter_1"), rs.get("inter_2")
    if not matric or not i1:
        return None, None, False
    provisional = i2 is None or i2.marks_obtained is None
    inter = pct(i1.marks_obtained, i1.marks_total) if provisional else pct(i1.marks_obtained + i2.marks_obtained, i1.marks_total + i2.marks_total)
    return pct(matric.marks_obtained, matric.marks_total), inter, provisional


def inter_group(profile):
    r = profile.board_results.filter(level="inter_1").exclude(status="rejected").first()
    return r.exam_group if r else ""


def test_info(profile, program):
    """(test %, status) where status is not_required | taken | pending."""
    if not program.required_test:
        return 0.0, "not_required"
    t = profile.entry_tests.filter(test_name=program.required_test, score__isnull=False).first()
    if t:
        return float(100 * t.score / t.total), "taken"
    return DEFAULT_TEST_PCT, "pending"


def aggregate(program, matric, inter, test_pct):
    w = (program.weight_matric, program.weight_inter, program.weight_test)
    return round(float(w[0]) * matric + float(w[1]) * inter + float(w[2]) * test_pct, 2)


def eligibility(profile, program):
    """None if eligible, else the reason."""
    g = inter_group(profile)
    if program.required_groups and g not in program.required_groups:
        return f"{program.name} needs {' or '.join(program.required_groups)}; you have {g or 'no group on record'}"
    return None


def thresholds():
    """(safe, likely, reach) lower bounds in percent, from settings."""
    return settings.CHANCE_THRESHOLDS


def model_ready():
    return active_fit() is not None


def category(p):
    t = thresholds()
    return "safe" if p >= t[0] else "likely" if p >= t[1] else "reach" if p >= t[2] else "unlikely"


def open_history(program):
    return [(m.year, float(m.closing_merit)) for m in program.merits.filter(category="open").order_by("year")]


def chance(program, agg, extra_sd=0.0):
    """Chance range for one program, or None when there is no honest basis (no usable model, no open merits, merits too old).

    extra_sd: uncertainty in the aggregate itself (test not taken, Part-II not announced), in points."""
    fit = active_fit()
    hist = open_history(program)
    if fit is None or not hist or date.today().year - hist[-1][0] > settings.CHANCE_MAX_STALE_YEARS:
        return None
    sigma, beta = fit.params["sigma"], fit.params["beta"]
    mu = model.forecast(hist, beta)
    total = math.hypot(sigma, extra_sd)
    delta = math.hypot(0.5 * sigma, 1.28 * extra_sd)  # half a typical forecast error, plus an 80% band on the unknown part
    mid = 100 * model.probability(agg, mu, total)
    lo = min(round(mid), max(1, round(100 * NormalDist().cdf((agg - delta - mu) / total))))
    hi = max(round(mid), min(99, round(100 * NormalDist().cdf((agg + delta - mu) / total))))
    last = hist[-1][1]
    diff = round(agg - mu, 1)
    demo = " Demo model trained on synthetic data." if fit.data_source == "synthetic" else ""
    reason = (f"We expect this year's closing merit near {mu:.1f}% (last year {last}%; forecasts like this are usually off by about "
              f"{sigma:.1f} points). Your aggregate is {abs(diff)} points {'above' if diff >= 0 else 'below'} that, "
              f"based on {len(hist)} year{'s' if len(hist) > 1 else ''} of published merits."
              + (" The range is wider because part of your aggregate is still an estimate." if extra_sd else "") + demo)
    return {"chance_mid": mid, "chance_low": lo, "chance_high": hi, "category": category(mid), "reason": reason,
            "projected_merit": round(mu, 2), "sigma": total}


def evaluate(profile, program):
    """Everything the UI needs for one program, or an {'ineligible': reason} dict."""
    matric, inter, provisional = student_percentages(profile)
    if matric is None:
        if profile.board_results.filter(status="rejected").exists():
            return {"ineligible": "A result you entered was rejected by our review team. Please check it against your result card and enter it again."}
        return {"ineligible": "Matric and Intermediate Part-I results are required."}
    why = eligibility(profile, program)
    if why:
        return {"ineligible": why}
    tp, tstatus = test_info(profile, program)
    agg = aggregate(program, matric, inter, tp)
    extra = 0.0
    if tstatus == "pending":
        extra = math.hypot(extra, float(program.weight_test) * TEST_SD)
    if provisional:
        extra = math.hypot(extra, float(program.weight_inter) * PART2_SD)
    c = chance(program, agg, extra)
    return {"aggregate": agg, "test_status": tstatus, "provisional": provisional or tstatus == "pending", "chance": c}


FIT_MATCH, FIT_OTHER = 1.0, 0.3  # interest fit: the program's field is one the student chose, or is not


def candidates(profile, programs):
    """Every program the student could be recommended, with the two inputs of the score (chance and interest fit)."""
    interests = set(profile.interest_fields)
    out = []
    for p in programs:
        ev = evaluate(profile, p)
        if "ineligible" in ev or not ev["chance"] or p.accreditation_status == "not_accredited" or not p.university.hec_recognised:
            continue
        out.append({"program": p, "chance": ev["chance"], "fit": FIT_MATCH if p.field in interests else FIT_OTHER})
    return out


def score(chance_mid, fit, w_chance=None, w_fit=None):
    """Recommendation score in 0-1. Weights default to settings; callers (the sensitivity report) may pass others."""
    w_chance = settings.RECOMMEND_WEIGHT_CHANCE if w_chance is None else w_chance
    w_fit = settings.RECOMMEND_WEIGHT_FIT if w_fit is None else w_fit
    return round(w_chance * chance_mid / 100 + w_fit * fit, 3)


def rank(cands, w_chance=None, w_fit=None):
    ranked = [{**c, "score": score(c["chance"]["chance_mid"], c["fit"], w_chance, w_fit)} for c in cands]
    ranked.sort(key=lambda r: (-r["score"], r["program"].id))
    return ranked


def recommend(profile, programs):
    out = []
    for r in rank(candidates(profile, programs)):
        c, p = r["chance"], r["program"]
        why = f"{c['category'].title()} chance ({c['chance_low']}-{c['chance_high']}%)"
        why += "; matches your interest in " + p.field.replace("_", " ") if r["fit"] == FIT_MATCH else "; outside your stated interests"
        out.append({"program": p, "score": r["score"], "category": c["category"], "reason": why})
    return out[:10]


def _inter_subjects(profile):
    """Subject marks of every Intermediate result the student has, or (None, reason) if they cannot be used."""
    rs = list(profile.board_results.filter(level__in=("inter_1", "inter_2")).exclude(status="rejected").order_by("level"))
    if not rs:
        return None, "You have no Intermediate result on record."
    rows = []
    for r in rs:
        subs = list(r.subjects.all())
        if not subs:
            return None, "Subject marks are not available for your results yet."
        if r.marks_total is None or sum(s.marks_total for s in subs) != r.marks_total:
            return None, "The subject marks we have do not add up to your result total."
        rows += [(r.level, s.subject, s.marks_obtained or 0, s.marks_total) for s in subs]
    return rows, None


def gap_year(profile, program, ev):
    """What it would take to reach 'likely' next year by improving Intermediate marks.

    Per-subject plan when subject marks exist: every mark counts the same towards the aggregate, so the plan asks the student to win
    back the same share of the marks lost in each subject (the share needed overall). Without subject marks it falls back to the
    overall estimate and says so. Matric and the entry test are not part of this plan."""
    c = ev.get("chance")
    if not c:
        return None
    likely = thresholds()[1] / 100
    need = c["projected_merit"] + c["sigma"] * NormalDist().inv_cdf(likely) - ev["aggregate"]  # aggregate points to gain
    if need <= 0:
        return None
    w = float(program.weight_inter)
    plan = {"target_category": "likely", "aggregate_gap": round(need, 1), "improvements": []}
    if w <= 0:
        return {**plan, "basis": "none", "feasible": False, "inter_points_needed": None,
                "note": "This program's merit formula does not use your Intermediate marks, so improving them would not change your chance. "
                        "The entry test or another program is the way forward."}
    inter_pts = need / w
    plan["inter_points_needed"] = round(inter_pts, 1)
    rows, why = _inter_subjects(profile)
    if rows is None:
        return {**plan, "basis": "overall_estimate", "feasible": True,
                "note": f"{why} This is an overall estimate: you would need about {plan['inter_points_needed']} more percentage points in your "
                        "Intermediate result. Improve the subjects where you lost the most marks."}
    total = sum(r[3] for r in rows)
    got = sum(r[2] for r in rows)
    gain = inter_pts / 100 * total  # marks to win back
    room = total - got
    if gain > room:
        return {**plan, "basis": "per_subject", "feasible": False,
                "improvements": [_imp(r, r[3]) for r in rows if r[3] > r[2]],
                "note": f"Even full marks in every subject would not be enough: you would need {gain:.0f} more marks and only {room} are left to win. "
                        "Another program or the entry test is the better route."}
    share = gain / room
    imps = []
    for r in rows:
        if r[3] > r[2]:
            imps.append(_imp(r, min(r[3], r[2] + math.ceil(share * (r[3] - r[2])))))
    plan.update(basis="per_subject", feasible=True, improvements=sorted(imps, key=lambda i: i["current"]), recover_share_percent=round(100 * share, 1),
                note=f"To reach a 'likely' chance you need about {gain:.0f} more Intermediate marks, which means winning back roughly "
                     f"{100 * share:.0f}% of the marks you lost in each subject below. Marks count equally in every subject, so you can shift effort "
                     "to the subjects you find easiest to improve.")
    return plan


def _imp(r, target):
    part, subject, got, total = r
    return {"part": part, "subject": subject, "current": round(100 * got / total, 1), "target": round(100 * target / total, 1),
            "current_marks": got, "target_marks": target, "marks_total": total}
