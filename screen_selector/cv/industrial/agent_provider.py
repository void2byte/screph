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
from ..markup_types import INDUSTRIAL_MARKUP_CATALOG
from ..pipeline.models import serialize_pipeline_spec
from .agent_workspace_context import (
    _workspace_context_from_payload,
    _canonical_evidence_from_workspace_context,
    _apply_preview_from_workspace_context,
    _export_readiness_from_workspace_context,
    _canonical_evidence_warnings,
    _apply_preview_warnings,
    _export_readiness_warnings,
)
from .domain.exports import IndustrialExportManifest
from .domain.markup import (
    IndustrialMarkupRefPackage,
    map_industrial_run_to_markup_refs,
)
from .domain.plans import IndustrialCvPlan
from .domain.promotion import promote_industrial_markup_ref_to_canonical_markup
from .domain.review import IndustrialReviewDecision
from .domain.runs import IndustrialCvRun
from .domain.task_card import IndustrialTaskCard
from .planning.compiler import (
    INDUSTRIAL_PIPELINE_SPEC_HASH_SCHEMA,
    compile_industrial_action,
    industrial_pipeline_spec_hash,
)
from .planning.presets import (
    IndustrialPresetBuildError,
    IndustrialPresetRequest,
    build_industrial_preset,
    get_industrial_preset,
    list_industrial_presets,
)
from .planning.preset_selection import (
    INDUSTRIAL_PRESET_SELECTION_SCHEMA,
    IndustrialPresetSelectionError,
    recommend_industrial_preset,
)
from .planning.validator import validate_industrial_plan
from .workflow_status import (
    INDUSTRIAL_WORKFLOW_BLOCKED_REASON,
    industrial_workflow_status,
)

INDUSTRIAL_AGENT_CONTEXT_SCHEMA = "cv-mode-agent-context.v1"


_READ_ONLY_ACTIONS = (
    "cv.industrial.explain_context",
    "cv.industrial.validate_plan",
    "cv.industrial.explain_spatial_contract",
    "cv.industrial.explain_measurement",
    "cv.industrial.explain_tolerance_result",
    "cv.industrial.summarize_run",
    "cv.industrial.list_presets",
    "cv.industrial.recommend_preset",
)
_MUTATING_ACTIONS = (
    "cv.industrial.create_plan_draft",
    "cv.industrial.create_preset_plan_draft",
    "cv.industrial.patch_plan_draft",
    "cv.industrial.create_review_draft",
    "cv.industrial.prepare_markup_promotion_patch",
    "cv.industrial.prepare_export_draft",
)
_FOUNDATION_MUTATING_ACTIONS = (
    "cv.industrial.create_plan_draft",
    "cv.industrial.create_preset_plan_draft",
    "cv.industrial.patch_plan_draft",
    "cv.industrial.create_review_draft",
    "cv.industrial.prepare_markup_promotion_patch",
)
_WORKFLOW_READY_REQUIRED_ACTIONS = tuple(
    kind for kind in _MUTATING_ACTIONS if kind not in _FOUNDATION_MUTATING_ACTIONS
)
_SUPPORTED_ACTIONS = (*_READ_ONLY_ACTIONS, *_MUTATING_ACTIONS)
_FORBIDDEN_ACTIONS = (
    "cv.industrial.send_gcode",
    "cv.industrial.execute_gcode",
    "cv.industrial.start_machine",
    "cv.industrial.emit_plc",
    "cv.industrial.accept_review",
)


@dataclass(frozen=True)
class IndustrialCvAgentProvider:
    cv_mode: str = AppMode.INDUSTRIAL.value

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
                    "code": "agent.cv.industrial.revert_not_supported",
                    "message": "Industrial CV read-only agent actions do not mutate state.",
                    "severity": "error",
                },
            ),
        )

    def command_snapshot(self, command: CVModeAgentCommand) -> dict[str, Any]:
        """Owner snapshot used both to freeze approval and to reject stale apply."""
        payload = dict(command.payload or {})
        return self.build_snapshot(plan=payload.get('plan'), run=payload.get('run'),
                                   workspace_context=_workspace_context_from_payload(payload))

    def _dispatch_command(
        self,
        command: CVModeAgentCommand,
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        if not isinstance(command, CVModeAgentCommand):
            raise TypeError("Industrial CV agent provider requires a command.")
        payload = dict(command.payload or {})
        plan = payload.get("plan")
        run = payload.get("run")
        workspace_context = _workspace_context_from_payload(payload)
        kind = str(command.kind or "").strip()
        if kind not in _SUPPORTED_ACTIONS:
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": kind},
                diagnostics=(
                    {
                        "code": "agent.cv.mode_action_not_supported",
                        "message": f"Industrial CV agent action is not supported: {kind}",
                        "severity": "error",
                    },
                ),
            )
        if kind in _MUTATING_ACTIONS:
            if kind in _WORKFLOW_READY_REQUIRED_ACTIONS:
                workflow = industrial_workflow_status()
                if not bool(workflow.get("workflow_ready")):
                    return _workflow_not_ready_outcome(kind, workflow)
            stale = _stale_revision_diagnostic(
                command,
                self.command_snapshot(command),
                required=(status == "applied"),
            )
            if stale is not None:
                return CVModeAgentOutcome(
                    status="failed",
                    payload={"kind": kind},
                    diagnostics=(stale,),
                )
            if kind in {
                "cv.industrial.create_plan_draft",
                "cv.industrial.patch_plan_draft",
            }:
                return self._build_plan_draft_outcome(
                    kind,
                    payload,
                    status=status,
                    workspace_context=workspace_context,
                )
            if kind == "cv.industrial.create_preset_plan_draft":
                return self._build_preset_plan_draft_outcome(
                    payload,
                    status=status,
                    workspace_context=workspace_context,
                )
            if kind == "cv.industrial.create_review_draft":
                return self._build_review_draft_outcome(payload, status=status)
            if kind == "cv.industrial.prepare_markup_promotion_patch":
                return self._build_markup_promotion_patch_outcome(
                    payload,
                    status=status,
                )
            if kind == "cv.industrial.prepare_export_draft":
                return self._build_export_draft_outcome(payload, status=status)

        if kind == "cv.industrial.explain_context":
            result = {
                "snapshot": self.build_snapshot(
                    CVModeAgentSnapshotRequest(
                        plan=plan,
                        run=run,
                        selection=dict(payload.get("selection", {}) or {}),
                        workspace_context=workspace_context,
                    )
                )
            }
        elif kind == "cv.industrial.validate_plan":
            result = {"validation": self.validate_plan(plan)}
        elif kind == "cv.industrial.explain_spatial_contract":
            result = self.explain_spatial_contract(plan)
        elif kind == "cv.industrial.summarize_run":
            result = {"run_summary": self.summarize_run(run)}
        elif kind == "cv.industrial.list_presets":
            result = {
                "presets": [
                    definition.to_dict() for definition in list_industrial_presets()
                ]
            }
        elif kind == "cv.industrial.recommend_preset":
            return self._build_preset_recommendation_outcome(
                payload,
                status=status,
            )
        elif kind == "cv.industrial.explain_measurement":
            result = _measurement_explanation(self.summarize_run(run), run)
        elif kind == "cv.industrial.explain_tolerance_result":
            result = _tolerance_explanation(self.summarize_run(run), run)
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
        workspace_context: dict[str, Any] | None = None,
    ) -> CVModeAgentOutcome:
        plan_payload = (
            payload.get("draft_plan")
            or payload.get("plan_draft")
            or payload.get("replacement_plan")
            or payload.get("plan")
        )
        if kind == "cv.industrial.patch_plan_draft":
            plan_payload = (
                payload.get("replacement_plan")
                or payload.get("draft_plan")
                or payload.get("plan_draft")
            )
        if not isinstance(plan_payload, dict):
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": kind},
                diagnostics=(
                    {
                        "code": "agent.cv.industrial.plan_invalid",
                        "message": "Industrial plan draft payload must contain a plan object.",
                        "severity": "error",
                    },
                ),
            )
        task_card_payload = _task_card_payload(payload)
        task_card: IndustrialTaskCard | None = None
        if task_card_payload is not None:
            try:
                task_card = IndustrialTaskCard.from_dict(dict(task_card_payload))
            except Exception as exc:
                return CVModeAgentOutcome(
                    status="failed",
                    payload={"kind": kind},
                    diagnostics=(
                        {
                            "code": "agent.cv.industrial.task_card_invalid",
                            "message": f"Industrial task card is invalid: {exc}",
                            "severity": "error",
                        },
                    ),
                )
        try:
            draft = IndustrialCvPlan.from_dict(dict(plan_payload))
        except Exception as exc:
            return CVModeAgentOutcome(
                status="failed",
                payload={"kind": kind},
                diagnostics=(
                    {
                        "code": "agent.cv.industrial.plan_invalid",
                        "message": f"Industrial plan draft is invalid: {exc}",
                        "severity": "error",
                    },
                ),
            )
        validation = self.validate_plan(draft)
        validation_diagnostics = tuple(
            dict(item)
            for item in validation.get("diagnostics", []) or []
            if isinstance(item, dict)
        )
        task_card_diagnostics = _task_card_plan_diagnostics(task_card, draft)
        outcome_payload = {
            "kind": kind,
            "draft_plan": draft.to_dict(),
            "validation": validation,
            "context_revision": self.build_snapshot(
                plan=draft,
                workspace_context=workspace_context,
            )["context_revision"],
        }
        if task_card is not None:
            outcome_payload["task_card"] = task_card.to_dict()
        return CVModeAgentOutcome(
            status=status,
            payload=outcome_payload,
            diagnostics=(*validation_diagnostics, *task_card_diagnostics),
        )

    def _build_preset_plan_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
        workspace_context: dict[str, Any] | None = None,
    ) -> CVModeAgentOutcome:
        kind = "cv.industrial.create_preset_plan_draft"
        task_card_payload = _task_card_payload(payload)
        if task_card_payload is None:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.task_card_invalid",
                "Industrial preset draft requires a task_card object.",
            )
        try:
            task_card = IndustrialTaskCard.from_dict(dict(task_card_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.task_card_invalid",
                f"Industrial task card is invalid: {exc}",
            )

        options_value = payload.get("preset_options") or {}
        if not isinstance(options_value, Mapping):
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_options_invalid",
                "Industrial preset_options must be an object.",
            )
        options = dict(options_value)
        preset_id = str(
            payload.get("preset_id") or options.get("preset_id") or ""
        ).strip()
        preset_selection: dict[str, Any]
        if not preset_id:
            preset_query, preset_query_source = _preset_selection_query(payload)
            try:
                recommendation = recommend_industrial_preset(
                    task_card,
                    query=preset_query,
                    query_source=preset_query_source,
                    preset_options=options,
                )
            except IndustrialPresetSelectionError as exc:
                return CVModeAgentOutcome(
                    status="blocked",
                    payload={
                        "kind": kind,
                        "preset_selection": dict(exc.selection),
                    },
                    diagnostics=(
                        {
                            "code": f"agent.cv.industrial.{exc.code}",
                            "message": str(exc),
                            "severity": "error",
                            "safe_action": (
                                "Choose one of the suggested safe presets and "
                                "preview the draft again."
                            ),
                        },
                    ),
                )
            preset_selection = recommendation.to_dict()
            preset_id = recommendation.selected_preset_id
        else:
            preset_selection = {
                "schema_version": INDUSTRIAL_PRESET_SELECTION_SCHEMA,
                "state": "explicit",
                "selected_preset_id": preset_id,
                "confidence": "explicit",
                "query_hash": "",
                "query_source": "explicit_preset_id",
                "matched_terms": [],
                "candidates": [],
            }
        try:
            definition = get_industrial_preset(preset_id)
        except IndustrialPresetBuildError as exc:
            return _industrial_preset_error_outcome(kind, exc)
        if definition.has_side_effects:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_side_effect_not_allowed",
                (
                    f"Industrial preset {preset_id!r} declares side effects and "
                    "is not available for agent draft generation."
                ),
            )
        if task_card.target_type not in definition.target_type_ids:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_target_type_mismatch",
                (
                    f"Industrial preset {preset_id!r} does not produce target "
                    f"type {task_card.target_type!r}; expected one of: "
                    f"{', '.join(definition.target_type_ids)}."
                ),
            )

        invalid_option = _invalid_preset_mapping_option(options)
        if invalid_option:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_options_invalid",
                f"Industrial preset option {invalid_option!r} must be an object.",
            )
        card_units = _preset_units(task_card.measurement_units)
        option_units = _preset_units(options.get("units"))
        if card_units and option_units and card_units != option_units:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_units_mismatch",
                (
                    "Industrial preset units conflict with task card "
                    "measurement_units."
                ),
            )
        request = IndustrialPresetRequest(
            preset_id=definition.preset_id,
            plan_id=str(options.get("plan_id") or f"{task_card.task_id}-plan"),
            action_id=str(options.get("action_id") or f"{task_card.task_id}-action"),
            source_ref=task_card.source_ref,
            roi=dict(task_card.roi),
            units=card_units or option_units or "px",
            spatial=task_card.spatial,
            reference_ref=str(options.get("reference_ref") or ""),
            tolerance=dict(options.get("tolerance") or {}),
            params=dict(options.get("params") or {}),
        )
        try:
            draft = build_industrial_preset(request)
            task_card_snapshot = task_card.to_dict()
            task_card_hash = _stable_payload_hash(task_card_snapshot)
            draft = replace(
                draft,
                metadata={
                    **dict(draft.metadata or {}),
                    "task_card": task_card_snapshot,
                    "task_card_hash": task_card_hash,
                    "preset_selection": preset_selection,
                },
            )
            compiled_actions = tuple(
                compile_industrial_action(draft, action) for action in draft.actions
            )
            pipeline_spec_hashes = {
                compiled.action.action_id: industrial_pipeline_spec_hash(
                    compiled.pipeline_spec
                )
                for compiled in compiled_actions
            }
            draft = replace(
                draft,
                metadata={
                    **dict(draft.metadata or {}),
                    "pipeline_spec_hash_schema": (INDUSTRIAL_PIPELINE_SPEC_HASH_SCHEMA),
                    "pipeline_spec_hashes": pipeline_spec_hashes,
                },
            )
            compiled_actions = tuple(
                compile_industrial_action(draft, action) for action in draft.actions
            )
            if any(
                industrial_pipeline_spec_hash(compiled.pipeline_spec)
                != pipeline_spec_hashes.get(compiled.action.action_id)
                for compiled in compiled_actions
            ):
                raise ValueError(
                    "Industrial compiled pipeline spec hash is not stable."
                )
        except IndustrialPresetBuildError as exc:
            return _industrial_preset_error_outcome(kind, exc)
        except Exception as exc:
            return _invalid_draft_outcome(
                kind,
                "agent.cv.industrial.preset_compile_failed",
                f"Industrial preset draft compilation failed: {exc}",
            )

        base_outcome = self._build_plan_draft_outcome(
            kind,
            {
                "draft_plan": draft.to_dict(),
                "task_card": task_card.to_dict(),
            },
            status=status,
            workspace_context=workspace_context,
        )
        if base_outcome.status == "failed":
            return base_outcome
        return CVModeAgentOutcome(
            status=base_outcome.status,
            payload={
                **base_outcome.payload,
                "preset": definition.to_dict(),
                "preset_selection": preset_selection,
                "pipeline_specs": [
                    {
                        "action_id": compiled.action.action_id,
                        "pipeline_spec": serialize_pipeline_spec(
                            compiled.pipeline_spec
                        ),
                        "bindings": [dict(binding) for binding in compiled.bindings],
                    }
                    for compiled in compiled_actions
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
        task_card_payload = _task_card_payload(payload)
        if task_card_payload is None:
            return _invalid_draft_outcome(
                "cv.industrial.recommend_preset",
                "agent.cv.industrial.task_card_invalid",
                "Industrial preset recommendation requires a task_card object.",
            )
        try:
            task_card = IndustrialTaskCard.from_dict(dict(task_card_payload))
            options = payload.get("preset_options") or {}
            if not isinstance(options, Mapping):
                raise ValueError("preset_options must be an object")
            preset_query, preset_query_source = _preset_selection_query(payload)
            selection = recommend_industrial_preset(
                task_card,
                query=preset_query,
                query_source=preset_query_source,
                preset_options=dict(options),
            )
        except IndustrialPresetSelectionError as exc:
            return CVModeAgentOutcome(
                status="blocked",
                payload={
                    "kind": "cv.industrial.recommend_preset",
                    "preset_selection": dict(exc.selection),
                },
                diagnostics=(
                    {
                        "code": f"agent.cv.industrial.{exc.code}",
                        "message": str(exc),
                        "severity": "error",
                        "safe_action": (
                            "Choose one of the suggested safe presets and "
                            "preview the recommendation again."
                        ),
                    },
                ),
            )
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.recommend_preset",
                "agent.cv.industrial.task_card_invalid",
                f"Industrial preset recommendation input is invalid: {exc}",
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.industrial.recommend_preset",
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
                "cv.industrial.create_review_draft",
                "agent.cv.industrial.review_invalid",
                "Industrial candidate decision payload must contain a candidate decision object.",
            )
        try:
            draft = IndustrialReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.create_review_draft",
                "agent.cv.industrial.review_invalid",
                f"Industrial candidate decision is invalid: {exc}",
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.industrial.create_review_draft",
                "review_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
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
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.markup_promotion_invalid",
                "Industrial canonical markup apply requires a candidate decision object.",
            )
        try:
            decision = IndustrialReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.markup_promotion_invalid",
                f"Industrial canonical markup apply decision is invalid: {exc}",
            )
        try:
            run = _coerce_run(payload.get("run"))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.context_missing",
                f"Industrial canonical markup apply requires current run context: {exc}",
            )
        if run is None:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.context_missing",
                "Industrial canonical markup apply requires current run context.",
            )
        candidate_id = str(
            payload.get("markup_candidate_id") or decision.markup_candidate_id or ""
        ).strip()
        if candidate_id and candidate_id != decision.markup_candidate_id:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.markup_promotion_invalid",
                (
                    "Industrial canonical markup apply candidate id does not match "
                    "candidate decision."
                ),
            )
        ref = _markup_ref_for_candidate(run, decision.markup_candidate_id)
        if ref is None:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.markup_candidate_missing",
                (
                    "Industrial canonical markup apply references an unknown "
                    "markup_candidate_id."
                ),
            )
        try:
            promotion = promote_industrial_markup_ref_to_canonical_markup(
                ref,
                decision,
                target_ref=str(payload.get("target_ref") or ""),
                name=str(payload.get("name") or ""),
                operation=str(payload.get("operation") or "create"),
                expected_target_revision=str(
                    payload.get("expected_target_revision") or ""
                ),
            )
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_markup_promotion_patch",
                "agent.cv.industrial.markup_promotion_invalid",
                f"Industrial canonical markup apply draft is invalid: {exc}",
            )
        patch = promotion.to_project_patch()
        _attach_markup_refs_ref_to_promotion_patch(patch, run, payload)
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.industrial.prepare_markup_promotion_patch",
                "promotion_patch": patch,
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=run,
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
                "cv.industrial.prepare_export_draft",
                "agent.cv.industrial.export_invalid",
                "Industrial evidence manifest payload must contain an evidence manifest object.",
            )
        try:
            draft = IndustrialExportManifest.from_dict(dict(export_payload))
        except Exception as exc:
            return _invalid_draft_outcome(
                "cv.industrial.prepare_export_draft",
                "agent.cv.industrial.export_invalid",
                f"Industrial evidence manifest is invalid: {exc}",
            )
        diagnostic = _export_draft_diagnostic(draft)
        if diagnostic is not None:
            return CVModeAgentOutcome(
                status=(
                    "blocked"
                    if diagnostic["code"].endswith("review_required")
                    else "failed"
                ),
                payload={
                    "kind": "cv.industrial.prepare_export_draft",
                    "export_draft": draft.to_dict(),
                },
                diagnostics=(diagnostic,),
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.industrial.prepare_export_draft",
                "export_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    plan=payload.get("plan"),
                    run=payload.get("run"),
                )["context_revision"],
            },
            diagnostics=(),
        )

    def build_snapshot(
        self,
        request: CVModeAgentSnapshotRequest | None = None,
        *,
        plan: IndustrialCvPlan | None = None,
        run: IndustrialCvRun | None = None,
        workspace_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if request is not None:
            plan = request.plan if plan is None else plan
            run = request.run if run is None else run
            if workspace_context is None:
                workspace_context = dict(request.workspace_context or {})
        diagnostics = (
            self.validate_plan(plan)["diagnostics"] if plan is not None else []
        )
        run_summary = (
            self.summarize_run(run) if run is not None else _empty_run_summary()
        )
        workflow = industrial_workflow_status()
        canonical_evidence = _canonical_evidence_from_workspace_context(
            workspace_context
        )
        export_readiness = _export_readiness_from_workspace_context(workspace_context)
        apply_preview = _apply_preview_from_workspace_context(workspace_context)
        warnings = _snapshot_warnings(plan, run)
        warnings.extend(_apply_preview_warnings(apply_preview))
        warnings.extend(_canonical_evidence_warnings(canonical_evidence))
        warnings.extend(_export_readiness_warnings(export_readiness))
        snapshot = {
            "schema_version": INDUSTRIAL_AGENT_CONTEXT_SCHEMA,
            "cv_mode": self.cv_mode,
            "workflow": workflow,
            "context_revision": "",
            "pipeline": {
                "schema_version": getattr(plan, "schema_version", ""),
                "step_types": _step_types(plan),
                "validation_codes": [item["code"] for item in diagnostics],
            },
            "runtime": {
                "state": str(getattr(run, "status", "idle") or "idle"),
                "diagnostic_codes": [
                    diagnostic.code
                    for diagnostic in getattr(run, "diagnostics", ()) or ()
                ],
                "trace_ref": None,
            },
            "artifacts": run_summary["artifacts"],
            "capabilities": [item["kind"] for item in self.action_catalog],
            "forbidden_capabilities": list(self.forbidden_actions),
            "foundation_capabilities": [
                item["kind"]
                for item in self.action_catalog
                if bool(item.get("foundation_available"))
            ],
            "workflow_gated_capabilities": [
                item["kind"]
                for item in self.action_catalog
                if bool(item.get("workflow_ready_required"))
            ],
            "warnings": warnings,
            "markup_type_catalog": INDUSTRIAL_MARKUP_CATALOG.to_dict(),
            "industrial": {
                "workflow": workflow,
                "action_count": len(getattr(plan, "actions", ()) or ()),
                "action_types": _action_types(plan),
                "source_refs": _source_refs(plan),
                "spatial_contract": self.explain_spatial_contract(plan)[
                    "spatial_contract"
                ],
                "measurement_summary": run_summary["measurement_summary"],
                "tolerance_summary": run_summary["tolerance_summary"],
                "evidence_refs": _evidence_refs(run),
                "apply_preview": apply_preview,
                "canonical_evidence": canonical_evidence,
                "export_readiness": export_readiness,
                "markup": run_summary["markup"],
                "review_state": "not_reviewed",
                "terminal_export_types": _terminal_export_types(plan, run),
                "diagnostic_codes": [item["code"] for item in diagnostics],
            },
        }
        snapshot["context_revision"] = _revision(snapshot)
        return snapshot

    def validate_plan(self, plan: IndustrialCvPlan | None) -> dict[str, Any]:
        if plan is None:
            return {
                "status": "blocked",
                "diagnostics": [
                    {
                        "code": "agent.cv.industrial.context_missing",
                        "message": "Industrial plan context is missing.",
                        "severity": "error",
                    }
                ],
            }
        diagnostics = validate_industrial_plan(plan, raise_on_error=False)
        return {
            "status": (
                "ok"
                if not any(item.severity == "error" for item in diagnostics)
                else "invalid"
            ),
            "diagnostics": [item.to_dict() for item in diagnostics],
        }

    def explain_spatial_contract(
        self,
        plan: IndustrialCvPlan | None,
    ) -> dict[str, Any]:
        if plan is None:
            return {
                "status": "blocked",
                "spatial_contract": {
                    "source_space": "",
                    "target_space": "world_mm",
                    "calibration_ref": None,
                    "transform_ref": None,
                    "metric_valid": False,
                },
                "diagnostics": [
                    {
                        "code": "agent.cv.industrial.context_missing",
                        "message": "Industrial plan context is missing.",
                        "severity": "error",
                    }
                ],
            }
        spatial = plan.spatial
        payload = spatial.to_dict()
        transform_ref = None
        if payload.get("world_transform"):
            transform_ref = "world_transform"
        elif payload.get("mm_per_pixel"):
            transform_ref = "mm_per_pixel"
        return {
            "status": "ok" if spatial.has_world_units() else "missing_metric_contract",
            "spatial_contract": {
                "source_space": spatial.source_space,
                "target_space": "world_mm",
                "calibration_ref": payload.get("metadata", {}).get("calibration_ref"),
                "transform_ref": transform_ref,
                "metric_valid": spatial.has_world_units(),
                "mm_per_pixel": payload.get("mm_per_pixel"),
                "has_world_transform": bool(payload.get("world_transform")),
            },
            "diagnostics": [],
        }

    def summarize_run(self, run: IndustrialCvRun | None) -> dict[str, Any]:
        if run is None:
            return _empty_run_summary()
        measurements: list[dict[str, Any]] = []
        decisions: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        for action_id, output in dict(run.outputs or {}).items():
            industrial = dict(dict(output or {}).get("data", {}) or {}).get(
                "industrial"
            )
            if isinstance(industrial, dict):
                for row in industrial.get("measurements", []) or []:
                    if isinstance(row, dict):
                        measurements.append(row)
                for row in industrial.get("decisions", []) or []:
                    if isinstance(row, dict):
                        decisions.append(row)
                for row in industrial.get("artifacts", []) or []:
                    if isinstance(row, dict):
                        artifacts.append({"action_id": action_id, **_artifact_ref(row)})
            for key, artifact in dict(
                dict(output or {}).get("artifacts", {}) or {}
            ).items():
                if isinstance(artifact, dict):
                    artifacts.append(
                        {
                            "action_id": action_id,
                            "artifact_key": key,
                            **_artifact_ref(artifact),
                        }
                    )
        passed = sum(1 for item in decisions if item.get("passed") is True)
        failed = sum(1 for item in decisions if item.get("passed") is False)
        markup = map_industrial_run_to_markup_refs(
            run,
            artifact_refs=dict(run.artifact_refs or {}),
        ).to_dict()
        return {
            "status": str(run.status or ""),
            "measurement_summary": {
                "count": len(measurements),
                "kinds": sorted(
                    {
                        str(item.get("kind") or "")
                        for item in measurements
                        if item.get("kind")
                    }
                ),
                "measurement_ids": [
                    str(item.get("measurement_id") or "")
                    for item in measurements
                    if item.get("measurement_id")
                ],
            },
            "tolerance_summary": {
                "count": len(decisions),
                "passed": passed,
                "failed": failed,
                "statuses": sorted(
                    {
                        str(item.get("status") or "")
                        for item in decisions
                        if item.get("status")
                    }
                ),
            },
            "diagnostic_codes": [item.code for item in run.diagnostics],
            "artifacts": artifacts,
            "markup": {
                "type_catalog_id": markup["type_catalog_id"],
                "type_namespace": markup["type_namespace"],
                "markup_refs_ref": dict(run.artifact_refs or {}).get("markup_refs", ""),
                "candidate_count": markup["summary"]["candidate_count"],
                "by_evidence_kind": dict(markup["summary"]["by_evidence_kind"]),
            },
        }


def _empty_run_summary() -> dict[str, Any]:
    return {
        "status": "idle",
        "measurement_summary": {"count": 0, "kinds": [], "measurement_ids": []},
        "tolerance_summary": {"count": 0, "passed": 0, "failed": 0, "statuses": []},
        "diagnostic_codes": [],
        "artifacts": [],
        "markup": {
            "type_catalog_id": INDUSTRIAL_MARKUP_CATALOG.catalog_id,
            "type_namespace": INDUSTRIAL_MARKUP_CATALOG.type_namespace,
            "markup_refs_ref": "",
            "candidate_count": 0,
            "by_evidence_kind": {},
        },
    }


def _task_card_payload(payload: Mapping[str, Any]) -> object | None:
    for key in (
        "task_card",
        "industrial_task_card",
        "task",
        "task_intent",
    ):
        if key in payload and payload.get(key) not in (None, ""):
            return payload.get(key)
    return None


def _preset_selection_query(payload: Mapping[str, Any]) -> tuple[str, str]:
    preset_query = str(payload.get("preset_query") or "").strip()
    if preset_query:
        return preset_query, "preset_query"
    natural_language_task = str(payload.get("natural_language_task") or "").strip()
    if natural_language_task:
        return natural_language_task, "natural_language_task"
    return "", "task_card"


def _task_card_plan_diagnostics(
    task_card: IndustrialTaskCard | None,
    plan: IndustrialCvPlan,
) -> tuple[dict[str, Any], ...]:
    if task_card is None:
        return ()

    diagnostics: list[dict[str, Any]] = []
    plan_source_refs = sorted(
        {
            str(action.source_ref or "").strip()
            for action in plan.actions
            if str(action.source_ref or "").strip()
        }
    )
    if plan_source_refs and task_card.source_ref not in plan_source_refs:
        diagnostics.append(
            {
                "code": ("agent.cv.industrial.task_card_plan_source_mismatch"),
                "message": (
                    "Industrial task card source_ref is not used by the draft " "plan."
                ),
                "severity": "warning",
                "task_source_ref": task_card.source_ref,
                "plan_source_refs": plan_source_refs,
            }
        )

    metric_units = {
        "mm",
        "millimeter",
        "millimeters",
        "millimetre",
        "millimetres",
        "world_mm",
    }
    if (
        task_card.measurement_units.lower() in metric_units
        and not task_card.spatial.has_world_units()
        and not plan.spatial.has_world_units()
    ):
        diagnostics.append(
            {
                "code": (
                    "agent.cv.industrial."
                    "task_card_metric_spatial_contract_missing"
                ),
                "message": (
                    "Industrial task requests metric measurements, but neither "
                    "the task card nor the draft plan defines a metric spatial "
                    "contract."
                ),
                "severity": "warning",
                "measurement_units": task_card.measurement_units,
            }
        )
    return tuple(diagnostics)


def _measurement_explanation(
    summary: dict[str, Any],
    run: IndustrialCvRun | None,
) -> dict[str, Any]:
    if run is None:
        return _missing_run_payload("Industrial run context is missing.")
    return {
        "status": "ok",
        "measurement_summary": dict(summary.get("measurement_summary", {}) or {}),
        "diagnostic_codes": list(summary.get("diagnostic_codes", []) or []),
    }


def _tolerance_explanation(
    summary: dict[str, Any],
    run: IndustrialCvRun | None,
) -> dict[str, Any]:
    if run is None:
        return _missing_run_payload("Industrial run context is missing.")
    return {
        "status": "ok",
        "tolerance_summary": dict(summary.get("tolerance_summary", {}) or {}),
        "diagnostic_codes": list(summary.get("diagnostic_codes", []) or []),
    }


def _missing_run_payload(message: str) -> dict[str, Any]:
    return {
        "status": "blocked",
        "diagnostics": [
            {
                "code": "agent.cv.industrial.context_missing",
                "message": message,
                "severity": "error",
            }
        ],
    }


def _invalid_draft_outcome(
    kind: str,
    code: str,
    message: str,
) -> CVModeAgentOutcome:
    return CVModeAgentOutcome(
        status="failed",
        payload={"kind": kind},
        diagnostics=(
            {
                "code": code,
                "message": message,
                "severity": "error",
            },
        ),
    )


def _industrial_preset_error_outcome(
    kind: str,
    error: IndustrialPresetBuildError,
) -> CVModeAgentOutcome:
    return CVModeAgentOutcome(
        status="failed",
        payload={
            "kind": kind,
            "preset_error_code": error.code,
            "preset_error_details": dict(error.details),
        },
        diagnostics=(
            {
                "code": "agent.cv.industrial.preset_build_failed",
                "message": str(error),
                "severity": "error",
                "preset_error_code": error.code,
                "details": dict(error.details),
            },
        ),
    )


def _invalid_preset_mapping_option(options: Mapping[str, Any]) -> str:
    for key in ("tolerance", "params"):
        value = options.get(key)
        if value not in (None, "") and not isinstance(value, Mapping):
            return key
    return ""


def _preset_units(value: object) -> str:
    units = str(value or "").strip().lower()
    if units in {
        "mm",
        "millimeter",
        "millimeters",
        "millimetre",
        "millimetres",
        "world_mm",
    }:
        return "mm"
    if units in {"pixel", "pixels", "image_px"}:
        return "px"
    return units


def _stable_payload_hash(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _workflow_not_ready_outcome(
    kind: str,
    workflow: dict[str, Any],
) -> CVModeAgentOutcome:
    reason = str(workflow.get("blocked_reason") or INDUSTRIAL_WORKFLOW_BLOCKED_REASON)
    return CVModeAgentOutcome(
        status="blocked",
        payload={
            "kind": kind,
            "workflow": dict(workflow),
            "blocked_reason": reason,
        },
        diagnostics=(
            {
                "code": "agent.cv.industrial.workflow_not_ready",
                "message": (
                    "Industrial CV full workflow is not ready; "
                    f"{kind} is blocked while {reason}."
                ),
                "severity": "error",
                "details": {
                    "cv_mode": AppMode.INDUSTRIAL.value,
                    "blocked_reason": reason,
                    "maturity": str(workflow.get("maturity") or ""),
                    "workflow_ready": bool(workflow.get("workflow_ready")),
                },
            },
        ),
    )


def _attach_markup_refs_ref_to_promotion_patch(
    patch: dict[str, Any],
    run: IndustrialCvRun,
    payload: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        dict(run.artifact_refs or {}).get("markup_refs")
        or payload.get("markup_refs_ref")
        or payload.get("mode_package_ref")
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    for operation in list(patch.get("operations") or []):
        if not isinstance(operation, dict):
            continue
        target = operation.get("payload")
        if not isinstance(target, dict):
            raise ValueError(
                "Industrial canonical markup apply operation payload must be an object."
            )
        properties = target.get("properties")
        if not isinstance(properties, dict):
            properties = {}
            target["properties"] = properties
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = markup_refs_ref


def _coerce_run(
    run: IndustrialCvRun | dict[str, Any] | None,
) -> IndustrialCvRun | None:
    if run is None:
        return None
    if isinstance(run, IndustrialCvRun):
        return run
    if isinstance(run, dict):
        return IndustrialCvRun.from_dict(dict(run))
    raise TypeError(
        "Industrial agent run context must be an IndustrialCvRun or mapping."
    )


def _markup_package_for_run(run: IndustrialCvRun) -> IndustrialMarkupRefPackage:
    package = map_industrial_run_to_markup_refs(
        run,
        artifact_refs=dict(run.artifact_refs or {}),
    )
    if package.run_id != run.run_id:
        raise ValueError(
            "Industrial agent markup_refs run_id does not match current run."
        )
    if package.plan_id != run.plan_id:
        raise ValueError(
            "Industrial agent markup_refs plan_id does not match current run."
        )
    candidate_ids = [
        ref.markup_candidate_id
        for ref in package.refs
        if str(ref.markup_candidate_id or "").strip()
    ]
    duplicate_ids = sorted(
        candidate_id
        for candidate_id in set(candidate_ids)
        if candidate_ids.count(candidate_id) > 1
    )
    if duplicate_ids:
        raise ValueError(
            "Industrial agent markup_refs contain duplicate markup_candidate_id: "
            + ", ".join(duplicate_ids)
        )
    return package


def _markup_ref_for_candidate(
    run: IndustrialCvRun,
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
    draft: IndustrialExportManifest,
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
            "code": "agent.cv.industrial.export_invalid",
            "message": (
                "Industrial evidence manifest is missing required fields: "
                + ", ".join(missing)
                + "."
            ),
            "severity": "error",
            "details": {"missing_fields": missing},
        }
    if not draft.artifacts:
        return {
            "code": "agent.cv.industrial.export_invalid",
            "message": "Industrial evidence manifest must include at least one artifact.",
            "severity": "error",
        }
    if draft.review_required and not (
        draft.review_decision_ref or draft.review_decision_refs
    ):
        return {
            "code": "agent.cv.industrial.review_required",
            "message": (
                "Industrial evidence manifest requires accepted candidate decision "
                "refs before it can be used."
            ),
            "severity": "error",
        }
    return None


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
            "message": "Industrial CV draft action requires expected_context_revision.",
            "severity": "error",
            "details": {"actual_context_revision": actual},
        }
    if expected and actual and expected != actual:
        return {
            "code": "agent.cv.context_stale",
            "message": "Industrial plan context revision is stale.",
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


def _step_types(plan: IndustrialCvPlan | None) -> list[str]:
    if plan is None:
        return []
    return [
        str(step.step_type or "") for action in plan.actions for step in action.steps
    ]


def _action_types(plan: IndustrialCvPlan | None) -> list[str]:
    if plan is None:
        return []
    return [str(action.action_type or "") for action in plan.actions]


def _source_refs(plan: IndustrialCvPlan | None) -> list[str]:
    if plan is None:
        return []
    refs = [
        str(action.source_ref or "") for action in plan.actions if action.source_ref
    ]
    return sorted(dict.fromkeys(refs))


def _terminal_export_types(
    plan: IndustrialCvPlan | None,
    run: IndustrialCvRun | None,
) -> list[str]:
    values: list[str] = []
    if plan is not None:
        for action in plan.actions:
            for step in action.steps:
                if step.step_type == "export_vector":
                    values.append(str(step.params.get("format") or "svg"))
                elif step.step_type == "export_gcode_basic":
                    values.append("gcode_basic")
    if run is not None:
        for output in dict(run.outputs or {}).values():
            for artifact in dict(
                dict(output or {}).get("artifacts", {}) or {}
            ).values():
                if isinstance(artifact, dict):
                    fmt = str(artifact.get("format") or "").strip()
                    dialect = str(artifact.get("dialect") or "").strip()
                    if fmt == "gcode" and dialect:
                        values.append(dialect)
                    elif fmt:
                        values.append(fmt)
    return sorted(dict.fromkeys(values))


def _evidence_refs(run: IndustrialCvRun | None) -> list[dict[str, Any]]:
    if run is None:
        return []
    refs: list[dict[str, Any]] = []
    for item in run.inputs:
        refs.append(
            {
                "source_ref": str(item.get("source_ref") or ""),
                "content_hash": str(item.get("content_hash") or ""),
            }
        )
    return refs


def _artifact_ref(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_role": str(artifact.get("artifact_role") or ""),
        "type": str(artifact.get("type") or ""),
        "path": str(artifact.get("path") or ""),
        "format": str(artifact.get("format") or ""),
        "media_type": str(artifact.get("media_type") or ""),
        "units": str(artifact.get("units") or ""),
        "contour_count": artifact.get("contour_count"),
    }


def _snapshot_warnings(
    plan: IndustrialCvPlan | None,
    run: IndustrialCvRun | None,
) -> list[str]:
    warnings: list[str] = [INDUSTRIAL_WORKFLOW_BLOCKED_REASON]
    if plan is not None and not plan.spatial.has_world_units():
        warnings.append("metric_spatial_contract_missing")
    if run is not None and run.status in {"failed", "decision_failed"}:
        warnings.append(f"run_status_{run.status}")
    return warnings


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
