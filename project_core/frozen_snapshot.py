"""Feature-neutral composition and publication of frozen project snapshots."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Any
from uuid import uuid4

from .artifact_snapshot import SnapshotArtifact
from .contracts import (
    CANONICAL_PROJECT_SCHEMA_URI,
    ProjectModuleRegistration,
    project_contract_errors,
)
from .serialization import (
    CANONICAL_JSON_PROFILE,
    canonical_json_bytes,
    freeze_json_mapping,
    sha256_bytes,
    thaw_json_value,
)
from .storage import ArtifactStore
from .validation import validate_utc_timestamp

FROZEN_PROJECT_SNAPSHOT_FORMAT = "screph.frozen-project-snapshot.v1"


class FrozenProjectSnapshotError(RuntimeError):
    """A complete immutable project cut could not be published."""


@dataclass(frozen=True, slots=True)
class ProjectSnapshotContext:
    snapshot_id: str
    project_id: str
    created_at: str
    artifacts: ArtifactStore


@dataclass(frozen=True, slots=True)
class ProjectModuleSnapshotContribution:
    module_id: str
    module_contract_version: str
    owner_id: str
    artifact_ref: str
    content_sha256: str
    materiality: str
    observed_at: str
    observed_generation: Mapping[str, Any]
    summary: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        ProjectModuleRegistration(
            module_id=self.module_id,
            module_contract_version=self.module_contract_version,
            owner_id=self.owner_id,
            artifact_ref=self.artifact_ref,
            content_sha256=self.content_sha256,
            materiality=self.materiality,
        )
        validate_utc_timestamp(self.observed_at)
        object.__setattr__(
            self,
            "observed_generation",
            freeze_json_mapping(
                self.observed_generation,
                label="observed_generation",
            ),
        )
        object.__setattr__(
            self,
            "summary",
            freeze_json_mapping(self.summary, label="summary"),
        )

    def registration(self) -> ProjectModuleRegistration:
        return ProjectModuleRegistration(
            module_id=self.module_id,
            module_contract_version=self.module_contract_version,
            owner_id=self.owner_id,
            artifact_ref=self.artifact_ref,
            content_sha256=self.content_sha256,
            materiality=self.materiality,
        )


ProjectModuleFreezer = Callable[
    [ProjectSnapshotContext],
    ProjectModuleSnapshotContribution,
]


@dataclass(frozen=True, slots=True)
class FrozenProjectSnapshotBundle:
    directory: str
    project_path: str
    snapshot_manifest_path: str
    project_digest: str
    snapshot_id: str
    modules: tuple[ProjectModuleSnapshotContribution, ...]
    artifacts: tuple[SnapshotArtifact, ...]


def export_frozen_project_snapshot(
    destination_directory: str | Path,
    *,
    project_id: str,
    module_freezers: Sequence[ProjectModuleFreezer],
    project_revision: int = 1,
    previous_project_digest: str | None = None,
) -> FrozenProjectSnapshotBundle:
    """Freeze owner contributions, validate the v1 root, and publish once."""

    freezers = tuple(module_freezers)
    if not freezers or not all(callable(item) for item in freezers):
        raise ValueError("At least one callable project module freezer is required")
    destination = Path(destination_directory).expanduser().resolve(strict=False)
    parent = destination.parent.resolve(strict=True)
    if destination.exists():
        raise FileExistsError(str(destination))

    snapshot_id = f"project-snapshot:{uuid4().hex}"
    created_at = _utc_now()
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}-", dir=str(parent))
    ).resolve(strict=True)
    try:
        artifact_root = temporary / "artifacts"
        artifact_root.mkdir()
        artifacts = ArtifactStore(artifact_root.resolve(strict=True))
        context = ProjectSnapshotContext(
            snapshot_id=snapshot_id,
            project_id=project_id,
            created_at=created_at,
            artifacts=artifacts,
        )
        contributions = tuple(freezer(context) for freezer in freezers)
        ordered = tuple(sorted(contributions, key=lambda item: item.module_id))
        module_ids = tuple(item.module_id for item in ordered)
        if len(module_ids) != len(set(module_ids)):
            raise FrozenProjectSnapshotError(
                "Project snapshot module IDs must be unique"
            )
        for contribution in ordered:
            if artifacts.current_digest(contribution.artifact_ref) != (
                contribution.content_sha256
            ):
                raise FrozenProjectSnapshotError(
                    "Module contribution changed before root publication: "
                    f"{contribution.module_id}"
                )

        project_payload = {
            "$schema": CANONICAL_PROJECT_SCHEMA_URI,
            "json_role": "canonical_project",
            "schema_version": "1.0.0",
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "project_id": project_id,
            "project_revision": project_revision,
            "previous_project_digest": previous_project_digest,
            "artifact_root": "artifacts",
            "modules": [
                {
                    "module_id": item.module_id,
                    "module_contract_version": item.module_contract_version,
                    "owner_id": item.owner_id,
                    "artifact_ref": item.artifact_ref,
                    "content_sha256": item.content_sha256,
                    "materiality": item.materiality,
                }
                for item in ordered
            ],
            "created_at": created_at,
            "updated_at": created_at,
        }
        supported = {
            item.module_id: (item.module_contract_version,) for item in ordered
        }
        errors = project_contract_errors(
            project_payload,
            supported_material_modules=supported,
            required_module_ids=module_ids,
        )
        if errors:
            raise FrozenProjectSnapshotError("; ".join(errors))
        project_bytes = canonical_json_bytes(project_payload)
        project_path = temporary / "project.json"
        _write_fsynced(project_path, project_bytes)
        project_digest = sha256_bytes(project_bytes)

        # ArtifactStore coordination files are machine-local locks, never
        # portable project evidence. No store operation follows this removal.
        _remove_coordination_root(temporary)
        snapshot_artifacts = _inventory_artifacts(artifact_root)
        snapshot_manifest_path = temporary / "snapshot-manifest.json"
        _write_fsynced(
            snapshot_manifest_path,
            canonical_json_bytes(
                {
                    "format": FROZEN_PROJECT_SNAPSHOT_FORMAT,
                    "snapshot_id": snapshot_id,
                    "project_id": project_id,
                    "created_at": created_at,
                    "project": {
                        "filename": project_path.name,
                        "content_sha256": project_digest,
                        "size_bytes": len(project_bytes),
                    },
                    "owners": [
                        {
                            "module_id": item.module_id,
                            "owner_id": item.owner_id,
                            "module_contract_version": item.module_contract_version,
                            "artifact_ref": item.artifact_ref,
                            "content_sha256": item.content_sha256,
                            "observed_at": item.observed_at,
                            "observed_generation": thaw_json_value(
                                item.observed_generation
                            ),
                            "summary": thaw_json_value(item.summary),
                        }
                        for item in ordered
                    ],
                    "artifacts": [
                        {
                            "artifact_ref": item.artifact_ref,
                            "content_sha256": item.content_sha256,
                            "size_bytes": item.size_bytes,
                            "snapshot_path": f"artifacts/{item.artifact_ref}",
                        }
                        for item in snapshot_artifacts
                    ],
                }
            ),
        )
        result = FrozenProjectSnapshotBundle(
            directory=str(destination),
            project_path=str(destination / project_path.name),
            snapshot_manifest_path=str(destination / snapshot_manifest_path.name),
            project_digest=project_digest,
            snapshot_id=snapshot_id,
            modules=ordered,
            artifacts=snapshot_artifacts,
        )
        os.replace(temporary, destination)
    except BaseException:
        _remove_temporary_directory(temporary, parent)
        raise
    return result


def _inventory_artifacts(root: Path) -> tuple[SnapshotArtifact, ...]:
    records: list[SnapshotArtifact] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if path.is_symlink() or (
            getattr(path, "is_junction", None) is not None and path.is_junction()
        ):
            raise FrozenProjectSnapshotError(
                f"Snapshot artifact tree contains a link-like path: {path}"
            )
        if path.is_dir():
            continue
        mode = path.stat(follow_symlinks=False).st_mode
        if not stat.S_ISREG(mode):
            raise FrozenProjectSnapshotError(
                f"Snapshot artifact is not a regular file: {path}"
            )
        artifact_ref = path.relative_to(root).as_posix()
        digest, size_bytes = _sha256_file(path)
        records.append(
            SnapshotArtifact(
                artifact_ref=artifact_ref,
                content_sha256=digest,
                size_bytes=size_bytes,
            )
        )
    return tuple(records)


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size_bytes = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size_bytes += len(chunk)
    return f"sha256:{digest.hexdigest()}", size_bytes


def _write_fsynced(path: Path, payload: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _remove_coordination_root(temporary: Path) -> None:
    coordination = (temporary / ".screph-locks").resolve(strict=False)
    if coordination.parent != temporary or coordination.name != ".screph-locks":
        raise FrozenProjectSnapshotError("Unexpected snapshot coordination path")
    if coordination.exists():
        shutil.rmtree(coordination)


def _remove_temporary_directory(path: Path, expected_parent: Path) -> None:
    resolved = path.resolve(strict=False)
    if resolved.parent != expected_parent or not resolved.name.startswith("."):
        raise FrozenProjectSnapshotError(
            "Refusing to remove an unexpected snapshot path"
        )
    if resolved.exists():
        shutil.rmtree(resolved)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "FROZEN_PROJECT_SNAPSHOT_FORMAT",
    "FrozenProjectSnapshotBundle",
    "FrozenProjectSnapshotError",
    "ProjectModuleFreezer",
    "ProjectModuleSnapshotContribution",
    "ProjectSnapshotContext",
    "export_frozen_project_snapshot",
]
