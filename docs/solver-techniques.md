# Solver Architecture, Techniques & Variant Modifiers Reference

This reference documents the pure-Python solving engine in `src/sudoku_engine/`: its dual-solver architecture, all 17 human-style logical techniques, the 5-tier deterministic difficulty grader, composable variant modifiers (`Constraint` protocol), and step-by-step developer extension guides.

---

## 1. Dual-Solver Architecture

`sudoku_engine` intentionally separates **exact mathematical solving** from **human-style logical deduction** into two complementary engines backed by shared immutable models (`src/sudoku_engine/models.py`), precomputed cage-combination bitmask tables (`src/sudoku_engine/combinations.py`), and composable variant constraints (`src/sudoku_engine/constraints.py`).

| Concern | Exact Bitmask Solver (`solver.py`) | Logical Walkthrough Solver (`logical_solver.py`) |
| --- | --- | --- |
| **Primary goal** | Fast, exact solution enumeration & uniqueness proof | Human-readable hints, step-by-step walkthroughs, difficulty grading |
| **Entry points** | `solve_puzzle()`, `count_solutions()`, `is_valid_solution()` | `solve_logically()`, `get_next_hint()`, `replay_steps()` |
| **State representation** | 81 × 9-bit candidate masks (`ALL_DIGITS_MASK = 0b111111111`), dirty-house & dirty-constraint bitmasks | `_SolverState` with working `grid`, 9-bit `candidates`, active `peers`, `named_houses`, `cages`, `virtual_cages` |
| **Deduction strategy** | Fixed-point constraint propagation + MRV depth-first backtracking | Ordered easiest-to-hardest technique pipeline (16 human techniques + `FALLBACK_SEARCH`) |
| **Uniqueness verification** | `max_solutions=2` default halts immediately on 2nd solution | Delegates uniqueness proof to `solver.py` (via `grading.py`) |
| **Output artifact** | `SolveResult(status, solutions, telemetry)` | `LogicalSolveResult(solved, final_grid, steps, used_backtracking, elapsed_ms)` |

### 1.1 Exact Bitmask MRV Backtracking Solver (`src/sudoku_engine/solver.py`)

`solve_puzzle(puzzle, *, max_solutions=2, timeout_seconds=5.0, max_nodes=500_000, use_rule_of_45=True)` validates `puzzle` via `assert_valid_puzzle`, compiles a specialized `_ExactSolver` instance, runs initial fixed-point propagation, and—if empty cells remain—executes deterministic MRV backtracking.

#### Precomputed Bitmask Tables
- **Board & candidate lookups** (`solver.py`): `_DIGIT_BIT`, `_POPCOUNT`, `_SINGLE_BIT_DIGIT`, `_MASK_DIGITS`, and `_MASK_BITS` provide $O(1)$ bitmask operations over the 512 possible 9-bit candidate states (`0..0b111111111`).
- **Killer cage combinations** (`combinations.py`): `CAGE_COMBINATION_MASKS` precomputes every valid distinct-digit 9-bit combination mask for all `(size, target_sum)` pairs (`size in 1..9`, `target_sum in 1..45`). `get_cage_combination_masks(size, target_sum, *, required_mask=0, forbidden_mask=0)` filters in hot paths without raising on unsatisfiable inputs; `get_cage_combinations(...)`, `digits_to_mask(...)`, and `mask_to_digits(...)` expose human-friendly tuple helpers.

#### Fixed-Point Constraint Propagation (`_ExactSolver._propagate`)
Each search node runs a 3-stage loop until quiescence or contradiction (returning `-1`):
1. **Naked Singles queue (`pending_assign`)**: Drains cells reduced to 1 candidate bit, clears the assigned bit from all `_extended_peers[cell]` (classic + modifier peers + Killer cage mates), and marks affected houses and cage constraints dirty.
2. **Hidden Singles across dirty houses**: For each dirty house bit in `dirty_houses`, computes `seen_once`, `seen_twice`, and `placed_mask` in a single pass. If `seen_once != ALL_DIGITS_MASK`, a digit has no remaining slot (immediate contradiction). Otherwise any bit in `(seen_once & ~seen_twice) & ~placed_mask` is assigned directly.
3. **Killer & Rule-of-45 cage propagation across dirty constraints**:
   - `rem_count == 0`: verifies `rem_sum == 0`.
   - `rem_count == 1`: verifies `1 <= rem_sum <= 9` (and distinctness if `is_distinct=True`), then assigns the forced digit directly.
   - **Distinct cages (`_prune_distinct_cage`)**: queries `get_cage_combination_masks(m, rem_sum, forbidden_mask=...)`, then computes exact per-cell reachable digit masks and `mandatory_mask` (digits present in every feasible combination):
     - Specialized unrolled matching for `m == 2` and `m == 3`.
     - For `m >= 4`: `_bipartite_combo_reachability` runs Kuhn's augmenting-path bipartite matching followed by Warshall transitive closure on the residual cell graph (Régin's AllDifferent GAC) in $O(m^2)$ time per combination, avoiding $m!$ permutation search.
     - **Locked mandatory cage digits**: if all empty cells in a cage that can hold a mandatory digit align on a single row, column, or 3×3 box, that digit is eliminated from the rest of that house.
   - **Non-distinct virtual cages (`_prune_non_distinct_cage`)**: for `is_distinct=False` virtual cages (`2 <= m <= 4`), runs exact subset-sum reachability DP via integer shift bitmasks (prefix/suffix convolution), safely permitting repeated digits across cells in different houses.

#### Rule-of-45 Virtual Cage Derivation (`derive_rule_of_45_cages`)
When `use_rule_of_45=True` on Killer puzzles, `derive_rule_of_45_cages(puzzle.cages)` inspects `_RULE_OF_45_REGIONS`—every single row (9), single column (9), single 3×3 box (9), contiguous 2-, 3-, and 4-house row bands and column chutes, and orthogonally adjacent 2-box pairs. For each region $R$ spanning $k$ disjoint houses (exact sum $45k$):
- **Innies**: if cages fully contained in $R$ are pairwise disjoint and leave $1 \le |U| \le 4$ uncovered cells not matching an existing cage, emits a `VirtualCage` with `target_sum = 45 * k - sum(contained cages)`.
- **Outies**: if cages intersecting $R$ are pairwise disjoint, cover all of $R$, and protrude by $1 \le |O| \le 4$ cells outside $R$ not matching an existing cage, emits a `VirtualCage` with `target_sum = sum(intersecting cages) - 45 * k`.
- **Distinctness soundness (`_cells_are_distinct`)**: sets `is_distinct=True` if and only if all cells of the virtual cage share a single row, single column, single 3×3 box, or single original Killer cage. Virtual cages are deduplicated and sorted smallest/tightest first.

#### MRV Branching, Uniqueness Verification & Deterministic Budgets
- **MRV cell selection (`_select_branch_cell`)**: selects the unsolved cell with the fewest candidates (`_POPCOUNT[cands[cell]]`). Classic puzzles short-circuit on `count == 2`; Killer puzzles tie-break by smallest enclosing cage size (`_cell_min_cage_size`) and short-circuit on `count == 2 and cage_size <= 2`. Candidate digits are tried in ascending order (`_MASK_BITS`) for deterministic traversal.
- **Uniqueness verification**: `max_solutions=2` (default in `solve_puzzle` and `count_solutions(limit=2)`) stops search as soon as 2 distinct solutions are found, classifying outcomes into `SolveStatus`:
  - `SOLVED_UNIQUE` (`"solved_unique"`): exactly 1 solution found (and search exhausted when `max_solutions >= 2`).
  - `SOLVED_MULTIPLE` (`"solved_multiple"`): 2 or more solutions found.
  - `UNSOLVABLE` (`"unsolvable"`): search exhausted with 0 solutions.
  - `TIMEOUT` (`"timeout"`): `timeout_seconds` or `max_nodes` reached before collecting `max_solutions` or exhausting the search tree.
- **Deterministic budgets**: `timeout_seconds` (default `5.0`, checked immediately when `0.0` and every 16 explored nodes via `_TIMEOUT_CHECK_INTERVAL_MASK = 15`) and `max_nodes` (default `500_000`) bound worst-case latency. Every run emits `SolverTelemetry(elapsed_ms, nodes_explored, backtracks, propagation_steps)`.

### 1.2 Human-Style Logical Walkthrough Solver (`src/sudoku_engine/logical_solver.py`)

The logical solver models how a human player solves a puzzle, applying the single easiest available technique at each iteration and recording an immutable `SolveStep` trace:

- **`solve_logically(puzzle, *, allow_fallback=True, timeout_seconds=5.0) -> LogicalSolveResult`**: loops while empty cells remain, stopping on contradiction or deadline expiration. At each step, calls `_find_human_step(state)`. If all 16 human techniques return `None` and `allow_fallback=True`, `_find_fallback_step` invokes `solve_puzzle(..., max_solutions=1, timeout_seconds=remaining)` (caching the exact solution for reuse within the same run), emits one `FALLBACK_SEARCH` placement on the MRV empty cell (tie-broken by flat index), and resumes human logic from the resulting state.
- **`get_next_hint(puzzle, *, allow_fallback=True, timeout_seconds=5.0) -> SolveStep | None`**: computes and returns only the single easiest next `SolveStep` without revealing subsequent deductions. Returns `None` if already solved, contradictory, or stalled with `allow_fallback=False`.
- **`SolveStep` record** (`models.py`): captures `technique: TechniqueName`, `difficulty_weight: int`, `placements: tuple[CellPlacement, ...]`, `eliminations: tuple[CandidateElimination, ...]`, `highlight_cells: tuple[CellCoord, ...]`, `highlight_cages: tuple[int, ...]`, and `explanation: str`.

#### Trace Soundness Verification (`replay_steps`)
`replay_steps(puzzle, steps) -> tuple[int, ...]` independently verifies and replays a step trace from scratch:
1. Validates `puzzle` via `assert_valid_puzzle` and initializes a fresh `_SolverState`.
2. Rejects any empty step (neither `placements` nor `eliminations`) with `ValueError`.
3. For every `CellPlacement`: verifies the target cell is empty and passes `_is_placement_consistent(state, cell_idx, digit)` (digit is an active candidate, no peer or Killer cage mate holds it or loses its last candidate, and Killer cage sum/combinations remain feasible), then commits the placement.
4. For every `CandidateElimination`: verifies `digits` is non-empty, the target cell is empty, every eliminated digit is currently a candidate at that cell, and removing them does not leave the cell with `0` candidates.
5. Returns the resulting 81-element row-major grid tuple, guaranteeing every hint and walkthrough trace is locally sound.

---

## 2. Logical Solving Techniques Reference (All 17 `TechniqueName` Values)

Techniques are listed below in **exact solver priority order** as evaluated by `_find_human_step(state)` in `src/sudoku_engine/logical_solver.py` (with `FALLBACK_SEARCH` invoked only when `_find_human_step` returns `None`).

> **Note on priority order vs. enum order:** `NAKED_CAGE_SUBSET` and `CAGE_SPLITTING` both carry weight `36` (`expert` tier). In `_find_human_step`, `_find_naked_cage_subset` is checked immediately before `_find_cage_splitting` (even though `CAGE_SPLITTING` precedes `NAKED_CAGE_SUBSET` in the `TechniqueName` enum definition).

| Priority | `TechniqueName` (`value`) | Scope | Action | Weight | Tier |
| :---: | --- | --- | --- | :---: | --- |
| 1 | `SINGLE_CELL_CAGE` (`single_cell_cage`) | Killer | Placement | 1 | `easy` |
| 2 | `NAKED_SINGLE` (`naked_single`) | Classic & Killer | Placement | 2 | `easy` |
| 3 | `CAGE_LAST_CELL` (`cage_last_cell`) | Killer | Placement | 3 | `easy` |
| 4 | `HIDDEN_SINGLE` (`hidden_single`) | Classic & Killer | Placement | 4 | `easy` |
| 5 | `UNIQUE_CAGE_COMBINATION` (`unique_cage_combination`) | Killer | Elimination | 6 | `medium` |
| 6 | `RULE_OF_45` (`rule_of_45`) | Killer | Placement / Elimination | 8 | `medium` |
| 7 | `CAGE_COMBINATION_PRUNING` (`cage_combination_pruning`) | Killer | Elimination | 10 | `medium` |
| 8 | `POINTING_PAIR` (`pointing_pair`) | Classic & Killer | Elimination | 12 | `medium` |
| 9 | `BOX_LINE_REDUCTION` (`box_line_reduction`) | Classic & Killer | Elimination | 14 | `medium` |
| 10 | `NAKED_PAIR` (`naked_pair`) | Classic & Killer | Elimination | 18 | `hard` |
| 11 | `NAKED_TRIPLE` (`naked_triple`) | Classic & Killer | Elimination | 22 | `hard` |
| 12 | `HIDDEN_PAIR` (`hidden_pair`) | Classic & Killer | Elimination | 26 | `hard` |
| 13 | `HIDDEN_TRIPLE` (`hidden_triple`) | Classic & Killer | Elimination | 30 | `hard` |
| 14 | `NAKED_CAGE_SUBSET` (`naked_cage_subset`) | Killer | Elimination | 36 | `expert` |
| 15 | `CAGE_SPLITTING` (`cage_splitting`) | Killer | Elimination | 36 | `expert` |
| 16 | `X_WING` (`x_wing`) | Classic & Killer | Elimination | 45 | `expert` |
| 17 | `FALLBACK_SEARCH` (`fallback_search`) | Classic & Killer | Placement | 80 | `diabolical` |

### Technique Descriptions

1. **Single-Cell Cage (`SINGLE_CELL_CAGE`)** — A 1-cell Killer cage directly places its `target_sum` into its lone empty cell.
2. **Naked Single (`NAKED_SINGLE`)** — An empty cell with exactly one remaining candidate bit (`cand_mask.bit_count() == 1`) places that digit. Respects all active classic, Killer, and modifier peers.
3. **Cage Last Cell (`CAGE_LAST_CELL`)** — A multi-cell Killer cage (`len >= 2`) with exactly one empty cell remaining places `target_sum - placed_sum` into that cell.
4. **Hidden Single (`HIDDEN_SINGLE`)** — Scans every active 9-cell house in `state.named_houses` (27 classic rows/columns/boxes plus any modifier houses such as main diagonal and anti-diagonal). If an unplaced digit can occupy only one empty cell in a house, places it there.
5. **Unique Cage Combination (`UNIQUE_CAGE_COMBINATION`)** — For a Killer cage with $\ge 2$ empty cells, queries `get_cage_combination_masks(len(empty_cells), rem_sum, forbidden_mask=placed_mask)`. When exactly one digit combination exists, eliminates all digits outside that combination from every empty cell in the cage.
6. **Rule of 45 (`RULE_OF_45`)** — Operates over derived `state.virtual_cages` (distinct from real cages) in two passes:
   - *Pass 1 (direct placement)*: any virtual cage with 1 empty cell remaining places `vc.target_sum - placed_sum`.
   - *Pass 2 (combination restriction)*: any `is_distinct=True` virtual cage with `2..4` (`_MAX_RULE45_COMBO_SIZE = 4`) empty cells computes the union of combinations feasible under current cell candidates and eliminates all digits outside that union.
7. **Cage Combination Pruning (`CAGE_COMBINATION_PRUNING`)** — For a Killer cage with $\ge 2$ empty cells, filters `get_cage_combination_masks` to combinations whose digits are covered by the cage's candidate union and intersect every empty cell's candidates, then eliminates digits absent from all surviving combinations.
8. **Pointing Pair / Triple (`POINTING_PAIR`)** — *Locked Candidates Type 1*: when all 2 or 3 candidate positions for a digit inside a 3×3 box lie on a single row or single column, eliminates that digit from all other empty cells in that row or column outside the box.
9. **Box-Line Reduction (`BOX_LINE_REDUCTION`)** — *Locked Candidates Type 2*: when all 2 or 3 candidate positions for a digit along a row or column lie inside a single 3×3 box, eliminates that digit from all other empty cells in that box outside the line.
10. **Naked Pair (`NAKED_PAIR`)** — In any active house in `state.named_houses`, two empty cells whose candidate union has size 2 eliminate those two digits from all other empty cells in the house.
11. **Naked Triple (`NAKED_TRIPLE`)** — In any active house in `state.named_houses`, three empty cells (each with 2–3 candidates) whose candidate union has size 3 eliminate those three digits from all other empty cells in the house.
12. **Hidden Pair (`HIDDEN_PAIR`)** — In any active house in `state.named_houses`, two digits that each appear in 2 cells and share the exact same 2 cells eliminate all other candidates from those 2 cells.
13. **Hidden Triple (`HIDDEN_TRIPLE`)** — In any active house in `state.named_houses`, three digits that each appear in 2–3 cells and whose position union has size 3 eliminate all other candidates from those 3 cells.
14. **Naked Cage Subset (`NAKED_CAGE_SUBSET`)** — Inside a Killer cage, finds a subset of `size` empty cells (`2 <= size <= min(4, len(empty_cells))`, `_MAX_CAGE_SUBSET_SIZE = 4`) whose candidate union has size `size`. Eliminates those digits from all other empty cells in the cage *and* from any shared row, column, 3×3 box, or extra modifier house containing the entire subset.
15. **Cage Splitting (`CAGE_SPLITTING`)** — Partitions a Killer cage's empty cells into `part_a` and `part_b` across three passes to prune incompatible candidates on both sides:
    - *Pass 1 (Rule-of-45 sub-cage split)*: a virtual cage strictly contained within a real cage fixes `sub_sum_a` and `sub_sum_b`, retaining only disjoint `(mask_a, mask_b)` combination pairs.
    - *Pass 2 (locked $k$-for-$k$ sub-sum)*: a subset `part_a` of `2..min(4, len-1)` empty cells whose candidate union has size `subset_size` locks its sub-sum, restricting `part_b`.
    - *Pass 3 (general small-domain split)*: evaluates subsets `part_a` of `1..min(4, len-1)` empty cells where either `union_a.bit_count() <= subset_size + 1` or the candidate-count product is $\le 16$ (`_MAX_SPLIT_CAND_PRODUCT = 16`), pruning any candidate in `part_a` or `part_b` not supported by a valid complementary sum.
16. **X-Wing (`X_WING`)** — Classic fish pattern:
    - *Row-based*: two rows where a digit appears in the exact same two columns eliminate that digit from all other cells in those two columns.
    - *Column-based*: two columns where a digit appears in the exact same two rows eliminate that digit from all other cells in those two rows.
17. **Exact Search Fallback (`FALLBACK_SEARCH`)** — Invoked only when all 16 human techniques stall and `allow_fallback=True`. Uses `solve_puzzle(..., max_solutions=1)` to place the forced digit on the MRV empty cell (tie-broken by flat index), marking `used_backtracking=True`.

---

## 3. 5-Tier Deterministic Difficulty Grading (`src/sudoku_engine/grading.py`)

`grade_puzzle(puzzle, *, timeout_seconds=5.0) -> DifficultyReport` produces a deterministic difficulty classification and numeric score for any uniquely solvable Classic or Killer puzzle (with or without variant modifiers).

### Grading Pipeline & Error Contracts
1. **Structural validation**: calls `assert_valid_puzzle(puzzle)` (raises `PuzzleValidationError` on invalid geometry/givens/cages).
2. **Uniqueness proof**: calls `solve_puzzle(puzzle, max_solutions=2, timeout_seconds=timeout_seconds)`:
   - `UNSOLVABLE` → raises `UnsolvablePuzzleError`.
   - `SOLVED_MULTIPLE` → raises `NonUniquePuzzleError`.
   - `TIMEOUT` → raises `SolverTimeoutError`.
3. **Logical solve**: calls `solve_logically(puzzle, allow_fallback=True, timeout_seconds=remaining_seconds)`. If the remaining budget expires before completion, raises `SolverTimeoutError`.
4. **Scoring & classification**: tallies applied techniques in `TechniqueName` order, computes `score = _compute_score(...)`, classifies `tier = _classify_score(...)`, and returns a `DifficultyReport`.

### Tier Thresholds & Base Scores

| `DifficultyTier` (`value`) | `_TIER_BASE_SCORE` | Classification Rule (`_classify_score`) | Techniques Mapped to Tier (`_TECHNIQUE_TIER`) |
| --- | :---: | --- | --- |
| `EASY` (`"easy"`) | `0` | `score < 500` and `not required_backtracking` | `SINGLE_CELL_CAGE` (1), `NAKED_SINGLE` (2), `CAGE_LAST_CELL` (3), `HIDDEN_SINGLE` (4) |
| `MEDIUM` (`"medium"`) | `500` | `500 <= score < 1500` | `UNIQUE_CAGE_COMBINATION` (6), `RULE_OF_45` (8), `CAGE_COMBINATION_PRUNING` (10), `POINTING_PAIR` (12), `BOX_LINE_REDUCTION` (14) |
| `HARD` (`"hard"`) | `1500` | `1500 <= score < 2800` | `NAKED_PAIR` (18), `NAKED_TRIPLE` (22), `HIDDEN_PAIR` (26), `HIDDEN_TRIPLE` (30) |
| `EXPERT` (`"expert"`) | `2800` | `2800 <= score < 4500` | `CAGE_SPLITTING` (36), `NAKED_CAGE_SUBSET` (36), `X_WING` (45) |
| `DIABOLICAL` (`"diabolical"`) | `4500` | `score >= 4500` or `required_backtracking == True` | `FALLBACK_SEARCH` (80) |

### Exact Scoring Formula (`_compute_score`)

If `technique_counts` is empty (already-solved grid), `score = 0`. Otherwise:

$$\text{score} = \text{tier\_base}(\text{max\_tier}) + (\text{max\_weight} \times 5) + \sum_{t} \text{app\_score}(t, c_t) + (250 \times c_{\text{fallback}})$$

where:
- `max_tier`: highest tier in `_TECHNIQUE_TIER` among applied techniques, forced to `DifficultyTier.DIABOLICAL` whenever `required_backtracking=True`.
- `max_weight`: maximum `TECHNIQUE_WEIGHTS[t]` among applied techniques (`_MAX_WEIGHT_MULTIPLIER = 5`).
- `app_score(t, c)`: weighted step count with gentle diminishing returns past `_FULL_WEIGHT_STEP_CAP = 15` repetitions so repetitive singles cannot swamp higher complexity tiers:
  ```python
  full_count = min(count, 15)
  extra_count = max(0, count - 15)
  extra_weight = max(1, weight // 4)
  app_score = full_count * weight + extra_count * extra_weight
  ```
- `fallback_penalty`: `_FALLBACK_STEP_PENALTY = 250` multiplied by `technique_counts.get(TechniqueName.FALLBACK_SEARCH, 0)`.

### `DifficultyReport` Fields (`src/sudoku_engine/models.py`)

| Field | Type | Description |
| --- | --- | --- |
| `tier` | `DifficultyTier` | Classified difficulty tier (`easy`, `medium`, `hard`, `expert`, `diabolical`). |
| `score` | `int` | Deterministic non-negative integer difficulty score. |
| `technique_counts` | `dict[TechniqueName, int]` | Ordered mapping from each applied technique (count > 0) to its occurrence count. |
| `required_backtracking` | `bool` | `True` if at least one `FALLBACK_SEARCH` step was needed to finish. |
| `elapsed_ms` | `float` | Total grading wall-clock runtime (uniqueness check + logical solve) in milliseconds. |

---

## 4. Composable Variant Modifiers (`src/sudoku_engine/constraints.py`)

Any subset of `VariantModifier` rules can be attached to either a **Classic** or **Killer** `SudokuPuzzle` via `puzzle.modifiers: frozenset[VariantModifier]`.

### 4.1 `Constraint` Protocol

Every variant modifier is implemented by an immutable dataclass conforming to the `Constraint` protocol:

```python
class Constraint(Protocol):
    @property
    def modifier(self) -> VariantModifier: ...

    def peers_for(self, index: int) -> frozenset[int]: ...

    def extra_houses(self) -> tuple[tuple[int, ...], ...]: ...

    def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]: ...
```

- `modifier`: returns the `VariantModifier` enum member identifying this rule.
- `peers_for(index)`: validates `index` (strict integer in `0..80`, rejecting `bool`) and returns a `frozenset[int]` of flat cell indices that cannot share a digit with `index`.
- `extra_houses()`: returns any additional 9-cell uniqueness houses introduced by the constraint (empty tuple if peer-only).
- `validate_givens(grid)`: checks non-zero givens in an 81-element `grid` and returns a tuple of human-readable conflict messages (empty tuple when valid).

### 4.2 Built-In Implementations (`CONSTRAINT_REGISTRY`)

| `VariantModifier` (`value`) | Implementation Class | Extra Peers per Cell | Extra 9-Cell Houses | Given Validation Error Format |
| --- | --- | --- | --- | --- |
| `DIAGONAL` (`"diagonal"`) | `DiagonalConstraint` | 8 on one diagonal, 16 at center (`R5C5`, index 40), 0 off-diagonal | 2 (`MAIN_DIAGONAL`, `ANTI_DIAGONAL` → 29 total houses) | `"Duplicate digit {d} on main diagonal."` / `"... on anti-diagonal."` |
| `ANTI_KNIGHT` (`"anti_knight"`) | `AntiKnightConstraint` | Up to 8 cells at offsets `(±2, ±1)`, `(±1, ±2)` | 0 (peer-only) | `"Anti-knight conflict: duplicate digit {d} at {R}C{C} and {R}C{C}."` |
| `ANTI_KING` (`"anti_king"`) | `AntiKingConstraint` | Up to 8 cells at offsets `(±1, ±1)`, `(±1, 0)`, `(0, ±1)` | 0 (peer-only) | `"Anti-king conflict: duplicate digit {d} at {R}C{C} and {R}C{C}."` |

### 4.3 Dynamic Peer & House Composition with Classic and Killer Cages

- **`constraints_for_modifiers(modifiers)`**: validates membership in `CONSTRAINT_REGISTRY`, deduplicates, and returns constraints sorted by `modifier.value`.
- **`build_peer_table(modifiers)`**: cached via `@lru_cache(maxsize=16)` keyed on `frozenset[VariantModifier]`. When `modifiers` is empty, returns precomputed `CELL_PEERS` directly with zero allocation. Otherwise unions `CELL_PEER_SETS[index]` with `constraint.peers_for(index)` for every active constraint and excludes `index`.
- **`build_houses(modifiers)`**: cached via `@lru_cache(maxsize=16)` keyed on `frozenset[VariantModifier]`. Returns `ALL_HOUSES` (27 classic houses) directly when no constraint adds houses, or appends `constraint.extra_houses()` (e.g., 29 houses with `DIAGONAL`).
- **`validate_modifier_givens(grid, modifiers)`**: called automatically by `validate_puzzle()` so given clues violating any active modifier are rejected before solving.
- **Integration with Classic & Killer solvers**:
  - In `solver.py` (`_ExactSolver.__init__`): initializes `base_peers = build_peer_table(puzzle.modifiers)` and `houses = build_houses(puzzle.modifiers)`. For Killer puzzles, merges cage mates into `_extended_peers` on top of `base_peers`, and builds `_cell_house_mask` across all active houses so Hidden Singles and peer elimination enforce Classic, Killer, and all active modifiers simultaneously.
  - In `logical_solver.py` (`_build_state`): wires `build_peer_table(puzzle.modifiers)` into `state.peers` and `_build_named_houses(puzzle.modifiers)` into `state.named_houses` (labeling `MAIN_DIAGONAL` as `"main diagonal"`, `ANTI_DIAGONAL` as `"anti-diagonal"`, and any custom extra house as `"extra house N"`). As a result, Naked Singles, Hidden Singles, Naked/Hidden Subsets, and Naked Cage Subsets automatically reason over composed modifier rules alongside Killer cages.
  - In `is_valid_solution(puzzle, grid)`: verifies all houses in `build_houses(puzzle.modifiers)`, all peer pairs in `build_peer_table(puzzle.modifiers)`, and all Killer cage sums/distinctness.

### 4.4 Canonical SHA-256 Hash Distinctness (`src/sudoku_engine/validation.py`)

`canonical_puzzle_hash(puzzle)` (also exposed as `puzzle.canonical_hash()`) produces a deterministic 64-character lowercase SHA-256 hex digest over sorted compact JSON (`sort_keys=True, separators=(",", ":")`):

- Normalized cages (cells sorted ascending by `(row, col)`, cages sorted by `(cage.cells, cage.target_sum)`), `grid`, and `variant` are always included.
- When `puzzle.modifiers` is **non-empty**, `"modifiers"` is included as a sorted list of modifier value strings (e.g., `["anti_knight", "diagonal"]`).
- When `puzzle.modifiers` is **empty**, the `"modifiers"` key is omitted so legacy Classic and Killer hashes remain backward-compatible.

This guarantees two invariants:
1. **Order invariance**: `frozenset({DIAGONAL, ANTI_KNIGHT})` and `frozenset({ANTI_KNIGHT, DIAGONAL})` produce the exact same hash.
2. **Variant distinctness**: identical grids or cage layouts with different modifier sets (e.g., Classic vs. Classic + `diagonal` vs. Classic + `diagonal` + `anti_king`) always produce distinct hashes, preventing cache or database collisions.

---

## 5. Developer Extension Guide

### 5.1 Adding a New Logical Solving Technique

Follow these steps to add a new human-style technique (for example, `SWORDFISH` or `XY_WING`):

1. **Add the enum member in `src/sudoku_engine/models.py`**:
   Add the lowercase snake_case value to `TechniqueName` in approximate difficulty order:
   ```python
   class TechniqueName(StrEnum):
       ...
       X_WING = "x_wing"
       SWORDFISH = "swordfish"
       FALLBACK_SEARCH = "fallback_search"
   ```

2. **Assign a weight in `src/sudoku_engine/logical_solver.py`**:
   Add an entry to `TECHNIQUE_WEIGHTS` reflecting its relative difficulty (between `X_WING: 45` and `FALLBACK_SEARCH: 80`):
   ```python
   TECHNIQUE_WEIGHTS: dict[TechniqueName, int] = {
       ...
       TechniqueName.X_WING: 45,
       TechniqueName.SWORDFISH: 55,
       TechniqueName.FALLBACK_SEARCH: 80,
   }
   ```

3. **Implement the detector function in `src/sudoku_engine/logical_solver.py`**:
   - Signature: `def _find_swordfish(state: _SolverState) -> SolveStep | None:`
   - Always validate placements with `_is_placement_consistent(state, cell_idx, digit)` and filter candidate removals through `_collect_safe_eliminations(state, raw_elims)` so no empty cell can ever be left with zero candidates.
   - Return via `_make_placement_step(...)` or `_make_elimination_step(...)` with canonical `highlight_cells`, `highlight_cages`, and a clear human-readable `explanation`.
   - Use `state.named_houses` and `state.peers` (rather than hardcoded classic constants) whenever the technique generalizes to extra modifier houses/peers.

4. **Wire into `_find_human_step(state)` in `src/sudoku_engine/logical_solver.py`**:
   Insert the call at the exact priority slot corresponding to its difficulty weight (easiest → hardest):
   ```python
   step = _find_x_wing(state)
   if step is not None:
       return step

   return _find_swordfish(state)
   ```

5. **Map the technique tier in `src/sudoku_engine/grading.py`**:
   Add the new `TechniqueName` to `_TECHNIQUE_TIER`:
   ```python
   _TECHNIQUE_TIER: Final[dict[TechniqueName, DifficultyTier]] = {
       ...
       TechniqueName.SWORDFISH: DifficultyTier.EXPERT,
   }
   ```

6. **Add required unit tests**:
   - In `tests/sudoku_engine/test_logical_solver.py`:
     - **Positive detection**: construct a puzzle/board state where all easier techniques are exhausted and assert `get_next_hint` / `solve_logically` emits the new `TechniqueName` with expected `placements` or `eliminations`, `highlight_cells`, and non-empty `explanation`.
     - **Soundness & replay**: verify `replay_steps(puzzle, result.steps) == solve_puzzle(puzzle).solution` and `is_valid_solution(puzzle, result.final_grid)`.
     - **Negative / edge case**: verify the detector returns `None` when no valid elimination exists and never wipes out a cell's last candidate.
   - In `tests/sudoku_engine/test_grading.py`:
     - Verify every `TechniqueName` has entries in both `TECHNIQUE_WEIGHTS` and `_TECHNIQUE_TIER`.
     - Verify a puzzle requiring the new technique grades into the expected `DifficultyTier` with deterministic `score`.

---

### 5.2 Adding a New Composable `VariantModifier` / `Constraint`

Follow these steps to add a new composable rule modifier (for example, `DISJOINT_GROUPS` or `NON_CONSECUTIVE`):

1. **Add the enum value in `src/sudoku_engine/constraints.py`**:
   ```python
   class VariantModifier(StrEnum):
       DIAGONAL = "diagonal"
       ANTI_KNIGHT = "anti_knight"
       ANTI_KING = "anti_king"
       DISJOINT_GROUPS = "disjoint_groups"
   ```

2. **Precompute geometry & implement the `Constraint` class in `src/sudoku_engine/constraints.py`**:
   - Precompute peer `frozenset[int]` tuples (and any 9-cell house tuples) at module import time for $O(1)$ runtime lookups.
   - Implement an immutable `@dataclass(frozen=True, slots=True)` class satisfying the `Constraint` protocol:
     ```python
     @dataclass(frozen=True, slots=True)
     class DisjointGroupsConstraint:
         modifier: VariantModifier = VariantModifier.DISJOINT_GROUPS

         def peers_for(self, index: int) -> frozenset[int]:
             _validate_cell_index(index)
             return _DISJOINT_GROUP_PEERS[index]

         def extra_houses(self) -> tuple[tuple[int, ...], ...]:
             return _DISJOINT_GROUP_HOUSES

         def validate_givens(self, grid: Sequence[int]) -> tuple[str, ...]:
             ...
     ```
   - Register the singleton instance in `CONSTRAINT_REGISTRY` and add the class name to `__all__` in `constraints.py`.

3. **Re-export in `src/sudoku_engine/__init__.py`**:
   Import the new constraint class from `sudoku_engine.constraints` and add it to `__all__`.

4. **Optional house naming in `src/sudoku_engine/logical_solver.py`**:
   If your constraint returns non-empty `extra_houses()`, add human-readable house names in `_build_named_houses(modifiers)` (otherwise they default to `"extra house 1"`, `"extra house 2"`, etc.).

5. **Verify automatic integration**:
   Because `SudokuPuzzle.from_dict`, `canonical_puzzle_hash`, `validate_puzzle`, `_ExactSolver`, `solve_logically`, `replay_steps`, and `is_valid_solution` all consume `VariantModifier`, `CONSTRAINT_REGISTRY`, `build_peer_table`, and `build_houses`, the new modifier automatically participates in validation, hashing, solving, hinting, and grading. If the modifier should also be selectable from the CLI or web UI, add it to the CLI flag choices (`src/sudoku_engine/cli.py`) and UI/API schemas where modifier lists are presented.

6. **Add required unit tests**:
   - In `tests/sudoku_engine/test_constraints.py`:
     - **Protocol & peer invariants**: verify `isinstance`/structural conformance, `peers_for(i)` rejects `bool`, `< 0`, and `>= 81` with `ValueError`, is non-reflexive (`i not in peers_for(i)`), and is symmetric (`j in peers_for(i)` iff `i in peers_for(j)`).
     - **House invariants**: verify each tuple in `extra_houses()` has 9 distinct indices in `0..80`.
     - **Given validation**: verify `validate_givens` returns `()` on valid boards and deterministic error messages on conflicting givens without duplicate reports.
     - **Composition**: verify `build_peer_table` and `build_houses` compose cleanly with existing modifiers (`DIAGONAL`, `ANTI_KNIGHT`, `ANTI_KING`) and with Killer cages.
     - **End-to-end solving & hashing**: verify `solve_puzzle`, `solve_logically`, `replay_steps`, and `is_valid_solution` enforce the new constraint, and that `canonical_puzzle_hash` differs from the unmodified puzzle while remaining invariant to modifier iteration order.
