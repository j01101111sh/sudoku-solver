"""Custom user model for Sudoku Solver."""

from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Project-specific custom user model extending Django's ``AbstractUser``.

    Defined prior to feature migrations so ``AUTH_USER_MODEL`` is locked early
    and user profile fields can evolve cleanly in later epics.
    """
