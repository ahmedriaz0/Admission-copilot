"""Test-only stand-in for the parser's read-only gazette tables (student_results, student_subject_marks).

The app never creates or writes these tables; in production they belong to the parser's database. Tests build them with plain
SQL that SQLite and PostgreSQL both accept, on the connection the app actually reads from. Call it inside a TestCase: the DDL is
rolled back with the test's transaction on both databases, so nothing is left behind. (In a TransactionTestCase call drop_gazette.)"""
from django.db import connections, router

from results.models import StudentResult

# (roll, name, marks, board, group, class, year)
ROW = (555, "Fic Student", 460, "BISE X", "ICS", 11, 2025)


def _conn():
    return connections[router.db_for_read(StudentResult) or "default"]


def drop_gazette():
    with _conn().cursor() as c:
        c.execute("DROP TABLE IF EXISTS student_subject_marks")
        c.execute("DROP TABLE IF EXISTS student_results")


def create_gazette(rows=(ROW,), subjects=None, father_names=None):
    """rows: (roll, name, marks, board, group, class, year); ids are 1..n. subjects: (result_id, subject, marks, total) or None for no table.
    father_names: None = the parser has no father_name column yet; else one value per row."""
    drop_gazette()
    father = father_names is not None
    with _conn().cursor() as c:
        c.execute('CREATE TABLE student_results (id integer PRIMARY KEY, roll_number bigint, name text, marks integer, board text, '
                  '"group" text, "class" integer, year integer, created_at timestamp' + (", father_name text)" if father else ")"))
        for n, r in enumerate(rows, 1):
            extra = [father_names[n - 1]] if father else []
            c.execute('INSERT INTO student_results (id, roll_number, name, marks, board, "group", "class", year' + (", father_name" if father else "")
                      + ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s" + (", %s)" if father else ")"), [n, *r, *extra])
        if subjects is not None:
            c.execute("CREATE TABLE student_subject_marks (id integer PRIMARY KEY, result_id bigint, subject text, marks integer, marks_total integer)")
            for n, s in enumerate(subjects, 1):
                c.execute("INSERT INTO student_subject_marks (id, result_id, subject, marks, marks_total) VALUES (%s, %s, %s, %s, %s)", [n, *s])
