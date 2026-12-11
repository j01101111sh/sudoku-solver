"""Django AppConfig for the accounts application."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Application configuration for custom user accounts."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"
