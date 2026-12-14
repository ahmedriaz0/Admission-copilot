"""Reads gazette records and decides whether a record belongs to the signed-in student.

The parser's table may or may not have a father_name column yet. When it does, the father's name must match as well as the
student's name; until then only the student's name is compared."""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from django.db import connections, router

from .models import StudentResult

THRESHOLD = 0.85


@dataclass
class Record:
    id: int
    name: str
    father_name: str | None  # None = the parser does not provide it (yet)
    marks: int | None
    board: str
    group: str | None


def _has_father_column():
    alias = router.db_for_read(StudentResult) or "default"
    conn = connections[alias]
    with conn.cursor() as c:
        return any(col.name == "father_name" for col in conn.introspection.get_table_description(c, StudentResult._meta.db_table))


def find(roll, class_level, year, board):
    """The matching gazette record or None. Raises django.db.DatabaseError if the gazette database is down."""
    qs = StudentResult.objects.filter(roll_number=roll, class_level=class_level, year=year, board=board)
    has_father = _has_father_column()
    if not has_father:
        qs = qs.defer("father_name")
    r = qs.first()
    if not r:
        return None
    return Record(r.id, r.name or "", (r.father_name or "") if has_father else None, r.marks, r.board, r.group)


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
