"""Integration and unit tests for async OCR photo import and Puzzle variant modifiers."""

from __future__ import annotations

import json
import re
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings

from puzzles.models import OCRImportJob, Puzzle
from puzzles.services.ocr_service import (
    OCRExtractionResult,
    OCRValidationError,
    detect_image_format,
    stage_validated_ocr_image,
    strip_exif_metadata,
)
from puzzles.tasks import process_ocr_import_task
from puzzles.views import _serialize_puzzle_for_workspace
from sudoku_engine.models import SudokuPuzzle, VariantModifier
from tests.sudoku_engine.fixtures import CLASSIC_EASY

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b", re.IGNORECASE)
_INLINE_STYLE_ATTR_RE = re.compile(r"\sstyle\s*=", re.IGNORECASE)
_INLINE_EVENT_ATTR_RE = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
_OCR_JSON_SCRIPT_RE = re.compile(
    r'<script\b[^>]*id="ocr-payload-data"[^>]*type="application/json"[^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


@pytest.fixture(autouse=True)
def clear_cache_between_tests() -> Iterator[None]:
    """Clear Django's configured cache before and after every test."""
    cache.clear()
    yield
    cache.clear()


def _assert_csp_safe(html: str) -> None:
    """Assert that rendered HTML contains zero executable inline scripts, styles, or handlers.

    Args:
        html: Rendered HTML document or partial fragment.
    """
    for match in _SCRIPT_TAG_RE.finditer(html):
        attrs = match.group(1)
        is_external = "src=" in attrs
        is_json_data = 'type="application/json"' in attrs or "type='application/json'" in attrs
        assert is_external or is_json_data, f"Unsafe inline <script> tag found: <script{attrs}>"

    assert _STYLE_TAG_RE.search(html) is None
    assert _INLINE_STYLE_ATTR_RE.search(html) is None
    assert _INLINE_EVENT_ATTR_RE.search(html) is None


def _make_png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """Build a valid PNG chunk with big-endian length, type, payload, and CRC32.

    Args:
        chunk_type: 4-byte ASCII chunk type (for example ``b"IHDR"`` or ``b"eXIf"``).
        data: Raw chunk payload bytes.

    Returns:
        Complete serialized PNG chunk bytes.
    """
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _make_sample_png(*, include_metadata: bool = False) -> bytes:
    """Construct a minimal valid 1x1 PNG image with optional EXIF/text metadata chunks.

    Args:
        include_metadata: When ``True``, embed ``eXIf``, ``tEXt``, ``iTXt``, and
            ``zTXt`` chunks containing sensitive camera metadata.

    Returns:
        Valid PNG byte string.
    """
    ihdr = _make_png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = _make_png_chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff"))
    iend = _make_png_chunk(b"IEND", b"")
    chunks = [ihdr]
    if include_metadata:
        chunks.append(_make_png_chunk(b"eXIf", b"GPS_SECRET_EXIF_DATA"))
        chunks.append(_make_png_chunk(b"tEXt", b"Camera\x00SecretPhone"))
        chunks.append(_make_png_chunk(b"iTXt", b"Comment\x00\x00\x00\x00\x00SecretNote"))
        chunks.append(_make_png_chunk(b"zTXt", b"Author\x00\x00" + zlib.compress(b"SecretUser")))
    chunks.extend([idat, iend])
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def _make_sample_jpeg(*, include_exif: bool = False) -> bytes:
    """Construct a minimal valid JPEG stream with optional APP1 EXIF and COM segments.

    Args:
        include_exif: When ``True``, inject APP1 (``0xFFE1``) and COM (``0xFFFE``)
            segments containing camera/GPS metadata.

    Returns:
        Valid JPEG byte string.
    """
    app0_payload = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app0 = b"\xff\xe0" + struct.pack(">H", len(app0_payload) + 2) + app0_payload
    parts = [b"\xff\xd8", app0]
    if include_exif:
        exif_payload = b"Exif\x00\x00GPS_LAT_LON_SECRET"
        parts.append(b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload)
        com_payload = b"SECRET_CAMERA_COMMENT"
        parts.append(b"\xff\xfe" + struct.pack(">H", len(com_payload) + 2) + com_payload)
    # Minimal SOS + EOI payload.
    parts.append(b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9")
    return b"".join(parts)


def _make_sample_webp(*, include_exif: bool = False) -> bytes:
    """Construct a minimal valid WebP RIFF container with optional EXIF metadata chunk.

    Args:
        include_exif: When ``True``, include a ``VP8X`` chunk with the EXIF flag
            set and an ``EXIF`` chunk carrying sensitive GPS bytes.

    Returns:
        Valid WebP byte string.
    """
    vp8_payload = b"\x00\x00\x00\x00"
    vp8_chunk = b"VP8 " + struct.pack("<I", len(vp8_payload)) + vp8_payload
    chunks = bytearray()
    if include_exif:
        vp8x_payload = bytes([0x08]) + b"\x00" * 9
        chunks.extend(b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload)
        chunks.extend(vp8_chunk)
        exif_payload = b"WEBP_GPS_EXIF_SECRET"
        chunks.extend(b"EXIF" + struct.pack("<I", len(exif_payload)) + exif_payload)
    else:
        chunks.extend(vp8_chunk)
    riff_size = 4 + len(chunks)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + bytes(chunks)


# ---------------------------------------------------------------------------
# Magic-byte detection & EXIF metadata stripping
# ---------------------------------------------------------------------------


def test_detect_image_format_and_rejects_spoofed_bytes() -> None:
    """Verify detect_image_format inspects magic bytes and rejects non-image payloads."""
    assert detect_image_format(_make_sample_png()) == "png"
    assert detect_image_format(_make_sample_jpeg()) == "jpeg"
    assert detect_image_format(_make_sample_webp()) == "webp"
    assert detect_image_format(b"<html><body>not a png</body></html>") is None
    assert detect_image_format(b"plain text sudoku") is None


def test_strip_exif_metadata_removes_metadata_from_jpeg_png_and_webp() -> None:
    """Verify strip_exif_metadata purges EXIF/COM/text chunks from JPEG, PNG, and WebP."""
    jpeg_dirty = _make_sample_jpeg(include_exif=True)
    assert b"GPS_LAT_LON_SECRET" in jpeg_dirty
    assert b"SECRET_CAMERA_COMMENT" in jpeg_dirty
    jpeg_clean = strip_exif_metadata(jpeg_dirty, "jpeg")
    assert detect_image_format(jpeg_clean) == "jpeg"
    assert b"GPS_LAT_LON_SECRET" not in jpeg_clean
    assert b"SECRET_CAMERA_COMMENT" not in jpeg_clean
    assert b"JFIF" in jpeg_clean

    png_dirty = _make_sample_png(include_metadata=True)
    assert b"GPS_SECRET_EXIF_DATA" in png_dirty
    assert b"SecretPhone" in png_dirty
    png_clean = strip_exif_metadata(png_dirty, "png")
    assert detect_image_format(png_clean) == "png"
    assert b"GPS_SECRET_EXIF_DATA" not in png_clean
    assert b"SecretPhone" not in png_clean
    assert b"SecretNote" not in png_clean
    assert b"IHDR" in png_clean
    assert b"IEND" in png_clean

    webp_dirty = _make_sample_webp(include_exif=True)
    assert b"WEBP_GPS_EXIF_SECRET" in webp_dirty
    webp_clean = strip_exif_metadata(webp_dirty, "webp")
    assert detect_image_format(webp_clean) == "webp"
    assert b"WEBP_GPS_EXIF_SECRET" not in webp_clean
    # Verify RIFF length header matches remaining body and VP8X EXIF bit is cleared.
    riff_size = struct.unpack("<I", webp_clean[4:8])[0]
    assert riff_size == len(webp_clean) - 8
    vp8x_offset = webp_clean.find(b"VP8X")
    assert vp8x_offset != -1
    assert (webp_clean[vp8x_offset + 8] & 0x08) == 0


def test_stage_validated_ocr_image_enforces_size_and_magic_bytes() -> None:
    """Verify stage_validated_ocr_image rejects spoofed bytes (400) and >5 MiB files (413)."""
    with pytest.raises(OCRValidationError) as spoof_exc:
        stage_validated_ocr_image(b"<html>fake png</html>")
    assert spoof_exc.value.status_code == 400

    with (
        override_settings(MAX_OCR_IMAGE_BYTES=64),
        pytest.raises(OCRValidationError) as size_exc,
    ):
        stage_validated_ocr_image(_make_sample_png() + b"\x00" * 128)
    assert size_exc.value.status_code == 413

    staged_path, fmt = stage_validated_ocr_image(_make_sample_jpeg(include_exif=True))
    try:
        assert fmt == "jpeg"
        assert staged_path.is_file()
        assert b"GPS_LAT_LON_SECRET" not in staged_path.read_bytes()
    finally:
        staged_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# OCR upload & polling views (/import/ocr/ and /import/ocr/<token>/status/)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_ocr_upload_rejects_spoofed_png_with_html_returns_400(client: Client) -> None:
    """Verify POST /import/ocr/ rejects a .png upload containing HTML with HTTP 400."""
    spoofed = SimpleUploadedFile(
        "sudoku.png",
        b"<!DOCTYPE html><script>alert(1)</script>",
        content_type="image/png",
    )
    response = client.post("/import/ocr/", data={"image": spoofed})
    assert response.status_code == 400
    assert OCRImportJob.objects.count() == 0


@pytest.mark.django_db
def test_ocr_upload_error_detail_does_not_expose_exception_text(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify OCR validation errors return a fixed message, not the exception text."""

    def _raise_validation_error(_raw: bytes) -> tuple[Path, str]:
        """Raise an OCRValidationError carrying sensitive internal text."""
        raise OCRValidationError(
            "secret internal path /tmp/sudoku_ocr_abc.png",
            error_code="unexpected_code",
        )

    monkeypatch.setattr("puzzles.views.stage_validated_ocr_image", _raise_validation_error)
    upload = SimpleUploadedFile("sudoku.png", _make_sample_png(), content_type="image/png")
    response = client.post("/import/ocr/", data={"image": upload})

    assert response.status_code == 400
    body = response.json()
    assert body == {
        "error": "unexpected_code",
        "detail": "The uploaded image could not be processed.",
    }
    assert "secret" not in response.content.decode()


@pytest.mark.django_db
def test_ocr_upload_invalid_format_returns_fixed_detail(client: Client) -> None:
    """Verify an invalid image format returns the documented user-facing message."""
    spoofed = SimpleUploadedFile("sudoku.png", b"not an image", content_type="image/png")
    response = client.post("/import/ocr/", data={"image": spoofed})

    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_image_format",
        "detail": "Unsupported or invalid image format. Upload a valid PNG, JPEG, or WebP image.",
    }


@pytest.mark.django_db
@override_settings(MAX_OCR_IMAGE_BYTES=128)
def test_ocr_upload_rejects_oversized_image_returns_413(client: Client) -> None:
    """Verify POST /import/ocr/ rejects images exceeding MAX_OCR_IMAGE_BYTES with HTTP 413."""
    oversized = SimpleUploadedFile(
        "huge.png",
        _make_sample_png() + b"\x00" * 256,
        content_type="image/png",
    )
    response = client.post("/import/ocr/", data={"image": oversized})
    assert response.status_code == 413
    assert OCRImportJob.objects.count() == 0


@pytest.mark.django_db
def test_ocr_upload_enqueues_job_and_status_polling_renders_partials(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify POST /import/ocr/ returns 202 #ocr_pending and polling transitions to #ocr_result."""
    enqueued: list[tuple[int, str]] = []

    def _capture_enqueue(_task_obj: Any, job_id: int, temp_path: str) -> None:
        enqueued.append((job_id, temp_path))

    monkeypatch.setattr("puzzles.views.enqueue_on_commit", _capture_enqueue)

    upload = SimpleUploadedFile("board.png", _make_sample_png(include_metadata=True), "image/png")
    response = client.post("/import/ocr/", data={"image": upload})

    assert response.status_code == 202
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)
    assert "data-ocr-pending" in html
    assert "data-ocr-poll-url" in html
    assert "data-ocr-job-token" in html
    assert len(enqueued) == 1

    job_id, staged_path_str = enqueued[0]
    staged_path = Path(staged_path_str)
    assert staged_path.is_file()
    assert b"GPS_SECRET_EXIF_DATA" not in staged_path.read_bytes()

    job = OCRImportJob.objects.get(pk=job_id)
    pending_resp = client.get(f"/import/ocr/{job.job_token}/status/")
    assert pending_resp.status_code == 200
    pending_html = pending_resp.content.decode("utf-8")
    _assert_csp_safe(pending_html)
    assert "data-ocr-pending" in pending_html

    # Simulate background completion with two low-confidence cells (indices 0 and 10).
    confidences = [0.95] * 81
    confidences[0] = 0.45
    confidences[10] = 0.72
    sample_grid = CLASSIC_EASY.to_string()
    monkeypatch.setattr(
        "puzzles.tasks.extract_sudoku_from_image",
        lambda _p: OCRExtractionResult(
            grid=sample_grid,
            confidences=tuple(confidences),
            low_confidence_cells=(0, 10),
        ),
    )

    task_result = process_ocr_import_task.func(job.pk, staged_path_str)
    assert task_result["status"] == OCRImportJob.Status.SUCCEEDED
    assert not staged_path.exists()

    done_resp = client.get(f"/import/ocr/{job.job_token}/status/")
    assert done_resp.status_code == 200
    done_html = done_resp.content.decode("utf-8")
    _assert_csp_safe(done_html)
    assert "data-ocr-result" in done_html
    match = _OCR_JSON_SCRIPT_RE.search(done_html)
    assert match is not None
    payload = json.loads(match.group(1))
    assert payload["status"] == "succeeded"
    assert payload["grid"] == sample_grid
    assert len(payload["confidences"]) == 81
    assert payload["low_confidence_cells"] == [0, 10]


@pytest.mark.django_db
def test_ocr_status_unknown_token_returns_404(client: Client) -> None:
    """Verify GET /import/ocr/<unknown>/status/ returns HTTP 404."""
    response = client.get("/import/ocr/unknown-ocr-token-123/status/")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Background task cleanup & idempotency
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_process_ocr_import_task_purges_temp_file_on_crash_and_is_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify process_ocr_import_task purges temp files on crash and skips terminal jobs."""
    staged = tmp_path / "ocr_crash_test.png"
    staged.write_bytes(_make_sample_png())
    job = OCRImportJob.objects.create()

    def _boom(_path: Path) -> OCRExtractionResult:
        msg = "simulated OCR decoder crash"
        raise RuntimeError(msg)

    monkeypatch.setattr("puzzles.tasks.extract_sudoku_from_image", _boom)

    outcome = process_ocr_import_task.func(job.pk, str(staged))
    assert outcome["status"] == OCRImportJob.Status.FAILED
    assert not staged.exists()

    job.refresh_from_db()
    assert job.status == OCRImportJob.Status.FAILED
    assert "simulated OCR decoder crash" in job.error_message
    assert job.is_terminal is True

    # Re-running on an already-terminal job is an idempotent no-op and still purges temp file.
    staged_retry = tmp_path / "ocr_retry_test.png"
    staged_retry.write_bytes(_make_sample_png())
    retry_outcome = process_ocr_import_task.func(job.pk, str(staged_retry))
    assert retry_outcome["skipped"] is True
    assert not staged_retry.exists()


# ---------------------------------------------------------------------------
# Puzzle.modifiers_json persistence, canonical hashes, and workspace CSP
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_puzzle_modifiers_json_persistence_and_distinct_canonical_hashes() -> None:
    """Verify Puzzle.modifiers_json roundtrips via domain objects with distinct canonical hashes."""
    base_domain = SudokuPuzzle(
        grid=CLASSIC_EASY.grid,
        modifiers=frozenset(),
    )
    diag_domain = SudokuPuzzle(
        grid=CLASSIC_EASY.grid,
        modifiers=frozenset({VariantModifier.DIAGONAL}),
    )
    combo_domain = SudokuPuzzle(
        grid=CLASSIC_EASY.grid,
        modifiers=frozenset({VariantModifier.ANTI_KNIGHT, VariantModifier.ANTI_KING}),
    )

    base_model = Puzzle.from_domain_puzzle(base_domain)
    base_model.save()
    diag_model = Puzzle.from_domain_puzzle(diag_domain)
    diag_model.save()
    combo_model = Puzzle.from_domain_puzzle(combo_domain)
    combo_model.save()

    assert (
        len({base_model.canonical_hash, diag_model.canonical_hash, combo_model.canonical_hash}) == 3
    )
    assert base_model.modifiers_json == []
    assert diag_model.modifiers_json == ["diagonal"]
    assert combo_model.modifiers_json == ["anti_king", "anti_knight"]

    reloaded = Puzzle.objects.get(pk=combo_model.pk)
    assert reloaded.to_domain_puzzle().modifiers == frozenset(
        {VariantModifier.ANTI_KNIGHT, VariantModifier.ANTI_KING}
    )

    serialized = _serialize_puzzle_for_workspace(reloaded)
    assert serialized["modifiers"] == ["anti_king", "anti_knight"]


@pytest.mark.django_db
def test_workspace_renders_modifiers_ocr_controls_api_docs_link_and_strict_csp(
    client: Client,
) -> None:
    """Verify GET /solver/ includes modifier toggles, OCR upload form, API Docs link, and CSP."""
    response = client.get("/solver/")
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    _assert_csp_safe(html)

    assert 'data-ocr-upload-url="/import/ocr/"' in html
    assert 'data-modifier-toggle="diagonal"' in html
    assert 'data-modifier-toggle="anti_knight"' in html
    assert 'data-modifier-toggle="anti_king"' in html
    assert "data-ocr-upload-form" in html
    assert "data-ocr-file-input" in html
    assert "data-ocr-upload-btn" in html
    assert 'id="ocr-result-panel"' in html
    assert 'href="/api/v1/docs/"' in html
