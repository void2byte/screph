from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from typing import Any, Mapping

from ..app_mode import AppMode
from ..agent_contracts import (
    CVModeAgentCommand,
    CVModeAgentOutcome,
    CVModeAgentSnapshotRequest,
)
from ..markup_types import UAV_MARKUP_CATALOG
from ..pipeline.models import serialize_pipeline_spec
from .domain.exports import UavExportManifest
from .domain.markup import UavMarkupRefPackage, map_uav_run_to_markup_refs
from .domain.plans import UavCvPlan
from .domain.promotion import promote_uav_markup_ref_to_canonical_markup
from .domain.review import UavReviewDecision
from .domain.runs import UavCvRun
from .domain.sources import UavInputBundle
from .domain.task_card import UavTaskCard
from .planning.preset_selection import (
    UAV_PRESET_SELECTION_SCHEMA,
    UavPresetSelectionError,
    recommend_uav_preset,
)
from .planning.presets import (
    UavPresetBuildError,
    build_uav_preset,
    get_uav_preset,
    list_uav_presets,
)
from .planning.validator import validate_uav_plan
from .sources.preflight import preflight_uav_inputs
from .steps.groups import UAV_GEO_REQUIRED_STEP_TYPES
from .workflow_status import UAV_WORKFLOW_BLOCKED_REASON, uav_workflow_status


UAV_AGENT_CONTEXT_SCHEMA = "cv-mode-agent-context.v1"

_READ_ONLY_ACTIONS = (
    "cv.uav.explain_context",
    "cv.uav.validate_source_bundle",
    "cv.uav.validate_geospatial_contract",
    "cv.uav.preflight_inputs",
    "cv.uav.explain_detection_or_track",
    "cv.uav.explain_change_result",
    "cv.uav.explain_markup_links",
    "cv.uav.summarize_run",
    "cv.uav.list_presets",
    "cv.uav.recommend_preset",
)
_MUTATING_ACTIONS = (
    "cv.uav.create_plan_draft",
    "cv.uav.create_preset_plan_draft",
    "cv.uav.patch_plan_draft",
    "cv.uav.create_review_draft",
    "cv.uav.prepare_markup_promotion_patch",
    "cv.uav.prepare_export_draft",
)
_FOUNDATION_MUTATING_ACTIONS = (
    "cv.uav.create_plan_draft",
    "cv.uav.create_preset_plan_draft",
    "cv.uav.patch_plan_draft",
    "cv.uav.create_review_draft",
    "cv.uav.prepare_markup_promotion_patch",
)
_WORKFLOW_READY_REQUIRED_ACTIONS = tuple(
    kind for kind in _MUTATING_ACTIONS if kind not in _FOUNDATION_MUTATING_ACTIONS
)
_SUPPORTED_ACTIONS = (*_READ_ONLY_ACTIONS, *_MUTATING_ACTIONS)
_FORBIDDEN_ACTIONS = (
    "cv.uav.flight_control",
    "cv.uav.upload_mission",
    "cv.uav.arm",
    "cv.uav.takeoff",
    "cv.uav.land",
    "cv.uav.goto",
    "cv.uav.accept_review",
)


@dataclass(frozen=True)
class UavCvAgentProvider:
    cv_mode: str = AppMode.UAV.value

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
                    "code": "agent.cv.uav.revert_not_supported",
                    "message": "UAV CV read-only agent actions do not mutate state.",
                    "severity": "error",
                },
            ),
        )

    def command_snapshot(self, command: CVModeAgentCommand) -> dict[str, Any]:
        """Owner snapshot used both to freeze approval and to reject stale apply."""
        payload = dict(command.payload or {})
        return self.build_snapshot(
            plan=payload.get('plan'), run=payload.get('run'),
            review=_review_payload_for_revision(payload, include_draft=(
                command.kind == 'cv.uav.prepare_markup_promotion_patch')),
            export=payload.get('export'))

    def _dispatch_command(
        self,
        command: CVModeAgentCommand,
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        if not isinstance(command, CVModeAgentCommand):
            raise TypeError("UAV CV agent provider requires a command.")
        payload = dict(command.payload or {})
        plan = payload.get("plan")
        run = payload.get("run")
        kind = str(command.kind or "").strip()
        if kind not in _SUPPORTED_ACTIONS:
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": kind},
                diagnostics=(
                    {
                        "code": "agent.cv.mode_action_not_supported",
                        "message": f"UAV CV agent action is not supported: {kind}",
                        "severity": "error",
                    },
                ),
            )
        if kind in _MUTATING_ACTIONS:
            if kind in _WORKFLOW_READY_REQUIRED_ACTIONS:
                workflow = uav_workflow_status()
                if not bool(workflow.get("workflow_ready")):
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
            if kind in {"cv.uav.create_plan_draft", "cv.uav.patch_plan_draft"}:
                return self._build_plan_draft_outcome(kind, payload, status=status)
            if kind == "cv.uav.create_preset_plan_draft":
                return self._build_preset_plan_draft_outcome(
                    payload,
                    status=status,
                )
            if kind == "cv.uav.create_review_draft":
                return self._build_review_draft_outcome(payload, status=status)
            if kind == "cv.uav.prepare_markup_promotion_patch":
                return self._build_markup_promotion_patch_outcome(
                    payload,
                    status=status,
                )
            if kind == "cv.uav.prepare_export_draft":
                return self._build_export_draft_outcome(payload, status=status)

        if kind == "cv.uav.explain_context":
            result = {
                "snapshot": self.build_snapshot(
                    CVModeAgentSnapshotRequest(
                        plan=plan,
                        run=run,
                        selection=dict(payload.get("selection", {}) or {}),
                    ),
                    review=payload.get("review"),
                    export=payload.get("export"),
                )
            }
        elif kind == "cv.uav.validate_source_bundle":
            result = self.validate_source_bundle(plan)
        elif kind == "cv.uav.validate_geospatial_contract":
            result = self.validate_geospatial_contract(plan)
        elif kind == "cv.uav.preflight_inputs":
            result = self.preflight_inputs(payload)
        elif kind == "cv.uav.summarize_run":
            result = {
                "run_summary": self.summarize_run(
                    run,
                    review=payload.get("review"),
                    export=payload.get("export"),
                )
            }
        elif kind == "cv.uav.explain_detection_or_track":
            result = _detection_or_track_explanation(self.summarize_run(run), run)
        elif kind == "cv.uav.explain_change_result":
            result = _change_result_explanation(self.summarize_run(run), run)
        elif kind == "cv.uav.explain_markup_links":
            result = _markup_links_explanation(self.summarize_run(run), run)
        elif kind == "cv.uav.list_presets":
            result = {
                "presets": [item.to_dict() for item in list_uav_presets()]
            }
        elif kind == "cv.uav.recommend_preset":
            return self._build_preset_recommendation_outcome(
                payload,
                status=status,
            )
        else:
            result = {}

        diagnostics = tuple(_diagnostics_from_payload(result))
        resolved_status = "blocked" if _payload_status(result) == "blocked" else status
        return CVModeAgentOutcome(
            status=resolved_status,
            payload=result,
            diagnostics=diagnostics,
        )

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
        if not isinstance(plan_payload, dict):
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.plan_invalid",
                "UAV plan draft payload must contain a plan object.",
            )
        try:
            draft = UavCvPlan.from_dict(dict(plan_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.plan_invalid",
                f"UAV plan draft is invalid: {exc}",
            )
        validation = self.validate_plan(draft)
        validation_diagnostics = tuple(
            dict(item)
            for item in validation.get("diagnostics", []) or []
            if isinstance(item, dict)
        )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": kind,
                "draft_plan": draft.to_dict(),
                "validation": validation,
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
                    review=_review_payload_for_revision(payload),
                    export=payload.get("export"),
                )["context_revision"],
            },
            diagnostics=validation_diagnostics,
        )

    def _build_preset_plan_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        kind = "cv.uav.create_preset_plan_draft"
        task_card_payload = _task_card_payload(payload)
        if task_card_payload is None:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.task_card_invalid",
                "UAV preset draft requires a task_card object.",
            )
        try:
            task_card = UavTaskCard.from_dict(dict(task_card_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.task_card_invalid",
                f"UAV task card is invalid: {exc}",
            )
        options_value = payload.get("preset_options") or {}
        if not isinstance(options_value, Mapping):
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.preset_options_invalid",
                "UAV preset_options must be an object.",
            )
        options = dict(options_value)
        preset_id = str(
            payload.get("preset_id") or options.get("preset_id") or ""
        ).strip()
        if preset_id:
            selection = {
                "schema_version": UAV_PRESET_SELECTION_SCHEMA,
                "state": "explicit",
                "selected_preset_id": preset_id,
                "confidence": "explicit",
                "query_hash": "",
                "query_source": "explicit_preset_id",
                "matched_terms": [],
                "candidates": [],
            }
        else:
            query, query_source = _preset_selection_query(payload)
            try:
                recommendation = recommend_uav_preset(
                    task_card,
                    query=query,
                    query_source=query_source,
                )
            except UavPresetSelectionError as exc:
                return CVModeAgentOutcome(
                    status="blocked",
                    payload={
                        "kind": kind,
                        "preset_selection": dict(exc.selection),
                    },
                    diagnostics=(
                        {
                            "code": f"agent.cv.uav.{exc.code}",
                            "message": str(exc),
                            "severity": "error",
                            "safe_action": (
                                "Choose a suggested safe UAV preset and preview "
                                "the draft again."
                            ),
                        },
                    ),
                )
            selection = recommendation.to_dict()
            preset_id = recommendation.selected_preset_id
        try:
            definition = get_uav_preset(preset_id)
            draft = build_uav_preset(
                task_card,
                preset_id=preset_id,
                options=options,
            )
            task_snapshot = task_card.to_dict()
            draft = replace(
                draft,
                metadata={
                    **dict(draft.metadata or {}),
                    "task_card": task_snapshot,
                    "task_card_hash": _stable_payload_hash(task_snapshot),
                    "preset_selection": selection,
                },
            )
        except UavPresetBuildError as exc:
            return _invalid_draft_outcome(
                kind,
                f"agent.cv.uav.{exc.code}",
                str(exc),
            )
        base_outcome = self._build_plan_draft_outcome(
            kind,
            {
                "draft_plan": draft.to_dict(),
                "plan": payload.get("plan"),
                "run": payload.get("run"),
                "review": payload.get("review"),
                "export": payload.get("export"),
            },
            status=status,
        )
        if base_outcome.status == "failed":
            return base_outcome
        return CVModeAgentOutcome(
            status=base_outcome.status,
            payload={
                **base_outcome.payload,
                "task_card": task_card.to_dict(),
                "preset": definition.to_dict(),
                "preset_selection": selection,
                "pipeline_specs": [
                    {
                        "action_id": action.action_id,
                        "pipeline_spec": serialize_pipeline_spec(
                            draft.to_pipeline_spec(action)
                        ),
                    }
                    for action in draft.actions
                ],
            },
            diagnostics=base_outcome.diagnostics,
        )

    def _build_preset_recommendation_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        kind = "cv.uav.recommend_preset"
        task_card_payload = _task_card_payload(payload)
        if task_card_payload is None:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.task_card_invalid",
                "UAV preset recommendation requires a task_card object.",
            )
        try:
            task_card = UavTaskCard.from_dict(dict(task_card_payload))
            query, query_source = _preset_selection_query(payload)
            selection = recommend_uav_preset(
                task_card,
                query=query,
                query_source=query_source,
            )
        except UavPresetSelectionError as exc:
            return CVModeAgentOutcome(
                status="blocked",
                payload={
                    "kind": kind,
                    "preset_selection": dict(exc.selection),
                },
                diagnostics=(
                    {
                        "code": f"agent.cv.uav.{exc.code}",
                        "message": str(exc),
                        "severity": "error",
                    },
                ),
            )
        except Exception as exc:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.uav.task_card_invalid",
                f"UAV preset recommendation input is invalid: {exc}",
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": kind,
                "preset_selection": selection.to_dict(),
            },
            diagnostics=(),
        )

    def _build_review_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        review_payload = (
            payload.get("review_draft")
            or payload.get("draft_review")
            or payload.get("review")
            or payload.get("decision")
        )
        if not isinstance(review_payload, dict):
            return _invalid_draft_outcome(
                "cv.uav.create_review_draft",
                "agent.cv.uav.review_invalid",
                "UAV candidate decision payload must contain a candidate decision object.",
            )
        try:
            draft = UavReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.uav.create_review_draft",
                "agent.cv.uav.review_invalid",
                f"UAV candidate decision is invalid: {exc}",
            )
        run = _coerce_run(payload.get("run"))
        diagnostic = _review_draft_diagnostic(draft, run)
        if diagnostic is not None:
            return CVModeAgentOutcome(
                status="failed",
                payload={
                    "kind": "cv.uav.create_review_draft",
                    "review_draft": draft.to_dict(),
                },
                diagnostics=(diagnostic,),
            )
        draft = _review_draft_with_candidate_type_refs(draft, run)
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.uav.create_review_draft",
                "review_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
                    review=_review_payload_for_revision(payload),
                    export=payload.get("export"),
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
        review_payload = (
            payload.get("review_decision")
            or payload.get("review_draft")
            or payload.get("review")
            or payload.get("decision")
        )
        if not isinstance(review_payload, dict):
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.markup_promotion_invalid",
                "UAV candidate-to-markup patch requires a candidate decision object.",
            )
        try:
            decision = UavReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.markup_promotion_invalid",
                f"UAV candidate-to-markup decision is invalid: {exc}",
            )
        run = _coerce_run(payload.get("run"))
        if run is None:
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.context_missing",
                "UAV candidate-to-markup patch requires current run context.",
            )
        candidate_id = str(
            payload.get("markup_candidate_id")
            or decision.markup_candidate_id
            or ""
        ).strip()
        if candidate_id and candidate_id != decision.markup_candidate_id:
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.markup_promotion_invalid",
                "UAV candidate-to-markup candidate id does not match candidate decision.",
            )
        ref = _markup_ref_for_candidate(run, decision.markup_candidate_id)
        if ref is None:
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.markup_candidate_missing",
                "UAV candidate-to-markup patch references an unknown markup_candidate_id.",
            )
        try:
            promotion = promote_uav_markup_ref_to_canonical_markup(
                ref,
                decision,
                target_ref=str(
                    payload.get("target_ref")
                    or payload.get("element_id")
                    or payload.get("feature_id")
                    or ""
                ),
                name=str(payload.get("name") or ""),
                operation=str(payload.get("operation") or "create"),
                expected_target_revision=str(
                    payload.get("expected_target_revision") or ""
                ),
            )
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.uav.prepare_markup_promotion_patch",
                "agent.cv.uav.markup_promotion_invalid",
                f"UAV candidate-to-markup patch is invalid: {exc}",
            )
        patch = promotion.to_project_patch()
        _attach_run_markup_refs_ref_to_promotion_patch(patch, run)
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.uav.prepare_markup_promotion_patch",
                "promotion_patch": patch,
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
                    review=_review_payload_for_revision(payload, include_draft=True),
                    export=payload.get("export"),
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
        if not isinstance(export_payload, dict):
            return _invalid_draft_outcome(
                "cv.uav.prepare_export_draft",
                "agent.cv.uav.export_invalid",
                "UAV evidence manifest payload must contain an evidence manifest object.",
            )
        try:
            draft = UavExportManifest.from_dict(dict(export_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.uav.prepare_export_draft",
                "agent.cv.uav.export_invalid",
                f"UAV evidence manifest is invalid: {exc}",
            )
        diagnostic = _export_draft_diagnostic(draft, _coerce_run(payload.get("run")))
        if diagnostic is not None:
            return CVModeAgentOutcome(
                status="blocked" if diagnostic["code"].endswith("review_required") else "failed",
                payload={
                    "kind": "cv.uav.prepare_export_draft",
                    "export_draft": draft.to_dict(),
                },
                diagnostics=(diagnostic,),
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.uav.prepare_export_draft",
                "export_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
                    review=_review_payload_for_revision(payload),
                    export=payload.get("export"),
                )["context_revision"],
            },
            diagnostics=(),
        )

    def build_snapshot(
        self,
        request: CVModeAgentSnapshotRequest | None = None,
        *,
        plan: UavCvPlan | None = None,
        run: UavCvRun | None = None,
        review: Any = None,
        export: Any = None,
    ) -> dict[str, Any]:
        if request is not None:
            plan = request.plan if plan is None else plan
            run = request.run if run is None else run
        run = _coerce_run(run)
        validation = self.validate_plan(plan)
        diagnostics = validation["diagnostics"] if plan is not None else []
        run_summary = (
            self.summarize_run(run, review=review, export=export)
            if run is not None
            else _empty_run_summary()
        )
        source_status = self.validate_source_bundle(plan)
        geo_status = self.validate_geospatial_contract(plan)
        terminal_export_types = _terminal_export_types(plan, run)
        review_context = _review_context_summary(review)
        export_context = _export_context_summary(export)
        snapshot = {
            "schema_version": UAV_AGENT_CONTEXT_SCHEMA,
            "cv_mode": self.cv_mode,
            "context_revision": "",
            "pipeline": {
                "schema_version": getattr(plan, "schema_version", ""),
                "step_types": _step_types(plan),
                "validation_codes": [item["code"] for item in diagnostics],
            },
            "runtime": {
                "state": str(getattr(run, "status", "idle") or "idle"),
                "diagnostic_codes": [
                    diagnostic.code for diagnostic in getattr(run, "diagnostics", ()) or ()
                ],
                "trace_ref": None,
            },
            "artifacts": run_summary["artifacts"],
            "capabilities": [item["kind"] for item in self.action_catalog],
            "forbidden_capabilities": list(self.forbidden_actions),
            "warnings": _snapshot_warnings(plan, run),
            "markup_type_catalog": UAV_MARKUP_CATALOG.to_dict(),
            "uav": {
                "mission_id": str(getattr(plan, "mission_id", "") or ""),
                "action_count": len(getattr(plan, "actions", ()) or ()),
                "action_types": _action_types(plan),
                "source_refs": _source_refs(plan),
                "source_bundle": source_status["source_bundle"],
                "geospatial_contract": geo_status["geospatial_contract"],
                "detection_summary": run_summary["detection_summary"],
                "detection_count": run_summary["detection_summary"]["count"],
                "track_summary": run_summary["track_summary"],
                "track_count": run_summary["track_summary"]["count"],
                "geo_summary": run_summary["geo_summary"],
                "geo_observation_count": run_summary["geo_summary"]["count"],
                "quality_summary": run_summary["quality_summary"],
                "quality_count": run_summary["quality_summary"]["count"],
                "quality_codes": run_summary["quality_codes"],
                "evidence_refs": run_summary["evidence_refs"],
                "artifact_refs": run_summary["evidence_refs"],
                "markup": run_summary["markup"],
                "review_state": _review_state(run_summary, review_context),
                "export_state": _export_state(run_summary, terminal_export_types, export_context),
                "review_context": review_context,
                "export_context": export_context,
                "terminal_export_types": terminal_export_types,
                "diagnostic_codes": [item["code"] for item in diagnostics],
            },
        }
        snapshot["context_revision"] = _revision(snapshot)
        return snapshot

    def validate_plan(self, plan: UavCvPlan | None) -> dict[str, Any]:
        if plan is None:
            return {
                "status": "blocked",
                "diagnostics": [
                    {
                        "code": "agent.cv.uav.context_missing",
                        "message": "UAV plan context is missing.",
                        "severity": "error",
                    }
                ],
            }
        diagnostics = validate_uav_plan(plan, raise_on_error=False)
        return {
            "status": (
                "ok"
                if not any(item.severity == "error" for item in diagnostics)
                else "invalid"
            ),
            "diagnostics": [item.to_dict() for item in diagnostics],
        }

    def validate_source_bundle(self, plan: UavCvPlan | None) -> dict[str, Any]:
        if plan is None:
            return _missing_context_payload("UAV plan context is missing.")
        bundle = plan.source_bundle
        missing: list[str] = []
        if not bundle.source_id:
            missing.append("source_id")
        if not bundle.source_kind:
            missing.append("source_kind")
        status = "ok" if not missing else "blocked"
        diagnostics = [
            {
                "code": "agent.cv.uav.source_bundle_invalid",
                "message": "UAV source bundle is missing required fields: " + ", ".join(missing) + ".",
                "severity": "error",
                "details": {"missing_fields": missing},
            }
        ] if missing else []
        return {
            "status": status,
            "source_bundle": {
                "source_id": bundle.source_id,
                "source_kind": bundle.source_kind,
                "media_count": len(bundle.media_refs),
                "frame_index_ref": bundle.frame_index_ref,
                "telemetry_ref": bundle.telemetry_ref,
                "calibration_ref": bundle.calibration_ref,
                "geo_transform_ref": bundle.geo_transform_ref,
                "has_frame_time_contract": bundle.has_frame_time_contract(),
            },
            "diagnostics": diagnostics,
        }

    def validate_geospatial_contract(self, plan: UavCvPlan | None) -> dict[str, Any]:
        if plan is None:
            return _missing_context_payload("UAV plan context is missing.")
        bundle = plan.source_bundle
        diagnostics: list[dict[str, Any]] = []
        if not bundle.has_telemetry_contract():
            diagnostics.append(
                {
                    "code": "agent.cv.uav.telemetry_sync_invalid",
                    "message": "UAV geospatial contract is missing telemetry.",
                    "severity": "error",
                }
            )
        if not bundle.has_calibration_contract():
            diagnostics.append(
                {
                    "code": "agent.cv.uav.geospatial_contract_invalid",
                    "message": "UAV geospatial contract is missing camera calibration.",
                    "severity": "error",
                }
            )
        if not bundle.has_geo_transform_contract():
            diagnostics.append(
                {
                    "code": "agent.cv.uav.geospatial_contract_invalid",
                    "message": "UAV geospatial contract is missing geo transform.",
                    "severity": "error",
                }
            )
        return {
            "status": "ok" if not diagnostics else "blocked",
            "geospatial_contract": {
                "telemetry_ref": bundle.telemetry_ref,
                "calibration_ref": bundle.calibration_ref,
                "geo_transform_ref": bundle.geo_transform_ref,
                "telemetry_valid": bundle.has_telemetry_contract(),
                "calibration_valid": bundle.has_calibration_contract(),
                "geo_transform_valid": bundle.has_geo_transform_contract(),
            },
            "diagnostics": diagnostics,
        }

    def preflight_inputs(self, payload: dict[str, Any]) -> dict[str, Any]:
        plan_payload = payload.get("plan")
        inputs = payload.get("inputs") or payload.get("input_bundle")
        if not isinstance(inputs, UavInputBundle):
            return {
                "status": "blocked",
                "preflight_report": {
                    "status": "blocked",
                    "diagnostics": [
                        {
                            "code": "uav_inputs_missing",
                            "message": "UAV preflight requires an explicit UavInputBundle.",
                            "severity": "error",
                        }
                    ],
                    "source_bundle": {"available": False},
                    "inputs": {"available": False, "frame_count": 0, "source_refs": []},
                    "telemetry": {"available": False, "sample_count": 0},
                    "calibration": {"available": False},
                },
                "diagnostics": [
                    {
                        "code": "uav_inputs_missing",
                        "message": "UAV preflight requires an explicit UavInputBundle.",
                        "severity": "error",
                    }
                ],
            }
        try:
            plan = (
                plan_payload
                if isinstance(plan_payload, UavCvPlan)
                else UavCvPlan.from_dict(dict(plan_payload))
                if isinstance(plan_payload, dict)
                else None
            )
            report = preflight_uav_inputs(
                inputs,
                source_bundle=getattr(plan, "source_bundle", None),
                plan=plan,
                telemetry=payload.get("telemetry"),
                calibration=payload.get("calibration"),
                require_geo_transform=_plan_requires_geo_transform(plan),
                max_telemetry_time_gap_ms=payload.get("max_telemetry_time_gap_ms"),
            )
        except Exception as exc:
            return {
                "status": "failed",
                "preflight_report": {"status": "failed"},
                "diagnostics": [
                    {
                        "code": "agent.cv.uav.preflight_invalid",
                        "message": f"UAV preflight request is invalid: {exc}",
                        "severity": "error",
                    }
                ],
            }
        return {
            "status": "ok" if report.status == "ok" else "blocked",
            "preflight_report": report.to_dict(),
            "diagnostics": [item.to_dict() for item in report.diagnostics],
        }

    def summarize_run(
        self,
        run: UavCvRun | None,
        *,
        review: Any = None,
        export: Any = None,
    ) -> dict[str, Any]:
        run = _coerce_run(run)
        if run is None:
            return _empty_run_summary()
        review_context = _review_context_summary(review)
        export_context = _export_context_summary(export)
        detections: list[dict[str, Any]] = []
        segments: list[dict[str, Any]] = []
        tracks: list[dict[str, Any]] = []
        geo_observations: list[dict[str, Any]] = []
        change_results: list[dict[str, Any]] = []
        quality: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        for action_id, output in dict(run.outputs or {}).items():
            uav = dict(dict(output or {}).get("data", {}) or {}).get("uav")
            if isinstance(uav, dict):
                detections.extend(
                    dict(item) for item in uav.get("detections", []) if isinstance(item, dict)
                )
                segments.extend(
                    dict(item) for item in uav.get("segments", []) if isinstance(item, dict)
                )
                tracks.extend(
                    dict(item) for item in uav.get("tracks", []) if isinstance(item, dict)
                )
                geo_observations.extend(
                    dict(item)
                    for item in uav.get("geo_observations", [])
                    if isinstance(item, dict)
                )
                change_results.extend(
                    dict(item)
                    for item in uav.get("change_results", [])
                    if isinstance(item, dict)
                )
                quality.extend(
                    dict(item) for item in uav.get("quality", []) if isinstance(item, dict)
                )
                for key, artifact in dict(uav.get("artifacts", {}) or {}).items():
                    if isinstance(artifact, dict):
                        artifacts.append(
                            {"action_id": action_id, "artifact_key": key, **_artifact_ref(artifact)}
                        )
            for key, artifact in dict(dict(output or {}).get("artifacts", {}) or {}).items():
                if isinstance(artifact, dict):
                    artifacts.append(
                        {"action_id": action_id, "artifact_key": key, **_artifact_ref(artifact)}
                    )
        summary = {
            "status": str(run.status or ""),
            "detection_summary": {
                "count": len(detections),
                "classes": sorted({str(item.get("class_label") or "") for item in detections if item.get("class_label")}),
                "detection_ids": [
                    str(item.get("detection_id") or "")
                    for item in detections
                    if item.get("detection_id")
                ],
            },
            "segment_summary": {"count": len(segments)},
            "track_summary": {"count": len(tracks)},
            "geo_summary": {"count": len(geo_observations)},
            "change_summary": {
                "count": len(change_results),
                "changed": sum(1 for item in change_results if bool(item.get("changed"))),
                "frame_ids": [
                    str(item.get("frame_id") or "")
                    for item in change_results
                    if item.get("frame_id")
                ],
            },
            "quality_summary": {
                "count": len(quality),
                "failed": sum(1 for item in quality if item.get("passed") is False),
            },
            "quality_codes": _quality_codes(quality),
            "diagnostic_codes": [item.code for item in run.diagnostics],
            "artifacts": artifacts,
            "evidence_refs": dict(run.artifact_refs or {}),
        }
        terminal_export_types = _terminal_export_types(None, run)
        markup = _markup_package_for_run(run).to_dict()
        summary["review_context"] = review_context
        summary["export_context"] = export_context
        summary["review_state"] = _review_state(summary, review_context)
        summary["export_state"] = _export_state(summary, terminal_export_types, export_context)
        summary["markup"] = {
            "type_catalog_id": markup["type_catalog_id"],
            "type_namespace": markup["type_namespace"],
            "markup_refs_ref": dict(run.artifact_refs or {}).get("markup_refs", ""),
            "candidate_count": markup["summary"]["candidate_count"],
            "by_evidence_kind": dict(markup["summary"]["by_evidence_kind"]),
            "candidates": _redacted_markup_candidates(markup),
            "candidates_truncated": len(list(markup.get("refs") or [])) > 50,
        }
        return summary


def _empty_run_summary() -> dict[str, Any]:
    return {
        "status": "idle",
        "detection_summary": {"count": 0, "classes": [], "detection_ids": []},
        "segment_summary": {"count": 0},
        "track_summary": {"count": 0},
        "geo_summary": {"count": 0},
        "change_summary": {"count": 0, "changed": 0, "frame_ids": []},
        "quality_summary": {"count": 0, "failed": 0},
        "quality_codes": [],
        "diagnostic_codes": [],
        "artifacts": [],
        "evidence_refs": {},
        "markup": {
            "type_catalog_id": UAV_MARKUP_CATALOG.catalog_id,
            "type_namespace": UAV_MARKUP_CATALOG.type_namespace,
            "markup_refs_ref": "",
            "candidate_count": 0,
            "by_evidence_kind": {},
            "candidates": [],
            "candidates_truncated": False,
        },
        "review_context": {"available": False},
        "export_context": {"available": False},
        "review_state": "not_available",
        "export_state": "not_configured",
    }


def _markup_package_for_run(run: UavCvRun) -> UavMarkupRefPackage:
    packages: list[UavMarkupRefPackage] = []
    seen_candidates: set[str] = set()
    for output in dict(run.outputs or {}).values():
        output_map = dict(output or {})
        for payload in _markup_ref_payload_candidates(output_map):
            package = UavMarkupRefPackage.from_dict(dict(payload))
            if package.run_id != run.run_id:
                raise ValueError(
                    "UAV agent markup_refs run_id does not match current run."
                )
            if package.plan_id != run.plan_id:
                raise ValueError(
                    "UAV agent markup_refs plan_id does not match current run."
                )
            for ref in package.refs:
                candidate_id = ref.markup_candidate_id
                if candidate_id in seen_candidates:
                    raise ValueError(
                        "UAV agent markup_refs contain duplicate "
                        f"markup_candidate_id: {candidate_id}"
                    )
                seen_candidates.add(candidate_id)
            packages.append(package)
    if not packages:
        return map_uav_run_to_markup_refs(
            run,
            artifact_refs=dict(run.artifact_refs or {}),
        )
    if len(packages) == 1:
        return packages[0]
    return UavMarkupRefPackage(
        run_id=run.run_id,
        plan_id=run.plan_id,
        refs=tuple(ref for package in packages for ref in package.refs),
    )


def _markup_ref_payload_candidates(output: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    artifacts = dict(output.get("artifacts", {}) or {})
    data = dict(output.get("data", {}) or {})
    uav = dict(data.get("uav", {}) or {})
    for value in (
        artifacts.get("markup_refs"),
        data.get("markup_refs"),
        uav.get("markup_refs"),
    ):
        if isinstance(value, dict):
            candidates.append(value)
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        key = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _redacted_markup_candidates(markup: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in list(markup.get("refs") or [])[:50]:
        if not isinstance(item, dict):
            continue
        row = {
            "markup_candidate_id": str(item.get("markup_candidate_id") or ""),
            "type_id": str(item.get("type_id") or ""),
            "type_catalog_id": str(item.get("type_catalog_id") or ""),
            "evidence_kind": str(item.get("evidence_kind") or ""),
            "evidence_id": str(item.get("evidence_id") or ""),
            "action_id": str(item.get("action_id") or ""),
            "frame_id": str(item.get("frame_id") or ""),
            "source_artifact_key": str(item.get("source_artifact_key") or ""),
            "source_artifact_ref": str(item.get("source_artifact_ref") or ""),
            "element_id": str(item.get("element_id") or ""),
            "region_id": str(item.get("region_id") or ""),
            "feature_id": str(item.get("feature_id") or ""),
        }
        rows.append({key: value for key, value in row.items() if value})
    return rows


def _missing_context_payload(message: str) -> dict[str, Any]:
    return {
        "status": "blocked",
        "source_bundle": {},
        "geospatial_contract": {},
        "diagnostics": [
            {
                "code": "agent.cv.uav.context_missing",
                "message": message,
                "severity": "error",
            }
        ],
    }


def _coerce_run(run: UavCvRun | dict[str, Any] | None) -> UavCvRun | None:
    if run is None:
        return None
    if isinstance(run, UavCvRun):
        return run
    if isinstance(run, dict):
        return UavCvRun.from_dict(dict(run))
    raise TypeError("UAV agent run context must be a UavCvRun or mapping.")


def _detection_or_track_explanation(
    summary: dict[str, Any],
    run: UavCvRun | None,
) -> dict[str, Any]:
    if run is None:
        return _missing_run_payload("UAV run context is missing.")
    return {
        "status": "ok",
        "detection_summary": dict(summary.get("detection_summary", {}) or {}),
        "track_summary": dict(summary.get("track_summary", {}) or {}),
        "diagnostic_codes": list(summary.get("diagnostic_codes", []) or []),
    }


def _change_result_explanation(
    summary: dict[str, Any],
    run: UavCvRun | None,
) -> dict[str, Any]:
    if run is None:
        return _missing_run_payload("UAV run context is missing.")
    return {
        "status": "ok",
        "change_summary": dict(summary.get("change_summary", {}) or {}),
        "geo_summary": dict(summary.get("geo_summary", {}) or {}),
        "quality_summary": dict(summary.get("quality_summary", {}) or {}),
        "diagnostic_codes": list(summary.get("diagnostic_codes", []) or []),
    }


def _markup_links_explanation(
    summary: dict[str, Any],
    run: UavCvRun | None,
) -> dict[str, Any]:
    if run is None:
        return _missing_run_payload("UAV run context is missing.")
    markup = dict(summary.get("markup", {}) or {})
    candidates = [
        dict(item)
        for item in list(markup.get("candidates") or [])
        if isinstance(item, dict)
    ]
    return {
        "status": "ok",
        "type_catalog_id": str(markup.get("type_catalog_id") or ""),
        "type_namespace": str(markup.get("type_namespace") or ""),
        "markup_refs_ref": str(markup.get("markup_refs_ref") or ""),
        "candidate_count": int(markup.get("candidate_count") or 0),
        "by_evidence_kind": dict(markup.get("by_evidence_kind", {}) or {}),
        "links": candidates,
        "links_truncated": bool(markup.get("candidates_truncated", False)),
        "diagnostic_codes": list(summary.get("diagnostic_codes", []) or []),
    }


def _missing_run_payload(message: str) -> dict[str, Any]:
    return {
        "status": "blocked",
        "diagnostics": [
            {
                "code": "agent.cv.uav.context_missing",
                "message": message,
                "severity": "error",
            }
        ],
    }


def _invalid_draft_outcome(kind: str, code: str, message: str) -> CVModeAgentOutcome:
    return CVModeAgentOutcome(
        status="failed",
        payload={"kind": kind},
        diagnostics=(
            {"code": code, "message": message, "severity": "error"},
        ),
    )


def _workflow_not_ready_outcome(
    kind: str,
    workflow: dict[str, Any],
) -> CVModeAgentOutcome:
    reason = str(workflow.get("blocked_reason") or UAV_WORKFLOW_BLOCKED_REASON)
    return CVModeAgentOutcome(
        status="blocked",
        payload={
            "kind": kind,
            "workflow": dict(workflow),
            "blocked_reason": reason,
        },
        diagnostics=(
            {
                "code": "agent.cv.uav.workflow_not_ready",
                "message": (
                    "UAV CV full workflow is not ready; "
                    f"{kind} is blocked while {reason}."
                ),
                "severity": "error",
                "details": {
                    "cv_mode": AppMode.UAV.value,
                    "blocked_reason": reason,
                    "maturity": str(workflow.get("maturity") or ""),
                    "workflow_ready": bool(workflow.get("workflow_ready")),
                },
            },
        ),
    )


def _review_payload_for_revision(
    payload: dict[str, Any],
    *,
    include_draft: bool = False,
) -> Any:
    if payload.get("review") is not None:
        return payload.get("review")
    if not include_draft:
        return None
    return (
        payload.get("review_decision")
        or payload.get("review_draft")
        or payload.get("draft_review")
        or payload.get("decision")
    )


def _attach_run_markup_refs_ref_to_promotion_patch(
    patch: dict[str, Any],
    run: UavCvRun,
) -> None:
    markup_refs_ref = str(dict(run.artifact_refs or {}).get("markup_refs") or "").strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operations = [
        item for item in list(patch.get("operations") or []) if isinstance(item, dict)
    ]
    if len(operations) != 1 or not isinstance(operations[0].get("payload"), dict):
        raise ValueError("UAV canonical markup patch must contain one target payload.")
    properties = operations[0]["payload"].setdefault("properties", {})
    if not isinstance(properties, dict):
        raise ValueError("UAV canonical markup target properties must be an object.")
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _review_draft_diagnostic(
    draft: UavReviewDecision,
    run: UavCvRun | None,
) -> dict[str, Any] | None:
    if run is None:
        return None
    if str(draft.run_id or "").strip() != str(run.run_id or "").strip():
        return {
            "code": "agent.cv.uav.review_invalid",
            "message": "UAV candidate decision run_id does not match the current run.",
            "severity": "error",
            "details": {
                "draft_run_id": draft.run_id,
                "run_id": run.run_id,
            },
        }
    candidate_id = str(draft.markup_candidate_id or "").strip()
    if not candidate_id:
        return None
    package = _markup_package_for_run(run)
    refs_by_id = {
        str(item.markup_candidate_id or ""): item
        for item in package.refs
        if str(item.markup_candidate_id or "").strip()
    }
    known_ids = set(refs_by_id)
    if candidate_id not in known_ids:
        return {
            "code": "agent.cv.uav.markup_candidate_missing",
            "message": "UAV candidate decision references an unknown markup_candidate_id.",
            "severity": "error",
            "details": {
                "markup_candidate_id": candidate_id,
                "known_markup_candidate_ids": sorted(known_ids),
            },
        }
    ref = refs_by_id[candidate_id]
    if draft.type_catalog_id and draft.type_catalog_id != ref.type_catalog_id:
        return {
            "code": "agent.cv.uav.review_invalid",
            "message": "UAV candidate decision type_catalog_id does not match markup candidate.",
            "severity": "error",
            "details": {
                "markup_candidate_id": candidate_id,
                "type_catalog_id": draft.type_catalog_id,
                "expected_type_catalog_id": ref.type_catalog_id,
            },
        }
    if draft.type_id and draft.type_id != ref.type_id:
        return {
            "code": "agent.cv.uav.review_invalid",
            "message": "UAV candidate decision type_id does not match markup candidate.",
            "severity": "error",
            "details": {
                "markup_candidate_id": candidate_id,
                "type_id": draft.type_id,
                "expected_type_id": ref.type_id,
            },
        }
    return None


def _task_card_payload(payload: Mapping[str, Any]) -> object | None:
    for key in ("task_card", "uav_task_card", "task", "task_intent"):
        if key in payload and payload.get(key) not in (None, ""):
            return payload.get(key)
    return None


def _preset_selection_query(payload: Mapping[str, Any]) -> tuple[str, str]:
    preset_query = str(payload.get("preset_query") or "").strip()
    if preset_query:
        return preset_query, "preset_query"
    natural_language_task = str(
        payload.get("natural_language_task") or ""
    ).strip()
    if natural_language_task:
        return natural_language_task, "natural_language_task"
    return "", "task_card"


def _stable_payload_hash(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _review_draft_with_candidate_type_refs(
    draft: UavReviewDecision,
    run: UavCvRun | None,
) -> UavReviewDecision:
    if run is None or not str(draft.markup_candidate_id or "").strip():
        return draft
    if draft.type_catalog_id and draft.type_id and draft.type_namespace:
        return draft
    ref = _markup_ref_for_candidate(run, draft.markup_candidate_id)
    if ref is None:
        return draft
    payload = draft.to_dict()
    if not payload.get("type_namespace"):
        payload["type_namespace"] = ref.type_namespace
    if not payload.get("type_catalog_id"):
        payload["type_catalog_id"] = ref.type_catalog_id
    if not payload.get("type_id"):
        payload["type_id"] = ref.type_id
    return UavReviewDecision.from_dict(payload)


def _markup_ref_for_candidate(
    run: UavCvRun,
    markup_candidate_id: str,
) -> Any | None:
    candidate_id = str(markup_candidate_id or "").strip()
    if not candidate_id:
        return None
    package = _markup_package_for_run(run)
    for item in package.refs:
        if str(item.markup_candidate_id or "").strip() == candidate_id:
            return item
    return None


def _export_draft_diagnostic(
    draft: UavExportManifest,
    run: UavCvRun | None = None,
) -> dict[str, Any] | None:
    missing = [
        key
        for key, value in (
            ("session_id", draft.session_id),
            ("run_id", draft.run_id),
            ("run_ref", draft.run_ref),
            ("plan_ref", draft.plan_ref),
        )
        if not str(value or "").strip()
    ]
    if missing:
        return {
            "code": "agent.cv.uav.export_invalid",
            "message": "UAV evidence manifest is missing required fields: " + ", ".join(missing) + ".",
            "severity": "error",
            "details": {"missing_fields": missing},
        }
    if not draft.artifacts:
        return {
            "code": "agent.cv.uav.export_invalid",
            "message": "UAV evidence manifest must include at least one artifact.",
            "severity": "error",
        }
    if draft.review_required and not _has_review_refs(draft):
        return {
            "code": "agent.cv.uav.review_required",
            "message": (
                "UAV evidence manifest requires accepted candidate decision "
                "refs before it can be used."
            ),
            "severity": "error",
        }
    if draft.type_catalog_id and draft.type_catalog_id != UAV_MARKUP_CATALOG.catalog_id:
        return {
            "code": "agent.cv.uav.export_invalid",
            "message": "UAV evidence manifest type_catalog_id must match the UAV markup catalog.",
            "severity": "error",
            "details": {
                "type_catalog_id": draft.type_catalog_id,
                "expected_type_catalog_id": UAV_MARKUP_CATALOG.catalog_id,
            },
        }
    if run is not None:
        if draft.run_id != run.run_id:
            return {
                "code": "agent.cv.uav.export_invalid",
                "message": "UAV evidence manifest run_id does not match the current run.",
                "severity": "error",
                "details": {
                    "draft_run_id": draft.run_id,
                    "run_id": run.run_id,
                },
            }
        expected_markup_ref = str(dict(run.artifact_refs or {}).get("markup_refs") or "").strip()
        draft_markup_ref = str(draft.markup_refs_ref or "").strip()
        if expected_markup_ref and draft_markup_ref != expected_markup_ref:
            return {
                "code": "agent.cv.uav.export_invalid",
                "message": "UAV evidence manifest markup_refs_ref does not match the current run.",
                "severity": "error",
                "details": {
                    "markup_refs_ref": draft_markup_ref,
                    "expected_markup_refs_ref": expected_markup_ref,
                },
            }
        if draft_markup_ref and not expected_markup_ref:
            return {
                "code": "agent.cv.uav.export_invalid",
                "message": (
                    "UAV evidence manifest references markup refs that are absent "
                    "from the current run."
                ),
                "severity": "error",
                "details": {"markup_refs_ref": draft_markup_ref},
            }
    return None


def _has_review_refs(draft: UavExportManifest) -> bool:
    if str(draft.review_decision_ref or "").strip():
        return True
    return any(str(item or "").strip() for item in draft.review_decision_refs)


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
            "code": "agent.cv.uav.context_stale",
            "message": "UAV CV draft action requires expected_context_revision.",
            "severity": "error",
            "details": {"actual_context_revision": actual},
        }
    if expected and actual and expected != actual:
        return {
            "code": "agent.cv.uav.context_stale",
            "message": "UAV plan context revision is stale.",
            "severity": "error",
            "details": {
                "expected_context_revision": expected,
                "actual_context_revision": actual,
            },
        }
    return None


def _payload_status(payload: dict[str, Any]) -> str:
    status = str(payload.get("status") or "").strip()
    if status:
        return status
    for value in payload.values():
        if isinstance(value, dict):
            nested = _payload_status(value)
            if nested:
                return nested
    return ""


def _diagnostics_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    raw = payload.get("diagnostics")
    if isinstance(raw, list):
        diagnostics.extend(dict(item) for item in raw if isinstance(item, dict))
    for value in payload.values():
        if isinstance(value, dict):
            diagnostics.extend(_diagnostics_from_payload(value))
    return diagnostics


def _step_types(plan: UavCvPlan | None) -> list[str]:
    if plan is None:
        return []
    return [
        str(step.step_type or "")
        for action in plan.actions
        for step in action.steps
    ]


def _action_types(plan: UavCvPlan | None) -> list[str]:
    if plan is None:
        return []
    return [str(action.action_type or "") for action in plan.actions]


def _source_refs(plan: UavCvPlan | None) -> list[str]:
    if plan is None:
        return []
    refs = [str(action.source_ref or "") for action in plan.actions if action.source_ref]
    return sorted(dict.fromkeys(refs))


def _terminal_export_types(plan: UavCvPlan | None, run: UavCvRun | None) -> list[str]:
    values: list[str] = []
    terminal_step_formats = {
        "export_geojson": "geojson",
        "export_kml": "kml",
        "export_geotiff_raster": "geotiff_raster",
        "export_cog_raster": "cog_raster",
        "export_stac_static_catalog": "stac_static_catalog",
        "export_stac_label_catalog": "stac_label_catalog",
        "export_ml_aoi_catalog": "ml_aoi_catalog",
        "export_csv_tables": "csv",
        "export_coco_dataset": "coco",
        "export_motchallenge_tracks": "motchallenge",
        "export_dota_obb": "dota_obb",
        "export_quality_report": "quality_report",
        "export_run_manifest": "run_manifest",
        "export_terminal_report": "terminal_report",
        "export_visdrone_det": "visdrone_det",
        "export_visdrone_mot": "visdrone_mot",
    }
    if plan is not None:
        for action in plan.actions:
            for step in action.steps:
                terminal_format = terminal_step_formats.get(step.step_type)
                if terminal_format:
                    values.append(terminal_format)
    if run is not None:
        for output in dict(run.outputs or {}).values():
            for artifact in dict(dict(output or {}).get("artifacts", {}) or {}).values():
                if isinstance(artifact, dict):
                    fmt = str(artifact.get("format") or "").strip()
                    if fmt:
                        values.append(fmt)
    return sorted(dict.fromkeys(values))


def _review_state(summary: dict[str, Any], review_context: dict[str, Any] | None = None) -> str:
    review = dict(review_context or {})
    if review.get("decision") == "accepted":
        return "reviewed"
    if review.get("available"):
        return "needs_review"
    refs = dict(summary.get("evidence_refs", {}) or {})
    if any("review" in str(key).lower() for key in refs):
        return "reviewed"
    if int(dict(summary.get("quality_summary", {}) or {}).get("failed") or 0) > 0:
        return "needs_review"
    if str(summary.get("status") or "").strip() in {"completed", "failed"}:
        return "not_reviewed"
    return "not_available"


def _export_state(
    summary: dict[str, Any],
    terminal_export_types: list[str],
    export_context: dict[str, Any] | None = None,
) -> str:
    export = dict(export_context or {})
    if export.get("available"):
        return "exported"
    refs = dict(summary.get("evidence_refs", {}) or {})
    artifacts = [dict(item) for item in summary.get("artifacts", []) or [] if isinstance(item, dict)]
    if any(_is_export_ref(key, value) for key, value in refs.items()):
        return "exported"
    if any(_is_export_artifact(item) for item in artifacts):
        return "exported"
    if terminal_export_types:
        return "planned"
    return "not_configured"


def _review_context_summary(review: Any) -> dict[str, Any]:
    payload = _object_payload(review)
    decision = str(payload.get("decision") or "").strip().lower()
    decision_id = str(payload.get("decision_id") or "").strip()
    return {
        "available": bool(payload),
        "decision_id": decision_id,
        "decision": decision,
        "run_id": str(payload.get("run_id") or "").strip(),
        "artifact_ref": str(payload.get("artifact_ref") or "").strip(),
    }


def _export_context_summary(export: Any) -> dict[str, Any]:
    payload = _object_payload(export)
    artifacts = list(payload.get("artifacts") or []) if isinstance(payload.get("artifacts"), list) else []
    review_refs = (
        list(payload.get("review_decision_refs") or [])
        if isinstance(payload.get("review_decision_refs"), list)
        else []
    )
    return {
        "available": bool(payload),
        "run_id": str(payload.get("run_id") or "").strip(),
        "artifact_count": len(artifacts),
        "review_required": bool(payload.get("review_required", True)) if payload else False,
        "review_ref_count": len([item for item in review_refs if str(item or "").strip()]),
    }


def _object_payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        return dict(payload) if isinstance(payload, dict) else {}
    return {}


def _is_export_ref(key: Any, value: Any) -> bool:
    text = f"{key} {value}".lower()
    return any(
        token in text
        for token in ("export", "geojson", "kml", "geotiff", "tif", "cog", "stac", "coco", "motchallenge", "dota")
    )


def _is_export_artifact(artifact: dict[str, Any]) -> bool:
    text = " ".join(
        str(artifact.get(key) or "")
        for key in ("artifact_key", "artifact_role", "path", "format", "media_type")
    ).lower()
    return any(
        token in text
        for token in ("export", "geojson", "kml", "geotiff", "tif", "cog", "stac", "coco", "motchallenge", "dota")
    )


def _quality_codes(quality: list[dict[str, Any]]) -> list[str]:
    codes: list[str] = []
    for item in quality:
        for key in ("code", "metric", "name", "status"):
            value = str(item.get(key) or "").strip()
            if value:
                codes.append(value)
                break
    return sorted(dict.fromkeys(codes))


def _plan_requires_geo_transform(plan: UavCvPlan | None) -> bool:
    if plan is None:
        return False
    return any(
        str(step.step_type or "").strip() in UAV_GEO_REQUIRED_STEP_TYPES
        for action in plan.actions
        for step in action.steps
    )


def _artifact_ref(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_role": str(artifact.get("artifact_role") or ""),
        "path": str(artifact.get("path") or ""),
        "format": str(artifact.get("format") or ""),
        "media_type": str(artifact.get("media_type") or ""),
        "feature_count": artifact.get("feature_count"),
    }


def _snapshot_warnings(plan: UavCvPlan | None, run: UavCvRun | None) -> list[str]:
    warnings: list[str] = []
    if plan is not None and not plan.source_bundle.has_frame_time_contract():
        warnings.append("frame_time_contract_missing")
    if plan is not None and not plan.source_bundle.has_geo_transform_contract():
        warnings.append("geo_transform_contract_missing")
    if run is not None and run.status == "failed":
        warnings.append("run_status_failed")
    return warnings


def _revision(snapshot: dict[str, Any]) -> str:
    payload = {key: value for key, value in snapshot.items() if key != "context_revision"}
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
