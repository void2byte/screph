"""Runtime material ownership and persistence policy for canvas presentations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


class CanvasMaterialRetention(StrEnum):
    SESSION = "session"
    REPRODUCIBLE = "reproducible"
    PROJECT_ARTIFACT = "project_artifact"


class CanvasMaterialRestoreBehavior(StrEnum):
    REBIND_SOURCE = "rebind_source"
    RECOMPUTE = "recompute"
    LOAD_PROJECT_ARTIFACT = "load_project_artifact"
    MATERIAL_EXPIRED = "material_expired"


@dataclass(frozen=True, slots=True)
class CanvasMaterialRecord:
    artifact_ref: str
    material: CanvasArtifactMaterial
    retention: CanvasMaterialRetention
    owner: str


@dataclass(frozen=True, slots=True)
class CanvasPresentationPersistencePolicy:
    retention: CanvasMaterialRetention
    owner: str
    storage: str
    restore_behavior: CanvasMaterialRestoreBehavior

    def to_dict(self) -> dict[str, str]:
        return {
            "retention": self.retention.value,
            "owner": self.owner,
            "storage": self.storage,
            "restore_behavior": self.restore_behavior.value,
        }


class CanvasPresentationMaterialStore:
    """Own typed runtime materials without leaking pixels into descriptors."""

    def __init__(self) -> None:
        self._records: dict[str, CanvasMaterialRecord] = {}

    def register(
        self,
        artifact_ref: str,
        material: CanvasArtifactMaterial,
        *,
        retention: CanvasMaterialRetention | str | None = None,
        owner: str = "canvas.presentation",
    ) -> CanvasMaterialRecord:
        normalized = str(artifact_ref or "").strip()
        if not normalized:
            raise ValueError("artifact_ref must be non-empty")
        if not isinstance(material, CanvasArtifactMaterial):
            raise TypeError("canvas material store requires CanvasArtifactMaterial")
        resolved_retention = (
            CanvasMaterialRetention(retention)
            if retention is not None
            else infer_material_retention(material)
        )
        record = CanvasMaterialRecord(
            artifact_ref=normalized,
            material=material,
            retention=resolved_retention,
            owner=str(owner or "canvas.presentation"),
        )
        self._records[normalized] = record
        return record

    def material(self, artifact_ref: str) -> CanvasArtifactMaterial | None:
        record = self.record(artifact_ref)
        return record.material if record is not None else None

    def record(self, artifact_ref: str) -> CanvasMaterialRecord | None:
        return self._records.get(str(artifact_ref or ""))

    def discard(self, artifact_ref: str) -> CanvasMaterialRecord | None:
        return self._records.pop(str(artifact_ref or ""), None)

    def clear_source(self, source_revision: int) -> int:
        revision = int(source_revision)
        removed = 0
        for artifact_ref, record in tuple(self._records.items()):
            if int(record.material.source_revision) != revision:
                continue
            self._records.pop(artifact_ref, None)
            removed += 1
        return removed


def infer_material_retention(
    material: CanvasArtifactMaterial,
) -> CanvasMaterialRetention:
    provenance = dict(material.provenance or {})
    if str(provenance.get("storage_class") or "") == "project_artifact" or bool(
        provenance.get("durable_artifact_ref")
    ):
        return CanvasMaterialRetention.PROJECT_ARTIFACT
    if material.execution_recipe_hash:
        return CanvasMaterialRetention.REPRODUCIBLE
    return CanvasMaterialRetention.SESSION


def presentation_persistence_policy(
    spec: CanvasPresentationSpec,
    *,
    material_record: CanvasMaterialRecord | None = None,
) -> CanvasPresentationPersistencePolicy:
    kind = spec.kind
    if kind is CanvasPresentationKind.SOURCE:
        return CanvasPresentationPersistencePolicy(
            CanvasMaterialRetention.PROJECT_ARTIFACT,
            "canonical_document",
            "project_source",
            CanvasMaterialRestoreBehavior.LOAD_PROJECT_ARTIFACT,
        )
    if kind in {
        CanvasPresentationKind.DISPLAY_TRANSFORM,
        CanvasPresentationKind.PAIR_COMPOSITE,
    }:
        return CanvasPresentationPersistencePolicy(
            CanvasMaterialRetention.REPRODUCIBLE,
            "canvas_workspace",
            "pixel_free_local_descriptor",
            CanvasMaterialRestoreBehavior.REBIND_SOURCE,
        )
    if kind is CanvasPresentationKind.PROCESSED_RASTER:
        return CanvasPresentationPersistencePolicy(
            CanvasMaterialRetention.REPRODUCIBLE,
            "presentation_processing",
            "pixel_free_recipe_descriptor",
            CanvasMaterialRestoreBehavior.RECOMPUTE,
        )
    retention = (
        material_record.retention
        if material_record is not None
        else CanvasMaterialRetention(
            str(
                dict(spec.provenance or {})
                .get("persistence_policy", {})
                .get("retention", CanvasMaterialRetention.SESSION.value)
            )
        )
    )
    if retention is CanvasMaterialRetention.PROJECT_ARTIFACT:
        return CanvasPresentationPersistencePolicy(
            retention,
            "project_artifact_store",
            "project_artifact_ref",
            CanvasMaterialRestoreBehavior.LOAD_PROJECT_ARTIFACT,
        )
    return CanvasPresentationPersistencePolicy(
        retention,
        "canvas_runtime",
        "runtime_material_store",
        (
            CanvasMaterialRestoreBehavior.RECOMPUTE
            if retention is CanvasMaterialRetention.REPRODUCIBLE
            else CanvasMaterialRestoreBehavior.MATERIAL_EXPIRED
        ),
    )
