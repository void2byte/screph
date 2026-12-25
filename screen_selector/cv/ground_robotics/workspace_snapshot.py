from __future__ import annotations

from typing import Any, Mapping

from screen_selector.cv.ground_robotics.agent_provider import (
    GroundRoboticsCvAgentProvider,
)


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _plan_summary(plan: object) -> dict[str, Any]:
    payload = _to_mapping(plan)
    if not payload:
        return {"available": False}
    try:
        snapshot = GroundRoboticsCvAgentProvider().build_snapshot(plan=payload)
    except Exception as exc:
        return {
            "available": True,
            "error": str(exc),
            "plan_id": str(payload.get("plan_id") or ""),
        }
    ground = _mapping(snapshot.get("ground_robotics"))
    summary = _mapping(ground.get("plan"))
    pipeline = _mapping(snapshot.get("pipeline"))
    return {
        "available": True,
        "schema_version": str(summary.get("schema_version") or ""),
        "plan_id": str(summary.get("plan_id") or ""),
        "mission_id": str(summary.get("mission_id") or ""),
        "sensor_bundle_ref": str(summary.get("sensor_bundle_ref") or ""),
        "action_count": int(summary.get("action_count") or 0),
        "step_count": int(summary.get("step_count") or 0),
        "validation_codes": [
            str(item)
            for item in list(pipeline.get("validation_codes") or [])
            if str(item or "").strip()
        ],
    }


def _markup_summary(markup_refs: object) -> dict[str, Any]:
    payload = _to_mapping(markup_refs)
    summary = _mapping(payload.get("summary"))
    refs = [
        item for item in list(payload.get("refs") or []) if isinstance(item, Mapping)
    ]
    return {
        "available": bool(payload),
        "source_id": str(payload.get("source_id") or ""),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "candidate_count": int(summary.get("candidate_count") or len(refs) or 0),
    }


def _sensor_summary(sensor_context: object) -> dict[str, Any]:
    payload = _to_mapping(sensor_context)
    if not payload:
        return {"available": False}
    try:
        snapshot = GroundRoboticsCvAgentProvider().build_snapshot(
            sensor_context=payload
        )
    except Exception as exc:
        return {
            "available": True,
            "error": str(exc),
            "source_id": str(payload.get("source_id") or ""),
        }
    ground = _mapping(snapshot.get("ground_robotics"))
    time_contract = _mapping(ground.get("time_contract"))
    transform_contract = _mapping(ground.get("transform_contract"))
    return {
        "available": True,
        "schema_version": str(payload.get("schema_version") or ""),
        "source_id": str(payload.get("source_id") or ""),
        "source_kind": str(payload.get("source_kind") or ""),
        "sensor_bundle_ref": str(payload.get("sensor_bundle_ref") or ""),
        "stream_count": len(list(ground.get("stream_summary") or [])),
        "sync_status": str(time_contract.get("sync_status") or ""),
        "clock_domain_count": len(list(time_contract.get("clock_domains") or [])),
        "missing_tf_edges": len(list(transform_contract.get("missing_edges") or [])),
        "stale_tf_edges": len(list(transform_contract.get("stale_edges") or [])),
        "calibration_status": str(ground.get("calibration_status") or ""),
    }


def _sensor_summary_with_panel_error(
    panel: object,
    sensor_context: object,
) -> dict[str, Any]:
    summary = _sensor_summary(sensor_context)
    error = str(
        getattr(panel, "ground_robotics_cv_sensor_context_error", None) or ""
    ).strip()
    if not error:
        return summary
    candidates = [
        dict(item)
        for item in list(
            getattr(panel, "ground_robotics_cv_sensor_context_candidates", None) or []
        )
        if isinstance(item, Mapping)
    ]
    return {
        **summary,
        "available": False,
        "error": error,
        "candidate_count": len(candidates),
        "candidates": candidates,
    }


def _review_summary(review: object) -> dict[str, Any]:
    payload = _to_mapping(review)
    return {
        "available": bool(payload),
        "decision_id": str(payload.get("decision_id") or ""),
        "decision": str(payload.get("decision") or ""),
        "source_id": str(payload.get("source_id") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
    }


def _promotion_summary(
    promotion: object,
    *,
    canvas: object | None = None,
) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        summarize_candidate_to_markup_apply_preview,
    )

    payload = _to_mapping(promotion)
    operations = [
        item
        for item in list(payload.get("operations") or [])
        if isinstance(item, Mapping) and item.get("target_kind") == "element"
    ]
    return {
        "available": bool(payload),
        "schema_version": str(payload.get("schema_version") or ""),
        "state": "applied" if payload.get("applied") else "draft",
        "element_id": str(payload.get("element_id") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "elements": len(operations),
        "apply_preview": summarize_candidate_to_markup_apply_preview(
            payload,
            canvas=canvas,
            operation_label="Ground robotics candidate-to-markup",
        ),
    }


def _export_summary(export: object) -> dict[str, Any]:
    payload = _to_mapping(export)
    metadata = payload.get("metadata")
    metadata_map = metadata if isinstance(metadata, Mapping) else {}
    artifacts = [
        item
        for item in list(payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    review_refs = [
        str(item)
        for item in list(payload.get("review_decision_refs") or [])
        if str(item or "").strip()
    ]
    if str(payload.get("review_decision_ref") or "").strip():
        review_refs.append(str(payload.get("review_decision_ref")))
    return {
        "available": bool(payload),
        "state": "draft" if _is_export_draft(payload) else "exported",
        "schema_version": str(payload.get("schema_version") or ""),
        "session_id": str(payload.get("session_id") or ""),
        "run_id": str(payload.get("run_id") or ""),
        "artifact_count": len(artifacts),
        "review_ref_count": len(review_refs),
        "publishes_control": bool(payload.get("publishes_control", False)),
        "markup_refs_ref": str(payload.get("markup_refs_ref") or ""),
        "projection_manifest_ref": str(
            metadata_map.get("projection_manifest_ref") or ""
        ),
    }


def _mcap_preflight_summary(value: object) -> dict[str, Any]:
    payload = _to_mapping(value)
    if not payload:
        return {"available": False}
    capability = _mapping(payload.get("capability"))
    preflight = _mapping(payload.get("preflight"))
    channels = [
        item
        for item in list(preflight.get("channels") or [])
        if isinstance(item, Mapping)
    ]
    missing = [
        str(item)
        for item in list(preflight.get("missing_serializers") or [])
        if str(item or "").strip()
    ]
    return {
        "available": bool(payload.get("available", False)),
        "run_id": str(payload.get("run_id") or preflight.get("run_id") or ""),
        "backend_id": str(capability.get("backend_id") or ""),
        "reason": str(capability.get("reason") or ""),
        "channel_count": len(channels),
        "missing_serializers": missing,
    }


def _is_export_draft(payload: Mapping[str, Any]) -> bool:
    return bool(payload) and not bool(
        str(payload.get("export_ref") or payload.get("manifest_ref") or "").strip()
    )
