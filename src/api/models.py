"""Database models for salted, PBKDF2-HMAC-SHA256-hashed public API keys."""

from __future__ import annotations

import hashlib
import secrets
from typing import Any, Final

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = [
    "APIKey",
    "DEFAULT_API_KEY_RATE_LIMIT",
    "KEY_PREFIX_LENGTH",
    "RAW_KEY_PREFIX",
]

RAW_KEY_PREFIX: Final[str] = "sk_"
KEY_PREFIX_LENGTH: Final[int] = 12
DEFAULT_API_KEY_RATE_LIMIT: Final[int] = 120
_MAX_KEY_NAME_LENGTH: Final[int] = 80
_PBKDF2_ITERATIONS: Final[int] = 100_000
_KEY_HASH_BYTES: Final[int] = 32


def _compute_key_hash(salt: str, raw_key: str) -> str:
    """Compute a salted PBKDF2-HMAC-SHA256 hex digest for a raw API key.

    Args:
        salt: Per-key random hexadecimal salt string.
        raw_key: Plaintext secret API key string.

    Returns:
        64-character lowercase hexadecimal PBKDF2-HMAC-SHA256 digest.
    """
    return hashlib.pbkdf2_hmac(
        "sha256",
        raw_key.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERATIONS,
        dklen=_KEY_HASH_BYTES,
    ).hex()


class APIKey(models.Model):
    """Hashed, revocable API key granting higher per-minute rate-limit tiers."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="api_keys",
    )
    name = models.CharField(max_length=_MAX_KEY_NAME_LENGTH)
    key_prefix = models.CharField(max_length=16, db_index=True)
    key_salt = models.CharField(max_length=32)
    key_hash = models.CharField(max_length=64, unique=True)
    rate_limit_per_min = models.PositiveIntegerField(default=DEFAULT_API_KEY_RATE_LIMIT)
    is_revoked = models.BooleanField(default=False, db_index=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Database ordering, display names, and composite index metadata."""

        ordering = ["-created_at"]
        verbose_name = "API key"
        verbose_name_plural = "API keys"
        indexes = [
            models.Index(
                fields=["user", "is_revoked"],
                name="apikey_user_revoked_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable label for this API key."""
        state = "revoked" if self.is_revoked else "active"
        return f"{self.name} ({self.key_prefix}..., {state})"

    @classmethod
    def create_for_user(
        cls,
        *,
        user: Any,
        name: str,
        rate_limit_per_min: int = DEFAULT_API_KEY_RATE_LIMIT,
    ) -> tuple[APIKey, str]:
        """Generate and persist a new salted, PBKDF2-HMAC-SHA256-hashed API key for ``user``.

        The plaintext key is returned once to the caller and is never stored in
        the database.

        Args:
            user: Authenticated user instance who owns the API key.
            name: Human-readable label identifying the key (1..80 characters).
            rate_limit_per_min: Maximum permitted API requests per minute.

        Returns:
            A ``(api_key, raw_key)`` tuple containing the persisted :class:`APIKey`
            instance and the one-time plaintext secret string.

        Raises:
            ValueError: If ``name`` is empty/too long or ``rate_limit_per_min`` is
                not a positive integer.
        """
        cleaned_name = name.strip()
        if not cleaned_name:
            msg = "API key name must be a non-empty string."
            raise ValueError(msg)
        if len(cleaned_name) > _MAX_KEY_NAME_LENGTH:
            msg = f"API key name must be at most {_MAX_KEY_NAME_LENGTH} characters."
            raise ValueError(msg)
        if (
            isinstance(rate_limit_per_min, bool)
            or not isinstance(rate_limit_per_min, int)
            or rate_limit_per_min < 1
        ):
            msg = f"rate_limit_per_min must be a positive integer, got {rate_limit_per_min!r}."
            raise ValueError(msg)

        raw_key = f"{RAW_KEY_PREFIX}{secrets.token_urlsafe(32)}"
        key_prefix = raw_key[:KEY_PREFIX_LENGTH]
        key_salt = secrets.token_hex(16)
        key_hash = _compute_key_hash(key_salt, raw_key)

        api_key = cls.objects.create(
            user=user,
            name=cleaned_name,
            key_prefix=key_prefix,
            key_salt=key_salt,
            key_hash=key_hash,
            rate_limit_per_min=rate_limit_per_min,
        )
        return api_key, raw_key

    @classmethod
    def authenticate(cls, raw_key: str) -> APIKey | None:
        """Verify ``raw_key`` against stored salted hashes and update ``last_used_at``.

        Performs prefix lookup followed by constant-time digest comparison via
        :func:`secrets.compare_digest`. Revoked keys are always rejected.

        Args:
            raw_key: Candidate plaintext API key extracted from request headers.

        Returns:
            Matching active :class:`APIKey` instance on success, or ``None`` if
            the key is malformed, unknown, or revoked.
        """
        if (
            not isinstance(raw_key, str)
            or len(raw_key) < KEY_PREFIX_LENGTH
            or not raw_key.startswith(RAW_KEY_PREFIX)
        ):
            return None

        prefix = raw_key[:KEY_PREFIX_LENGTH]
        candidates = cls.objects.select_related("user").filter(
            key_prefix=prefix,
            is_revoked=False,
        )
        for candidate in candidates:
            expected_hash = _compute_key_hash(candidate.key_salt, raw_key)
            if secrets.compare_digest(candidate.key_hash, expected_hash):
                now = timezone.now()
                cls.objects.filter(pk=candidate.pk).update(last_used_at=now)
                candidate.last_used_at = now
                return candidate
        return None

    def revoke(self) -> None:
        """Permanently mark this API key as revoked and persist the change."""
        self.is_revoked = True
        self.save(update_fields=["is_revoked"])
