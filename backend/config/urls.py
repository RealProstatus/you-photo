"""Root URL routing configuration for the YouPhoto project."""

from __future__ import annotations

import importlib.util

from django.contrib import admin
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.urls import include, path


def _module_exists(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ModuleNotFoundError, ValueError):
        return False


def health(request: object) -> JsonResponse:
    """Check that the application can reach its configured database."""
    del request
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("health/", health),
    path("admin/", admin.site.urls),
]

if _module_exists("apps.notifications.urls"):
    urlpatterns.append(path("api/v1/notifications/", include("apps.notifications.urls")))

if _module_exists("api.urls"):
    urlpatterns.append(path("api/v1/", include("api.urls")))

if _module_exists("apps.web.urls"):
    urlpatterns.append(path("", include("apps.web.urls")))
