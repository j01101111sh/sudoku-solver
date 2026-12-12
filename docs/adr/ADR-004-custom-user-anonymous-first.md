# ADR-004: Custom `User` Model & Anonymous-First Persistence Strategy

- **Status**: Accepted
- **Date**: 2026-12-12
- **Deciders**: Core Architecture Team

## Context

Most visitors to a Sudoku & Killer Sudoku solver want immediate utility: paste or draw a puzzle, click **Solve** or **Next Hint**, play today's Daily Challenge, or share a puzzle link (`/p/<slug>/`) without creating an account. Requiring authentication up front creates unnecessary friction and hurts adoption.

At the same time, returning users benefit from optional accounts to bookmark puzzles (`SavedPuzzle`), track solve statistics across devices (`SolveAttempt`), and issue revocable `/api/v1/` API keys (`APIKey`). Django strongly recommends declaring a custom `AUTH_USER_MODEL` before the first migration so user schema extensions never require painful mid-project table rewrites.

## Decision

1. **Declare a custom `User` model from day one (`accounts.User`)**:
   - `src/accounts/models.py` defines `class User(AbstractUser): ...`, configured via `AUTH_USER_MODEL = "accounts.User"` in `src/config/settings/base.py`.
   - All foreign keys across `puzzles` and `api` reference `settings.AUTH_USER_MODEL`.
2. **Design core domain tables as anonymous-first (`src/puzzles/models.py`)**:
   - **`Puzzle`**: Persisted independently of any user (`created_by` is `null=True, blank=True, on_delete=models.SET_NULL`). Puzzles are deduplicated by `canonical_hash` (64-char SHA-256 hex) and addressed publicly via cryptographically random URL-safe slugs (`secrets.token_urlsafe(8)`), preventing sequential ID enumeration.
   - **`SolveJob` & `OCRImportJob`**: Asynchronous worker jobs have no mandatory user foreign key and are polled via opaque, cryptographically random `job_token` values (`secrets.token_urlsafe(16)`).
   - **`SolveAttempt`**: Records completed play sessions and Daily Challenge finishes with nullable `user` (`on_delete=models.SET_NULL`) and an optional anonymous `session_token`, enabling seamless tracking for guests and signed-in players alike.
3. **Scope authenticated-only features cleanly to `accounts.User`**:
   - **`SavedPuzzle`**: Links `user` (`on_delete=models.CASCADE`) and `puzzle` (`on_delete=models.CASCADE`) with `UniqueConstraint(fields=["user", "puzzle"], name="unique_saved_puzzle_per_user")` and an optional custom `title`.
   - **`APIKey` (`src/api/models.py`)**: Owned by `user` (`on_delete=models.CASCADE`), storing only `key_prefix`, per-key `key_salt`, and salted SHA-256 `key_hash` (never plaintext) with constant-time `secrets.compare_digest` verification and instant `revoke()` support.

## Alternatives Considered

### 1. Use Django's default `auth.User`
- **Pros**: One fewer app (`accounts`) during initial scaffolding.
- **Cons**: Changing `AUTH_USER_MODEL` after initial migrations is officially unsupported in Django without complex manual migration surgery. Defining `accounts.User(AbstractUser)` immediately costs ~10 lines of code and preserves full future flexibility.

### 2. Require user accounts for solving, sharing, or Daily Challenges
- **Pros**: Simplifies ownership and per-user rate limiting.
- **Cons**: Creates a login wall that degrades user experience for casual solvers and breaks frictionless link sharing (`/p/<slug>/`). Sliding-window per-IP rate limiting in Redis already protects anonymous endpoints without requiring sign-up.

### 3. Store anonymous puzzles only in browser `localStorage`
- **Pros**: Zero database writes for anonymous users.
- **Cons**: Breaks shareable permalink URLs (`/p/<slug>/`), prevents cross-user canonical-hash solution deduplication in PostgreSQL, and cannot coordinate asynchronous RQ background solves (`SolveJob`).

## Consequences

### Positive
- **Zero-friction UX**: Solving, hinting, OCR importing, sharing, and playing Daily Challenges work immediately with no account required.
- **Future-proof auth schema**: `accounts.User` can add preferences, streaks, or profile fields via standard migrations without breaking foreign keys.
- **Strong privacy & deletion semantics**: Deleting a user account (`CASCADE` on `SavedPuzzle` and `APIKey`, `SET_NULL` on `Puzzle.created_by` and `SolveAttempt.user`) removes personal records without breaking shared puzzle permalinks or aggregate daily challenge integrity.

### Negative
- **Lifecycle cleanup required**: Anonymous `SolveJob` and `OCRImportJob` rows accumulate over time and require periodic pruning via `manage.py cleanup_stale_jobs` (see [docs/runbook.md](../runbook.md)).
- **Dual rate-limiting paths**: Endpoints must handle both anonymous IP-based buckets and authenticated `APIKey` / user buckets.
