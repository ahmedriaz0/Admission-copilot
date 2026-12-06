import json
from pathlib import Path

from django.core.exceptions import ValidationError
from jsonschema import Draft202012Validator, FormatChecker

_SCHEMA = json.loads((Path(__file__).resolve().parent.parent / "schemas" / "application_input.schema.json").read_text())
_validator = Draft202012Validator(_SCHEMA, format_checker=FormatChecker())


def validate_application_payload(payload):
    errors = [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in _validator.iter_errors(payload)]
    if errors:
        raise ValidationError(errors)
