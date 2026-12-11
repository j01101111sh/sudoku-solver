"""Comprehensive unit tests for the standalone ``sudoku-solve`` CLI and package exports."""

from __future__ import annotations

import io
import json
import logging
import sys
import tomllib
from pathlib import Path

import pytest

import sudoku_engine
from sudoku_engine import (
    DifficultyTier,
    PuzzleVariant,
    SolverTimeoutError,
    SudokuPuzzle,
    is_valid_solution,
)
from sudoku_engine.cli import (
    EXIT_ERROR,
    EXIT_SUCCESS,
    EXIT_USAGE_OR_TIMEOUT,
    format_grid_ascii,
    format_grid_string,
    format_killer_cages_ascii,
    main,
)
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    CLASSIC_EASY_SOLUTION,
    CLASSIC_MULTI_SOLUTION,
    CLASSIC_UNSOLVABLE,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_EASY_ZERO_GIVENS_SOLUTION,
    KILLER_MULTI_SOLUTION,
    KILLER_UNSOLVABLE,
)


def _write_killer_json(
    tmp_path: Path, puzzle: SudokuPuzzle, *, include_variant: bool = True
) -> Path:
    """Serialize ``puzzle`` to a JSON file in ``tmp_path`` and return its path."""
    payload = puzzle.to_dict()
    if not include_variant:
        payload.pop("variant", None)
    path = tmp_path / "killer_puzzle.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Package exports & pyproject.toml entry point
# ---------------------------------------------------------------------------


def test_package_public_exports_and_cli_script_entry_point() -> None:
    """Verify ``sudoku_engine`` exports the full public API and CLI script entry point."""
    pyproject_path = Path(__file__).resolve().parent.parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["sudoku-solve"] == "sudoku_engine.cli:main"

    expected_exports = {
        "__version__",
        "PACKAGE_NAME",
        "get_engine_info",
        "SudokuPuzzle",
        "KillerCage",
        "CellCoord",
        "PuzzleVariant",
        "SolveStatus",
        "DifficultyTier",
        "TechniqueName",
        "SolveResult",
        "SolveStep",
        "DifficultyReport",
        "GeneratedPuzzle",
        "validate_puzzle",
        "assert_valid_puzzle",
        "canonical_puzzle_hash",
        "get_cage_combinations",
        "solve_puzzle",
        "count_solutions",
        "is_valid_solution",
        "derive_rule_of_45_cages",
        "solve_logically",
        "get_next_hint",
        "replay_steps",
        "grade_puzzle",
        "generate_classic_puzzle",
        "generate_killer_puzzle",
        "SudokuEngineError",
        "PuzzleValidationError",
        "UnsolvablePuzzleError",
        "NonUniquePuzzleError",
        "SolverTimeoutError",
    }
    exported = set(sudoku_engine.__all__)
    assert expected_exports.issubset(exported)
    for symbol in expected_exports:
        assert hasattr(sudoku_engine, symbol)


# ---------------------------------------------------------------------------
# solve subcommand
# ---------------------------------------------------------------------------


def test_cli_solve_classic_ascii_string_and_json_formats(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``solve`` outputs Classic solutions cleanly in ascii, string, and json formats."""
    puzzle_str = CLASSIC_EASY.to_string()
    expected_str = format_grid_string(CLASSIC_EASY_SOLUTION)

    # Default ascii format
    rc_ascii = main(["solve", puzzle_str])
    out_ascii, err_ascii = capsys.readouterr()
    assert rc_ascii == EXIT_SUCCESS
    assert err_ascii == ""
    assert "+-------+-------+-------+" in out_ascii
    assert "| 5 3 4 | 6 7 8 | 9 1 2 |" in out_ascii

    # string format
    rc_str = main(["solve", puzzle_str, "--format", "string"])
    out_str, err_str = capsys.readouterr()
    assert rc_str == EXIT_SUCCESS
    assert err_str == ""
    assert out_str.strip() == expected_str

    # json format
    rc_json = main(["solve", puzzle_str, "--format", "json"])
    out_json, err_json = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    assert err_json == ""
    payload = json.loads(out_json)
    assert payload["status"] == "solved_unique"
    assert payload["variant"] == "classic"
    assert payload["is_unique"] is True
    assert payload["solution_count"] == 1
    assert payload["solution"] == expected_str
    assert payload["solutions"] == [expected_str]
    assert "elapsed_ms" in payload["telemetry"]


def test_cli_solve_with_steps_and_grade_flags(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``solve --steps --grade`` emits step traces and grading across all formats."""
    puzzle_str = CLASSIC_EASY.to_string()

    # JSON with both --steps and --grade
    rc = main(["solve", puzzle_str, "--format", "json", "--steps", "--grade"])
    out, err = capsys.readouterr()
    assert rc == EXIT_SUCCESS
    assert err == ""
    payload = json.loads(out)
    assert payload["grade"]["tier"] == DifficultyTier.EASY.value
    assert isinstance(payload["grade"]["score"], int)
    assert isinstance(payload["steps"], list)
    assert len(payload["steps"]) > 0
    first_step = payload["steps"][0]
    assert "technique" in first_step
    assert "explanation" in first_step

    # ASCII with --steps and --grade
    rc_ascii = main(["solve", puzzle_str, "--format", "ascii", "--steps", "--grade"])
    out_ascii, _ = capsys.readouterr()
    assert rc_ascii == EXIT_SUCCESS
    assert "Difficulty: easy" in out_ascii
    assert "Steps (" in out_ascii

    # String with --steps and --grade
    rc_str = main(["solve", puzzle_str, "--format", "string", "--steps", "--grade"])
    out_str, _ = capsys.readouterr()
    assert rc_str == EXIT_SUCCESS
    assert out_str.splitlines()[0] == format_grid_string(CLASSIC_EASY_SOLUTION)
    assert "Difficulty: easy" in out_str
    assert "Steps (" in out_str


def test_cli_solve_killer_json_and_file_auto_detection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``solve --killer`` and ``solve --file`` handle Killer JSON and Classic text."""
    killer_path = _write_killer_json(tmp_path, KILLER_EASY_ZERO_GIVENS, include_variant=False)
    expected_killer = format_grid_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)

    # --killer with ascii format includes cage layout and sum legend
    rc_ascii = main(["solve", "--killer", str(killer_path), "--format", "ascii"])
    out_ascii, err_ascii = capsys.readouterr()
    assert rc_ascii == EXIT_SUCCESS
    assert err_ascii == ""
    assert "+-------+-------+-------+" in out_ascii
    assert "Cage Layout:" in out_ascii
    assert f"Cages ({len(KILLER_EASY_ZERO_GIVENS.cages)}):" in out_ascii
    assert "sum=11" in out_ascii

    # --file auto-detecting JSON
    killer_with_variant = _write_killer_json(
        tmp_path, KILLER_EASY_ZERO_GIVENS, include_variant=True
    )
    rc_json = main(["solve", "--file", str(killer_with_variant), "--format", "json"])
    out_json, _ = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    payload = json.loads(out_json)
    assert payload["variant"] == "killer"
    assert payload["solution"] == expected_killer

    # --file auto-detecting 81-char Classic text file
    classic_txt = tmp_path / "classic.txt"
    classic_txt.write_text(CLASSIC_EASY.to_string() + "\n", encoding="utf-8")
    rc_txt = main(["solve", "--file", str(classic_txt), "--format", "string"])
    out_txt, _ = capsys.readouterr()
    assert rc_txt == EXIT_SUCCESS
    assert out_txt.strip() == format_grid_string(CLASSIC_EASY_SOLUTION)


def test_cli_solve_from_stdin_classic_and_killer(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``solve -`` reads both 81-char Classic strings and Killer JSON from stdin."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(CLASSIC_EASY.to_string() + "\n"))
    rc_classic = main(["solve", "-", "--format", "string"])
    out_classic, err_classic = capsys.readouterr()
    assert rc_classic == EXIT_SUCCESS
    assert err_classic == ""
    assert out_classic.strip() == format_grid_string(CLASSIC_EASY_SOLUTION)

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(KILLER_EASY_ZERO_GIVENS.to_dict())))
    rc_killer = main(["solve", "-", "--format", "string"])
    out_killer, _ = capsys.readouterr()
    assert rc_killer == EXIT_SUCCESS
    assert out_killer.strip() == format_grid_string(KILLER_EASY_ZERO_GIVENS_SOLUTION)

    # Empty stdin returns exit 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("   \n"))
    rc_empty = main(["solve", "-"])
    _, err_empty = capsys.readouterr()
    assert rc_empty == EXIT_ERROR
    assert "Standard input" in err_empty


def test_cli_solve_error_exit_codes_unsolvable_non_unique_invalid_and_timeout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``solve`` returns exit 1 on errors and exit 2 on solver timeout."""
    # Unsolvable Classic (text and JSON)
    rc_unsolvable = main(["solve", CLASSIC_UNSOLVABLE.to_string()])
    _, err_unsolvable = capsys.readouterr()
    assert rc_unsolvable == EXIT_ERROR
    assert "unsolvable" in err_unsolvable.lower()

    rc_unsolvable_json = main(["solve", CLASSIC_UNSOLVABLE.to_string(), "--format", "json"])
    out_unsolvable_json, _ = capsys.readouterr()
    assert rc_unsolvable_json == EXIT_ERROR
    assert json.loads(out_unsolvable_json)["status"] == "unsolvable"

    # Non-unique Classic (default max-solutions=2 -> exit 1; max-solutions=1 -> exit 0)
    rc_multi = main(["solve", CLASSIC_MULTI_SOLUTION.to_string(), "--format", "json"])
    out_multi, _ = capsys.readouterr()
    assert rc_multi == EXIT_ERROR
    multi_payload = json.loads(out_multi)
    assert multi_payload["status"] == "solved_multiple"
    assert multi_payload["is_unique"] is False

    rc_multi_one = main(
        ["solve", CLASSIC_MULTI_SOLUTION.to_string(), "--max-solutions", "1", "--format", "string"]
    )
    out_multi_one, _ = capsys.readouterr()
    assert rc_multi_one == EXIT_SUCCESS
    assert len(out_multi_one.strip()) == 81

    # Non-unique & unsolvable Killer
    killer_multi_path = _write_killer_json(tmp_path, KILLER_MULTI_SOLUTION)
    assert main(["solve", "--killer", str(killer_multi_path)]) == EXIT_ERROR
    capsys.readouterr()

    killer_unsolvable_path = _write_killer_json(tmp_path, KILLER_UNSOLVABLE)
    assert main(["solve", "--killer", str(killer_unsolvable_path)]) == EXIT_ERROR
    capsys.readouterr()

    # Invalid puzzle string -> exit 1
    assert main(["solve", "123"]) == EXIT_ERROR
    capsys.readouterr()

    # Missing file -> exit 1
    rc_missing = main(["solve", "--file", str(tmp_path / "does_not_exist.json")])
    _, err_missing = capsys.readouterr()
    assert rc_missing == EXIT_ERROR
    assert "Failed to read" in err_missing

    # Timeout (--timeout 0) -> exit 2 (both text and JSON)
    rc_timeout = main(["solve", CLASSIC_EASY.to_string(), "--timeout", "0"])
    _, err_timeout = capsys.readouterr()
    assert rc_timeout == EXIT_USAGE_OR_TIMEOUT
    assert "timeout" in err_timeout.lower()

    rc_timeout_json = main(
        ["solve", CLASSIC_EASY.to_string(), "--timeout", "0", "--format", "json"]
    )
    out_timeout_json, _ = capsys.readouterr()
    assert rc_timeout_json == EXIT_USAGE_OR_TIMEOUT
    assert json.loads(out_timeout_json)["status"] == "timeout"


# ---------------------------------------------------------------------------
# validate subcommand
# ---------------------------------------------------------------------------


def test_cli_validate_classic_and_killer_valid_and_invalid(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``validate`` reports valid/canonical_hash (exit 0) and errors (exit 1)."""
    # Valid Classic text
    rc = main(["validate", CLASSIC_EASY.to_string()])
    out, err = capsys.readouterr()
    assert rc == EXIT_SUCCESS
    assert err == ""
    assert out.strip() == "valid"

    # Valid Classic JSON
    rc_json = main(["validate", CLASSIC_EASY.to_string(), "--format", "json"])
    out_json, _ = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    payload = json.loads(out_json)
    assert payload == {
        "valid": True,
        "variant": "classic",
        "canonical_hash": CLASSIC_EASY.canonical_hash(),
    }

    # Valid Killer JSON via --killer
    killer_path = _write_killer_json(tmp_path, KILLER_EASY_ZERO_GIVENS)
    rc_killer = main(["validate", "--killer", str(killer_path), "--format", "json"])
    out_killer, _ = capsys.readouterr()
    assert rc_killer == EXIT_SUCCESS
    killer_payload = json.loads(out_killer)
    assert killer_payload["valid"] is True
    assert killer_payload["variant"] == "killer"
    assert killer_payload["canonical_hash"] == KILLER_EASY_ZERO_GIVENS.canonical_hash()

    # Invalid duplicate digit Classic (text and JSON)
    duplicate_row = "55" + "0" * 79
    rc_dup = main(["validate", duplicate_row])
    out_dup, _ = capsys.readouterr()
    assert rc_dup == EXIT_ERROR
    assert "invalid" in out_dup
    assert "Duplicate digit 5" in out_dup

    rc_dup_json = main(["validate", duplicate_row, "--format", "json"])
    out_dup_json, _ = capsys.readouterr()
    assert rc_dup_json == EXIT_ERROR
    dup_payload = json.loads(out_dup_json)
    assert dup_payload["valid"] is False
    assert any("Duplicate digit 5" in item for item in dup_payload["errors"])

    # Malformed JSON file -> exit 1
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not-valid-json", encoding="utf-8")
    rc_bad_json = main(["validate", "--file", str(bad_json), "--format", "json"])
    out_bad_json, _ = capsys.readouterr()
    assert rc_bad_json == EXIT_ERROR
    assert json.loads(out_bad_json)["valid"] is False

    # Missing file -> exit 1
    rc_missing = main(["validate", "--killer", str(tmp_path / "missing.json")])
    _, err_missing = capsys.readouterr()
    assert rc_missing == EXIT_ERROR
    assert "Failed to read" in err_missing


# ---------------------------------------------------------------------------
# hint subcommand
# ---------------------------------------------------------------------------


def test_cli_hint_classic_killer_formats_no_fallback_and_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``hint`` outputs logical steps, honors ``--no-fallback``, and handles edge cases."""
    # Classic text format
    rc_text = main(["hint", CLASSIC_EASY.to_string()])
    out_text, err_text = capsys.readouterr()
    assert rc_text == EXIT_SUCCESS
    assert err_text == ""
    assert "Technique:" in out_text
    assert "Placements:" in out_text
    assert "Eliminations:" in out_text
    assert "Explanation:" in out_text

    # Classic JSON format
    rc_json = main(["hint", CLASSIC_EASY.to_string(), "--format", "json"])
    out_json, _ = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    payload = json.loads(out_json)
    assert payload["status"] == "hint"
    assert payload["hint"]["technique"]
    assert payload["hint"]["explanation"]

    # Killer JSON via --killer
    killer_path = _write_killer_json(tmp_path, KILLER_EASY_ZERO_GIVENS)
    rc_killer = main(["hint", "--killer", str(killer_path), "--format", "json"])
    out_killer, _ = capsys.readouterr()
    assert rc_killer == EXIT_SUCCESS
    assert json.loads(out_killer)["status"] == "hint"

    # Stalled blank board with --no-fallback -> exit 1; with fallback -> exit 0
    blank_board = "0" * 81
    rc_no_fb = main(["hint", blank_board, "--no-fallback", "--format", "json"])
    out_no_fb, _ = capsys.readouterr()
    assert rc_no_fb == EXIT_ERROR
    assert json.loads(out_no_fb)["status"] == "no_hint"

    rc_fb = main(["hint", blank_board, "--format", "json"])
    out_fb, _ = capsys.readouterr()
    assert rc_fb == EXIT_SUCCESS
    assert json.loads(out_fb)["hint"]["technique"] == "fallback_search"

    # Already solved board -> exit 0
    solved_str = format_grid_string(CLASSIC_EASY_SOLUTION)
    rc_done = main(["hint", solved_str, "--format", "json"])
    out_done, _ = capsys.readouterr()
    assert rc_done == EXIT_SUCCESS
    assert json.loads(out_done) == {"status": "already_solved", "hint": None}

    # Structurally valid puzzle with zero candidates at R1C1 -> exit 1
    zero_cand_grid = [0] * 81
    for col, digit in ((1, 1), (2, 2), (3, 3), (4, 4), (5, 5)):
        zero_cand_grid[col] = digit
    for row, digit in ((1, 6), (2, 7), (3, 8), (4, 9)):
        zero_cand_grid[row * 9] = digit
    contradictory_str = format_grid_string(zero_cand_grid)
    rc_unsolvable = main(["hint", contradictory_str, "--format", "json"])
    out_unsolvable, _ = capsys.readouterr()
    assert rc_unsolvable == EXIT_ERROR
    assert json.loads(out_unsolvable)["status"] == "unsolvable"

    # Elimination-only hint (unique 2-cell cage sum 3 -> candidates restricted to {1, 2})
    rc_elim = main(
        [
            "hint",
            "--killer",
            str(_write_killer_json(tmp_path, KILLER_MULTI_SOLUTION)),
            "--format",
            "text",
        ]
    )
    out_elim, _ = capsys.readouterr()
    assert rc_elim == EXIT_SUCCESS
    assert "Technique:" in out_elim
    assert "Eliminations:" in out_elim

    # Timeout (--timeout 0) -> exit 2
    rc_timeout = main(["hint", CLASSIC_EASY.to_string(), "--timeout", "0", "--format", "json"])
    out_timeout, _ = capsys.readouterr()
    assert rc_timeout == EXIT_USAGE_OR_TIMEOUT
    assert json.loads(out_timeout)["status"] == "timeout"


# ---------------------------------------------------------------------------
# combinations subcommand
# ---------------------------------------------------------------------------


def test_cli_combinations_text_json_filters_and_validation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``combinations`` computes filtered Killer cage combinations and rejects bad args."""
    # Example from specification: sum 15, size 3, exclude 9
    rc_text = main(["combinations", "--sum", "15", "--size", "3", "--exclude", "9"])
    out_text, err_text = capsys.readouterr()
    assert rc_text == EXIT_SUCCESS
    assert err_text == ""
    assert out_text.strip().splitlines() == [
        "1, 6, 8",
        "2, 5, 8",
        "2, 6, 7",
        "3, 4, 8",
        "3, 5, 7",
        "4, 5, 6",
    ]

    # JSON with --include and --exclude
    rc_json = main(
        [
            "combinations",
            "--sum",
            "15",
            "--size",
            "3",
            "--include",
            "2",
            "--exclude",
            "8,9",
            "--format",
            "json",
        ]
    )
    out_json, _ = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    payload = json.loads(out_json)
    assert payload == {
        "sum": 15,
        "size": 3,
        "include": [2],
        "exclude": [8, 9],
        "count": 1,
        "combinations": [[2, 6, 7]],
    }

    # Structurally valid unsatisfiable query -> exit 0, empty combinations
    rc_empty = main(["combinations", "--sum", "45", "--size", "3"])
    out_empty, _ = capsys.readouterr()
    assert rc_empty == EXIT_SUCCESS
    assert "No valid combinations" in out_empty

    # Invalid ranges / non-numeric CSV digits -> exit 2
    assert main(["combinations", "--sum", "99", "--size", "3"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["combinations", "--sum", "15", "--size", "10"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["combinations", "--sum", "15", "--size", "3", "--exclude", "abc"]) == (
        EXIT_USAGE_OR_TIMEOUT
    )
    capsys.readouterr()
    assert main(["combinations", "--sum", "15", "--size", "3", "--include", "0"]) == (
        EXIT_USAGE_OR_TIMEOUT
    )
    capsys.readouterr()


# ---------------------------------------------------------------------------
# generate subcommand
# ---------------------------------------------------------------------------


def test_cli_generate_classic_all_formats_seed_determinism_and_no_symmetry(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``generate`` produces deterministic valid Classic puzzles across all formats."""
    # JSON format with --include-solution and --seed
    rc1 = main(
        [
            "generate",
            "--variant",
            "classic",
            "--difficulty",
            "easy",
            "--seed",
            "101",
            "--format",
            "json",
            "--include-solution",
        ]
    )
    out1, err1 = capsys.readouterr()
    assert rc1 == EXIT_SUCCESS
    assert err1 == ""
    data1 = json.loads(out1)
    assert data1["variant"] == "classic"
    assert len(data1["grid"]) == 81
    assert len(data1["solution"]) == 81
    puzzle1 = SudokuPuzzle.from_dict(data1)
    sol1 = tuple(int(ch) for ch in data1["solution"])
    assert is_valid_solution(puzzle1, sol1)

    # Same seed reproduces identical puzzle
    rc2 = main(
        [
            "generate",
            "--variant",
            "classic",
            "--difficulty",
            "easy",
            "--seed",
            "101",
            "--format",
            "json",
        ]
    )
    out2, _ = capsys.readouterr()
    assert rc2 == EXIT_SUCCESS
    data2 = json.loads(out2)
    assert data2["grid"] == data1["grid"]
    assert "solution" not in data2

    # ASCII format with --no-symmetry and --include-solution
    rc_ascii = main(
        [
            "generate",
            "--variant",
            "classic",
            "--difficulty",
            "easy",
            "--no-symmetry",
            "--seed",
            "102",
            "--format",
            "ascii",
            "--include-solution",
        ]
    )
    out_ascii, _ = capsys.readouterr()
    assert rc_ascii == EXIT_SUCCESS
    assert "+-------+-------+-------+" in out_ascii
    assert "Difficulty:" in out_ascii
    assert "Solution:" in out_ascii

    # String format with --include-solution
    rc_str = main(
        [
            "generate",
            "--variant",
            "classic",
            "--difficulty",
            "easy",
            "--seed",
            "101",
            "--format",
            "string",
            "--include-solution",
        ]
    )
    out_str, _ = capsys.readouterr()
    assert rc_str == EXIT_SUCCESS
    lines = out_str.strip().splitlines()
    assert len(lines) == 2
    assert lines[0] == data1["grid"]
    assert lines[1] == f"Solution: {data1['solution']}"


def test_cli_generate_killer_round_trip_and_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify ``generate --variant killer`` produces solvable JSON, ASCII, and handles timeout."""
    rc_json = main(
        [
            "generate",
            "--variant",
            "killer",
            "--difficulty",
            "easy",
            "--seed",
            "7",
            "--format",
            "json",
            "--include-solution",
        ]
    )
    out_json, err_json = capsys.readouterr()
    assert rc_json == EXIT_SUCCESS
    assert err_json == ""
    data = json.loads(out_json)
    assert data["variant"] == PuzzleVariant.KILLER.value
    assert len(data["cages"]) > 0
    assert len(data["solution"]) == 81

    # Generated Killer JSON can be solved directly via ``solve --killer``
    gen_file = tmp_path / "generated_killer.json"
    gen_file.write_text(out_json, encoding="utf-8")
    rc_solve = main(["solve", "--killer", str(gen_file), "--format", "string"])
    out_solve, _ = capsys.readouterr()
    assert rc_solve == EXIT_SUCCESS
    assert out_solve.strip() == data["solution"]

    # ASCII format includes cage layout & legend
    rc_ascii = main(
        [
            "generate",
            "--variant",
            "killer",
            "--difficulty",
            "easy",
            "--seed",
            "7",
            "--format",
            "ascii",
        ]
    )
    out_ascii, _ = capsys.readouterr()
    assert rc_ascii == EXIT_SUCCESS
    assert "Cage Layout:" in out_ascii
    assert "Cages (" in out_ascii

    # Timeout via --timeout 0 -> exit 2
    rc_zero = main(["generate", "--variant", "classic", "--timeout", "0"])
    _, err_zero = capsys.readouterr()
    assert rc_zero == EXIT_USAGE_OR_TIMEOUT
    assert "timeout" in err_zero.lower()

    # Timeout via SolverTimeoutError from generator -> exit 2
    def _raise_timeout(*args: object, **kwargs: object) -> object:
        raise SolverTimeoutError("forced generator timeout")

    monkeypatch.setattr("sudoku_engine.cli.generate_classic_puzzle", _raise_timeout)
    rc_exc = main(["generate", "--variant", "classic", "--format", "json"])
    out_exc, _ = capsys.readouterr()
    assert rc_exc == EXIT_USAGE_OR_TIMEOUT
    assert json.loads(out_exc)["status"] == "timeout"


# ---------------------------------------------------------------------------
# Verbose logging, usage errors, and formatting helpers
# ---------------------------------------------------------------------------


def test_cli_verbose_flag_logs_to_stderr_without_leaking_handlers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify global and subcommand ``-v`` / ``--verbose`` emit stderr logs cleanly."""
    engine_logger = logging.getLogger("sudoku_engine")
    initial_handlers = len(engine_logger.handlers)

    # Global -v before subcommand
    rc_global = main(["-v", "solve", CLASSIC_EASY.to_string(), "--format", "string"])
    out_global, err_global = capsys.readouterr()
    assert rc_global == EXIT_SUCCESS
    assert out_global.strip() == format_grid_string(CLASSIC_EASY_SOLUTION)
    assert "DEBUG sudoku_engine." in err_global
    assert len(engine_logger.handlers) == initial_handlers

    # Subcommand --verbose after subcommand
    rc_sub = main(["validate", "--verbose", CLASSIC_EASY.to_string()])
    out_sub, err_sub = capsys.readouterr()
    assert rc_sub == EXIT_SUCCESS
    assert out_sub.strip() == "valid"
    assert "DEBUG sudoku_engine." in err_sub
    assert len(engine_logger.handlers) == initial_handlers

    # Subsequent non-verbose run emits nothing to stderr
    rc_quiet = main(["validate", CLASSIC_EASY.to_string()])
    _, err_quiet = capsys.readouterr()
    assert rc_quiet == EXIT_SUCCESS
    assert err_quiet == ""


def test_cli_usage_errors_and_help_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI usage/argument errors return exit 2 and ``--help`` returns exit 0."""
    # --help -> exit 0
    assert main(["--help"]) == EXIT_SUCCESS
    out_help, _ = capsys.readouterr()
    assert "sudoku-solve" in out_help

    # Missing subcommand or unknown subcommand -> exit 2
    assert main([]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["nonexistent-subcommand"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()

    # Missing puzzle input -> exit 2
    assert main(["solve"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["validate"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["hint"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()

    # Conflicting input sources -> exit 2
    dummy = tmp_path / "dummy.txt"
    dummy.write_text(CLASSIC_EASY.to_string(), encoding="utf-8")
    assert main(["solve", CLASSIC_EASY.to_string(), "--file", str(dummy)]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()

    # Invalid numeric flags -> exit 2
    assert main(["solve", CLASSIC_EASY.to_string(), "--timeout", "-1"]) == EXIT_USAGE_OR_TIMEOUT
    capsys.readouterr()
    assert main(["solve", CLASSIC_EASY.to_string(), "--max-solutions", "0"]) == (
        EXIT_USAGE_OR_TIMEOUT
    )
    capsys.readouterr()


def test_ascii_formatters_render_expected_borders_and_cages() -> None:
    """Verify ASCII grid and Killer cage formatters produce crisp aligned text."""
    classic_ascii = format_grid_ascii(CLASSIC_EASY.grid)
    assert classic_ascii.startswith("+-------+-------+-------+")
    assert "| 5 3 . | . 7 . | . . . |" in classic_ascii
    assert format_killer_cages_ascii(CLASSIC_EASY) == ""

    killer_cages = format_killer_cages_ascii(KILLER_EASY_ZERO_GIVENS)
    assert "Cage Layout:" in killer_cages
    assert "+----------+----------+----------+" in killer_cages
    assert "01 (sum=11): R1C1, R2C1" in killer_cages
