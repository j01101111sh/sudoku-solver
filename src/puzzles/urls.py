"""URL routing for the puzzles application."""

from django.urls import path

from puzzles.views import (
    hint_view,
    home,
    job_status_view,
    killer_combinations_view,
    solve_view,
    workspace,
)

app_name = "puzzles"

urlpatterns = [
    path("", home, name="home"),
    path("solver/", workspace, name="workspace"),
    path("solve/", solve_view, name="solve"),
    path("jobs/<str:job_token>/status/", job_status_view, name="job_status"),
    path("hints/", hint_view, name="hints"),
    path("tools/killer-combinations/", killer_combinations_view, name="killer_combinations"),
]
