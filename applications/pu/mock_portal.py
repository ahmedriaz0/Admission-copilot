"""A LOCAL MOCK of a university application portal. It is NOT PU's portal and shares nothing with it.

It exists so the adapter can be built and tested without contacting PU. It is stateless (it keeps no CNIC or mobile) and answers
only in DEMO_MODE; anywhere else every route is a 404."""
import hashlib
import json

from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from catalog.models import Program

from . import requirements
from .adapter import MOCK_NOTE, mock_enabled


def info(request):
    if not mock_enabled():
        raise Http404
    return HttpResponse("<h1>Mock PU portal</h1><p>A local stand-in for testing. " + requirements.NOTICE + " " + MOCK_NOTE + ".</p>")


@csrf_exempt
def applications(request):
    if not mock_enabled() or request.method != "POST":
        raise Http404
    try:
        body = json.loads(request.body or b"{}")
        program = Program.objects.get(pk=body["program_id"])
        fields = body["fields"]
        assert isinstance(fields, dict)
    except (ValueError, KeyError, AssertionError, Program.DoesNotExist):
        return JsonResponse({"code": "bad_form", "message": "The mock portal needs program_id and fields."}, status=400)
    missing = [f.key for f in requirements.required_fields(program) if fields.get(f.key) in (None, "")]
    if missing:
        return JsonResponse({"code": "missing_fields", "message": "The mock portal refused the form: missing " + ", ".join(missing)}, status=422)
    ref = "MOCK-PU-" + hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()[:10].upper()
    return JsonResponse({"reference": ref, "message": MOCK_NOTE}, status=201)
