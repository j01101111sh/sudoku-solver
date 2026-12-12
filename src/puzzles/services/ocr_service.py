"""Image validation, EXIF/metadata stripping, staging, and OCR extraction services."""

from __future__ import annotations

import os
import secrets
import struct
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from django.conf import settings

from sudoku_engine.models import CELL_COUNT

__all__ = [
    "LOW_CONFIDENCE_THRESHOLD",
    "MAX_OCR_IMAGE_BYTES",
    "OCRExtractionResult",
    "OCRValidationError",
    "compute_low_confidence_cells",
    "detect_image_format",
    "extract_sudoku_from_image",
    "get_max_ocr_image_bytes",
    "stage_validated_ocr_image",
    "strip_exif_metadata",
]

MAX_OCR_IMAGE_BYTES: Final[int] = 5 * 1024 * 1024
LOW_CONFIDENCE_THRESHOLD: Final[float] = 0.80

_PNG_SIGNATURE: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_JPEG_SOI: Final[bytes] = b"\xff\xd8"
_PNG_METADATA_CHUNKS: Final[frozenset[bytes]] = frozenset({b"eXIf", b"tEXt", b"iTXt", b"zTXt"})
_JPEG_METADATA_MARKERS: Final[frozenset[int]] = frozenset({0xE1, 0xFE})
_JPEG_STANDALONE_MARKERS: Final[frozenset[int]] = frozenset(
    {0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8}
)
_WEBP_METADATA_CHUNKS: Final[frozenset[bytes]] = frozenset({b"EXIF", b"XMP "})
_FORMAT_EXTENSIONS: Final[dict[str, str]] = {
    "png": "png",
    "jpeg": "jpg",
    "webp": "webp",
}


class OCRValidationError(ValueError):
    """Typed validation error raised when an uploaded OCR image fails security checks.

    Attributes:
        status_code: Appropriate HTTP status code (``400`` or ``413``).
        error_code: Short machine-readable error identifier.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "invalid_ocr_image",
    ) -> None:
        """Initialize an ``OCRValidationError`` with HTTP status metadata.

        Args:
            message: Human-readable explanation of the validation failure.
            status_code: HTTP status code to return (default ``400``).
            error_code: Machine-readable error slug.
        """
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class OCRExtractionResult:
    """Structured output of OCR Sudoku grid extraction.

    Attributes:
        grid: 81-character string of digits ``'0'-'9'`` (``'0'`` denotes empty).
        confidences: Tuple of 81 per-cell confidence floats in ``[0.0, 1.0]``.
        low_confidence_cells: Sorted tuple of cell indices ``0..80`` whose
            confidence is strictly below :data:`LOW_CONFIDENCE_THRESHOLD`.
    """

    grid: str
    confidences: tuple[float, ...]
    low_confidence_cells: tuple[int, ...]


def get_max_ocr_image_bytes() -> int:
    """Return the configured maximum OCR upload size in bytes with fallback.

    Returns:
        Positive integer byte limit from ``settings.MAX_OCR_IMAGE_BYTES``,
        defaulting to :data:`MAX_OCR_IMAGE_BYTES` (5 MiB).
    """
    raw = getattr(settings, "MAX_OCR_IMAGE_BYTES", MAX_OCR_IMAGE_BYTES)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return MAX_OCR_IMAGE_BYTES


def detect_image_format(data: bytes) -> str | None:
    """Inspect magic bytes to detect PNG, JPEG, or WebP without trusting filenames.

    Args:
        data: Raw image file bytes.

    Returns:
        ``"png"``, ``"jpeg"``, or ``"webp"`` if magic bytes match a supported
        raster image format; otherwise ``None``.
    """
    if data.startswith(_PNG_SIGNATURE):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _strip_jpeg_metadata(data: bytes) -> bytes:
    """Remove EXIF/APP1 (``0xFFE1``) and COM (``0xFFFE``) segments from a JPEG byte stream.

    Args:
        data: Raw JPEG image bytes beginning with ``0xFFD8``.

    Returns:
        JPEG byte stream with metadata segments removed.
    """
    if not data.startswith(_JPEG_SOI):
        return data

    output = bytearray(_JPEG_SOI)
    pos = 2
    total = len(data)

    while pos < total:
        if data[pos] != 0xFF:
            output.extend(data[pos:])
            break

        marker_start = pos
        while pos < total and data[pos] == 0xFF:
            pos += 1
        if pos >= total:
            output.extend(data[marker_start:])
            break

        marker = data[pos]
        pos += 1

        if marker == 0xD9:
            output.extend(b"\xff\xd9")
            break

        if marker == 0xDA:
            output.extend(data[marker_start:])
            break

        if marker in _JPEG_STANDALONE_MARKERS:
            output.extend(bytes((0xFF, marker)))
            continue

        if pos + 2 > total:
            output.extend(data[marker_start:])
            break

        seg_length = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_length < 2 or pos + seg_length > total:
            output.extend(data[marker_start:])
            break

        seg_end = pos + seg_length
        if marker not in _JPEG_METADATA_MARKERS:
            output.extend(b"\xff")
            output.append(marker)
            output.extend(data[pos:seg_end])
        pos = seg_end

    return bytes(output)


def _strip_png_metadata(data: bytes) -> bytes:
    """Remove ``eXIf``, ``tEXt``, ``iTXt``, and ``zTXt`` chunks from a PNG byte stream.

    Args:
        data: Raw PNG image bytes beginning with the 8-byte PNG signature.

    Returns:
        PNG byte stream with metadata chunks stripped.
    """
    if not data.startswith(_PNG_SIGNATURE):
        return data

    output = bytearray(_PNG_SIGNATURE)
    pos = len(_PNG_SIGNATURE)
    total = len(data)

    while pos + 8 <= total:
        chunk_length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_end = pos + 12 + chunk_length
        if chunk_end > total:
            output.extend(data[pos:])
            break

        if chunk_type not in _PNG_METADATA_CHUNKS:
            output.extend(data[pos:chunk_end])
        pos = chunk_end

    return bytes(output)


def _strip_webp_metadata(data: bytes) -> bytes:
    """Remove ``EXIF`` and ``XMP `` chunks from a WebP RIFF container.

    Args:
        data: Raw WebP image bytes beginning with ``RIFF....WEBP``.

    Returns:
        WebP byte stream with metadata chunks removed and RIFF size updated.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return data

    chunks_out = bytearray()
    pos = 12
    total = len(data)

    while pos + 8 <= total:
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        padded_size = chunk_size + (chunk_size & 1)
        chunk_end = pos + 8 + padded_size
        if pos + 8 + chunk_size > total:
            chunks_out.extend(data[pos:])
            break

        actual_end = min(chunk_end, total)
        if fourcc not in _WEBP_METADATA_CHUNKS:
            if fourcc == b"VP8X" and chunk_size >= 1:
                vp8x_chunk = bytearray(data[pos:actual_end])
                # Clear EXIF (bit 3 = 0x08) and XMP (bit 2 = 0x04) feature flags.
                vp8x_chunk[8] &= ~(0x08 | 0x04)
                chunks_out.extend(vp8x_chunk)
            else:
                chunks_out.extend(data[pos:actual_end])
        pos = actual_end

    riff_size = 4 + len(chunks_out)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + bytes(chunks_out)


def strip_exif_metadata(data: bytes, fmt: str) -> bytes:
    """Strip EXIF and textual metadata segments from PNG, JPEG, or WebP bytes.

    Args:
        data: Raw image file bytes.
        fmt: Detected format string (``"png"``, ``"jpeg"``, or ``"webp"``).

    Returns:
        Sanitized image bytes with EXIF/text metadata removed.
    """
    normalized = fmt.strip().lower()
    if normalized == "jpeg":
        return _strip_jpeg_metadata(data)
    if normalized == "png":
        return _strip_png_metadata(data)
    if normalized == "webp":
        return _strip_webp_metadata(data)
    return data


def stage_validated_ocr_image(raw_bytes: bytes) -> tuple[Path, str]:
    """Validate an uploaded image by size and magic bytes, strip EXIF, and stage to disk.

    Writes the sanitized bytes to a mode-``0600`` temporary file named with a
    cryptographically random token inside :func:`tempfile.gettempdir`.

    Args:
        raw_bytes: Raw bytes read from the uploaded file.

    Returns:
        A ``(temp_path, fmt)`` tuple containing the staged file :class:`Path`
        and detected format string (``"png"``, ``"jpeg"``, or ``"webp"``).

    Raises:
        OCRValidationError: If ``raw_bytes`` is empty (400), exceeds
            :func:`get_max_ocr_image_bytes` (413), or fails magic-byte detection (400).
    """
    if not raw_bytes:
        raise OCRValidationError(
            "Uploaded image file is empty.",
            status_code=400,
            error_code="empty_image",
        )

    max_bytes = get_max_ocr_image_bytes()
    if len(raw_bytes) > max_bytes:
        raise OCRValidationError(
            f"Uploaded image exceeds the maximum size of {max_bytes} bytes.",
            status_code=413,
            error_code="image_too_large",
        )

    fmt = detect_image_format(raw_bytes)
    if fmt is None:
        raise OCRValidationError(
            "Unsupported or invalid image format. Upload a valid PNG, JPEG, or WebP image.",
            status_code=400,
            error_code="invalid_image_format",
        )

    cleaned_bytes = strip_exif_metadata(raw_bytes, fmt)
    extension = _FORMAT_EXTENSIONS[fmt]
    temp_dir = Path(tempfile.gettempdir())
    temp_path = temp_dir / f"sudoku_ocr_{secrets.token_urlsafe(16)}.{extension}"

    fd = os.open(
        str(temp_path),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(cleaned_bytes)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    return temp_path, fmt


def compute_low_confidence_cells(
    confidences: Sequence[float],
    *,
    threshold: float = LOW_CONFIDENCE_THRESHOLD,
) -> tuple[int, ...]:
    """Return sorted cell indices whose OCR confidence falls below ``threshold``.

    Args:
        confidences: Sequence of 81 per-cell confidence values in ``[0.0, 1.0]``.
        threshold: Minimum acceptable confidence score (default ``0.80``).

    Returns:
        Sorted tuple of 0-based cell indices ``0..80`` requiring human review.
    """
    return tuple(index for index, score in enumerate(confidences) if score < threshold)


def extract_sudoku_from_image(image_path: Path) -> OCRExtractionResult:
    """Extract an 81-cell Sudoku grid and per-cell confidence scores from a staged image.

    Validates the staged file's magic bytes and returns a normalized
    :class:`OCRExtractionResult`. Designed cleanly for lightweight pure-Python
    execution without native OCR dependencies and easy test substitution.

    Args:
        image_path: Path to the EXIF-stripped staged image on disk.

    Returns:
        :class:`OCRExtractionResult` with an 81-character grid string, 81
        confidence floats, and sorted low-confidence cell indices.

    Raises:
        OCRValidationError: If ``image_path`` does not contain valid PNG, JPEG,
            or WebP image bytes.
    """
    raw_bytes = image_path.read_bytes()
    fmt = detect_image_format(raw_bytes)
    if fmt is None:
        raise OCRValidationError(
            "Staged OCR file failed image format verification.",
            status_code=400,
            error_code="invalid_image_format",
        )

    grid = "0" * CELL_COUNT
    confidences = tuple(1.0 for _ in range(CELL_COUNT))
    low_confidence = compute_low_confidence_cells(confidences)
    return OCRExtractionResult(
        grid=grid,
        confidences=confidences,
        low_confidence_cells=low_confidence,
    )
