"""Chance model (D4.1): forecast next year's closing merit from past closing merits, then turn the gap into a probability.

    mu     = last closing merit + beta * (average yearly change) * years ahead      (beta in 0..1, fitted)
    chance = Normal CDF((aggregate - mu) / sigma)                                   (sigma = typical forecast error)

beta and sigma are fitted on past forecasts only. The model is evaluated by hiding the LATEST year of data, predicting it from
the earlier years, and checking the probabilities against what happened (accuracy, Brier score, reliability curve).

Standard library only. Nothing here touches the database except `active_model`.
"""
import math
import random
from statistics import NormalDist

ND = NormalDist()
CLAMP = (0.05, 0.95)  # a chance is never reported as certain
OFFSETS = (-10, -6, -4, -2, -1, 1, 2, 4, 6, 10)  # hypothetical applicants: aggregate = actual closing merit + offset
BINS = 10


class ModelError(Exception):
    """Not enough data to train or evaluate, with the reason in plain words."""


def probability(agg, mu, sigma):
    return min(CLAMP[1], max(CLAMP[0], ND.cdf((agg - mu) / sigma)))


def _trend(history):
    """Average yearly change over the history (0 with a single year)."""
    (y0, m0), (y1, m1) = history[0], history[-1]
    return (m1 - m0) / (y1 - y0) if y1 > y0 else 0.0


def forecast(history, beta, years_ahead=1):
    """history: [(year, merit), ...] sorted by year. Returns the forecast closing merit."""
    last = history[-1][1]
    return last + beta * _trend(history) * years_ahead


def forecast_rows(series, max_target=None):
    """Every (history -> next year) forecast that the data allows. series: {key: {year: merit}}."""
    rows = []
    for key, by_year in series.items():
        years = sorted(by_year)
        for i in range(1, len(years)):
            if max_target is not None and years[i] > max_target:
                continue
            hist = [(y, by_year[y]) for y in years[:i]]
            rows.append({"key": key, "target": years[i], "history": hist, "actual": by_year[years[i]],
                         "ahead": years[i] - years[i - 1]})
    return rows


def fit(rows, sigma_floor):
    """beta by least squares on (actual - last) against (trend * years ahead); sigma = RMSE of the resulting forecasts."""
    num = den = 0.0
    for r in rows:
        x = _trend(r["history"]) * r["ahead"]
        num += (r["actual"] - r["history"][-1][1]) * x
        den += x * x
    beta = min(1.0, max(0.0, num / den)) if den > 0 else 0.0
    errs = [r["actual"] - forecast(r["history"], beta, r["ahead"]) for r in rows]
    rmse = math.sqrt(sum(e * e for e in errs) / len(errs))
    return {"beta": round(beta, 4), "sigma": round(max(sigma_floor, rmse), 3), "sigma_raw": round(rmse, 3), "n_forecasts": len(rows)}


def _bins(pairs):
    """pairs: [(predicted, admitted 0/1)]. Reliability table in 10 equal-width bins and the expected calibration error."""
    out, ece = [], 0.0
    for b in range(BINS):
        lo, hi = b / BINS, (b + 1) / BINS
        sel = [(p, y) for p, y in pairs if lo <= p < hi or (b == BINS - 1 and p == 1.0)]
        if sel:
            mp, obs = sum(p for p, _ in sel) / len(sel), sum(y for _, y in sel) / len(sel)
            ece += len(sel) / len(pairs) * abs(mp - obs)
            out.append({"bin": f"{int(lo * 100)}-{int(hi * 100)}%", "n": len(sel), "predicted": round(mp, 3), "observed": round(obs, 3)})
        else:
            out.append({"bin": f"{int(lo * 100)}-{int(hi * 100)}%", "n": 0, "predicted": None, "observed": None})
    return out, ece


def backtest(series, sigma_floor, min_train, min_holdout):
    """Hide the latest year, fit on earlier forecasts only, score on the hidden year. Returns (serving_params, metrics).

    serving_params are refitted on ALL years (including the hidden one) for use in the app; metrics come from the hold-out fit
    so they are an honest out-of-sample score."""
    years = sorted({y for s in series.values() for y in s})
    if len(years) < 3:
        raise ModelError(f"Need at least 3 years of closing merits to train and test; found {len(years)}.")
    hold = years[-1]
    train = forecast_rows(series, max_target=years[-2])
    test = [r for r in forecast_rows(series) if r["target"] == hold]
    if len(train) < min_train:
        raise ModelError(f"Only {len(train)} past forecasts to train on; at least {min_train} are required "
                         "(add more programs or more years of merits).")
    if len(test) < min_holdout:
        raise ModelError(f"Only {len(test)} programs have merits for {hold} and earlier years; at least {min_holdout} are required to test.")
    params = fit(train, sigma_floor)
    pairs, sq_model, ab_model, ab_naive = [], 0.0, 0.0, 0.0
    for r in test:
        mu = forecast(r["history"], params["beta"], r["ahead"])
        sq_model += (r["actual"] - mu) ** 2
        ab_model += abs(r["actual"] - mu)
        ab_naive += abs(r["actual"] - r["history"][-1][1])
        for o in OFFSETS:
            pairs.append((probability(r["actual"] + o, mu, params["sigma"]), 1 if o > 0 else 0))
    n = len(pairs)
    bins, ece = _bins(pairs)
    eps = 1e-9
    metrics = {
        "holdout_year": hold, "train_years": [y for y in years if y < hold], "n_train_forecasts": len(train), "n_holdout_programs": len(test),
        "n_holdout_labels": n, "train_params": params,
        "merit_mae_model": round(ab_model / len(test), 3), "merit_mae_last_year_baseline": round(ab_naive / len(test), 3),
        "merit_rmse_model": round(math.sqrt(sq_model / len(test)), 3),
        "accuracy_at_50": round(sum((p >= 0.5) == bool(y) for p, y in pairs) / n, 4),
        "brier": round(sum((p - y) ** 2 for p, y in pairs) / n, 4),
        "brier_always_50": 0.25,
        "log_loss": round(-sum(math.log(max(eps, p if y else 1 - p)) for p, y in pairs) / n, 4),
        "ece": round(ece, 4), "reliability": bins,
    }
    serving = fit(forecast_rows(series), sigma_floor)
    return serving, metrics


# ---- clearly labelled synthetic data ----------------------------------------------------------------------------

def synthetic_series(seed=2026, programs=40, last_year=2025, n_years=6):
    """Made-up closing merits for demo mode ONLY. Deliberately not the model's own form: year-wide shocks shared by all
    programs, a persistent drift per program, and occasional large jumps. Says nothing about real admissions."""
    rng = random.Random(seed)
    years = list(range(last_year - n_years + 1, last_year + 1))
    shock = {y: rng.gauss(0, 1.2) for y in years}
    series = {}
    for i in range(programs):
        level, drift = rng.uniform(55, 92), rng.gauss(0.4, 0.9)
        s = {}
        for y in years:
            jump = rng.gauss(0, 4) if rng.random() < 0.1 else 0.0
            level += drift + rng.gauss(0, 0.8) + jump
            s[y] = round(min(98.0, max(40.0, level + shock[y])), 3)
        series[f"synthetic-{i}"] = s
    return series


# ---- report -------------------------------------------------------------------------------------------------------

def render_report(source, params, m, thresholds):
    banner = ("# SYNTHETIC DATA - SAYS NOTHING ABOUT REAL ADMISSIONS\n\nTrained on randomly generated merits for demo mode. "
              "These figures only show the method works; they must never be quoted as the platform's accuracy.\n\n") if source == "synthetic" else ""
    lines = [
        banner + f"# Chance model report ({source} data)\n",
        f"- Hidden test year: **{m['holdout_year']}** (predicted from {m['train_years'][0]}-{m['train_years'][-1]}); "
        f"{m['n_holdout_programs']} programs, {m['n_train_forecasts']} past forecasts used for training.",
        f"- Closing-merit forecast error on the test year: **{m['merit_mae_model']} points** on average "
        f"(simply repeating last year's merit would be off by {m['merit_mae_last_year_baseline']}).",
        f"- Typical forecast error (sigma): **{params['sigma']} points**; trend weight beta: {params['beta']}.",
        f"- Accuracy at the 50% line: **{m['accuracy_at_50'] * 100:.1f}%**. Brier score {m['brier']} (0.25 = guessing 50% for everyone, lower is better); "
        f"log loss {m['log_loss']}.",
        f"- Calibration error (ECE): **{m['ece']:.3f}**. A perfectly reliable model scores 0.",
        f"- Category thresholds in use: Safe >= {thresholds[0]}%, Likely >= {thresholds[1]}%, Reach >= {thresholds[2]}%, Unlikely below.\n",
        "How accuracy was measured: real applicants' outcomes are not available, so for each program in the hidden year we imagine "
        f"applicants whose aggregate is {', '.join(f'{o:+d}' for o in OFFSETS)} points from that year's real closing merit "
        "(admitted if at or above it) and compare the model's probability with that outcome.\n",
        "## Reliability curve\n", "| Predicted chance | Cases | Average predicted | Share actually admitted |", "|---|---|---|---|"]
    for b in m["reliability"]:
        if b["n"]:
            lines.append(f"| {b['bin']} | {b['n']} | {b['predicted'] * 100:.1f}% | {b['observed'] * 100:.1f}% |")
    return "\n".join(lines) + "\n"


def render_svg(m, source):
    """Reliability curve as a small SVG: the diagonal is perfect calibration."""
    w = h = 360
    pad = 40
    pts = [(b["predicted"], b["observed"]) for b in m["reliability"] if b["n"]]
    sx = lambda v: pad + v * (w - 2 * pad)
    sy = lambda v: h - pad - v * (h - 2 * pad)
    path = " ".join(f"{sx(p):.1f},{sy(o):.1f}" for p, o in pts)
    dots = "".join(f'<circle cx="{sx(p):.1f}" cy="{sy(o):.1f}" r="4" fill="#1d4ed8"/>' for p, o in pts)
    label = "SYNTHETIC DATA - NOT REAL ACCURACY" if source == "synthetic" else "Reliability curve"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h + 20}" font-family="sans-serif" font-size="11">'
            f'<rect width="100%" height="100%" fill="white"/><text x="{pad}" y="16" font-weight="bold" fill="{"#b91c1c" if source == "synthetic" else "#111"}">{label}</text>'
            f'<rect x="{pad}" y="{pad}" width="{w - 2 * pad}" height="{h - 2 * pad}" fill="none" stroke="#999"/>'
            f'<line x1="{sx(0)}" y1="{sy(0)}" x2="{sx(1)}" y2="{sy(1)}" stroke="#999" stroke-dasharray="4"/>'
            f'<polyline points="{path}" fill="none" stroke="#1d4ed8"/>{dots}'
            f'<text x="{w / 2}" y="{h + 12}" text-anchor="middle">Predicted chance</text>'
            f'<text x="12" y="{h / 2}" transform="rotate(-90 12 {h / 2})" text-anchor="middle">Share actually admitted</text></svg>')


def train(series, source, settings):
    """Backtest, build the report, and return the dict stored as a ChanceModelFit."""
    params, metrics = backtest(series, settings.CHANCE_SIGMA_FLOOR, settings.CHANCE_MIN_TRAIN_FORECASTS, settings.CHANCE_MIN_HOLDOUT_PROGRAMS)
    usable = metrics["ece"] <= settings.CHANCE_MAX_ECE
    report = render_report(source, params, metrics, settings.CHANCE_THRESHOLDS)
    if not usable:
        report += (f"\n**NOT USABLE: calibration error {metrics['ece']:.3f} is above the allowed {settings.CHANCE_MAX_ECE}. "
                   "The app will not show chances from this fit.**\n")
    return {"data_source": source, "params": params, "metrics": metrics, "report": report, "usable": usable,
            "svg": render_svg(metrics, source)}
