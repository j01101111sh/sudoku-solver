# Security Policy

## Supported Versions

Security fixes and dependency updates are provided for the following release lines:

| Version | Supported |
| --- | --- |
| `1.x` | Yes |
| `< 1.0` | No |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues, pull requests, or discussions.

### Private Reporting Channels

1. **Preferred — GitHub Security Advisories**: Submit a private vulnerability report directly at
   <https://github.com/j01101111sh/sudoku-solver/security/advisories/new>.
2. **Fallback — Maintainer Contact**: If you are unable to use GitHub Security Advisories, contact the repository maintainer (`@j01101111sh`) privately via the contact details listed on their GitHub profile (<https://github.com/j01101111sh>).

### What to Include

To help us reproduce and resolve the issue quickly, please include:

- A clear description of the vulnerability and its potential impact.
- Step-by-step reproduction instructions, proof-of-concept request/payload, or affected file/endpoint paths.
- Environment details (commit SHA or release tag, Python/Django version, deployment configuration).
- Any suggested mitigations, if known.

### Response & Disclosure Timeline

| Milestone | Target SLA |
| --- | --- |
| Initial acknowledgement | Within **48 hours** |
| Triage & severity assessment | Within **5 business days** |
| Remediation plan / patch release | Prioritized by severity (Critical/High expedited) |
| Coordinated public disclosure | After a fix is released and users have had reasonable time to upgrade |

We will keep you updated throughout investigation and remediation, and we are happy to credit reporters in release notes upon request.

## Built-In Security Architecture

The Sudoku & Killer Sudoku Solver is built with defense-in-depth controls across the web tier, public API, background workers, container runtime, and CI pipeline.

### 1. Strict Django 6.0 Content Security Policy (CSP)

- Enforced via `django.middleware.csp.ContentSecurityPolicyMiddleware` and `django.template.context_processors.csp` (`csp_nonce`) configured in `src/config/settings/base.py`.
- Default policy restricts `default-src 'self'`, `script-src 'self' 'nonce-...'`, `style-src 'self' 'nonce-...'`, `img-src 'self' data:`, `font-src 'self'`, `connect-src 'self'`, `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, and `form-action 'self'`, with browser violation reporting to `/csp-report/`.
- Zero `unsafe-inline` or `unsafe-eval` in production templates and bundled TypeScript/Vite assets.

### 2. CSRF Protection, Transport Security & Cookie Hardening

- Django's `CsrfViewMiddleware` protects all state-changing browser endpoints.
- Production settings (`src/config/settings/prod.py`) enforce:
  - `DEBUG = False`, `VITE_DEV_MODE = False`, and a mandatory `DJANGO_SECRET_KEY` (startup fails with `ImproperlyConfigured` if unset).
  - HTTPS redirection (`SECURE_SSL_REDIRECT = True`, exempting only `/healthz/` and `/readyz/` probes) and proxy awareness (`SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`).
  - Secure, hardened cookies: `SESSION_COOKIE_SECURE = True`, `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE = "Lax"`, `CSRF_COOKIE_SECURE = True`, and `CSRF_COOKIE_SAMESITE = "Lax"`.
  - Strict security headers: 1-year HSTS (`SECURE_HSTS_SECONDS = 31536000`) with `includeSubDomains` and `preload`, `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"`, `SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"`, and `X_FRAME_OPTIONS = "DENY"`.
- Verified automatically on every CI run and container build with `python src/manage.py check --deploy --fail-level WARNING`.

### 3. API Key Authentication (`APIKey`)

- Public `/api/v1/` keys (`src/api/models.py`, `src/api/auth.py`) are generated using Python's `secrets` module (`sk_` prefix + `secrets.token_urlsafe(32)`).
- Plaintext keys are returned **once** at creation time and are never persisted. Only a lookup prefix, a per-key 16-byte random hex salt (`secrets.token_hex(16)`), and the salted SHA-256 hex digest (`SHA-256(f"{salt}:{raw_key}")`) are stored in PostgreSQL.
- Verification uses constant-time comparison (`secrets.compare_digest`), supports `Authorization: Bearer <key>` and `X-API-Key: <key>` headers, honors immediate revocation (`is_revoked`), and returns RFC 9457 `application/problem+json` errors on failure.

### 4. Rate Limiting & Payload Size Guards

- **Redis sliding-window rate limiting** (`src/puzzles/services/rate_limit.py`, `src/api/auth.py`) protects both web endpoints and `/api/v1/`:
  - Anonymous API callers default to **30 requests/minute** (`API_ANONYMOUS_RATE_LIMIT`).
  - Authenticated `APIKey` callers default to **120 requests/minute** (configurable per key).
  - Exceeded limits return HTTP `429 Too Many Requests` (`application/problem+json`) with `Retry-After`, `X-RateLimit-Limit`, and `X-RateLimit-Remaining` headers.
- **64 KiB payload guard**: JSON API and text-import endpoints reject request bodies exceeding **64 KiB** (`65,536` bytes) with HTTP `413 Payload Too Large` before parsing.

### 5. OCR Image Upload Hardening

- Handled by `src/puzzles/services/ocr_service.py` and `src/puzzles/tasks.py`:
  - **Magic-byte validation**: Inspects raw file signatures (PNG, JPEG, WebP only) and never trusts client filenames or `Content-Type` headers.
  - **5 MiB upload cap**: Rejects uploads larger than `5 * 1024 * 1024` bytes (`MAX_OCR_IMAGE_BYTES`) with HTTP `413`.
  - **EXIF & metadata stripping**: Pure-Python parsers strip `APP1`/`COM` segments from JPEG, `eXIf`/`tEXt`/`iTXt`/`zTXt` chunks from PNG, and `EXIF`/`XMP ` chunks from WebP before staging.
  - **Isolated staging & unconditional purge**: Sanitized uploads are written atomically (`O_CREAT | O_EXCL`, mode `0600`) using a `secrets.token_urlsafe(16)` filename and are **unconditionally deleted in a `finally` block** after worker extraction completes or fails.

### 6. Container, Runtime & Observability Hardening

- **Non-root container**: The multi-stage `Dockerfile` creates and switches to a dedicated system user `appuser` (UID/GID `10001`, `/usr/sbin/nologin`); CI asserts `id -u == 10001` on every build.
- **Read-only root filesystem**: `compose.prod.yaml` runs both `web` and `worker` services with `read_only: true`, an ephemeral `/tmp` tmpfs mount, `security_opt: [no-new-privileges:true]`, and `cap_drop: [ALL]`.
- **Log injection protection**: `RequestCorrelationMiddleware` (`src/config/middleware.py`) validates and sanitizes `X-Request-ID` headers (alphanumeric, `-`, `_`, max 64 chars) and sanitizes logged request metadata before emitting structured JSON logs.

### 7. Continuous Dependency Auditing

Every pull request and push to `main` runs automated vulnerability scans in `.github/workflows/ci.yml`:

- **Python**: `uv run --with pip-audit pip-audit --skip-editable --desc on`
- **Frontend**: `npm audit --audit-level=high`
