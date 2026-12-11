"""Standalone pure-Python CLI for Classic and Killer Sudoku solving and tooling.

Exposes the ``sudoku-solve`` command-line interface with ``solve``,
``validate``, ``hint``, ``combinations``, and ``generate`` subcommands.
All structured output is written to ``sys.stdout`` and diagnostic / error
messages are written to ``sys.stderr`` or emitted via :mod:`logging`.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from sudoku_engine.combinations import get_cage_combinations
from sudoku_engine.exceptions import (
    NonUniquePuzzleError,
    PuzzleValidationError,
    SolverTimeoutError,
    SudokuEngineError,
    UnsolvablePuzzleError,
)
from sudoku_engine.generator import (
    generate_classic_puzzle,
    generate_killer_puzzle,
)
from sudoku_engine.grading import grade_puzzle
from sudoku_engine.logical_solver import get_next_hint, solve_logically
from sudoku_engine.models import (
    BOARD_SIZE,
    BOX_SIZE,
    CELL_COUNT,
    DifficultyReport,
    DifficultyTier,
    PuzzleVariant,
    SolverTelemetry,
    SolveStatus,
    SolveStep,
    SudokuPuzzle,
)
from sudoku_engine.solver import solve_puzzle
from sudoku_engine.validation import assert_valid_puzzle, validate_puzzle

__all__ = [
    "EXIT_ERROR",
    "EXIT_SUCCESS",
    "EXIT_USAGE_OR_TIMEOUT",
    "build_parser",
    "format_grid_ascii",
    "format_grid_string",
    "format_killer_cages_ascii",
    "main",
]

logger = logging.getLogger(__name__)

EXIT_SUCCESS: Final[int] = 0
EXIT_ERROR: Final[int] = 1
EXIT_USAGE_OR_TIMEOUT: Final[int] = 2

_DEFAULT_SOLVE_TIMEOUT: Final[float] = 5.0
_DEFAULT_CLASSIC_GEN_TIMEOUT: Final[float] = 10.0
_DEFAULT_KILLER_GEN_TIMEOUT: Final[float] = 15.0
_DEFAULT_MAX_SOLUTIONS: Final[int] = 2


class _CliUsageError(Exception):
    """Internal error indicating invalid CLI arguments or usage (exit code 2)."""


class _CliFileError(Exception):
    """Internal error indicating file I/O or JSON decoding failure (exit code 1)."""


# ---------------------------------------------------------------------------
# Output & logging helpers (strictly stdout/stderr, zero print() calls)
# ---------------------------------------------------------------------------


def _write_stdout(text: str) -> None:
    """Write ``text`` to ``sys.stdout``, ensuring a trailing newline."""
    if not text.endswith("\n"):
        text = f"{text}\n"
    sys.stdout.write(text)


def _write_stderr(text: str) -> None:
    """Write ``text`` to ``sys.stderr``, ensuring a trailing newline."""
    if not text.endswith("\n"):
        text = f"{text}\n"
    sys.stderr.write(text)


def _write_json(payload: Mapping[str, object]) -> None:
    """Serialize ``payload`` as indented JSON to ``sys.stdout``."""
    _write_stdout(json.dumps(payload, indent=2))


def _configure_verbose_logging(
    verbose: bool,
) -> tuple[logging.Logger, int, logging.Handler | None]:
    """Attach a stderr diagnostic handler to ``sudoku_engine`` when ``verbose`` is enabled.

    Args:
        verbose: Whether ``--verbose`` / ``-v`` was requested.

    Returns:
        Tuple of ``(engine_logger, previous_level, attached_handler)`` so the
        caller can restore logger state cleanly after command execution.
    """
    engine_logger = logging.getLogger("sudoku_engine")
    previous_level = engine_logger.level
    if not verbose:
        return engine_logger, previous_level, None

    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    engine_logger.addHandler(handler)
    engine_logger.setLevel(logging.DEBUG)
    return engine_logger, previous_level, handler


# ---------------------------------------------------------------------------
# Formatting & serialization helpers
# ---------------------------------------------------------------------------


def format_grid_string(grid: Sequence[int]) -> str:
    """Format an 81-int Sudoku grid as an 81-character digit string.

    Args:
        grid: Row-major sequence of 81 integers in ``0..9``.

    Returns:
        81-character string using ``'0'`` for empty cells.
    """
    return "".join(str(value) for value in grid)


def format_grid_ascii(grid: Sequence[int]) -> str:
    """Render a 9x9 Sudoku grid with crisp ASCII 3x3 box borders.

    Empty cells (``0``) are rendered as ``'.'`` for readability.

    Args:
        grid: Row-major sequence of 81 integers in ``0..9``.

    Returns:
        Multi-line ASCII grid representation without a trailing newline.
    """
    border = "+-------+-------+-------+"
    lines: list[str] = [border]
    for row in range(BOARD_SIZE):
        row_cells = [
            "." if grid[row * BOARD_SIZE + col] == 0 else str(grid[row * BOARD_SIZE + col])
            for col in range(BOARD_SIZE)
        ]
        groups = [
            " ".join(row_cells[box_col * BOX_SIZE : (box_col + 1) * BOX_SIZE])
            for box_col in range(BOX_SIZE)
        ]
        lines.append(f"| {' | '.join(groups)} |")
        if (row + 1) % BOX_SIZE == 0:
            lines.append(border)
    return "\n".join(lines)


def format_killer_cages_ascii(puzzle: SudokuPuzzle) -> str:
    """Render a Killer Sudoku cage layout map and target-sum legend.

    Args:
        puzzle: Killer :class:`SudokuPuzzle` containing cage definitions.

    Returns:
        Multi-line string with a 9x9 labeled cage layout grid and per-cage
        sum legend, or an empty string if ``puzzle`` has no cages.
    """
    if puzzle.variant is not PuzzleVariant.KILLER or not puzzle.cages:
        return ""

    labels: list[str] = [".."] * CELL_COUNT
    legend_lines: list[str] = [f"Cages ({len(puzzle.cages)}):"]
    for idx, cage in enumerate(puzzle.cages, start=1):
        tag = f"{idx:02d}"
        sorted_cells = sorted(cage.cells)
        for coord in sorted_cells:
            labels[coord.index] = tag
        coords_text = ", ".join(coord.label for coord in sorted_cells)
        legend_lines.append(f"  {tag} (sum={cage.target_sum}): {coords_text}")

    border = "+----------+----------+----------+"
    grid_lines: list[str] = ["Cage Layout:", border]
    for row in range(BOARD_SIZE):
        row_tags = [labels[row * BOARD_SIZE + col] for col in range(BOARD_SIZE)]
        groups = [
            " ".join(row_tags[box_col * BOX_SIZE : (box_col + 1) * BOX_SIZE])
            for box_col in range(BOX_SIZE)
        ]
        grid_lines.append(f"| {' | '.join(groups)} |")
        if (row + 1) % BOX_SIZE == 0:
            grid_lines.append(border)

    return "\n".join([*grid_lines, *legend_lines])


def _serialize_telemetry(telemetry: SolverTelemetry) -> dict[str, object]:
    """Convert ``SolverTelemetry`` to a JSON-serializable dictionary."""
    return {
        "elapsed_ms": round(telemetry.elapsed_ms, 3),
        "nodes_explored": telemetry.nodes_explored,
        "backtracks": telemetry.backtracks,
        "propagation_steps": telemetry.propagation_steps,
    }


def _serialize_step(step: SolveStep) -> dict[str, object]:
    """Convert a ``SolveStep`` into a JSON-serializable dictionary."""
    return {
        "technique": step.technique.value,
        "difficulty_weight": step.difficulty_weight,
        "placements": [
            {
                "row": placement.coord.row,
                "col": placement.coord.col,
                "cell": placement.coord.label,
                "digit": placement.digit,
            }
            for placement in step.placements
        ],
        "eliminations": [
            {
                "row": elim.coord.row,
                "col": elim.coord.col,
                "cell": elim.coord.label,
                "digits": list(elim.digits),
            }
            for elim in step.eliminations
        ],
        "highlight_cells": [coord.label for coord in step.highlight_cells],
        "highlight_cages": list(step.highlight_cages),
        "explanation": step.explanation,
    }


def _format_step_text(step: SolveStep) -> str:
    """Format a single ``SolveStep`` into a multi-line human-readable block."""
    if step.placements:
        placements_str = ", ".join(
            f"{placement.coord.label} = {placement.digit}" for placement in step.placements
        )
    else:
        placements_str = "none"

    if step.eliminations:
        eliminations_str = "; ".join(
            f"{elim.coord.label} - {{{', '.join(str(d) for d in elim.digits)}}}"
            for elim in step.eliminations
        )
    else:
        eliminations_str = "none"

    return "\n".join(
        [
            f"Technique: {step.technique.value} (weight {step.difficulty_weight})",
            f"Placements: {placements_str}",
            f"Eliminations: {eliminations_str}",
            f"Explanation: {step.explanation}",
        ]
    )


def _format_steps_list_text(steps: Sequence[SolveStep]) -> str:
    """Format a full logical solve trace as a numbered multi-line summary."""
    lines = [f"Steps ({len(steps)}):"]
    for idx, step in enumerate(steps, start=1):
        lines.append(f"  {idx}. [{step.technique.value}] {step.explanation}")
    return "\n".join(lines)


def _serialize_grade(report: DifficultyReport) -> dict[str, object]:
    """Convert a ``DifficultyReport`` into a JSON-serializable dictionary."""
    return {
        "tier": report.tier.value,
        "score": report.score,
        "required_backtracking": report.required_backtracking,
        "elapsed_ms": round(report.elapsed_ms, 3),
        "technique_counts": {tech.value: count for tech, count in report.technique_counts.items()},
    }


def _format_grade_text(report: DifficultyReport) -> str:
    """Format a ``DifficultyReport`` into a concise human-readable summary."""
    lines = [
        f"Difficulty: {report.tier.value} (score={report.score}, "
        f"backtracking={'yes' if report.required_backtracking else 'no'})"
    ]
    if report.technique_counts:
        breakdown = ", ".join(
            f"{tech.value}={count}" for tech, count in report.technique_counts.items()
        )
        lines.append(f"Techniques: {breakdown}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Input loading & argument validation helpers
# ---------------------------------------------------------------------------


def _validate_timeout(timeout: float) -> float:
    """Validate that a CLI ``--timeout`` value is a finite non-negative float."""
    if math.isnan(timeout) or math.isinf(timeout) or timeout < 0.0:
        msg = f"--timeout must be a non-negative finite number, got {timeout!r}."
        raise _CliUsageError(msg)
    return timeout


def _validate_max_solutions(max_solutions: int) -> int:
    """Validate that ``--max-solutions`` is a positive integer."""
    if max_solutions < 1:
        msg = f"--max-solutions must be an integer >= 1, got {max_solutions!r}."
        raise _CliUsageError(msg)
    return max_solutions


def _parse_csv_digits(raw: str | None, *, flag_name: str) -> tuple[int, ...]:
    """Parse a comma-separated list of Sudoku digits (``1..9``) from a CLI option.

    Args:
        raw: Optional comma-separated string such as ``"1,2"`` or ``"9"``.
        flag_name: CLI flag name included in diagnostic error messages.

    Returns:
        Sorted tuple of unique integers in ``1..9``.

    Raises:
        _CliUsageError: If any token is empty, non-integer, or outside ``1..9``.
    """
    if raw is None or raw.strip() == "":
        return ()

    digits: set[int] = set()
    for token in raw.split(","):
        cleaned = token.strip()
        if not cleaned:
            msg = f"Empty digit entry in {flag_name} ({raw!r}); expected digits in 1..9."
            raise _CliUsageError(msg)
        try:
            digit = int(cleaned)
        except ValueError as exc:
            msg = f"Invalid digit {cleaned!r} for {flag_name}; expected integers in 1..9."
            raise _CliUsageError(msg) from exc
        if not (1 <= digit <= BOARD_SIZE):
            msg = f"Digit {digit} for {flag_name} is out of range 1..{BOARD_SIZE}."
            raise _CliUsageError(msg)
        digits.add(digit)
    return tuple(sorted(digits))


def _parse_json_puzzle_text(raw: str, *, force_killer: bool) -> SudokuPuzzle:
    """Parse a JSON text payload into a ``SudokuPuzzle``.

    Args:
        raw: Raw UTF-8 JSON document string.
        force_killer: When ``True`` (``--killer``), default omitted ``variant``
            to ``"killer"`` and reject explicit non-killer variants.

    Returns:
        Parsed :class:`SudokuPuzzle` instance.

    Raises:
        _CliFileError: If ``raw`` is not valid JSON.
        PuzzleValidationError: If the JSON structure or puzzle fields are invalid.
    """
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON payload: {exc.msg} (line {exc.lineno}, column {exc.colno})."
        raise _CliFileError(msg) from exc

    if not isinstance(parsed, dict):
        raise PuzzleValidationError(
            f"Puzzle JSON root must be an object, got {type(parsed).__name__}."
        )

    payload: dict[str, object] = dict(parsed)
    raw_variant = payload.get("variant")
    if force_killer:
        if raw_variant is None:
            payload["variant"] = PuzzleVariant.KILLER.value
        elif raw_variant != PuzzleVariant.KILLER.value:
            raise PuzzleValidationError(
                f"Expected variant 'killer' for --killer input, got {raw_variant!r}."
            )
    elif raw_variant is None and "cages" in payload and payload["cages"]:
        payload["variant"] = PuzzleVariant.KILLER.value

    return SudokuPuzzle.from_dict(payload)


def _read_text_file(path_str: str) -> str:
    """Read UTF-8 text from ``path_str``, translating I/O failures to ``_CliFileError``."""
    path = Path(path_str)
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        msg = f"Failed to read puzzle file '{path_str}': {exc}"
        raise _CliFileError(msg) from exc


def _load_puzzle_input(
    puzzle_arg: str | None,
    killer_path: str | None,
    file_path: str | None,
) -> SudokuPuzzle:
    """Load a Classic or Killer ``SudokuPuzzle`` from positional, stdin, or file input.

    Args:
        puzzle_arg: Optional positional 81-char grid string or ``"-"`` for stdin.
        killer_path: Optional path to a Killer Sudoku JSON file.
        file_path: Optional path to a JSON or 81-char text puzzle file.

    Returns:
        Parsed (not yet fully validated) :class:`SudokuPuzzle`.

    Raises:
        _CliUsageError: If zero or more than one input source is specified.
        _CliFileError: If file reading or JSON decoding fails.
        PuzzleValidationError: If puzzle string or JSON schema parsing fails.
    """
    sources = sum(source is not None for source in (puzzle_arg, killer_path, file_path))
    if sources == 0:
        raise _CliUsageError(
            "Provide a puzzle string (or '-' for stdin), --killer <path.json>, or --file <path>."
        )
    if sources > 1:
        raise _CliUsageError(
            "Specify only one puzzle input source: positional puzzle, --killer, or --file."
        )

    if puzzle_arg is not None:
        if puzzle_arg == "-":
            raw_stdin = sys.stdin.read()
            stripped = raw_stdin.strip()
            if not stripped:
                raise PuzzleValidationError("Standard input did not contain a puzzle.")
            if stripped.startswith(("{", "[")):
                return _parse_json_puzzle_text(raw_stdin, force_killer=False)
            return SudokuPuzzle.from_string(raw_stdin)
        return SudokuPuzzle.from_string(puzzle_arg)

    if killer_path is not None:
        raw_killer = _read_text_file(killer_path)
        return _parse_json_puzzle_text(raw_killer, force_killer=True)

    if file_path is None:
        raise _CliUsageError(
            "Provide a puzzle string (or '-' for stdin), --killer <path.json>, or --file <path>."
        )
    raw_file = _read_text_file(file_path)
    stripped_file = raw_file.strip()
    if Path(file_path).suffix.lower() == ".json" or stripped_file.startswith(("{", "[")):
        return _parse_json_puzzle_text(raw_file, force_killer=False)
    return SudokuPuzzle.from_string(raw_file)


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def _cmd_solve(args: argparse.Namespace) -> int:
    """Execute the ``solve`` subcommand."""
    output_format: str = str(args.format)
    timeout = _validate_timeout(float(args.timeout))
    max_solutions = _validate_max_solutions(int(args.max_solutions))
    include_steps = bool(args.steps)
    include_grade = bool(args.grade)

    try:
        puzzle = _load_puzzle_input(args.puzzle, args.killer, args.file)
        assert_valid_puzzle(puzzle)
    except _CliFileError as exc:
        if output_format == "json":
            _write_json({"status": "error", "error": str(exc)})
        else:
            _write_stderr(f"Error: {exc}")
        return EXIT_ERROR
    except PuzzleValidationError as exc:
        if output_format == "json":
            _write_json({"status": "invalid", "errors": list(exc.errors)})
        else:
            _write_stderr(f"Invalid puzzle: {exc}")
        return EXIT_ERROR

    logger.debug(
        "Solving %s puzzle (timeout=%.3fs, max_solutions=%d, steps=%s, grade=%s)",
        puzzle.variant.value,
        timeout,
        max_solutions,
        include_steps,
        include_grade,
    )

    start_time = time.perf_counter()
    deadline = start_time + timeout
    result = solve_puzzle(
        puzzle,
        max_solutions=max_solutions,
        timeout_seconds=timeout,
    )

    if result.status is SolveStatus.TIMEOUT:
        error_msg = f"Solver exceeded timeout of {timeout:.3f}s."
        if output_format == "json":
            _write_json(
                {
                    "status": result.status.value,
                    "variant": puzzle.variant.value,
                    "is_unique": False,
                    "solution_count": result.solution_count,
                    "solution": (
                        format_grid_string(result.solution) if result.solution is not None else None
                    ),
                    "solutions": [format_grid_string(sol) for sol in result.solutions],
                    "telemetry": _serialize_telemetry(result.telemetry),
                    "error": error_msg,
                }
            )
        else:
            _write_stderr(f"Error: {error_msg}")
        return EXIT_USAGE_OR_TIMEOUT

    if result.status is SolveStatus.UNSOLVABLE:
        if output_format == "json":
            _write_json(
                {
                    "status": result.status.value,
                    "variant": puzzle.variant.value,
                    "is_unique": False,
                    "solution_count": 0,
                    "solution": None,
                    "solutions": [],
                    "telemetry": _serialize_telemetry(result.telemetry),
                    "error": "Puzzle has no valid solution.",
                }
            )
        else:
            _write_stderr("Puzzle is unsolvable (no valid solution found).")
        return EXIT_ERROR

    if result.status is SolveStatus.SOLVED_MULTIPLE:
        msg = f"Puzzle has multiple solutions (found at least {result.solution_count})."
        if output_format == "json":
            _write_json(
                {
                    "status": result.status.value,
                    "variant": puzzle.variant.value,
                    "is_unique": False,
                    "solution_count": result.solution_count,
                    "solution": (
                        format_grid_string(result.solution) if result.solution is not None else None
                    ),
                    "solutions": [format_grid_string(sol) for sol in result.solutions],
                    "telemetry": _serialize_telemetry(result.telemetry),
                    "error": msg,
                }
            )
        else:
            _write_stderr(msg)
        return EXIT_ERROR

    # Unique solution discovered (or single solution when --max-solutions=1).
    solution = result.solution
    if solution is None:
        _write_stderr("Error: Solver reported a unique solution without a grid.")
        return EXIT_ERROR

    steps_trace: tuple[SolveStep, ...] | None = None
    if include_steps:
        remaining = max(0.0, deadline - time.perf_counter())
        logical_result = solve_logically(
            puzzle,
            allow_fallback=True,
            timeout_seconds=remaining,
        )
        if not logical_result.solved:
            error_msg = f"Logical step trace exceeded timeout of {timeout:.3f}s."
            if output_format == "json":
                _write_json({"status": SolveStatus.TIMEOUT.value, "error": error_msg})
            else:
                _write_stderr(f"Error: {error_msg}")
            return EXIT_USAGE_OR_TIMEOUT
        steps_trace = logical_result.steps

    grade_report: DifficultyReport | None = None
    if include_grade:
        remaining = max(0.0, deadline - time.perf_counter())
        try:
            grade_report = grade_puzzle(puzzle, timeout_seconds=remaining)
        except SolverTimeoutError as exc:
            if output_format == "json":
                _write_json({"status": SolveStatus.TIMEOUT.value, "error": str(exc)})
            else:
                _write_stderr(f"Error: {exc}")
            return EXIT_USAGE_OR_TIMEOUT
        except (NonUniquePuzzleError, UnsolvablePuzzleError) as exc:
            if output_format == "json":
                _write_json({"status": "error", "error": str(exc)})
            else:
                _write_stderr(f"Error: {exc}")
            return EXIT_ERROR

    solution_str = format_grid_string(solution)
    if output_format == "json":
        payload: dict[str, object] = {
            "status": result.status.value,
            "variant": puzzle.variant.value,
            "is_unique": result.is_unique,
            "solution_count": result.solution_count,
            "solution": solution_str,
            "solutions": [format_grid_string(sol) for sol in result.solutions],
            "telemetry": _serialize_telemetry(result.telemetry),
        }
        if grade_report is not None:
            payload["grade"] = _serialize_grade(grade_report)
        if steps_trace is not None:
            payload["steps"] = [_serialize_step(step) for step in steps_trace]
        _write_json(payload)
        return EXIT_SUCCESS

    if output_format == "string":
        sections = [solution_str]
        if grade_report is not None:
            sections.append(_format_grade_text(grade_report))
        if steps_trace is not None:
            sections.append(_format_steps_list_text(steps_trace))
        _write_stdout("\n".join(sections))
        return EXIT_SUCCESS

    # Default: crisp ASCII 9x9 grid (+ Killer cages when applicable).
    ascii_sections = [format_grid_ascii(solution)]
    if puzzle.variant is PuzzleVariant.KILLER and puzzle.cages:
        ascii_sections.append(format_killer_cages_ascii(puzzle))
    if grade_report is not None:
        ascii_sections.append(_format_grade_text(grade_report))
    if steps_trace is not None:
        ascii_sections.append(_format_steps_list_text(steps_trace))
    _write_stdout("\n\n".join(ascii_sections))
    return EXIT_SUCCESS


def _cmd_validate(args: argparse.Namespace) -> int:
    """Execute the ``validate`` subcommand."""
    output_format: str = str(args.format)
    try:
        puzzle = _load_puzzle_input(args.puzzle, args.killer, args.file)
    except _CliFileError as exc:
        if output_format == "json":
            _write_json({"valid": False, "errors": [str(exc)]})
        else:
            _write_stderr(f"Error: {exc}")
        return EXIT_ERROR
    except PuzzleValidationError as exc:
        errors = list(exc.errors)
        if output_format == "json":
            _write_json({"valid": False, "errors": errors})
        else:
            lines = ["invalid", *(f"- {err}" for err in errors)]
            _write_stdout("\n".join(lines))
        return EXIT_ERROR

    validation_errors = validate_puzzle(puzzle)
    if validation_errors:
        if output_format == "json":
            _write_json({"valid": False, "errors": list(validation_errors)})
        else:
            lines = ["invalid", *(f"- {err}" for err in validation_errors)]
            _write_stdout("\n".join(lines))
        return EXIT_ERROR

    canonical_hash = puzzle.canonical_hash()
    logger.debug(
        "Validated %s puzzle successfully (canonical_hash=%s)",
        puzzle.variant.value,
        canonical_hash,
    )
    if output_format == "json":
        _write_json(
            {
                "valid": True,
                "variant": puzzle.variant.value,
                "canonical_hash": canonical_hash,
            }
        )
    else:
        _write_stdout("valid")
    return EXIT_SUCCESS


def _cmd_hint(args: argparse.Namespace) -> int:
    """Execute the ``hint`` subcommand."""
    output_format: str = str(args.format)
    timeout = _validate_timeout(float(args.timeout))
    allow_fallback = not bool(args.no_fallback)

    try:
        puzzle = _load_puzzle_input(args.puzzle, args.killer, args.file)
        assert_valid_puzzle(puzzle)
    except _CliFileError as exc:
        if output_format == "json":
            _write_json({"status": "error", "hint": None, "error": str(exc)})
        else:
            _write_stderr(f"Error: {exc}")
        return EXIT_ERROR
    except PuzzleValidationError as exc:
        if output_format == "json":
            _write_json({"status": "invalid", "hint": None, "errors": list(exc.errors)})
        else:
            _write_stderr(f"Invalid puzzle: {exc}")
        return EXIT_ERROR

    if all(value != 0 for value in puzzle.grid):
        if output_format == "json":
            _write_json({"status": "already_solved", "hint": None})
        else:
            _write_stdout("Puzzle is already solved.")
        return EXIT_SUCCESS

    if timeout == 0.0:
        timeout_msg = "Hint search exceeded timeout of 0.000s."
        if output_format == "json":
            _write_json({"status": "timeout", "hint": None, "error": timeout_msg})
        else:
            _write_stderr(f"Error: {timeout_msg}")
        return EXIT_USAGE_OR_TIMEOUT

    logger.debug(
        "Computing next hint for %s puzzle (allow_fallback=%s, timeout=%.3fs)",
        puzzle.variant.value,
        allow_fallback,
        timeout,
    )
    start_time = time.perf_counter()
    step = get_next_hint(
        puzzle,
        allow_fallback=allow_fallback,
        timeout_seconds=timeout,
    )

    if step is not None:
        if output_format == "json":
            _write_json({"status": "hint", "hint": _serialize_step(step)})
        else:
            _write_stdout(_format_step_text(step))
        return EXIT_SUCCESS

    if not allow_fallback:
        no_hint_msg = "No logical hint available without fallback search."
        if output_format == "json":
            _write_json({"status": "no_hint", "hint": None, "error": no_hint_msg})
        else:
            _write_stderr(no_hint_msg)
        return EXIT_ERROR

    remaining = timeout - (time.perf_counter() - start_time)
    if remaining <= 0.0:
        timeout_msg = f"Hint search exceeded timeout of {timeout:.3f}s."
        if output_format == "json":
            _write_json({"status": "timeout", "hint": None, "error": timeout_msg})
        else:
            _write_stderr(f"Error: {timeout_msg}")
        return EXIT_USAGE_OR_TIMEOUT

    probe = solve_puzzle(puzzle, max_solutions=1, timeout_seconds=remaining)
    if probe.status is SolveStatus.TIMEOUT:
        timeout_msg = f"Hint search exceeded timeout of {timeout:.3f}s."
        if output_format == "json":
            _write_json({"status": "timeout", "hint": None, "error": timeout_msg})
        else:
            _write_stderr(f"Error: {timeout_msg}")
        return EXIT_USAGE_OR_TIMEOUT

    unsolvable_msg = "Puzzle is unsolvable; no valid hint exists."
    if output_format == "json":
        _write_json({"status": "unsolvable", "hint": None, "error": unsolvable_msg})
    else:
        _write_stderr(f"Error: {unsolvable_msg}")
    return EXIT_ERROR


def _cmd_combinations(args: argparse.Namespace) -> int:
    """Execute the ``combinations`` subcommand."""
    output_format: str = str(args.format)
    target_sum = int(args.target_sum)
    size = int(args.size)
    include_digits = _parse_csv_digits(args.include, flag_name="--include")
    exclude_digits = _parse_csv_digits(args.exclude, flag_name="--exclude")

    try:
        combos = get_cage_combinations(
            size,
            target_sum,
            include=include_digits,
            exclude=exclude_digits,
        )
    except ValueError as exc:
        raise _CliUsageError(str(exc)) from exc

    logger.debug(
        "Computed %d cage combinations for sum=%d size=%d include=%s exclude=%s",
        len(combos),
        target_sum,
        size,
        include_digits,
        exclude_digits,
    )

    if output_format == "json":
        _write_json(
            {
                "sum": target_sum,
                "size": size,
                "include": list(include_digits),
                "exclude": list(exclude_digits),
                "count": len(combos),
                "combinations": [list(combo) for combo in combos],
            }
        )
        return EXIT_SUCCESS

    if not combos:
        _write_stdout("No valid combinations found.")
        return EXIT_SUCCESS

    lines = [", ".join(str(digit) for digit in combo) for combo in combos]
    _write_stdout("\n".join(lines))
    return EXIT_SUCCESS


def _cmd_generate(args: argparse.Namespace) -> int:
    """Execute the ``generate`` subcommand."""
    variant = PuzzleVariant(str(args.variant))
    difficulty = DifficultyTier(str(args.difficulty))
    symmetric = not bool(args.no_symmetry)
    seed: int | None = int(args.seed) if args.seed is not None else None
    output_format: str = str(args.format)
    include_solution = bool(args.include_solution)

    default_timeout = (
        _DEFAULT_CLASSIC_GEN_TIMEOUT
        if variant is PuzzleVariant.CLASSIC
        else _DEFAULT_KILLER_GEN_TIMEOUT
    )
    timeout = _validate_timeout(default_timeout if args.timeout is None else float(args.timeout))

    if timeout == 0.0:
        timeout_msg = "Puzzle generation exceeded timeout of 0.000s."
        if output_format == "json":
            _write_json({"status": "timeout", "error": timeout_msg})
        else:
            _write_stderr(f"Error: {timeout_msg}")
        return EXIT_USAGE_OR_TIMEOUT

    logger.debug(
        "Generating %s puzzle (difficulty=%s, symmetric=%s, seed=%r, timeout=%.3fs)",
        variant.value,
        difficulty.value,
        symmetric,
        seed,
        timeout,
    )

    try:
        if variant is PuzzleVariant.CLASSIC:
            generated = generate_classic_puzzle(
                difficulty=difficulty,
                symmetric=symmetric,
                seed=seed,
                timeout_seconds=timeout,
            )
        else:
            if not symmetric:
                logger.debug("--no-symmetry applies only to classic puzzles; ignoring for killer.")
            generated = generate_killer_puzzle(
                difficulty=difficulty,
                seed=seed,
                timeout_seconds=timeout,
            )
    except SolverTimeoutError as exc:
        if output_format == "json":
            _write_json({"status": "timeout", "error": str(exc)})
        else:
            _write_stderr(f"Error: {exc}")
        return EXIT_USAGE_OR_TIMEOUT
    except ValueError as exc:
        raise _CliUsageError(str(exc)) from exc
    except SudokuEngineError as exc:
        if output_format == "json":
            _write_json({"status": "error", "error": str(exc)})
        else:
            _write_stderr(f"Error: {exc}")
        return EXIT_ERROR

    puzzle = generated.puzzle
    solution = generated.solution
    report = generated.report

    if output_format == "json":
        payload: dict[str, object] = {
            **puzzle.to_dict(),
            "canonical_hash": puzzle.canonical_hash(),
            "difficulty": _serialize_grade(report),
        }
        if include_solution:
            payload["solution"] = format_grid_string(solution)
        _write_json(payload)
        return EXIT_SUCCESS

    if output_format == "string":
        lines = [puzzle.to_string()]
        if include_solution:
            lines.append(f"Solution: {format_grid_string(solution)}")
        _write_stdout("\n".join(lines))
        return EXIT_SUCCESS

    # Default: crisp ASCII grid (+ Killer cages when applicable + difficulty summary).
    sections = [format_grid_ascii(puzzle.grid)]
    if puzzle.variant is PuzzleVariant.KILLER and puzzle.cages:
        sections.append(format_killer_cages_ascii(puzzle))
    sections.append(_format_grade_text(report))
    if include_solution:
        sections.append(f"Solution:\n{format_grid_ascii(solution)}")
    _write_stdout("\n\n".join(sections))
    return EXIT_SUCCESS


# ---------------------------------------------------------------------------
# Parser construction & entrypoint
# ---------------------------------------------------------------------------


def _add_puzzle_input_arguments(subparser: argparse.ArgumentParser) -> None:
    """Register shared positional, ``--killer``, and ``--file`` input options."""
    subparser.add_argument(
        "puzzle",
        nargs="?",
        default=None,
        help="81-character Classic grid string ('0' or '.' for empties), or '-' to read stdin.",
    )
    subparser.add_argument(
        "--killer",
        metavar="PATH",
        default=None,
        help="Path to a Killer Sudoku JSON puzzle file.",
    )
    subparser.add_argument(
        "--file",
        metavar="PATH",
        default=None,
        help="Path to a puzzle file (auto-detects JSON or 81-character text).",
    )


def _add_subcommand_verbose_flag(subparser: argparse.ArgumentParser) -> None:
    """Add ``-v`` / ``--verbose`` to a subparser without clobbering the global flag."""
    subparser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable verbose diagnostic logging to stderr.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Construct and return the top-level ``sudoku-solve`` argument parser.

    Returns:
        Configured :class:`argparse.ArgumentParser` with all subcommands.
    """
    parser = argparse.ArgumentParser(
        prog="sudoku-solve",
        description="Pure-Python Classic and Killer Sudoku solver, grader, and generator CLI.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=False,
        help="Enable verbose diagnostic logging to stderr.",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        title="subcommands",
        required=True,
    )

    # 1. solve
    solve_parser = subparsers.add_parser(
        "solve",
        help="Solve a Classic or Killer Sudoku puzzle.",
    )
    _add_puzzle_input_arguments(solve_parser)
    solve_parser.add_argument(
        "--format",
        choices=("ascii", "string", "json"),
        default="ascii",
        help="Output format (default: ascii).",
    )
    solve_parser.add_argument(
        "--steps",
        action="store_true",
        help="Include a human-style logical step-by-step solve trace.",
    )
    solve_parser.add_argument(
        "--grade",
        action="store_true",
        help="Include deterministic difficulty tier and numeric score.",
    )
    solve_parser.add_argument(
        "--timeout",
        type=float,
        default=_DEFAULT_SOLVE_TIMEOUT,
        help=f"Wall-clock timeout budget in seconds (default: {_DEFAULT_SOLVE_TIMEOUT}).",
    )
    solve_parser.add_argument(
        "--max-solutions",
        type=int,
        default=_DEFAULT_MAX_SOLUTIONS,
        help=(
            "Maximum solutions to enumerate for uniqueness check "
            f"(default: {_DEFAULT_MAX_SOLUTIONS})."
        ),
    )
    _add_subcommand_verbose_flag(solve_parser)

    # 2. validate
    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate structural and arithmetic invariants of a puzzle.",
    )
    _add_puzzle_input_arguments(validate_parser)
    validate_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    _add_subcommand_verbose_flag(validate_parser)

    # 3. hint
    hint_parser = subparsers.add_parser(
        "hint",
        help="Compute the next single human-style logical deduction hint.",
    )
    _add_puzzle_input_arguments(hint_parser)
    hint_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    hint_parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="Disable exact-search fallback when pure logical techniques stall.",
    )
    hint_parser.add_argument(
        "--timeout",
        type=float,
        default=_DEFAULT_SOLVE_TIMEOUT,
        help=f"Wall-clock timeout budget in seconds (default: {_DEFAULT_SOLVE_TIMEOUT}).",
    )
    _add_subcommand_verbose_flag(hint_parser)

    # 4. combinations
    combos_parser = subparsers.add_parser(
        "combinations",
        help="List valid Killer Sudoku cage digit combinations for a target sum and size.",
    )
    combos_parser.add_argument(
        "--sum",
        dest="target_sum",
        type=int,
        required=True,
        help="Target cage sum (1..45).",
    )
    combos_parser.add_argument(
        "--size",
        type=int,
        required=True,
        help="Number of cells in the cage (1..9).",
    )
    combos_parser.add_argument(
        "--include",
        default=None,
        help="Comma-separated digits (1..9) that must appear in every combination.",
    )
    combos_parser.add_argument(
        "--exclude",
        default=None,
        help="Comma-separated digits (1..9) excluded from every combination.",
    )
    combos_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    _add_subcommand_verbose_flag(combos_parser)

    # 5. generate
    gen_parser = subparsers.add_parser(
        "generate",
        help="Generate a uniquely solvable Classic or Killer Sudoku puzzle.",
    )
    gen_parser.add_argument(
        "--variant",
        choices=("classic", "killer"),
        default="classic",
        help="Puzzle rule variant to generate (default: classic).",
    )
    gen_parser.add_argument(
        "--difficulty",
        choices=("easy", "medium", "hard", "expert"),
        default="medium",
        help="Target difficulty tier (default: medium).",
    )
    gen_parser.add_argument(
        "--no-symmetry",
        action="store_true",
        help="Disable 180-degree rotational clue symmetry for Classic generation.",
    )
    gen_parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional integer seed for deterministic reproducible generation.",
    )
    gen_parser.add_argument(
        "--format",
        choices=("ascii", "string", "json"),
        default="ascii",
        help="Output format (default: ascii).",
    )
    gen_parser.add_argument(
        "--include-solution",
        action="store_true",
        help="Include the solved grid alongside the generated puzzle.",
    )
    gen_parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=(
            "Wall-clock timeout budget in seconds "
            f"(default: {_DEFAULT_CLASSIC_GEN_TIMEOUT}s classic / "
            f"{_DEFAULT_KILLER_GEN_TIMEOUT}s killer)."
        ),
    )
    _add_subcommand_verbose_flag(gen_parser)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``sudoku-solve`` CLI and return a POSIX process exit code.

    Exit codes:
        - ``0``: Success (valid, uniquely solved, hint found, or generated).
        - ``1``: Puzzle invalid, unsolvable, non-unique, no hint, or file error.
        - ``2``: Timeout or CLI argument/usage error.

    Args:
        argv: Optional sequence of CLI arguments (defaults to ``sys.argv[1:]``).

    Returns:
        Integer process exit code in ``{0, 1, 2}``.
    """
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        if exc.code is None:
            return EXIT_SUCCESS
        if isinstance(exc.code, int):
            return exc.code
        return EXIT_USAGE_OR_TIMEOUT

    verbose = bool(getattr(args, "verbose", False))
    engine_logger, previous_level, handler = _configure_verbose_logging(verbose)
    try:
        command = str(args.command)
        if command == "solve":
            return _cmd_solve(args)
        if command == "validate":
            return _cmd_validate(args)
        if command == "hint":
            return _cmd_hint(args)
        if command == "combinations":
            return _cmd_combinations(args)
        if command == "generate":
            return _cmd_generate(args)
        raise _CliUsageError(f"Unsupported command: {command!r}.")
    except _CliUsageError as exc:
        _write_stderr(f"Usage error: {exc}")
        return EXIT_USAGE_OR_TIMEOUT
    finally:
        if handler is not None:
            engine_logger.removeHandler(handler)
            handler.close()
        engine_logger.setLevel(previous_level)


if __name__ == "__main__":
    raise SystemExit(main())
