"""Root URL configuration for the Sudoku Solver Django application."""

from django.contrib import admin
from django.urls import include, path

from config.views import csp_report, healthz, readyz

urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz/", healthz, name="healthz"),
    path("readyz/", readyz, name="readyz"),
    path("csp-report/", csp_report, name="csp_report"),
    path("api/v1/", include("api.urls")),
    path("account/", include("accounts.urls")),
    path("", include("puzzles.urls")),
]
