from django.urls import path

from . import mock_portal

urlpatterns = [path("", mock_portal.info), path("applications", mock_portal.applications)]
