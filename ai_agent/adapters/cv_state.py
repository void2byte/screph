"""Read current CV owner state without retaining a second state snapshot."""

from __future__ import annotations

from typing import Any, Mapping
import hashlib
import json
from ai_agent.adapters.cv_evidence import (
    _agent_apply_preview_context,
    _agent_canonical_evidence_context,
    _agent_export_readiness_context,
)
from ai_agent.adapters.cv_payloads import (
    _call_noarg,
    _combo_snapshot,
    _compact_mapping,
    _mapping,
    _rect_payload,
    _safe_len,
    _safe_text,
    _shape_for,
)

import logging

logger = logging.getLogger(__name__)


def _cv_program_runtime_summary(state: Mapping[str, Any]) -> dict[str, Any]:
    app_mode = _mapping(state.get("app_mode"))
    program_runtime = _mapping(state.get("program_runtime"))
    from screen_selector.cv.mode_runtime import mode_runtime_ready
    from screen_selector.program_mode_runtime import (
        program_mode_runtime_blocking_reasons,
        program_mode_runtime_primary_blocking_code,
        program_mode_runtime_ready,
    )

    return {
        "cv_mode": str(app_mode.get("cv_mode") or ""),
        "selector_mode": str(app_mode.get("selector_mode") or ""),
        "mode_runtime_ready": mode_runtime_ready(app_mode),
        "program_mode": str(program_runtime.get("program_mode") or ""),
        "program_runtime_ready": program_mode_runtime_ready(program_runtime),
        "program_runtime_reason": (
            program_mode_runtime_primary_blocking_code(program_runtime) or "none"
        ),
        "program_runtime_blockers": len(
            program_mode_runtime_blocking_reasons(program_runtime)
        ),
    }


def build_cv_state_snapshot(cv: object) -> dict[str, Any]:
    from .cv_practice import practice_context
    warnings: list[str] = []
    app_mode = _app_mode_snapshot(cv, warnings)
    cv_mode = str(app_mode.get("cv_mode") or "").strip()
    state = {
        "panel_class": type(cv).__name__,
        "app_mode": app_mode,
        "program_runtime": _program_mode_snapshot(cv, app_mode, warnings),
        "mode": _mode_snapshot(cv, warnings),
        "method_params": _method_params_snapshot(cv, warnings),
        "pipeline": _pipeline_snapshot(cv, warnings),
        "roi": _roi_snapshot(cv, warnings),
        "outputs": _outputs_snapshot(cv, warnings),
        "metrics": _metrics_snapshot(cv, warnings),
        "workspace": _mode_workspace_context_snapshot(cv, cv_mode, warnings),
        "practice": practice_context(cv),
        "warnings": warnings,
    }
    return state


def _app_mode_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    from screen_selector.cv.mode_runtime import build_mode_runtime_snapshot

    return build_mode_runtime_snapshot(
        cv,
        warnings=warnings,
        context="AIAgentCVState",
    )


def _program_mode_snapshot(
    cv: object,
    app_mode: Mapping[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    from screen_selector.program_mode_runtime import (
        build_program_mode_runtime_snapshot,
    )

    return build_program_mode_runtime_snapshot(
        cv,
        mode_runtime=app_mode,
        warnings=warnings,
        context="AIAgentCVState",
    )


def _mode_workspace_context_snapshot(
    cv: object,
    cv_mode: str,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    mode = str(cv_mode or "").strip().lower()
    result: dict[str, Any] = {}
    if mode == "general":
        # Typed subject contexts coexist without rewriting their origin mode.
        result["domain_workspaces"] = {
            domain: _mode_workspace_context_snapshot(cv, domain, warnings)
            for domain in ("industrial", "uav")
        }
    if mode in {"industrial", "uav"}:
        try:
            if mode == "industrial":
                from screen_selector.cv.panel.industrial_workspace import (
                    industrial_workspace_snapshot,
                )

                snapshot = industrial_workspace_snapshot(cv)
            else:
                from screen_selector.cv.panel.uav_workspace import (
                    uav_workspace_snapshot,
                )

                snapshot = uav_workspace_snapshot(cv)
        except Exception:
            logger.exception(
                "agent.cv.%s_workspace_snapshot_failed",
                mode,
            )
            if warnings is not None:
                warnings.append(f"{mode}.workspace_snapshot: failed")
            result = {
                "cv_mode": mode,
                "available": False,
                "error": f"{mode}_workspace_snapshot_failed",
            }
        else:
            result = {
                "cv_mode": mode,
                "available": True,
                "canonical_evidence": (
                    _agent_canonical_evidence_context(
                        _mapping(snapshot.get("canonical_evidence"))
                    )
                ),
                "apply_preview": _agent_apply_preview_context(
                    _mapping(
                        _mapping(snapshot.get("promotion_patch")).get("apply_preview")
                    )
                ),
            }
            if mode == "industrial":
                result["export_readiness"] = _agent_export_readiness_context(
                    _mapping(snapshot.get("export_readiness"))
                )
    sequence_context = _sequence_workspace_context_state(
        cv,
        warnings=warnings,
    )
    if sequence_context.get("active"):
        result["sequence"] = sequence_context
    return result


def _sequence_workspace_context_state(
    cv: object,
    *,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    host = getattr(cv, "mw", None) or getattr(cv, "main_window", None)
    adapter = getattr(host, "sequence_agent_context_adapter", None)
    if adapter is None:
        adapter = getattr(cv, "sequence_agent_context_adapter", None)
    if adapter is None:
        return {}
    builder = getattr(adapter, "build_snapshot", None)
    if not callable(builder):
        return _sequence_workspace_context_failure(
            "sequence_agent_adapter_invalid",
            warnings=warnings,
        )
    try:
        snapshot = builder()
        serializer = getattr(snapshot, "to_dict", None)
        payload = (
            serializer()
            if callable(serializer)
            else dict(snapshot) if isinstance(snapshot, Mapping) else None
        )
    except Exception:
        logger.exception("agent.cv.sequence_workspace_snapshot_failed")
        return _sequence_workspace_context_failure(
            "sequence_agent_snapshot_failed",
            warnings=warnings,
        )
    if not isinstance(payload, Mapping):
        return _sequence_workspace_context_failure(
            "sequence_agent_snapshot_invalid",
            warnings=warnings,
        )
    try:
        encoded = json.dumps(
            dict(payload),
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        normalized = json.loads(encoded.decode("utf-8"))
    except (TypeError, ValueError, OverflowError):
        return _sequence_workspace_context_failure(
            "sequence_agent_snapshot_invalid",
            warnings=warnings,
        )
    if len(encoded) > 8192 or not _valid_sequence_workspace_context(normalized):
        return _sequence_workspace_context_failure(
            "sequence_agent_snapshot_invalid",
            warnings=warnings,
        )
    return normalized


def _valid_sequence_workspace_context(
    payload: Mapping[str, Any],
) -> bool:
    if payload.get("schema_version") != "sequence-agent-context.v1":
        return False
    active = payload.get("active")
    available = payload.get("available")
    status = str(payload.get("status") or "").strip().lower()
    revision = str(payload.get("context_revision") or "").strip()
    digest = str(payload.get("context_digest") or "").strip()
    if not isinstance(active, bool) or not isinstance(available, bool):
        return False
    if status not in {
        "inactive",
        "ready",
        "partial",
        "unavailable",
        "failed",
    }:
        return False
    if len(revision) != 71 or not revision.startswith("sha256:"):
        return False
    try:
        int(revision[7:], 16)
    except ValueError:
        return False
    if not active:
        return status == "inactive" and not available
    if available:
        return status in {"ready", "partial"} and bool(digest)
    return status in {"unavailable", "failed"}


def _sequence_workspace_context_failure(
    code: str,
    *,
    warnings: list[str] | None,
) -> dict[str, Any]:
    normalized_code = str(code or "sequence_agent_context_failed")
    if warnings is not None:
        warnings.append(f"sequence.workspace_context: {normalized_code}")
    base = {
        "schema_version": "sequence-agent-context.v1",
        "active": True,
        "available": False,
        "status": "failed",
        "context_digest": "",
        "issue_codes": [normalized_code],
        "message": "Sequence agent context is unavailable.",
    }
    encoded = json.dumps(
        base,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return {
        **base,
        "context_revision": ("sha256:" + hashlib.sha256(encoded).hexdigest()),
    }


def _mode_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    mode_box = getattr(cv, "mode_box", None)
    single_method_box = getattr(cv, "single_method_box", None)
    editor = getattr(cv, "method_params_editor", None)
    editor_mode = _call_noarg(editor, "get_mode", warnings, "method_params.get_mode")
    runtime_override = _safe_text(getattr(cv, "_runtime_algo_mode_override", ""))
    ui_mode_data, ui_mode_text = _combo_snapshot(mode_box, warnings, "mode_box")
    method_data, method_text = _combo_snapshot(
        single_method_box,
        warnings,
        "single_method_box",
    )
    current_mode = (
        runtime_override
        or _safe_text(editor_mode)
        or _safe_text(method_data)
        or _safe_text(method_text)
        or _safe_text(ui_mode_data)
        or _safe_text(ui_mode_text)
    )
    method = (
        _safe_text(method_data)
        or _safe_text(method_text)
        or _safe_text(editor_mode)
        or current_mode
    )
    return {
        "current_mode": current_mode,
        "ui_mode": _safe_text(ui_mode_data) or _safe_text(ui_mode_text),
        "method": method,
        "editor_mode": _safe_text(editor_mode),
        "runtime_override": runtime_override,
    }


def _method_params_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    editor = getattr(cv, "method_params_editor", None)
    if editor is None:
        return {"available": False, "mode": "", "count": 0, "params": {}}
    mode = _call_noarg(editor, "get_mode", warnings, "method_params.get_mode")
    params = _call_noarg(editor, "get_params", warnings, "method_params.get_params")
    params_map = _compact_mapping(params)
    return {
        "available": True,
        "mode": _safe_text(mode),
        "count": len(params_map),
        "params": params_map,
    }


def _pipeline_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    editor = getattr(cv, "pipeline_editor", None)
    if editor is None:
        return {
            "available": False,
            "runtime_mode": "",
            "linear_steps": 0,
            "enabled_linear_steps": 0,
            "linear_step_types": [],
            "graph_nodes": 0,
            "graph_edges": 0,
            "graph_node_types": [],
        }
    runtime_mode = _safe_text(
        _call_noarg(editor, "get_runtime_mode_key", warnings, "pipeline.runtime_mode")
    )
    spec = _call_noarg(editor, "get_spec", warnings, "pipeline.get_spec")
    graph_spec = _call_noarg(
        editor, "get_graph_spec", warnings, "pipeline.get_graph_spec"
    )
    steps = list(getattr(spec, "steps", []) or []) if spec is not None else []
    nodes = (
        list(getattr(graph_spec, "nodes", []) or []) if graph_spec is not None else []
    )
    edges = (
        list(getattr(graph_spec, "edges", []) or []) if graph_spec is not None else []
    )
    return {
        "available": True,
        "runtime_mode": runtime_mode,
        "linear_steps": len(steps),
        "enabled_linear_steps": sum(
            1 for step in steps if bool(getattr(step, "enabled", True))
        ),
        "linear_step_types": [
            _safe_text(getattr(step, "type", "")) for step in steps[:12]
        ],
        "graph_nodes": len(nodes),
        "graph_edges": len(edges),
        "graph_node_types": [
            _safe_text(getattr(node, "node_type", "")) for node in nodes[:12]
        ],
    }


def _roi_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    roi = getattr(cv, "last_roi", None)
    rect = getattr(cv, "last_roi_rect", None)
    roi_error = getattr(cv, "last_roi_error", None)
    return {
        "available": roi is not None,
        "shape": _shape_for(roi),
        "rect": _rect_payload(rect, warnings),
        "error": _compact_mapping(roi_error),
    }


def _outputs_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    return {
        "mask": getattr(cv, "last_mask", None) is not None,
        "contours_count": _safe_len(
            getattr(cv, "last_contours", None), warnings, "last_contours"
        ),
        "detections_count": _safe_len(
            getattr(cv, "last_detections", None), warnings, "last_detections"
        ),
        "elements_count": _safe_len(
            getattr(cv, "last_elements", None), warnings, "last_elements"
        ),
        "text": bool(_safe_text(getattr(cv, "last_text", ""))),
    }


def _metrics_snapshot(cv: object, warnings: list[str]) -> dict[str, Any]:
    metrics = getattr(cv, "last_metrics", None)
    return _compact_mapping(metrics, max_items=40)
