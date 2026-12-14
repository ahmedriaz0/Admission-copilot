"""D4.3: per-subject gap-year planner, its fallback, and reading subject marks from the gazette. All data is fictional."""
from datetime import date

from django.core import signing
from django.db import connection
from django.test import TestCase, override_settings

from accounts.models import Profile, User
from api import engine
from catalog.models import ChanceModelFit, Merit, Program, University
from results.models import BoardResult, SubjectMark

H = {"HTTP_HOST": "localhost"}
SRC = "https://fictional-uni.edu.pk/m"
YEAR = date.today().year - 1


def fit(sigma=2.0):
    return ChanceModelFit.objects.create(data_source="real", params={"beta": 0.0, "sigma": sigma}, metrics={}, report="", usable=True)


def program(w=(0.2, 0.8, 0.0), merit=80.0):
    u, _ = University.objects.get_or_create(name="Fiction U", defaults=dict(city="X", sector="public", hec_recognised=True, source_url=SRC,
                                                                          last_verified_date="2026-01-01"))
    p = Program.objects.create(university=u, name=f"BS Fiction {Program.objects.count()}", field="law", weight_matric=w[0], weight_inter=w[1], weight_test=w[2],
                               source_url=SRC, last_verified_date="2026-01-01")
    for y in (YEAR - 1, YEAR):
        Merit.objects.create(program=p, year=y, closing_merit=merit, source_url=SRC, last_verified_date="2026-01-01")
    return p


def student(inter_marks=((("English", 100, 150), ("Physics", 120, 200), ("Maths", 100, 200)),), matric=900):
    """Matric plus one or two Intermediate parts with subject marks (None = no subject rows)."""
    u = User.objects.create(username=f"s{User.objects.count()}")
    prof = Profile.objects.create(user=u, full_name="Fic Student", father_name="Fic Father", date_of_birth=date(2000, 1, 1))
    BoardResult.objects.create(profile=prof, level="matric_10", board="B", roll_number=1, year=2023, marks_obtained=matric, marks_total=1200)
    for i, subs in enumerate(inter_marks):
        got = sum(s[1] for s in subs) if subs else 300
        tot = sum(s[2] for s in subs) if subs else 550
        r = BoardResult.objects.create(profile=prof, level=f"inter_{i + 1}", board="B", roll_number=2 + i, year=2025, exam_group="ICS",
                                       marks_obtained=got, marks_total=tot)
        for name, m, t in subs or ():
            SubjectMark.objects.create(board_result=r, subject=name, marks_obtained=m, marks_total=t)
    return prof


@override_settings(DEMO_MODE=False)
class PlannerTests(TestCase):
    def setUp(self):
        fit()

    def plan(self, prof, prog):
        return engine.gap_year(prof, prog, engine.evaluate(prof, prog))

    def test_per_subject_plan_wins_back_the_same_share_in_each_subject_and_reaches_the_gap(self):
        prof, prog = student(), program()
        g = self.plan(prof, prog)
        self.assertEqual((g["basis"], g["feasible"], g["target_category"]), ("per_subject", True, "likely"))
        # marks to win back = inter points needed x inter total / 100 (here the three subjects total 550)
        gain = g["inter_points_needed"] / 100 * 550
        won = sum(i["target_marks"] - i["current_marks"] for i in g["improvements"])
        self.assertGreaterEqual(won, gain - 0.5)  # rounding up per subject never undershoots
        self.assertLess(won, gain + len(g["improvements"]))  # and never overshoots by more than one mark per subject
        by = {i["subject"]: i for i in g["improvements"]}
        shares = [(i["target_marks"] - i["current_marks"]) / (i["marks_total"] - i["current_marks"]) for i in by.values()]
        self.assertLess(max(shares) - min(shares), 0.05)  # same share everywhere (to rounding)
        self.assertTrue(all(i["target_marks"] <= i["marks_total"] for i in by.values()))
        self.assertIn("recover_share_percent", g)

    def test_applying_the_plan_actually_reaches_likely(self):
        prof, prog = student(), program()
        g = self.plan(prof, prog)
        for i in g["improvements"]:
            SubjectMark.objects.filter(board_result__profile=prof, subject=i["subject"]).update(marks_obtained=i["target_marks"])
        for r in prof.board_results.filter(level="inter_1"):
            r.marks_obtained = sum(s.marks_obtained for s in r.subjects.all())
            r.save()
        ev = engine.evaluate(prof, prog)
        self.assertGreaterEqual(ev["chance"]["chance_mid"], engine.thresholds()[1] - 1.5)

    def test_subjects_from_both_parts_are_listed_with_their_part(self):
        prof = student(inter_marks=((("English", 100, 150), ("Physics", 120, 200)), (("English", 90, 150), ("Chemistry", 110, 200))))
        g = self.plan(prof, program())
        self.assertEqual({(i["part"], i["subject"]) for i in g["improvements"]}, {("inter_1", "English"), ("inter_1", "Physics"), ("inter_2", "English"), ("inter_2", "Chemistry")})

    def test_without_subject_marks_it_falls_back_and_says_so(self):
        g = self.plan(student(inter_marks=(None,)), program())
        self.assertEqual((g["basis"], g["improvements"]), ("overall_estimate", []))
        self.assertIn("not available", g["note"])
        self.assertIn("overall estimate", g["note"])
        self.assertGreater(g["inter_points_needed"], 0)

    def test_one_part_without_subjects_also_falls_back(self):
        prof = student(inter_marks=((("English", 100, 150), ("Physics", 120, 200)), None))
        self.assertEqual(self.plan(prof, program())["basis"], "overall_estimate")

    def test_subject_totals_that_do_not_match_the_result_fall_back(self):
        prof = student()
        BoardResult.objects.filter(level="inter_1").update(marks_total=600)
        g = self.plan(prof, program())
        self.assertEqual(g["basis"], "overall_estimate")
        self.assertIn("do not add up", g["note"])

    def test_not_reachable_by_improvement_alone_is_reported(self):
        prof = student(inter_marks=((("English", 148, 150), ("Physics", 198, 200)),), matric=600)
        g = self.plan(prof, program(w=(0.1, 0.9, 0.0), merit=99.0))
        self.assertEqual((g["basis"], g["feasible"]), ("per_subject", False))
        self.assertIn("Even full marks", g["note"])

    def test_no_plan_when_already_likely_or_no_model(self):
        prof = student()
        self.assertIsNone(self.plan(prof, program(merit=40.0)))
        ChanceModelFit.objects.all().delete()
        self.assertIsNone(self.plan(prof, program(merit=95.0)))

    def test_program_that_ignores_inter_marks_says_so(self):
        g = self.plan(student(), program(w=(1.0, 0.0, 0.0), merit=95.0))
        self.assertEqual((g["basis"], g["feasible"]), ("none", False))

    def test_a_rejected_result_is_not_planned_with(self):
        prof = student()
        BoardResult.objects.filter(level="inter_1").update(status="rejected")
        self.assertIsNone(self.plan(prof, program()))  # nothing usable left: no chance, so no plan


@override_settings(DEMO_MODE=False, RATE_LIMIT_ENABLED=False)
class EndpointAndGazetteTests(TestCase):
    def setUp(self):
        fit()
        self.prog = program(merit=95.0)

    def alternates(self, prof):
        tok = signing.dumps({"uid": prof.user_id}, salt="auth")
        return self.client.get("/api/v1/guidance/alternates", {"program_id": self.prog.id}, HTTP_AUTHORIZATION=f"Bearer {tok}", **H).json()

    def test_endpoint_returns_the_contract_shape(self):
        g = self.alternates(student())["gap_year_plan"]
        self.assertEqual(g["target_category"], "likely")
        for k in ("basis", "feasible", "aggregate_gap", "inter_points_needed", "note", "improvements"):
            self.assertIn(k, g)
        self.assertEqual(set(g["improvements"][0]), {"part", "subject", "current", "target", "current_marks", "target_marks", "marks_total"})

    def _gazette_tables(self, with_subjects=True, subject_rows=None):
        with connection.cursor() as c:
            c.execute("""CREATE TABLE student_results (id integer primary key, roll_number bigint, name text, marks integer, board text,
                         "group" text, "class" integer, year integer, created_at datetime)""")
            c.execute("INSERT INTO student_results VALUES (1, 555, 'Fic Student', 460, 'BISE X', 'ICS', 11, 2025, NULL)")
            if with_subjects:
                c.execute("CREATE TABLE student_subject_marks (id integer primary key, result_id bigint, subject text, marks integer, marks_total integer)")
                c.executemany("INSERT INTO student_subject_marks (result_id, subject, marks, marks_total) VALUES (1, %s, %s, %s)",
                              subject_rows or [("English", 100, 150), ("Physics", 160, 200), ("Maths", 200, 200)])

    def fetch(self, prof):
        tok = signing.dumps({"uid": prof.user_id}, salt="auth")
        return self.client.post("/api/v1/results/fetch", data={"exams": [{"level": "inter_1", "board": "BISE X", "roll_number": 555, "year": 2025}]},
                                content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {tok}", **H)

    def prof(self):
        return Profile.objects.create(user=User.objects.create(username="g"), full_name="Fic Student", father_name="Fic Father")

    def test_subject_marks_from_the_gazette_are_stored_with_the_result(self):
        self._gazette_tables()
        p = self.prof()
        self.assertEqual(self.fetch(p).status_code, 200)
        self.assertEqual(sorted(SubjectMark.objects.values_list("subject", "marks_obtained", "marks_total")),
                         [("English", 100, 150), ("Maths", 200, 200), ("Physics", 160, 200)])
        self.fetch(p)  # fetching again replaces, never duplicates
        self.assertEqual(SubjectMark.objects.count(), 3)

    def test_missing_subject_table_is_fine(self):
        self._gazette_tables(with_subjects=False)
        self.assertEqual(self.fetch(self.prof()).status_code, 200)
        self.assertEqual(SubjectMark.objects.count(), 0)

    def test_inconsistent_subject_marks_are_ignored_not_trusted(self):
        self._gazette_tables(subject_rows=[("English", 100, 150), ("Physics", 160, 200), ("Maths", 150, 200)])  # sums to 410, not 460
        self.assertEqual(self.fetch(self.prof()).status_code, 200)
        self.assertEqual(SubjectMark.objects.count(), 0)

    def test_a_manual_overwrite_drops_the_old_subject_marks(self):
        self._gazette_tables()
        p = self.prof()
        self.fetch(p)
        BoardResult.objects.filter(profile=p).update(status="pending_verification", source="self_reported")
        tok = signing.dumps({"uid": p.user_id}, salt="auth")
        r = self.client.post("/api/v1/results/manual", data={"level": "inter_1", "board": "B", "roll_number": 9, "year": 2025, "marks_obtained": 300,
                             "marks_total": 550, "exam_group": "ICS"}, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {tok}", **H)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(SubjectMark.objects.count(), 0)
