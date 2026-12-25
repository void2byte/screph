"""Immutable delivery resources and their transport size bounds."""
from __future__ import annotations
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from ..errors import InvalidContractError
from ..project_file_policy import all_project_file_policy
from ..snapshot.publisher import MAX_CANONICAL_BYTES
from .bundle_io import _digest, _stable_file_digest, bounded_file_sha256

MAX_TRANSPORT_BYTES = 4 * 1024 * 1024
MAX_TASK_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_INDEX_BYTES = MAX_CANONICAL_BYTES
MAX_MODEL_RESOURCE_BYTES = 4 * 1024 * 1024 * 1024

@dataclass(frozen=True)
class DeliveryBundle:
    root: Path
    task_path: Path
    transport_path: Path
    generation_manifest_path: Path
    agent_index_path: Path
    canonical_path: Path
    attachment_paths: tuple[Path, ...]
    transport: dict[str, Any]
    project_files: dict[str, Any] = field(default_factory=lambda: {"policy": all_project_file_policy(), "roots": [], "refs": {}})

    @property
    def transport_sha256_bytes(self) -> str:
        return bounded_file_sha256(
            root=self.root.parents[3],
            path=self.transport_path,
            limit=MAX_TRANSPORT_BYTES,
            label="delivery transport",
        )

    def resource_paths(self, semantic_role: str) -> tuple[Path, ...]:
        """Return already-validated materialized resources for one role."""

        return tuple(
            self.resolve_ref(str(resource["path_ref"]))
            for resource in self.transport["resources"]
            if resource["semantic_role"] == semantic_role
        )

    @property
    def authoring_guide_paths(self) -> tuple[Path, ...]:
        return self.resource_paths("authoring_guide")

    def resolve_ref(self, ref: str) -> Path:
        from ..project_files import resolve_delivery_ref
        return resolve_delivery_ref(self.root, ref, self.project_files)


@dataclass(frozen=True)
class DeliveryResource:
    resource_id: str
    semantic_role: str
    media_type: str
    availability: str
    necessity: str
    sha256_bytes: str
    size_bytes: int
    original_name: str
    data: bytes | None = None
    source_path: Path | None = None
    project_ref: str = ""

    def __post_init__(self) -> None:
        if (self.data is None) == (self.source_path is None):
            raise InvalidContractError(
                "delivery-specific resource must have exactly one immutable source"
            )

    @property
    def kind(self) -> str:
        if self.media_type.startswith("image/"):
            return "image"
        if self.media_type.startswith("text/") or self.media_type == "application/json":
            return "document"
        return "binary"

    @classmethod
    def from_bytes(
        cls,
        *,
        data: bytes,
        semantic_role: str,
        media_type: str,
        entity_kind: str,
        entity_id: str,
        original_name: str,
        availability: str = "on_demand",
        necessity: str = "optional",
    ) -> "DeliveryResource":
        raw = bytes(data)
        if len(raw) > 16 * 1024 * 1024:
            raise InvalidContractError("delivery-specific resource exceeds 16 MiB")
        if availability not in {"startup", "on_demand"}:
            raise InvalidContractError(
                "delivery-specific resource availability is invalid"
            )
        if necessity not in {"required", "optional"}:
            raise InvalidContractError(
                "delivery-specific resource necessity is invalid"
            )
        digest = _digest(raw)
        resource_id = (
            "res_"
            + hashlib.sha256(
                (
                    digest
                    + "|"
                    + str(semantic_role)
                    + "|"
                    + str(entity_kind)
                    + "|"
                    + str(entity_id)
                    + "|"
                    + str(media_type)
                    + "|"
                    + availability
                    + "|"
                    + necessity
                ).encode("utf-8")
            ).hexdigest()[:24]
        )
        return cls(
            resource_id=resource_id,
            semantic_role=str(semantic_role),
            media_type=str(media_type),
            availability=availability,
            necessity=necessity,
            sha256_bytes=digest,
            size_bytes=len(raw),
            original_name=Path(str(original_name or "resource.bin")).name,
            data=raw,
        )

    @classmethod
    def from_file(
        cls,
        *,
        source_path: Path,
        semantic_role: str,
        media_type: str,
        entity_kind: str,
        entity_id: str,
        original_name: str,
        availability: str = "on_demand",
        necessity: str = "required",
        project_ref: str = "",
    ) -> "DeliveryResource":
        if availability not in {"startup", "on_demand"}:
            raise InvalidContractError(
                "delivery-specific resource availability is invalid"
            )
        if necessity not in {"required", "optional"}:
            raise InvalidContractError(
                "delivery-specific resource necessity is invalid"
            )
        source = Path(source_path).resolve(strict=True)
        digest, size = _stable_file_digest(
            source,
            limit=MAX_MODEL_RESOURCE_BYTES if str(semantic_role).startswith("ml_model_") else 16 * 1024 * 1024,
            label="project delivery source",
        )
        resource_id = (
            "res_"
            + hashlib.sha256(
                (
                    digest
                    + "|"
                    + str(semantic_role)
                    + "|"
                    + str(entity_kind)
                    + "|"
                    + str(entity_id)
                    + "|"
                    + str(media_type)
                    + "|"
                    + availability
                    + "|"
                    + necessity
                ).encode("utf-8")
            ).hexdigest()[:24]
        )
        return cls(
            resource_id=resource_id,
            semantic_role=str(semantic_role),
            media_type=str(media_type),
            availability=availability,
            necessity=necessity,
            sha256_bytes=digest,
            size_bytes=size,
            original_name=Path(str(original_name or source.name)).name,
            source_path=source,
            project_ref=project_ref,
        )
