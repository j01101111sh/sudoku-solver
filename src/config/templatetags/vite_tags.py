"""CSP-compliant Django template tags for Vite development and production assets."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

logger = logging.getLogger(__name__)
register = template.Library()


def _get_manifest_path() -> Path:
    """Resolve the configured filesystem path to Vite's build manifest.

    Returns:
        Path pointing to ``.vite/manifest.json``.
    """
    configured = getattr(settings, "VITE_MANIFEST_PATH", None)
    if configured is not None:
        return Path(configured)
    return Path(settings.BASE_DIR) / "static_build" / ".vite" / "manifest.json"


def _read_manifest_file(manifest_path: Path) -> dict[str, dict[str, Any]]:
    """Read and validate a Vite JSON manifest from disk.

    Args:
        manifest_path: Filesystem path to the manifest JSON file.

    Returns:
        Parsed manifest mapping entry names to chunk metadata dictionaries.

    Raises:
        FileNotFoundError: If ``manifest_path`` does not exist.
        ValueError: If the manifest contains invalid JSON or a non-dict root.
    """
    raw_text = manifest_path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON in Vite manifest at {manifest_path}."
        raise ValueError(msg) from exc

    if not isinstance(data, dict):
        msg = f"Vite manifest at {manifest_path} must be a JSON object."
        raise ValueError(msg)

    return data


@lru_cache(maxsize=4)
def _load_manifest_cached(manifest_path_str: str) -> dict[str, dict[str, Any]]:
    """Load and cache the Vite manifest for production requests.

    Args:
        manifest_path_str: String path to ``manifest.json`` used as cache key.

    Returns:
        Parsed Vite manifest dictionary.
    """
    return _read_manifest_file(Path(manifest_path_str))


def clear_manifest_cache() -> None:
    """Clear the cached production Vite manifest dictionary."""
    _load_manifest_cached.cache_clear()


def load_vite_manifest(manifest_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load the Vite build manifest, caching reads when ``settings.DEBUG`` is False.

    Args:
        manifest_path: Optional override path for the Vite manifest file.

    Returns:
        Parsed Vite manifest dictionary.
    """
    target_path = manifest_path if manifest_path is not None else _get_manifest_path()
    if settings.DEBUG:
        return _read_manifest_file(target_path)
    return _load_manifest_cached(str(target_path))


def _collect_css_files(
    manifest: Mapping[str, Mapping[str, Any]],
    entry: str,
    *,
    visited: set[str] | None = None,
) -> list[str]:
    """Collect CSS asset paths for an entry chunk and its imported chunks.

    Args:
        manifest: Parsed Vite build manifest mapping.
        entry: Entry key to inspect inside the manifest.
        visited: Internal set of already-visited keys to prevent cycles.

    Returns:
        Deduplicated list of relative CSS asset paths in load order.
    """
    seen = visited if visited is not None else set()
    if entry in seen:
        return []
    seen.add(entry)

    chunk = manifest.get(entry)
    if not isinstance(chunk, Mapping):
        return []

    css_files: list[str] = []
    for imported_key in chunk.get("imports", []):
        if isinstance(imported_key, str):
            for imported_css in _collect_css_files(manifest, imported_key, visited=seen):
                if imported_css not in css_files:
                    css_files.append(imported_css)

    for css_path in chunk.get("css", []):
        if isinstance(css_path, str) and css_path not in css_files:
            css_files.append(css_path)

    return css_files


def _build_script_tag(src: str, nonce: str) -> SafeString:
    """Build an escaped ES module ``<script>`` tag with optional CSP nonce.

    Args:
        src: Script asset URL.
        nonce: Per-request CSP nonce value, or empty string if unavailable.

    Returns:
        Safe HTML string for the ``<script>`` element.
    """
    if nonce:
        return format_html('<script type="module" src="{}" nonce="{}"></script>', src, nonce)
    return format_html('<script type="module" src="{}"></script>', src)


def _build_stylesheet_tag(href: str, nonce: str) -> SafeString:
    """Build an escaped ``<link rel="stylesheet">`` tag with optional CSP nonce.

    Args:
        href: Stylesheet asset URL.
        nonce: Per-request CSP nonce value, or empty string if unavailable.

    Returns:
        Safe HTML string for the stylesheet ``<link>`` element.
    """
    if nonce:
        return format_html('<link rel="stylesheet" href="{}" nonce="{}">', href, nonce)
    return format_html('<link rel="stylesheet" href="{}">', href)


@register.simple_tag(takes_context=True)
def vite_asset(context: Mapping[str, Any], entry: str) -> SafeString:
    """Render Vite CSS and ES module script tags for a frontend entry point.

    In ``VITE_DEV_MODE``, emits ``<script type="module">`` tags pointing at the
    local Vite dev server (``/@vite/client`` and the requested entry). In
    production mode, resolves hashed CSS and JS assets from Vite's
    ``.vite/manifest.json`` through Django's staticfiles storage. Always attaches
    the request's ``csp_nonce`` when available so Django 6.0's strict CSP passes
    with zero inline scripts.

    Args:
        context: Active Django template context containing optional ``csp_nonce``.
        entry: Vite entry point path (for example, ``"src/main.ts"``).

    Returns:
        Safe HTML string containing stylesheet and script tags, or an empty
        ``SafeString`` if the manifest or entry cannot be resolved.
    """
    raw_nonce = context.get("csp_nonce")
    nonce = str(raw_nonce) if raw_nonce is not None else ""

    if bool(getattr(settings, "VITE_DEV_MODE", False)):
        dev_server_url = str(
            getattr(settings, "VITE_DEV_SERVER_URL", "http://localhost:5173")
        ).rstrip("/")
        normalized_entry = entry.lstrip("/")
        tags = [
            _build_script_tag(f"{dev_server_url}/@vite/client", nonce),
            _build_script_tag(f"{dev_server_url}/{normalized_entry}", nonce),
        ]
        return format_html_join("\n", "{}", ((tag,) for tag in tags))

    try:
        manifest = load_vite_manifest()
    except (FileNotFoundError, ValueError) as exc:
        logger.warning(
            "Unable to load Vite manifest; skipping frontend assets",
            extra={"event": "vite_manifest_unavailable", "entry": entry, "error": str(exc)},
        )
        return SafeString("")

    chunk = manifest.get(entry)
    if not isinstance(chunk, Mapping):
        logger.warning(
            "Vite entry not found in manifest",
            extra={"event": "vite_entry_missing", "entry": entry},
        )
        return SafeString("")

    tags = [
        _build_stylesheet_tag(static(css_file), nonce)
        for css_file in _collect_css_files(manifest, entry)
    ]

    js_file = chunk.get("file")
    if isinstance(js_file, str) and js_file:
        tags.append(_build_script_tag(static(js_file), nonce))

    if not tags:
        return SafeString("")
    return format_html_join("\n", "{}", ((tag,) for tag in tags))
