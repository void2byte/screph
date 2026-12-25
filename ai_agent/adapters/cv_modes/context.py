"""Resolve mode command inputs and enforce the owning sequence context."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec
from typing import Any, Mapping
from ai_agent.adapters.cv_payloads import (
    _mapping,
)
from ai_agent.adapters.cv_state import (
    _mode_workspace_context_snapshot,
    _sequence_workspace_context_state,
)

import logging

logger = logging.getLogger(__name__)


def _is_cv_mode_action(kind: object) -> bool:
    return _mode_from_action_kind(kind) in {
        "general",
        "ground_robotics",
        "gui_automation",
        "industrial",
        "uav",
    }


def _mode_from_action_kind(kind: object) -> str:
    parts = str(kind or "").strip().split(".")
    if len(parts) < 3 or parts[0] != "cv":
        return ""
    return parts[1]


def _mode_command_payload(
    cv: object,
    request: ActionRequest,
    *,
    cv_mode: str = "",
) -> dict[str, Any]:
    payload = dict(request.input_payload or {})
    context_metadata = (
        dict(request.context.metadata or {})
        if request.context is not None and isinstance(request.context.metadata, Mapping)
        else {}
    )
    command_payload = dict(payload)
    if cv_mode == "general":
        package_ref = (getattr(cv, "general_image_cv_markup_refs_ref", None)
                       or getattr(cv, "general_image_markup_refs_ref", None))
        if package_ref:
            command_payload["markup_refs_ref"] = str(package_ref)
    if cv_mode == "uav" and request.kind == "cv.uav.preflight_inputs":
        # The typed image bundle belongs to the attached CV owner, never JSON
        # arguments supplied by a model. Missing inputs remain a readiness block.
        from screen_selector.cv.uav.dry_run import resolve_uav_input_bundle
        try:
            command_payload["inputs"] = resolve_uav_input_bundle(cv)
        except ValueError:
            command_payload.pop("inputs", None)
            command_payload.pop("input_bundle", None)
    for key in ("markup_refs", "review"):
        owner_prefix = "general_image" if cv_mode == "general" else cv_mode
        aliases = (f"{owner_prefix}_cv_{key}", f"{owner_prefix}_{key}")
        getters = (f"get_{owner_prefix}_{key}",)
        if key == "review":
            aliases = (f"{owner_prefix}_cv_review_decision",
                       f"{owner_prefix}_review_decision", *aliases)
            getters = (f"get_{owner_prefix}_review_decision", *getters)
        value = _resolve_mode_context_value(
            cv, payload, context_metadata, key, aliases=aliases,
            getters=getters)
        if value is None and key == "review":
            if cv_mode in {"general", "gui_automation", "ground_robotics"}:
                from .generic import _current_generic_mode_aux_draft
                value = _current_generic_mode_aux_draft(cv, f"cv.{cv_mode}.create_review_draft")
            elif cv_mode == "industrial":
                from .industrial import _current_industrial_aux_draft
                value = _current_industrial_aux_draft(cv, "cv.industrial.create_review_draft")
        if value is not None:
            command_payload[key] = value
    plan_aliases, plan_getters = _mode_context_aliases(cv_mode, "plan")
    resolved_plan = _resolve_mode_context_value(
        cv,
        payload,
        context_metadata,
        "plan",
        aliases=plan_aliases,
        getters=plan_getters,
    )
    if resolved_plan is not None or "plan" not in command_payload:
        command_payload["plan"] = resolved_plan
    run_aliases, run_getters = _mode_context_aliases(cv_mode, "run")
    resolved_run = _resolve_mode_context_value(
        cv,
        payload,
        context_metadata,
        "run",
        aliases=run_aliases,
        getters=run_getters,
    )
    if resolved_run is not None or "run" not in command_payload:
        command_payload["run"] = resolved_run
    if str(cv_mode or "").strip().lower() in {"ground_robotics", "uav"}:
        review_aliases, review_getters = _mode_context_aliases(cv_mode, "review")
        resolved_review = _resolve_mode_context_value(
            cv,
            payload,
            context_metadata,
            "review",
            aliases=review_aliases,
            getters=review_getters,
        )
        if resolved_review is not None or "review" not in command_payload:
            command_payload["review"] = resolved_review
    if str(cv_mode or "").strip().lower() == "ground_robotics":
        sensor_aliases, sensor_getters = _mode_context_aliases(
            cv_mode,
            "sensor_context",
        )
        resolved_sensor_context = _resolve_mode_context_value(
            cv,
            payload,
            context_metadata,
            "sensor_context",
            aliases=sensor_aliases,
            getters=sensor_getters,
        )
        if (
            resolved_sensor_context is not None
            or "sensor_context" not in command_payload
        ):
            command_payload["sensor_context"] = resolved_sensor_context
        mcap_aliases, mcap_getters = _mode_context_aliases(
            cv_mode,
            "mcap_preflight",
        )
        resolved_mcap_preflight = _resolve_mode_context_value(
            cv,
            payload,
            context_metadata,
            "mcap_preflight",
            aliases=mcap_aliases,
            getters=mcap_getters,
        )
        if (
            resolved_mcap_preflight is not None
            or "mcap_preflight" not in command_payload
        ):
            command_payload["mcap_preflight"] = resolved_mcap_preflight
    if str(cv_mode or "").strip().lower() in {"ground_robotics", "uav"}:
        export_aliases, export_getters = _mode_context_aliases(cv_mode, "export")
        resolved_export = _resolve_mode_context_value(
            cv,
            payload,
            context_metadata,
            "export",
            aliases=export_aliases,
            getters=export_getters,
        )
        if resolved_export is not None or "export" not in command_payload:
            command_payload["export"] = resolved_export
    command_payload["selection"] = _resolve_selection_payload(payload, context_metadata)
    workspace_context = _mode_workspace_context_snapshot(cv, cv_mode)
    if workspace_context or "workspace_context" not in command_payload:
        command_payload["workspace_context"] = workspace_context
    return command_payload


def _mode_context_aliases(
    cv_mode: str, key: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    mode = str(cv_mode or "").strip().lower()
    if mode == "uav":
        if key == "plan":
            return (
                (
                    "uav_plan",
                    "uav_cv_plan",
                    "current_uav_plan",
                    "active_uav_plan",
                ),
                ("get_uav_plan", "get_current_uav_plan", "current_uav_plan"),
            )
        if key == "run":
            return (
                (
                    "uav_run",
                    "uav_cv_run",
                    "current_uav_run",
                    "last_uav_run",
                ),
                ("get_uav_run", "get_current_uav_run", "current_uav_run"),
            )
        if key == "review":
            return (
                (
                    "uav_review",
                    "uav_cv_review_decision",
                    "uav_review_decision",
                    "uav_cv_review_draft",
                    "uav_review_draft",
                ),
                ("get_uav_review", "get_current_uav_review", "current_uav_review"),
            )
        if key == "export":
            return (
                (
                    "uav_export",
                    "uav_cv_export_manifest",
                    "uav_export_manifest",
                ),
                ("get_uav_export", "get_current_uav_export", "current_uav_export"),
            )
    if mode == "ground_robotics":
        if key == "plan":
            return (
                (
                    "ground_robotics_plan",
                    "ground_robotics_cv_plan",
                    "current_ground_robotics_plan",
                    "active_ground_robotics_plan",
                ),
                (
                    "get_ground_robotics_plan",
                    "get_current_ground_robotics_plan",
                    "current_ground_robotics_plan",
                ),
            )
        if key == "run":
            return (
                (
                    "ground_robotics_run",
                    "ground_robotics_cv_run",
                    "current_ground_robotics_run",
                    "last_ground_robotics_run",
                ),
                (
                    "get_ground_robotics_run",
                    "get_current_ground_robotics_run",
                    "current_ground_robotics_run",
                ),
            )
        if key == "review":
            return (
                (
                    "ground_robotics_review",
                    "ground_robotics_cv_review_decision",
                    "ground_robotics_review_decision",
                    "ground_robotics_cv_review_draft",
                    "ground_robotics_review_draft",
                ),
                (
                    "get_ground_robotics_review",
                    "get_current_ground_robotics_review",
                    "current_ground_robotics_review",
                ),
            )
        if key == "sensor_context":
            return (
                (
                    "ground_robotics_sensor_context",
                    "ground_robotics_cv_sensor_context",
                    "ground_robotics_context",
                    "ground_robotics_cv_context",
                    "current_ground_robotics_sensor_context",
                ),
                (
                    "get_ground_robotics_sensor_context",
                    "get_ground_robotics_cv_context",
                    "get_current_ground_robotics_sensor_context",
                    "current_ground_robotics_sensor_context",
                ),
            )
        if key == "export":
            return (
                (
                    "ground_robotics_export",
                    "ground_robotics_cv_export_manifest",
                    "ground_robotics_export_manifest",
                    "ground_robotics_cv_export_draft",
                    "ground_robotics_export_draft",
                ),
                (
                    "get_ground_robotics_export",
                    "get_current_ground_robotics_export",
                    "get_ground_robotics_export_draft",
                    "get_current_ground_robotics_export_draft",
                    "current_ground_robotics_export",
                ),
            )
        if key == "mcap_preflight":
            return (
                (
                    "ground_robotics_mcap_preflight",
                    "ground_robotics_cv_mcap_preflight",
                    "current_ground_robotics_mcap_preflight",
                ),
                (
                    "get_ground_robotics_mcap_preflight",
                    "get_current_ground_robotics_mcap_preflight",
                    "current_ground_robotics_mcap_preflight",
                ),
            )
    if mode == "industrial":
        if key == "plan":
            return (
                (
                    "industrial_plan",
                    "industrial_cv_plan",
                    "current_industrial_plan",
                    "active_industrial_plan",
                ),
                (
                    "get_industrial_plan",
                    "get_current_industrial_plan",
                    "current_industrial_plan",
                ),
            )
        if key == "run":
            return (
                (
                    "industrial_run",
                    "industrial_cv_run",
                    "current_industrial_run",
                    "last_industrial_run",
                ),
                (
                    "get_industrial_run",
                    "get_current_industrial_run",
                    "current_industrial_run",
                ),
            )
    return ((), ())


def _resolve_mode_context_value(
    cv: object,
    payload: Mapping[str, Any],
    context_metadata: Mapping[str, Any],
    key: str,
    *,
    aliases: tuple[str, ...],
    getters: tuple[str, ...],
) -> Any:
    for name in (key, *aliases):
        if name in payload:
            return payload[name]
        if name in context_metadata:
            return context_metadata[name]
    for name in aliases:
        value = getattr(cv, name, None)
        if value is not None:
            return value
    for name in getters:
        getter = getattr(cv, name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception("agent.cv.mode_context_getter_failed getter=%s", name)
            continue
        if value is not None:
            return value
    if key == "sensor_context" and "ground_robotics_cv_sensor_context" in aliases:
        return _load_ground_robotics_sensor_context_from_store(cv)
    return None


def _resolve_selection_payload(
    payload: Mapping[str, Any],
    context_metadata: Mapping[str, Any],
) -> dict[str, Any]:
    for source in (payload, context_metadata):
        value = source.get("selection")
        if isinstance(value, Mapping):
            return dict(value)
    return {}


def _load_ground_robotics_sensor_context_from_store(
    cv: object,
) -> dict[str, Any] | None:
    root = getattr(cv, "ground_robotics_cv_store_root", None) or getattr(
        cv,
        "ground_robotics_store_root",
        None,
    )
    session_id = str(
        getattr(cv, "ground_robotics_cv_session_id", None)
        or getattr(cv, "ground_robotics_session_id", None)
        or ""
    ).strip()
    source_id = str(
        getattr(cv, "ground_robotics_cv_source_id", None)
        or getattr(cv, "ground_robotics_source_id", None)
        or ""
    ).strip()
    if not root or not session_id:
        return None
    try:
        from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore

        store = GroundRoboticsMarkupStore.at(
            root,
            session_id=session_id,
        )
        if source_id:
            payload = store.read_sensor_context_evidence(source_id=source_id)
            ref = f"sources/{source_id}/sensor_bundle.json"
        else:
            rows = store.list_sensor_context_evidence()
            if len(rows) > 1:
                raise ValueError(
                    "Ground robotics sensor context source_id is required when "
                    "multiple persisted sensor contexts exist."
                )
            source_id, ref, payload = store.latest_sensor_context_evidence()
    except FileNotFoundError:
        return None
    except ValueError as exc:
        logger.error(
            "agent.cv.ground_robotics_sensor_context_store_invalid source_id=%s message=%s",
            source_id,
            exc,
        )
        return None
    except Exception:
        logger.exception(
            "agent.cv.ground_robotics_sensor_context_store_read_failed source_id=%s",
            source_id,
        )
        return None
    setattr(cv, "ground_robotics_cv_sensor_context", payload)
    setattr(cv, "ground_robotics_cv_sensor_context_ref", ref)
    setattr(cv, "ground_robotics_cv_source_id", source_id)
    return payload


def _sequence_action_context_guard(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
) -> ActionResult | None:
    if not spec.permission_required:
        return None
    expected = _request_sequence_workspace_context(request)
    live = _sequence_workspace_context_state(cv)
    if not live:
        if not expected:
            return None
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_stale",
            message=(
                "Sequence workspace context is no longer active. "
                "Refresh the agent context and preview the action again."
            ),
            details={
                "expected_sequence_context_revision": str(
                    expected.get("context_revision") or ""
                ),
                "actual_sequence_context_revision": "",
                "sequence_context_status": "missing",
            },
        )
    if not bool(live.get("active")):
        if not expected:
            return None
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_stale",
            message=(
                "Sequence workspace context changed after the action was "
                "prepared. Refresh the context and preview it again."
            ),
            details={
                "expected_sequence_context_revision": str(
                    expected.get("context_revision") or ""
                ),
                "actual_sequence_context_revision": str(
                    live.get("context_revision") or ""
                ),
                "sequence_context_status": str(live.get("status") or "inactive"),
            },
        )
    if not bool(live.get("available")):
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_unavailable",
            message=(
                "Sequence workspace context is unavailable, so this draft "
                "action cannot be prepared or applied."
            ),
            details={
                "actual_sequence_context_revision": str(
                    live.get("context_revision") or ""
                ),
                "sequence_context_status": str(live.get("status") or "unavailable"),
                "sequence_context_issue_codes": list(live.get("issue_codes") or ())[:8],
            },
        )
    if str(live.get("status") or "").strip().lower() != "ready":
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_partial",
            message=(
                "Sequence workspace context is partial, so this draft action "
                "cannot be prepared or applied without a refreshed complete "
                "context."
            ),
            details={
                "actual_sequence_context_revision": str(
                    live.get("context_revision") or ""
                ),
                "sequence_context_status": str(live.get("status") or "partial"),
                "sequence_context_issue_codes": list(live.get("issue_codes") or ())[:8],
            },
        )
    expected_revision = str(expected.get("context_revision") or "").strip()
    actual_revision = str(live.get("context_revision") or "").strip()
    if not expected_revision:
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_required",
            message=(
                "This Sequence draft action requires a bounded context "
                "snapshot. Refresh the agent context and preview it again."
            ),
            details={
                "actual_sequence_context_revision": actual_revision,
                "sequence_context_status": str(live.get("status") or ""),
            },
        )
    if expected_revision != actual_revision:
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.sequence_context_stale",
            message=(
                "Sequence selection, range, result, or authoring state changed "
                "after the action was prepared. Preview it again."
            ),
            details={
                "expected_sequence_context_revision": expected_revision,
                "actual_sequence_context_revision": actual_revision,
                "sequence_context_status": str(live.get("status") or ""),
            },
        )
    return None


def _request_sequence_workspace_context(
    request: ActionRequest,
) -> dict[str, Any]:
    context = getattr(request, "context", None)
    metadata = _mapping(getattr(context, "metadata", None))
    direct = _mapping(metadata.get("sequence_context"))
    if direct:
        return dict(direct)
    state = _mapping(metadata.get("cv_state"))
    workspace = _mapping(state.get("workspace"))
    nested = _mapping(workspace.get("sequence"))
    return dict(nested) if nested else {}
