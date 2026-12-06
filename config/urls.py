from pathlib import Path

from django.contrib import admin
from django.http import FileResponse, HttpResponse
from django.urls import path

SPEC = Path(__file__).resolve().parent.parent / "api" / "openapi.yaml"
REDOC = '<!doctype html><title>Admission Copilot API</title><redoc spec-url="/api/openapi.yaml"></redoc><script src="https://cdn.redoc.ly/redoc/latest/bundles/redoc.standalone.js"></script>'

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/openapi.yaml", lambda r: FileResponse(open(SPEC, "rb"), content_type="application/yaml")),
    path("api/docs/", lambda r: HttpResponse(REDOC)),
]
