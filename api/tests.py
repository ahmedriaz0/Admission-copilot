from pathlib import Path

import yaml
from django.test import SimpleTestCase
from openapi_schema_validator import OAS30Validator
from openapi_spec_validator import validate

SPEC = yaml.safe_load((Path(__file__).parent / "openapi.yaml").read_text(encoding="utf-8"))
OPS = [(m.upper(), p, o) for p, item in SPEC["paths"].items() for m, o in item.items()]
PUBLIC = {"getConfig", "recordConsent", "verifyCnic", "verifyOtp", "resendOtp"}


def check(schema, example, where):
    # Embedding components lets '#/components/...' refs resolve against this dict.
    errs = list(OAS30Validator({"components": SPEC["components"], **schema}).iter_errors(example))
    assert not errs, f"{where}: {errs[0].message}"


class OpenApiTests(SimpleTestCase):
    def test_spec_is_valid_openapi_3(self):
        validate(SPEC)

    def test_every_user_flow_step_has_an_endpoint(self):
        steps = {o["x-flow-step"] for *_, o in OPS}
        self.assertEqual(steps, set(range(1, 12)))

    def test_every_operation_has_error_codes_and_examples(self):
        for method, path, op in OPS:
            where = f"{method} {path}"
            codes = set(op["responses"])
            self.assertIn("500", codes, where)
            if op["operationId"] not in PUBLIC:
                self.assertIn("401", codes, where)
            if "requestBody" in op and op["requestBody"]["content"].get("application/json"):
                self.assertIn("400", codes, where)
            ok = next(r for c, r in op["responses"].items() if c.startswith("2"))
            if ok.get("content"):
                self.assertTrue(all("example" in m for m in ok["content"].values()), where)

    def test_examples_match_their_schemas(self):
        for method, path, op in OPS:
            bodies = [op.get("requestBody", {})] + [r for r in op["responses"].values() if "content" in r]
            for body in bodies:
                for mt in body.get("content", {}).values():
                    if "example" in mt and "$ref" not in mt["schema"] or "example" in mt and mt["schema"].get("type") != "string":
                        check(mt["schema"], mt["example"], f"{method} {path}")
