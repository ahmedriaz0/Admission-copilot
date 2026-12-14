"""Checks a parser output record against docs/gazette_parser_contract.md. The parser team can run this on its own output."""
from datetime import date

GROUPS_INTER = ("Pre-Medical", "Pre-Engineering", "ICS", "I.Com", "FA")
GROUPS_MATRIC = ("Science", "Arts")
STATUSES = ("pass", "fail", "absent", "withheld")


def validate_record(r):
    """Returns a list of problems; an empty list means the record follows the contract."""
    p = []

    def need(key, kind):
        v = r.get(key)
        if isinstance(v, bool) or not isinstance(v, kind) or (isinstance(v, str) and not v.strip()):
            p.append(f"{key}: required, {kind.__name__}")
            return None
        return v

    need("roll_number", int)
    need("board", str)
    level = r.get("class_level")
    if level not in (9, 10, 11, 12):
        p.append("class_level: must be 9, 10, 11 or 12")
    year = need("year", int)
    if year is not None and not 2000 <= year <= date.today().year:
        p.append("year: out of range")
    for k in ("name", "father_name"):
        v = need(k, str)
        if v is not None and (v != v.strip() or "  " in v):
            p.append(f"{k}: trim and collapse spaces")
    group = r.get("group")
    allowed = GROUPS_INTER if level in (11, 12) else GROUPS_MATRIC
    if level in (11, 12) and group not in allowed:
        p.append(f"group: must be one of {', '.join(allowed)}")
    if level in (9, 10) and group is not None and group not in allowed:
        p.append(f"group: must be null or one of {', '.join(allowed)}")
    if r.get("result_status") not in STATUSES:
        p.append(f"result_status: must be one of {', '.join(STATUSES)}")
    marks, total = r.get("marks"), r.get("marks_total")
    if marks is not None and (isinstance(marks, bool) or not isinstance(marks, int) or marks < 0):
        p.append("marks: whole number or null")
    if isinstance(total, bool) or not isinstance(total, int) or total <= 0:
        p.append("marks_total: positive whole number (the total printed for that exam)")
    elif isinstance(marks, int) and marks > total:
        p.append("marks: cannot exceed marks_total")
    subjects = r.get("subjects")
    if not isinstance(subjects, list):
        p.append("subjects: list (empty only if the gazette prints no subject marks)")
        return p
    seen, got_sum, has_null = set(), 0, False
    for i, s in enumerate(subjects):
        name = s.get("subject") if isinstance(s, dict) else None
        if not isinstance(name, str) or not name.strip() or name != " ".join(name.split()):
            p.append(f"subjects[{i}].subject: required, trimmed text")
            continue
        if name.casefold() in seen:
            p.append(f"subjects[{i}].subject: duplicate '{name}'")
        seen.add(name.casefold())
        m, t = s.get("marks"), s.get("marks_total")
        if m is not None and (isinstance(m, bool) or not isinstance(m, int) or m < 0):
            p.append(f"subjects[{i}].marks: whole number or null (null = absent)")
        if isinstance(t, bool) or not isinstance(t, int) or t <= 0:
            p.append(f"subjects[{i}].marks_total: positive whole number")
        elif isinstance(m, int) and m > t:
            p.append(f"subjects[{i}].marks: cannot exceed marks_total")
        if m is None:
            has_null = True
        elif isinstance(m, int):
            got_sum += m
    if subjects and isinstance(marks, int) and not has_null and not p and got_sum != marks:
        p.append(f"subjects: marks add up to {got_sum} but marks is {marks}")
    return p
