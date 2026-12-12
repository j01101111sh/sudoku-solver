"""URL routing for the versioned ``/api/v1/`` public JSON REST API."""

from django.urls import path

from api import views

app_name = "api"

urlpatterns = [
    path("solve/", views.solve, name="solve"),
    path("jobs/<str:job_token>/", views.job_status, name="job_status"),
    path("validate/", views.validate, name="validate"),
    path("hints/", views.hints, name="hints"),
    path("killer/combinations/", views.killer_combinations, name="killer_combinations"),
    path("generate/", views.generate, name="generate"),
    path("openapi.json", views.openapi_schema, name="openapi_schema"),
    path("docs/", views.docs, name="docs"),
]
