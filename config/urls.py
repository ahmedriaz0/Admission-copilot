from pathlib import Path

from django.contrib import admin
from django.http import FileResponse, HttpResponse
from django.urls import include, path

from api import views

SPEC = Path(__file__).resolve().parent.parent / "api" / "openapi.yaml"
WEB = Path(__file__).resolve().parent.parent / "web"
REDOC = '<!doctype html><title>Admission Copilot API</title><redoc spec-url="/api/openapi.yaml"></redoc><script src="https://cdn.redoc.ly/redoc/latest/bundles/redoc.standalone.js"></script>'

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("api.urls")),
    path("mock-pu/", include("applications.pu.urls")),  # local mock portal; answers only in DEMO_MODE
    path("healthz", views.healthz),
    path("", lambda r: FileResponse(open(WEB / "index.html", "rb"), content_type="text/html")),
    path("api/openapi.yaml", lambda r: FileResponse(open(SPEC, "rb"), content_type="application/yaml")),
    path("api/docs/", lambda r: HttpResponse(REDOC)),
]
