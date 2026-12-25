"""Content verification contracts for durable Capture media revisions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import os
from pathlib import Path
from typing import Callable


class SourceVerificationLevel(str, Enum):
    METADATA = "metadata"
    CONTENT_SHA256 = "content_sha256"


class FingerprintCancelledError(RuntimeError):
    pass


class SourceChangedDuringFingerprintError(RuntimeError):
    """The source no longer represents the snapshot whose bytes were hashed."""


def _stat_identity(stat: os.stat_result) -> tuple[int, ...]:
    identity = stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
    # Windows stat/fstat disagree on deprecated ctime semantics in Python 3.12.
    # POSIX ctime still provides an additional metadata-change guard.
    return identity if os.name == "nt" else (*identity, stat.st_ctime_ns)


def _require_unchanged(source: Path, expected: os.stat_result) -> None:
    try:
        current = source.stat()
    except FileNotFoundError as exc:
        raise SourceChangedDuringFingerprintError(
            f"Source disappeared during fingerprinting: {source}"
        ) from exc
    if _stat_identity(current) != _stat_identity(expected):
        raise SourceChangedDuringFingerprintError(
            f"Source changed during fingerprinting: {source}"
        )


@dataclass(frozen=True, slots=True)
class SourceFingerprint:
    algorithm: str
    digest: str
    size_bytes: int
    modified_ns: int
    verification_level: SourceVerificationLevel

    def __post_init__(self) -> None:
        if not isinstance(self.verification_level, SourceVerificationLevel):
            raise ValueError("Source fingerprint verification level must be canonical.")
        if not self.algorithm.strip() or not self.digest.strip():
            raise ValueError("Source fingerprint algorithm and digest are required.")
        if self.size_bytes < 0 or self.modified_ns < 0:
            raise ValueError("Source fingerprint sizes/timestamps must be non-negative.")

    def matches(self, other: "SourceFingerprint") -> bool:
        if (
            self.algorithm != other.algorithm
            or self.verification_level != other.verification_level
        ):
            return False
        if self.verification_level is SourceVerificationLevel.CONTENT_SHA256:
            return self.digest == other.digest and self.size_bytes == other.size_bytes
        return (
            self.size_bytes == other.size_bytes
            and self.modified_ns == other.modified_ns
        )


def fingerprint_file(
    path: str | Path,
    *,
    verification_level: SourceVerificationLevel = SourceVerificationLevel.CONTENT_SHA256,
    chunk_size: int = 1024 * 1024,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SourceFingerprint:
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("Fingerprint chunk_size must be positive.")
    verification_level = SourceVerificationLevel(verification_level)
    source = Path(path)
    if is_cancelled is not None and is_cancelled():
        raise FingerprintCancelledError(f"Source fingerprint cancelled: {source}")
    if not source.is_file():
        raise FileNotFoundError(f"Source file is unavailable: {source}")
    stat = source.stat()
    if verification_level is SourceVerificationLevel.METADATA:
        digest = f"size:{stat.st_size}:mtime:{stat.st_mtime_ns}"
        algorithm = "file_metadata_v1"
    else:
        hasher = sha256()
        processed = 0
        with source.open("rb") as stream:
            if _stat_identity(os.fstat(stream.fileno())) != _stat_identity(stat):
                raise SourceChangedDuringFingerprintError(
                    f"Source changed before fingerprinting: {source}"
                )
            while True:
                if is_cancelled is not None and is_cancelled():
                    raise FingerprintCancelledError(
                        f"Source fingerprint cancelled: {source}"
                    )
                chunk = stream.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
                processed += len(chunk)
                if processed > stat.st_size:
                    raise SourceChangedDuringFingerprintError(
                        f"Source grew during fingerprinting: {source}"
                    )
                if progress is not None:
                    progress(processed, stat.st_size)
            if (
                processed != stat.st_size
                or _stat_identity(os.fstat(stream.fileno())) != _stat_identity(stat)
            ):
                raise SourceChangedDuringFingerprintError(
                    f"Source changed during fingerprinting: {source}"
                )
        _require_unchanged(source, stat)
        digest = hasher.hexdigest()
        algorithm = "sha256"
    return SourceFingerprint(
        algorithm=algorithm,
        digest=digest,
        size_bytes=stat.st_size,
        modified_ns=stat.st_mtime_ns,
        verification_level=verification_level,
    )


def fingerprint_folder_members(
    paths: tuple[str | Path, ...] | list[str | Path],
    *,
    root: str | Path | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SourceFingerprint:
    members = tuple(Path(path).resolve() for path in paths)
    if not members:
        raise ValueError("Folder source fingerprint requires at least one member.")
    for member in members:
        if not member.is_file():
            raise FileNotFoundError(f"Folder source member is unavailable: {member}")
    base = Path(root).resolve() if root is not None else None
    if len(set(members)) != len(members):
        raise ValueError("Folder source fingerprint contains duplicate members.")
    if base is not None and any(not member.is_relative_to(base) for member in members):
        raise ValueError("Folder source fingerprint member is outside its root.")
    snapshots = {member: member.stat() for member in members}
    total = sum(stat.st_size for stat in snapshots.values())
    processed_before = 0
    aggregate = sha256()
    latest_modified = 0
    for member in sorted(members, key=lambda value: str(value.resolve()).casefold()):
        if is_cancelled is not None and is_cancelled():
            raise FingerprintCancelledError("Folder source fingerprint cancelled.")
        resolved = member.resolve()
        identity = str(resolved.relative_to(base)) if base is not None else str(resolved)
        fingerprint = fingerprint_file(
            resolved,
            is_cancelled=is_cancelled,
            progress=(
                (lambda done, _size, offset=processed_before: progress(offset + done, total))
                if progress is not None
                else None
            ),
        )
        aggregate.update(identity.replace("\\", "/").encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(fingerprint.digest.encode("ascii"))
        aggregate.update(b"\0")
        processed_before += fingerprint.size_bytes
        latest_modified = max(latest_modified, fingerprint.modified_ns)
    # A previously hashed member may change while later members are read.
    for member, stat in snapshots.items():
        _require_unchanged(member, stat)
    return SourceFingerprint(
        "folder_members_sha256_v1",
        aggregate.hexdigest(),
        total,
        latest_modified,
        SourceVerificationLevel.CONTENT_SHA256,
    )


@dataclass(frozen=True, slots=True)
class RelinkValidation:
    accepted: bool
    reason: str
    fingerprint: SourceFingerprint


def validate_relink(
    expected: SourceFingerprint,
    candidate_path: str | Path,
) -> RelinkValidation:
    actual = fingerprint_file(
        candidate_path,
        verification_level=expected.verification_level,
    )
    if expected.matches(actual):
        return RelinkValidation(True, "verified_content_match", actual)
    return RelinkValidation(False, "source_content_mismatch", actual)


__all__ = [
    "FingerprintCancelledError",
    "SourceChangedDuringFingerprintError",
    "RelinkValidation",
    "SourceFingerprint",
    "SourceVerificationLevel",
    "fingerprint_file",
    "fingerprint_folder_members",
    "validate_relink",
]
