"""The application fields we check and ask for.

THIS IS A MOCK FIELD LIST. It is a generic set for testing and is NOT PU's real application form. When PU's real list is available,
replace FIELDS (and required_fields) here; nothing else needs to change. Each field is either filled from the student's verified
profile ("profile") or asked from the student ("student")."""
import re
from dataclasses import dataclass

FORM_NAME = "Mock PU form (generic test field list)"
NOTICE = "This is a generic test field list. It is NOT PU's real application form."


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    source: str  # "profile": taken from the verified records; "student": asked from the student
    path: str = ""  # profile fields: dotted path into the application payload
    kind: str = "text"  # text | email
    sensitive: bool = False  # never echoed back by the API (CNIC, mobile)
    needs_test: bool = False  # only when the program requires an entry test


FIELDS = (
    Field("full_name", "Full name", "profile", "applicant.full_name"),
    Field("father_name", "Father's name", "profile", "applicant.father_name"),
    Field("cnic", "CNIC or B-Form number", "profile", "applicant.cnic", sensitive=True),
    Field("date_of_birth", "Date of birth", "profile", "applicant.date_of_birth"),
    Field("mobile", "Mobile number", "profile", "applicant.mobile", sensitive=True),
    Field("matric_marks", "Matric marks", "profile", "academics.matric.marks_obtained"),
    Field("inter_marks", "Intermediate marks", "profile", "academics.inter.marks_obtained"),
    Field("inter_group", "Intermediate group", "profile", "academics.inter.group"),
    Field("entry_test_score", "Entry test score", "profile", "academics.entry_test.score", needs_test=True),
    Field("email", "Email address", "student", kind="email"),
    Field("postal_address", "Postal address", "student"),
    Field("domicile_district", "District of domicile", "student"),
)
BY_KEY = {f.key: f for f in FIELDS}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def required_fields(program):
    return [f for f in FIELDS if not f.needs_test or program.required_test]


def _get(d, path):
    for part in path.split("."):
        d = d.get(part) if isinstance(d, dict) else None
    return d


def evaluate(program, payload, extra):
    """One row per required field: filled, missing (the student can supply it) or missing_from_records (fix the results first)."""
    rows = []
    for f in required_fields(program):
        val = _get(payload, f.path) if f.source == "profile" else (extra or {}).get(f.key)
        filled = val not in (None, "")
        rows.append({"key": f.key, "label": f.label, "source": f.source, "kind": f.kind,
                     "status": "filled" if filled else ("missing" if f.source == "student" else "missing_from_records"),
                     "value": None if f.sensitive or not filled else str(val)})
    return rows


def missing_keys(rows):
    return [r["key"] for r in rows if r["status"] != "filled"]


def check_item(key, value):
    """Returns an error message, or None if the answer is acceptable. Only student-sourced fields can be set."""
    f = BY_KEY.get(key)
    if not f or f.source != "student":
        return "This item is not asked from you."
    if not isinstance(value, str) or not value.strip():
        return "Required."
    if len(value.strip()) > 200:
        return "At most 200 characters."
    if f.kind == "email" and not EMAIL.match(value.strip()):
        return "Enter a valid email address."
    return None


def form_values(program, payload, extra):
    """The full field values, as the mock portal's form receives them (this includes the CNIC and mobile)."""
    out = {}
    for f in required_fields(program):
        out[f.key] = _get(payload, f.path) if f.source == "profile" else (extra or {}).get(f.key)
    return out
