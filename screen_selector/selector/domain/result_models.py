from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List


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
            artifact_ref=str(payload.get("artifact_ref", "") or ""),
            mime=str(payload.get("mime", "") or ""),
            role=str(payload.get("role", "") or ""),
            label=str(payload.get("label", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class CvRunOutputs:
    standard: StandardOutputBundle = field(default_factory=StandardOutputBundle)
    extra: List[ExtraOutputRecord] = field(default_factory=list)
    primary_output_kind: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "standard": self.standard.to_dict(),
            "extra": [entry.to_dict() for entry in self.extra],
            "primary_output_kind": self.primary_output_kind,
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "CvRunOutputs":
        payload = data if isinstance(data, dict) else {}
        return cls(
            standard=StandardOutputBundle.from_dict(payload.get("standard")),
            extra=[
                ExtraOutputRecord.from_dict(entry)
                for entry in payload.get("extra", [])
                if isinstance(entry, dict)
            ],
            primary_output_kind=str(payload.get("primary_output_kind", "") or ""),
        )


@dataclass
class ArtifactRecord:
    artifact_ref: str
    content_hash: str
    media_type: str = ""
    file_ext: str = ""
    size_bytes: int = 0
    created_at: str = ""
    producer: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "artifact_ref": self.artifact_ref,
            "content_hash": self.content_hash,
            "media_type": self.media_type,
            "file_ext": self.file_ext,
            "size_bytes": int(self.size_bytes or 0),
            "created_at": self.created_at,
            "producer": self.producer,
            "metadata": _copy_dict(self.metadata),
        }
        return {key: value for key, value in data.items() if not _is_empty(value)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ArtifactRecord":
        payload = data if isinstance(data, dict) else {}
        return cls(
            artifact_ref=str(payload.get("artifact_ref", "") or ""),
            content_hash=str(payload.get("content_hash", "") or ""),
            media_type=str(payload.get("media_type", "") or ""),
            file_ext=str(payload.get("file_ext", "") or ""),
            size_bytes=int(payload.get("size_bytes", 0) or 0),
            created_at=str(payload.get("created_at", "") or ""),
            producer=str(payload.get("producer", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class SourceSelection:
    selection_id: str
    source_kind: str
    element_id: str = ""
    region_id: str = ""
    bbox: Dict[str, Any] = field(default_factory=dict)
    source_image_artifact_ref: str = ""
    created_at: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "selection_id": self.selection_id,
            "source_kind": self.source_kind,
            "element_id": self.element_id,
            "region_id": self.region_id,
            "bbox": _copy_dict(self.bbox),
            "source_image_artifact_ref": self.source_image_artifact_ref,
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
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "schema_version": int(self.schema_version or 1),
            "run_kind": self.run_kind,
            "method_key": self.method_key,
            "runtime": self.runtime,
            "single_method_params": _copy_dict(self.single_method_params),
            "linear_pipeline_spec": _copy_dict(self.linear_pipeline_spec),
            "advanced_method_flow_spec": _copy_dict(self.advanced_method_flow_spec),
            "canonical_params": _copy_dict(self.canonical_params),
            "ui_params": _copy_dict(self.ui_params),
            "normalization_notes": _copy_list(self.normalization_notes),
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
    metrics_ref: str = ""
    outputs: CvRunOutputs = field(default_factory=CvRunOutputs)
    created_at: str = ""
    producer_version: str = ""
    status: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "run_id": self.run_id,
            "selection_id": self.selection_id,
            "run_kind": self.run_kind,
            "method_key": self.method_key,
            "runtime": self.runtime,
            "config_snapshot_ref": self.config_snapshot_ref,
            "metrics_ref": self.metrics_ref,
            "outputs": self.outputs.to_dict(),
            "created_at": self.created_at,
            "producer_version": self.producer_version,
            "status": self.status,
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
            metrics_ref=str(payload.get("metrics_ref", "") or ""),
            outputs=CvRunOutputs.from_dict(payload.get("outputs")),
            created_at=str(payload.get("created_at", "") or ""),
            producer_version=str(payload.get("producer_version", "") or ""),
            status=str(payload.get("status", "") or ""),
            metadata=_copy_dict(payload.get("metadata")),
        )


@dataclass
class ResultManifest:
    schema_version: int = 1
    selections: List[SourceSelection] = field(default_factory=list)
    cv_runs: List[CvRunRecord] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": int(self.schema_version or 1),
            "selections": [entry.to_dict() for entry in self.selections],
            "cv_runs": [entry.to_dict() for entry in self.cv_runs],
            "metadata": _copy_dict(self.metadata),
        }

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
