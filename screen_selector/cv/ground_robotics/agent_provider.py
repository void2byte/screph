from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from ..app_mode import AppMode
from ..candidate_to_markup import require_single_canonical_markup_operation
from ..agent_contracts import (
    CVModeAgentCommand,
    CVModeAgentOutcome,
    CVModeAgentSnapshotRequest,
)
from ..markup_types import GROUND_ROBOTICS_MARKUP_CATALOG
from .adapters import Ros2ReadonlyAdapterContract, validate_nav2_readonly_request
from .domain.exports import GroundRoboticsExportManifest
from .domain.plans import GroundRobotCvPlan
from .domain.markup import GroundRoboticsMarkupRefPackage
from .domain.promotion import promote_ground_robotics_markup_ref_to_screen_element
from .domain.review import GroundRoboticsReviewDecision
from .planning.validator import validate_ground_robot_plan
from .workflow_status import (
    GROUND_ROBOTICS_WORKFLOW_BLOCKED_REASON,
    ground_robotics_dev_workspace_enabled,
    ground_robotics_workflow_status,
)


GROUND_ROBOTICS_AGENT_CONTEXT_SCHEMA = "cv-mode-agent-context.v1"

_READ_ONLY_ACTIONS = (
    "cv.ground_robotics.explain_context",
    "cv.ground_robotics.explain_markup_links",
    "cv.ground_robotics.summarize_run",
    "cv.ground_robotics.validate_sensor_contracts",
    "cv.ground_robotics.validate_transform_contract",
    "cv.ground_robotics.explain_traversability",
    "cv.ground_robotics.explain_localization",
    "cv.ground_robotics.explain_map",
)
_MUTATING_ACTIONS = (
    "cv.ground_robotics.create_plan_draft",
    "cv.ground_robotics.patch_plan_draft",
    "cv.ground_robotics.create_review_draft",
    "cv.ground_robotics.prepare_markup_promotion_patch",
    "cv.ground_robotics.prepare_export_draft",
)
_WORKFLOW_READY_REQUIRED_ACTIONS = _MUTATING_ACTIONS
_SUPPORTED_ACTIONS = (*_READ_ONLY_ACTIONS, *_MUTATING_ACTIONS)
_FORBIDDEN_ACTIONS = (
    "cv.ground_robotics.publish_cmd_vel",
    "cv.ground_robotics.send_nav_goal",
    "cv.ground_robotics.update_active_map",
    "cv.ground_robotics.execute_path",
    "cv.ground_robotics.accept_review",
)


@dataclass(frozen=True)
class GroundRoboticsCvAgentProvider:
    cv_mode: str = AppMode.GROUND_ROBOTICS.value

    @property
    def action_catalog(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "kind": kind,
                "risk": risk,
                "mutates_state": mutates,
                "requires_confirmation": confirmation,
                "workflow_ready_required": kind in _WORKFLOW_READY_REQUIRED_ACTIONS,
                "foundation_available": kind not in _WORKFLOW_READY_REQUIRED_ACTIONS,
            }
            for kind in _SUPPORTED_ACTIONS
            for risk, mutates, confirmation in (
                (
                    ("medium", True, True)
                    if kind in _MUTATING_ACTIONS
                    else ("read_only", False, False)
                ),
            )
        )

    @property
    def forbidden_actions(self) -> tuple[str, ...]:
        return _FORBIDDEN_ACTIONS

    def preview(self, command: CVModeAgentCommand) -> CVModeAgentOutcome:
        return self._dispatch_command(command, status="preview")

    def apply(self, command: CVModeAgentCommand) -> CVModeAgentOutcome:
        return self._dispatch_command(command, status="applied")

    def revert(self, revert_token: dict[str, Any]) -> CVModeAgentOutcome:
        return CVModeAgentOutcome(
            status="failed",
            payload={"revert_token": dict(revert_token or {})},
            diagnostics=(
                {
                    "code": "agent.cv.ground_robotics.revert_not_supported",
                    "message": (
                        "Ground robotics agent actions do not mutate robot "
                        "state directly."
                    ),
                    "severity": "error",
                },
            ),
        )

    def build_snapshot(
        self,
        request: CVModeAgentSnapshotRequest | None = None,
        *,
        plan: GroundRobotCvPlan | dict[str, Any] | None = None,
        markup_refs: GroundRoboticsMarkupRefPackage | dict[str, Any] | None = None,
        review: GroundRoboticsReviewDecision | dict[str, Any] | None = None,
        export: GroundRoboticsExportManifest | dict[str, Any] | None = None,
        run: Mapping[str, Any] | None = None,
        sensor_context: Mapping[str, Any] | None = None,
        mcap_preflight: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        selection = dict(getattr(request, "selection", {}) or {}) if request else {}
        request_plan = getattr(request, "plan", None) if request else None
        request_run = getattr(request, "run", None) if request else None
        plan_payload = _plan_payload(plan if plan is not None else request_plan)
        run_payload = _run_payload(run if run is not None else request_run)
        sensor_payload = _sensor_context_payload(sensor_context)
        package = _coerce_markup_package(markup_refs)
        review_payload = _review_payload(review)
        export_payload = _export_payload(export)
        markup_summary = _markup_summary(package)
        run_summary = _run_summary(
            run_payload,
            package=package,
            review_payload=review_payload,
            require_run=False,
        )
        sensor_snapshot = _sensor_snapshot(sensor_payload, run_payload=run_payload)
        snapshot = {
            "schema_version": GROUND_ROBOTICS_AGENT_CONTEXT_SCHEMA,
            "cv_mode": self.cv_mode,
            "context_revision": "",
            "selection": selection,
            "capabilities": [item["kind"] for item in self.action_catalog],
            "forbidden_capabilities": list(self.forbidden_actions),
            "markup_type_catalog": GROUND_ROBOTICS_MARKUP_CATALOG.to_dict(),
            "pipeline": _plan_pipeline_summary(plan_payload),
            "ground_robotics": {
                **sensor_snapshot,
                "plan": _plan_summary(plan_payload),
                "run": run_summary,
                "markup": markup_summary,
                "review": review_payload,
                "export": _export_summary(export_payload),
                "mcap_preflight": _mcap_preflight_summary(mcap_preflight),
                "review_state": (
                    str(review_payload.get("decision") or "not_reviewed")
                    if review_payload
                    else "not_reviewed"
                ),
            },
        }
        snapshot["context_revision"] = _revision(snapshot)
        return snapshot

    def command_snapshot(self, command: CVModeAgentCommand) -> dict[str, Any]:
        """Owner snapshot used both to freeze approval and to reject stale apply."""
        payload = dict(command.payload or {})
        return self.build_snapshot(
            plan=payload.get('plan'), markup_refs=payload.get('markup_refs'),
            review=_review_payload_for_stale_check(command.kind, payload),
            export=payload.get('export'), run=payload.get('run'),
            sensor_context=payload.get('sensor_context'),
            mcap_preflight=payload.get('mcap_preflight'))

    def _dispatch_command(
        self,
        command: CVModeAgentCommand,
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        if not isinstance(command, CVModeAgentCommand):
            raise TypeError("Ground robotics agent provider requires a command.")
        kind = str(command.kind or "").strip()
        payload = dict(command.payload or {})
        plan = payload.get("plan")
        if kind not in _SUPPORTED_ACTIONS:
            return _invalid_outcome(
                kind,
                "agent.cv.mode_action_not_supported",
                f"Ground robotics agent action is not supported: {kind}",
            )
        if kind in _MUTATING_ACTIONS:
            workflow = ground_robotics_workflow_status()
            if (
                not bool(workflow.get("workflow_ready"))
                and not ground_robotics_dev_workspace_enabled()
            ):
                return _workflow_not_ready_outcome(kind, workflow)
            stale = _stale_revision_diagnostic(
                command,
                self.command_snapshot(command),
                required=status == "applied",
            )
            if stale is not None:
                return CVModeAgentOutcome(
                    status="failed",
                    payload={"kind": kind},
                    diagnostics=(stale,),
                )
            if kind in {
                "cv.ground_robotics.create_plan_draft",
                "cv.ground_robotics.patch_plan_draft",
            }:
                return self._build_plan_draft_outcome(kind, payload, status=status)
            if kind == "cv.ground_robotics.create_review_draft":
                return self._build_review_draft_outcome(payload, status=status)
            if kind == "cv.ground_robotics.prepare_markup_promotion_patch":
                return self._build_markup_promotion_patch_outcome(
                    payload,
                    status=status,
                )
            if kind == "cv.ground_robotics.prepare_export_draft":
                return self._build_export_draft_outcome(payload, status=status)
        if kind == "cv.ground_robotics.explain_context":
            result = {
                "snapshot": self.build_snapshot(
                    plan=payload.get("plan"),
                    markup_refs=payload.get("markup_refs"),
                    review=payload.get("review"),
                    export=payload.get("export"),
                    run=payload.get("run"),
                    sensor_context=payload.get("sensor_context"),
                    mcap_preflight=payload.get("mcap_preflight"),
                )
            }
        elif kind == "cv.ground_robotics.explain_markup_links":
            result = {
                "markup_links": _markup_summary(
                    _coerce_markup_package(payload.get("markup_refs"))
                )
            }
        elif kind == "cv.ground_robotics.summarize_run":
            try:
                run_payload = _run_payload_required(payload.get("run"))
                package = _coerce_markup_package(payload.get("markup_refs"))
                review_payload = _review_payload(payload.get("review"))
                result = {
                    "run_summary": _run_summary(
                        run_payload,
                        package=package,
                        review_payload=review_payload,
                        require_run=True,
                    )
                }
            except Exception as exc:
                return _invalid_outcome(
                    kind,
                    "agent.cv.ground_robotics.context_missing",
                    f"Ground robotics run summary context is invalid: {exc}",
                )
        elif kind == "cv.ground_robotics.validate_sensor_contracts":
            try:
                sensor_payload = _sensor_context_payload_required(payload)
                validation = _validate_sensor_contracts(sensor_payload)
                result = {"validation": validation}
                diagnostics = tuple(_diagnostics_from_validation(validation))
                return CVModeAgentOutcome(
                    status=(
                        "blocked"
                        if str(validation.get("status") or "") == "blocked"
                        else status
                    ),
                    payload=result,
                    diagnostics=diagnostics,
                )
            except Exception as exc:
                return _invalid_outcome(
                    kind,
                    "agent.cv.ground_robotics.sensor_contract_invalid",
                    f"Ground robotics sensor contract is invalid: {exc}",
                )
        elif kind == "cv.ground_robotics.validate_transform_contract":
            try:
                sensor_payload = _sensor_context_payload_required(payload)
                transform_contract = _require_transform_contract_from_sensor_context(
                    sensor_payload
                )
                validation = _validate_transform_contracts(transform_contract)
                result = {
                    "validation": validation,
                }
                diagnostics = tuple(_diagnostics_from_validation(validation))
                return CVModeAgentOutcome(
                    status=(
                        "blocked"
                        if str(validation.get("status") or "") == "blocked"
                        else status
                    ),
                    payload=result,
                    diagnostics=diagnostics,
                )
            except Exception as exc:
                return _invalid_outcome(
                    kind,
                    "agent.cv.ground_robotics.transform_contract_invalid",
                    f"Ground robotics transform contract is invalid: {exc}",
                )
        elif kind == "cv.ground_robotics.explain_traversability":
            return _read_only_explanation_outcome(
                kind,
                status=status,
                builder=_traversability_explanation,
                payload=payload,
            )
        elif kind == "cv.ground_robotics.explain_localization":
            return _read_only_explanation_outcome(
                kind,
                status=status,
                builder=_localization_explanation,
                payload=payload,
            )
        elif kind == "cv.ground_robotics.explain_map":
            return _read_only_explanation_outcome(
                kind,
                status=status,
                builder=_map_explanation,
                payload=payload,
            )
        else:
            result = {}
        return CVModeAgentOutcome(status=status, payload=result, diagnostics=())

    def _build_plan_draft_outcome(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        plan_payload = (
            payload.get("replacement_plan")
            or payload.get("draft_plan")
            or payload.get("plan_draft")
            or payload.get("plan")
        )
        if not isinstance(plan_payload, Mapping):
            return _invalid_outcome(
                kind,
                "agent.cv.ground_robotics.plan_invalid",
                "Ground robotics plan draft payload must contain a plan object.",
            )
        try:
            draft = GroundRobotCvPlan.from_dict(dict(plan_payload))
        except Exception as exc:
            return _invalid_outcome(
                kind,
                "agent.cv.ground_robotics.plan_invalid",
                f"Ground robotics plan draft is invalid: {exc}",
            )
        sensor_ref_mismatch = _plan_sensor_bundle_ref_mismatch(
            draft,
            payload.get("sensor_context"),
        )
        if sensor_ref_mismatch is not None:
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": kind},
                diagnostics=(sensor_ref_mismatch,),
            )
        validation = _validate_plan(draft)
        validation_diagnostics = tuple(
            dict(item)
            for item in validation.get("diagnostics", []) or []
            if isinstance(item, dict)
        )
        resolved_status = (
            "blocked"
            if status == "applied" and validation.get("status") != "ok"
            else status
        )
        return CVModeAgentOutcome(
            status=resolved_status,
            payload={
                "kind": kind,
                "draft_plan": draft.to_dict(),
                "validation": validation,
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    markup_refs=payload.get("markup_refs"),
                    review=_review_payload_for_revision(payload),
                    export=payload.get("export"),
                    run=payload.get("run"),
                    sensor_context=payload.get("sensor_context"),
                    mcap_preflight=payload.get("mcap_preflight"),
                )["context_revision"],
            },
            diagnostics=validation_diagnostics,
        )

    def _build_review_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        review_payload = _review_payload_for_revision(payload)
        if not isinstance(review_payload, dict):
            return _invalid_outcome(
                "cv.ground_robotics.create_review_draft",
                "agent.cv.ground_robotics.review_invalid",
                "Ground robotics candidate decision payload must contain a candidate decision object.",
            )
        try:
            draft = GroundRoboticsReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_outcome(
                "cv.ground_robotics.create_review_draft",
                "agent.cv.ground_robotics.review_invalid",
                f"Ground robotics candidate decision is invalid: {exc}",
            )
        markup_refs = _coerce_markup_package(payload.get("markup_refs"))
        diagnostic = _review_draft_markup_refs_diagnostic(draft, markup_refs)
        if diagnostic is not None:
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": "cv.ground_robotics.create_review_draft"},
                diagnostics=(diagnostic,),
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.ground_robotics.create_review_draft",
                "review_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    markup_refs=markup_refs,
                    review=draft,
                    export=payload.get("export"),
                    mcap_preflight=payload.get("mcap_preflight"),
                )["context_revision"],
            },
            diagnostics=(),
        )

    def _build_export_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        export_payload = (
            payload.get("export_draft")
            or payload.get("draft_export")
            or payload.get("export_manifest")
            or payload.get("manifest")
        )
        if not isinstance(export_payload, Mapping):
            return _invalid_outcome(
                "cv.ground_robotics.prepare_export_draft",
                "agent.cv.ground_robotics.export_invalid",
                "Ground robotics evidence manifest payload must contain an evidence manifest object.",
            )
        try:
            draft = GroundRoboticsExportManifest.from_dict(dict(export_payload))
        except Exception as exc:
            return _invalid_outcome(
                "cv.ground_robotics.prepare_export_draft",
                "agent.cv.ground_robotics.export_invalid",
                f"Ground robotics evidence manifest is invalid: {exc}",
            )
        diagnostic = _export_draft_diagnostic(
            draft,
            run_payload=_run_payload(payload.get("run")),
            sensor_context=payload.get("sensor_context"),
            requested_formats=payload.get("requested_formats"),
            mcap_writer_backend_available=payload.get(
                "mcap_writer_backend_available"
            ),
        )
        if diagnostic is not None:
            return CVModeAgentOutcome(
                status=(
                    "blocked"
                    if diagnostic["code"]
                    in {
                        "agent.cv.ground_robotics.review_required",
                        "agent.cv.ground_robotics.control_action_prohibited",
                        "agent.cv.ground_robotics.mcap_backend_missing",
                    }
                    else "failed"
                ),
                payload={
                    "kind": "cv.ground_robotics.prepare_export_draft",
                    "export_draft": draft.to_dict(),
                },
                diagnostics=(diagnostic,),
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.ground_robotics.prepare_export_draft",
                "export_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    markup_refs=payload.get("markup_refs"),
                    review=_review_payload_for_revision(payload),
                    export=payload.get("export"),
                    run=payload.get("run"),
                    sensor_context=payload.get("sensor_context"),
                    mcap_preflight=payload.get("mcap_preflight"),
                )["context_revision"],
            },
            diagnostics=(),
        )

    def _build_markup_promotion_patch_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        try:
            package = _coerce_markup_package_required(payload.get("markup_refs"))
            review = GroundRoboticsReviewDecision.from_dict(
                dict(_review_payload_for_revision(payload) or {})
            )
        except Exception as exc:
            return _invalid_outcome(
                "cv.ground_robotics.prepare_markup_promotion_patch",
                "agent.cv.ground_robotics.markup_promotion_invalid",
                f"Ground robotics candidate-to-markup payload is invalid: {exc}",
            )
        candidate_id = str(
            payload.get("markup_candidate_id")
            or review.markup_candidate_id
            or ""
        ).strip()
        if candidate_id and candidate_id != review.markup_candidate_id:
            return _invalid_outcome(
                "cv.ground_robotics.prepare_markup_promotion_patch",
                "agent.cv.ground_robotics.markup_promotion_invalid",
                (
                    "Ground robotics candidate-to-markup candidate id does not "
                    "match candidate decision."
                ),
            )
        ref = next(
            (
                item
                for item in package.refs
                if item.markup_candidate_id == review.markup_candidate_id
            ),
            None,
        )
        if ref is None:
            return _invalid_outcome(
                "cv.ground_robotics.prepare_markup_promotion_patch",
                "agent.cv.ground_robotics.markup_candidate_missing",
                (
                    "Ground robotics candidate-to-markup patch references an unknown "
                    "markup_candidate_id."
                ),
            )
        try:
            promotion = promote_ground_robotics_markup_ref_to_screen_element(
                ref,
                review,
                element_id=str(payload.get("element_id") or ""),
                name=str(payload.get("name") or ""),
            )
        except Exception as exc:
            return _invalid_outcome(
                "cv.ground_robotics.prepare_markup_promotion_patch",
                "agent.cv.ground_robotics.markup_promotion_invalid",
                f"Ground robotics candidate-to-markup patch is invalid: {exc}",
            )
        patch = promotion.to_project_patch()
        _attach_payload_markup_refs_ref_to_promotion_patch(patch, payload)
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.ground_robotics.prepare_markup_promotion_patch",
                "promotion_patch": patch,
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    markup_refs=package,
                    review=review,
                    export=payload.get("export"),
                    run=payload.get("run"),
                    sensor_context=payload.get("sensor_context"),
                    mcap_preflight=payload.get("mcap_preflight"),
                )["context_revision"],
            },
            diagnostics=(),
        )


def _coerce_markup_package(
    value: GroundRoboticsMarkupRefPackage | dict[str, Any] | None,
) -> GroundRoboticsMarkupRefPackage | None:
    if value is None:
        return None
    if isinstance(value, GroundRoboticsMarkupRefPackage):
        return value
    if isinstance(value, dict):
        return GroundRoboticsMarkupRefPackage.from_dict(dict(value))
    raise TypeError(
        "Ground robotics markup_refs must be a GroundRoboticsMarkupRefPackage or mapping."
    )


def _coerce_plan(value: GroundRobotCvPlan | dict[str, Any] | None) -> GroundRobotCvPlan | None:
    if value is None:
        return None
    if isinstance(value, GroundRobotCvPlan):
        return value
    if isinstance(value, dict):
        return GroundRobotCvPlan.from_dict(dict(value))
    raise TypeError("Ground robotics plan must be a GroundRobotCvPlan or mapping.")


def _plan_payload(value: GroundRobotCvPlan | dict[str, Any] | None) -> dict[str, Any]:
    plan = _coerce_plan(value)
    return plan.to_dict() if plan is not None else {}


def _coerce_export(
    value: GroundRoboticsExportManifest | dict[str, Any] | None,
) -> GroundRoboticsExportManifest | None:
    if value is None:
        return None
    if isinstance(value, GroundRoboticsExportManifest):
        return value
    if isinstance(value, dict):
        if not value:
            return None
        return GroundRoboticsExportManifest.from_dict(dict(value))
    raise TypeError(
        "Ground robotics export must be a GroundRoboticsExportManifest or mapping."
    )


def _export_payload(
    value: GroundRoboticsExportManifest | dict[str, Any] | None,
) -> dict[str, Any]:
    export = _coerce_export(value)
    return export.to_dict() if export is not None else {}


def _export_summary(export_payload: Mapping[str, Any]) -> dict[str, Any]:
    artifacts = [
        dict(item)
        for item in list(export_payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    review_refs = [
        str(item)
        for item in list(export_payload.get("review_decision_refs") or [])
        if str(item or "").strip()
    ]
    if str(export_payload.get("review_decision_ref") or "").strip():
        review_refs.append(str(export_payload.get("review_decision_ref")))
    metadata = export_payload.get("metadata")
    metadata_map = metadata if isinstance(metadata, Mapping) else {}
    return {
        "schema_version": str(export_payload.get("schema_version") or ""),
        "session_id": str(export_payload.get("session_id") or ""),
        "run_id": str(export_payload.get("run_id") or ""),
        "run_ref": str(export_payload.get("run_ref") or ""),
        "plan_ref": str(export_payload.get("plan_ref") or ""),
        "sensor_bundle_ref": str(export_payload.get("sensor_bundle_ref") or ""),
        "markup_refs_ref": str(export_payload.get("markup_refs_ref") or ""),
        "type_catalog_id": str(export_payload.get("type_catalog_id") or ""),
        "artifact_count": len(artifacts),
        "artifact_keys": [
            str(item.get("artifact_key") or "") for item in artifacts[:50]
        ],
        "review_required": bool(export_payload.get("review_required", True)),
        "review_ref_count": len(review_refs),
        "projection_manifest_ref": str(
            metadata_map.get("projection_manifest_ref") or ""
        ),
        "publishes_control": bool(export_payload.get("publishes_control", False)),
        "training_performed_by_screph": bool(
            export_payload.get("training_performed_by_screph", False)
        ),
    }


def _mcap_preflight_summary(value: Mapping[str, Any] | None) -> dict[str, Any]:
    payload = value if isinstance(value, Mapping) else {}
    if not payload:
        return {"available": False}
    capability = payload.get("capability")
    capability_map = capability if isinstance(capability, Mapping) else {}
    preflight = payload.get("preflight")
    preflight_map = preflight if isinstance(preflight, Mapping) else {}
    channels = [
        dict(item)
        for item in list(preflight_map.get("channels") or [])
        if isinstance(item, Mapping)
    ]
    missing = [
        str(item)
        for item in list(preflight_map.get("missing_serializers") or [])
        if str(item or "").strip()
    ]
    return {
        "available": bool(payload.get("available", False)),
        "run_id": str(payload.get("run_id") or preflight_map.get("run_id") or ""),
        "run_ref": str(payload.get("run_ref") or preflight_map.get("run_ref") or ""),
        "backend_id": str(capability_map.get("backend_id") or ""),
        "reason": str(capability_map.get("reason") or ""),
        "channel_count": len(channels),
        "channels": channels[:20],
        "missing_serializers": missing,
    }


def _validate_plan(plan: GroundRobotCvPlan) -> dict[str, Any]:
    diagnostics = validate_ground_robot_plan(plan)
    return {
        "status": (
            "ok"
            if not any(item.severity == "error" for item in diagnostics)
            else "blocked"
        ),
        "diagnostics": [item.to_dict() for item in diagnostics],
    }


def _export_draft_diagnostic(
    draft: GroundRoboticsExportManifest,
    *,
    run_payload: Mapping[str, Any] | None = None,
    sensor_context: object = None,
    requested_formats: object = None,
    mcap_writer_backend_available: object = None,
) -> dict[str, Any] | None:
    missing = [
        key
        for key, value in (
            ("session_id", draft.session_id),
            ("run_id", draft.run_id),
            ("run_ref", draft.run_ref),
            ("plan_ref", draft.plan_ref),
            ("sensor_bundle_ref", draft.sensor_bundle_ref),
            ("markup_refs_ref", draft.markup_refs_ref),
        )
        if not str(value or "").strip()
    ]
    if missing:
        return {
            "code": "agent.cv.ground_robotics.export_invalid",
            "message": (
                "Ground robotics evidence manifest is missing required fields: "
                + ", ".join(missing)
                + "."
            ),
            "severity": "error",
            "details": {"missing_fields": missing},
        }
    if not draft.artifacts:
        return {
            "code": "agent.cv.ground_robotics.export_invalid",
            "message": "Ground robotics evidence manifest must include at least one artifact.",
            "severity": "error",
        }
    if draft.review_required and not _has_review_refs(draft):
        return {
            "code": "agent.cv.ground_robotics.review_required",
            "message": (
                "Ground robotics evidence manifest requires accepted candidate "
                "decision refs before it can be used."
            ),
            "severity": "error",
        }
    if draft.type_catalog_id and draft.type_catalog_id != GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id:
        return {
            "code": "agent.cv.ground_robotics.export_invalid",
            "message": (
                "Ground robotics evidence manifest type_catalog_id must match the "
                "ground robotics markup catalog."
            ),
            "severity": "error",
            "details": {
                "type_catalog_id": draft.type_catalog_id,
                "expected_type_catalog_id": GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id,
            },
        }
    if draft.publishes_control:
        return {
            "code": "agent.cv.ground_robotics.control_action_prohibited",
            "message": (
                "Ground robotics evidence manifest must not publish control outputs."
            ),
            "severity": "error",
            "details": {"publishes_control": True},
        }
    if _export_requests_mcap(draft, requested_formats=requested_formats):
        if not bool(mcap_writer_backend_available):
            return {
                "code": "agent.cv.ground_robotics.mcap_backend_missing",
                "message": (
                    "Ground robotics evidence manifest requests MCAP output and "
                    "requires an explicit writer backend."
                ),
                "severity": "error",
                "details": {
                    "requested_formats": list(
                        _requested_export_formats(requested_formats)
                    ),
                    "mcap_writer_backend_available": False,
                },
            }
    control_artifact = _control_like_export_artifact(draft.artifacts)
    if control_artifact is not None:
        return {
            "code": "agent.cv.ground_robotics.control_action_prohibited",
            "message": (
                "Ground robotics evidence manifest contains a prohibited "
                "control-like artifact."
            ),
            "severity": "error",
            "details": {"artifact": control_artifact},
        }
    sensor_context_map = sensor_context if isinstance(sensor_context, Mapping) else {}
    expected_sensor_ref = str(
        sensor_context_map.get("sensor_bundle_ref") or ""
    ).strip()
    if expected_sensor_ref:
        source_refs = {
            str(item or "").strip()
            for item in list(draft.source_refs or ())
            if str(item or "").strip()
        }
        if draft.sensor_bundle_ref != expected_sensor_ref:
            return {
                "code": "agent.cv.ground_robotics.export_sensor_context_mismatch",
                "message": (
                    "Ground robotics evidence manifest sensor_bundle_ref does not "
                    "match the selected sensor context."
                ),
                "severity": "error",
                "details": {
                    "sensor_bundle_ref": draft.sensor_bundle_ref,
                    "selected_sensor_bundle_ref": expected_sensor_ref,
                },
            }
        if expected_sensor_ref not in source_refs:
            return {
                "code": "agent.cv.ground_robotics.export_sensor_context_mismatch",
                "message": (
                    "Ground robotics evidence manifest source_refs must include the "
                    "selected sensor context."
                ),
                "severity": "error",
                "details": {
                    "source_refs": sorted(source_refs),
                    "selected_sensor_bundle_ref": expected_sensor_ref,
                },
            }
    if run_payload:
        run_id = str(run_payload.get("run_id") or "").strip()
        if run_id and draft.run_id != run_id:
            return {
                "code": "agent.cv.ground_robotics.export_invalid",
                "message": (
                    "Ground robotics evidence manifest run_id does not match the "
                    "current run."
                ),
                "severity": "error",
                "details": {"draft_run_id": draft.run_id, "run_id": run_id},
            }
        expected_run_ref = str(run_payload.get("run_ref") or "").strip()
        if expected_run_ref and draft.run_ref != expected_run_ref:
            return {
                "code": "agent.cv.ground_robotics.export_invalid",
                "message": (
                    "Ground robotics evidence manifest run_ref does not match the "
                    "current run."
                ),
                "severity": "error",
                "details": {
                    "run_ref": draft.run_ref,
                    "expected_run_ref": expected_run_ref,
                },
            }
        expected_plan_ref = str(run_payload.get("plan_ref") or "").strip()
        if expected_plan_ref and draft.plan_ref != expected_plan_ref:
            return {
                "code": "agent.cv.ground_robotics.export_invalid",
                "message": (
                    "Ground robotics evidence manifest plan_ref does not match the "
                    "current run."
                ),
                "severity": "error",
                "details": {
                    "plan_ref": draft.plan_ref,
                    "expected_plan_ref": expected_plan_ref,
                },
            }
        expected_markup_refs = _run_markup_refs_candidates(run_payload)
        draft_markup_ref = str(draft.markup_refs_ref or "").strip()
        if expected_markup_refs and draft_markup_ref not in expected_markup_refs:
            return {
                "code": "agent.cv.ground_robotics.export_invalid",
                "message": (
                    "Ground robotics evidence manifest markup_refs_ref does not match "
                    "the current run."
                ),
                "severity": "error",
                "details": {
                    "markup_refs_ref": draft_markup_ref,
                    "expected_markup_refs_ref": sorted(expected_markup_refs)[0],
                },
            }
        if draft_markup_ref and not expected_markup_refs:
            return {
                "code": "agent.cv.ground_robotics.export_invalid",
                "message": (
                    "Ground robotics evidence manifest references markup refs that are "
                    "absent from the current run."
                ),
                "severity": "error",
                "details": {"markup_refs_ref": draft_markup_ref},
            }
    return None


def _run_markup_refs_candidates(run_payload: Mapping[str, Any]) -> set[str]:
    artifact_ref = str(
        dict(run_payload.get("artifact_refs") or {}).get("markup_refs") or ""
    ).strip()
    if not artifact_ref:
        return set()
    refs = {artifact_ref}
    run_ref = str(run_payload.get("run_ref") or "").strip()
    if run_ref and "/" in run_ref and not artifact_ref.startswith("runs/"):
        refs.add(run_ref.rsplit("/", 1)[0] + "/" + artifact_ref)
    return refs


def _has_review_refs(draft: GroundRoboticsExportManifest) -> bool:
    if str(draft.review_decision_ref or "").strip():
        return True
    return any(str(item or "").strip() for item in draft.review_decision_refs)


def _export_requests_mcap(
    draft: GroundRoboticsExportManifest,
    *,
    requested_formats: object = None,
) -> bool:
    formats = set(_requested_export_formats(requested_formats))
    metadata = draft.metadata if isinstance(draft.metadata, Mapping) else {}
    formats.update(_requested_export_formats(metadata.get("requested_formats")))
    return "mcap" in formats or "mcap_replay" in formats


def _requested_export_formats(values: object) -> tuple[str, ...]:
    if values in (None, ""):
        return ()
    if isinstance(values, str):
        raw = (part.strip() for part in values.split(","))
    elif isinstance(values, (list, tuple, set)):
        raw = (str(item).strip() for item in values)
    else:
        return ()
    aliases = {"mcap_replay": "mcap"}
    return tuple(
        dict.fromkeys(
            aliases.get(item.lower(), item.lower()) for item in raw if item
        )
    )


def _control_like_export_artifact(
    artifacts: tuple[dict[str, Any], ...],
) -> dict[str, Any] | None:
    prohibited = (
        "cmd_vel",
        "motor",
        "actuator",
        "nav_goal",
        "path_execution",
        "execute_path",
        "control",
        "trajectory_command",
        "twist",
    )
    for artifact in artifacts:
        haystack = " ".join(
            str(artifact.get(key) or "").lower()
            for key in (
                "artifact_key",
                "artifact_role",
                "format",
                "media_type",
                "topic",
                "message_type",
            )
        )
        if any(token in haystack for token in prohibited):
            return {
                key: artifact.get(key)
                for key in (
                    "artifact_key",
                    "artifact_role",
                    "format",
                    "media_type",
                    "topic",
                    "message_type",
                )
                if key in artifact
            }
    return None


def _plan_summary(plan_payload: Mapping[str, Any]) -> dict[str, Any]:
    actions = [
        dict(item)
        for item in list(plan_payload.get("actions") or [])
        if isinstance(item, Mapping)
    ]
    step_types = [
        str(step.get("step_type") or step.get("type") or "")
        for action in actions
        for step in list(action.get("steps") or [])
        if isinstance(step, Mapping)
    ]
    return {
        "schema_version": str(plan_payload.get("schema_version") or ""),
        "plan_id": str(plan_payload.get("plan_id") or ""),
        "mission_id": str(plan_payload.get("mission_id") or ""),
        "sensor_bundle_ref": str(plan_payload.get("sensor_bundle_ref") or ""),
        "review_policy": str(plan_payload.get("review_policy") or ""),
        "control_policy": str(plan_payload.get("control_policy") or ""),
        "action_count": len(actions),
        "action_types": [
            str(action.get("action_type") or "") for action in actions[:50]
        ],
        "step_count": len(step_types),
        "step_types": step_types[:50],
        "step_types_truncated": len(step_types) > 50,
    }


def _plan_sensor_bundle_ref_mismatch(
    plan: GroundRobotCvPlan,
    sensor_context: object,
) -> dict[str, Any] | None:
    if not isinstance(sensor_context, Mapping):
        return None
    expected_ref = str(sensor_context.get("sensor_bundle_ref") or "").strip()
    if not expected_ref:
        return None
    plan_refs: list[tuple[str, str]] = []
    plan_ref = str(plan.sensor_bundle_ref or "").strip()
    if plan_ref:
        plan_refs.append(("plan", plan_ref))
    for action in plan.actions:
        action_ref = str(action.source_bundle_ref or "").strip()
        if action_ref:
            plan_refs.append((f"action:{action.action_id}", action_ref))
    mismatches = [
        {"scope": scope, "sensor_bundle_ref": ref}
        for scope, ref in plan_refs
        if ref != expected_ref
    ]
    if not mismatches:
        return None
    return {
        "code": "agent.cv.ground_robotics.plan_sensor_context_mismatch",
        "message": (
            "Ground robotics plan sensor_bundle_ref does not match the selected "
            "sensor context."
        ),
        "severity": "error",
        "details": {
            "selected_sensor_bundle_ref": expected_ref,
            "mismatches": mismatches,
        },
    }


def _review_draft_markup_refs_diagnostic(
    review: GroundRoboticsReviewDecision,
    package: GroundRoboticsMarkupRefPackage | None,
) -> dict[str, Any] | None:
    if package is None:
        return None
    if review.source_id != package.source_id:
        return _review_draft_invalid_diagnostic(
            "Ground robotics candidate decision source_id does not match markup_refs source_id.",
            {
                "review_source_id": review.source_id,
                "markup_refs_source_id": package.source_id,
            },
        )
    refs = tuple(package.refs)
    candidate_refs = [
        ref for ref in refs if ref.markup_candidate_id == review.markup_candidate_id
    ]
    if not candidate_refs:
        return _review_draft_invalid_diagnostic(
            "Ground robotics candidate decision references an unknown markup_candidate_id.",
            {"markup_candidate_id": review.markup_candidate_id},
        )
    known_artifacts = {
        str(ref.source_artifact_ref or "").strip()
        for ref in refs
        if str(ref.source_artifact_ref or "").strip()
    }
    if review.artifact_ref not in known_artifacts:
        return _review_draft_invalid_diagnostic(
            "Ground robotics candidate decision artifact_ref does not belong to markup_refs.",
            {"artifact_ref": review.artifact_ref},
        )
    candidate_artifacts = {
        str(ref.source_artifact_ref or "").strip()
        for ref in candidate_refs
        if str(ref.source_artifact_ref or "").strip()
    }
    if candidate_artifacts and review.artifact_ref not in candidate_artifacts:
        return _review_draft_invalid_diagnostic(
            "Ground robotics candidate decision artifact_ref does not match markup_candidate_id.",
            {
                "artifact_ref": review.artifact_ref,
                "markup_candidate_id": review.markup_candidate_id,
            },
        )
    return None


def _review_draft_invalid_diagnostic(
    message: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    return {
        "code": "agent.cv.ground_robotics.review_markup_refs_mismatch",
        "message": message,
        "severity": "error",
        "details": details,
    }


def _plan_pipeline_summary(plan_payload: Mapping[str, Any]) -> dict[str, Any]:
    if not plan_payload:
        return {
            "schema_version": "",
            "step_types": [],
            "validation_codes": [],
        }
    plan = GroundRobotCvPlan.from_dict(dict(plan_payload))
    validation = _validate_plan(plan)
    return {
        "schema_version": plan.schema_version,
        "step_types": _plan_summary(plan_payload)["step_types"],
        "validation_codes": [
            str(item.get("code") or "")
            for item in list(validation.get("diagnostics") or [])
            if isinstance(item, Mapping)
        ],
    }


def _attach_payload_markup_refs_ref_to_promotion_patch(
    patch: dict[str, Any],
    payload: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        payload.get("markup_refs_ref") or payload.get("mode_package_ref") or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="Ground robotics promotion",
        expected_target_kind="element",
    )
    element = operation["payload"]
    properties = element.get("properties")
    if not isinstance(properties, dict):
        properties = {}
        element["properties"] = properties
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _coerce_markup_package_required(
    value: GroundRoboticsMarkupRefPackage | dict[str, Any] | None,
) -> GroundRoboticsMarkupRefPackage:
    package = _coerce_markup_package(value)
    if package is None:
        raise ValueError(
            "Ground robotics candidate-to-markup patch requires markup_refs."
        )
    return package


def _markup_summary(package: GroundRoboticsMarkupRefPackage | None) -> dict[str, Any]:
    if package is None:
        return {
            "type_catalog_id": GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id,
            "type_namespace": GROUND_ROBOTICS_MARKUP_CATALOG.type_namespace,
            "source_id": "",
            "candidate_count": 0,
            "by_evidence_kind": {},
            "candidates": [],
        }
    payload = package.to_dict()
    return {
        "type_catalog_id": payload["type_catalog_id"],
        "type_namespace": payload["type_namespace"],
        "source_id": payload["source_id"],
        "candidate_count": payload["summary"]["candidate_count"],
        "by_evidence_kind": dict(payload["summary"]["by_evidence_kind"]),
        "candidates": [
            {
                "markup_candidate_id": item.markup_candidate_id,
                "type_id": item.type_id,
                "type_catalog_id": item.type_catalog_id,
                "evidence_kind": item.evidence_kind,
                "evidence_id": item.evidence_id,
                "source_artifact_ref": item.source_artifact_ref,
            }
            for item in package.refs[:50]
        ],
    }


def _review_payload(value: GroundRoboticsReviewDecision | dict[str, Any] | None) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, GroundRoboticsReviewDecision):
        return value.to_dict()
    if isinstance(value, dict):
        return GroundRoboticsReviewDecision.from_dict(dict(value)).to_dict()
    raise TypeError(
        "Ground robotics review must be a GroundRoboticsReviewDecision or mapping."
    )


def _review_payload_for_revision(payload: dict[str, Any]) -> Any:
    return (
        payload.get("review_decision")
        or payload.get("review_draft")
        or payload.get("draft_review")
        or payload.get("review")
        or payload.get("decision")
    )


def _review_payload_for_stale_check(kind: str, payload: dict[str, Any]) -> Any:
    if kind == "cv.ground_robotics.create_review_draft":
        return payload.get("review") or payload.get("review_decision")
    return _review_payload_for_revision(payload)


def _run_payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    raise TypeError("Ground robotics run context must be a mapping or to_dict object.")


def _run_payload_required(value: Any) -> dict[str, Any]:
    payload = _run_payload(value)
    if not payload:
        raise ValueError("Ground robotics run context is required.")
    _validate_ground_robotics_run_payload(payload)
    return payload


def _sensor_context_payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    raise TypeError(
        "Ground robotics sensor context must be a mapping or to_dict object."
    )


def _sensor_context_payload_required(payload: Mapping[str, Any]) -> dict[str, Any]:
    context = _sensor_context_payload(
        payload.get("sensor_context")
        or payload.get("sensor_bundle")
        or payload.get("source_bundle")
    )
    if not context:
        context = {
            key: payload[key]
            for key in (
                "sensor_bundle_ref",
                "streams",
                "time_contract",
                "transform_contract",
                "calibration_status",
                "robot_geometry_ref",
                "depth_scale_type",
                "ros2_adapter_contract",
                "ros2_topics",
                "ros2_services",
                "ros2_actions",
                "nav2_requests",
            )
            if key in payload
        }
    if not context:
        raise ValueError("Ground robotics sensor context is required.")
    cv_mode = str(context.get("cv_mode") or AppMode.GROUND_ROBOTICS.value).strip()
    if cv_mode != AppMode.GROUND_ROBOTICS.value:
        raise ValueError(
            f"Ground robotics sensor context cv_mode must be {AppMode.GROUND_ROBOTICS.value!r}."
        )
    return context


def _sensor_snapshot(
    sensor_context: Mapping[str, Any],
    *,
    run_payload: Mapping[str, Any],
) -> dict[str, Any]:
    context = dict(sensor_context or {})
    source = context if context else dict(run_payload or {})
    time_contract = _time_contract_from_sensor_context(source)
    transform_contract = _transform_contract_from_sensor_context(source)
    artifact_refs = source.get("artifact_refs", source.get("artifacts", ()))
    return {
        "sensor_bundle_ref": str(source.get("sensor_bundle_ref") or ""),
        "stream_summary": _stream_summary(source.get("streams")),
        "time_contract": time_contract,
        "transform_contract": transform_contract,
        "calibration_status": str(source.get("calibration_status") or "unknown"),
        "robot_geometry_ref": str(source.get("robot_geometry_ref") or ""),
        "depth_scale_type": str(source.get("depth_scale_type") or ""),
        "localization_state": str(source.get("localization_state") or "unknown"),
        "map_summary": _redacted_mapping(source.get("map_summary")),
        "artifact_refs": _artifact_ref_summary(artifact_refs),
    }


def _stream_summary(value: Any) -> list[dict[str, Any]]:
    streams = value if isinstance(value, (list, tuple)) else ()
    summary: list[dict[str, Any]] = []
    for item in streams[:50]:
        if not isinstance(item, Mapping):
            continue
        summary.append(
            {
                "stream_id": str(item.get("stream_id") or item.get("id") or ""),
                "kind": str(item.get("kind") or item.get("type") or ""),
                "frame_id": str(item.get("frame_id") or ""),
                "clock_domain": str(item.get("clock_domain") or ""),
                "artifact_ref": str(item.get("artifact_ref") or item.get("ref") or ""),
            }
        )
    return summary


def _time_contract_from_sensor_context(value: Mapping[str, Any]) -> dict[str, Any]:
    raw = value.get("time_contract")
    contract = dict(raw) if isinstance(raw, Mapping) else {}
    return {
        "clock_domains": list(contract.get("clock_domains") or ()),
        "sync_status": str(contract.get("sync_status") or "unknown"),
        "max_delta_ns": contract.get("max_delta_ns"),
        "missing_timebase": list(contract.get("missing_timebase") or ()),
        "unsynchronized_streams": list(
            contract.get("unsynchronized_streams") or ()
        ),
    }


def _transform_contract_from_sensor_context(value: Mapping[str, Any]) -> dict[str, Any]:
    raw = value.get("transform_contract")
    contract = dict(raw) if isinstance(raw, Mapping) else {}
    return {
        "required_frames": list(
            contract.get("required_frames") or ("base_link", "odom", "map")
        ),
        "missing_edges": list(contract.get("missing_edges") or ()),
        "stale_edges": list(contract.get("stale_edges") or ()),
        "source_ref": str(contract.get("source_ref") or ""),
        "max_age_ms": contract.get("max_age_ms"),
    }


def _require_transform_contract_from_sensor_context(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    raw = value.get("transform_contract")
    if not isinstance(raw, Mapping):
        raise ValueError("Ground robotics transform_contract is required.")
    return _transform_contract_from_sensor_context(value)


def _artifact_ref_summary(value: Any) -> list[str]:
    if isinstance(value, Mapping):
        return [str(item) for item in value.values() if str(item or "").strip()][:50]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item or "").strip()][:50]
    text = str(value or "").strip()
    return [text] if text else []


def _redacted_mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    allowed = {
        "map_id",
        "frame_id",
        "resolution",
        "origin",
        "age_ms",
        "unknown_policy",
        "artifact_ref",
    }
    return {key: value.get(key) for key in sorted(allowed) if key in value}


def _validate_sensor_contracts(sensor_context: Mapping[str, Any]) -> dict[str, Any]:
    diagnostics: list[dict[str, Any]] = []
    raw_payload_keys = sorted(
        str(key)
        for key in sensor_context
        if str(key)
        in {
            "raw_images",
            "images",
            "depth_frames",
            "point_cloud",
            "point_clouds",
            "imu_samples",
            "odometry_samples",
            "tf_samples",
            "payload",
            "data",
        }
    )
    if raw_payload_keys:
        diagnostics.append(
            _validation_error(
                "raw_sensor_payload_prohibited",
                details={"keys": raw_payload_keys},
            )
        )
    streams = sensor_context.get("streams")
    stream_count = len(streams) if isinstance(streams, (list, tuple)) else 0
    if stream_count <= 0:
        diagnostics.append(_validation_error("sensor_stream_missing"))
    time_contract = _time_contract_from_sensor_context(sensor_context)
    if not time_contract["clock_domains"]:
        diagnostics.append(_validation_error("sensor_timebase_missing"))
    if str(time_contract["sync_status"]).lower() in {"invalid", "failed", "stale"}:
        diagnostics.append(_validation_error("sensor_sync_tolerance_exceeded"))
    if time_contract["missing_timebase"]:
        diagnostics.append(_validation_error("sensor_timebase_missing"))
    if time_contract["unsynchronized_streams"]:
        diagnostics.append(_validation_error("sensor_sync_tolerance_exceeded"))
    calibration_status = str(
        sensor_context.get("calibration_status") or "unknown"
    ).strip().lower()
    if calibration_status in {"", "unknown", "missing", "invalid"}:
        diagnostics.append(_validation_error("camera_calibration_missing"))
    diagnostics.extend(_validate_ros2_readonly_context(sensor_context))
    return {
        "status": "blocked" if diagnostics else "ok",
        "stream_count": stream_count,
        "time_contract": time_contract,
        "calibration_status": calibration_status or "unknown",
        "diagnostics": diagnostics,
    }


def _validate_ros2_readonly_context(
    sensor_context: Mapping[str, Any],
) -> list[dict[str, Any]]:
    raw_contract = sensor_context.get("ros2_adapter_contract")
    if raw_contract is None:
        return []
    if not isinstance(raw_contract, Mapping):
        return [
            _validation_error(
                "ros2_adapter_contract_invalid",
                details={"reason": "contract must be a mapping"},
            )
        ]
    try:
        contract = Ros2ReadonlyAdapterContract.from_dict(raw_contract)
        contract.validate_contract()
    except Exception as exc:
        return [
            _validation_error(
                _ros2_validation_code(str(exc)),
                details={"message": str(exc)},
            )
        ]
    diagnostics: list[dict[str, Any]] = []
    for topic in _ros2_endpoint_rows(sensor_context.get("ros2_topics")):
        decision = contract.require_topic(
            topic=str(topic.get("name") or topic.get("topic") or ""),
            message_type=str(topic.get("message_type") or topic.get("type") or ""),
        )
        if not decision.allowed:
            diagnostics.append(
                _validation_error(decision.code, details=decision.metadata)
            )
    for service in _ros2_endpoint_rows(sensor_context.get("ros2_services")):
        decision = contract.require_service(
            service=str(service.get("name") or service.get("service") or ""),
            message_type=str(service.get("message_type") or service.get("type") or ""),
        )
        if not decision.allowed:
            diagnostics.append(
                _validation_error(decision.code, details=decision.metadata)
            )
    for action in _ros2_endpoint_rows(sensor_context.get("ros2_actions")):
        decision = contract.require_action(
            action=str(action.get("name") or action.get("action") or ""),
            message_type=str(action.get("message_type") or action.get("type") or ""),
        )
        if not decision.allowed:
            diagnostics.append(
                _validation_error(decision.code, details=decision.metadata)
            )
    for request in _ros2_endpoint_rows(sensor_context.get("nav2_requests")):
        decision = validate_nav2_readonly_request(contract, request)
        if not decision.allowed:
            diagnostics.append(
                _validation_error(decision.code, details=decision.metadata)
            )
    return diagnostics


def _ros2_endpoint_rows(value: object) -> tuple[Mapping[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise TypeError("Ground robotics ROS2 endpoint rows must be a sequence.")
    rows: list[Mapping[str, Any]] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            raise TypeError(
                f"Ground robotics ROS2 endpoint row {index} must be a mapping."
            )
        rows.append(item)
    return tuple(rows)


def _ros2_validation_code(message: str) -> str:
    if message.startswith("control_output_prohibited:"):
        return "control_output_prohibited"
    if "message_type_mismatch" in message:
        return "message_type_mismatch"
    return "ros2_adapter_contract_invalid"


def _validate_transform_contracts(transform_contract: Mapping[str, Any]) -> dict[str, Any]:
    required_frames = list(transform_contract.get("required_frames") or ())
    missing = list(transform_contract.get("missing_edges") or ())
    stale = list(transform_contract.get("stale_edges") or ())
    diagnostics: list[dict[str, Any]] = []
    if not required_frames:
        diagnostics.append(_validation_error("transform_required_frames_missing"))
    if missing:
        diagnostics.append(_validation_error("transform_chain_missing"))
    if stale:
        diagnostics.append(_validation_error("transform_stale"))
    return {
        "status": "blocked" if diagnostics else "ok",
        "required_frames": required_frames,
        "missing_edges": missing,
        "stale_edges": stale,
        "diagnostics": diagnostics,
    }


def _validation_error(
    code: str,
    *,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    diagnostic = {
        "code": code,
        "message": f"Ground robotics validation failed: {code}.",
        "severity": "error",
    }
    if details:
        diagnostic["details"] = dict(details)
    return diagnostic


def _diagnostics_from_validation(validation: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = validation.get("diagnostics")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _read_only_explanation_outcome(
    kind: str,
    *,
    status: str,
    builder: Any,
    payload: Mapping[str, Any],
) -> CVModeAgentOutcome:
    try:
        run_payload = _run_payload_required(payload.get("run"))
        result = builder(run_payload)
    except Exception as exc:
        return _invalid_outcome(
            kind,
            "agent.cv.ground_robotics.context_missing",
            f"Ground robotics explanation context is invalid: {exc}",
        )
    diagnostics = tuple(_diagnostics_from_validation(result))
    return CVModeAgentOutcome(
        status=(
            "blocked"
            if str(result.get("status") or "").strip().lower() == "blocked"
            else status
        ),
        payload=result,
        diagnostics=diagnostics,
    )


def _traversability_explanation(run_payload: Mapping[str, Any]) -> dict[str, Any]:
    outputs = _run_outputs(run_payload)
    traversability = _coerce_items(
        outputs.get("traversability")
        or outputs.get("traversability_cells")
        or run_payload.get("traversability")
    )
    if not traversability:
        return _missing_domain_output_payload(
            "agent.cv.ground_robotics.traversability_unavailable",
            "Ground robotics run does not contain traversability output.",
        )
    class_counts = _class_counts(
        traversability,
        keys=("traversability", "class", "classification", "state", "status", "label"),
    )
    unknown_count = int(
        _first_present(
            outputs,
            run_payload,
            keys=("unknown_cell_count", "unknown_count"),
            default=class_counts.get("unknown", 0),
        )
        or 0
    )
    return {
        "status": "ok",
        "traversability_summary": {
            "count": len(traversability),
            "class_counts": class_counts,
            "traversable_count": _sum_counts(
                class_counts,
                ("free", "traversable", "passable", "safe"),
            ),
            "blocked_count": _sum_counts(
                class_counts,
                ("blocked", "occupied", "obstacle", "untraversable", "unsafe"),
            ),
            "unknown_count": unknown_count,
            "unknown_policy": str(
                _first_present(
                    outputs,
                    run_payload,
                    keys=("unknown_policy",),
                    default="preserve_unknown",
                )
                or "preserve_unknown"
            ),
            "constraints": _redacted_constraints(
                outputs.get("traversability_constraints")
                or run_payload.get("traversability_constraints")
                or run_payload.get("constraints")
            ),
            "evidence_refs": _evidence_refs(traversability),
            "artifact_refs": _artifact_refs_for(
                run_payload,
                ("traversability", "elevation", "terrain", "grid_map"),
            ),
        },
        "diagnostic_codes": _diagnostic_codes(run_payload),
    }


def _localization_explanation(run_payload: Mapping[str, Any]) -> dict[str, Any]:
    outputs = _run_outputs(run_payload)
    localization = _mapping_payload(
        outputs.get("localization")
        or outputs.get("localization_summary")
        or run_payload.get("localization")
    )
    state = str(
        run_payload.get("localization_state")
        or localization.get("state")
        or localization.get("status")
        or localization.get("tracking_state")
        or ""
    ).strip()
    if not localization and not state:
        return _missing_domain_output_payload(
            "agent.cv.ground_robotics.localization_unavailable",
            "Ground robotics run does not contain localization output.",
        )
    pose_items = _coerce_items(
        localization.get("poses")
        or localization.get("pose_samples")
        or outputs.get("poses")
    )
    trajectory_items = _coerce_items(
        localization.get("trajectory")
        or localization.get("trajectories")
        or outputs.get("trajectory")
    )
    return {
        "status": "ok",
        "localization_summary": {
            "state": state or "unknown",
            "tracking_status": str(
                localization.get("tracking_status")
                or localization.get("tracking_state")
                or state
                or "unknown"
            ),
            "scale_status": str(localization.get("scale_status") or "unknown"),
            "pose_count": len(pose_items),
            "trajectory_count": len(trajectory_items),
            "loop_closure_count": _count_items(localization.get("loop_closures")),
            "relocalization_count": _count_items(
                localization.get("relocalization_events")
                or localization.get("relocalizations")
            ),
            "uncertainty_status": str(
                localization.get("uncertainty_status")
                or localization.get("covariance_status")
                or "unknown"
            ),
            "artifact_refs": _artifact_refs_for(
                run_payload,
                ("localization", "poses", "trajectory", "pose_graph", "slam"),
            ),
        },
        "diagnostic_codes": _diagnostic_codes(run_payload),
    }


def _map_explanation(run_payload: Mapping[str, Any]) -> dict[str, Any]:
    outputs = _run_outputs(run_payload)
    raw_summary = (
        run_payload.get("map_summary")
        or outputs.get("map_summary")
        or outputs.get("map")
        or outputs.get("maps")
    )
    map_summary = _map_summary(raw_summary)
    map_state = str(
        run_payload.get("map_state")
        or outputs.get("map_state")
        or map_summary.get("state")
        or ""
    ).strip()
    if not map_summary and not map_state:
        return _missing_domain_output_payload(
            "agent.cv.ground_robotics.map_unavailable",
            "Ground robotics run does not contain map output.",
        )
    unknown_policy = str(
        map_summary.get("unknown_policy")
        or run_payload.get("unknown_policy")
        or outputs.get("unknown_policy")
        or "preserve_unknown"
    )
    return {
        "status": "ok",
        "map_summary": {
            **map_summary,
            "state": map_state or str(map_summary.get("state") or "unknown"),
            "unknown_policy": unknown_policy,
            "artifact_refs": _artifact_refs_for(
                run_payload,
                ("map", "maps", "occupancy_grid", "grid_map", "costmap"),
            ),
        },
        "diagnostic_codes": _diagnostic_codes(run_payload),
    }


def _missing_domain_output_payload(code: str, message: str) -> dict[str, Any]:
    return {
        "status": "blocked",
        "diagnostics": [
            {
                "code": code,
                "message": message,
                "severity": "error",
            }
        ],
    }


def _run_outputs(run_payload: Mapping[str, Any]) -> dict[str, Any]:
    outputs = run_payload.get("outputs")
    return dict(outputs) if isinstance(outputs, Mapping) else {}


def _mapping_payload(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _coerce_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        values = value.values() if _looks_like_collection_mapping(value) else (value,)
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        values = ()
    return [dict(item) for item in values if isinstance(item, Mapping)][:200]


def _looks_like_collection_mapping(value: Mapping[str, Any]) -> bool:
    if not value:
        return False
    return all(isinstance(item, Mapping) for item in value.values())


def _class_counts(
    items: list[dict[str, Any]],
    *,
    keys: tuple[str, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        label = ""
        for key in keys:
            label = str(item.get(key) or "").strip().lower()
            if label:
                break
        label = label or "unknown"
        counts[label] = counts.get(label, 0) + 1
    return counts


def _sum_counts(counts: Mapping[str, int], keys: tuple[str, ...]) -> int:
    return sum(int(counts.get(key, 0) or 0) for key in keys)


def _first_present(
    *sources: Mapping[str, Any],
    keys: tuple[str, ...],
    default: Any = None,
) -> Any:
    for source in sources:
        for key in keys:
            if key in source:
                return source[key]
    return default


def _redacted_constraints(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    allowed = {
        "clearance_m",
        "footprint_ref",
        "max_slope_deg",
        "max_step_height_m",
        "min_width_m",
        "robot_geometry_ref",
        "roughness_limit",
        "source_ref",
    }
    return {key: value.get(key) for key in sorted(allowed) if key in value}


def _evidence_refs(items: list[dict[str, Any]]) -> list[str]:
    refs: list[str] = []
    for item in items:
        for key in ("evidence_ref", "source_artifact_ref", "artifact_ref"):
            ref = str(item.get(key) or "").strip()
            if ref and ref not in refs:
                refs.append(ref)
                break
        if len(refs) >= 50:
            break
    return refs


def _artifact_refs_for(
    run_payload: Mapping[str, Any],
    preferred_keys: tuple[str, ...],
) -> list[str]:
    artifacts = run_payload.get("artifact_refs", run_payload.get("artifacts", ()))
    if isinstance(artifacts, Mapping):
        refs: list[str] = []
        for key in preferred_keys:
            value = artifacts.get(key)
            if isinstance(value, Mapping):
                value = value.get("artifact_ref") or value.get("path")
            text = str(value or "").strip()
            if text:
                refs.append(text)
        if refs:
            return refs[:50]
    return _artifact_ref_summary(artifacts)


def _diagnostic_codes(run_payload: Mapping[str, Any]) -> list[str]:
    raw = run_payload.get("diagnostics")
    rows = raw if isinstance(raw, (list, tuple)) else ()
    codes: list[str] = []
    for item in rows:
        code = str(
            item.get("code") if isinstance(item, Mapping) else item
        ).strip()
        if code and code not in codes:
            codes.append(code)
    return codes[:50]


def _map_summary(value: Any) -> dict[str, Any]:
    if isinstance(value, (list, tuple)):
        mappings = [item for item in value if isinstance(item, Mapping)]
        if not mappings:
            return {}
        value = mappings[0]
    if not isinstance(value, Mapping):
        return {}
    allowed = {
        "age_ms",
        "artifact_ref",
        "cell_count",
        "frame_id",
        "free_cell_count",
        "height",
        "layer_count",
        "map_id",
        "occupied_cell_count",
        "origin",
        "resolution",
        "state",
        "unknown_cell_count",
        "unknown_policy",
        "width",
    }
    return {key: value.get(key) for key in sorted(allowed) if key in value}


def _validate_ground_robotics_run_payload(payload: Mapping[str, Any]) -> None:
    cv_mode = str(payload.get("cv_mode") or AppMode.GROUND_ROBOTICS.value).strip()
    if cv_mode != AppMode.GROUND_ROBOTICS.value:
        raise ValueError(
            f"Ground robotics run cv_mode must be {AppMode.GROUND_ROBOTICS.value!r}."
        )


def _run_summary(
    run_payload: Mapping[str, Any],
    *,
    package: GroundRoboticsMarkupRefPackage | None,
    review_payload: Mapping[str, Any],
    require_run: bool,
) -> dict[str, Any]:
    payload = dict(run_payload or {})
    if payload:
        _validate_ground_robotics_run_payload(payload)
    elif require_run:
        raise ValueError("Ground robotics run context is required.")

    outputs = payload.get("outputs") if isinstance(payload.get("outputs"), Mapping) else {}
    artifacts = payload.get("artifact_refs", payload.get("artifacts", ()))
    diagnostics = payload.get("diagnostics", ())
    return {
        "cv_mode": AppMode.GROUND_ROBOTICS.value,
        "run_id": str(payload.get("run_id") or payload.get("id") or ""),
        "status": str(payload.get("status") or "unknown"),
        "source_id": str(payload.get("source_id") or payload.get("source_ref") or ""),
        "artifact_count": _count_items(artifacts),
        "diagnostic_count": _count_items(diagnostics),
        "obstacle_count": _count_items(outputs.get("obstacles")),
        "track_count": _count_items(outputs.get("tracks")),
        "traversability_count": _count_items(outputs.get("traversability")),
        "localization_state": str(
            payload.get("localization_state")
            or outputs.get("localization_state")
            or "unknown"
        ),
        "map_state": str(
            payload.get("map_state") or outputs.get("map_state") or "unknown"
        ),
        "markup_candidate_count": len(tuple(package.refs)) if package is not None else 0,
        "review_state": str(review_payload.get("decision") or "not_reviewed"),
    }


def _count_items(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, Mapping):
        return len(value)
    if isinstance(value, (str, bytes)):
        return 1 if value else 0
    try:
        return len(tuple(value))
    except TypeError:
        return 1


def _stale_revision_diagnostic(
    command: CVModeAgentCommand,
    snapshot: dict[str, Any],
    *,
    required: bool,
) -> dict[str, Any] | None:
    expected = str(command.expected_context_revision or "").strip()
    actual = str(snapshot.get("context_revision") or "").strip()
    if required and not expected:
        return {
            "code": "agent.cv.context_stale",
            "message": (
                "Ground robotics draft action requires expected_context_revision."
            ),
            "severity": "error",
            "details": {"actual_context_revision": actual},
        }
    if expected and actual and expected != actual:
        return {
            "code": "agent.cv.context_stale",
            "message": "Ground robotics context revision is stale.",
            "severity": "error",
            "details": {
                "expected_context_revision": expected,
                "actual_context_revision": actual,
            },
        }
    return None


def _invalid_outcome(kind: str, code: str, message: str) -> CVModeAgentOutcome:
    return CVModeAgentOutcome(
        status="failed",
        payload={"kind": kind},
        diagnostics=({"code": code, "message": message, "severity": "error"},),
    )


def _workflow_not_ready_outcome(
    kind: str,
    workflow: dict[str, Any],
) -> CVModeAgentOutcome:
    reason = str(
        workflow.get("blocked_reason") or GROUND_ROBOTICS_WORKFLOW_BLOCKED_REASON
    )
    return CVModeAgentOutcome(
        status="blocked",
        payload={
            "kind": kind,
            "workflow": dict(workflow),
            "blocked_reason": reason,
        },
        diagnostics=(
            {
                "code": "agent.cv.ground_robotics.workflow_not_ready",
                "message": (
                    "Ground Robotics CV mode is deferred; "
                    f"{kind} is blocked while {reason}."
                ),
                "severity": "error",
                "details": {
                    "cv_mode": AppMode.GROUND_ROBOTICS.value,
                    "blocked_reason": reason,
                    "maturity": str(workflow.get("maturity") or ""),
                    "workflow_ready": bool(workflow.get("workflow_ready")),
                },
            },
        ),
    )


def _revision(snapshot: dict[str, Any]) -> str:
    payload = {
        key: value for key, value in snapshot.items() if key != "context_revision"
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
