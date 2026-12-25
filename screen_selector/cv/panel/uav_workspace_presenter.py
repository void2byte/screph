from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication


def _plan_text(snapshot: Mapping[str, Any]) -> str:
    plan = _mapping(snapshot.get("plan"))
    if not plan.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No UAV plan")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "id={plan_id}; mission={mission_id}; source={source}; actions={actions}",
    ).format(
        plan_id=plan.get("plan_id") or "unknown",
        mission_id=plan.get("mission_id") or "none",
        source=plan.get("source_kind") or "unknown",
        actions=int(plan.get("action_count") or 0),
    )


def _plan_dry_run_text(snapshot: Mapping[str, Any]) -> str:
    dry_run = _mapping(snapshot.get("plan_dry_run"))
    if not dry_run:
        return QCoreApplication.translate("UavCvWorkspace", "No preset dry-run")
    plan = _mapping(dry_run.get("plan"))
    metadata = _mapping(plan.get("metadata"))
    selection = _mapping(metadata.get("preset_selection"))
    effects = _mapping(dry_run.get("effects"))
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "state={state}; task={task}; preset={preset}; selection={selection}; "
        "confidence={confidence}; candidates={candidates}; diagnostics={diagnostics}; "
        "persisted={persisted}; plan_applied={plan_applied}; flight_control={flight_control}",
    ).format(
        state=dry_run.get("state") or "unknown",
        task=dry_run.get("task_id") or "none",
        preset=dry_run.get("preset_id") or "none",
        selection=selection.get("state") or "none",
        confidence=selection.get("confidence") or "none",
        candidates=int(dry_run.get("candidate_count") or 0),
        diagnostics=int(dry_run.get("diagnostic_count") or 0),
        persisted=str(bool(effects.get("run_persisted"))).lower(),
        plan_applied=str(bool(effects.get("plan_applied"))).lower(),
        flight_control=str(bool(effects.get("flight_control_invoked"))).lower(),
    )


def _plan_dry_run_temporal_text(preview: Mapping[str, Any]) -> str:
    if not preview.get("available"):
        return ""
    blockers = ",".join(str(item) for item in preview.get("blockers") or [])
    if str(preview.get("kind") or "") == "frame_series":
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "state={state}; series={reference}..{current}; frames={frames}; "
            "duration={delta} ms; tracks={tracks}; observations={observations}; "
            "preview_only=true; blockers={blockers}",
        ).format(
            state=preview.get("state") or "unknown",
            reference=preview.get("reference_frame_ref") or "none",
            current=preview.get("current_frame_ref") or "none",
            frames=int(preview.get("frame_count") or 0),
            delta=preview.get("delta_ms") or "none",
            tracks=int(preview.get("track_candidate_count") or 0),
            observations=int(preview.get("observation_count") or 0),
            blockers=blockers or "none",
        )
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "state={state}; reference={reference} at {reference_time} ms; "
        "current={current} at {current_time} ms; delta={delta} ms; "
        "change_candidates={candidates}; preview_only=true; blockers={blockers}",
    ).format(
        state=preview.get("state") or "unknown",
        reference=preview.get("reference_frame_ref") or "none",
        reference_time=preview.get("reference_timestamp_ms") or "none",
        current=preview.get("current_frame_ref") or "none",
        current_time=preview.get("current_timestamp_ms") or "none",
        delta=preview.get("delta_ms") or "none",
        candidates=int(preview.get("change_candidate_count") or 0),
        blockers=blockers or "none",
    )


def _plan_dry_run_diff_text(snapshot: Mapping[str, Any]) -> str:
    diff = _mapping(snapshot.get("plan_dry_run_diff"))
    if not diff.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No proposed plan diff")
    header = QCoreApplication.translate(
        "UavCvWorkspace",
        "state={state}; active={active}; proposed={proposed}; actions={before}->{after}; "
        "changes={changes}; truncated={truncated}",
    ).format(
        state=diff.get("state") or "unknown",
        active=diff.get("active_plan_id") or "none",
        proposed=diff.get("proposed_plan_id") or "none",
        before=int(diff.get("active_action_count") or 0),
        after=int(diff.get("proposed_action_count") or 0),
        changes=int(diff.get("parameter_change_count") or 0),
        truncated=str(bool(diff.get("rows_truncated"))).lower(),
    )
    rows = [
        f"{item.get('path')}: {item.get('before') or '∅'} -> {item.get('after') or '∅'}"
        for item in list(diff.get("rows") or [])
        if isinstance(item, Mapping)
    ]
    return "\n".join((header, *rows))


def _run_text(snapshot: Mapping[str, Any]) -> str:
    run = _mapping(snapshot.get("run"))
    if not run.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No UAV run")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "id={run_id}; status={status}; diagnostics={diagnostics}; evidence={evidence}; detections={detections}; tracks={tracks}; geo={geo}; quality={quality}; failed={failed}",
    ).format(
        run_id=run.get("run_id") or "unknown",
        status=run.get("status") or "unknown",
        diagnostics=int(run.get("diagnostics") or 0),
        evidence=int(run.get("artifact_ref_count") or 0),
        detections=int(run.get("detection_count") or 0),
        tracks=int(run.get("track_count") or 0),
        geo=int(run.get("geo_observation_count") or 0),
        quality=int(run.get("quality_count") or 0),
        failed=int(run.get("quality_failed") or 0),
    )


def _source_text(snapshot: Mapping[str, Any]) -> str:
    source = _mapping(snapshot.get("source"))
    if not source.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No UAV source")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "id={source_id}; kind={kind}; frames={frames}; index={index}",
    ).format(
        source_id=source.get("source_id") or "unknown",
        kind=source.get("source_kind") or "unknown",
        frames=int(source.get("frame_count") or 0),
        index=source.get("frame_index_ref") or "none",
    )


def _preflight_text(snapshot: Mapping[str, Any]) -> str:
    preflight = _mapping(snapshot.get("preflight"))
    if not preflight.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No preflight")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "status={status}; diagnostics={diagnostics}; errors={errors}",
    ).format(
        status=preflight.get("status") or "unknown",
        diagnostics=int(preflight.get("diagnostics") or 0),
        errors=int(preflight.get("errors") or 0),
    )


def _telemetry_text(snapshot: Mapping[str, Any]) -> str:
    telemetry = _mapping(snapshot.get("telemetry"))
    if not telemetry.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No telemetry")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "id={telemetry_id}; samples={samples}; range={time_range}",
    ).format(
        telemetry_id=telemetry.get("telemetry_id") or "unknown",
        samples=int(telemetry.get("sample_count") or 0),
        time_range=_time_range_text(telemetry.get("time_range_ms")),
    )


def _calibration_text(snapshot: Mapping[str, Any]) -> str:
    calibration = _mapping(snapshot.get("calibration"))
    if not calibration.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No calibration")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "id={calibration_id}; model={model}; image={width}x{height}",
    ).format(
        calibration_id=calibration.get("calibration_id") or "unknown",
        model=calibration.get("camera_model") or "unknown",
        width=int(calibration.get("image_width") or 0),
        height=int(calibration.get("image_height") or 0),
    )


def _evidence_text(snapshot: Mapping[str, Any]) -> str:
    evidence = _mapping(snapshot.get("evidence"))
    if not evidence.get("available"):
        return QCoreApplication.translate("UavCvWorkspace", "No UAV evidence")
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "artifacts={artifacts}; telemetry={telemetry}; calibration={calibration}; report={report}; detections={detections}; tracks={tracks}; geo={geo}; quality={quality}; exported={exported}",
    ).format(
        artifacts=int(evidence.get("artifact_ref_count") or 0),
        telemetry=_yes_no(bool(evidence.get("telemetry_ref"))),
        calibration=_yes_no(bool(evidence.get("calibration_ref"))),
        report=_yes_no(bool(evidence.get("report_ref"))),
        detections=_yes_no(bool(evidence.get("has_detections"))),
        tracks=_yes_no(bool(evidence.get("has_tracks"))),
        geo=_yes_no(bool(evidence.get("has_geo_observations"))),
        quality=_yes_no(bool(evidence.get("has_quality_metrics"))),
        exported=int(evidence.get("exported_artifacts") or 0),
    )


def _artifact_refs_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup_links"))
    if markup.get("available"):
        payload = {
            "type_catalog_id": markup.get("type_catalog_id") or "",
            "markup_refs_ref": markup.get("markup_refs_ref") or "",
            "candidate_count": int(markup.get("candidate_count") or 0),
            "by_evidence_kind": dict(_mapping(markup.get("by_evidence_kind"))),
            "links_truncated": bool(markup.get("links_truncated")),
            "links": list(markup.get("links") or []),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    evidence = _mapping(snapshot.get("evidence"))
    refs = _mapping(evidence.get("artifact_refs"))
    if not refs:
        return QCoreApplication.translate("UavCvWorkspace", "No artifact refs")
    lines = [
        QCoreApplication.translate("UavCvWorkspace", "{key}: {ref}").format(
            key=key,
            ref=refs[key],
        )
        for key in sorted(refs)
    ]
    return "\n".join(lines)


def _markup_links_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup_links"))
    if not markup.get("available"):
        return QCoreApplication.translate(
            "UavCvWorkspace", "No markup link explanation"
        )
    by_kind = _mapping(markup.get("by_evidence_kind"))
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "candidates={candidates}; detections={detections}; tracks={tracks}; geo={geo}; quality={quality}; truncated={truncated}",
    ).format(
        candidates=int(markup.get("candidate_count") or 0),
        detections=int(by_kind.get("detection") or 0),
        tracks=int(by_kind.get("track") or 0),
        geo=int(by_kind.get("geo_observation") or 0),
        quality=int(by_kind.get("quality_issue") or 0),
        truncated=str(bool(markup.get("links_truncated"))).lower(),
    )


def _markup_candidate_combo_label(candidate: Mapping[str, Any]) -> str:
    parts = [
        str(candidate.get("evidence_kind") or "evidence"),
        str(candidate.get("evidence_id") or "unknown"),
        str(candidate.get("type_id") or "unknown"),
    ]
    frame_id = str(candidate.get("frame_id") or "").strip()
    if frame_id:
        parts.append(frame_id)
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    if candidate_id:
        parts.append(candidate_id)
    return " | ".join(parts)


def _diagnostics_text(snapshot: Mapping[str, Any]) -> str:
    rows: list[tuple[str, Mapping[str, Any]]] = []
    for source_key in ("preflight", "run"):
        source = _mapping(snapshot.get(source_key))
        for item in list(source.get("diagnostic_rows") or []):
            row = _mapping(item)
            if row:
                rows.append((source_key, row))
    if not rows:
        return QCoreApplication.translate("UavCvWorkspace", "No diagnostics")
    return "\n".join(_diagnostic_line(source, row) for source, row in rows)


def _diagnostic_line(source: str, row: Mapping[str, Any]) -> str:
    code = str(row.get("code") or "diagnostic")
    severity = str(row.get("severity") or "info")
    message = str(row.get("message") or "")
    context_parts = [
        str(row.get("action_id") or "").strip(),
        str(row.get("step_type") or "").strip(),
    ]
    context = " ".join(part for part in context_parts if part)
    details = message or context
    if details:
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "{source}: {severity} {code} - {details}",
        ).format(
            source=source,
            severity=severity,
            code=code,
            details=details,
        )
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "{source}: {severity} {code}",
    ).format(source=source, severity=severity, code=code)


def _review_text(snapshot: Mapping[str, Any]) -> str:
    workflow = _mapping(snapshot.get("workflow"))
    if not bool(workflow.get("candidate_decision_ready", False)):
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "Blocked: {reason}",
        ).format(reason=workflow.get("blocked_reason") or "workflow_not_ready")
    review = _mapping(snapshot.get("review_draft"))
    if not review.get("available"):
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "No candidate decision",
        )
    target = review.get("markup_candidate_id") or review.get("target_ref") or "unknown"
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "state={state}; id={decision_id}; decision={decision}; target={target}; artifact={artifact}",
    ).format(
        state=review.get("state") or "unknown",
        decision_id=review.get("decision_id") or "unknown",
        decision=review.get("decision") or "unknown",
        target=target,
        artifact=review.get("artifact_ref") or "none",
    )


def _export_text(snapshot: Mapping[str, Any]) -> str:
    workflow = _mapping(snapshot.get("workflow"))
    if not bool(workflow.get("legacy_production_workflow_ready", False)):
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "Blocked: {reason}",
        ).format(reason=workflow.get("blocked_reason") or "workflow_not_ready")
    export = _mapping(snapshot.get("export_draft"))
    if not export.get("available"):
        return QCoreApplication.translate(
            "UavCvWorkspace",
            "No evidence manifest",
        )
    return QCoreApplication.translate(
        "UavCvWorkspace",
        "state={state}; run={run_id}; artifacts={artifacts}; review={review}; review_refs={review_refs}; markup_refs={markup_refs}; catalog={catalog}",
    ).format(
        state=export.get("state") or "unknown",
        run_id=export.get("run_id") or "unknown",
        artifacts=int(export.get("artifacts") or 0),
        review=str(bool(export.get("review_required"))).lower(),
        review_refs=int(export.get("review_ref_count") or 0),
        markup_refs=_yes_no(bool(export.get("markup_refs_ref"))),
        catalog=export.get("type_catalog_id") or "none",
    )


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _time_range_text(value: object) -> str:
    if not isinstance(value, list) or len(value) < 2:
        return "none"
    return f"{value[0]}..{value[1]}"


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"
