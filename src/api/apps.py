"""Django AppConfig for the public REST API application."""

from django.apps import AppConfig


class ApiConfig(AppConfig):
    """Application configuration for the versioned public JSON REST API."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "api"
    verbose_name = "Public API"
