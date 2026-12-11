"""URL routing for the puzzles application."""

from django.urls import path

from puzzles.views import home

app_name = "puzzles"

urlpatterns = [
    path("", home, name="home"),
]
