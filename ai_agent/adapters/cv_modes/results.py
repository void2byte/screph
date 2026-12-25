"""Translate typed CV mode outcomes to agent results and review summaries."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionSpec, ActionStatus
from typing import Any, Mapping
from ai_agent.adapters.cv_action_kinds import (
    CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS,
    CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS,
    CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION,
    CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION,
    CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS,
    CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS,
    CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION,
    CV_INDUSTRIAL_RECOMMEND_PRESET_ACTION,
    CV_UAV_CREATE_REVIEW_DRAFT_ACTION,
    CV_UAV_DRAFT_MUTATION_ACTIONS,
    CV_UAV_PLAN_MUTATION_ACTIONS,
    CV_UAV_PREPARE_EXPORT_DRAFT_ACTION,
    CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION,
    CV_UAV_RECOMMEND_PRESET_ACTION,
)
from ai_agent.adapters.cv_display import (
    _apply_preview_chip_value,
    _canonical_evidence_chip_value,
    _export_readiness_chip_value,
)

import logging

logger = logging.getLogger(__name__)


def _mode_outcome_to_action_result(
    spec: ActionSpec,
    requested_status: ActionStatus,
    outcome: object,
    *,
    adapter_key: str,
    cv_mode: str,
    previous_plan: object | None = None,
    previous_aux_draft: object | None = None,
    program_runtime_summary: Mapping[str, Any] | None = None,
    sequence_context: Mapping[str, Any] | None = None,
) -> ActionResult:
    raw_status = str(getattr(outcome, "status", "") or "").strip().lower()
    payload = dict(getattr(outcome, "payload", {}) or {})
    diagnostics = tuple(
        dict(item)
        for item in tuple(getattr(outcome, "diagnostics", ()) or ())
        if isinstance(item, Mapping)
    )
    status = {
        "preview": ActionStatus.PREVIEW,
        "applied": ActionStatus.APPLIED,
        "blocked": ActionStatus.BLOCKED,
        "failed": ActionStatus.FAILED,
    }.get(raw_status)
    if status is None:
        logger.error(
            "agent.cv.mode_provider_status_invalid kind=%s status=%s",
            spec.kind,
            raw_status,
        )
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.mode_contract_invalid",
            message=f"CV mode provider returned unsupported status {raw_status!r}.",
            details={"cv_mode": cv_mode, "status": raw_status},
        )
    if requested_status is ActionStatus.APPLIED and status is ActionStatus.PREVIEW:
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.mode_apply_not_acknowledged",
            message=QCoreApplication.translate(
                "CVAgentAdapter",
                "CV-провайдер вернул предпросмотр вместо применения команды.",
            ),
            details={
                "adapter_key": adapter_key,
                "cv_mode": cv_mode,
                "provider_status": raw_status,
            },
        )
    if requested_status is ActionStatus.PREVIEW and status is ActionStatus.APPLIED:
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.mode_preview_contract_invalid",
            message=QCoreApplication.translate(
                "CVAgentAdapter",
                "CV-провайдер сообщил о применении команды во время предпросмотра.",
            ),
            details={
                "adapter_key": adapter_key,
                "cv_mode": cv_mode,
                "provider_status": raw_status,
            },
        )
    details = {
        **payload,
        "adapter_key": adapter_key,
        "cv_mode": cv_mode,
        "diagnostics": list(diagnostics),
    }
    if program_runtime_summary:
        details["program_runtime"] = dict(program_runtime_summary)
    if sequence_context:
        details["sequence_context"] = dict(sequence_context)
    if (
        spec.kind in CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS
        or spec.kind in CV_UAV_PLAN_MUTATION_ACTIONS
        or spec.kind in CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS
    ) and status is ActionStatus.APPLIED:
        details["revert_token"] = {
            "kind": spec.kind,
            "adapter_key": adapter_key,
            "competence": spec.competence,
            "previous_plan": _plan_revert_payload(previous_plan),
        }
    elif (
        spec.kind in CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS
        or spec.kind in CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS
        or spec.kind in CV_UAV_DRAFT_MUTATION_ACTIONS
    ) and status is ActionStatus.APPLIED:
        details["revert_token"] = {
            "kind": spec.kind,
            "adapter_key": adapter_key,
            "competence": spec.competence,
            "previous_draft": _draft_payload(previous_aux_draft),
        }
    error_code = _first_diagnostic_code(diagnostics)
    message = _mode_action_message(spec.kind, details, status)
    return ActionResult(
        status=status,
        kind=spec.kind,
        competence=spec.competence,
        message=message,
        preview_payload=details if status is ActionStatus.PREVIEW else {},
        output_payload=details if status is not ActionStatus.PREVIEW else {},
        warnings=tuple(
            str(item.get("code") or "")
            for item in diagnostics
            if str(item.get("severity") or "").lower() == "warning"
            and str(item.get("code") or "")
        ),
        error_code=(
            error_code if status in {ActionStatus.BLOCKED, ActionStatus.FAILED} else ""
        ),
        requires_confirmation=(
            status is ActionStatus.PREVIEW and bool(spec.permission_required)
        ),
    )


def _first_diagnostic_code(diagnostics: tuple[dict[str, Any], ...]) -> str:
    for item in diagnostics:
        code = str(item.get("code") or "").strip()
        if code:
            return code
    return ""


def _plan_revert_payload(previous_plan: object | None) -> dict[str, Any] | None:
    if previous_plan is None:
        return None
    if isinstance(previous_plan, Mapping):
        return dict(previous_plan)
    to_dict = getattr(previous_plan, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return None


def _mode_action_message(
    kind: str,
    payload: Mapping[str, Any],
    status: ActionStatus,
) -> str:
    if status in {ActionStatus.BLOCKED, ActionStatus.FAILED}:
        diagnostics = list(payload.get("diagnostics") or [])
        first = (
            diagnostics[0]
            if diagnostics and isinstance(diagnostics[0], Mapping)
            else {}
        )
        return str(
            first.get("message") or payload.get("error") or "CV mode action failed."
        )
    if kind == "cv.industrial.explain_context":
        snapshot = (
            payload.get("snapshot")
            if isinstance(payload.get("snapshot"), Mapping)
            else {}
        )
        industrial = (
            snapshot.get("industrial")
            if isinstance(snapshot.get("industrial"), Mapping)
            else {}
        )
        workflow = (
            snapshot.get("workflow")
            if isinstance(snapshot.get("workflow"), Mapping)
            else {}
        )
        if not workflow and isinstance(industrial.get("workflow"), Mapping):
            workflow = industrial.get("workflow")
        canonical_evidence = (
            industrial.get("canonical_evidence")
            if isinstance(industrial.get("canonical_evidence"), Mapping)
            else {}
        )
        export_readiness = (
            industrial.get("export_readiness")
            if isinstance(industrial.get("export_readiness"), Mapping)
            else {}
        )
        apply_preview = (
            industrial.get("apply_preview")
            if isinstance(industrial.get("apply_preview"), Mapping)
            else {}
        )
        evidence_summary = _canonical_evidence_chip_value(canonical_evidence) or "none"
        export_summary = _export_readiness_chip_value(export_readiness) or "none"
        apply_summary = _apply_preview_chip_value(apply_preview) or "none"
        return (
            "Industrial CV context: "
            f"actions={int(industrial.get('action_count') or 0)}; "
            f"maturity={workflow.get('maturity') or 'unknown'}; "
            f"full_workflow={str(bool(workflow.get('workflow_ready'))).lower()}; "
            f"export_readiness={export_summary}; "
            f"canonical_evidence={evidence_summary}; "
            f"apply_preview={apply_summary}; "
            f"reason={workflow.get('blocked_reason') or 'none'}; "
            f"warnings={len(list(snapshot.get('warnings') or []))}."
        )
    if kind == "cv.industrial.validate_plan":
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        diagnostics = list(validation.get("diagnostics") or [])
        return (
            "Industrial CV plan validation: "
            f"status={validation.get('status') or 'unknown'}; "
            f"diagnostics={len(diagnostics)}."
        )
    if kind == "cv.industrial.explain_spatial_contract":
        contract = (
            payload.get("spatial_contract")
            if isinstance(payload.get("spatial_contract"), Mapping)
            else {}
        )
        return (
            "Industrial CV spatial contract: "
            f"status={payload.get('status') or 'unknown'}; "
            f"metric_valid={str(bool(contract.get('metric_valid'))).lower()}."
        )
    if kind == "cv.industrial.summarize_run":
        summary = (
            payload.get("run_summary")
            if isinstance(payload.get("run_summary"), Mapping)
            else {}
        )
        return (
            f"Industrial CV run summary: status={summary.get('status') or 'unknown'}."
        )
    if kind == "cv.industrial.list_presets":
        presets = [
            item
            for item in list(payload.get("presets") or [])
            if isinstance(item, Mapping)
        ]
        safe_count = sum(
            1 for item in presets if bool(item.get("agent_draft_available"))
        )
        return (
            "Industrial CV preset catalog: "
            f"total={len(presets)}; agent_safe={safe_count}."
        )
    if kind == CV_INDUSTRIAL_RECOMMEND_PRESET_ACTION:
        selection = (
            payload.get("preset_selection")
            if isinstance(payload.get("preset_selection"), Mapping)
            else {}
        )
        candidates = [
            item
            for item in list(selection.get("candidates") or [])
            if isinstance(item, Mapping)
        ]
        return (
            "Industrial CV preset recommendation: "
            f"state={selection.get('state') or 'unknown'}; "
            f"selected={selection.get('selected_preset_id') or 'none'}; "
            f"confidence={selection.get('confidence') or 'none'}; "
            f"candidates={len(candidates)}."
        )
    if kind == "cv.industrial.explain_measurement":
        summary = (
            payload.get("measurement_summary")
            if isinstance(payload.get("measurement_summary"), Mapping)
            else {}
        )
        return f"Industrial CV measurements: count={int(summary.get('count') or 0)}."
    if kind == "cv.industrial.explain_tolerance_result":
        summary = (
            payload.get("tolerance_summary")
            if isinstance(payload.get("tolerance_summary"), Mapping)
            else {}
        )
        return (
            "Industrial CV tolerance result: "
            f"count={int(summary.get('count') or 0)}; "
            f"failed={int(summary.get('failed') or 0)}."
        )
    if kind in CV_INDUSTRIAL_PLAN_MUTATION_ACTIONS:
        draft = (
            payload.get("draft_plan")
            if isinstance(payload.get("draft_plan"), Mapping)
            else {}
        )
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        actions = list(draft.get("actions") or [])
        return (
            "Industrial CV plan draft: "
            f"plan_id={draft.get('plan_id') or 'unknown'}; "
            f"actions={len(actions)}; "
            f"validation={validation.get('status') or 'unknown'}."
        )
    if kind == CV_INDUSTRIAL_CREATE_REVIEW_DRAFT_ACTION:
        draft = (
            payload.get("review_draft")
            if isinstance(payload.get("review_draft"), Mapping)
            else {}
        )
        return (
            "Industrial CV review draft: "
            f"decision={draft.get('decision') or 'unknown'}; "
            f"run_id={draft.get('run_id') or 'unknown'}."
        )
    if kind == CV_INDUSTRIAL_PREPARE_EXPORT_DRAFT_ACTION:
        draft = (
            payload.get("export_draft")
            if isinstance(payload.get("export_draft"), Mapping)
            else {}
        )
        return (
            "Industrial CV export draft: "
            f"run_id={draft.get('run_id') or 'unknown'}; "
            f"artifacts={len(list(draft.get('artifacts') or []))}; "
            f"review_required={str(bool(draft.get('review_required'))).lower()}."
        )
    if kind == "cv.uav.explain_context":
        snapshot = (
            payload.get("snapshot")
            if isinstance(payload.get("snapshot"), Mapping)
            else {}
        )
        uav = snapshot.get("uav") if isinstance(snapshot.get("uav"), Mapping) else {}
        evidence_refs = (
            uav.get("evidence_refs")
            if isinstance(uav.get("evidence_refs"), Mapping)
            else {}
        )
        return (
            "UAV CV context: "
            f"actions={int(uav.get('action_count') or 0)}; "
            f"detections={int(uav.get('detection_count') or 0)}; "
            f"tracks={int(uav.get('track_count') or 0)}; "
            f"geo_observations={int(uav.get('geo_observation_count') or 0)}; "
            f"quality={int(uav.get('quality_count') or 0)}; "
            f"review_state={uav.get('review_state') or 'unknown'}; "
            f"export_state={uav.get('export_state') or 'unknown'}; "
            f"evidence_refs={len(evidence_refs)}; "
            f"warnings={len(list(snapshot.get('warnings') or []))}."
        )
    if kind == "cv.uav.validate_source_bundle":
        return f"UAV source bundle validation: status={payload.get('status') or 'unknown'}."
    if kind == "cv.uav.validate_geospatial_contract":
        contract = (
            payload.get("geospatial_contract")
            if isinstance(payload.get("geospatial_contract"), Mapping)
            else {}
        )
        return (
            "UAV geospatial contract: "
            f"status={payload.get('status') or 'unknown'}; "
            f"geo_transform_valid={str(bool(contract.get('geo_transform_valid'))).lower()}."
        )
    if kind == "cv.uav.summarize_run":
        summary = (
            payload.get("run_summary")
            if isinstance(payload.get("run_summary"), Mapping)
            else {}
        )
        evidence_refs = (
            summary.get("evidence_refs")
            if isinstance(summary.get("evidence_refs"), Mapping)
            else {}
        )
        detection = (
            summary.get("detection_summary")
            if isinstance(summary.get("detection_summary"), Mapping)
            else {}
        )
        track = (
            summary.get("track_summary")
            if isinstance(summary.get("track_summary"), Mapping)
            else {}
        )
        geo = (
            summary.get("geo_summary")
            if isinstance(summary.get("geo_summary"), Mapping)
            else {}
        )
        quality = (
            summary.get("quality_summary")
            if isinstance(summary.get("quality_summary"), Mapping)
            else {}
        )
        return (
            "UAV CV run summary: "
            f"status={summary.get('status') or 'unknown'}; "
            f"detections={int(detection.get('count') or 0)}; "
            f"tracks={int(track.get('count') or 0)}; "
            f"geo_observations={int(geo.get('count') or 0)}; "
            f"quality={int(quality.get('count') or 0)}; "
            f"quality_failed={int(quality.get('failed') or 0)}; "
            f"review_state={summary.get('review_state') or 'unknown'}; "
            f"export_state={summary.get('export_state') or 'unknown'}; "
            f"evidence_refs={len(evidence_refs)}."
        )
    if kind == "cv.uav.list_presets":
        presets = [
            item
            for item in list(payload.get("presets") or [])
            if isinstance(item, Mapping)
        ]
        return (
            "UAV CV preset catalog: "
            f"total={len(presets)}; "
            f"agent_safe={sum(1 for item in presets if item.get('agent_draft_available'))}."
        )
    if kind == CV_UAV_RECOMMEND_PRESET_ACTION:
        selection = (
            payload.get("preset_selection")
            if isinstance(payload.get("preset_selection"), Mapping)
            else {}
        )
        return (
            "UAV CV preset recommendation: "
            f"state={selection.get('state') or 'unknown'}; "
            f"selected={selection.get('selected_preset_id') or 'none'}; "
            f"confidence={selection.get('confidence') or 'none'}; "
            f"candidates={len(list(selection.get('candidates') or []))}."
        )
    if kind == "cv.ground_robotics.summarize_run":
        summary = (
            payload.get("run_summary")
            if isinstance(payload.get("run_summary"), Mapping)
            else {}
        )
        return (
            "Ground robotics CV run summary: "
            f"status={summary.get('status') or 'unknown'}; "
            f"obstacles={int(summary.get('obstacle_count') or 0)}; "
            f"tracks={int(summary.get('track_count') or 0)}; "
            f"traversability={int(summary.get('traversability_count') or 0)}; "
            f"review_state={summary.get('review_state') or 'unknown'}."
        )
    if kind == "cv.ground_robotics.validate_sensor_contracts":
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        diagnostics = list(validation.get("diagnostics") or [])
        return (
            "Ground robotics sensor contracts: "
            f"status={validation.get('status') or 'unknown'}; "
            f"streams={int(validation.get('stream_count') or 0)}; "
            f"diagnostics={len(diagnostics)}."
        )
    if kind == "cv.ground_robotics.validate_transform_contract":
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        diagnostics = list(validation.get("diagnostics") or [])
        return (
            "Ground robotics transform contract: "
            f"status={validation.get('status') or 'unknown'}; "
            f"missing_edges={len(list(validation.get('missing_edges') or []))}; "
            f"stale_edges={len(list(validation.get('stale_edges') or []))}; "
            f"diagnostics={len(diagnostics)}."
        )
    if kind == "cv.ground_robotics.explain_traversability":
        summary = (
            payload.get("traversability_summary")
            if isinstance(payload.get("traversability_summary"), Mapping)
            else {}
        )
        return (
            "Ground robotics traversability: "
            f"cells={int(summary.get('count') or 0)}; "
            f"traversable={int(summary.get('traversable_count') or 0)}; "
            f"blocked={int(summary.get('blocked_count') or 0)}; "
            f"unknown={int(summary.get('unknown_count') or 0)}."
        )
    if kind == "cv.ground_robotics.explain_localization":
        summary = (
            payload.get("localization_summary")
            if isinstance(payload.get("localization_summary"), Mapping)
            else {}
        )
        return (
            "Ground robotics localization: "
            f"state={summary.get('state') or 'unknown'}; "
            f"tracking={summary.get('tracking_status') or 'unknown'}; "
            f"scale={summary.get('scale_status') or 'unknown'}; "
            f"poses={int(summary.get('pose_count') or 0)}."
        )
    if kind == "cv.ground_robotics.explain_map":
        summary = (
            payload.get("map_summary")
            if isinstance(payload.get("map_summary"), Mapping)
            else {}
        )
        return (
            "Ground robotics map: "
            f"state={summary.get('state') or 'unknown'}; "
            f"frame={summary.get('frame_id') or 'unknown'}; "
            f"unknown_policy={summary.get('unknown_policy') or 'unknown'}."
        )
    if kind == "cv.uav.explain_detection_or_track":
        detection = (
            payload.get("detection_summary")
            if isinstance(payload.get("detection_summary"), Mapping)
            else {}
        )
        track = (
            payload.get("track_summary")
            if isinstance(payload.get("track_summary"), Mapping)
            else {}
        )
        return (
            "UAV CV detections/tracks: "
            f"detections={int(detection.get('count') or 0)}; "
            f"tracks={int(track.get('count') or 0)}."
        )
    if kind == "cv.uav.explain_change_result":
        geo = (
            payload.get("geo_summary")
            if isinstance(payload.get("geo_summary"), Mapping)
            else {}
        )
        quality = (
            payload.get("quality_summary")
            if isinstance(payload.get("quality_summary"), Mapping)
            else {}
        )
        return (
            "UAV CV change/geo result: "
            f"geo_observations={int(geo.get('count') or 0)}; "
            f"quality={int(quality.get('count') or 0)}; "
            f"quality_failed={int(quality.get('failed') or 0)}."
        )
    if kind == "cv.uav.explain_markup_links":
        by_kind = (
            payload.get("by_evidence_kind")
            if isinstance(payload.get("by_evidence_kind"), Mapping)
            else {}
        )
        return (
            "UAV CV markup links: "
            f"candidates={int(payload.get('candidate_count') or 0)}; "
            f"detections={int(by_kind.get('detection') or 0)}; "
            f"tracks={int(by_kind.get('track') or 0)}; "
            f"geo_observations={int(by_kind.get('geo_observation') or 0)}; "
            f"quality_issues={int(by_kind.get('quality_issue') or 0)}; "
            f"truncated={str(bool(payload.get('links_truncated'))).lower()}."
        )
    if kind in CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS:
        draft = (
            payload.get("draft_plan")
            if isinstance(payload.get("draft_plan"), Mapping)
            else {}
        )
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        actions = list(draft.get("actions") or [])
        return (
            "Ground robotics CV plan draft: "
            f"plan_id={draft.get('plan_id') or 'unknown'}; "
            f"actions={len(actions)}; "
            f"validation={validation.get('status') or 'unknown'}."
        )
    if kind == CV_GROUND_ROBOTICS_PREPARE_EXPORT_DRAFT_ACTION:
        draft = (
            payload.get("export_draft")
            if isinstance(payload.get("export_draft"), Mapping)
            else {}
        )
        artifacts = list(draft.get("artifacts") or [])
        review_refs = list(draft.get("review_decision_refs") or [])
        if str(draft.get("review_decision_ref") or "").strip():
            review_refs.append(draft.get("review_decision_ref"))
        return (
            "Ground robotics export draft: "
            f"run_id={draft.get('run_id') or 'unknown'}; "
            f"artifacts={len(artifacts)}; "
            f"review_refs={len(review_refs)}; "
            f"publishes_control={str(bool(draft.get('publishes_control'))).lower()}."
        )
    if kind in CV_UAV_PLAN_MUTATION_ACTIONS:
        draft = (
            payload.get("draft_plan")
            if isinstance(payload.get("draft_plan"), Mapping)
            else {}
        )
        validation = (
            payload.get("validation")
            if isinstance(payload.get("validation"), Mapping)
            else {}
        )
        actions = list(draft.get("actions") or [])
        return (
            "UAV CV plan draft: "
            f"plan_id={draft.get('plan_id') or 'unknown'}; "
            f"actions={len(actions)}; "
            f"validation={validation.get('status') or 'unknown'}."
        )
    if kind == CV_UAV_CREATE_REVIEW_DRAFT_ACTION:
        draft = (
            payload.get("review_draft")
            if isinstance(payload.get("review_draft"), Mapping)
            else {}
        )
        target = (
            draft.get("markup_candidate_id")
            or draft.get("target_ref")
            or draft.get("element_id")
            or draft.get("region_id")
            or "none"
        )
        return (
            "UAV CV review draft: "
            f"decision={draft.get('decision') or 'unknown'}; "
            f"run_id={draft.get('run_id') or 'unknown'}; "
            f"target={target}; "
            f"catalog={draft.get('type_catalog_id') or 'none'}."
        )
    if kind == CV_UAV_PREPARE_MARKUP_PROMOTION_PATCH_ACTION:
        patch = (
            payload.get("promotion_patch")
            if isinstance(payload.get("promotion_patch"), Mapping)
            else {}
        )
        elements = list(patch.get("gui_elements") or [])
        return (
            "UAV CV markup promotion patch: "
            f"candidate={patch.get('markup_candidate_id') or 'unknown'}; "
            f"element_id={patch.get('element_id') or 'unknown'}; "
            f"elements={len(elements)}."
        )
    if kind == CV_UAV_PREPARE_EXPORT_DRAFT_ACTION:
        draft = (
            payload.get("export_draft")
            if isinstance(payload.get("export_draft"), Mapping)
            else {}
        )
        return (
            "UAV CV export draft: "
            f"run_id={draft.get('run_id') or 'unknown'}; "
            f"artifacts={len(list(draft.get('artifacts') or []))}; "
            f"review_required={str(bool(draft.get('review_required'))).lower()}; "
            f"markup_refs={str(bool(draft.get('markup_refs_ref'))).lower()}; "
            f"catalog={draft.get('type_catalog_id') or 'none'}."
        )
    return f"CV mode action completed: {kind}."


def _draft_payload(draft: object | None) -> dict[str, Any] | None:
    if draft is None:
        return None
    if isinstance(draft, Mapping):
        return dict(draft)
    to_dict = getattr(draft, "to_dict", None)
    if callable(to_dict):
        value = to_dict()
        return dict(value) if isinstance(value, Mapping) else None
    return None
