"""Explicit-path publication and reading for one Plan 40 record artifact.

This module deliberately does not derive paths from record refs and does not
own a directory, index, or store.  Composition may bind one trusted path to
one expected content-addressed record.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from .contracts import (
    CV_QUALITY_QUALIFICATION_MAX_BYTES,
    CVQualityQualificationRecord,
    CVQualityRecordReadResult,
    CVQualityRecordReadStatus,
    canonical_quality_record_bytes,
    decode_quality_record_bytes,
    normalize_quality_record_ref,
)


class CVQualityArtifactError(RuntimeError):
    """A quality record could not be published as an immutable artifact."""


@dataclass(frozen=True, slots=True)
class CVQualityArtifactReceipt:
    path: Path
    record_ref: str
    file_sha256: str
    byte_size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path))
        object.__setattr__(
            self,
            "record_ref",
            normalize_quality_record_ref(self.record_ref),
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
            or self.byte_size > CV_QUALITY_QUALIFICATION_MAX_BYTES
        ):
            raise ValueError(
                "quality artifact byte_size violates its bounded contract"
            )


def _receipt(
    path: Path,
    record_ref: str,
    payload: bytes,
) -> CVQualityArtifactReceipt:
    return CVQualityArtifactReceipt(
        path=path,
        record_ref=record_ref,
        file_sha256=(
            "sha256:" + hashlib.sha256(payload).hexdigest()
        ),
        byte_size=len(payload),
    )


def publish_quality_record(
    record: CVQualityQualificationRecord | Mapping[str, Any],
    path: str | Path,
) -> CVQualityArtifactReceipt:
    """Atomically publish canonical bytes without replacing other content."""

    encoded = canonical_quality_record_bytes(record)
    normalized = decode_quality_record_bytes(encoded)
    target = Path(path)
    if not target.name:
        raise CVQualityArtifactError(
            "quality artifact destination must name a file"
        )
    try:
        if target.exists():
            existing = target.read_bytes()
            if existing != encoded:
                raise CVQualityArtifactError(
                    "quality artifact path already contains different content"
                )
            readback = read_quality_record_path(
                target,
                expected_ref=normalized.record_ref,
            )
            if readback.status is not CVQualityRecordReadStatus.AVAILABLE:
                raise CVQualityArtifactError(
                    "existing quality artifact failed strict readback"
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
                    raise CVQualityArtifactError(
                        "quality artifact path was concurrently published "
                        "with different content"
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
            raise CVQualityArtifactError(
                "quality artifact strict byte readback mismatch"
            )
        decoded = decode_quality_record_bytes(persisted)
        if decoded.record_ref != normalized.record_ref:
            raise CVQualityArtifactError(
                "quality artifact record ref changed during publication"
            )
        return _receipt(target, decoded.record_ref, persisted)
    except CVQualityArtifactError:
        raise
    except OSError as exc:
        raise CVQualityArtifactError(
            f"quality artifact publication failed: {exc}"
        ) from exc


def read_quality_record_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVQualityRecordReadResult:
    """Read one explicit artifact and return fail-closed owner status."""

    requested_ref = normalize_quality_record_ref(expected_ref)
    target = Path(path)
    try:
        if not target.exists():
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.UNAVAILABLE,
                requested_ref=requested_ref,
                issue_codes=(
                    "quality.record_artifact_unavailable",
                ),
            )
        if not target.is_file():
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=("quality.record_artifact_read_failed",),
            )
        if target.stat().st_size > CV_QUALITY_QUALIFICATION_MAX_BYTES:
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=(
                    "quality.record_artifact_integrity_failed",
                ),
            )
        record = decode_quality_record_bytes(target.read_bytes())
        if record.record_ref != requested_ref:
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=("quality.record_ref_mismatch",),
            )
        return CVQualityRecordReadResult(
            status=CVQualityRecordReadStatus.AVAILABLE,
            requested_ref=requested_ref,
            record=record,
        )
    except OSError:
        return CVQualityRecordReadResult(
            status=CVQualityRecordReadStatus.FAILED,
            requested_ref=requested_ref,
            issue_codes=("quality.record_artifact_read_failed",),
        )
    except (TypeError, ValueError):
        return CVQualityRecordReadResult(
            status=CVQualityRecordReadStatus.FAILED,
            requested_ref=requested_ref,
            issue_codes=(
                "quality.record_artifact_integrity_failed",
            ),
        )


@dataclass(frozen=True, slots=True)
class SingleQualityRecordArtifactReader:
    """Bind one trusted explicit path to one expected record ref."""

    record_ref: str
    path: Path

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "record_ref",
            normalize_quality_record_ref(self.record_ref),
        )
        object.__setattr__(self, "path", Path(self.path))

    def read_quality_record(
        self,
        record_ref: str,
    ) -> CVQualityRecordReadResult:
        requested_ref = normalize_quality_record_ref(record_ref)
        if requested_ref != self.record_ref:
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.UNAVAILABLE,
                requested_ref=requested_ref,
                issue_codes=("quality.record_not_bound",),
            )
        return read_quality_record_path(
            self.path,
            expected_ref=self.record_ref,
        )


__all__ = [
    "CVQualityArtifactError",
    "CVQualityArtifactReceipt",
    "SingleQualityRecordArtifactReader",
    "publish_quality_record",
    "read_quality_record_path",
]
