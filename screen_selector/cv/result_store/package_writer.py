from dataclasses import dataclass
from copy import deepcopy
from typing import Any, Dict, List, Optional
import json

import numpy as np

from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    ExtraOutputRecord,
    cv_output_coordinate_contract,
)
from project_core.storage import ArtifactRecord, ArtifactStore
from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter


CV_STRUCTURED_RESULT_SCHEMA_VERSION_SEMVER = "0.1.0"
CV_STRUCTURED_RESULT_PRODUCER = "Screph"
INLINE_STRUCTURED_RESULT_LIMIT_CHARS = 200

_RETURNED_PAYLOAD_KEYS = (
    "text",
    "ocr_text",
    "recognized_text",
    "ocr_data",
    "detections",
    "elements",
    "values",
    "transform",
    "data",
    "artifacts",
    "spatial_mapping",
    "warnings",
    "issues",
    "suppressed_exceptions",
)


def build_returned_data_projection(
    *,
    result_payloads: Optional[Dict[str, Any]],
    metrics_payload: Dict[str, Any],
    mask: Optional[np.ndarray],
    contours: Optional[List[np.ndarray]],
) -> Dict[str, Any]:
    """Build the canonical returned-data value used by storage and live views."""

    returned_data: Dict[str, Any] = {
        "mask": _safe_json_value(mask),
        "contours_count": int(len(contours or [])) if contours is not None else 0,
        "metrics_keys": sorted(str(key) for key in metrics_payload.keys()),
    }
    canonical_payloads = dict(result_payloads or {})
    for key in _RETURNED_PAYLOAD_KEYS:
        if key == "values" and key in canonical_payloads:
            from ..programmable.values import CVValuePayload
            value = canonical_payloads[key]
            if not isinstance(value, CVValuePayload):
                raise ValueError("Canonical values require CVValuePayload.")
            returned_data[key] = value.to_data()
        elif key in canonical_payloads and canonical_payloads.get(key) is not None:
            returned_data[key] = _safe_json_value(canonical_payloads.get(key))
        elif key != "transform" and key in metrics_payload and metrics_payload.get(key) is not None:
            returned_data[key] = _safe_json_value(metrics_payload.get(key))
    canonical_keys = sorted(
        key
        for key in _RETURNED_PAYLOAD_KEYS
        if canonical_payloads.get(key) is not None
    )
    if canonical_keys:
        returned_data["canonical_payload_keys"] = canonical_keys
    return returned_data


@dataclass
class CvOutputWriteResult:
    kind: str
    artifact_ref: str
    path: str
    envelope: ArtifactEnvelope


def image_size_px(value: Any) -> Dict[str, int]:
    if isinstance(value, np.ndarray) and value.size and value.ndim >= 2:
        height, width = value.shape[:2]
        return {"w": int(width), "h": int(height)}
    if hasattr(value, "width") and hasattr(value, "height"):
        try:
            if hasattr(value, "isNull") and bool(value.isNull()):
                return {}
            return {"w": int(value.width()), "h": int(value.height())}
        except Exception:
            return {}
    return {}


def write_png_output(
    store: ArtifactStore,
    artifact_ref: str,
    png_bytes: bytes,
    *,
    kind: str,
    role: str,
    producer: str,
    image_size_px_value: Optional[Dict[str, Any]] = None,
    output_coordinate_source_ref: str = "",
    coordinate_contract_override: Optional[Dict[str, Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    image_source: ArtifactRecord | None = None,
    source_window_px: tuple[int, int, int, int] | None = None,
    color_mode: str = "rgba",
    replace_alpha: bool = False,
) -> CvOutputWriteResult:
    size_px = dict(image_size_px_value or {})
    if image_source is not None:
        if source_window_px is None:
            raise ValueError("A reconstructible output requires a frozen pixel window")
        record = ImageArtifactWriter(store, producer=producer).derived(
            png_bytes, source=image_source, window_px=source_window_px,
            color_mode=color_mode, replace_alpha=replace_alpha, metadata=metadata,
        )
    else:
        record = store.write_bytes(
            artifact_ref,
            png_bytes,
            media_type="image/png",
            file_ext="png",
            producer=producer,
            metadata=dict(metadata or {}),
        )
    path = str(store.resolve_ref(record.artifact_ref))
    coordinate_contract = (
        deepcopy(coordinate_contract_override)
        if coordinate_contract_override is not None
        else cv_output_coordinate_contract(
            output_kind=kind,
            image_size_px=size_px,
            source_image_artifact_ref=output_coordinate_source_ref,
        )
    )
    if coordinate_contract_override is not None:
        declared_size = dict(coordinate_contract.get("image_size_px") or {})
        if declared_size != size_px:
            raise ValueError("CV output coordinate contract image size mismatch")
        transform = coordinate_contract.get("output_to_source_transform")
        if isinstance(transform, dict) and transform.get("source_frame_ref") == artifact_ref:
            transform["source_frame_ref"] = record.artifact_ref
    envelope = ArtifactEnvelope.from_record(
        record,
        kind=kind,
        role=role,
        path=path,
        size_px=size_px,
        coordinate_contract=coordinate_contract,
        metadata=dict(metadata or {}),
    )
    result = CvOutputWriteResult(
        kind=kind,
        artifact_ref=record.artifact_ref,
        path=path,
        envelope=envelope,
    )
    return result


def _safe_json_value(value: Any, *, depth: int = 0) -> Any:
    if isinstance(value, dict) and value.get("schema") == "screph.cv.values.v1":
        from ..programmable.values import CVValuePayload
        # The bounded values owner retains exact contents. Generic UI summaries
        # must not truncate this durable envelope or replace arrays by min/max.
        return CVValuePayload.from_data(value).to_data()
    if depth > 10:
        return {"type": type(value).__name__, "truncated": True}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, np.ndarray):
        summary: Dict[str, Any] = {
            "type": "ndarray",
            "shape": [int(item) for item in value.shape],
            "dtype": str(value.dtype),
            "size": int(value.size),
        }
        try:
            if value.size:
                summary["min"] = float(np.nanmin(value))
                summary["max"] = float(np.nanmax(value))
        except Exception:
            pass
        return summary
    if (
        hasattr(value, "width")
        and hasattr(value, "height")
        and value.__class__.__name__ == "QImage"
    ):
        try:
            return {
                "type": "qimage",
                "width": int(value.width()),
                "height": int(value.height()),
                "is_null": bool(value.isNull()),
            }
        except Exception:
            return {"type": "qimage"}
    if isinstance(value, dict):
        return {
            str(key): _safe_json_value(item, depth=depth + 1)
            for key, item in value.items()
            if str(key or "") not in {"qimg", "preview_qimg"}
        }
    if isinstance(value, (list, tuple)):
        return [_safe_json_value(item, depth=depth + 1) for item in value]
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return str(value)


def _json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _method_descriptor_snapshot(
    cv_mode: object,
    *,
    mode_source: str,
) -> Dict[str, Any]:
    methods: List[Dict[str, Any]] = []
    normalized_mode = str(getattr(cv_mode, "value", cv_mode) or "").strip()
    if not normalized_mode:
        return {
            "methods": methods,
            "error": "method catalog mode unavailable",
        }
    try:
        from screen_selector.cv.methods.core.registry import get_all_methods
        from screen_selector.cv.app_mode import parse_app_mode

        resolved_mode = parse_app_mode(normalized_mode)
    except Exception as exc:
        return {
            "methods": methods,
            "cv_mode": normalized_mode,
            "mode_source": str(mode_source or ""),
            "error": f"method catalog unavailable: {exc}",
        }

    for method in get_all_methods(cv_mode=resolved_mode):
        try:
            descriptor = method.get_descriptor()
            step_definition = method.get_step_definition()
            params = []
            defaults: Dict[str, Any] = {}
            if step_definition is not None:
                defaults = dict(getattr(step_definition, "default_params", {}) or {})
                for param in tuple(getattr(step_definition, "params", ()) or ()):
                    params.append(
                        {
                            "name": str(getattr(param, "name", "") or ""),
                            "kind": str(getattr(param, "kind", "") or ""),
                            "default": _safe_json_value(getattr(param, "default", None)),
                            "choices": [
                                {
                                    "value": _safe_json_value(
                                        getattr(choice, "value", "")
                                    ),
                                    "label": str(
                                        getattr(choice, "label", "") or ""
                                    ),
                                }
                                for choice in tuple(
                                    getattr(param, "choices", ()) or ()
                                )
                            ],
                        }
                    )
            methods.append(
                {
                    "name": str(getattr(descriptor, "name", "") or ""),
                    "display_name": str(
                        getattr(descriptor, "display_name", "") or ""
                    ),
                    "step_type": str(getattr(descriptor, "step_type", "") or ""),
                    "category": str(getattr(descriptor, "category", "") or ""),
                    "family": str(
                        getattr(
                            getattr(descriptor, "family", ""),
                            "value",
                            getattr(descriptor, "family", ""),
                        )
                        or ""
                    ),
                    "inputs": [
                        {
                            "key": str(getattr(port, "key", "") or ""),
                            "kind": str(
                                getattr(
                                    getattr(port, "kind", ""),
                                    "value",
                                    getattr(port, "kind", ""),
                                )
                                or ""
                            ),
                            "optional": bool(getattr(port, "optional", False)),
                        }
                        for port in tuple(getattr(descriptor, "inputs", ()) or ())
                    ],
                    "outputs": [
                        {
                            "key": str(getattr(port, "key", "") or ""),
                            "kind": str(
                                getattr(
                                    getattr(port, "kind", ""),
                                    "value",
                                    getattr(port, "kind", ""),
                                )
                                or ""
                            ),
                            "optional": bool(getattr(port, "optional", False)),
                        }
                        for port in tuple(getattr(descriptor, "outputs", ()) or ())
                    ],
                    "supports_pipeline": bool(
                        getattr(descriptor, "supports_pipeline", False)
                    ),
                    "supports_point_prompt": bool(
                        getattr(descriptor, "supports_point_prompt", False)
                    ),
                    "terminal_in_pipeline": bool(
                        getattr(descriptor, "terminal_in_pipeline", False)
                    ),
                    "params": params,
                    "default_params": _safe_json_value(defaults),
                }
            )
        except Exception as exc:
            methods.append(
                {
                    "method_class": type(method).__name__,
                    "error": str(exc),
                }
            )
    return {
        "json_role": "cv_method_catalog_snapshot",
        "schema_version": 1,
        "schema_version_semver": CV_STRUCTURED_RESULT_SCHEMA_VERSION_SEMVER,
        "producer": CV_STRUCTURED_RESULT_PRODUCER,
        "cv_mode": resolved_mode.value,
        "mode_source": str(mode_source or ""),
        "methods": methods,
    }


def _method_catalog_mode(
    algo_payload: Dict[str, Any],
    snapshot_payload: Dict[str, Any],
) -> tuple[str, str]:
    recipe = dict(snapshot_payload.get("execution_recipe_graph") or {})
    recipe_mode = str(recipe.get("cv_mode") or "").strip()
    if recipe_mode:
        return recipe_mode, "execution_recipe"

    linear_spec = _first_dict(
        snapshot_payload.get("linear_pipeline_spec"),
        snapshot_payload.get("linear_pipeline"),
        algo_payload.get("linear_pipeline"),
    )
    linear_mode = str(linear_spec.get("cv_mode") or "").strip()
    if linear_mode:
        return linear_mode, "linear_pipeline_spec"

    graph_spec = _first_dict(
        snapshot_payload.get("advanced_method_flow_spec"),
        snapshot_payload.get("advanced_method_flow"),
        algo_payload.get("advanced_method_flow"),
    )
    graph_mode = str(graph_spec.get("cv_mode") or "").strip()
    if graph_mode:
        return graph_mode, "advanced_method_flow_spec"

    declared_mode = str(algo_payload.get("cv_mode") or "").strip()
    if declared_mode:
        return declared_mode, "algorithm_payload"
    return "", ""


def _structured_result_artifact_payload(kind: str, payload: Any) -> Dict[str, Any]:
    return {
        "json_role": "cv_structured_result",
        "schema_version": 1,
        "schema_version_semver": CV_STRUCTURED_RESULT_SCHEMA_VERSION_SEMVER,
        "producer": CV_STRUCTURED_RESULT_PRODUCER,
        "kind": str(kind or "structured_result"),
        "payload": payload,
    }


def _first_dict(*values: Any) -> Dict[str, Any]:
    for value in values:
        if isinstance(value, dict) and value:
            return dict(value)
    return {}


class CvResultPackageWriter:
    def __init__(
        self,
        store: ArtifactStore,
        layout,
        *,
        producer: str,
        inline_limit_chars: int = INLINE_STRUCTURED_RESULT_LIMIT_CHARS,
    ) -> None:
        self._store = store
        self._layout = layout
        self._producer = producer
        self._inline_limit_chars = inline_limit_chars

    def write_structured_results(
        self,
        *,
        algo_payload: Dict[str, Any],
        snapshot_payload: Dict[str, Any],
        metrics_payload: Dict[str, Any],
        mask: Optional[np.ndarray],
        contours: Optional[List[np.ndarray]],
        structured_context: Optional[Dict[str, Any]],
        extra_records: List[ExtraOutputRecord],
        output_assets: List[ArtifactEnvelope],
        result_payloads: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        return [
            self._persist_structured_result(
                kind=kind,
                payload=payload,
                extra_records=extra_records,
                output_assets=output_assets,
            )
            for kind, payload in self._structured_result_candidates(
                algo_payload=algo_payload,
                snapshot_payload=snapshot_payload,
                metrics_payload=metrics_payload,
                mask=mask,
                contours=contours,
                structured_context=structured_context,
                result_payloads=result_payloads,
            )
        ]

    def _persist_structured_result(
        self,
        *,
        kind: str,
        payload: Any,
        extra_records: List[ExtraOutputRecord],
        output_assets: List[ArtifactEnvelope],
    ) -> Dict[str, Any]:
        safe_payload = _safe_json_value(payload)
        text = _json_text(safe_payload)
        descriptor: Dict[str, Any] = {
            "kind": str(kind or "structured_result"),
            "role": "structured_result",
            "size_chars": int(len(text)),
        }
        if len(text) <= max(0, int(self._inline_limit_chars)):
            descriptor["storage"] = "inline"
            descriptor["value"] = safe_payload
            return descriptor

        artifact_ref = self._layout.extra_output_ref(
            str(kind or "structured_result"),
            "json",
        )
        record = self._store.write_json(
            artifact_ref,
            _structured_result_artifact_payload(kind, safe_payload),
            producer=self._producer,
            metadata={
                "kind": str(kind or "structured_result"),
                "role": "structured_result",
            },
        )
        extra_record = ExtraOutputRecord(
            kind=str(kind or "structured_result"),
            artifact_ref=artifact_ref,
            mime="application/json",
            role="structured_result",
            metadata={"size_chars": int(len(text))},
        )
        envelope = ArtifactEnvelope.from_record(
            record,
            kind=str(kind or "structured_result"),
            role="structured_result",
            metadata={"size_chars": int(len(text))},
        )
        extra_records.append(extra_record)
        output_assets.append(envelope)
        descriptor.update(
            {
                "storage": "artifact",
                "ref": record.artifact_ref,
                "artifact_ref": record.artifact_ref,
                "mime": record.media_type,
                "sha256": record.content_sha256.removeprefix("sha256:"),
            }
        )
        return descriptor

    def _structured_result_candidates(
        self,
        *,
        algo_payload: Dict[str, Any],
        snapshot_payload: Dict[str, Any],
        metrics_payload: Dict[str, Any],
        mask: Optional[np.ndarray],
        contours: Optional[List[np.ndarray]],
        structured_context: Optional[Dict[str, Any]],
        result_payloads: Optional[Dict[str, Any]],
    ) -> List[tuple[str, Any]]:
        catalog_mode, catalog_mode_source = _method_catalog_mode(
            algo_payload,
            snapshot_payload,
        )
        candidates: List[tuple[str, Any]] = [
            (
                "method_catalog_snapshot",
                _method_descriptor_snapshot(
                    catalog_mode,
                    mode_source=catalog_mode_source,
                ),
            ),
        ]

        linear_pipeline_spec = _first_dict(
            snapshot_payload.get("linear_pipeline_spec"),
            snapshot_payload.get("linear_pipeline"),
            algo_payload.get("linear_pipeline"),
        )
        if linear_pipeline_spec:
            candidates.append(("linear_pipeline_spec", linear_pipeline_spec))

        graph_spec = _first_dict(
            snapshot_payload.get("advanced_method_flow_spec"),
            snapshot_payload.get("advanced_method_flow"),
            algo_payload.get("advanced_method_flow"),
        )
        if graph_spec:
            candidates.append(("advanced_method_flow_spec", graph_spec))

        metadata = dict(snapshot_payload.get("metadata") or {})
        advanced_export = _first_dict(
            metadata.get("advanced_linear_export"),
            snapshot_payload.get("advanced_linear_export"),
            algo_payload.get("advanced_linear_export"),
        )
        if advanced_export:
            candidates.append(("advanced_linear_export_spec", advanced_export))

        context = dict(structured_context or {})
        runtime_trace = (
            context.get("runtime_trace")
            or context.get("method_flow_trace")
            or metrics_payload.get("runtime_trace")
            or metrics_payload.get("method_flow_trace")
            or algo_payload.get("runtime_trace")
            or algo_payload.get("method_flow_trace")
        )
        if runtime_trace:
            candidates.append(("runtime_trace", runtime_trace))

        edge_payloads = (
            context.get("edge_payloads")
            or context.get("method_flow_edge_payloads")
            or metrics_payload.get("edge_payloads")
            or metrics_payload.get("method_flow_edge_payloads")
            or algo_payload.get("edge_payloads")
            or algo_payload.get("method_flow_edge_payloads")
        )
        if edge_payloads:
            candidates.append(("runtime_edge_payloads", edge_payloads))

        if metrics_payload.get("pipeline_steps"):
            candidates.append(("pipeline_steps", metrics_payload.get("pipeline_steps")))

        candidates.append(
            (
                "returned_data",
                build_returned_data_projection(
                    result_payloads=result_payloads,
                    metrics_payload=metrics_payload,
                    mask=mask,
                    contours=contours,
                ),
            )
        )

        return candidates
