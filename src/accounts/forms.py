"""Django forms for optional user registration, authentication, and password reset."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from accounts.models import User

__all__ = [
    "AccountLoginForm",
    "AccountPasswordResetRequestForm",
    "AccountRegistrationForm",
]

_INPUT_CSS_CLASS = (
    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 "
    "focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-950 "
    "dark:text-slate-100"
)


class AccountRegistrationForm(UserCreationForm):
    """Registration form for creating an optional ``accounts.User`` account."""

    email = forms.EmailField(
        required=False,
        max_length=254,
        help_text="Optional email address used only for password resets.",
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "you@example.com",
                "class": _INPUT_CSS_CLASS,
            }
        ),
    )

    class Meta:
        """Form model binding and field ordering for user registration."""

        model = User
        fields = ("username", "email")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Apply consistent Tailwind utility classes to all registration inputs.

        Args:
            *args: Positional arguments forwarded to ``UserCreationForm``.
            **kwargs: Keyword arguments forwarded to ``UserCreationForm``.
        """
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {
                "autocomplete": "username",
                "placeholder": "Choose a username",
                "class": _INPUT_CSS_CLASS,
            }
        )
        self.fields["password1"].widget.attrs.update(
            {
                "autocomplete": "new-password",
                "class": _INPUT_CSS_CLASS,
            }
        )
        self.fields["password2"].widget.attrs.update(
            {
                "autocomplete": "new-password",
                "class": _INPUT_CSS_CLASS,
            }
        )

    def clean_email(self) -> str:
        """Normalize an optional email address by trimming whitespace and lowercasing.

        Returns:
            Normalized email string, or an empty string if omitted.
        """
        raw = self.cleaned_data.get("email", "")
        return str(raw).strip().lower()


class AccountLoginForm(AuthenticationForm):
    """Authentication form styled for the Sudoku Solver account login page."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Apply consistent Tailwind utility classes to login form inputs.

        Args:
            *args: Positional arguments forwarded to ``AuthenticationForm``.
            **kwargs: Keyword arguments forwarded to ``AuthenticationForm``.
        """
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {
                "autocomplete": "username",
                "placeholder": "Username",
                "class": _INPUT_CSS_CLASS,
            }
        )
        self.fields["password"].widget.attrs.update(
            {
                "autocomplete": "current-password",
                "placeholder": "Password",
                "class": _INPUT_CSS_CLASS,
            }
        )


class AccountPasswordResetRequestForm(forms.Form):
    """Email submission form for requesting an asynchronous password reset link."""

    email = forms.EmailField(
        max_length=254,
        required=True,
        label="Email address",
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "you@example.com",
                "class": _INPUT_CSS_CLASS,
            }
        ),
    )

    def clean_email(self) -> str:
        """Normalize the submitted email address.

        Returns:
            Trimmed lowercase email address string.
        """
        return str(self.cleaned_data["email"]).strip().lower()
