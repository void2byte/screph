"""Typed results for secret-store reads."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class SecretReadStatus(str, Enum):
    FOUND = "found"
    MISSING = "missing"
    BACKEND_ERROR = "backend_error"


@dataclass(frozen=True)
class SecretReadResult:
    status: SecretReadStatus
    value: str = field(default="", repr=False)
    error: str = ""

    @classmethod
    def found(cls, value: str) -> "SecretReadResult":
        return cls(SecretReadStatus.FOUND, value=str(value))

    @classmethod
    def missing(cls) -> "SecretReadResult":
        return cls(SecretReadStatus.MISSING)

    @classmethod
    def backend_error(cls, error: object) -> "SecretReadResult":
        return cls(
            SecretReadStatus.BACKEND_ERROR,
            error=str(error or "Secret backend error"),
        )


class SecretBackendError(RuntimeError):
    """The configured secret backend could not determine secret state."""

    def __init__(self, key: str, detail: str = "") -> None:
        self.key = str(key or "").strip()
        self.detail = str(detail or "").strip()
        message = f"Secret backend failed for key {self.key!r}"
        if self.detail:
            message = f"{message}: {self.detail}"
        super().__init__(message)
