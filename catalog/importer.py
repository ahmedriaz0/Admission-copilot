"""CSV import for the university catalog (D3.1).

Three files, imported in this order inside ONE transaction: universities, programs, merits. Each row is validated with the
same model rules the Django admin uses. By default a single bad row cancels the whole import; --skip-bad-rows imports the
good rows and reports the rest. Rows created by seed_demo (is_demo) are never matched or changed.
"""
import csv
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Merit, Program, University

COLUMNS = {
    "universities": ["name", "city", "sector", "hec_recognised", "hostel_available", "aliases", "source_url", "last_verified_date"],
    "programs": ["university", "name", "field", "accreditation_status", "accreditation_body", "required_groups", "min_percentage",
                 "weight_matric", "weight_inter", "weight_test", "required_test", "seats", "fee_admission", "fee_per_semester",
                 "fee_hostel", "deadline", "source_url", "last_verified_date"],
    "merits": ["university", "program", "year", "category", "closing_merit", "seats", "source_url", "last_verified_date"],
}
REQUIRED = {
    "universities": ["name", "city", "sector", "hec_recognised", "hostel_available", "source_url", "last_verified_date"],
    "programs": ["university", "name", "field", "accreditation_status", "weight_matric", "weight_inter", "weight_test",
                 "source_url", "last_verified_date"],
    "merits": ["university", "program", "year", "closing_merit", "source_url", "last_verified_date"],
}
ORDER = ["universities", "programs", "merits"]


class RowProblem(Exception):
    def __init__(self, problems):
        self.problems = problems  # list of (field, message)


@dataclass
class Report:
    kind: str
    filename: str
    rows: int = 0
    created: int = 0
    updated: int = 0
    problems: list = field(default_factory=list)  # (line, key, field, message)
    imported: bool = False  # False when dry run or rolled back

    @property
    def bad_rows(self):
        return len({p[0] for p in self.problems})

    def text(self):
        c, u = ("created", "updated") if self.imported else ("would be created", "would be updated")
        out = [f"{self.filename}: {self.rows} rows read, {self.created} {c}, {self.updated} {u}, {self.bad_rows} rejected"]
        for line, key, fld, msg in self.problems:
            out.append(f"  line {line}{' (' + key + ')' if key else ''}: {fld + ': ' if fld else ''}{msg}")
        return "\n".join(out)


def reports_csv(reports):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["file", "line", "row", "field", "problem"])
    for r in reports:
        for line, key, fld, msg in r.problems:
            w.writerow([r.filename, line, key, fld, msg])
    return buf.getvalue()


# ---- value parsers -----------------------------------------------------------------------------------------------

def _s(row, col):
    return (row.get(col) or "").strip()


def _bool(v):
    if v.lower() in ("yes", "y", "true", "1"):
        return True
    if v.lower() in ("no", "n", "false", "0"):
        return False
    raise ValueError("use yes or no")


def _dec(v):
    try:
        return Decimal(v)
    except InvalidOperation:
        raise ValueError(f"'{v}' is not a number")


def _int(v):
    try:
        n = int(v)
    except ValueError:
        raise ValueError(f"'{v}' is not a whole number")
    if n < 0:
        raise ValueError("cannot be negative")
    return n


def _date(v):
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"'{v}' is not a date; use YYYY-MM-DD")


def _convert(row, spec):
    """spec: {column: (parser, required)} -> (values, problems). Blank optional values become None."""
    vals, problems = {}, []
    for col, (parse, required) in spec.items():
        raw = _s(row, col)
        if not raw:
            if required:
                problems.append((col, "This field is required."))
            vals[col] = None
            continue
        try:
            vals[col] = parse(raw)
        except ValueError as e:
            problems.append((col, str(e)))
    return vals, problems


def _model_problems(exc):
    if hasattr(exc, "error_dict"):
        return [(f if f != "__all__" else "", m) for f, errs in exc.message_dict.items() for m in errs]
    return [("", m) for m in exc.messages]


def _save(obj, problems_so_far):
    """Validate with the model's own rules, then save inside a savepoint. Returns the problems found."""
    problems = list(problems_so_far)
    if not problems:
        try:
            obj.full_clean(validate_unique=False, validate_constraints=False)
        except ValidationError as e:
            problems = _model_problems(e)
    if not problems:
        try:
            with transaction.atomic():
                obj.save()
        except Exception as e:  # database refused it; report instead of crashing the whole run
            problems = [("", f"database error: {e}")]
    return problems


# ---- one file --------------------------------------------------------------------------------------------------

def _import_universities(row):
    spec = {"name": (str, True), "city": (str, True), "sector": (lambda v: v.lower(), True), "hec_recognised": (_bool, True),
            "hostel_available": (_bool, True), "source_url": (str, True), "last_verified_date": (_date, True),
            "aliases": (lambda x: [a.strip() for a in x.split(";") if a.strip()], False)}
    v, problems = _convert(row, spec)
    v["aliases"] = v["aliases"] or []  # a blank cell clears the aliases
    key = v["name"] or ""
    obj = University.objects.filter(name=key, is_demo=False).first() if key else None
    existed = obj is not None
    obj = obj or University(is_demo=False)
    for k, val in v.items():
        setattr(obj, k, val if val is not None else ("" if k in ("name", "city", "sector", "source_url") else val))
    if v["sector"] and v["sector"] not in University.Sector.values:
        problems.append(("sector", "use public or private"))
    return key, obj, existed, problems


def _import_programs(row, unis):
    spec = {"name": (str, True), "field": (str, True), "accreditation_status": (str, True), "accreditation_body": (lambda v: v.upper(), False),
            "required_groups": (lambda v: [g.strip() for g in v.split(";") if g.strip()], False),
            "min_percentage": (_dec, False), "weight_matric": (_dec, True), "weight_inter": (_dec, True), "weight_test": (_dec, True),
            "required_test": (str, False), "seats": (_int, False), "fee_admission": (_int, False), "fee_per_semester": (_int, False),
            "fee_hostel": (_int, False), "deadline": (_date, False), "source_url": (str, True), "last_verified_date": (_date, True)}
    v, problems = _convert(row, spec)
    uni_name = _s(row, "university")
    uni = unis(uni_name)
    if not uni_name:
        problems.append(("university", "This field is required."))
    elif uni is None:
        problems.append(("university", f"'{uni_name}' is not in the catalog. Import it in universities.csv first."))
    key = f"{uni_name} / {v['name']}"
    for w in ("weight_matric", "weight_inter", "weight_test"):
        if v[w] is not None and v[w] > 1:
            problems.append((w, "write weights as fractions of 1 (0.40, not 40)"))
    obj = Program.objects.filter(university=uni, name=v["name"]).first() if uni and v["name"] else None
    existed = obj is not None
    obj = obj or Program(university=uni)
    for k, val in v.items():
        if k in ("accreditation_body", "required_test", "name", "source_url"):
            val = val or ""
        if k == "required_groups":
            val = val or []
        if k == "weight_test" and val is None:
            val = Decimal(0)
        setattr(obj, k, val)
    return key, obj, existed, problems


def _import_merits(row, progs):
    spec = {"year": (_int, True), "category": (str, False), "closing_merit": (_dec, True), "seats": (_int, False),
            "source_url": (str, True), "last_verified_date": (_date, True)}
    v, problems = _convert(row, spec)
    uni_name, prog_name = _s(row, "university"), _s(row, "program")
    prog = progs(uni_name, prog_name)
    if not uni_name or not prog_name:
        problems.append(("program", "university and program are required."))
    elif prog is None:
        problems.append(("program", f"'{prog_name}' at '{uni_name}' is not in the catalog. Import it in programs.csv first."))
    v["category"] = v["category"] or "open"
    key = f"{uni_name} / {prog_name} / {v['year']} / {v['category']}"
    obj = Merit.objects.filter(program=prog, year=v["year"], category=v["category"]).first() if prog and v["year"] else None
    existed = obj is not None
    obj = obj or Merit(program=prog)
    for k, val in v.items():
        setattr(obj, k, val if val is not None or k == "seats" else ("" if k == "source_url" else val))
    return key, obj, existed, problems


def _read(kind, text, report):
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = [c.strip() for c in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED[kind] if c not in cols]
    unknown = [c for c in cols if c and c not in COLUMNS[kind]]
    for c in missing:
        report.problems.append((1, "", c, "Required column is missing from the header."))
    for c in unknown:
        report.problems.append((1, "", c, f"Unknown column. Expected: {', '.join(COLUMNS[kind])}"))
    return None if missing or unknown else reader


class _Rollback(Exception):
    pass


def import_files(files, dry_run=False, skip_bad=False):
    """files: {kind: csv text}. Returns reports in import order. Imports nothing if dry_run, or if there are bad rows
    and skip_bad is off."""
    reports = {k: Report(k, f"{k}.csv") for k in ORDER if k in files}
    try:
        with transaction.atomic():
            unis_cache, prog_cache = {}, {}

            def unis(name):
                if name not in unis_cache:
                    unis_cache[name] = University.objects.filter(name=name, is_demo=False).first()
                return unis_cache[name]

            def progs(uni, name):
                u = unis(uni)
                k = (uni, name)
                if k not in prog_cache:
                    prog_cache[k] = Program.objects.filter(university=u, name=name).first() if u else None
                return prog_cache[k]

            for kind in ORDER:
                if kind not in files:
                    continue
                rep, seen = reports[kind], {}
                reader = _read(kind, files[kind], rep)
                if reader is None:
                    continue
                for line, row in enumerate(reader, start=2):
                    if not any((x or "").strip() for x in row.values() if not isinstance(x, list)):
                        continue
                    rep.rows += 1
                    if kind == "universities":
                        key, obj, existed, problems = _import_universities(row)
                    elif kind == "programs":
                        key, obj, existed, problems = _import_programs(row, unis)
                    else:
                        key, obj, existed, problems = _import_merits(row, progs)
                    if None in row:
                        problems.append(("", "row has more cells than the header"))
                    if key in seen:
                        problems.append(("", f"duplicate of line {seen[key]}"))
                    seen.setdefault(key, line)
                    problems = _save(obj, problems)
                    for fld, msg in problems:
                        rep.problems.append((line, key, fld, msg))
                    if not problems:
                        rep.updated += existed
                        rep.created += not existed
                        if kind == "universities":
                            unis_cache[obj.name] = obj
                        elif kind == "programs":
                            prog_cache[(obj.university.name, obj.name)] = obj
            any_bad = any(r.problems for r in reports.values())
            if dry_run or (any_bad and not skip_bad):
                raise _Rollback
            for r in reports.values():
                r.imported = True
    except _Rollback:
        pass
    return [reports[k] for k in ORDER if k in reports]
