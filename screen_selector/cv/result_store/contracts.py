"""CV-owned result and artifact contracts shared with project persistence."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List

from project_core.storage import ArtifactRecord
from project_core.validation import validate_sha256_digest
from screen_selector.cv.artifacts_2d import FrameTransform2D


CV_CONFIG_SNAPSHOT_JSON_ROLE = "cv_config_snapshot"
CV_RESULT_MANIFEST_JSON_ROLE = "cv_result_manifest"
CV_RESULT_SCHEMA_VERSION = "0.1.0"
CV_OUTPUT_MAPPING_FORMAT = "screph.cv-output-mapping.v1"


def cv_image_coordinate_contract(
    *,
    source_kind: str = "",
    image_size_px: Dict[str, Any] | None = None,
    source_image_artifact_ref: str = "",
) -> Dict[str, Any]:
    normalized_source_kind = str(source_kind or "").strip()
    space = "screenshot_raw_px" if normalized_source_kind == "canvas" else "source_image_px"
    contract: Dict[str, Any] = {
        "space": space,
        "units": "px",
        "origin": "top_left",
    }
    if normalized_source_kind:
        contract["source_kind"] = normalized_source_kind
    if source_image_artifact_ref:
        contract["source_image_artifact_ref"] = str(source_image_artifact_ref or "")
    if isinstance(image_size_px, dict) and image_size_px:
        contract["image_size_px"] = _copy_dict(image_size_px)
    return contract


def cv_output_coordinate_contract(
    *,
    output_kind: str = "",
    image_size_px: Dict[str, Any] | None = None,
    source_image_artifact_ref: str = "",
    source_window_px: Dict[str, Any] | None = None,
    roi_window_px: Dict[str, Any] | None = None,
    output_to_source_transform: Dict[str, Any] | None = None,
    canonical_source_ref: str = "",
    canonical_source_sha256: str = "",
    canonical_source_size_px: Dict[str, Any] | None = None,
    selection_geometry: Dict[str, Any] | None = None,
    selection_context: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    contract: Dict[str, Any] = {
        "space": "cv_output_px",
        "units": "px",
        "origin": "top_left",
    }
    normalized_output_kind = str(output_kind or "").strip()
    if normalized_output_kind:
        contract["output_kind"] = normalized_output_kind
    if source_image_artifact_ref:
        contract["source_image_artifact_ref"] = str(source_image_artifact_ref or "")
    if isinstance(image_size_px, dict) and image_size_px:
        contract["image_size_px"] = _copy_dict(image_size_px)
    mapping_requested = any(
        (
            source_window_px,
            roi_window_px,
            output_to_source_transform,
            canonical_source_ref,
            canonical_source_sha256,
            canonical_source_size_px,
            selection_geometry,
            selection_context,
        )
    )
    if mapping_requested:
        if not isinstance(image_size_px, dict) or not image_size_px:
            raise ValueError("Mapped CV output requires image_size_px")
        if not isinstance(source_window_px, dict) or not source_window_px:
            raise ValueError("Mapped CV output requires source_window_px")
        if not isinstance(roi_window_px, dict) or not roi_window_px:
            raise ValueError("Mapped CV output requires roi_window_px")
        if not isinstance(output_to_source_transform, dict):
            raise ValueError("Mapped CV output requires output_to_source_transform")
        if not str(canonical_source_ref or "").strip():
            raise ValueError("Mapped CV output requires canonical_source_ref")
        digest = validate_sha256_digest(canonical_source_sha256)
        if not isinstance(canonical_source_size_px, dict):
            raise ValueError("Mapped CV output requires canonical_source_size_px")
        transform = FrameTransform2D.from_data(output_to_source_transform)
        output_size = (
            int(image_size_px.get("w", 0) or 0),
            int(image_size_px.get("h", 0) or 0),
        )
        canonical_size = (
            int(canonical_source_size_px.get("w", 0) or 0),
            int(canonical_source_size_px.get("h", 0) or 0),
        )
        if min(*output_size, *canonical_size) <= 0:
            raise ValueError("Mapped CV output sizes must be positive")
        if transform.source_size != output_size:
            raise ValueError("Mapped CV output transform source size mismatch")
        if transform.target_size != canonical_size:
            raise ValueError("Mapped CV output transform target size mismatch")
        for label, window in (
            ("source_window_px", source_window_px),
            ("roi_window_px", roi_window_px),
        ):
            normalized_window = {
                key: int(window.get(key, 0) or 0) for key in ("x", "y", "w", "h")
            }
            if normalized_window["w"] <= 0 or normalized_window["h"] <= 0:
                raise ValueError(f"Mapped CV output {label} must have positive extent")
            contract[label] = normalized_window
        contract.update(
            {
                "mapping_format": CV_OUTPUT_MAPPING_FORMAT,
                "canonical_source_ref": str(canonical_source_ref).strip(),
                "canonical_source_sha256": digest,
                "canonical_source_size_px": {
                    "w": canonical_size[0],
                    "h": canonical_size[1],
                },
                "output_to_source_transform": transform.to_data(),
            }
        )
        if isinstance(selection_geometry, dict) and selection_geometry:
            contract["selection_geometry"] = _copy_dict(selection_geometry)
        if isinstance(selection_context, dict) and selection_context:
            contract["selection_context"] = _copy_dict(selection_context)
    return contract


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _copy_value(value: Any) -> Any:
    return copy.deepcopy(value)


def _copy_dict(value: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return _copy_value(value)


def _copy_list(value: List[Any] | None) -> List[Any]:
    if not isinstance(value, list):
        return []
    return _copy_value(value)


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if value == "":
        return True
    if isinstance(value, (dict, list, tuple, set)) and not value:
        return True
    return False


@dataclass
class StandardOutputBundle:
    mask_ref: str = ""
    grayscale_ref: str = ""
    cutout_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "mask_ref": self.mask_ref,
            "grayscale_ref": self.grayscale_ref,
            "cutout_ref": self.cutout_ref,
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "StandardOutputBundle":
        payload = data if isinstance(data, dict) else {}
        return cls(
            mask_ref=str(payload.get("mask_ref", "") or ""),
            grayscale_ref=str(payload.get("grayscale_ref", "") or ""),
            cutout_ref=str(payload.get("cutout_ref", "") or ""),
        )


@dataclass
class ExtraOutputRecord:
    kind: str
    artifact_ref: str
    mime: str = ""
    role: str = ""
    label: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "kind": self.kind,
            "ref": self.artifact_ref,
            "artifact_ref": self.artifact_ref,
            "mime": self.mime,
            "role": self.role,
            "label": self.label,
            "metadata": _copy_dict(self.metadata),
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ExtraOutputRecord":
        payload = data if isinstance(data, dict) else {}
        return cls(
            kind=str(payload.get("kind", "") or ""),
            artifact_ref=str(payload.get("artifact_ref") or payload.get("ref") or ""),
            mime=str(payload.get("mime", "") or ""),
            role=str(payload.get("role", "") or ""),
            label=str(payload.get("label", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class CvRunOutputs:
    standard: StandardOutputBundle = field(default_factory=StandardOutputBundle)
    extra: List[ExtraOutputRecord] = field(default_factory=list)
    assets: List[ArtifactEnvelope] = field(default_factory=list)
    primary_output_kind: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "assets": [entry.to_dict() for entry in self.assets],
            "primary_output_kind": self.primary_output_kind,
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "CvRunOutputs":
        payload = data if isinstance(data, dict) else {}
        assets = [
            ArtifactEnvelope.from_dict(entry)
            for entry in payload.get("assets", [])
            if isinstance(entry, dict)
        ]
        return cls(
            standard=_standard_output_bundle_from_assets(assets),
            extra=_extra_outputs_from_assets(assets),
            assets=assets,
            primary_output_kind=str(payload.get("primary_output_kind", "") or ""),
        )


def _standard_output_bundle_from_assets(
    assets: List["ArtifactEnvelope"],
) -> StandardOutputBundle:
    refs: Dict[str, str] = {}
    for asset in list(assets or []):
        kind = str(getattr(asset, "kind", "") or getattr(asset, "role", "") or "")
        kind = kind.strip().lower()
        ref = str(getattr(asset, "artifact_ref", "") or "").strip()
        if kind in {"mask", "grayscale", "cutout"} and ref:
            refs.setdefault(kind, ref)
    return StandardOutputBundle(
        mask_ref=refs.get("mask") or "",
        grayscale_ref=refs.get("grayscale") or "",
        cutout_ref=refs.get("cutout") or "",
    )


def _extra_outputs_from_assets(
    assets: List["ArtifactEnvelope"],
) -> List[ExtraOutputRecord]:
    records: List[ExtraOutputRecord] = []
    for asset in list(assets or []):
        kind = str(getattr(asset, "kind", "") or getattr(asset, "role", "") or "")
        kind = kind.strip().lower()
        ref = str(getattr(asset, "artifact_ref", "") or "").strip()
        if not kind or not ref or kind in {"mask", "grayscale", "cutout"}:
            continue
        records.append(
            ExtraOutputRecord(
                kind=kind,
                artifact_ref=ref,
                mime=str(getattr(asset, "mime", "") or ""),
                role=str(getattr(asset, "role", "") or ""),
                metadata=_copy_dict(getattr(asset, "metadata", {})),
            )
        )
    return records


@dataclass
class ArtifactEnvelope:
    """Canonical artifact reference shape shared by feature and CV outputs."""

    kind: str
    artifact_ref: str
    role: str = ""
    mime: str = ""
    sha256: str = ""
    path: str = ""
    size_px: Dict[str, Any] = field(default_factory=dict)
    coordinate_contract: Dict[str, Any] = field(default_factory=dict)
    source: Dict[str, Any] = field(default_factory=dict)
    lifecycle: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "kind": self.kind,
            "role": self.role or self.kind,
            "ref": self.artifact_ref,
            "artifact_ref": self.artifact_ref,
            "mime": self.mime,
            "sha256": self.sha256,
            "path": self.path,
            "size_px": _copy_dict(self.size_px),
            "coordinate_contract": _copy_dict(self.coordinate_contract),
            "source": _copy_dict(self.source),
            "lifecycle": _copy_dict(self.lifecycle),
            "metadata": _copy_dict(self.metadata),
        }
        stale = data["lifecycle"].get("stale")
        if stale is not None:
            data["stale"] = bool(stale)
        stale_reason = data["lifecycle"].get("stale_reason")
        if stale_reason:
            data["stale_reason"] = stale_reason
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ArtifactEnvelope":
        payload = data if isinstance(data, dict) else {}
        lifecycle = _copy_dict(payload.get("lifecycle"))
        if "stale" in payload:
            lifecycle.setdefault("stale", bool(payload.get("stale")))
        if payload.get("stale_reason"):
            lifecycle.setdefault("stale_reason", str(payload.get("stale_reason")))
        return cls(
            kind=str(payload.get("kind") or payload.get("role") or ""),
            role=str(payload.get("role") or ""),
            artifact_ref=str(payload.get("artifact_ref") or payload.get("ref") or ""),
            mime=str(payload.get("mime") or payload.get("media_type") or ""),
            sha256=str(payload.get("sha256") or payload.get("content_hash") or ""),
            path=str(payload.get("path") or ""),
            size_px=_copy_dict(payload.get("size_px")),
            coordinate_contract=_copy_dict(payload.get("coordinate_contract")),
            source=_copy_dict(payload.get("source")),
            lifecycle=lifecycle,
            metadata=_copy_dict(payload.get("metadata")),
        )

    @classmethod
    def from_record(
        cls,
        record: ArtifactRecord,
        *,
        kind: str,
        role: str = "",
        path: str = "",
        size_px: Dict[str, Any] | None = None,
        coordinate_contract: Dict[str, Any] | None = None,
        source: Dict[str, Any] | None = None,
        lifecycle: Dict[str, Any] | None = None,
        metadata: Dict[str, Any] | None = None,
    ) -> "ArtifactEnvelope":
        return cls(
            kind=str(kind or ""),
            role=str(role or kind or ""),
            artifact_ref=str(record.artifact_ref or ""),
            mime=str(record.media_type or ""),
            sha256=record.content_sha256.removeprefix("sha256:"),
            path=str(path or ""),
            size_px=_copy_dict(size_px),
            coordinate_contract=_copy_dict(coordinate_contract),
            source=_copy_dict(source),
            lifecycle=_copy_dict(lifecycle),
            metadata={**_copy_dict(record.metadata), **_copy_dict(metadata)},
        )


@dataclass
class SourceSelection:
    selection_id: str
    source_kind: str
    element_id: str = ""
    region_id: str = ""
    bbox: Dict[str, Any] = field(default_factory=dict)
    source_image_artifact_ref: str = ""
    coordinate_contract: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        coordinate_contract = _copy_dict(self.coordinate_contract)
        if not coordinate_contract:
            coordinate_contract = cv_image_coordinate_contract(
                source_kind=self.source_kind,
                source_image_artifact_ref=self.source_image_artifact_ref,
            )
        data = {
            "selection_id": self.selection_id,
            "source_kind": self.source_kind,
            "element_id": self.element_id,
            "region_id": self.region_id,
            "bbox": _copy_dict(self.bbox),
            "source_image_artifact_ref": self.source_image_artifact_ref,
            "coordinate_contract": coordinate_contract,
            "created_at": self.created_at,
            "metadata": _copy_dict(self.metadata),
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "SourceSelection":
        payload = data if isinstance(data, dict) else {}
        return cls(
            selection_id=str(payload.get("selection_id", "") or ""),
            source_kind=str(payload.get("source_kind", "") or ""),
            element_id=str(payload.get("element_id", "") or ""),
            region_id=str(payload.get("region_id", "") or ""),
            bbox=_copy_dict(payload.get("bbox")),
            source_image_artifact_ref=str(
                payload.get("source_image_artifact_ref", "") or ""
            ),
            coordinate_contract=_copy_dict(payload.get("coordinate_contract")),
            created_at=str(payload.get("created_at", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class ConfigSnapshot:
    schema_version: int = 1
    run_kind: str = ""
    method_key: str = ""
    runtime: str = ""
    single_method_params: Dict[str, Any] = field(default_factory=dict)
    linear_pipeline_spec: Dict[str, Any] = field(default_factory=dict)
    advanced_method_flow_spec: Dict[str, Any] = field(default_factory=dict)
    canonical_params: Dict[str, Any] = field(default_factory=dict)
    ui_params: Dict[str, Any] = field(default_factory=dict)
    normalization_notes: List[str] = field(default_factory=list)
    execution_recipe_graph: Dict[str, Any] = field(default_factory=dict)
    execution_recipe_hash: str = ""
    reproducibility_status: str = "lineage_unknown"
    root_recipe_node_id: str = ""
    lineage_refs: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "json_role": CV_CONFIG_SNAPSHOT_JSON_ROLE,
            "schema_version_semver": CV_RESULT_SCHEMA_VERSION,
            "schema_version": int(self.schema_version or 1),
            "created_at": str(
                _copy_dict(self.metadata).get("created_at") or _utc_now_iso()
            ),
            "producer": str(_copy_dict(self.metadata).get("producer") or "Screph"),
            "run_kind": self.run_kind,
            "method_key": self.method_key,
            "runtime": self.runtime,
            "single_method_params": _copy_dict(self.single_method_params),
            "linear_pipeline_spec": _copy_dict(self.linear_pipeline_spec),
            "advanced_method_flow_spec": _copy_dict(self.advanced_method_flow_spec),
            "canonical_params": _copy_dict(self.canonical_params),
            "ui_params": _copy_dict(self.ui_params),
            "normalization_notes": _copy_list(self.normalization_notes),
            "execution_recipe_graph": _copy_dict(self.execution_recipe_graph),
            "execution_recipe_hash": self.execution_recipe_hash,
            "recipe_hash": self.execution_recipe_hash,
            "reproducibility_status": (
                str(self.reproducibility_status or "lineage_unknown")
            ),
            "root_recipe_node_id": self.root_recipe_node_id,
            "lineage_refs": _copy_dict(self.lineage_refs),
            "metadata": _copy_dict(self.metadata),
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ConfigSnapshot":
        payload = data if isinstance(data, dict) else {}
        return cls(
            schema_version=int(payload.get("schema_version", 1) or 1),
            run_kind=str(payload.get("run_kind", "") or ""),
            method_key=str(payload.get("method_key", "") or ""),
            runtime=str(payload.get("runtime", "") or ""),
            single_method_params=_copy_dict(payload.get("single_method_params")),
            linear_pipeline_spec=_copy_dict(payload.get("linear_pipeline_spec")),
            advanced_method_flow_spec=_copy_dict(
                payload.get("advanced_method_flow_spec")
            ),
            canonical_params=_copy_dict(payload.get("canonical_params")),
            ui_params=_copy_dict(payload.get("ui_params")),
            normalization_notes=_copy_list(payload.get("normalization_notes")),
            execution_recipe_graph=_copy_dict(payload.get("execution_recipe_graph")),
            execution_recipe_hash=str(
                payload.get("execution_recipe_hash")
                or payload.get("recipe_hash")
                or ""
            ),
            reproducibility_status=str(
                payload.get("reproducibility_status", "lineage_unknown")
                or "lineage_unknown"
            ),
            root_recipe_node_id=str(payload.get("root_recipe_node_id", "") or ""),
            lineage_refs=_copy_dict(payload.get("lineage_refs")),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class CvRunRecord:
    run_id: str
    selection_id: str
    run_kind: str
    method_key: str = ""
    runtime: str = ""
    config_snapshot_ref: str = ""
    execution_recipe_ref: str = ""
    metrics_ref: str = ""
    outputs: CvRunOutputs = field(default_factory=CvRunOutputs)
    created_at: str = ""
    producer_version: str = ""
    status: str = ""
    human_note: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "run_id": self.run_id,
            "selection_id": self.selection_id,
            "run_kind": self.run_kind,
            "method_key": self.method_key,
            "runtime": self.runtime,
            "config_snapshot_ref": self.config_snapshot_ref,
            "execution_recipe_ref": self.execution_recipe_ref,
            "metrics_ref": self.metrics_ref,
            "outputs": self.outputs.to_dict(),
            "created_at": self.created_at,
            "producer_version": self.producer_version,
            "status": self.status,
            "human_note": self.human_note,
            "metadata": _copy_dict(self.metadata),
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "CvRunRecord":
        payload = data if isinstance(data, dict) else {}
        return cls(
            run_id=str(payload.get("run_id", "") or ""),
            selection_id=str(payload.get("selection_id", "") or ""),
            run_kind=str(payload.get("run_kind", "") or ""),
            method_key=str(payload.get("method_key", "") or ""),
            runtime=str(payload.get("runtime", "") or ""),
            config_snapshot_ref=str(payload.get("config_snapshot_ref", "") or ""),
            execution_recipe_ref=str(payload.get("execution_recipe_ref", "") or ""),
            metrics_ref=str(payload.get("metrics_ref", "") or ""),
            outputs=CvRunOutputs.from_dict(payload.get("outputs")),
            created_at=str(payload.get("created_at", "") or ""),
            producer_version=str(payload.get("producer_version", "") or ""),
            status=str(payload.get("status", "") or ""),
            human_note=str(payload.get("human_note", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class ResultManifest:
    schema_version: int = 1
    selections: List[SourceSelection] = field(default_factory=list)
    cv_runs: List[CvRunRecord] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        metadata = _copy_dict(self.metadata)
        payload = {
            "json_role": CV_RESULT_MANIFEST_JSON_ROLE,
            "schema_version_semver": CV_RESULT_SCHEMA_VERSION,
            "schema_version": int(self.schema_version or 1),
            "created_at": str(metadata.get("created_at") or _utc_now_iso()),
            "producer": str(metadata.get("producer") or "Screph"),
            "selections": [entry.to_dict() for entry in self.selections],
            "cv_runs": [entry.to_dict() for entry in self.cv_runs],
            "metadata": metadata,
        }
        artifact_root = str(metadata.get("artifact_root") or "").strip()
        if artifact_root:
            payload["artifact_root"] = artifact_root
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ResultManifest":
        payload = data if isinstance(data, dict) else {}
        return cls(
            schema_version=int(payload.get("schema_version", 1) or 1),
            selections=[
                SourceSelection.from_dict(entry)
                for entry in payload.get("selections", [])
                if isinstance(entry, dict)
            ],
            cv_runs=[
                CvRunRecord.from_dict(entry)
                for entry in payload.get("cv_runs", [])
                if isinstance(entry, dict)
            ],
            metadata=_copy_dict(payload.get("metadata")),
        )
