"""Live responses must match api/openapi.yaml for the three Step-3/Part-A contract additions
(409 result_locked, /config not_ready, gap_year_plan fields). Spec properties are compared both ways, so a field added in code
but not documented (or documented but never returned) fails here."""
from django.core import signing
from django.test import TestCase, override_settings

from accounts.models import Profile, User
from api.test_gap_plan import H, fit, program, student
from api.tests import SPEC, check
from results.models import BoardResult

OPS = {o["operationId"]: o for item in SPEC["paths"].values() for o in item.values() if isinstance(o, dict) and "operationId" in o}


def ok_schema(op_id):
    return next(r for c, r in OPS[op_id]["responses"].items() if c.startswith("2"))["content"]["application/json"]["schema"]


@override_settings(DEMO_MODE=False, RATE_LIMIT_ENABLED=False)
class ContractSyncTests(TestCase):
    def auth(self, prof):
        return {"HTTP_AUTHORIZATION": "Bearer " + signing.dumps({"uid": prof.user_id}, salt="auth"), **H}

    def test_config_not_ready_matches_spec(self):
        body = self.client.get("/api/v1/config", **H).json()
        schema = ok_schema("getConfig")
        check(schema, body, "GET /config")
        self.assertEqual(set(body), set(schema["properties"]))
        self.assertIsInstance(body["not_ready"], list)
        self.assertTrue(body["not_ready"])  # empty test database: catalog and model are not ready

    def test_result_locked_409_matches_spec(self):
        prof = Profile.objects.create(user=User.objects.create(username="l"), full_name="Fic Student", father_name="Fic Father")
        BoardResult.objects.create(profile=prof, level="matric_10", board="B", roll_number=1, year=2023, marks_obtained=900, marks_total=1200,
                                   source="self_reported", status="verified")
        r = self.client.post("/api/v1/results/manual", data={"level": "matric_10", "board": "B", "roll_number": 2, "year": 2023,
                             "marks_obtained": 1000, "marks_total": 1200}, content_type="application/json", **self.auth(prof))
        self.assertEqual(r.status_code, 409)
        spec = OPS["submitManualResult"]["responses"]["409"]["content"]["application/json"]
        check(spec["schema"], r.json(), "409 result_locked")
        self.assertEqual(r.json()["code"], spec["example"]["code"])

    def test_gap_year_plan_matches_spec_for_both_bases(self):
        fit()
        prog = program(merit=95.0)
        schema = SPEC["components"]["schemas"]["AlternatesResponse"]
        self.assertEqual(ok_schema("getAlternates"), {"$ref": "#/components/schemas/AlternatesResponse"})
        plan_props = schema["properties"]["gap_year_plan"]["properties"]
        imp_props = plan_props["improvements"]["items"]["properties"]
        for label, prof in (("per_subject", student()), ("overall_estimate", student(inter_marks=(None,)))):
            with self.subTest(label):
                body = self.client.get("/api/v1/guidance/alternates", {"program_id": prog.id}, **self.auth(prof)).json()
                check(schema, body, label)
                plan = body["gap_year_plan"]
                self.assertEqual(plan["basis"], label)
                self.assertLessEqual(set(plan), set(plan_props))
                self.assertTrue({"target_category", "basis", "feasible", "aggregate_gap", "inter_points_needed", "note", "improvements"} <= set(plan))
                for imp in plan["improvements"]:
                    self.assertEqual(set(imp), set(imp_props))
        self.assertIn("recover_share_percent", plan_props)


@override_settings(DEMO_MODE=False, CHATBOT_BACKEND="retrieval", PLATFORM_UNIVERSITY="Fiction University")
class ChatbotContractTests(TestCase):
    """The chatbot's 200, 422, 429 and 503 responses are in the spec and the live responses validate against it."""

    def setUp(self):
        from api.test_chatbot import prog, uni
        self.prog = prog(uni())
        self.user = User.objects.create(username="cc")
        Profile.objects.create(user=self.user, full_name="Fic")
        self.hdr = {"HTTP_AUTHORIZATION": "Bearer " + signing.dumps({"uid": self.user.pk}, salt="auth"), **H}

    def post(self, q):
        return self.client.post("/api/v1/chatbot/query", data={"question": q}, content_type="application/json", **self.hdr)

    def spec(self, code):
        r = OPS["chatbotQuery"]["responses"][code]
        if "$ref" in r:
            r = SPEC["components"]["responses"][r["$ref"].split("/")[-1]]
        return r["content"]["application/json"]["schema"]

    def test_spec_lists_the_cases(self):
        self.assertTrue({"200", "401", "422", "429", "503"} <= set(OPS["chatbotQuery"]["responses"]))

    @override_settings(RATE_LIMIT_ENABLED=False)
    def test_200_refusal_422_and_503_match_the_spec(self):
        for q in ("fee of computer science", "who is the vice chancellor?"):  # an answer and a refusal
            r = self.post(q)
            self.assertEqual(r.status_code, 200)
            check(SPEC["components"]["schemas"]["ChatAnswer"], r.json(), q)
            self.assertEqual(set(r.json()), {"answer", "refused", "sources"})
        r = self.post("x" * 1001)
        self.assertEqual(r.status_code, 422)
        check(self.spec("422"), r.json(), "422")
        with override_settings(CHATBOT_BACKEND="llm", CHATBOT_LLM_PROVIDER=""):
            r = self.post("fee")
            self.assertEqual(r.status_code, 503)
            check(self.spec("503"), r.json(), "503")

    def test_429_after_30_questions_in_ten_minutes(self):
        from django.conf import settings
        self.assertEqual(settings.RATE_LIMITS["chat_user"], (30, 600))
        with override_settings(RATE_LIMIT_ENABLED=True):
            codes = [self.post("fee of computer science").status_code for _ in range(31)]
            r = self.post("fee")
        self.assertEqual(codes, [200] * 30 + [429])
        self.assertEqual(r.status_code, 429)
        check(self.spec("429"), r.json(), "429")
        self.assertIn("Retry-After", r.headers)
