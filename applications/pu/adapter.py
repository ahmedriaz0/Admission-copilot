"""PU adapter. MOCKED: it talks only to the local mock portal (mock_portal.py), with test data, and only in DEMO_MODE.

There is no live submission: we have no permission from PU, so this code never logs in to, scrapes or submits to PU's real portal.
PU_SUBMISSION_BACKEND accepts "disabled" or "mock" only, and the client below refuses any host except this machine."""
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings

from . import requirements

LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}
MOCK_NOTE = "Mock submission: nothing was sent to PU"


class AdapterError(Exception):
    def __init__(self, message, status=422, code="mock_failed"):
        super().__init__(message)
        self.status, self.code = status, code


def mock_enabled():
    return bool(settings.DEMO_MODE) and settings.PU_SUBMISSION_BACKEND == "mock"


def http_post(url, data):
    """The default transport: a plain HTTP POST that only ever goes to this machine."""
    if (urlparse(url).hostname or "") not in LOCAL_HOSTS:
        raise AdapterError("The mock adapter only talks to the local mock portal.", 500, "not_local")
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (host checked above)
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def submit(app, payload, base_url, transport=http_post):
    """Fill the mock portal's form for an approved application and send it to the local mock portal."""
    if not mock_enabled():
        raise AdapterError("Mock submission is only available in demo mode.", 403, "mock_disabled")
    rows = requirements.evaluate(app.program, payload, app.extra)
    missing = requirements.missing_keys(rows)
    if missing:
        raise AdapterError("Items are still missing: " + ", ".join(missing), 422, "missing_items")
    status, body = transport(base_url.rstrip("/") + "/applications",
                             {"program_id": app.program_id, "fields": requirements.form_values(app.program, payload, app.extra)})
    if status != 201:
        raise AdapterError(body.get("message", "The mock portal refused the form."), 422, body.get("code", "mock_failed"))
    return body["reference"]
