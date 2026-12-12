"""PostgreSQL database models for Sudoku puzzles, solve jobs, and daily challenges."""

from __future__ import annotations

import secrets
from typing import Any, ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.models import CELL_COUNT, SudokuPuzzle
from sudoku_engine.validation import assert_valid_puzzle

__all__ = [
    "DailyChallenge",
    "OCRImportJob",
    "Puzzle",
    "SavedPuzzle",
    "SolveAttempt",
    "SolveJob",
    "generate_unique_job_token",
    "generate_unique_slug",
]

_VALID_SOLUTION_DIGITS: frozenset[str] = frozenset("123456789")


def generate_unique_slug(model_cls: type[Puzzle], *, max_attempts: int = 10) -> str:
    """Generate a cryptographically random URL-safe slug unique to ``model_cls``.

    Args:
        model_cls: ``Puzzle`` model class used to check for database collisions.
        max_attempts: Maximum number of random candidates to attempt before failing.

    Returns:
        A unique URL-safe slug string generated via :func:`secrets.token_urlsafe`.

    Raises:
        RuntimeError: If a unique slug cannot be generated within ``max_attempts``.
    """
    for _ in range(max_attempts):
        candidate = secrets.token_urlsafe(8)
        if not model_cls.objects.filter(slug=candidate).exists():
            return candidate
    msg = f"Failed to generate a unique slug after {max_attempts} attempts."
    raise RuntimeError(msg)


def generate_unique_job_token(
    model_cls: type[SolveJob] | type[OCRImportJob],
    *,
    max_attempts: int = 10,
) -> str:
    """Generate a cryptographically random job token unique to ``model_cls``.

    Args:
        model_cls: ``SolveJob`` model class used to check for database collisions.
        max_attempts: Maximum number of random candidates to attempt before failing.

    Returns:
        A unique URL-safe token string generated via :func:`secrets.token_urlsafe`.

    Raises:
        RuntimeError: If a unique token cannot be generated within ``max_attempts``.
    """
    for _ in range(max_attempts):
        candidate = secrets.token_urlsafe(16)
        if not model_cls.objects.filter(job_token=candidate).exists():
            return candidate
    msg = f"Failed to generate a unique job token after {max_attempts} attempts."
    raise RuntimeError(msg)


class Puzzle(models.Model):
    """Persisted Classic or Killer Sudoku puzzle with cached solver artifacts."""

    class Variant(models.TextChoices):
        """Supported Sudoku rule variants."""

        CLASSIC = "classic", "Classic"
        KILLER = "killer", "Killer"

    class SolutionStatus(models.TextChoices):
        """Cached solver status for a persisted puzzle."""

        PENDING = "pending", "Pending"
        SOLVED_UNIQUE = "solved_unique", "Solved (Unique)"
        SOLVED_MULTIPLE = "solved_multiple", "Solved (Multiple)"
        UNSOLVABLE = "unsolvable", "Unsolvable"
        TIMEOUT = "timeout", "Timeout"

    class DifficultyTier(models.TextChoices):
        """Human-meaningful difficulty tier assigned after grading."""

        EASY = "easy", "Easy"
        MEDIUM = "medium", "Medium"
        HARD = "hard", "Hard"
        EXPERT = "expert", "Expert"
        DIABOLICAL = "diabolical", "Diabolical"

    slug = models.SlugField(max_length=32, unique=True, blank=True)
    variant = models.CharField(
        max_length=16,
        choices=Variant.choices,
        default=Variant.CLASSIC,
    )
    canonical_hash = models.CharField(max_length=64, db_index=True, blank=True)
    givens = models.CharField(max_length=81, default="0" * 81)
    cages_json = models.JSONField(default=list, blank=True)
    modifiers_json = models.JSONField(default=list, blank=True)
    require_full_cage_coverage = models.BooleanField(default=True)
    solution = models.CharField(max_length=81, null=True, blank=True)
    second_solution = models.CharField(max_length=81, null=True, blank=True)
    solution_status = models.CharField(
        max_length=24,
        choices=SolutionStatus.choices,
        default=SolutionStatus.PENDING,
    )
    difficulty_tier = models.CharField(
        max_length=16,
        choices=DifficultyTier.choices,
        null=True,
        blank=True,
    )
    difficulty_score = models.PositiveIntegerField(null=True, blank=True)
    steps_json = models.JSONField(default=list, blank=True)
    is_pool_puzzle = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="puzzles",
    )

    class Meta:
        """Database ordering and composite index metadata for ``Puzzle``."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["variant", "difficulty_tier", "is_pool_puzzle"],
                name="puzzle_pool_lookup_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this puzzle."""
        identifier = self.slug or "unsaved"
        return f"{self.variant}:{identifier}"

    def to_domain_puzzle(self) -> SudokuPuzzle:
        """Reconstruct an immutable ``SudokuPuzzle`` domain object from model fields.

        Returns:
            Domain :class:`sudoku_engine.models.SudokuPuzzle` instance.

        Raises:
            PuzzleValidationError: If stored ``variant``, ``givens``, ``cages_json``,
                or ``modifiers_json`` cannot be parsed into a valid domain representation.
        """
        payload: dict[str, object] = {
            "variant": self.variant,
            "grid": self.givens,
            "cages": self.cages_json if self.cages_json is not None else [],
            "modifiers": list(self.modifiers_json) if self.modifiers_json is not None else [],
            "require_full_cage_coverage": self.require_full_cage_coverage,
        }
        return SudokuPuzzle.from_dict(payload)

    def clean(self) -> None:
        """Validate domain puzzle invariants, solution strings, and canonical hash.

        Raises:
            ValidationError: If the puzzle fails domain validation or if either
                ``solution`` or ``second_solution`` is malformed.
        """
        super().clean()

        try:
            domain_puzzle = self.to_domain_puzzle()
            assert_valid_puzzle(domain_puzzle)
        except PuzzleValidationError as exc:
            raise ValidationError(list(exc.errors)) from exc

        field_errors: dict[str, list[str]] = {}
        for field_name in ("solution", "second_solution"):
            value = getattr(self, field_name)
            if value and (
                len(value) != CELL_COUNT or any(ch not in _VALID_SOLUTION_DIGITS for ch in value)
            ):
                field_errors[field_name] = [
                    f"Must be exactly {CELL_COUNT} digits using only characters '1'-'9'."
                ]

        if field_errors:
            raise ValidationError(field_errors)

        if not self.canonical_hash:
            self.canonical_hash = domain_puzzle.canonical_hash()

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Populate ``slug`` and ``canonical_hash`` if blank before persisting.

        Args:
            *args: Positional arguments forwarded to ``models.Model.save``.
            **kwargs: Keyword arguments forwarded to ``models.Model.save``.
        """
        if not self.slug:
            self.slug = generate_unique_slug(type(self))
        if not self.canonical_hash:
            self.canonical_hash = self.to_domain_puzzle().canonical_hash()
        super().save(*args, **kwargs)

    @classmethod
    def from_domain_puzzle(
        cls,
        puzzle: SudokuPuzzle,
        *,
        created_by: Any = None,
        is_pool_puzzle: bool = False,
    ) -> Puzzle:
        """Build an unsaved ``Puzzle`` model instance from a domain ``SudokuPuzzle``.

        Args:
            puzzle: Immutable domain puzzle to serialize.
            created_by: Optional user instance who created the puzzle.
            is_pool_puzzle: Whether the puzzle belongs to the curated generator pool.

        Returns:
            An unsaved :class:`Puzzle` instance with serialized cages, modifiers,
            and canonical hash.
        """
        return cls(
            variant=puzzle.variant.value,
            canonical_hash=puzzle.canonical_hash(),
            givens=puzzle.to_string(),
            cages_json=[cage.to_dict() for cage in puzzle.cages],
            modifiers_json=sorted(modifier.value for modifier in puzzle.modifiers),
            require_full_cage_coverage=puzzle.require_full_cage_coverage,
            created_by=created_by,
            is_pool_puzzle=is_pool_puzzle,
        )


class SolveJob(models.Model):
    """Background solver task record tracking execution status and timing."""

    class Mode(models.TextChoices):
        """Solver execution modes supported by background tasks."""

        SOLVE = "solve", "Solve"
        STEPS = "steps", "Steps"
        UNIQUENESS = "uniqueness", "Uniqueness"

    class Status(models.TextChoices):
        """Lifecycle states for a background solve job."""

        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        TIMEOUT = "timeout", "Timeout"

    TERMINAL_STATUSES: ClassVar[frozenset[str]] = frozenset(
        {Status.SUCCEEDED, Status.FAILED, Status.TIMEOUT}
    )

    job_token = models.CharField(max_length=64, unique=True, blank=True)
    puzzle = models.ForeignKey(
        Puzzle,
        on_delete=models.CASCADE,
        related_name="solve_jobs",
    )
    task_id = models.CharField(max_length=128, blank=True, default="", db_index=True)
    mode = models.CharField(
        max_length=16,
        choices=Mode.choices,
        default=Mode.SOLVE,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True, default="")
    duration_ms = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Database ordering and index metadata for ``SolveJob``."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["puzzle", "status"],
                name="solvejob_puzzle_status_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this solve job."""
        token = self.job_token or "unsaved"
        return f"{self.mode}:{token} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        """Return ``True`` when the job has reached a terminal lifecycle status."""
        return self.status in self.TERMINAL_STATUSES

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Populate ``job_token`` if blank before persisting.

        Args:
            *args: Positional arguments forwarded to ``models.Model.save``.
            **kwargs: Keyword arguments forwarded to ``models.Model.save``.
        """
        if not self.job_token:
            self.job_token = generate_unique_job_token(type(self))
        super().save(*args, **kwargs)


class DailyChallenge(models.Model):
    """Scheduled daily Sudoku puzzle publication, unique per date and variant."""

    challenge_date = models.DateField(db_index=True)
    variant = models.CharField(
        max_length=16,
        choices=Puzzle.Variant.choices,
        default=Puzzle.Variant.CLASSIC,
    )
    puzzle = models.ForeignKey(
        Puzzle,
        on_delete=models.PROTECT,
        related_name="daily_challenges",
    )
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Database ordering and uniqueness constraint metadata for ``DailyChallenge``."""

        ordering = ["-challenge_date", "variant"]
        constraints = [
            models.UniqueConstraint(
                fields=["challenge_date", "variant"],
                name="unique_daily_challenge_per_variant",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this daily challenge."""
        return f"{self.challenge_date} ({self.variant})"


class SolveAttempt(models.Model):
    """Completed play session record for a puzzle or daily challenge."""

    puzzle = models.ForeignKey(
        Puzzle,
        on_delete=models.CASCADE,
        related_name="solve_attempts",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="solve_attempts",
    )
    daily_challenge = models.ForeignKey(
        DailyChallenge,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attempts",
    )
    session_token = models.CharField(max_length=64, blank=True, default="", db_index=True)
    elapsed_seconds = models.PositiveIntegerField(default=0)
    hints_used = models.PositiveSmallIntegerField(default=0)
    mistakes_count = models.PositiveSmallIntegerField(default=0)
    completed_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        """Database ordering and composite index metadata for ``SolveAttempt``."""

        ordering = ["-completed_at"]
        indexes = [
            models.Index(
                fields=["user", "completed_at"],
                name="solveattempt_user_done_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this solve attempt."""
        return f"attempt:{self.puzzle_id} ({self.elapsed_seconds}s)"


class SavedPuzzle(models.Model):
    """User-bookmarked puzzle entry in their personal saved library."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_puzzles",
    )
    puzzle = models.ForeignKey(
        Puzzle,
        on_delete=models.CASCADE,
        related_name="saved_by",
    )
    title = models.CharField(max_length=120, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Database ordering and uniqueness constraint metadata for ``SavedPuzzle``."""

        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "puzzle"],
                name="unique_saved_puzzle_per_user",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this saved puzzle."""
        if self.title:
            return self.title
        return f"saved:{self.user_id}:{self.puzzle_id}"


class OCRImportJob(models.Model):
    """Background OCR photo/screenshot extraction job with confidence metadata."""

    class Status(models.TextChoices):
        """Lifecycle states for an asynchronous OCR import job."""

        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    TERMINAL_STATUSES: ClassVar[frozenset[str]] = frozenset({Status.SUCCEEDED, Status.FAILED})

    job_token = models.CharField(max_length=64, unique=True, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    extracted_grid = models.CharField(max_length=81, blank=True, default="")
    confidences_json = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    duration_ms = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Database ordering and composite index metadata for ``OCRImportJob``."""

        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "created_at"],
                name="ocrjob_status_created_idx",
            ),
        ]

    def __str__(self) -> str:
        """Return a concise human-readable representation of this OCR import job."""
        token = self.job_token or "unsaved"
        return f"ocr:{token} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        """Return ``True`` when the OCR job has reached a terminal lifecycle status."""
        return self.status in self.TERMINAL_STATUSES

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Populate ``job_token`` if blank before persisting.

        Args:
            *args: Positional arguments forwarded to ``models.Model.save``.
            **kwargs: Keyword arguments forwarded to ``models.Model.save``.
        """
        if not self.job_token:
            self.job_token = generate_unique_job_token(type(self))
        super().save(*args, **kwargs)
