from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...app_mode import AppMode, parse_app_mode
from ...markup_types import INDUSTRIAL_MARKUP_CATALOG
from .coordinates import SpatialContract


INDUSTRIAL_TASK_CARD_SCHEMA = "industrial-cv-task-card.v1"


@dataclass(frozen=True)
class IndustrialTaskCard:
    """Agent-facing Industrial task intent before a concrete CV plan exists."""

    task_id: str
    source_ref: str
    goal: str
    target_type: str
    cv_mode: AppMode = AppMode.INDUSTRIAL
    schema_version: str = INDUSTRIAL_TASK_CARD_SCHEMA
    type_catalog_id: str = INDUSTRIAL_MARKUP_CATALOG.catalog_id
    roi: dict[str, Any] = field(default_factory=dict)
    constraints: tuple[str, ...] = ()
    measurement_units: str = ""
    spatial: SpatialContract = field(default_factory=SpatialContract)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        schema_version = str(self.schema_version or "").strip()
        if schema_version != INDUSTRIAL_TASK_CARD_SCHEMA:
            raise ValueError(
                "Industrial task card schema_version must be "
                f"{INDUSTRIAL_TASK_CARD_SCHEMA!r}."
            )
        mode = self.cv_mode
        if isinstance(mode, str):
            mode = parse_app_mode(mode)
        if mode is not AppMode.INDUSTRIAL:
            raise ValueError("Industrial task card cv_mode must be 'industrial'.")
        catalog_id = str(self.type_catalog_id or "").strip()
        if catalog_id != INDUSTRIAL_MARKUP_CATALOG.catalog_id:
            raise ValueError(
                "Industrial task card type_catalog_id must be 'industrial'."
            )
        task_id = str(self.task_id or "").strip()
        source_ref = str(self.source_ref or "").strip()
        goal = str(self.goal or "").strip()
        if not task_id:
            raise ValueError("Industrial task card task_id is required.")
        if not source_ref:
            raise ValueError("Industrial task card source_ref is required.")
        if not goal:
            raise ValueError("Industrial task card goal is required.")
        target = INDUSTRIAL_MARKUP_CATALOG.resolve_type(self.target_type)
        measurement_units = str(self.measurement_units or "").strip()
        spatial = self.spatial
        if isinstance(spatial, dict):
            spatial = SpatialContract.from_dict(spatial)
        if not isinstance(spatial, SpatialContract):
            raise ValueError(
                "Industrial task card spatial must be a SpatialContract or object."
            )
        object.__setattr__(self, "cv_mode", mode)
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "type_catalog_id", catalog_id)
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "source_ref", source_ref)
        object.__setattr__(self, "goal", goal)
        object.__setattr__(self, "target_type", target.type_id)
        object.__setattr__(
            self,
            "roi",
            _mapping_field(self.roi, field_name="roi"),
        )
        object.__setattr__(
            self,
            "constraints",
            tuple(
                item.strip()
                for item in _constraints_from_payload(self.constraints)
                if item.strip()
            ),
        )
        object.__setattr__(self, "measurement_units", measurement_units)
        object.__setattr__(self, "spatial", spatial)
        object.__setattr__(
            self,
            "metadata",
            _mapping_field(self.metadata, field_name="metadata"),
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialTaskCard":
        if not isinstance(payload, dict):
            raise ValueError("Industrial task card payload must be an object.")
        type_namespace = str(payload.get("type_namespace") or "").strip()
        if (
            type_namespace
            and type_namespace != INDUSTRIAL_MARKUP_CATALOG.type_namespace
        ):
            raise ValueError(
                "Industrial task card type_namespace must be "
                f"{INDUSTRIAL_MARKUP_CATALOG.type_namespace!r}."
            )
        target_type = (
            payload.get("target_type")
            or payload.get("expected_target_type")
            or payload.get("type_id")
        )
        constraints = _constraints_from_payload(payload.get("constraints"))
        roi = payload.get("roi") or payload.get("selection_roi") or {}
        if roi is not None and not isinstance(roi, dict):
            raise ValueError("Industrial task card roi must be an object.")
        spatial_payload = payload.get("spatial") or payload.get("spatial_contract")
        return cls(
            schema_version=str(
                payload.get("schema_version") or INDUSTRIAL_TASK_CARD_SCHEMA
            ),
            cv_mode=parse_app_mode(payload.get("cv_mode") or AppMode.INDUSTRIAL.value),
            task_id=str(payload.get("task_id") or payload.get("id") or ""),
            source_ref=str(
                payload.get("source_ref")
                or payload.get("source_image_ref")
                or payload.get("frame_ref")
                or payload.get("input_ref")
                or ""
            ),
            goal=str(payload.get("goal") or payload.get("task_goal") or ""),
            target_type=str(target_type or ""),
            type_catalog_id=str(
                payload.get("type_catalog_id") or INDUSTRIAL_MARKUP_CATALOG.catalog_id
            ),
            roi=dict(roi or {}),
            constraints=constraints,
            measurement_units=str(
                payload.get("measurement_units")
                or payload.get("units")
                or ""
            ),
            spatial=SpatialContract.from_dict(spatial_payload),
            metadata=_mapping_field(payload.get("metadata"), field_name="metadata"),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode.value,
            "task_id": self.task_id,
            "source_ref": self.source_ref,
            "goal": self.goal,
            "target_type": self.target_type,
            "type_catalog_id": self.type_catalog_id,
            "type_namespace": INDUSTRIAL_MARKUP_CATALOG.type_namespace,
            "roi": dict(self.roi or {}),
            "constraints": list(self.constraints),
            "spatial": self.spatial.to_dict(),
            "metadata": dict(self.metadata or {}),
        }
        if self.measurement_units:
            payload["measurement_units"] = self.measurement_units
        return payload


def _constraints_from_payload(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    raise ValueError("Industrial task card constraints must be a string or list.")


def _mapping_field(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(
            f"Industrial task card {field_name} must be an object."
        )
    return dict(value)
