"""Django AppConfig for the puzzles application."""

from django.apps import AppConfig


class PuzzlesConfig(AppConfig):
    """Application configuration for Sudoku puzzles and background tasks."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "puzzles"
