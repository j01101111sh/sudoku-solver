"""Django admin registration for public API keys."""

from __future__ import annotations

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from api.models import APIKey

__all__ = ["APIKeyAdmin"]


@admin.register(APIKey)
class APIKeyAdmin(admin.ModelAdmin):
    """Admin interface configuration for ``api.APIKey``."""

    list_display = (
        "name",
        "user",
        "key_prefix",
        "rate_limit_per_min",
        "is_revoked",
        "last_used_at",
        "created_at",
    )
    list_filter = ("is_revoked", "created_at")
    search_fields = ("name", "key_prefix", "user__username", "user__email")
    readonly_fields = (
        "key_prefix",
        "key_salt",
        "key_hash",
        "last_used_at",
        "created_at",
    )
    actions = ("revoke_selected_keys",)

    @admin.action(description="Revoke selected API keys")
    def revoke_selected_keys(
        self,
        request: HttpRequest,
        queryset: QuerySet[APIKey],
    ) -> None:
        """Mark all selected API keys as revoked in bulk.

        Args:
            request: Incoming Django admin HTTP request.
            queryset: QuerySet of selected :class:`api.models.APIKey` records.
        """
        updated_count = queryset.update(is_revoked=True)
        self.message_user(
            request,
            f"Revoked {updated_count} API key(s).",
        )
