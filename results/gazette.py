"""Reads gazette records and decides whether a record belongs to the signed-in student.

The parser's table may or may not have a father_name column yet. When it does, the father's name must match as well as the
student's name; until then only the student's name is compared."""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from django.db import connections, router, transaction

from .models import StudentResult, StudentSubjectMark

THRESHOLD = 0.85


@dataclass
class Record:
    id: int
    name: str
    father_name: str | None  # None = the parser does not provide it (yet)
    marks: int | None
    board: str
    group: str | None
    subjects: list | None = None  # [(subject, marks, marks_total)]; None = the parser does not provide subject marks (or they failed the checks)


def _has_father_column():
    alias = router.db_for_read(StudentResult) or "default"
    conn = connections[alias]
    with conn.cursor() as c:
        return any(col.name == "father_name" for col in conn.introspection.get_table_description(c, StudentResult._meta.db_table))


def _has_subject_table():
    alias = router.db_for_read(StudentSubjectMark) or "default"
    return StudentSubjectMark._meta.db_table in connections[alias].introspection.table_names()


def consistent(marks, subjects):
    """Subject marks are only trusted if they follow the contract: no duplicates, none above its total, and (when nobody is absent)
    they add up to the result's marks."""
    names = [s[0].casefold() for s in subjects]
    if not subjects or len(set(names)) != len(names):
        return False
    if any(t <= 0 or (m is not None and not 0 <= m <= t) for _, m, t in subjects):
        return False
    return marks is None or any(m is None for _, m, _ in subjects) or sum(m for _, m, _ in subjects) == marks


def find(roll, class_level, year, board):
    """The matching gazette record or None. Raises django.db.DatabaseError if the gazette database is down."""
    # A savepoint, so a missing table or a dropped connection cannot leave the caller's PostgreSQL transaction aborted.
    with transaction.atomic(using=router.db_for_read(StudentResult) or "default"):
        return _find(roll, class_level, year, board)


def _find(roll, class_level, year, board):
    qs = StudentResult.objects.filter(roll_number=roll, class_level=class_level, year=year, board=board)
    has_father = _has_father_column()
    if not has_father:
        qs = qs.defer("father_name")
    r = qs.first()
    if not r:
        return None
    subjects = None
    if _has_subject_table():
        rows = [(s.subject, s.marks, s.marks_total) for s in StudentSubjectMark.objects.filter(result_id=r.id).order_by("id")]
        subjects = rows if consistent(r.marks, rows) else None
    return Record(r.id, r.name or "", (r.father_name or "") if has_father else None, r.marks, r.board, r.group, subjects)


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z\s]", " ", (s or "").casefold())).strip()


def similar(a, b):
    a, b = _norm(a), _norm(b)
    return bool(a) and bool(b) and SequenceMatcher(None, a, b).ratio() >= THRESHOLD


def belongs_to(record, profile):
    """True if the record is this student's. Uses father's name too whenever the parser provides it."""
    if not similar(record.name, profile.full_name):
        return False
    if record.father_name is None:
        return True
    return similar(record.father_name, profile.father_name)
