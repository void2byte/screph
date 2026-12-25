"""Runtime dependency artifact catalog and verification."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from utils.app_paths import get_resource_file
from screph_process import platform_support
from runtime.pack_catalog import managed_pack_target
from runtime.pack_target import NativePackTarget

from .assets import RuntimeManagedAssetSpec, managed_asset_specs_for_component
from .manifest import DependencyComponent


PYTHON_312_ARTIFACT_SHA256 = (
    "b79600e17a29a9e7bc6dc8791c15e1f4024cf650efbffca534710b9d0c1f3f99"  # pragma: allowlist secret
)
PYTHON_312_ARTIFACT_SIZE_BYTES = 15492451


@dataclass(frozen=True)
class RuntimeArtifactSpec:
    id: str
    filename: str
    sha256: str
    size_bytes: int
    resource_path_parts: tuple[str, ...]
    source_url: str = ""
    license_name: str = ""

    def resolve(self) -> Path:
        return get_resource_file(*self.resource_path_parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "filename": self.filename,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "resource_path_parts": list(self.resource_path_parts),
            "path": str(self.resolve()),
            "source_url": self.source_url,
            "license_name": self.license_name,
        }


@dataclass(frozen=True)
class RuntimeArtifactRequirement:
    component_id: str
    artifacts: tuple[RuntimeArtifactSpec, ...] = field(default_factory=tuple)
    managed_assets: tuple[RuntimeManagedAssetSpec, ...] = field(default_factory=tuple)
    wheelhouse_path_parts: tuple[str, ...] = ()
    lockfile_path_parts: tuple[str, ...] = ()
    external_payload_required: bool = False
    pack_target: NativePackTarget | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "component_id": self.component_id,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "managed_assets": [
                managed_asset.to_dict() for managed_asset in self.managed_assets
            ],
            "wheelhouse_path_parts": list(self.wheelhouse_path_parts),
            "lockfile_path_parts": list(self.lockfile_path_parts),
            "external_payload_required": self.external_payload_required,
            "pack_target": (
                self.pack_target.to_document() if self.pack_target is not None else None
            ),
            "wheelhouse_path": (
                str(get_resource_file(*self.wheelhouse_path_parts))
                if self.wheelhouse_path_parts
                else ""
            ),
            "lockfile_path": (
                str(get_resource_file(*self.lockfile_path_parts))
                if self.lockfile_path_parts
                else ""
            ),
        }


def artifact_requirements_for_component(
    component: DependencyComponent,
) -> RuntimeArtifactRequirement:
    if platform_support.current_platform() not in component.managed_platforms:
        return RuntimeArtifactRequirement(component_id=component.id)
    managed_assets = managed_asset_specs_for_component(component.id)
    pack_target = managed_pack_target(
        component.id, platform_name=platform_support.current_platform(),
    )
    if component.id == "python.automation":
        artifact = RuntimeArtifactSpec(
            id="python-3.12.10-managed-win64",
            filename="python-3.12.10-managed-win64.zip",
            sha256=PYTHON_312_ARTIFACT_SHA256,
            size_bytes=PYTHON_312_ARTIFACT_SIZE_BYTES,
            resource_path_parts=(
                "dependencies",
                "artifacts",
                "python-3.12.10-managed-win64.zip",
            ),
            source_url="local build artifact generated from .python",
            license_name="Python Software Foundation License",
        )
        return RuntimeArtifactRequirement(
            component_id=component.id,
            artifacts=(artifact,),
            managed_assets=managed_assets,
            pack_target=pack_target,
        )
    if component.id in {
        "script.runtime",
        "cv.runtime",
        "ocr.neural.runtime",
        "voice.local",
        "codegen.runtime",
    }:
        return RuntimeArtifactRequirement(
            component_id=component.id,
            managed_assets=managed_assets,
            pack_target=pack_target,
            wheelhouse_path_parts=(
                "dependencies",
                "wheelhouse",
                component.id,
            ),
            lockfile_path_parts=(
                "dependencies",
                "locks",
                f"{component.id}.lock.txt",
            ),
        )
    if component.id == "ml.runtime":
        return RuntimeArtifactRequirement(
            component_id=component.id,
            managed_assets=managed_assets,
            pack_target=pack_target,
            wheelhouse_path_parts=(
                "dependencies",
                "wheelhouse",
                component.id,
            ),
            lockfile_path_parts=(
                "dependencies",
                "locks",
                f"{component.id}.lock.txt",
            ),
            external_payload_required=True,
        )
    return RuntimeArtifactRequirement(
        component_id=component.id,
        managed_assets=managed_assets,
    )
