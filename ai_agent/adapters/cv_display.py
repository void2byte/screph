"""CV workspace context chips and user-facing action summaries; no state mutation."""

from __future__ import annotations

from typing import Any, Mapping
from PySide6.QtCore import QCoreApplication
from ai_agent.adapters.cv_evidence import (
    _agent_artifact_health,
    _agent_artifact_health_reason,
    _agent_non_negative_int,
    _agent_status_key,
)
from ai_agent.adapters.cv_payloads import (
    _mapping,
    _safe_text,
)


def build_cv_context_chips(state: Mapping[str, Any]) -> list[dict[str, str]]:
    app_mode = _mapping(state.get("app_mode"))
    program_runtime = _mapping(state.get("program_runtime"))
    cv_mode_profile = _mapping(app_mode.get("cv_mode_profile"))
    selector_profile = _mapping(app_mode.get("selector_profile"))
    mode = _mapping(state.get("mode"))
    params = _mapping(state.get("method_params"))
    pipeline = _mapping(state.get("pipeline"))
    roi = _mapping(state.get("roi"))
    outputs = _mapping(state.get("outputs"))
    workspace = _mapping(state.get("workspace"))
    sequence = _mapping(workspace.get("sequence"))
    canonical_evidence = _mapping(workspace.get("canonical_evidence"))
    export_readiness = _mapping(workspace.get("export_readiness"))
    apply_preview = _mapping(workspace.get("apply_preview"))

    chips = [
        _chip(
            "cv_mode",
            app_mode.get("cv_mode")
            or mode.get("ui_mode")
            or mode.get("current_mode")
            or "",
        ),
        _chip("mode_runtime", _mode_runtime_chip_value(app_mode)),
        _chip("program_mode", program_runtime.get("program_mode") or ""),
        _chip("program_runtime", _program_runtime_chip_value(program_runtime)),
        _chip("cv_workflow", _workflow_chip_value(cv_mode_profile)),
        _chip("selector_mode", app_mode.get("selector_mode") or ""),
        _chip("selector_workflow", _workflow_chip_value(selector_profile)),
        _chip("method", mode.get("method") or params.get("mode") or ""),
        _chip("params", str(params.get("count") or 0)),
        _chip("pipeline", _pipeline_chip_value(pipeline)),
        _chip("roi", "available" if roi.get("available") else "missing"),
        _chip("outputs", _outputs_chip_value(outputs)),
        _chip("sequence", _sequence_chip_value(sequence)),
        _chip(
            "canonical_evidence",
            _canonical_evidence_chip_value(canonical_evidence),
        ),
        _chip("export_readiness", _export_readiness_chip_value(export_readiness)),
        _chip("apply_preview", _apply_preview_chip_value(apply_preview)),
    ]
    return [chip for chip in chips if chip["value"]]


def _chip(label: str, value: object) -> dict[str, str]:
    return {"label": str(label), "value": _safe_text(value)}


def _workflow_chip_value(profile: Mapping[str, Any]) -> str:
    if not profile:
        return ""
    if bool(profile.get("workflow_ready")):
        return ""
    maturity = _safe_text(profile.get("maturity") or "unknown")
    reason = _safe_text(profile.get("blocked_reason") or "not_ready")
    return f"{maturity}; ready=false; reason={reason}"


def _mode_runtime_chip_value(app_mode: Mapping[str, Any]) -> str:
    if not app_mode:
        return ""
    from screen_selector.cv.mode_runtime import (
        mode_runtime_blocking_reasons,
        mode_runtime_primary_blocking_code,
        mode_runtime_ready,
    )

    if mode_runtime_ready(app_mode):
        return ""
    reason = mode_runtime_primary_blocking_code(app_mode) or "not_ready"
    count = len(mode_runtime_blocking_reasons(app_mode))
    return f"ready=false; reason={reason}; blockers={count}"


def _program_runtime_chip_value(program_runtime: Mapping[str, Any]) -> str:
    if not program_runtime:
        return ""
    from screen_selector.program_mode_runtime import (
        program_mode_runtime_blocking_reasons,
        program_mode_runtime_primary_blocking_code,
        program_mode_runtime_ready,
    )

    if program_mode_runtime_ready(program_runtime):
        return ""
    reason = program_mode_runtime_primary_blocking_code(program_runtime) or "not_ready"
    count = len(program_mode_runtime_blocking_reasons(program_runtime))
    return f"ready=false; reason={reason}; blockers={count}"


def _pipeline_chip_value(pipeline: Mapping[str, Any]) -> str:
    if not pipeline.get("available"):
        return "unavailable"
    runtime = _safe_text(pipeline.get("runtime_mode")) or "linear"
    steps = int(pipeline.get("linear_steps") or 0)
    nodes = int(pipeline.get("graph_nodes") or 0)
    return f"{runtime}; steps={steps}; graph_nodes={nodes}"


def _outputs_chip_value(outputs: Mapping[str, Any]) -> str:
    parts = []
    if outputs.get("mask"):
        parts.append("mask")
    contours = int(outputs.get("contours_count") or 0)
    if contours:
        parts.append(f"contours={contours}")
    detections = int(outputs.get("detections_count") or 0)
    if detections:
        parts.append(f"detections={detections}")
    if outputs.get("text"):
        parts.append("text")
    return ",".join(parts) if parts else "none"


def _sequence_chip_value(sequence: Mapping[str, Any]) -> str:
    if not sequence or not bool(sequence.get("active")):
        return ""
    status = _safe_text(sequence.get("status") or "unavailable")
    if not bool(sequence.get("available")):
        issues = [
            _safe_text(item)[:64]
            for item in list(sequence.get("issue_codes") or ())[:2]
            if _safe_text(item)
        ]
        suffix = f"; issues={','.join(issues)}" if issues else ""
        return f"{status}{suffix}"
    active_input = _mapping(sequence.get("input"))
    reference = _mapping(active_input.get("reference"))
    presentation = _mapping(sequence.get("presentation"))
    output = _mapping(presentation.get("output"))
    parts = [status]
    input_kind = _safe_text(reference.get("kind") or active_input.get("kind"))
    start = reference.get("start_frame")
    end = reference.get("end_frame")
    if input_kind:
        if isinstance(start, int) and isinstance(end, int):
            parts.append(f"{input_kind}={start}:{end}")
        else:
            parts.append(input_kind)
    view_kind = _safe_text(output.get("view_kind"))
    output_kind = _safe_text(output.get("output_kind"))[:64]
    if view_kind or output_kind:
        parts.append(":".join(item for item in (view_kind, output_kind) if item))
    return "; ".join(parts)


def _canonical_evidence_chip_value(summary: Mapping[str, Any]) -> str:
    if not summary or not bool(summary.get("available")):
        return ""
    state = _safe_text(summary.get("state") or "unknown")
    present = int(summary.get("artifact_present_count") or 0)
    total = int(summary.get("artifact_count") or 0)
    missing = int(summary.get("artifact_missing_count") or 0)
    preview_errors = int(summary.get("artifact_preview_error_count") or 0)
    health = _agent_artifact_health(summary.get("artifact_health")) or "unknown"
    reason = (
        _agent_artifact_health_reason(summary.get("artifact_health_reason"))
        or "unknown"
    )
    issue_total = int(summary.get("artifact_issue_total") or 0)
    return (
        f"{state}; artifacts={present}/{total}; missing={missing}; "
        f"preview_errors={preview_errors}; health={health}; reason={reason}; "
        f"issues={issue_total}"
    )


def _export_readiness_chip_value(summary: Mapping[str, Any]) -> str:
    if not summary or not bool(summary.get("available")):
        return ""
    state = _safe_text(summary.get("state") or "unknown")
    if state == "not_requested":
        return ""
    ready = str(bool(summary.get("ready"))).lower()
    reasons = [
        _safe_text(item)
        for item in list(summary.get("reasons") or [])[:4]
        if _safe_text(item)
    ]
    evidence_health = (
        _agent_artifact_health(summary.get("canonical_evidence_health"))
        or "unknown"
    )
    evidence_reason = (
        _agent_artifact_health_reason(
            summary.get("canonical_evidence_health_reason")
        )
        or "unknown"
    )
    issue_total = _agent_non_negative_int(
        summary.get("canonical_evidence_issue_total")
    )
    return (
        f"{state}; ready={ready}; reasons={','.join(reasons) or 'none'}; "
        f"evidence={evidence_health}; evidence_reason={evidence_reason}; "
        f"issues={issue_total}"
    )


def _apply_preview_chip_value(summary: Mapping[str, Any]) -> str:
    if not summary or not bool(summary.get("available")):
        return ""
    state = _agent_status_key(summary.get("state")) or "unknown"
    if state == "missing":
        return ""
    blockers = [
        _agent_status_key(item)
        for item in list(summary.get("blockers") or [])[:4]
        if _agent_status_key(item)
    ]
    target_kind = _agent_status_key(
        summary.get("unsupported_canonical_target_kind")
    )
    health = _agent_artifact_health(summary.get("artifact_health")) or "unknown"
    reason = (
        _agent_artifact_health_reason(summary.get("artifact_health_reason"))
        or "unknown"
    )
    issue_total = _agent_non_negative_int(summary.get("artifact_issue_total"))
    error_present = str(bool(summary.get("error_present"))).lower()
    parts = [
        state,
        f"blockers={','.join(blockers) or 'none'}",
        f"health={health}",
        f"reason={reason}",
        f"issues={issue_total}",
        f"error={error_present}",
    ]
    if target_kind:
        parts.append(f"target={target_kind}")
    return "; ".join(parts)


def _state_message(state: Mapping[str, Any]) -> str:
    app_mode = _mapping(state.get("app_mode"))
    program_runtime = _mapping(state.get("program_runtime"))
    cv_profile = _mapping(app_mode.get("cv_mode_profile"))
    mode = _mapping(state.get("mode"))
    params = _mapping(state.get("method_params"))
    pipeline = _mapping(state.get("pipeline"))
    roi = _mapping(state.get("roi"))
    outputs = _mapping(state.get("outputs"))
    workspace = _mapping(state.get("workspace"))
    sequence = _mapping(workspace.get("sequence"))
    canonical_evidence = _mapping(workspace.get("canonical_evidence"))
    export_readiness = _mapping(workspace.get("export_readiness"))
    apply_preview = _mapping(workspace.get("apply_preview"))
    method = _safe_text(mode.get("method") or params.get("mode") or "unknown")
    roi_state = "ready" if roi.get("available") else "missing"
    pipeline_state = _pipeline_chip_value(pipeline)
    output_state = _outputs_chip_value(outputs)
    sequence_state = _sequence_chip_value(sequence) or "inactive"
    evidence_state = _canonical_evidence_chip_value(canonical_evidence) or "none"
    export_state = _export_readiness_chip_value(export_readiness) or "none"
    apply_state = _apply_preview_chip_value(apply_preview) or "none"
    cv_mode = _safe_text(app_mode.get("cv_mode") or "unknown")
    from screen_selector.cv.mode_runtime import (
        mode_runtime_primary_blocking_code,
        mode_runtime_ready,
    )
    from screen_selector.program_mode_runtime import (
        program_mode_runtime_primary_blocking_code,
        program_mode_runtime_ready,
    )

    mode_ready = str(mode_runtime_ready(app_mode)).lower()
    mode_reason = mode_runtime_primary_blocking_code(app_mode) or "none"
    program_ready = str(program_mode_runtime_ready(program_runtime)).lower()
    program_reason = (
        program_mode_runtime_primary_blocking_code(program_runtime) or "none"
    )
    workflow_ready = str(bool(cv_profile.get("workflow_ready", True))).lower()
    return (
        "CV state snapshot: "
        f"cv_mode={cv_mode}; mode_ready={mode_ready}; "
        f"mode_reason={mode_reason}; program_ready={program_ready}; "
        f"program_reason={program_reason}; workflow_ready={workflow_ready}; "
        f"method={method}; roi={roi_state}; "
        f"pipeline={pipeline_state}; outputs={output_state}; "
        f"sequence={sequence_state}; "
        f"export_readiness={export_state}; "
        f"canonical_evidence={evidence_state}; "
        f"apply_preview={apply_state}."
    )


def _method_message(state: Mapping[str, Any]) -> str:
    mode = _mapping(state.get("mode"))
    params = _mapping(state.get("method_params"))
    method = _safe_text(mode.get("method") or params.get("mode") or "unknown")
    ui_mode = _safe_text(mode.get("ui_mode") or mode.get("current_mode") or "unknown")
    count = int(params.get("count") or 0)
    return "CV method snapshot: " f"method={method}; ui_mode={ui_mode}; params={count}."


def _pipeline_message(state: Mapping[str, Any]) -> str:
    pipeline = _mapping(state.get("pipeline"))
    if not pipeline.get("available"):
        return "CV pipeline snapshot: pipeline editor unavailable."
    runtime = _safe_text(pipeline.get("runtime_mode") or "linear")
    linear_steps = int(pipeline.get("linear_steps") or 0)
    enabled_steps = int(pipeline.get("enabled_linear_steps") or 0)
    graph_nodes = int(pipeline.get("graph_nodes") or 0)
    graph_edges = int(pipeline.get("graph_edges") or 0)
    return (
        "CV pipeline snapshot: "
        f"runtime={runtime}; linear_steps={linear_steps}; "
        f"enabled={enabled_steps}; graph_nodes={graph_nodes}; graph_edges={graph_edges}."
    )


def _pipeline_validation_message(summary: Mapping[str, Any]) -> str:
    status = _safe_text(summary.get("status") or "unknown")
    total = int(summary.get("steps_total") or 0)
    enabled = int(summary.get("steps_enabled") or 0)
    invalid = int(summary.get("invalid_steps") or 0)
    warning_steps = int(summary.get("warning_steps") or 0)
    return (
        "CV pipeline validation: "
        f"status={status}; steps={enabled}/{total}; "
        f"invalid={invalid}; warnings={warning_steps}."
    )


def _graph_validation_message(summary: Mapping[str, Any]) -> str:
    counts = (
        summary.get("finding_counts")
        if isinstance(summary.get("finding_counts"), Mapping)
        else {}
    )
    blockers = int(counts.get("blocker") or 0)
    warnings = int(counts.get("warning") or 0)
    notes = int(counts.get("note") or 0)
    compatible = bool(summary.get("compatible"))
    return (
        "CV graph validation: "
        f"compatible={str(compatible).lower()}; "
        f"blockers={blockers}; warnings={warnings}; notes={notes}."
    )


def _runtime_trace_message(summary: Mapping[str, Any]) -> str:
    runtime_kind = _safe_text(summary.get("runtime_kind") or "unknown")
    trace_len = int(summary.get("trace_len") or 0)
    warning_steps = int(summary.get("warning_steps") or 0)
    issue_steps = int(summary.get("issue_steps") or 0)
    total_ms = float(summary.get("total_ms") or 0.0)
    return (
        "CV execution trace summary: "
        f"runtime={runtime_kind}; steps={trace_len}; "
        f"warnings={warning_steps}; issues={issue_steps}; total_ms={round(total_ms, 2)}."
    )


def _pipeline_draft_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV pipeline draft: "
        f"steps_before={int(context.get('steps_before') or 0)}; "
        f"steps_after={int(context.get('steps_after') or 0)}; "
        f"validation={context.get('validation_status') or 'unknown'}."
    )


def _pipeline_patch_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV pipeline patch: "
        f"ops={int(context.get('operations_count') or 0)}; "
        f"steps_before={int(context.get('steps_before') or 0)}; "
        f"steps_after={int(context.get('steps_after') or 0)}; "
        f"validation={context.get('validation_status') or 'unknown'}."
    )


def _graph_repair_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    chosen = (
        payload.get("chosen_repair")
        if isinstance(payload.get("chosen_repair"), Mapping)
        else {}
    )
    return (
        "CV graph repair: "
        f"suggestions={int(context.get('suggestions_count') or 0)}; "
        f"chosen={chosen.get('repair_id') or 'unknown'}; "
        f"changed={str(bool(context.get('changed'))).lower()}."
    )


def _graph_draft_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV graph draft: "
        f"nodes_before={int(context.get('nodes_before') or 0)}; "
        f"nodes_after={int(context.get('nodes_after') or 0)}; "
        f"edges_after={int(context.get('edges_after') or 0)}; "
        f"compatible={str(bool(context.get('compatible'))).lower()}."
    )


def _graph_patch_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV graph patch: "
        f"ops={int(context.get('operations_count') or 0)}; "
        f"nodes_before={int(context.get('nodes_before') or 0)}; "
        f"nodes_after={int(context.get('nodes_after') or 0)}; "
        f"edges_after={int(context.get('edges_after') or 0)}; "
        f"compatible={str(bool(context.get('compatible'))).lower()}."
    )


def _graph_snippet_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    snippet = (
        payload.get("snippet") if isinstance(payload.get("snippet"), Mapping) else {}
    )
    return (
        "CV graph snippet: "
        f"id={snippet.get('snippet_id') or 'unknown'}; "
        f"pasted_nodes={int(context.get('pasted_nodes') or 0)}; "
        f"nodes_after={int(context.get('nodes_after') or 0)}; "
        f"compatible={str(bool(context.get('compatible'))).lower()}."
    )


def _save_snippet_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    snippet = (
        payload.get("snippet") if isinstance(payload.get("snippet"), Mapping) else {}
    )
    return (
        "CV save snippet preview: "
        + QCoreApplication.translate(
            "CVAgentAdapter", "Будет записан файл: {path}; перезапись: {overwrite}. "
        ).format(path=payload.get("destination_path"), overwrite=bool(payload.get("overwrite")))
        +
        f"id={snippet.get('snippet_id') or 'unknown'}; "
        f"nodes={int(context.get('nodes') or 0)}; "
        f"edges={int(context.get('edges') or 0)}; "
        f"frames={int(context.get('frames') or 0)}."
    )


def _snippet_catalog_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    filters = (
        payload.get("filters") if isinstance(payload.get("filters"), Mapping) else {}
    )
    active_filters = [
        f"{key}={value}" for key, value in filters.items() if str(value or "").strip()
    ]
    suffix = f"; filters={', '.join(active_filters)}" if active_filters else ""
    return (
        "CV snippets: "
        f"matched={int(context.get('matched_count') or 0)}; "
        f"total={int(context.get('total_count') or 0)}"
        f"{suffix}."
    )


def _method_suggestion_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    filters = (
        payload.get("filters") if isinstance(payload.get("filters"), Mapping) else {}
    )
    active_filters = [
        f"{key}={value}" for key, value in filters.items() if str(value or "").strip()
    ]
    suffix = f"; filters={', '.join(active_filters)}" if active_filters else ""
    return (
        "CV method suggestions: "
        f"returned={int(context.get('returned_count') or 0)}; "
        f"candidates={int(context.get('candidate_count') or 0)}"
        f"{suffix}."
    )


def _method_comparison_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    shared_outputs = list(context.get("shared_output_kinds") or [])
    return (
        "CV method comparison: "
        f"methods={int(context.get('resolved_count') or 0)}; "
        f"shared_outputs={','.join(str(item) for item in shared_outputs) or 'none'}."
    )


def _auto_tune_preview_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV AutoTune preview: "
        f"mode={context.get('mode') or payload.get('mode') or 'unknown'}; "
        f"suggested={context.get('suggested_mode') or payload.get('suggested_mode') or 'unknown'}; "
        f"changed={int(context.get('changed_count') or 0)}; "
        f"confidence={float(context.get('confidence') or 0.0):.2f}."
    )


def _result_artifacts_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV result artifacts: "
        f"metrics={int(context.get('metrics_count') or 0)}; "
        f"runtime_artifacts={int(context.get('runtime_artifact_count') or 0)}."
    )


def _cv_repro_bundle_message(payload: Mapping[str, Any]) -> str:
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    return (
        "CV metadata repro bundle: "
        + QCoreApplication.translate(
            "CVAgentAdapter", "Будет создан каталог: {root}/{name}. "
        ).format(root=payload.get("export_root"), name=payload.get("bundle_name"))
        +
        f"program={context.get('program_mode') or 'unresolved'}; "
        f"program_ready={str(bool(context.get('program_runtime_ready'))).lower()}; "
        f"reason={context.get('program_runtime_reason') or 'none'}; "
        f"graph={int(context.get('graph_nodes') or 0)} nodes/"
        f"{int(context.get('graph_edges') or 0)} edges; "
        f"pipeline_steps={int(context.get('pipeline_steps') or 0)}; "
        f"runtime_entries={int(context.get('runtime_trace_entries') or 0)}."
    )
