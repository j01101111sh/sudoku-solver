"""OpenAPI 3.1.0 schema specification for the ``/api/v1/`` public JSON REST API."""

from __future__ import annotations

__all__ = ["build_openapi_schema"]


def build_openapi_schema() -> dict[str, object]:
    """Build the OpenAPI 3.1.0 specification dictionary for ``/api/v1/``.

    Returns:
        JSON-serializable OpenAPI 3.1.0 document covering all public v1
        endpoints, authentication schemes, rate-limit headers, and RFC 9457
        ``application/problem+json`` error schemas.
    """
    problem_ref = {"$ref": "#/components/schemas/ProblemDetails"}
    problem_content = {"application/problem+json": {"schema": problem_ref}}
    common_error_responses: dict[str, object] = {
        "400": {"description": "Bad Request", "content": problem_content},
        "401": {"description": "Invalid or revoked API key", "content": problem_content},
        "405": {"description": "Method Not Allowed", "content": problem_content},
        "413": {"description": "Payload Too Large (> 64 KiB)", "content": problem_content},
        "429": {
            "description": "Rate limit exceeded (Retry-After header set)",
            "content": problem_content,
        },
    }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Sudoku & Killer Sudoku Solver API",
            "version": "1.0.0",
            "description": (
                "Versioned public JSON REST API for solving, validating, hinting, "
                "generating Classic & Killer Sudoku puzzles, and querying Killer "
                "cage digit combinations. Errors follow RFC 9457 "
                "(application/problem+json)."
            ),
        },
        "servers": [
            {
                "url": "/api/v1",
                "description": "Version 1 Public JSON API",
            },
        ],
        "security": [
            {},
            {"BearerAuth": []},
            {"ApiKeyHeader": []},
        ],
        "paths": {
            "/solve/": {
                "post": {
                    "operationId": "solvePuzzle",
                    "summary": "Solve a Classic or Killer Sudoku puzzle",
                    "description": (
                        "Attempts a bounded synchronous fast-path solve (HTTP 200) "
                        "using Redis cache, PostgreSQL deduplication, or exact bitmask "
                        "solving. Long-running solves or force_async=true hand off to "
                        "a background job and return HTTP 202 with a status_url."
                    ),
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/SolveRequest"},
                            },
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Puzzle resolved synchronously or from cache",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/SolveResponse"},
                                },
                            },
                        },
                        "202": {
                            "description": "Puzzle queued for asynchronous solving",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/AsyncJobResponse"},
                                },
                            },
                        },
                        **common_error_responses,
                    },
                },
            },
            "/jobs/{job_token}/": {
                "get": {
                    "operationId": "getSolveJobStatus",
                    "summary": "Poll an asynchronous solve job",
                    "parameters": [
                        {
                            "name": "job_token",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                            "description": "Opaque job token returned by POST /api/v1/solve/.",
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Current job lifecycle status and result when succeeded",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/JobStatusResponse"},
                                },
                            },
                        },
                        "401": common_error_responses["401"],
                        "404": {"description": "Solve job not found", "content": problem_content},
                        "405": common_error_responses["405"],
                        "429": common_error_responses["429"],
                    },
                },
            },
            "/validate/": {
                "post": {
                    "operationId": "validatePuzzle",
                    "summary": "Validate a Classic or Killer Sudoku payload",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/PuzzleRequest"},
                            },
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Validation result with canonical hash when valid",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ValidateResponse"},
                                },
                            },
                        },
                        **common_error_responses,
                    },
                },
            },
            "/hints/": {
                "post": {
                    "operationId": "getNextHint",
                    "summary": "Compute the next human-style logical hint",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/HintRequest"},
                            },
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Next logical deduction step or solved indicator",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/HintResponse"},
                                },
                            },
                        },
                        **common_error_responses,
                    },
                },
            },
            "/killer/combinations/": {
                "get": {
                    "operationId": "getKillerCombinations",
                    "summary": "List valid Killer Sudoku cage digit combinations",
                    "parameters": [
                        {
                            "name": "size",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1, "maximum": 9},
                            "description": "Number of cells in the cage (1..9).",
                        },
                        {
                            "name": "sum",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1, "maximum": 45},
                            "description": "Target cage sum (1..45).",
                        },
                        {
                            "name": "include",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string"},
                            "description": "Comma-separated required digits (1..9).",
                        },
                        {
                            "name": "exclude",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string"},
                            "description": "Comma-separated excluded digits (1..9).",
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Matching Killer cage digit combinations",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/KillerCombinationsResponse",
                                    },
                                },
                            },
                        },
                        "400": common_error_responses["400"],
                        "401": common_error_responses["401"],
                        "405": common_error_responses["405"],
                        "429": common_error_responses["429"],
                    },
                },
            },
            "/generate/": {
                "post": {
                    "operationId": "generatePuzzle",
                    "summary": "Generate a uniquely solvable Classic or Killer Sudoku puzzle",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/GenerateRequest"},
                            },
                        },
                    },
                    "responses": {
                        "200": {
                            "description": (
                                "Generated puzzle, cages, difficulty score, and solution"
                            ),
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/GenerateResponse"},
                                },
                            },
                        },
                        "504": {
                            "description": "Generation budget exceeded",
                            "content": problem_content,
                        },
                        **common_error_responses,
                    },
                },
            },
            "/openapi.json": {
                "get": {
                    "operationId": "getOpenApiSchema",
                    "summary": "Download the OpenAPI 3.1.0 specification",
                    "responses": {
                        "200": {
                            "description": "OpenAPI 3.1.0 JSON document",
                            "content": {"application/json": {"schema": {"type": "object"}}},
                        },
                    },
                },
            },
        },
        "components": {
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "API key passed as 'Authorization: Bearer sk_...'.",
                },
                "ApiKeyHeader": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                    "description": "API key passed as 'X-API-Key: sk_...'.",
                },
            },
            "schemas": {
                "ProblemDetails": {
                    "type": "object",
                    "required": ["type", "title", "status", "detail"],
                    "properties": {
                        "type": {"type": "string", "format": "uri-reference"},
                        "title": {"type": "string"},
                        "status": {"type": "integer"},
                        "detail": {"type": "string"},
                        "errors": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                },
                "KillerCage": {
                    "type": "object",
                    "required": ["cells", "target_sum"],
                    "properties": {
                        "cells": {
                            "type": "array",
                            "items": {
                                "type": "array",
                                "items": {"type": "integer", "minimum": 0, "maximum": 8},
                                "minItems": 2,
                                "maxItems": 2,
                            },
                        },
                        "target_sum": {"type": "integer", "minimum": 1, "maximum": 45},
                    },
                },
                "PuzzleRequest": {
                    "type": "object",
                    "properties": {
                        "variant": {
                            "type": "string",
                            "enum": ["classic", "killer"],
                            "default": "classic",
                        },
                        "grid": {
                            "oneOf": [
                                {"type": "string", "minLength": 81, "maxLength": 81},
                                {
                                    "type": "array",
                                    "items": {"type": "integer", "minimum": 0, "maximum": 9},
                                    "minItems": 81,
                                    "maxItems": 81,
                                },
                            ],
                        },
                        "cages": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/KillerCage"},
                        },
                        "require_full_cage_coverage": {"type": "boolean", "default": True},
                    },
                },
                "SolveRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/PuzzleRequest"},
                        {
                            "type": "object",
                            "properties": {
                                "mode": {
                                    "type": "string",
                                    "enum": ["solve", "steps", "uniqueness"],
                                    "default": "solve",
                                },
                                "force_async": {"type": "boolean", "default": False},
                            },
                        },
                    ],
                },
                "SolveResponse": {
                    "type": "object",
                    "required": [
                        "slug",
                        "canonical_hash",
                        "source",
                        "solution_status",
                        "solution",
                        "second_solution",
                        "difficulty_tier",
                        "difficulty_score",
                        "steps",
                    ],
                    "properties": {
                        "slug": {"type": "string"},
                        "canonical_hash": {"type": "string"},
                        "source": {"type": "string", "enum": ["cache", "database", "sync"]},
                        "solution_status": {"type": "string"},
                        "solution": {"type": ["string", "null"]},
                        "second_solution": {"type": ["string", "null"]},
                        "difficulty_tier": {"type": ["string", "null"]},
                        "difficulty_score": {"type": ["integer", "null"]},
                        "steps": {"type": "array", "items": {"type": "object"}},
                    },
                },
                "AsyncJobResponse": {
                    "type": "object",
                    "required": ["status", "job_token", "status_url"],
                    "properties": {
                        "status": {"type": "string", "enum": ["pending"]},
                        "job_token": {"type": "string"},
                        "status_url": {"type": "string"},
                    },
                },
                "JobStatusResponse": {
                    "type": "object",
                    "required": [
                        "job_token",
                        "mode",
                        "status",
                        "is_terminal",
                        "duration_ms",
                        "error_message",
                    ],
                    "properties": {
                        "job_token": {"type": "string"},
                        "mode": {"type": "string"},
                        "status": {"type": "string"},
                        "is_terminal": {"type": "boolean"},
                        "duration_ms": {"type": ["number", "null"]},
                        "error_message": {"type": "string"},
                        "result": {"type": "object"},
                    },
                },
                "ValidateResponse": {
                    "type": "object",
                    "required": ["valid", "variant", "canonical_hash", "errors"],
                    "properties": {
                        "valid": {"type": "boolean"},
                        "variant": {"type": ["string", "null"]},
                        "canonical_hash": {"type": ["string", "null"]},
                        "errors": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "HintRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/PuzzleRequest"},
                        {
                            "type": "object",
                            "properties": {
                                "allow_fallback": {"type": "boolean", "default": True},
                            },
                        },
                    ],
                },
                "HintResponse": {
                    "type": "object",
                    "required": ["solved", "hint"],
                    "properties": {
                        "solved": {"type": "boolean"},
                        "hint": {"type": ["object", "null"]},
                        "technique": {"type": "string"},
                        "difficulty_weight": {"type": "integer"},
                        "placements": {"type": "array", "items": {"type": "object"}},
                        "eliminations": {"type": "array", "items": {"type": "object"}},
                        "highlight_cells": {"type": "array", "items": {"type": "array"}},
                        "highlight_cages": {"type": "array", "items": {"type": "integer"}},
                        "explanation": {"type": "string"},
                    },
                },
                "KillerCombinationsResponse": {
                    "type": "object",
                    "required": ["size", "sum", "include", "exclude", "count", "combinations"],
                    "properties": {
                        "size": {"type": "integer"},
                        "sum": {"type": "integer"},
                        "include": {"type": "array", "items": {"type": "integer"}},
                        "exclude": {"type": "array", "items": {"type": "integer"}},
                        "count": {"type": "integer"},
                        "combinations": {
                            "type": "array",
                            "items": {
                                "type": "array",
                                "items": {"type": "integer"},
                            },
                        },
                    },
                },
                "GenerateRequest": {
                    "type": "object",
                    "properties": {
                        "variant": {
                            "type": "string",
                            "enum": ["classic", "killer"],
                            "default": "classic",
                        },
                        "difficulty": {
                            "type": "string",
                            "enum": ["easy", "medium", "hard", "expert", "diabolical"],
                            "default": "medium",
                        },
                        "symmetric": {"type": "boolean", "default": True},
                        "seed": {"type": ["integer", "null"]},
                    },
                },
                "GenerateResponse": {
                    "type": "object",
                    "required": [
                        "variant",
                        "difficulty",
                        "difficulty_score",
                        "grid",
                        "cages",
                        "canonical_hash",
                        "solution",
                    ],
                    "properties": {
                        "variant": {"type": "string"},
                        "difficulty": {"type": "string"},
                        "difficulty_score": {"type": "integer"},
                        "grid": {"type": "string"},
                        "cages": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/KillerCage"},
                        },
                        "canonical_hash": {"type": "string"},
                        "solution": {"type": "string"},
                    },
                },
            },
        },
    }
