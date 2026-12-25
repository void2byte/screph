"""Diagnostic helpers for semantic selection commands."""

from __future__ import annotations

from typing import Any


def diagnostic(
    code: str,
    message: str = "",
    *,
    severity: str = "warning",
    **payload: Any,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "code": str(code or "selection_semantics.unknown"),
        "severity": str(severity or "warning"),
        "message": str(message or ""),
    }
    for key, value in payload.items():
        if value is not None:
            result[str(key)] = value
    return result


def error(code: str, message: str = "", **payload: Any) -> dict[str, Any]:
    return diagnostic(code, message, severity="error", **payload)


def warning(code: str, message: str = "", **payload: Any) -> dict[str, Any]:
    return diagnostic(code, message, severity="warning", **payload)


def info(code: str, message: str = "", **payload: Any) -> dict[str, Any]:
    return diagnostic(code, message, severity="info", **payload)
