# Public REST API Developer Guide (`/api/v1/`)

The Sudoku & Killer Sudoku Solver exposes a versioned, stateless JSON REST API under `/api/v1/` for solving, validating, hinting, and generating Classic and Killer Sudoku puzzles, as well as querying Killer cage digit combinations.

- **Interactive API Reference**: [`/api/v1/docs/`](/api/v1/docs/) (strict CSP-compliant HTML documentation)
- **OpenAPI 3.1.0 Specification**: [`/api/v1/openapi.json`](/api/v1/openapi.json)
- **Media Types**: Requests and successful responses use `application/json`; all errors follow **RFC 9457 Problem Details** (`application/problem+json`).
- **CSRF**: All `/api/v1/` endpoints are stateless and CSRF-exempt.
- **Request Tracing**: Every response includes an `X-Request-ID` correlation header. You may supply your own `X-Request-ID` request header (1–64 characters matching `[A-Za-z0-9_-]`) to correlate client logs with server and background worker logs.

---

## Endpoints Overview

| Method | Path | Summary |
| :--- | :--- | :--- |
| `POST` | `/api/v1/solve/` | Solve a Classic or Killer Sudoku puzzle (`200 OK` fast path or `202 Accepted` async job). |
| `GET` | `/api/v1/jobs/<job_token>/` | Poll an asynchronous solve job's lifecycle status and final result. |
| `POST` | `/api/v1/validate/` | Structurally validate a Classic or Killer puzzle payload and compute its canonical hash. |
| `POST` | `/api/v1/hints/` | Compute the next human-style logical deduction hint for a board state. |
| `GET` | `/api/v1/killer/combinations/` | List valid Killer Sudoku cage digit combinations for a given cage size and sum. |
| `POST` | `/api/v1/generate/` | Generate a uniquely solvable Classic or Killer Sudoku puzzle on demand. |
| `GET` | `/api/v1/openapi.json` | Download the OpenAPI 3.1.0 JSON schema document. |
| `GET` | `/api/v1/docs/` | View the HTML API reference page. |

---

## Authentication & API Keys

Authentication is **optional** for all `/api/v1/` endpoints:

- **Anonymous callers** (no authentication header) are permitted under the anonymous rate-limit tier (**30 requests/minute** by default).
- **Authenticated callers** present a revocable `sk_...` API key to unlock a dedicated higher rate-limit tier (**120 requests/minute** by default, customizable per key).

### Passing an API Key

Supply your key using either of two HTTP headers:

1. **Bearer token** (checked first, case-insensitive `Bearer` scheme):
   ```http
   Authorization: Bearer sk_your_api_key_here
   ```
2. **Custom API key header**:
   ```http
   X-API-Key: sk_your_api_key_here
   ```

> **Note**: If either `Authorization` or `X-API-Key` is present on the request—even if empty or malformed—the server validates it and returns `401 Unauthorized` (`application/problem+json`) if the key is malformed, unknown, or revoked. It will **not** silently fall back to the anonymous tier.

### Provisioning & Revoking API Keys

API keys are modeled by `api.models.APIKey` (`src/api/models.py`). Plaintext keys are prefixed with `sk_` followed by 32 bytes of URL-safe entropy (`secrets.token_urlsafe(32)`). Only the 12-character `key_prefix`, a 16-byte random hex `key_salt`, and the salted SHA-256 digest (`key_hash`) are stored in PostgreSQL; verification uses constant-time comparison (`secrets.compare_digest`) and updates `last_used_at`.

#### Provisioning a Key

Create a key via Django's management shell (the plaintext `raw_key` is returned **once** and cannot be retrieved again):

```bash
uv run python src/manage.py shell -c '
from django.contrib.auth import get_user_model
from api.models import APIKey

User = get_user_model()
user = User.objects.get(username="alice")
api_key, raw_key = APIKey.create_for_user(
    user=user,
    name="CI Solver Integration",
    rate_limit_per_min=120,
)
print(f"Created key prefix={api_key.key_prefix}... raw_key={raw_key}")
'
```

#### Revoking a Key

Keys can be permanently revoked in two ways:

1. **Django Admin**: Navigate to `/admin/api/apikey/`, select one or more keys, and run the **"Revoke selected API keys"** bulk action (or set `is_revoked = True` on an individual record).
2. **Programmatically / Django Shell**:
   ```python
   from api.models import APIKey

   key = APIKey.objects.get(key_prefix="sk_AbCdEfGhI")
   key.revoke()  # Sets is_revoked=True and persists immediately
   ```

Revoked keys are rejected immediately with HTTP `401 Unauthorized`.

---

## Rate Limiting & Quota Headers

All six functional endpoints enforce a Redis-backed **60-second sliding-window** rate limit (`scope="api_v1"`, window configured by `RATE_LIMIT_WINDOW_SECONDS`, default `60`).

| Tier | Default Limit | Django Setting / Field | Redis Bucket Key |
| :--- | :--- | :--- | :--- |
| **Anonymous** | 30 req / min | `API_ANONYMOUS_RATE_LIMIT` (`30`) | Hashed `user:<hash>`, `session:<hash>`, or `ip:<hash>` (`X-Forwarded-For` first hop or `REMOTE_ADDR`) |
| **Authenticated (`APIKey`)** | 120 req / min | `APIKey.rate_limit_per_min` (default `120`) | `apikey:<pk>` |

### Response Headers

Every successful response (`200 OK` or `202 Accepted`) includes:

- `X-RateLimit-Limit`: Maximum permitted requests in the 60-second window for the caller's tier.
- `X-RateLimit-Remaining`: Remaining requests available in the current sliding window.

When the limit is exceeded, the API returns `429 Too Many Requests` (`application/problem+json`) with:

- `Retry-After`: Whole seconds until the oldest request in the sliding window expires (minimum `1`).
- `X-RateLimit-Limit`: Caller's configured per-minute limit.
- `X-RateLimit-Remaining`: `0`.

If Redis is temporarily unavailable, the rate limiter logs a structured warning and **fails open** so legitimate traffic is not blocked by cache outages.

---

## Payload Structure, Modifiers & Size Limits

### Request Payload Size Limit (`413 Payload Too Large`)

All `POST` JSON endpoints enforce a maximum request body size of **64 KiB** (`65,536` bytes, configurable via `MAX_PUZZLE_PAYLOAD_BYTES`). Both the declared `Content-Length` header and the actual body length are checked before JSON decoding. Oversized requests receive HTTP `413 Payload Too Large` (`https://sudoku-solver.dev/problems/payload-too-large`).

### Puzzle JSON Format

Endpoints that accept a puzzle (`POST /api/v1/solve/`, `POST /api/v1/validate/`, `POST /api/v1/hints/`) share the following schema:

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `variant` | `"classic" \| "killer"` | `"classic"` | Rule variant. |
| `grid` | `string` (81 chars) \| `int[81]` \| `int[9][9]` | Required for Classic; 81 zeros for Killer | Givens (`0` or `.` for empty cells, `1`–`9` for clues). Whitespace in strings is ignored. |
| `cages` | `array<KillerCage>` | `[]` | Required for `variant: "killer"`. Each cage has `cells` (array of `[row, col]` 0-indexed pairs or `{"row": r, "col": c}` objects) and `target_sum` (or alias `sum`, integer `1..45`). See [Killer Format](killer-format.md). |
| `require_full_cage_coverage` | `boolean` | `true` | For Killer puzzles, enforces that cages partition all 81 cells and sum to `405`. |
| `modifiers` | `array<string>` | `[]` | Optional composable rule modifiers applied alongside Classic or Killer rules (see below). |

### Composable Variant Modifiers (`modifiers`)

You may combine any subset of the following modifiers in the `modifiers` array on `/solve/`, `/validate/`, and `/hints/`:

| Modifier | Rule Enforced |
| :--- | :--- |
| `"diagonal"` | **X-Sudoku**: Both the main diagonal (`R1C1`–`R9C9`) and anti-diagonal (`R1C9`–`R9C1`) must each contain digits `1`–`9` without repetition. |
| `"anti_knight"` | **Anti-Knight**: Any two cells separated by a chess knight's move (`±1, ±2` or `±2, ±1`) cannot contain the same digit. |
| `"anti_king"` | **Anti-King**: Any two cells separated by a chess king's move (including diagonally adjacent cells) cannot contain the same digit. |

Example with modifiers:

```json
{
  "variant": "classic",
  "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
  "modifiers": ["diagonal", "anti_knight"]
}
```

---

## Synchronous vs. Asynchronous Solve Flow

`POST /api/v1/solve/` uses a hybrid sync/async dispatch pipeline (`src/puzzles/services/solver_service.py`) to return instant responses for easy/cached puzzles while protecting web workers from slow adversarial inputs:

1. **Redis Cache Hit (`source: "cache"`)** → Immediate `200 OK` if the cached payload (`puzzle:solve:v1:<canonical_hash>`, default TTL 3600s) satisfies the requested `mode`.
2. **PostgreSQL Hit (`source: "database"`)** → Immediate `200 OK` (and warms Redis) if a previously solved canonical `Puzzle` satisfies the requested `mode`.
3. **Bounded Synchronous Solve (`source: "sync"`)** → Unless `force_async: true`, runs the exact bitmask solver within `SOLVER_SYNC_BUDGET_SECONDS` (default **0.15 seconds**, searching up to 2 solutions to prove uniqueness). If it finishes within budget, persists to PostgreSQL, warms Redis, and returns `200 OK`.
4. **Asynchronous Handoff (`202 Accepted`)** → If the synchronous budget expires or `force_async: true` is passed on a cache/DB miss, creates a `SolveJob` (`status: "pending"`), enqueues `solve_puzzle_task` onto the RQ `solver` queue via `transaction.on_commit` (default worker timeout **15.0 seconds** via `SOLVER_TASK_TIMEOUT_SECONDS`), and returns:

```json
{
  "status": "pending",
  "job_token": "abc123XYZ...",
  "status_url": "/api/v1/jobs/abc123XYZ.../"
}
```

Poll `GET /api/v1/jobs/<job_token>/` until `is_terminal` is `true` (`status` is `"succeeded"`, `"failed"`, or `"timeout"`). When `status` is `"succeeded"`, the `result` object contains the full solve payload.

> **Tip**: Setting `"force_async": true` guarantees non-blocking handoff on cache/DB misses, which is useful for batch pipelines or requesting `"mode": "steps"` on hard Killer puzzles. Note that if a mode-compatible result is already in Redis or PostgreSQL, the API still returns `200 OK` immediately.

---

## RFC 9457 Error Format (`application/problem+json`)

All API errors return `Content-Type: application/problem+json` with standard RFC 9457 fields:

- `type`: URI reference identifying the problem category.
- `title`: Short human-readable summary.
- `status`: HTTP status code integer.
- `detail`: Human-readable explanation for this occurrence.
- `errors` *(optional)*: Array of granular validation or parameter error messages.

### Concrete Error Examples

#### `400 Bad Request` — Invalid Puzzle Payload

```http
HTTP/1.1 400 Bad Request
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/invalid-puzzle",
  "title": "Invalid Puzzle",
  "status": 400,
  "detail": "Puzzle payload failed structural validation.",
  "errors": [
    "Grid string must contain exactly 81 cells after stripping whitespace, got 12."
  ]
}
```

Other `400` problem types include `invalid-json`, `empty-payload`, `invalid-payload`, `invalid-request`, and `invalid-parameter`.

#### `401 Unauthorized` — Invalid or Revoked API Key

```http
HTTP/1.1 401 Unauthorized
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/invalid-api-key",
  "title": "Unauthorized",
  "status": 401,
  "detail": "Invalid or revoked API key."
}
```

#### `404 Not Found` — Unknown Solve Job Token

```http
HTTP/1.1 404 Not Found
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/job-not-found",
  "title": "Not Found",
  "status": 404,
  "detail": "Solve job was not found."
}
```

#### `405 Method Not Allowed` — Wrong HTTP Verb

```http
HTTP/1.1 405 Method Not Allowed
Allow: POST
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/method-not-allowed",
  "title": "Method Not Allowed",
  "status": 405,
  "detail": "This endpoint only accepts: POST."
}
```

#### `413 Payload Too Large` — Body Exceeds 64 KiB

```http
HTTP/1.1 413 Payload Too Large
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/payload-too-large",
  "title": "Payload Too Large",
  "status": 413,
  "detail": "Request payload exceeds the maximum size of 65536 bytes."
}
```

#### `429 Too Many Requests` — Sliding-Window Quota Exceeded

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 42
X-RateLimit-Limit: 30
X-RateLimit-Remaining: 0
Content-Type: application/problem+json
```
```json
{
  "type": "https://sudoku-solver.dev/problems/rate-limit-exceeded",
  "title": "Too Many Requests",
  "status": 429,
  "detail": "API rate limit of 30 requests per minute exceeded. Retry after 42 seconds."
}
```

#### `504 Gateway Timeout` — Generation Budget Exceeded

Returned by `POST /api/v1/generate/` if puzzle generation exceeds its internal solver time budget (`https://sudoku-solver.dev/problems/generation-timeout`).

---

## Endpoint Reference & Examples

All examples below assume `BASE_URL="http://localhost:8000"`. Replace `sk_your_api_key` with an active key or omit the `Authorization` header to use the anonymous tier.

### 1. `POST /api/v1/solve/`

Solve a Classic or Killer Sudoku puzzle synchronously (`200 OK`) or asynchronously (`202 Accepted`).

**Request Body**: `PuzzleRequest` fields plus:
- `mode` *(optional, default `"solve"`)*: `"solve"`, `"steps"` (includes human-style logical walkthrough steps and difficulty grading), or `"uniqueness"`.
- `force_async` *(optional, default `false`)*: When `true`, bypasses synchronous solving on cache/DB misses and enqueues a background job.

**`200 OK` Response Fields**: `slug`, `canonical_hash`, `source` (`"cache" | "database" | "sync"`), `solution_status` (`"solved_unique" | "solved_multiple" | "unsolvable" | "timeout"`), `solution`, `second_solution`, `difficulty_tier`, `difficulty_score`, `steps`.

**`202 Accepted` Response Fields**: `status` (`"pending"`), `job_token`, `status_url`.

#### `curl`

```bash
curl -sS -X POST "http://localhost:8000/api/v1/solve/" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk_your_api_key" \
  -d '{
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "mode": "steps",
    "force_async": false
  }'
```

#### Python (`urllib.request`)

```python
import json
import urllib.request

payload = {
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "mode": "steps",
    "force_async": False,
}
req = urllib.request.Request(
    "http://localhost:8000/api/v1/solve/",
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer sk_your_api_key",
    },
    method="POST",
)
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode("utf-8"))
    print(resp.status, data["solution_status"] if resp.status == 200 else data["status_url"])
```

---

### 2. `GET /api/v1/jobs/<job_token>/`

Poll an asynchronous solve job returned by `POST /api/v1/solve/`.

**`200 OK` Response Fields**:
- `job_token`: Opaque job identifier.
- `mode`: `"solve"`, `"steps"`, or `"uniqueness"`.
- `status`: `"pending"`, `"running"`, `"succeeded"`, `"failed"`, or `"timeout"`.
- `is_terminal`: `true` when `status` is `"succeeded"`, `"failed"`, or `"timeout"`.
- `duration_ms`: Worker solve duration in milliseconds (`null` until finished).
- `error_message`: Error detail string (empty `""` on success).
- `result` *(present only when `status == "succeeded"`)*: Object containing `slug`, `canonical_hash`, `solution_status`, `solution`, `second_solution`, `difficulty_tier`, `difficulty_score`, and `steps`.

#### `curl`

```bash
curl -sS "http://localhost:8000/api/v1/jobs/YOUR_JOB_TOKEN/" \
  -H "X-API-Key: sk_your_api_key"
```

#### Python (`urllib.request`)

```python
import json
import time
import urllib.request

job_token = "YOUR_JOB_TOKEN"
url = f"http://localhost:8000/api/v1/jobs/{job_token}/"

while True:
    req = urllib.request.Request(url, headers={"X-API-Key": "sk_your_api_key"})
    with urllib.request.urlopen(req) as resp:
        job = json.loads(resp.read().decode("utf-8"))
    if job["is_terminal"]:
        print(job["status"], job.get("result"))
        break
    time.sleep(0.5)
```

---

### 3. `POST /api/v1/validate/`

Structurally validate a Classic or Killer Sudoku payload (including any `modifiers`) without solving it. Well-formed JSON objects always return `200 OK` with `"valid": true` or `"valid": false` (malformed JSON or oversized bodies return `400` or `413`).

**`200 OK` Response Fields**: `valid` (`boolean`), `variant` (`string | null`), `canonical_hash` (`string | null`), `errors` (`array<string>`).

#### `curl`

```bash
curl -sS -X POST "http://localhost:8000/api/v1/validate/" \
  -H "Content-Type: application/json" \
  -d '{
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "modifiers": ["anti_king"]
  }'
```

#### Python (`urllib.request`)

```python
import json
import urllib.request

payload = {
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "modifiers": ["anti_king"],
}
req = urllib.request.Request(
    "http://localhost:8000/api/v1/validate/",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req) as resp:
    result = json.loads(resp.read().decode("utf-8"))
    print(result["valid"], result["canonical_hash"], result["errors"])
```

---

### 4. `POST /api/v1/hints/`

Compute the next human-style logical deduction hint for a Classic or Killer Sudoku board.

**Request Body**: `PuzzleRequest` fields plus:
- `allow_fallback` *(optional, default `true`)*: When `true`, allows a guided fallback search step if no pure human-style technique applies.

**`200 OK` Response Fields**:
- If the board is already filled: `{"hint": null, "solved": true}`.
- If no logical hint is available (e.g., `allow_fallback: false` on a hard puzzle): `{"hint": null, "solved": false}`.
- When a hint is found: `solved` (`false`), `hint` (nested step object), and the step fields spread at the top level: `technique`, `difficulty_weight`, `placements`, `eliminations`, `highlight_cells`, `highlight_cages`, and `explanation`.

#### `curl`

```bash
curl -sS -X POST "http://localhost:8000/api/v1/hints/" \
  -H "Content-Type: application/json" \
  -d '{
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "allow_fallback": true
  }'
```

#### Python (`urllib.request`)

```python
import json
import urllib.request

payload = {
    "variant": "classic",
    "grid": "530070000600195000098000060800060003400803001700020006060000280000419005000080079",
    "allow_fallback": True,
}
req = urllib.request.Request(
    "http://localhost:8000/api/v1/hints/",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode("utf-8"))
    if data["hint"]:
        print(data["technique"], "-", data["explanation"])
```

---

### 5. `GET /api/v1/killer/combinations/`

List all valid distinct-digit Killer Sudoku cage combinations for a target size and sum, with optional required (`include`) and forbidden (`exclude`) digit filters.

**Query Parameters**:
- `size` *(required)*: Integer cage cell count in `1..9`.
- `sum` *(required)*: Integer target cage sum in `1..45`.
- `include` *(optional)*: Comma-separated required digits in `1..9` (e.g., `include=1,3`).
- `exclude` *(optional)*: Comma-separated excluded digits in `1..9` (e.g., `exclude=9`).

**`200 OK` Response Fields**: `size`, `sum`, `include`, `exclude`, `count`, `combinations` (array of sorted digit arrays).

#### `curl`

```bash
curl -sS "http://localhost:8000/api/v1/killer/combinations/?size=3&sum=15&include=2&exclude=9"
```

#### Python (`urllib.request`)

```python
import json
import urllib.parse
import urllib.request

params = urllib.parse.urlencode({"size": 3, "sum": 15, "include": "2", "exclude": "9"})
url = f"http://localhost:8000/api/v1/killer/combinations/?{params}"

with urllib.request.urlopen(url) as resp:
    data = json.loads(resp.read().decode("utf-8"))
    print(f"{data['count']} combinations:", data["combinations"])
```

---

### 6. `POST /api/v1/generate/`

Generate a uniquely solvable Classic or Killer Sudoku puzzle on demand with verified difficulty grading.

**Request Body**:
- `variant` *(optional, default `"classic"`)*: `"classic"` or `"killer"`.
- `difficulty` *(optional, default `"medium"`)*: `"easy"`, `"medium"`, `"hard"`, `"expert"`, or `"diabolical"`.
- `symmetric` *(optional, default `true`)*: Boolean enabling 180-degree rotational symmetry for Classic puzzles.
- `seed` *(optional, default `null`)*: Integer RNG seed for deterministic generation.

**`200 OK` Response Fields**: `variant`, `difficulty`, `difficulty_score`, `grid` (81-char string), `cages` (array of `KillerCage` objects; empty for Classic), `canonical_hash`, `solution` (81-char string).

#### `curl`

```bash
curl -sS -X POST "http://localhost:8000/api/v1/generate/" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk_your_api_key" \
  -d '{
    "variant": "killer",
    "difficulty": "easy",
    "seed": 42
  }'
```

#### Python (`urllib.request`)

```python
import json
import urllib.request

payload = {
    "variant": "killer",
    "difficulty": "easy",
    "seed": 42,
}
req = urllib.request.Request(
    "http://localhost:8000/api/v1/generate/",
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer sk_your_api_key",
    },
    method="POST",
)
with urllib.request.urlopen(req) as resp:
    generated = json.loads(resp.read().decode("utf-8"))
    print(generated["variant"], generated["difficulty"], generated["canonical_hash"])
```
