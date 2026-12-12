"""Unit tests for pure-Python Classic and Killer Sudoku import/export helpers."""

from __future__ import annotations

import json

import pytest

import sudoku_engine
from sudoku_engine.exceptions import PuzzleValidationError
from sudoku_engine.io import (
    MAX_IMPORT_TEXT_BYTES,
    export_classic_string,
    export_killer_json,
    parse_classic_string,
    parse_killer_json,
    parse_puzzle_text,
)
from sudoku_engine.models import BOARD_SIZE, CellCoord, KillerCage, PuzzleVariant, SudokuPuzzle
from tests.sudoku_engine.fixtures import (
    CLASSIC_EASY,
    KILLER_EASY_ZERO_GIVENS,
    KILLER_PARTIAL_GIVENS,
)


def _format_box_art(grid_str: str) -> str:
    """Format an 81-character grid string as an ASCII box-art Classic Sudoku."""
    border = "+-------+-------+-------+"
    lines: list[str] = [border]
    for row in range(BOARD_SIZE):
        row_chars = [
            "." if ch == "0" else ch for ch in grid_str[row * BOARD_SIZE : (row + 1) * BOARD_SIZE]
        ]
        groups = [
            " ".join(row_chars[0:3]),
            " ".join(row_chars[3:6]),
            " ".join(row_chars[6:9]),
        ]
        lines.append(f"| {groups[0]} | {groups[1]} | {groups[2]} |")
        if row in (2, 5):
            lines.append(border)
    lines.append("+_______+_______+_______+")
    return "\n".join(lines)


def _to_fpuzzles_payload(
    puzzle: SudokuPuzzle,
    *,
    lowercase_rc: bool = False,
    include_fpuzzles_grid: bool = False,
) -> dict[str, object]:
    """Build an F-Puzzles / SudokuPad-style JSON payload from a Killer puzzle."""
    cages: list[dict[str, object]] = []
    for cage in puzzle.cages:
        cell_labels = [cell.label.lower() if lowercase_rc else cell.label for cell in cage.cells]
        cages.append({"cells": cell_labels, "value": str(cage.target_sum)})

    payload: dict[str, object] = {
        "size": BOARD_SIZE,
        "killercages": cages,
    }
    if include_fpuzzles_grid:
        grid_rows: list[list[dict[str, object]]] = []
        for row in range(BOARD_SIZE):
            row_objs: list[dict[str, object]] = []
            for col in range(BOARD_SIZE):
                digit = puzzle.grid[row * BOARD_SIZE + col]
                if digit != 0:
                    row_objs.append({"value": digit, "given": True})
                else:
                    row_objs.append({})
            grid_rows.append(row_objs)
        payload["grid"] = grid_rows
    return payload


class TestPublicExports:
    """Verify package-level re-exports for the I/O module."""

    def test_package_reexports_io_symbols(self) -> None:
        """Ensure all I/O constants and functions are re-exported on sudoku_engine."""
        assert sudoku_engine.MAX_IMPORT_TEXT_BYTES == MAX_IMPORT_TEXT_BYTES
        assert sudoku_engine.parse_classic_string is parse_classic_string
        assert sudoku_engine.parse_killer_json is parse_killer_json
        assert sudoku_engine.parse_puzzle_text is parse_puzzle_text
        assert sudoku_engine.export_classic_string is export_classic_string
        assert sudoku_engine.export_killer_json is export_killer_json


class TestParseClassicString:
    """Tests for Classic Sudoku text parsing."""

    def test_parses_compact_zero_and_dot_strings(self) -> None:
        """Accept 81-char strings using either '0' or '.' for empty cells."""
        compact = CLASSIC_EASY.to_string()
        dotted = compact.replace("0", ".")

        parsed_compact = parse_classic_string(compact)
        parsed_dotted = parse_classic_string(dotted)

        assert parsed_compact == CLASSIC_EASY
        assert parsed_dotted == CLASSIC_EASY

    def test_parses_whitespace_and_newline_formatted_grid(self) -> None:
        """Accept 9x9 grids separated by spaces, tabs, and newlines."""
        compact = CLASSIC_EASY.to_string()
        formatted = "\n".join(
            " ".join(compact[row * BOARD_SIZE : (row + 1) * BOARD_SIZE])
            for row in range(BOARD_SIZE)
        )
        parsed = parse_classic_string(f"\n  {formatted}\t\n")
        assert parsed == CLASSIC_EASY

    def test_parses_ascii_box_art_grid(self) -> None:
        """Accept ASCII box-art grids containing '|', '+', '-', and '_' separators."""
        box_art = _format_box_art(CLASSIC_EASY.to_string())
        parsed = parse_classic_string(box_art)
        assert parsed == CLASSIC_EASY

    def test_rejects_empty_and_box_art_only_inputs(self) -> None:
        """Reject empty, whitespace-only, and separator-only Classic inputs."""
        with pytest.raises(PuzzleValidationError, match="empty"):
            parse_classic_string("")
        with pytest.raises(PuzzleValidationError, match="empty"):
            parse_classic_string("   \n\t  ")
        with pytest.raises(PuzzleValidationError, match="no cell digits"):
            parse_classic_string("+---+---+\n|   |   |")

    def test_rejects_oversized_input(self) -> None:
        """Reject Classic text exceeding MAX_IMPORT_TEXT_BYTES."""
        oversized = "0" * (MAX_IMPORT_TEXT_BYTES + 1)
        with pytest.raises(PuzzleValidationError, match="maximum allowed size"):
            parse_classic_string(oversized)

    def test_rejects_stray_character_with_line_and_char_details(self) -> None:
        """Identify offending stray characters along with their line number."""
        compact = CLASSIC_EASY.to_string()
        rows = [compact[row * BOARD_SIZE : (row + 1) * BOARD_SIZE] for row in range(BOARD_SIZE)]
        rows[2] = rows[2][:4] + "X" + rows[2][5:]
        bad_text = "\n".join(rows)

        with pytest.raises(PuzzleValidationError) as exc_info:
            parse_classic_string(bad_text)

        message = str(exc_info.value)
        assert "'X'" in message
        assert "line 3" in message

    def test_rejects_wrong_cell_count(self) -> None:
        """Reject Classic strings with fewer or more than 81 cells."""
        with pytest.raises(PuzzleValidationError, match="81 cells, got 80"):
            parse_classic_string(CLASSIC_EASY.to_string()[:-1])
        with pytest.raises(PuzzleValidationError, match="81 cells, got 82"):
            parse_classic_string(CLASSIC_EASY.to_string() + "0")

    def test_validates_parsed_classic_puzzle(self) -> None:
        """Reject parsed Classic grids that violate row/col/box uniqueness."""
        invalid_grid = "55" + "0" * 79
        with pytest.raises(PuzzleValidationError, match="Duplicate digit 5 in row 1"):
            parse_classic_string(invalid_grid)


class TestParseKillerJson:
    """Tests for Killer Sudoku JSON parsing across canonical and community schemas."""

    def test_parses_canonical_json_string_and_mapping(self) -> None:
        """Parse canonical project Killer JSON from both string and mapping inputs."""
        canonical_dict = KILLER_PARTIAL_GIVENS.to_dict()
        canonical_str = json.dumps(canonical_dict)

        from_str = parse_killer_json(canonical_str)
        from_dict = parse_killer_json(canonical_dict)

        assert from_str.canonical_hash() == KILLER_PARTIAL_GIVENS.canonical_hash()
        assert from_dict.canonical_hash() == KILLER_PARTIAL_GIVENS.canonical_hash()
        assert from_str.grid == KILLER_PARTIAL_GIVENS.grid

    def test_parses_fpuzzles_killercages_with_rc_and_string_values(self) -> None:
        """Parse F-Puzzles killercages using R#C# (case-insensitive) and string sums."""
        upper_payload = _to_fpuzzles_payload(KILLER_EASY_ZERO_GIVENS, lowercase_rc=False)
        lower_payload = _to_fpuzzles_payload(KILLER_EASY_ZERO_GIVENS, lowercase_rc=True)

        parsed_upper = parse_killer_json(json.dumps(upper_payload))
        parsed_lower = parse_killer_json(lower_payload)

        assert parsed_upper.canonical_hash() == KILLER_EASY_ZERO_GIVENS.canonical_hash()
        assert parsed_lower.canonical_hash() == KILLER_EASY_ZERO_GIVENS.canonical_hash()

    def test_parses_fpuzzles_cell_object_grid_and_non_given_values(self) -> None:
        """Parse F-Puzzles 9x9 cell object grids while ignoring given=False entries."""
        payload = _to_fpuzzles_payload(KILLER_PARTIAL_GIVENS, include_fpuzzles_grid=True)
        grid = payload["grid"]
        assert isinstance(grid, list)
        # Mark an empty cell with a non-given solver entry; it should be ignored (0).
        grid[0][1] = {"value": 3, "given": False}

        parsed = parse_killer_json(json.dumps(payload))
        assert parsed.canonical_hash() == KILLER_PARTIAL_GIVENS.canonical_hash()
        assert parsed.grid == KILLER_PARTIAL_GIVENS.grid

    def test_parses_row_col_mappings_sum_alias_and_grid_variants(self) -> None:
        """Accept {'row', 'col'} cells, 'sum' key, flat 81-int list, and 9x9 int list."""
        cages_payload = [
            {
                "cells": [{"row": cell.row, "col": cell.col} for cell in cage.cells],
                "sum": cage.target_sum,
            }
            for cage in KILLER_PARTIAL_GIVENS.cages
        ]

        flat_payload: dict[str, object] = {
            "grid": list(KILLER_PARTIAL_GIVENS.grid),
            "cages": cages_payload,
        }
        nested_grid = [
            list(KILLER_PARTIAL_GIVENS.grid[row * BOARD_SIZE : (row + 1) * BOARD_SIZE])
            for row in range(BOARD_SIZE)
        ]
        nested_payload: dict[str, object] = {
            "grid": nested_grid,
            "cages": cages_payload,
        }

        assert (
            parse_killer_json(flat_payload).canonical_hash()
            == KILLER_PARTIAL_GIVENS.canonical_hash()
        )
        assert (
            parse_killer_json(nested_payload).canonical_hash()
            == KILLER_PARTIAL_GIVENS.canonical_hash()
        )

    def test_parses_partial_coverage_killer_json(self) -> None:
        """Respect require_full_cage_coverage=False in Killer JSON payloads."""
        payload: dict[str, object] = {
            "variant": "killer",
            "require_full_cage_coverage": False,
            "cages": [{"cells": ["R1C1", "R1C2"], "value": 10}],
        }
        parsed = parse_killer_json(payload)
        assert parsed.variant is PuzzleVariant.KILLER
        assert parsed.require_full_cage_coverage is False
        assert len(parsed.cages) == 1
        assert parsed.cages[0] == KillerCage(
            cells=(CellCoord(0, 0), CellCoord(0, 1)),
            target_sum=10,
        )

    def test_rejects_oversized_and_malformed_json_strings(self) -> None:
        """Reject oversized raw JSON, invalid syntax, and non-object JSON roots."""
        oversized = "{" + " " * MAX_IMPORT_TEXT_BYTES + "}"
        with pytest.raises(PuzzleValidationError, match="maximum allowed size"):
            parse_killer_json(oversized)

        with pytest.raises(PuzzleValidationError, match="Invalid JSON"):
            parse_killer_json('{"cages": [}')

        with pytest.raises(PuzzleValidationError, match="root must be an object"):
            parse_killer_json("[1, 2, 3]")

    def test_rejects_invalid_cage_coordinates_with_cage_index(self) -> None:
        """Report cage and cell indices for invalid R#C#, pair, and mapping coords."""
        bad_rc: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": ["R0C1", "R1C2"], "target_sum": 10}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0, cell 0.*R0C1"):
            parse_killer_json(bad_rc)

        bad_pair: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": [[0, 0], [9, 0]], "target_sum": 10}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0, cell 1"):
            parse_killer_json(bad_pair)

        bad_mapping: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": [{"row": True, "col": 0}], "target_sum": 5}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0, cell 0"):
            parse_killer_json(bad_mapping)

    def test_rejects_bad_sums_and_malformed_schemas(self) -> None:
        """Report cage index on missing/bad/conflicting sums and schema errors."""
        missing_sum: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": [[0, 0]]}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0.*target_sum"):
            parse_killer_json(missing_sum)

        bad_sum_str: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": [[0, 0]], "value": "abc"}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0 'value'"):
            parse_killer_json(bad_sum_str)

        conflicting_sums: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": [[0, 0]], "target_sum": 5, "sum": 6}],
        }
        with pytest.raises(PuzzleValidationError, match=r"Cage 0.*conflicting"):
            parse_killer_json(conflicting_sums)

        wrong_variant: dict[str, object] = {
            "variant": "classic",
            "cages": [{"cells": [[0, 0]], "target_sum": 5}],
        }
        with pytest.raises(PuzzleValidationError, match="expected variant 'killer'"):
            parse_killer_json(wrong_variant)

        both_keys: dict[str, object] = {
            "cages": [],
            "killercages": [],
        }
        with pytest.raises(PuzzleValidationError, match="both 'cages' and 'killercages'"):
            parse_killer_json(both_keys)

    def test_rejects_invalid_fpuzzles_grid_and_structural_cage_errors(self) -> None:
        """Reject malformed F-Puzzles cells and structurally invalid Killer cages."""
        bad_fpuzzles_grid: list[list[dict[str, object]]] = [
            [{} for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)
        ]
        bad_fpuzzles_grid[1][2] = {"given": True}
        with pytest.raises(PuzzleValidationError, match=r"Grid cell R2C3.*no 'value'"):
            parse_killer_json(
                {
                    "require_full_cage_coverage": False,
                    "grid": bad_fpuzzles_grid,
                    "cages": [{"cells": ["R1C1"], "value": 5}],
                }
            )

        non_contiguous: dict[str, object] = {
            "require_full_cage_coverage": False,
            "cages": [{"cells": ["R1C1", "R3C3"], "value": 10}],
        }
        with pytest.raises(PuzzleValidationError, match="not orthogonally contiguous"):
            parse_killer_json(non_contiguous)


class TestParsePuzzleTextAndExports:
    """Tests for auto-detection and canonical export round-tripping."""

    def test_parse_puzzle_text_autodetects_classic_and_killer(self) -> None:
        """Auto-detect Classic text/box-art vs Killer JSON seamlessly."""
        classic_box = _format_box_art(CLASSIC_EASY.to_string())
        killer_json = "\n  " + export_killer_json(KILLER_EASY_ZERO_GIVENS)

        parsed_classic = parse_puzzle_text(classic_box)
        parsed_killer = parse_puzzle_text(killer_json)

        assert parsed_classic == CLASSIC_EASY
        assert parsed_killer.canonical_hash() == KILLER_EASY_ZERO_GIVENS.canonical_hash()

    def test_classic_export_round_trip_and_variant_guard(self) -> None:
        """Round-trip Classic puzzle export and reject Killer puzzles."""
        exported = export_classic_string(CLASSIC_EASY)
        assert len(exported) == 81
        assert parse_classic_string(exported) == CLASSIC_EASY

        with pytest.raises(PuzzleValidationError, match="requires a Classic puzzle"):
            export_classic_string(KILLER_EASY_ZERO_GIVENS)

    def test_killer_export_round_trip_and_variant_guard(self) -> None:
        """Round-trip Killer JSON export deterministically and reject Classic puzzles."""
        exported = export_killer_json(KILLER_PARTIAL_GIVENS, indent=2)
        decoded = json.loads(exported)
        assert decoded["variant"] == "killer"
        assert decoded["grid"] == KILLER_PARTIAL_GIVENS.to_string()
        assert len(decoded["cages"]) == len(KILLER_PARTIAL_GIVENS.cages)

        reparsed = parse_killer_json(exported)
        assert reparsed.canonical_hash() == KILLER_PARTIAL_GIVENS.canonical_hash()
        assert reparsed.grid == KILLER_PARTIAL_GIVENS.grid

        with pytest.raises(PuzzleValidationError, match="requires a Killer puzzle"):
            export_killer_json(CLASSIC_EASY)
