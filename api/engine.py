"""Aggregate, chance, recommendation and alternates logic.

shortcut: the chance model is a logistic on (aggregate - projected closing merit), a placeholder for the calibrated
ML model (D4.1). Recommendation weights are placeholders until the expert panel sets them (D4.2).
"""
import math

TOTALS = {"matric_9": 1100, "matric_10": 1200, "inter_1": 550, "inter_2": 550}
DEFAULT_TEST_PCT = 60.0  # assumed score when a required test is not taken; always labelled an estimate
SLOPE = 4.0  # aggregate points per logistic unit
HIDDEN_REASON = {"medical_allied": "MBBS and allied health need the Pre-Medical group"}


def pct(a, b):
    return round(100 * a / b, 2)


def student_percentages(profile):
    """Returns (matric%, inter%, provisional) from the profile's linked gazette results."""
    rs = {r.level: r for r in profile.board_results.all()}
    matric = rs.get("matric_10")
    i1, i2 = rs.get("inter_1"), rs.get("inter_2")
    if not matric or not i1:
        return None, None, False
    provisional = i2 is None or i2.marks_obtained is None
    inter = pct(i1.marks_obtained, i1.marks_total) if provisional else pct(i1.marks_obtained + i2.marks_obtained, i1.marks_total + i2.marks_total)
    return pct(matric.marks_obtained, matric.marks_total), inter, provisional


def inter_group(profile):
    r = profile.board_results.filter(level="inter_1").first()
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


def projected_merit(program):
    ms = list(program.merits.filter(category="open").order_by("year"))
    if not ms:
        return None, None
    last = float(ms[-1].closing_merit)
    trend = (float(ms[-1].closing_merit) - float(ms[0].closing_merit)) / (len(ms) - 1) if len(ms) > 1 else 0.0
    return last, round(last + trend, 2)


def category(p):
    return "safe" if p >= 75 else "likely" if p >= 50 else "reach" if p >= 25 else "unlikely"


def chance(program, agg, provisional):
    last, proj = projected_merit(program)
    if proj is None:
        return None
    mid = min(95.0, max(5.0, 100 / (1 + math.exp(-(agg - proj) / SLOPE))))  # never claim certainty
    spread = 15 if provisional else 8
    lo, hi = max(1, round(mid - spread)), min(99, round(mid + spread))
    diff = round(agg - last, 1)
    trend = round(proj - last, 1)
    reason = (f"Your aggregate is {abs(diff)}% {'above' if diff >= 0 else 'below'} last year's closing merit ({last}%). "
              f"Closing merit is moving {'up' if trend > 0 else 'down' if trend < 0 else 'flat'} by about {abs(trend)}% a year.")
    return {"chance_mid": mid, "chance_low": lo, "chance_high": hi, "category": category(mid), "reason": reason, "projected_merit": proj}


def evaluate(profile, program):
    """Everything the UI needs for one program, or an {'ineligible': reason} dict."""
    matric, inter, provisional = student_percentages(profile)
    if matric is None:
        return {"ineligible": "Matric and Intermediate Part-I results are required."}
    why = eligibility(profile, program)
    if why:
        return {"ineligible": why}
    tp, tstatus = test_info(profile, program)
    agg = aggregate(program, matric, inter, tp)
    c = chance(program, agg, provisional or tstatus == "pending")
    return {"aggregate": agg, "test_status": tstatus, "provisional": provisional or tstatus == "pending", "chance": c}


def recommend(profile, programs):
    interests = set(profile.interest_fields)
    out = []
    for p in programs:
        ev = evaluate(profile, p)
        if "ineligible" in ev or not ev["chance"] or p.accreditation_status == "not_accredited" or not p.university.hec_recognised:
            continue
        fit = 1.0 if p.field in interests else 0.3
        score = round(0.6 * ev["chance"]["chance_mid"] / 100 + 0.4 * fit, 3)
        why = f"{ev['chance']['category'].title()} chance ({ev['chance']['chance_low']}-{ev['chance']['chance_high']}%)"
        why += "; matches your interest in " + p.field.replace("_", " ") if fit == 1.0 else "; outside your stated interests"
        out.append({"program": p, "score": score, "category": ev["chance"]["category"], "reason": why})
    out.sort(key=lambda r: (-r["score"], r["program"].id))
    return out[:10]


def gap_year(profile, program, ev):
    """How many more Inter % points are needed to reach the projected merit."""
    c = ev.get("chance")
    if not c:
        return None
    need = c["projected_merit"] + 2 - ev["aggregate"]  # +2 so the target lands in 'likely'
    if need <= 0:
        return None
    w = float(program.weight_inter) or 1
    return {"target": "likely", "inter_points_needed": round(need / w, 1), "aggregate_gap": round(need, 1)}
