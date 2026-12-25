"""Explicit-path artifact handoff for one Plan 42 qualification record.

Paths are always supplied by composition.  This module owns no directory,
catalog, index, or derivation from a content-addressed record reference.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from .performance_qualification import (
    CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES,
    CVPerformanceEnvironmentQualificationReadResult,
    CVPerformanceEnvironmentQualificationReadStatus,
    CVPerformanceEnvironmentQualificationRecord,
    canonical_performance_environment_qualification_bytes,
    decode_performance_environment_qualification_bytes,
    normalize_performance_environment_qualification_ref,
    read_performance_environment_qualification_path,
)


class CVPerformanceEnvironmentQualificationArtifactError(RuntimeError):
    """An immutable environment qualification could not be published."""


@dataclass(frozen=True, slots=True)
class CVPerformanceEnvironmentQualificationArtifactReceipt:
    path: Path
    record_ref: str
    file_sha256: str
    byte_size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path))
        object.__setattr__(
            self,
            "record_ref",
            normalize_performance_environment_qualification_ref(
                self.record_ref
            ),
        )
        digest = str(self.file_sha256 or "").strip().lower()
        if (
            not digest.startswith("sha256:")
            or len(digest) != len("sha256:") + 64
            or any(
                character not in "0123456789abcdef"
                for character in digest.removeprefix("sha256:")
            )
        ):
            raise ValueError(
                "file_sha256 must use canonical sha256:<64 lowercase hex>"
            )
        object.__setattr__(self, "file_sha256", digest)
        if (
            isinstance(self.byte_size, bool)
            or not isinstance(self.byte_size, int)
            or self.byte_size <= 0
            or self.byte_size
            > CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES
        ):
            raise ValueError(
                "environment qualification artifact size is invalid"
            )


def _receipt(
    path: Path,
    record_ref: str,
    payload: bytes,
) -> CVPerformanceEnvironmentQualificationArtifactReceipt:
    return CVPerformanceEnvironmentQualificationArtifactReceipt(
        path=path,
        record_ref=record_ref,
        file_sha256="sha256:" + hashlib.sha256(payload).hexdigest(),
        byte_size=len(payload),
    )


def publish_performance_environment_qualification(
    record: (
        CVPerformanceEnvironmentQualificationRecord | Mapping[str, Any]
    ),
    path: str | Path,
) -> CVPerformanceEnvironmentQualificationArtifactReceipt:
    """Atomically publish canonical bytes without replacing other content."""

    encoded = canonical_performance_environment_qualification_bytes(record)
    normalized = decode_performance_environment_qualification_bytes(encoded)
    target = Path(path)
    if not target.name:
        raise CVPerformanceEnvironmentQualificationArtifactError(
            "environment qualification destination must name a file"
        )
    try:
        if target.exists():
            existing = target.read_bytes()
            if existing != encoded:
                raise CVPerformanceEnvironmentQualificationArtifactError(
                    "environment qualification path contains other content"
                )
            readback = read_performance_environment_qualification_path(
                target,
                expected_ref=normalized.record_ref,
            )
            if (
                readback.status
                is not CVPerformanceEnvironmentQualificationReadStatus.AVAILABLE
            ):
                raise CVPerformanceEnvironmentQualificationArtifactError(
                    "existing environment qualification failed readback"
                )
            return _receipt(target, normalized.record_ref, existing)

        target.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            descriptor, raw_temporary_path = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
            )
            temporary_path = Path(raw_temporary_path)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if target.exists():
                existing = target.read_bytes()
                if existing != encoded:
                    raise CVPerformanceEnvironmentQualificationArtifactError(
                        "environment qualification was concurrently changed"
                    )
                return _receipt(
                    target,
                    normalized.record_ref,
                    existing,
                )
            os.replace(temporary_path, target)
            temporary_path = None
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

        persisted = target.read_bytes()
        if persisted != encoded:
            raise CVPerformanceEnvironmentQualificationArtifactError(
                "environment qualification byte readback mismatch"
            )
        decoded = decode_performance_environment_qualification_bytes(
            persisted
        )
        if decoded.record_ref != normalized.record_ref:
            raise CVPerformanceEnvironmentQualificationArtifactError(
                "environment qualification ref changed during publication"
            )
        return _receipt(target, decoded.record_ref, persisted)
    except CVPerformanceEnvironmentQualificationArtifactError:
        raise
    except OSError as exc:
        raise CVPerformanceEnvironmentQualificationArtifactError(
            f"environment qualification publication failed: {exc}"
        ) from exc


@dataclass(frozen=True, slots=True)
class SinglePerformanceEnvironmentQualificationArtifactReader:
    """Bind one expected qualification ref to one trusted explicit path."""

    record_ref: str
    path: Path

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "record_ref",
            normalize_performance_environment_qualification_ref(
                self.record_ref
            ),
        )
        object.__setattr__(self, "path", Path(self.path))

    def read_performance_environment_qualification(
        self,
        record_ref: str,
    ) -> CVPerformanceEnvironmentQualificationReadResult:
        requested = normalize_performance_environment_qualification_ref(
            record_ref
        )
        if requested != self.record_ref:
            return CVPerformanceEnvironmentQualificationReadResult(
                status=(
                    CVPerformanceEnvironmentQualificationReadStatus.UNAVAILABLE
                ),
                requested_ref=requested,
                issue_codes=(
                    "performance.environment_qualification_not_bound",
                ),
            )
        return read_performance_environment_qualification_path(
            self.path,
            expected_ref=self.record_ref,
        )


__all__ = [
    "CVPerformanceEnvironmentQualificationArtifactError",
    "CVPerformanceEnvironmentQualificationArtifactReceipt",
    "SinglePerformanceEnvironmentQualificationArtifactReader",
    "publish_performance_environment_qualification",
]
