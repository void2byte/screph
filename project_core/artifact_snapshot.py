"""Copy an exact transitive artifact closure between project stores."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .serialization import MAX_CANONICAL_JSON_BYTES, parse_canonical_json_bytes
from .storage import ArtifactStore
from .paths import validate_artifact_ref
from .validation import validate_sha256_digest


class ArtifactSnapshotError(RuntimeError):
    """An immutable dependency could not be captured exactly."""


@dataclass(frozen=True, slots=True)
class SnapshotArtifact:
    artifact_ref: str
    content_sha256: str
    size_bytes: int


class ArtifactSnapshotCollector:
    """Copy digest-bound roots and every referenced JSON/JSONL dependency once."""

    def __init__(
        self,
        source: ArtifactStore,
        destination: ArtifactStore,
    ) -> None:
        if not isinstance(source, ArtifactStore):
            raise TypeError("source must be an ArtifactStore")
        if not isinstance(destination, ArtifactStore):
            raise TypeError("destination must be an ArtifactStore")
        self._source = source
        self._destination = destination
        self._expected: dict[str, str] = {}
        self._pending: list[str] = []
        self._records: dict[str, SnapshotArtifact] = {}
        self._draining = False

    @property
    def records(self) -> tuple[SnapshotArtifact, ...]:
        return tuple(self._records[key] for key in sorted(self._records))

    def include(self, artifact_ref: object, content_sha256: object) -> None:
        """Include one paired ref/digest and synchronously finish its closure."""

        if artifact_ref is None and content_sha256 is None:
            return
        if type(artifact_ref) is not str or type(content_sha256) is not str:
            raise ArtifactSnapshotError(
                "Snapshot artifact ref and digest must be paired strings"
            )
        try:
            normalized_ref = validate_artifact_ref(artifact_ref)
            normalized_digest = validate_sha256_digest(content_sha256)
        except (TypeError, ValueError) as error:
            raise ArtifactSnapshotError(
                "Snapshot contains an invalid artifact ref or digest"
            ) from error
        previous = self._expected.get(normalized_ref)
        if previous is not None:
            if previous != normalized_digest:
                raise ArtifactSnapshotError(
                    f"Artifact {normalized_ref!r} has conflicting snapshot digests"
                )
            # A previous attempt may have failed while copying or validating
            # this artifact's closure. A matching digest is not completion.
            self._drain()
            return
        self._expected[normalized_ref] = normalized_digest
        self._pending.append(normalized_ref)
        self._drain()

    def include_document(self, value: object) -> None:
        """Include every conventional paired artifact reference in a document."""

        for artifact_ref, content_sha256 in iter_artifact_pairs(value):
            self.include(artifact_ref, content_sha256)

    def _drain(self) -> None:
        if self._draining:
            return
        self._draining = True
        try:
            while self._pending:
                # Keep the head pending until both its bytes and document have
                # been checked, so failure cannot turn the next call into a no-op.
                artifact_ref = self._pending[0]
                content_sha256 = self._expected[artifact_ref]
                record = self._copy_exact(artifact_ref, content_sha256)
                for document in _iter_artifact_documents(
                    self._destination.resolve_ref(artifact_ref),
                    artifact_ref,
                ):
                    self.include_document(document)
                self._records[artifact_ref] = record
                self._pending.pop(0)
        finally:
            self._draining = False

    def _copy_exact(
        self,
        artifact_ref: str,
        content_sha256: str,
    ) -> SnapshotArtifact:
        if self._source.current_digest(artifact_ref) != content_sha256:
            raise ArtifactSnapshotError(
                f"Artifact digest changed or is unavailable: {artifact_ref}"
            )
        current_destination_digest = self._destination.current_digest(artifact_ref)
        if current_destination_digest is None:
            source_path = self._source.resolve_ref(artifact_ref)
            copied = self._destination.write_file(
                artifact_ref,
                source_path,
                expected_source_digest=content_sha256,
                media_type=_media_type(source_path),
                file_ext=_file_ext(source_path),
                producer="project_core.frozen_snapshot",
            )
            size_bytes = copied.size_bytes
        elif current_destination_digest == content_sha256:
            size_bytes = self._destination.resolve_ref(artifact_ref).stat().st_size
        else:
            raise ArtifactSnapshotError(
                f"Snapshot destination already contains different bytes: {artifact_ref}"
            )
        if self._source.current_digest(artifact_ref) != content_sha256:
            raise ArtifactSnapshotError(
                f"Artifact changed after it was copied: {artifact_ref}"
            )
        return SnapshotArtifact(
            artifact_ref=artifact_ref,
            content_sha256=content_sha256,
            size_bytes=int(size_bytes),
        )


def iter_artifact_pairs(value: object) -> Iterator[tuple[object, object]]:
    """Yield supported exact ref/digest pairs from nested JSON-domain values."""

    if isinstance(value, dict):
        direct_pairs = (
            (value.get("artifact_ref"), value.get("content_sha256")),
            (value.get("evidence_ref"), value.get("evidence_sha256")),
            (
                value.get("runtime_profile_artifact_ref"),
                value.get("runtime_profile_digest"),
            ),
        )
        for artifact_ref, content_sha256 in direct_pairs:
            if artifact_ref is not None or content_sha256 is not None:
                yield artifact_ref, content_sha256
        for field, artifact_ref in value.items():
            if not field.endswith("_ref") or field in {
                "artifact_ref",
                "evidence_ref",
                "runtime_profile_ref",
                "runtime_profile_artifact_ref",
            }:
                continue
            content_sha256 = value.get(f"{field[:-4]}_digest")
            if content_sha256 is not None:
                yield artifact_ref, content_sha256
        for nested in value.values():
            yield from iter_artifact_pairs(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from iter_artifact_pairs(nested)


def _iter_artifact_documents(
    snapshot_path: Path,
    artifact_ref: str,
) -> Iterator[object]:
    suffix = snapshot_path.suffix.lower()
    if suffix == ".json":
        if snapshot_path.stat().st_size > MAX_CANONICAL_JSON_BYTES:
            raise ArtifactSnapshotError(
                f"JSON artifact exceeds the canonical limit: {artifact_ref}"
            )
        yield parse_canonical_json_bytes(snapshot_path.read_bytes())
        return
    if suffix != ".jsonl":
        return
    with snapshot_path.open("rb") as stream:
        line_number = 0
        while True:
            # One canonical payload plus LF is valid; one extra byte is enough
            # to detect overflow without materializing an arbitrarily long row.
            line = stream.readline(MAX_CANONICAL_JSON_BYTES + 2)
            if not line:
                break
            line_number += 1
            if len(line) > MAX_CANONICAL_JSON_BYTES + 1:
                raise ArtifactSnapshotError(
                    f"JSONL artifact row {line_number} exceeds the canonical limit: {artifact_ref}"
                )
            if not line.endswith(b"\n") or line == b"\n":
                raise ArtifactSnapshotError(
                    f"JSONL artifact has an invalid row {line_number}: {artifact_ref}"
                )
            yield parse_canonical_json_bytes(line[:-1], max_bytes=MAX_CANONICAL_JSON_BYTES)


def _media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".json": "application/json",
        ".jsonl": "application/x-ndjson",
        ".sqlite3": "application/vnd.sqlite3",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(suffix, "application/octet-stream")


def _file_ext(path: Path) -> str:
    suffix = path.suffix.removeprefix(".").lower()
    return suffix if len(suffix) <= 16 and suffix.isalnum() else ""


__all__ = [
    "ArtifactSnapshotCollector",
    "ArtifactSnapshotError",
    "SnapshotArtifact",
    "iter_artifact_pairs",
]
