"""Freeze the panel-owned CV trace for read-only Runtime inspection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from .runtime_trace_contracts import (
    CvRuntimeTraceError,
    CvRuntimeTraceSnapshot,
    CvTraceImage,
    CvTracePortPayload,
    CvTraceStage,
    portable_document,
)


def build_cv_runtime_trace_snapshot(
    panel: object,
    *,
    expected_source: str,
) -> CvRuntimeTraceSnapshot:
    """Copy the current exact trace; never runs or mutates the CV pipeline."""

    from ..variant_lab.editor_scope import active_scope
    scope = active_scope(panel)
    from ..frame_trials.runtime import active_trials
    trials = active_trials(panel)
    if trials is not None:
        from types import SimpleNamespace
        result = trials.selected_result
        if result is None:
            raise CvRuntimeTraceError("The selected trial frame has no current result.")
        panel = SimpleNamespace(_pipeline_step_previews=result.pipeline_trace, _pipeline_frame=result.frame)
    elif scope is not None:
        from types import SimpleNamespace
        run = scope.lab.selected_run()
        if run is None or run.frame is None:
            raise CvRuntimeTraceError("The selected case/input has no current run.")
        panel = SimpleNamespace(_pipeline_step_previews=run.trace, _pipeline_frame=run.frame)

    expected = str(expected_source or "").strip().lower()
    if expected not in {"linear", "graph"}:
        raise CvRuntimeTraceError(
            f"expected_source must be linear or graph, got {expected_source!r}"
        )
    raw_trace = getattr(panel, "_pipeline_step_previews", None)
    if not isinstance(raw_trace, Sequence) or isinstance(
        raw_trace,
        (str, bytes, bytearray),
    ):
        raise CvRuntimeTraceError("panel has no exact CV execution trace")
    entries = tuple(raw_trace)
    if not entries:
        raise CvRuntimeTraceError("CV execution trace is empty; run the pipeline first")
    if any(not isinstance(entry, Mapping) for entry in entries):
        raise CvRuntimeTraceError("CV execution trace contains a non-object entry")
    actual = _runtime_kind(panel, entries)
    if actual != expected:
        raise CvRuntimeTraceError(
            f"current trace belongs to {actual}, not requested {expected} runtime"
        )

    stages = tuple(
        _project_stage(entry, order=order)
        for order, entry in enumerate(entries)
    )
    metadata: dict[str, object] = {
        "runtime_kind": actual,
        "stage_count": len(stages),
    }
    pipeline_frame = getattr(panel, "_pipeline_frame", None)
    metrics = getattr(pipeline_frame, "metrics", None)
    if isinstance(metrics, Mapping):
        source_identity = metrics.get("pipeline_source_identity")
        if isinstance(source_identity, Mapping):
            metadata["pipeline_source_identity"] = portable_document(
                source_identity,
                "pipeline_source_identity",
            )
        for key in (
            "compiled_plan_schema_version",
            "compiled_plan_digest",
            "compiled_authoring_semantic_digest",
        ):
            if metrics.get(key) not in (None, ""):
                metadata[key] = portable_document(metrics[key], key)
    revision_payload = {
        "runtime_kind": actual,
        "metadata": metadata,
        "stages": [_stage_identity_document(stage) for stage in stages],
    }
    canonical = json.dumps(
        _mutable_json(revision_payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = "sha256:" + hashlib.sha256(canonical).hexdigest()
    return CvRuntimeTraceSnapshot(
        trace_id=f"cv.trace.{digest[7:31]}",
        trace_revision=digest,
        runtime_kind=actual,
        stages=stages,
        metadata=metadata,
    )


def _runtime_kind(panel: object, entries: Sequence[Mapping[str, Any]]) -> str:
    frame = getattr(panel, "_pipeline_frame", None)
    metrics = getattr(frame, "metrics", None)
    runtime = str(metrics.get("runtime") or "").strip() if isinstance(
        metrics,
        Mapping,
    ) else ""
    has_graph_roles = any(str(entry.get("trace_role") or "").strip() for entry in entries)
    if runtime == "advanced_method_flow":
        return "graph"
    if has_graph_roles:
        raise CvRuntimeTraceError(
            "CV trace has graph roles but its owner runtime is not "
            "advanced_method_flow"
        )
    if runtime in {"pipeline_linear", "linear_pipeline", "frame"}:
        return "linear"
    raise CvRuntimeTraceError(
        f"CV trace owner runtime is missing or unsupported: {runtime!r}"
    )


def _project_stage(entry: Mapping[str, Any], *, order: int) -> CvTraceStage:
    stage_id = str(entry.get("id") or "").strip()
    if not stage_id:
        raise CvRuntimeTraceError(
            f"execution trace stage at order {order} has no stable id"
        )
    stage_type = str(entry.get("type") or "").strip()
    if not stage_type:
        raise CvRuntimeTraceError(f"execution trace stage {stage_id} has no type")
    title = str(entry.get("title") or stage_type).strip()
    status = str(
        entry.get("runtime_state") or entry.get("status") or ""
    ).strip()
    execution_ms = _optional_number(entry.get("ms"), f"{stage_id}.ms")
    mask_coverage = _optional_number(
        entry.get("mask_cov"),
        f"{stage_id}.mask_cov",
    )
    image = _first_stage_image(entry)
    payloads = tuple(
        _project_payload(raw_payload, direction=direction, stage_id=stage_id)
        for direction, key in (("input", "input_payloads"), ("output", "output_payloads"))
        for raw_payload in _payload_collection(entry.get(key), stage_id, key)
    )
    warnings = tuple(
        text
        for key in ("warnings", "compat_warnings", "issues")
        for raw_warning in _warning_collection(entry.get(key), stage_id, key)
        if (text := _warning_text(raw_warning))
    )
    details = {
        key: portable_document(entry[key], f"{stage_id}.{key}")
        for key in (
            "family",
            "io",
            "trace_role",
            "exec_mode",
            "runtime_summary",
            "runtime_badge",
            "state_reason",
            "changes_geometry",
            "stop_pipeline",
            "stop_reason",
            "output_modes",
            "debug",
        )
        if entry.get(key) not in (None, "", [], {}, ())
    }
    return CvTraceStage(
        stage_id=stage_id,
        stage_type=stage_type,
        title=title,
        order=order,
        status=status,
        execution_ms=execution_ms,
        mask_coverage=mask_coverage,
        image=image,
        payloads=payloads,
        warnings=warnings,
        details=details,
    )


def _payload_collection(value: object, stage_id: str, field_name: str) -> tuple:
    if value in (None, (), []):
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise CvRuntimeTraceError(f"{stage_id}.{field_name} must be a list")
    if any(not isinstance(item, Mapping) for item in value):
        raise CvRuntimeTraceError(
            f"{stage_id}.{field_name} contains a non-object payload"
        )
    return tuple(value)


def _warning_collection(value: object, stage_id: str, field_name: str) -> tuple:
    if value in (None, (), []):
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise CvRuntimeTraceError(f"{stage_id}.{field_name} must be a list")
    return tuple(value)


def _project_payload(
    payload: Mapping[str, Any],
    *,
    direction: str,
    stage_id: str,
) -> CvTracePortPayload:
    port_key = str(payload.get("port_key") or "").strip()
    if not port_key:
        raise CvRuntimeTraceError(
            f"{stage_id} {direction} payload has no exact port_key"
        )
    kind = str(payload.get("kind") or "").strip()
    if not kind:
        raise CvRuntimeTraceError(
            f"{stage_id}.{direction}.{port_key} has no payload kind"
        )
    debug = payload.get("debug") or {}
    table = payload.get("table") or {}
    if not isinstance(debug, Mapping) or not isinstance(table, Mapping):
        raise CvRuntimeTraceError(
            f"{stage_id}.{direction}.{port_key} debug/table must be objects"
        )
    available = payload.get("available")
    if not isinstance(available, bool):
        raise CvRuntimeTraceError(
            f"{stage_id}.{direction}.{port_key} available must be explicit"
        )
    return CvTracePortPayload(
        direction=direction,
        port_key=port_key,
        label=str(payload.get("label") or port_key),
        kind=kind,
        available=available,
        summary=str(payload.get("summary") or ""),
        debug=debug,
        table=table,
    )


def _first_stage_image(entry: Mapping[str, Any]) -> CvTraceImage | None:
    candidates = [entry.get("qimg")]
    for collection_name in ("output_payloads", "input_payloads"):
        collection = entry.get(collection_name)
        if isinstance(collection, Sequence) and not isinstance(
            collection,
            (str, bytes, bytearray),
        ):
            candidates.extend(
                payload.get("preview_qimg")
                for payload in collection
                if isinstance(payload, Mapping)
            )
    for candidate in candidates:
        projected = _qimage_to_trace_image(candidate)
        if projected is not None:
            return projected
    return None


def _qimage_to_trace_image(value: object) -> CvTraceImage | None:
    from PySide6.QtGui import QImage

    if not isinstance(value, QImage) or value.isNull():
        return None
    converted = value.convertToFormat(QImage.Format.Format_ARGB32)
    if converted.isNull():
        raise CvRuntimeTraceError("QImage conversion to exact BGRA failed")
    stride = converted.bytesPerLine()
    size_bytes = converted.sizeInBytes()
    pixels = bytes(converted.constBits()[:size_bytes])
    return CvTraceImage(
        width=converted.width(),
        height=converted.height(),
        stride=stride,
        pixels=pixels,
    )


def _optional_number(value: object, field_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CvRuntimeTraceError(f"{field_name} must be numeric")
    return float(value)


def _warning_text(value: object) -> str:
    if isinstance(value, Mapping):
        return str(value.get("message") or value.get("code") or "").strip()
    return str(value or "").strip()


def _stage_identity_document(stage: CvTraceStage) -> dict[str, object]:
    return {
        "stage_id": stage.stage_id,
        "stage_type": stage.stage_type,
        "title": stage.title,
        "order": stage.order,
        "status": stage.status,
        "execution_ms": stage.execution_ms,
        "mask_coverage": stage.mask_coverage,
        "image_digest": stage.image.content_digest if stage.image else None,
        "image_width": stage.image.width if stage.image else None,
        "image_height": stage.image.height if stage.image else None,
        "warnings": stage.warnings,
        "details": stage.details,
        "payloads": [
            {
                "direction": payload.direction,
                "port_key": payload.port_key,
                "label": payload.label,
                "kind": payload.kind,
                "available": payload.available,
                "summary": payload.summary,
                "debug": payload.debug,
                "table": payload.table,
            }
            for payload in stage.payloads
        ],
    }


def _mutable_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _mutable_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_mutable_json(item) for item in value]
    return value


__all__ = ["build_cv_runtime_trace_snapshot"]
