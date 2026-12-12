"""URL routing for the puzzles application."""

from django.urls import path

from puzzles.views import (
    daily_hub_view,
    daily_play_view,
    daily_submit_view,
    export_puzzle_view,
    hint_view,
    home,
    import_puzzle_view,
    job_status_view,
    killer_combinations_view,
    new_play_puzzle_view,
    ocr_import_view,
    ocr_status_view,
    play_workspace,
    puzzle_detail_view,
    puzzle_print_view,
    share_puzzle_view,
    solve_view,
    workspace,
)

app_name = "puzzles"

urlpatterns = [
    path("", home, name="home"),
    path("solver/", workspace, name="workspace"),
    path("play/", play_workspace, name="play"),
    path("play/new/", new_play_puzzle_view, name="new_play_puzzle"),
    path("import/", import_puzzle_view, name="import_puzzle"),
    path("import/ocr/", ocr_import_view, name="ocr_import"),
    path("import/ocr/<str:job_token>/status/", ocr_status_view, name="ocr_status"),
    path("export/", export_puzzle_view, name="export_puzzle"),
    path("share/", share_puzzle_view, name="share_puzzle"),
    path("p/<slug:slug>/", puzzle_detail_view, name="puzzle_detail"),
    path("p/<slug:slug>/print/", puzzle_print_view, name="puzzle_print"),
    path("daily/", daily_hub_view, name="daily_hub"),
    path("daily/submit/", daily_submit_view, name="daily_submit"),
    path("daily/<str:challenge_date>/<str:variant>/", daily_play_view, name="daily_play"),
    path("solve/", solve_view, name="solve"),
    path("jobs/<str:job_token>/status/", job_status_view, name="job_status"),
    path("hints/", hint_view, name="hints"),
    path("tools/killer-combinations/", killer_combinations_view, name="killer_combinations"),
]
