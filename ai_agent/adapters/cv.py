"""CV agent facade: route actions to state, mode and authored-graph owners."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from screen_selector.cv.methods.core.authoring import seed_new_operation_params
from ai_agent.contracts import ActionResult
from ai_agent.contracts import ActionSpec
from ai_agent.contracts import ActionStatus
from typing import Any
from ai_agent.application.cv_method_advisory import CVMethodAdvisory
from ai_agent.adapters.cv_method_parameters import CVMethodParameterActions
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_pipeline_authoring import (
    REVIEW_PIPELINE_CODE, build_step, code_receipt, describe_steps, execution_runtime,
    find_step, patch_step_params, publish_node_code, publish_step_code,
)
from ai_agent.adapters.cv_practice import open_practice, practice_context
from ai_agent.adapters.cv_method_catalog import CVRegistryMethodCatalog
from typing import Mapping
from ai_agent.application.cv_method_advisory import MethodAdvisoryError
from ai_agent.application.cv_method_advisory import MethodComparisonRequest
from ai_agent.application.cv_method_advisory import MethodSuggestionRequest
from pathlib import Path
from ai_agent.adapters.cv_payloads import _failed
from ai_agent.application.cv_method_advisory import clamp_limit
from datetime import datetime
import hashlib
import inspect
import json
from PySide6.QtCore import QCoreApplication
from ai_agent.adapters.cv_action_kinds import (
    CV_APPLY_CROSS_MODE_PARAM_PATCH_ACTION,
    CV_APPLY_PARAM_PATCH_ACTION,
    CV_COMPARE_METHODS_ACTION,
    CV_CREATE_GRAPH_DRAFT_ACTION,
    CV_CREATE_PIPELINE_DRAFT_ACTION,
    CV_EXPLAIN_CURRENT_STATE_ACTION,
    CV_EXPLAIN_EDGE_PAYLOAD_ACTION,
    CV_EXPLAIN_GRAPH_VALIDATION_ACTION,
    CV_EXPLAIN_METHOD_ACTION,
    CV_EXPLAIN_NODE_PAYLOAD_ACTION,
    CV_EXPLAIN_PIPELINE_ACTION,
    CV_EXPLAIN_RESULT_ARTIFACTS_ACTION,
    CV_EXPORT_REPRO_BUNDLE_ACTION,
    CV_INSERT_SNIPPET_ACTION,
    CV_INSPECT_GRAPH_ACTION,
    CV_LIST_SNIPPETS_ACTION,
    CV_PATCH_GRAPH_SPEC_ACTION,
    CV_PATCH_PIPELINE_SPEC_ACTION,
    CV_PREVIEW_AUTO_TUNE_ACTION,
    CV_REPAIR_GRAPH_ACTION,
    CV_SAVE_SNIPPET_ACTION,
    CV_SUGGEST_METHOD_ACTION,
    CV_SUMMARIZE_RUNTIME_TRACE_ACTION,
    CV_VALIDATE_PIPELINE_ACTION,
)
from ai_agent.adapters.cv_display import (
    _auto_tune_preview_message,
    _cv_repro_bundle_message,
    _graph_draft_message,
    _graph_patch_message,
    _graph_repair_message,
    _graph_snippet_message,
    _graph_validation_message,
    _method_comparison_message,
    _method_message,
    _method_suggestion_message,
    _pipeline_draft_message,
    _pipeline_message,
    _pipeline_patch_message,
    _pipeline_validation_message,
    _result_artifacts_message,
    _runtime_trace_message,
    _save_snippet_message,
    _snippet_catalog_message,
    _state_message,
    build_cv_context_chips,
)
from ai_agent.adapters.cv_modes.actions import (
    CVModeActions,
)
from ai_agent.adapters.cv_modes.context import (
    _is_cv_mode_action,
    _sequence_action_context_guard,
)
from ai_agent.adapters.cv_payloads import (
    _mapping,
)
from ai_agent.adapters.cv_state import (
    _cv_program_runtime_summary,
    build_cv_state_snapshot,
)

import logging

logger = logging.getLogger(__name__)


class CVAgentAdapter:
    """Compose CV-owned operations, parameter actions and preview authority.

    Method algorithms, typed parameter definitions and editor state stay with CV.
    Independent transaction and parameter responsibilities have dedicated owners.
    """

    key = "cv"
    competence = "cv"

    def __init__(
        self,
        cv_controller: object,
        *,
        provider_registry: object | None = None,
    ) -> None:
        if cv_controller is None:
            raise ValueError("CVAgentAdapter requires cv_controller")
        self.cv = cv_controller
        self._previews = CVPreviewTransactions()
        self.mode_actions = CVModeActions(self.cv, provider_registry=provider_registry,
                                         previews=self._previews)
        self.method_parameters = CVMethodParameterActions(self.cv, self._previews)
        from .cv_workflow import CVWorkflowActions
        self.workflow = CVWorkflowActions(self.cv, self._previews)
        from .cv_current_publication import CVCurrentPublicationActions
        self.current_publication = CVCurrentPublicationActions(self.cv, self.workflow)
        from .cv_sequence import CVSequenceActions
        self.sequence = CVSequenceActions(self.cv, self._previews, self.workflow)

    def cancel_owned_run(self, job_id: str) -> bool:
        """Host-only task stop; never cancel another panel's CV work."""
        return self.workflow.cancel_owned_run(job_id)

    def cancel_owned_sequence_run(self, job_id: str) -> bool:
        return self.sequence.cancel_owned_run(job_id)

    def cancel_owned_sequence_replay(self, job_id: str) -> bool:
        return self.sequence.replay.cancel(job_id)

    def cancel_owned_sequence_source_verification(self, job_id: str) -> bool:
        return self.sequence.source_verification.cancel_owned(job_id)

    def inspect_run_image(self, job_id: str, image_kind: str, parent):
        """Host-only image port; ToolSession owns consent and image budgets."""
        from .cv_run_images import inspect_run_image
        return inspect_run_image(self.cv, self.workflow._runs, self.workflow._run_still_current,
                                 job_id, image_kind, parent)

    def tool_output(self, kind: str, output: Mapping[str, Any]) -> dict[str, Any]:
        """Project the requested evidence once, without duplicate UI summaries."""
        if kind == CV_EXPLAIN_METHOD_ACTION and "method_parameters" in output:
            return {"method_parameters": output["method_parameters"], "practice": output.get("practice", {})}
        if kind == CV_EXPLAIN_CURRENT_STATE_ACTION and "cv_state" in output:
            state = dict(output["cv_state"])
            mode = dict(state.get("app_mode") or {})
            program = dict(state.get("program_runtime") or {})
            if program.get("mode_runtime") == mode:
                program.pop("mode_runtime")
                program["mode_runtime_ref"] = "cv_state.app_mode"
            # Static workflow descriptions belong to the UI/catalog. Keep all
            # dynamic readiness, errors, mode IDs and observed CV evidence.
            mode.pop("cv_mode_profile", None)
            mode.pop("selector_profile", None)
            program.pop("program_mode_profile", None)
            state.update(app_mode=mode, program_runtime=program)
            return {"cv_state": state, "projection": "runtime_state_without_ui_profiles"}
        if kind == CV_EXPLAIN_RESULT_ARTIFACTS_ACTION:
            return {"outputs": dict(output.get("outputs") or {}),
                    "metrics_keys": list(output.get("metrics_keys") or [])[:24],
                    "context_summary": dict(output.get("context_summary") or {}),
                    "projection": "counts_without_artifact_values"}
        if kind == CV_SUMMARIZE_RUNTIME_TRACE_ACTION:
            from screen_selector.cv.programmable.failure_evidence import project_trace_code_failures

            trace = dict(output.get("runtime_trace_summary") or {})
            rows = trace.get("last_steps")
            failures = project_trace_code_failures(rows[-8:] if isinstance(rows, (list, tuple)) else ())
            summary = {key: trace.get(key) for key in (
                "selection", "frame_index", "publication", "runtime_kind", "trace_len",
                "warning_steps", "issue_steps", "total_ms", "status_counts", "family_counts")}
            summary["last_steps"] = [
                {"id": _diagnostic_token(row.get("id"), fallback=""),
                 "status": _diagnostic_token(row.get("status") or row.get("runtime_state"), fallback="unknown")}
                for row in rows[-8:] if isinstance(row, Mapping)
            ] if isinstance(rows, (list, tuple)) else []
            return {"runtime_trace_summary": summary, "code_failures": failures[:16],
                    "projection": "trace_counts_and_step_ids"}
        return dict(output)

    def action_is_available(self, spec: ActionSpec) -> bool:
        from .cv_modes.projection import domain_action_available

        return domain_action_available(self.cv, spec.kind)

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        from .cv_current_publication import CURRENT_PUBLICATION_KINDS
        if spec.kind in CURRENT_PUBLICATION_KINDS:
            return self.current_publication.dispatch(request, spec, ActionStatus.PREVIEW)
        if spec.kind == REVIEW_PIPELINE_CODE:
            from .cv_pipeline_authoring import review_pipeline_code
            return review_pipeline_code(self, request, spec, ActionStatus.PREVIEW)
        if spec.kind.startswith("cv.sequence."):
            return self.sequence.dispatch(request, spec, ActionStatus.PREVIEW)
        if spec.kind == "cv.open_practice":
            return open_practice(self.cv, self._previews, request, spec, ActionStatus.PREVIEW)
        sequence_guard = _sequence_action_context_guard(
            self.cv,
            request,
            spec,
        )
        if sequence_guard is not None:
            return sequence_guard
        from .cv_workflow import CV_WORKFLOW_KINDS
        if spec.kind in CV_WORKFLOW_KINDS:
            return self.workflow.dispatch(request, spec, ActionStatus.PREVIEW)
        if _is_cv_mode_action(spec.kind):
            return self.mode_actions.dispatch(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_CURRENT_STATE_ACTION:
            return self._explain_current_state(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_METHOD_ACTION:
            return self._explain_method(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_PIPELINE_ACTION:
            return self._explain_pipeline(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_VALIDATE_PIPELINE_ACTION:
            return self._validate_pipeline(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_GRAPH_VALIDATION_ACTION:
            return self._explain_graph_validation(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_SUMMARIZE_RUNTIME_TRACE_ACTION:
            return self._summarize_runtime_trace(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_NODE_PAYLOAD_ACTION:
            return self._explain_node_payload(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_EDGE_PAYLOAD_ACTION:
            return self._explain_edge_payload(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_INSPECT_GRAPH_ACTION:
            return self._inspect_graph(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPLAIN_RESULT_ARTIFACTS_ACTION:
            return self._explain_result_artifacts(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_LIST_SNIPPETS_ACTION:
            return self._list_snippets(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_SUGGEST_METHOD_ACTION:
            return self._suggest_method(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_COMPARE_METHODS_ACTION:
            return self._compare_methods(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_PREVIEW_AUTO_TUNE_ACTION:
            return self._preview_auto_tune(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_CREATE_PIPELINE_DRAFT_ACTION:
            return self._create_pipeline_draft(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_PATCH_PIPELINE_SPEC_ACTION:
            return self._patch_pipeline_spec(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_REPAIR_GRAPH_ACTION:
            return self._repair_graph(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_CREATE_GRAPH_DRAFT_ACTION:
            return self._create_graph_draft(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_PATCH_GRAPH_SPEC_ACTION:
            return self._patch_graph_spec(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_INSERT_SNIPPET_ACTION:
            return self._insert_snippet(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_SAVE_SNIPPET_ACTION:
            return self._save_snippet(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_EXPORT_REPRO_BUNDLE_ACTION:
            return self._export_repro_bundle(request, spec, ActionStatus.PREVIEW)
        if spec.kind == CV_APPLY_PARAM_PATCH_ACTION:
            return self.method_parameters.dispatch(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CV_APPLY_CROSS_MODE_PARAM_PATCH_ACTION:
            return self.method_parameters.dispatch(
                request,
                spec,
                status=ActionStatus.PREVIEW,
                allow_cross_mode=True,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        from .cv_current_publication import CURRENT_PUBLICATION_KINDS
        if spec.kind in CURRENT_PUBLICATION_KINDS:
            return self.current_publication.dispatch(request, spec, ActionStatus.APPLIED)
        if spec.kind == REVIEW_PIPELINE_CODE:
            from .cv_pipeline_authoring import review_pipeline_code
            return review_pipeline_code(self, request, spec, ActionStatus.APPLIED)
        if spec.kind.startswith("cv.sequence."):
            return self.sequence.dispatch(request, spec, ActionStatus.APPLIED)
        if spec.kind == "cv.open_practice":
            return open_practice(self.cv, self._previews, request, spec, ActionStatus.APPLIED)
        sequence_guard = _sequence_action_context_guard(
            self.cv,
            request,
            spec,
        )
        if sequence_guard is not None:
            return sequence_guard
        from .cv_workflow import CV_WORKFLOW_KINDS
        if spec.kind in CV_WORKFLOW_KINDS:
            return self.workflow.dispatch(request, spec, ActionStatus.APPLIED)
        if _is_cv_mode_action(spec.kind):
            return self.mode_actions.dispatch(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_CURRENT_STATE_ACTION:
            return self._explain_current_state(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_METHOD_ACTION:
            return self._explain_method(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_PIPELINE_ACTION:
            return self._explain_pipeline(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_VALIDATE_PIPELINE_ACTION:
            return self._validate_pipeline(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_GRAPH_VALIDATION_ACTION:
            return self._explain_graph_validation(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_SUMMARIZE_RUNTIME_TRACE_ACTION:
            return self._summarize_runtime_trace(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_NODE_PAYLOAD_ACTION:
            return self._explain_node_payload(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_EDGE_PAYLOAD_ACTION:
            return self._explain_edge_payload(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_INSPECT_GRAPH_ACTION:
            return self._inspect_graph(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPLAIN_RESULT_ARTIFACTS_ACTION:
            return self._explain_result_artifacts(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_LIST_SNIPPETS_ACTION:
            return self._list_snippets(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_SUGGEST_METHOD_ACTION:
            return self._suggest_method(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_COMPARE_METHODS_ACTION:
            return self._compare_methods(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_PREVIEW_AUTO_TUNE_ACTION:
            return self._preview_auto_tune(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_CREATE_PIPELINE_DRAFT_ACTION:
            return self._create_pipeline_draft(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_PATCH_PIPELINE_SPEC_ACTION:
            return self._patch_pipeline_spec(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_REPAIR_GRAPH_ACTION:
            return self._repair_graph(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_CREATE_GRAPH_DRAFT_ACTION:
            return self._create_graph_draft(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_PATCH_GRAPH_SPEC_ACTION:
            return self._patch_graph_spec(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_INSERT_SNIPPET_ACTION:
            return self._insert_snippet(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_SAVE_SNIPPET_ACTION:
            return self._save_snippet(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_EXPORT_REPRO_BUNDLE_ACTION:
            return self._export_repro_bundle(request, spec, ActionStatus.APPLIED)
        if spec.kind == CV_APPLY_PARAM_PATCH_ACTION:
            return self.method_parameters.dispatch(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CV_APPLY_CROSS_MODE_PARAM_PATCH_ACTION:
            return self.method_parameters.dispatch(
                request,
                spec,
                status=ActionStatus.APPLIED,
                allow_cross_mode=True,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )


    def discard_preview_token(self, token: str) -> bool:
        return self._previews.discard_preview_token(token)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or "cv.revert")
        if kind.startswith("cv.sequence."):
            return self.sequence.revert(revert_token)
        if kind in {"cv.select_method", "cv.set_input_scope"}:
            return self.workflow.revert(revert_token)
        if kind == CV_APPLY_PARAM_PATCH_ACTION:
            return self.method_parameters.revert(revert_token)
        if kind == CV_APPLY_CROSS_MODE_PARAM_PATCH_ACTION:
            return self.method_parameters.revert(revert_token)
        if kind == CV_CREATE_PIPELINE_DRAFT_ACTION:
            return self._revert_pipeline_spec_action(
                revert_token, kind=CV_CREATE_PIPELINE_DRAFT_ACTION
            )
        if kind == CV_PATCH_PIPELINE_SPEC_ACTION:
            return self._revert_pipeline_spec_action(
                revert_token, kind=CV_PATCH_PIPELINE_SPEC_ACTION
            )
        if kind == REVIEW_PIPELINE_CODE:
            if "previous_graph_spec" in revert_token:
                return self._revert_graph_spec_action(revert_token, kind=kind)
            return self._revert_pipeline_spec_action(revert_token, kind=kind)
        if kind == CV_PATCH_GRAPH_SPEC_ACTION:
            return self._revert_graph_spec_action(
                revert_token, kind=CV_PATCH_GRAPH_SPEC_ACTION
            )
        if kind == CV_INSERT_SNIPPET_ACTION:
            return self._revert_graph_spec_action(
                revert_token, kind=CV_INSERT_SNIPPET_ACTION
            )
        if kind == CV_CREATE_GRAPH_DRAFT_ACTION:
            return self._revert_graph_spec_action(
                revert_token, kind=CV_CREATE_GRAPH_DRAFT_ACTION
            )
        if kind == CV_REPAIR_GRAPH_ACTION:
            return self._revert_graph_spec_action(
                revert_token, kind=CV_REPAIR_GRAPH_ACTION
            )
        if _is_cv_mode_action(kind):
            return self.mode_actions.revert(revert_token)
        return ActionResult.unsupported_action(
            kind=kind, competence=self.competence, adapter_key=self.key,
        )


    def _explain_current_state(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        state = build_cv_state_snapshot(self.cv)
        payload = {
            "cv_state": state,
            "context_chips": build_cv_context_chips(state),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_state_message(state),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple(state.get("warnings") or ()),
        )


    def _explain_method(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        parameters, error = self.method_parameters.describe(spec)
        if error is not None:
            return error
        state = build_cv_state_snapshot(self.cv)
        mode = _mapping(state.get("mode"))
        params = _mapping(state.get("method_params"))
        payload = {
            "cv_state": state,
            "method_parameters": parameters,
            "practice": practice_context(self.cv),
            "method_summary": {
                "mode": mode.get("current_mode"),
                "method": mode.get("method"),
                "ui_mode": mode.get("ui_mode"),
                "params_count": params.get("count"),
                "params": params.get("params"),
            },
            "context_chips": build_cv_context_chips(state),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_method_message(state),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple(state.get("warnings") or ()),
        )

    def _explain_pipeline(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        state = build_cv_state_snapshot(self.cv)
        pipeline = _mapping(state.get("pipeline"))
        payload = {
            "cv_state": state,
            "pipeline_summary": {
                "runtime_mode": pipeline.get("runtime_mode"),
                "linear_steps": pipeline.get("linear_steps"),
                "enabled_linear_steps": pipeline.get("enabled_linear_steps"),
                "linear_step_types": pipeline.get("linear_step_types"),
                "graph_nodes": pipeline.get("graph_nodes"),
                "graph_edges": pipeline.get("graph_edges"),
                "graph_node_types": pipeline.get("graph_node_types"),
            },
            "context_chips": build_cv_context_chips(state),
        }
        editor = getattr(self.cv, "pipeline_editor", None)
        if callable(getattr(editor, "get_spec", None)):
            payload["linear_step_parameters"] = describe_steps(editor.get_spec())
        payload["execution_runtime"] = execution_runtime(self.cv)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_pipeline_message(state),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple(state.get("warnings") or ()),
        )

    def _validate_pipeline(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        state = build_cv_state_snapshot(self.cv)
        pipeline_spec, error = _current_pipeline_spec(
            self.cv, spec, adapter_key=self.key
        )
        if error is not None:
            return error
        assert pipeline_spec is not None
        validation_summary, warnings = _build_pipeline_validation_summary(pipeline_spec)
        payload = {
            "cv_state": state,
            "pipeline_validation": validation_summary,
            "context_chips": build_cv_context_chips(state),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_pipeline_validation_message(validation_summary),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple([*tuple(state.get("warnings") or ()), *warnings]),
        )

    def _explain_graph_validation(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        state = build_cv_state_snapshot(self.cv)
        graph_summary, warnings, error = _build_graph_validation_summary(
            self.cv, spec, adapter_key=self.key
        )
        if error is not None:
            return error
        payload = {
            "cv_state": state,
            "graph_validation": graph_summary,
            "context_chips": build_cv_context_chips(state),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_graph_validation_message(graph_summary),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple([*tuple(state.get("warnings") or ()), *warnings]),
        )

    def _summarize_runtime_trace(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        state = build_cv_state_snapshot(self.cv)
        summary, warnings, error = _build_runtime_trace_summary(
            self.cv, spec, adapter_key=self.key
        )
        if error is not None:
            return error
        payload = {
            "cv_state": state,
            "runtime_trace_summary": summary,
            "context_chips": build_cv_context_chips(state),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_runtime_trace_message(summary),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            warnings=tuple([*tuple(state.get("warnings") or ()), *warnings]),
        )

    def _explain_node_payload(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        node_id = str(request.input_payload.get("node_id") or "").strip()
        payload, error = _build_node_payload_explanation(
            self.cv,
            node_id,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"CV node payload: {node_id}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_edge_payload(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        edge_id = str(request.input_payload.get("edge_id") or "").strip()
        payload, error = _build_edge_payload_explanation(
            self.cv,
            edge_id,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"CV edge payload: {edge_id}",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _inspect_graph(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_graph_inspection(
            self.cv,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                f"CV graph: nodes={len(payload['nodes'])}; "
                f"edges={len(payload['edges'])}; "
                f"compatible={str(payload['validation'].get('compatible')).lower()}."
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_result_artifacts(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_result_artifacts_summary(
            self.cv,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_result_artifacts_message(payload),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _list_snippets(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_snippet_catalog_summary(
            request,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_snippet_catalog_message(payload),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _suggest_method(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_method_suggestions(
            self.cv,
            request,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_method_suggestion_message(payload),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _compare_methods(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_method_comparison(
            self.cv,
            request,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_method_comparison_message(payload),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _preview_auto_tune(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error = _build_auto_tune_preview(
            self.cv,
            request,
            spec,
            adapter_key=self.key,
        )
        if error is not None:
            return error
        assert payload is not None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_auto_tune_preview_message(payload),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _create_pipeline_draft(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_pipeline_draft_payload(
                self.cv, request, spec, adapter_key=self.key
            ),
            owner=getattr(self.cv, "pipeline_editor", None),
        )
        if error is not None:
            return error
        assert resolved is not None
        payload = dict(resolved)
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_pipeline_draft_message(payload),
                preview_payload=payload,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_pipeline_apply(payload, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_pipeline_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.models import deserialize_pipeline_spec

            _apply_pipeline_editor_transition(
                editor,
                deserialize_pipeline_spec(payload["draft_pipeline_spec"]),
                panel=self.cv,
                previous_payload=payload["previous_pipeline_spec"],
                silent=False,
                mutation_operation=spec.kind,
                expected_authority_generation=payload.get(
                    "previous_pipeline_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.pipeline_draft_apply_failed")
            return _failed(
                spec,
                "agent.cv.pipeline_draft_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить CV pipeline draft: {exc}",
                ).format(exc=exc),
                payload,
            )
        output_payload = {
            key: value for key, value in payload.items() if key != "pipeline_validation"
        }
        output_payload["applied_preview_token_digest"] = (
            _preview_token_digest(preview_token)
        )
        output_payload["revert_token"] = {
            "kind": CV_CREATE_PIPELINE_DRAFT_ACTION,
            "adapter_key": self.key,
            "competence": spec.competence,
            "previous_pipeline_spec": payload["previous_pipeline_spec"],
            "applied_pipeline_spec": _serialize_current_pipeline_spec(editor),
            "applied_pipeline_authority_generation": (
                _pipeline_editor_authority_generation(editor)
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_pipeline_draft_message(payload),
            output_payload=output_payload,
        )

    def _patch_pipeline_spec(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_pipeline_patch_payload(
                self.cv, request, spec, adapter_key=self.key
            ),
            owner=getattr(self.cv, "pipeline_editor", None),
        )
        if error is not None:
            return error
        assert resolved is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_pipeline_patch_message(resolved),
                preview_payload=resolved,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_pipeline_apply(resolved, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_pipeline_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.models import deserialize_pipeline_spec

            _apply_pipeline_editor_transition(
                editor,
                deserialize_pipeline_spec(resolved["patched_pipeline_spec"]),
                panel=self.cv,
                previous_payload=resolved["previous_pipeline_spec"],
                silent=False,
                mutation_operation=spec.kind,
                expected_authority_generation=resolved.get(
                    "previous_pipeline_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.pipeline_patch_apply_failed")
            return _failed(
                spec,
                "agent.cv.pipeline_patch_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить CV pipeline patch: {exc}",
                ).format(exc=exc),
                resolved,
            )
        output_payload = {
            key: value
            for key, value in resolved.items()
            if key != "pipeline_validation"
        }
        output_payload["applied_preview_token_digest"] = (
            _preview_token_digest(preview_token)
        )
        output_payload["revert_token"] = {
            "kind": CV_PATCH_PIPELINE_SPEC_ACTION,
            "adapter_key": self.key,
            "competence": spec.competence,
            "previous_pipeline_spec": resolved["previous_pipeline_spec"],
            "applied_pipeline_spec": _serialize_current_pipeline_spec(editor),
            "applied_pipeline_authority_generation": (
                _pipeline_editor_authority_generation(editor)
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_pipeline_patch_message(resolved),
            output_payload=output_payload,
        )

    def _repair_graph(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_graph_repair_payload(
                self.cv, spec, adapter_key=self.key
            ),
        )
        if error is not None:
            return error
        assert resolved is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_graph_repair_message(resolved),
                preview_payload=resolved,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_graph_apply(resolved, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_graph_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec,
            )

            _apply_graph_editor_transition(
                editor,
                deserialize_graph_spec(resolved["repaired_graph_spec"]),
                previous_payload=resolved["previous_graph_spec"],
                mutation_operation=CV_REPAIR_GRAPH_ACTION,
                expected_authority_generation=resolved.get(
                    "previous_graph_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.graph_repair_apply_failed")
            return _failed(
                spec,
                "agent.cv.graph_repair_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить CV graph repair: {exc}",
                ).format(exc=exc),
                resolved,
            )
        output_payload = {
            key: value
            for key, value in resolved.items()
            if key not in {"before_graph_validation", "after_graph_validation"}
        }
        output_payload["applied_preview_token_digest"] = (
            _preview_token_digest(preview_token)
        )
        output_payload["revert_token"] = {
            "kind": CV_REPAIR_GRAPH_ACTION,
            "adapter_key": self.key,
            "competence": spec.competence,
            "previous_graph_spec": resolved["previous_graph_spec"],
            "applied_graph_spec": _serialize_current_graph_spec(editor),
            "applied_graph_authority_generation": (
                _graph_editor_authority_generation(editor)
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_graph_repair_message(resolved),
            output_payload=output_payload,
        )

    def _create_graph_draft(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            seed_metadata = self.sequence.graph_seed_metadata(request.input_payload)
        except (ValueError, RuntimeError, LookupError, TypeError) as exc:
            return self.sequence._blocked(spec, str(exc))
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_graph_draft_payload(
                self.cv, request, spec, adapter_key=self.key, node_metadata=seed_metadata
            ),
        )
        if error is not None:
            return error
        assert resolved is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_graph_draft_message(resolved),
                preview_payload=resolved,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_graph_apply(resolved, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_graph_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec,
            )

            _apply_graph_editor_transition(
                editor,
                deserialize_graph_spec(resolved["draft_graph_spec"]),
                previous_payload=resolved["previous_graph_spec"],
                mutation_operation=CV_CREATE_GRAPH_DRAFT_ACTION,
                expected_authority_generation=resolved.get(
                    "previous_graph_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.graph_draft_apply_failed")
            return _failed(
                spec,
                "agent.cv.graph_draft_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить CV graph draft: {exc}",
                ).format(exc=exc),
                resolved,
            )
        output_payload = {
            key: value
            for key, value in resolved.items()
            if key not in {"before_graph_validation", "after_graph_validation"}
        }
        output_payload["applied_preview_token_digest"] = (
            _preview_token_digest(preview_token)
        )
        output_payload["revert_token"] = {
            "kind": CV_CREATE_GRAPH_DRAFT_ACTION,
            "adapter_key": self.key,
            "competence": spec.competence,
            "previous_graph_spec": resolved["previous_graph_spec"],
            "applied_graph_spec": _serialize_current_graph_spec(editor),
            "applied_graph_authority_generation": (
                _graph_editor_authority_generation(editor)
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_graph_draft_message(resolved),
            output_payload=output_payload,
        )

    def _patch_graph_spec(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            seed_metadata = self.sequence.graph_seed_metadata(request.input_payload, patch=True)
        except (ValueError, RuntimeError, LookupError, TypeError) as exc:
            return self.sequence._blocked(spec, str(exc))
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_graph_patch_payload(
                self.cv, request, spec, adapter_key=self.key, node_metadata=seed_metadata
            ),
        )
        if error is not None:
            return error
        assert resolved is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_graph_patch_message(resolved),
                preview_payload=resolved,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_graph_apply(resolved, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_graph_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec,
            )

            from screen_selector.cv.panel.params import explicit_parameter_edit
            patched_spec = deserialize_graph_spec(resolved["patched_graph_spec"])
            with explicit_parameter_edit(self.cv):
                _apply_graph_editor_transition(
                    editor,
                    patched_spec,
                    previous_payload=resolved["previous_graph_spec"],
                    mutation_operation=CV_PATCH_GRAPH_SPEC_ACTION,
                    expected_authority_generation=resolved["previous_graph_authority_generation"],
                )
        except Exception as exc:
            logger.exception("agent.cv.graph_patch_apply_failed")
            return _failed(
                spec,
                "agent.cv.graph_patch_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить CV graph patch: {exc}",
                ).format(exc=exc),
                resolved,
            )
        output_payload = {
            key: value
            for key, value in resolved.items()
            if key not in {"before_graph_validation", "after_graph_validation"}
        }
        output_payload["applied_preview_token_digest"] = (
            _preview_token_digest(preview_token)
        )
        output_payload["revert_token"] = {
            "kind": CV_PATCH_GRAPH_SPEC_ACTION,
            "adapter_key": self.key,
            "competence": spec.competence,
            "previous_graph_spec": resolved["previous_graph_spec"],
            "applied_graph_spec": _serialize_current_graph_spec(editor),
            "applied_graph_authority_generation": (
                _graph_editor_authority_generation(editor)
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_graph_patch_message(resolved),
            output_payload=output_payload,
        )

    def _revert_graph_spec_action(
        self, revert_token: Mapping[str, Any], *, kind: str
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert CV graph action",
        )
        editor, editor_error = _current_graph_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        previous_graph_spec = revert_token.get("previous_graph_spec")
        applied_graph_spec = revert_token.get("applied_graph_spec")
        if not isinstance(previous_graph_spec, Mapping) or not isinstance(
            applied_graph_spec, Mapping
        ):
            logger.error("agent.cv.invalid_graph_spec_revert_token")
            return _failed(
                spec,
                "agent.cv.invalid_graph_spec_revert_token",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для CV graph action не содержит guarded previous/applied "
                    "GraphSpec.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec,
            )

            from screen_selector.cv.panel.params import explicit_parameter_edit
            with explicit_parameter_edit(self.cv):
                _apply_graph_editor_transition(
                    editor,
                    deserialize_graph_spec(previous_graph_spec),
                    previous_payload=applied_graph_spec,
                    mutation_operation=f"revert:{kind}",
                    expected_authority_generation=revert_token.get("applied_graph_authority_generation"),
                )
        except Exception as exc:
            logger.exception("agent.cv.graph_spec_revert_failed")
            return _failed(
                spec,
                "agent.cv.graph_spec_revert_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось откатить CV graph action: {exc}",
                ).format(exc=exc),
                {"revert_token": dict(revert_token or {})},
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "CV graph action откатан."),
            output_payload={
                "adapter_key": self.key,
                "context_summary": {
                    "reverted": True,
                    "nodes_after": (
                        len(list(getattr(editor.get_graph_spec(), "nodes", []) or []))
                        if callable(getattr(editor, "get_graph_spec", None))
                        else 0
                    ),
                },
            },
        )

    def _insert_snippet(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error, preview_token = self._previews.resolve(
            request,
            spec,
            status,
            lambda: _resolve_graph_snippet_payload(
                self.cv,
                request,
                spec,
                adapter_key=self.key,
            ),
        )
        if error is not None:
            return error
        assert resolved is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_graph_snippet_message(resolved),
                preview_payload=resolved,
                preview_token=preview_token,
                requires_confirmation=True,
            )
        validation_block = _block_invalid_graph_apply(resolved, spec)
        if validation_block is not None:
            return validation_block
        editor, editor_error = _current_graph_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec,
            )

            _apply_graph_editor_transition(
                editor,
                deserialize_graph_spec(resolved["patched_graph_spec"]),
                previous_payload=resolved["previous_graph_spec"],
                mutation_operation=CV_INSERT_SNIPPET_ACTION,
                expected_authority_generation=resolved.get(
                    "previous_graph_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.insert_snippet_apply_failed")
            return _failed(
                spec,
                "agent.cv.insert_snippet_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось вставить фрагмент графа обработки: {exc}",
                ).format(exc=exc),
                resolved,
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=_graph_snippet_message(resolved),
            output_payload={
                **resolved,
                "applied_preview_token_digest": _preview_token_digest(
                    preview_token
                ),
                "revert_token": {
                    "kind": CV_INSERT_SNIPPET_ACTION,
                    "adapter_key": self.key,
                    "competence": spec.competence,
                    "previous_graph_spec": resolved["previous_graph_spec"],
                    "applied_graph_spec": _serialize_current_graph_spec(editor),
                    "applied_graph_authority_generation": (
                        _graph_editor_authority_generation(editor)
                    ),
                },
            },
        )

    def _save_snippet(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        resolved, error, token = self._previews.resolve(
            request, spec, status,
            lambda: _resolve_save_snippet_payload(self.cv, request, spec, adapter_key=self.key),
            owner=getattr(self.cv, "pipeline_editor", None),
        )
        if error is not None:
            return error
        assert resolved is not None
        message = _save_snippet_message(resolved)
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=message,
                preview_payload=resolved,
                preview_token=token,
                requires_confirmation=True,
            )
        try:
            from screen_selector.cv.pipeline.method_graph_ui.user_snippets import (
                save_user_method_flow_snippet,
            )

            from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
                deserialize_clipboard_package,
            )

            record = save_user_method_flow_snippet(
                snippets_dir=resolved["snippets_dir"],
                snippet_id=resolved["snippet"]["snippet_id"],
                title=resolved["snippet"]["title"],
                description=resolved["snippet"]["description"],
                keywords=tuple(resolved["snippet"]["keywords"]),
                package=deserialize_clipboard_package(resolved["package"]),
                overwrite=bool(resolved["overwrite"]),
            )
        except Exception as exc:
            logger.exception("agent.cv.save_snippet_failed")
            return _failed(
                spec,
                "agent.cv.save_snippet_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось сохранить фрагмент графа обработки: {exc}",
                ).format(exc=exc),
                {
                    key: value
                    for key, value in resolved.items()
                    if key != "package_object"
                },
            )
        output_payload = {
            key: value for key, value in resolved.items() if key != "package_object"
        }
        output_payload["saved_path"] = str(record.path)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "фрагмент графа обработки сохранен: {snippet_id}.",
            ).format(snippet_id=record.snippet.snippet_id),
            output_payload=output_payload,
        )

    def _export_repro_bundle(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
    ) -> ActionResult:
        payload, error, token = self._previews.resolve(
            request, spec, status,
            lambda: _build_cv_repro_bundle_payload(self.cv, request, spec, adapter_key=self.key),
            owner=getattr(self.cv, "pipeline_editor", None),
        )
        if error is not None:
            return error
        assert payload is not None
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_cv_repro_bundle_message(payload),
                preview_payload=payload,
                preview_token=token,
                requires_confirmation=True,
            )
        try:
            created = _materialize_cv_repro_bundle(payload)
        except Exception as exc:
            logger.exception("agent.cv.repro_bundle_export_failed")
            return _failed(
                spec,
                "agent.cv.repro_bundle_export_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось экспортировать CV repro bundle: {exc}",
                ).format(exc=exc),
                {
                    "adapter_key": self.key,
                    "export_root": payload.get("export_root"),
                    "bundle_name": payload.get("bundle_name"),
                },
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV metadata repro bundle экспортирован.",
            ),
            output_payload={
                **payload,
                **created,
            },
        )

    def _revert_pipeline_spec_action(
        self, revert_token: Mapping[str, Any], *, kind: str
    ) -> ActionResult:
        spec = ActionSpec(
            kind=kind,
            competence=self.competence,
            title="Revert CV pipeline action",
        )
        editor, editor_error = _current_pipeline_editor(
            self.cv, spec, adapter_key=self.key
        )
        if editor_error is not None:
            return editor_error
        previous_pipeline_spec = revert_token.get("previous_pipeline_spec")
        applied_pipeline_spec = revert_token.get("applied_pipeline_spec")
        if not isinstance(previous_pipeline_spec, Mapping) or not isinstance(
            applied_pipeline_spec, Mapping
        ):
            logger.error("agent.cv.invalid_pipeline_spec_revert_token")
            return _failed(
                spec,
                "agent.cv.invalid_pipeline_spec_revert_token",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для CV pipeline action не содержит guarded "
                    "previous/applied PipelineSpec.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        try:
            from screen_selector.cv.pipeline.models import deserialize_pipeline_spec

            _apply_pipeline_editor_transition(
                editor,
                deserialize_pipeline_spec(previous_pipeline_spec),
                panel=self.cv,
                previous_payload=applied_pipeline_spec,
                silent=False,
                mutation_operation=f"revert:{kind}",
                expected_authority_generation=revert_token.get(
                    "applied_pipeline_authority_generation"
                ),
            )
        except Exception as exc:
            logger.exception("agent.cv.pipeline_spec_revert_failed")
            return _failed(
                spec,
                "agent.cv.pipeline_spec_revert_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось откатить CV pipeline action: {exc}",
                ).format(exc=exc),
                {"revert_token": dict(revert_token or {})},
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "CV pipeline action откатан."),
            output_payload={
                "adapter_key": self.key,
                "context_summary": {
                    "reverted": True,
                    "steps_after": (
                        len(list(getattr(editor.get_spec(), "steps", []) or []))
                        if callable(getattr(editor, "get_spec", None))
                        else 0
                    ),
                },
            },
        )


def _current_pipeline_spec(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
):
    editor = getattr(cv, "pipeline_editor", None)
    if editor is None:
        logger.error("agent.cv.pipeline_editor_missing")
        return None, _failed(
            spec,
            "agent.cv.pipeline_editor_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "Панель компьютерного зрения не содержит pipeline_editor.",
            ),
            {"adapter_key": adapter_key},
        )
    getter = getattr(editor, "get_spec", None)
    if not callable(getter):
        logger.error("agent.cv.pipeline_get_spec_api_unavailable")
        return None, _failed(
            spec,
            "agent.cv.pipeline_get_spec_api_unavailable",
            QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline editor не предоставляет get_spec().",
            ),
            {"adapter_key": adapter_key},
        )
    try:
        raw_spec = getter()
    except Exception as exc:
        logger.exception("agent.cv.pipeline_get_spec_failed")
        return None, _failed(
            spec,
            "agent.cv.pipeline_get_spec_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить PipelineSpec: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.pipeline.models import canonicalize_pipeline_spec

        return canonicalize_pipeline_spec(raw_spec), None
    except Exception as exc:
        logger.exception("agent.cv.pipeline_canonicalization_failed")
        return None, _failed(
            spec,
            "agent.cv.pipeline_canonicalization_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось canonicalize PipelineSpec: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _current_pipeline_editor(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
):
    editor = getattr(cv, "pipeline_editor", None)
    if editor is None:
        logger.error("agent.cv.pipeline_editor_missing")
        return None, _failed(
            spec,
            "agent.cv.pipeline_editor_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "Панель компьютерного зрения не содержит pipeline_editor.",
            ),
            {"adapter_key": adapter_key},
        )
    if (
        not callable(getattr(editor, "get_spec", None))
        or not callable(getattr(editor, "apply_spec_transition", None))
        or not callable(
            getattr(editor, "get_pipeline_authority_generation", None)
        )
    ):
        logger.error("agent.cv.pipeline_edit_api_unavailable")
        return None, _failed(
            spec,
            "agent.cv.pipeline_edit_api_unavailable",
            QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline editor не предоставляет guarded "
                "get_spec()/apply_spec_transition()/get_pipeline_authority_generation().",
            ),
            {"adapter_key": adapter_key},
        )
    return editor, None


def _apply_pipeline_editor_transition(
    editor: object,
    new_spec: object,
    *,
    panel: object,
    previous_payload: Mapping[str, Any],
    silent: bool,
    mutation_operation: str = "agent_pipeline_mutation",
    expected_authority_generation: int | None = None,
) -> None:
    from screen_selector.cv.pipeline.models import (
        deserialize_pipeline_spec,
        pipeline_spec_semantic_digest,
    )

    previous = deserialize_pipeline_spec(previous_payload)
    normalized_operation = str(
        mutation_operation or "agent_pipeline_mutation"
    ).strip()
    operation_kind = (
        normalized_operation.removeprefix("revert:")
        if normalized_operation.startswith("revert:")
        else normalized_operation
    )
    identity_policy = (
        "replace"
        if operation_kind == CV_CREATE_PIPELINE_DRAFT_ACTION
        else "preserve"
    )
    transition = getattr(editor, "apply_spec_transition", None)
    if callable(transition):
        transition_kwargs = {
            "expected_spec_id": previous.spec_id,
            "expected_revision": previous.revision,
            "expected_semantic_digest": pipeline_spec_semantic_digest(previous),
            "silent": silent,
        }
        try:
            parameters = tuple(inspect.signature(transition).parameters.values())
            supports_kwargs = any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            parameter_names = {parameter.name for parameter in parameters}
            supports_mutation_operation = (
                supports_kwargs or "mutation_operation" in parameter_names
            )
            supports_identity_policy = (
                supports_kwargs
                or "mutation_identity_policy" in parameter_names
            )
            supports_authority_generation = (
                supports_kwargs
                or "expected_authority_generation" in parameter_names
            )
        except (TypeError, ValueError):
            supports_mutation_operation = False
            supports_identity_policy = False
            supports_authority_generation = False
        if supports_mutation_operation:
            transition_kwargs["mutation_operation"] = normalized_operation
        if supports_identity_policy:
            transition_kwargs["mutation_identity_policy"] = identity_policy
        if expected_authority_generation is not None:
            if not supports_authority_generation:
                raise RuntimeError(
                    "Pipeline editor cannot enforce authority generation."
                )
            transition_kwargs["expected_authority_generation"] = int(
                expected_authority_generation
            )
        from screen_selector.cv.panel.params import explicit_parameter_edit

        # A reviewed mutation is an explicit edit. Its changed signal must not
        # launch an automatic job before the task records the owner revision.
        with explicit_parameter_edit(panel):
            transition(new_spec, **transition_kwargs)
        return
    raise RuntimeError(
        "Pipeline editor does not provide guarded apply_spec_transition()."
    )


def _serialize_current_pipeline_spec(editor: object) -> dict[str, Any]:
    from screen_selector.cv.pipeline.models import serialize_pipeline_spec

    return serialize_pipeline_spec(editor.get_spec())


def _apply_graph_editor_transition(
    editor: object,
    new_spec: object,
    *,
    previous_payload: Mapping[str, Any],
    mutation_operation: str = "agent_graph_mutation",
    expected_authority_generation: int | None = None,
) -> None:
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        deserialize_graph_spec,
        graph_spec_semantic_digest,
    )

    previous = deserialize_graph_spec(previous_payload)
    normalized_operation = str(
        mutation_operation or "agent_graph_mutation"
    ).strip()
    operation_kind = (
        normalized_operation.removeprefix("revert:")
        if normalized_operation.startswith("revert:")
        else normalized_operation
    )
    identity_policy = (
        "replace"
        if operation_kind == CV_CREATE_GRAPH_DRAFT_ACTION
        else "preserve"
    )
    transition = getattr(editor, "apply_graph_spec_transition", None)
    if callable(transition):
        transition_kwargs = {
            "expected_spec_id": previous.spec_id,
            "expected_revision": previous.revision,
            "expected_semantic_digest": graph_spec_semantic_digest(previous),
        }
        try:
            parameters = tuple(inspect.signature(transition).parameters.values())
            supports_kwargs = any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            parameter_names = {parameter.name for parameter in parameters}
            supports_mutation_operation = (
                supports_kwargs or "mutation_operation" in parameter_names
            )
            supports_identity_policy = (
                supports_kwargs
                or "mutation_identity_policy" in parameter_names
            )
            supports_authority_generation = (
                supports_kwargs
                or "expected_authority_generation" in parameter_names
            )
        except (TypeError, ValueError):
            supports_mutation_operation = False
            supports_identity_policy = False
            supports_authority_generation = False
        if supports_mutation_operation:
            transition_kwargs["mutation_operation"] = normalized_operation
        if supports_identity_policy:
            transition_kwargs["mutation_identity_policy"] = identity_policy
        if expected_authority_generation is not None:
            if not supports_authority_generation:
                raise RuntimeError(
                    "Graph editor cannot enforce authority generation."
                )
            transition_kwargs["expected_authority_generation"] = int(
                expected_authority_generation
            )
        transition(new_spec, **transition_kwargs)
        return
    raise RuntimeError(
        "Graph editor does not provide guarded apply_graph_spec_transition()."
    )


def _serialize_current_graph_spec(editor: object) -> dict[str, Any]:
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        serialize_graph_spec,
    )

    return serialize_graph_spec(editor.get_graph_spec())


def _build_pipeline_validation_summary(spec) -> tuple[dict[str, Any], list[str]]:
    from screen_selector.cv.pipeline.compatibility import analyze_pipeline_spec

    reports = analyze_pipeline_spec(spec)
    errors: list[str] = []
    warnings: list[str] = []
    steps: list[dict[str, Any]] = []
    enabled_count = 0
    invalid_count = 0
    warning_step_count = 0
    for step in list(getattr(spec, "steps", []) or []):
        step_id = str(getattr(step, "id", "") or "")
        report = reports.get(step_id)
        step_issues = (
            list(getattr(report, "issues", []) or []) if report is not None else []
        )
        step_warnings = (
            list(getattr(report, "warnings", []) or []) if report is not None else []
        )
        compatible = (
            bool(getattr(report, "compatible", False)) if report is not None else False
        )
        enabled = bool(getattr(step, "enabled", True))
        if enabled:
            enabled_count += 1
        if enabled and not compatible:
            invalid_count += 1
        if enabled and step_warnings:
            warning_step_count += 1
        errors.extend(f"{getattr(step, 'type', '')}: {item}" for item in step_issues)
        warnings.extend(
            f"{getattr(step, 'type', '')}: {item}" for item in step_warnings
        )
        steps.append(
            {
                "id": step_id,
                "type": str(getattr(step, "type", "") or ""),
                "enabled": enabled,
                "compatible": compatible,
                "issues": step_issues,
                "warnings": step_warnings,
            }
        )
    metadata = dict(getattr(spec, "metadata", {}) or {})
    migration_warnings = list(metadata.get("migration_warnings") or [])
    legacy_fields_removed = list(metadata.get("legacy_fields_removed") or [])
    if migration_warnings:
        warnings.extend(
            f"migration: {item.get('message') if isinstance(item, Mapping) else item}"
            for item in migration_warnings
        )
    status = "invalid" if errors else "warning" if warnings else "ok"
    return {
        "status": status,
        "cv_mode": str(
            getattr(getattr(spec, "cv_mode", ""), "value", getattr(spec, "cv_mode", ""))
            or ""
        ),
        "steps_total": len(list(getattr(spec, "steps", []) or [])),
        "steps_enabled": enabled_count,
        "invalid_steps": invalid_count,
        "warning_steps": warning_step_count,
        "errors": errors,
        "warnings": warnings,
        "steps": steps,
        "migration_warnings": migration_warnings,
        "legacy_fields_removed": legacy_fields_removed,
    }, warnings


def _build_graph_validation_summary(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any], list[str], ActionResult | None]:
    graph_spec, error = _current_graph_spec(cv, spec, adapter_key=adapter_key)
    if error is not None:
        return {}, [], error
    assert graph_spec is not None
    return _build_graph_validation_summary_from_spec(
        graph_spec,
        spec,
        adapter_key=adapter_key,
    )


def _build_graph_validation_summary_from_spec(
    graph_spec,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any], list[str], ActionResult | None]:
    try:
        from screen_selector.cv.pipeline.method_graph_ui.validation import (
            analyze_graph_spec,
        )
        from screen_selector.cv.pipeline.method_graph_ui.validation_navigator import (
            build_validation_findings,
            count_validation_findings,
        )

        report = analyze_graph_spec(graph_spec)
        findings = build_validation_findings(report)
        summary = {
            "compatible": bool(getattr(report, "compatible", False)),
            "issues": list(getattr(report, "issues", []) or []),
            "warnings": list(getattr(report, "warnings", []) or []),
            "notes": list(getattr(report, "notes", []) or []),
            "ordered_node_ids": list(getattr(report, "ordered_node_ids", []) or []),
            "input_ports_by_node": {
                node_id: {
                    "required": sorted(node.required_input_ports),
                    "optional": sorted(node.optional_input_ports),
                    "connected": sorted(node.connected_input_ports),
                    "missing": sorted(node.required_input_ports - node.connected_input_ports),
                }
                for node_id, node in report.node_reports.items()
            },
            "node_count": len(list(getattr(graph_spec, "nodes", []) or [])),
            "edge_count": len(list(getattr(graph_spec, "edges", []) or [])),
            "finding_counts": {
                "blocker": count_validation_findings(findings, "blocker"),
                "warning": count_validation_findings(findings, "warning"),
                "note": count_validation_findings(findings, "note"),
            },
            "findings": [
                {
                    "severity": str(getattr(item, "severity", "") or ""),
                    "title": str(getattr(item, "title", "") or ""),
                    "message": str(getattr(item, "message", "") or ""),
                    "target_type": str(getattr(item, "target_type", "") or ""),
                    "target_id": str(getattr(item, "target_id", "") or ""),
                }
                for item in findings[:24]
            ],
        }
        warnings = list(summary["warnings"])
        return summary, warnings, None
    except Exception as exc:
        logger.exception("agent.cv.graph_validation_failed")
        return (
            {},
            [],
            _failed(
                spec,
                "agent.cv.graph_validation_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось проанализировать CV graph: {exc}",
                ).format(exc=exc),
                {"adapter_key": adapter_key},
            ),
        )


def _block_invalid_pipeline_apply(
    payload: Mapping[str, Any], spec: ActionSpec
) -> ActionResult | None:
    validation = payload.get("pipeline_validation")
    if not isinstance(validation, Mapping):
        logger.error(
            "agent.cv.pipeline_apply_validation_missing kind=%s", spec.kind
        )
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.pipeline_apply_validation_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline apply заблокирован: validation payload отсутствует.",
            ),
            details=dict(payload),
        )
    status = str(validation.get("status") or "").strip().lower()
    if status not in {"ok", "warning"}:
        logger.error(
            "agent.cv.pipeline_apply_blocked_by_validation kind=%s status=%s",
            spec.kind,
            status or "missing",
        )
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.pipeline_apply_blocked_by_validation",
            message=(
                QCoreApplication.translate(
                    "AgentMessages",
                    "CV pipeline apply заблокирован: validation status должен быть явно "
                    "равен ok или warning.",
                )
            ),
            details=dict(payload),
        )
    return None


def _block_invalid_graph_apply(
    payload: Mapping[str, Any], spec: ActionSpec
) -> ActionResult | None:
    validation = payload.get("after_graph_validation")
    if not isinstance(validation, Mapping):
        logger.error("agent.cv.graph_apply_validation_missing kind=%s", spec.kind)
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_apply_validation_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV graph apply заблокирован: validation payload отсутствует.",
            ),
            details=dict(payload),
        )
    counts = (
        validation.get("finding_counts")
        if isinstance(validation.get("finding_counts"), Mapping)
        else {}
    )
    blockers = int(counts.get("blocker") or 0)
    compatible = bool(validation.get("compatible"))
    if blockers > 0 or not compatible:
        logger.error(
            "agent.cv.graph_apply_blocked_by_validation kind=%s blockers=%s compatible=%s",
            spec.kind,
            blockers,
            compatible,
        )
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_apply_blocked_by_validation",
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV graph apply заблокирован: validation содержит blockers или graph "
                "несовместим.",
            ),
            details=dict(payload),
        )
    return None


def _build_runtime_trace_summary(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any], list[str], ActionResult | None]:
    from dataclasses import asdict
    from screen_selector.cv.pipeline.runtime_selection import selected_runtime
    from screen_selector.cv.pipeline.method_graph_ui.runtime_debug import (
        method_flow_snapshot, runtime_snapshot_summary_text,
    )

    selection = selected_runtime(cv)
    address = {
        "selection": selection.source,
        "frame_index": selection.frame_index,
        "publication": asdict(selection.publication) if selection.publication else None,
    }
    snapshot = method_flow_snapshot(selection)
    trace = snapshot.trace if snapshot is not None else selection.trace
    trace_entries = [dict(item) for item in (trace or ()) if isinstance(item, Mapping)]
    if not trace_entries:
        logger.error("agent.cv.runtime_trace_missing")
        return (
            {},
            [],
            ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.runtime_trace_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Трасса выполнения CV пока недоступна. Сначала выполни цепочку или "
                    "граф обработки.",
                ),
                details={"adapter_key": adapter_key, **address},
            ),
        )
    warnings: list[str] = []
    if snapshot is not None:
        metrics = snapshot.metrics
        runtime_kind = "advanced_method_flow"
        runtime_text = runtime_snapshot_summary_text(snapshot)
    else:
        metrics = dict(getattr(selection.frame, "metrics", {}) or {})
        runtime_kind = str(metrics.get("runtime") or "linear_pipeline")
        warnings.extend(
            str(item)
            for item in list(metrics.get("warnings") or [])
            if str(item).strip()
        )
        runtime_text = _build_linear_runtime_summary_text(trace_entries, metrics)
    families: dict[str, int] = {}
    statuses: dict[str, int] = {}
    total_ms = 0.0
    warning_steps = 0
    issue_steps = 0
    for entry in trace_entries:
        family = str(entry.get("family") or "").strip() or "unknown"
        families[family] = families.get(family, 0) + 1
        status = str(
            entry.get("status") or entry.get("runtime_state") or "unknown"
        ).strip()
        statuses[status] = statuses.get(status, 0) + 1
        try:
            if entry.get("ms") is not None:
                total_ms += float(entry.get("ms"))
        except Exception:
            pass
        if list(entry.get("warnings") or []) or list(
            entry.get("compat_warnings") or []
        ):
            warning_steps += 1
        # Graph rows store issues in debug, linear steps store them directly.
        debug = entry.get("debug")
        if isinstance(debug, Mapping) and debug.get("issues"):
            entry["issues"] = debug["issues"]
        if entry.get("issues"):
            issue_steps += 1
    summary = {
        **address,
        "runtime_kind": runtime_kind,
        "trace_len": len(trace_entries),
        "warning_steps": warning_steps,
        "issue_steps": issue_steps,
        "total_ms": round(total_ms, 2),
        "status_counts": statuses,
        "family_counts": families,
        "metrics": metrics,
        "last_steps": [
            {
                "idx": entry.get("idx"),
                "available_outputs": _available_outputs(entry),
                "id": entry.get("id"),
                "title": entry.get("title") or entry.get("type"),
                "type": entry.get("type"),
                "status": entry.get("status") or entry.get("runtime_state") or "unknown",
                "ms": entry.get("ms"),
                "runtime_summary": entry.get("runtime_summary") or "",
                "issues": list(entry.get("issues") or []),
                "warnings": list(entry.get("warnings") or [])
                + list(entry.get("compat_warnings") or []),
            }
            for entry in trace_entries[-8:]
        ],
        "runtime_text": runtime_text,
    }
    return summary, warnings, None


def _available_outputs(entry):
    return [port["port_key"] for port in entry.get("output_payloads") or ()
            if isinstance(port, Mapping) and port.get("available") is True and port.get("port_key")]


def _build_node_payload_explanation(
    cv: object,
    node_id: str,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    target_id = str(node_id or "").strip()
    if not target_id:
        logger.error("agent.cv.node_payload_node_id_missing")
        return None, _failed(
            spec,
            "agent.cv.node_payload_node_id_missing",
            QCoreApplication.translate("AgentMessages", "CV node payload требует node_id."),
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import (
            build_node_payload_text,
        )
        from screen_selector.cv.pipeline.method_graph_ui.runtime_debug import (
            get_node_trace_map,
        )

        trace_map = get_node_trace_map(cv)
        if target_id not in trace_map:
            logger.error("agent.cv.node_payload_missing node_id=%s", target_id)
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.node_payload_missing",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "CV node payload snapshot отсутствует. Сначала выполни граф "
                        "обработки.",
                    )
                ),
                details={"adapter_key": adapter_key, "node_id": target_id},
            )
        text = build_node_payload_text(cv, target_id)
        entry = dict(trace_map.get(target_id) or {})
    except Exception as exc:
        logger.exception("agent.cv.node_payload_failed")
        return None, _failed(
            spec,
            "agent.cv.node_payload_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить CV node payload: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key, "node_id": target_id},
        )
    return {
        "adapter_key": adapter_key,
        "node_id": target_id,
        "payload_text": text,
        "context_summary": {
            "input_payload_count": len(list(entry.get("input_payloads") or [])),
            "output_payload_count": len(list(entry.get("output_payloads") or [])),
            "status": str(entry.get("status") or entry.get("runtime_state") or ""),
            "node_type": str(entry.get("type") or ""),
            "title": str(entry.get("title") or ""),
        },
    }, None


def _build_edge_payload_explanation(
    cv: object,
    edge_id: str,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    target_id = str(edge_id or "").strip()
    if not target_id:
        logger.error("agent.cv.edge_payload_edge_id_missing")
        return None, _failed(
            spec,
            "agent.cv.edge_payload_edge_id_missing",
            QCoreApplication.translate("AgentMessages", "CV edge payload требует edge_id."),
            {"adapter_key": adapter_key},
        )
    try:
        from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import (
            build_edge_payload_text,
        )
        from screen_selector.cv.pipeline.method_graph_ui.runtime_debug import (
            get_edge_payload_map,
        )

        payload_map = get_edge_payload_map(cv)
        if target_id not in payload_map:
            logger.error("agent.cv.edge_payload_missing edge_id=%s", target_id)
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.edge_payload_missing",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "CV edge payload snapshot отсутствует. Сначала выполни граф "
                        "обработки.",
                    )
                ),
                details={"adapter_key": adapter_key, "edge_id": target_id},
            )
        text = build_edge_payload_text(cv, target_id)
        entry = dict(payload_map.get(target_id) or {})
    except Exception as exc:
        logger.exception("agent.cv.edge_payload_failed")
        return None, _failed(
            spec,
            "agent.cv.edge_payload_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить CV edge payload: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key, "edge_id": target_id},
        )
    return {
        "adapter_key": adapter_key,
        "edge_id": target_id,
        "payload_text": text,
        "context_summary": {
            "kind": str(entry.get("kind") or ""),
            "state": str(entry.get("state") or ""),
            "source_node_title": str(entry.get("source_node_title") or ""),
            "target_node_title": str(entry.get("target_node_title") or ""),
        },
    }, None


def _graph_inspection_port(port: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "key": str(port.get("key") or ""),
        "kind": str(port.get("kind") or ""),
        "optional": bool(port.get("optional")),
        "multi_input": bool(port.get("multi_input")),
    }


def _build_graph_inspection(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    """Read the editor's current graph: node ids, params, port edges and last run.

    Graph patches address existing nodes by id; this is the owner read that a
    continuation uses instead of ids remembered from an earlier turn.
    """
    graph_spec, graph_error = _current_graph_spec(cv, spec, adapter_key=adapter_key)
    if graph_error is not None:
        return None, graph_error
    try:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_spec,
        )
        from screen_selector.cv.pipeline.method_graph_ui.runtime_debug import (
            get_node_trace_map,
        )

        serialized = serialize_graph_spec(graph_spec)
        trace_map = get_node_trace_map(cv)
    except Exception as exc:
        logger.exception("agent.cv.graph_inspection_failed")
        return None, _failed(
            spec,
            "agent.cv.graph_inspection_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось прочитать CV graph: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    validation, _warnings, validation_error = _build_graph_validation_summary_from_spec(
        graph_spec,
        spec,
        adapter_key=adapter_key,
    )
    if validation_error is not None:
        return None, validation_error
    nodes = []
    for node in serialized.get("nodes") or ():
        entry = dict(trace_map.get(str(node.get("id") or "")) or {})
        nodes.append({
            "id": str(node.get("id") or ""),
            "node_type": str(node.get("node_type") or ""),
            "title": str(node.get("title") or ""),
            "role": str(node.get("role") or ""),
            "enabled": bool(node.get("enabled", True)),
            "params": dict(node.get("params") or {}),
            "inputs": [_graph_inspection_port(port) for port in node.get("inputs") or ()],
            "outputs": [_graph_inspection_port(port) for port in node.get("outputs") or ()],
            "last_run": {
                "status": str(entry.get("status") or entry.get("runtime_state") or ""),
                "output_payload_count": len(list(entry.get("output_payloads") or [])),
                "available_outputs": _available_outputs(entry),
            } if entry else None,
        })
    edges = [
        {
            key: edge.get(key)
            for key in (
                "id",
                "source_node_id",
                "source_port_key",
                "target_node_id",
                "target_port_key",
                "input_order",
                "enabled",
            )
        }
        for edge in serialized.get("edges") or ()
    ]
    editor = getattr(cv, "pipeline_editor", None)
    return {
        "adapter_key": adapter_key,
        "spec_id": str(serialized.get("spec_id") or ""),
        "cv_mode": str(serialized.get("cv_mode") or ""),
        "execution_family": str(serialized.get("execution_family") or ""),
        "authority_generation": (
            _graph_editor_authority_generation(editor) if editor is not None else None
        ),
        "output_binding": dict(serialized.get("output_binding") or {}),
        "nodes": nodes,
        "edges": edges,
        "last_run_available": bool(trace_map),
        **({"execution_runtime": execution_runtime(cv)}
           if any(node["node_type"] == "python_code" for node in nodes) else {}),
        "validation": {
            key: validation.get(key)
            for key in (
                "compatible",
                "issues",
                "warnings",
                "ordered_node_ids",
                "input_ports_by_node",
                "finding_counts",
                "findings",
            )
        },
    }, None


def _build_result_artifacts_summary(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    try:
        metrics = getattr(cv, "last_metrics", None)
        metrics_map = dict(metrics or {}) if isinstance(metrics, Mapping) else {}
        frame = getattr(cv, "_pipeline_frame", None)
        frame_artifacts = getattr(frame, "artifacts", None)
        artifacts_map = (
            dict(frame_artifacts or {}) if isinstance(frame_artifacts, Mapping) else {}
        )
        output_summary = {
            "has_roi": getattr(cv, "last_roi", None) is not None,
            "has_mask": getattr(cv, "last_mask", None) is not None,
            "contours_count": len(list(getattr(cv, "last_contours", None) or [])),
            "detections_count": len(list(getattr(cv, "last_detections", None) or [])),
            "elements_count": len(list(getattr(cv, "last_elements", None) or [])),
            "text_length": len(str(getattr(cv, "last_text", "") or "")),
            "has_preview_qimg": getattr(cv, "last_preview_qimg", None) is not None,
        }
        artifact_entries = [
            _artifact_summary_entry(key, value)
            for key, value in sorted(
                artifacts_map.items(), key=lambda item: str(item[0])
            )
        ]
        if (
            not any(output_summary.values())
            and not metrics_map
            and not artifact_entries
        ):
            logger.error("agent.cv.result_artifacts_missing")
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.result_artifacts_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "CV result artifacts пока недоступны. Сначала выполни CV method или "
                    "pipeline.",
                ),
                details={"adapter_key": adapter_key},
            )
        return {
            "adapter_key": adapter_key,
            "outputs": output_summary,
            "metrics_keys": sorted(str(key) for key in metrics_map.keys())[:24],
            "metrics_preview": {
                str(key): _short_value(value)
                for key, value in list(metrics_map.items())[:12]
            },
            "runtime_artifacts": artifact_entries[:24],
            "context_summary": {
                "output_kinds_present": [
                    key
                    for key, present in output_summary.items()
                    if bool(present) and key.startswith("has_")
                ],
                "runtime_artifact_count": len(artifact_entries),
                "metrics_count": len(metrics_map),
            },
        }, None
    except Exception as exc:
        logger.exception("agent.cv.result_artifacts_failed")
        return None, _failed(
            spec,
            "agent.cv.result_artifacts_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить CV result artifacts summary: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _build_cv_repro_bundle_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    export_root_raw = str(request.input_payload.get("export_root") or "").strip()
    if not export_root_raw:
        logger.error("agent.cv.repro_bundle_export_root_missing")
        return None, _failed(
            spec,
            "agent.cv.repro_bundle_export_root_missing",
            QCoreApplication.translate("AgentMessages", "CV repro bundle требует export_root."),
            {"adapter_key": adapter_key},
        )
    export_root = Path(export_root_raw).expanduser().resolve()
    if export_root.exists() and not export_root.is_dir():
        logger.error(
            "agent.cv.repro_bundle_export_root_not_directory path=%s", export_root
        )
        return None, _failed(
            spec,
            "agent.cv.repro_bundle_export_root_not_directory",
            QCoreApplication.translate(
                "AgentMessages",
                "CV repro bundle export_root указывает не на директорию.",
            ),
            {"adapter_key": adapter_key, "export_root": str(export_root)},
        )
    state = build_cv_state_snapshot(cv)
    result_artifacts, artifacts_error = _build_result_artifacts_summary(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if artifacts_error is not None:
        return None, artifacts_error
    program_runtime_summary = _cv_program_runtime_summary(state)
    graph_spec, graph_error = _current_graph_spec(cv, spec, adapter_key=adapter_key)
    if graph_error is not None:
        return None, graph_error
    pipeline_spec, pipeline_error = _current_pipeline_spec(
        cv, spec, adapter_key=adapter_key
    )
    if pipeline_error is not None:
        return None, pipeline_error
    try:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_spec,
        )
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec

        graph_payload = serialize_graph_spec(graph_spec)
        pipeline_payload = serialize_pipeline_spec(pipeline_spec)
    except Exception as exc:
        logger.exception("agent.cv.repro_bundle_serialize_failed")
        return None, _failed(
            spec,
            "agent.cv.repro_bundle_serialize_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сериализовать CV repro context: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    runtime_trace = _metadata_only_runtime_trace(cv)
    support_diagnostics = _build_cv_support_diagnostics(
        cv,
        pipeline_spec=pipeline_spec,
        graph_spec=graph_spec,
        runtime_trace=runtime_trace,
    )
    bundle_name = "cv_agent_repro_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return {
        "adapter_key": adapter_key,
        "export_root": str(export_root),
        "bundle_name": bundle_name,
        "metadata_only": True,
        "cv_state": state,
        "pipeline_spec": pipeline_payload,
        "graph_spec": graph_payload,
        "runtime_trace": runtime_trace,
        "result_artifacts": result_artifacts,
        "program_runtime": program_runtime_summary,
        "support_diagnostics": support_diagnostics,
        "context_summary": {
            "bundle_name": bundle_name,
            "export_root": str(export_root),
            **program_runtime_summary,
            "graph_nodes": len(list(getattr(graph_spec, "nodes", []) or [])),
            "graph_edges": len(list(getattr(graph_spec, "edges", []) or [])),
            "pipeline_steps": len(list(getattr(pipeline_spec, "steps", []) or [])),
            "runtime_trace_entries": len(runtime_trace),
            "metadata_only": True,
        },
    }, None


def _metadata_only_runtime_trace(cv: object) -> list[dict[str, Any]]:
    trace = [
        entry
        for entry in list(getattr(cv, "_pipeline_step_previews", None) or [])
        if isinstance(entry, Mapping)
    ]
    rows: list[dict[str, Any]] = []
    for entry in trace[-64:]:
        warnings = [
            *_diagnostic_items(entry.get("warnings")),
            *_diagnostic_items(entry.get("compat_warnings")),
        ]
        raw_idx = entry.get("idx")
        raw_ms = entry.get("ms")
        rows.append(
            {
                "idx": (
                    raw_idx
                    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool)
                    else None
                ),
                "type": _diagnostic_token(entry.get("type"), fallback="unknown"),
                "status": _diagnostic_token(
                    entry.get("status") or entry.get("runtime_state"),
                    fallback="unknown",
                ),
                "ms": (
                    raw_ms
                    if isinstance(raw_ms, (int, float))
                    and not isinstance(raw_ms, bool)
                    else None
                ),
                "issue_codes": _runtime_issue_codes(entry.get("issues")),
                "warning_count": len(warnings),
            }
        )
    return rows


def _diagnostic_items(value: object) -> list[object]:
    if value in (None, ""):
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _diagnostic_token(value: object, *, fallback: str) -> str:
    token = str(value or "").strip()
    if (
        not token
        or len(token) > 128
        or any(
            not character.isascii()
            or not (character.isalnum() or character in "._:-")
            for character in token
        )
    ):
        return fallback
    return token


def _runtime_issue_codes(value: object) -> list[str]:
    codes: list[str] = []
    for item in _diagnostic_items(value)[:12]:
        code = (
            str(item.get("code") or "").strip()
            if isinstance(item, Mapping)
            else ""
        )
        normalized = _diagnostic_token(
            code,
            fallback=(
                "runtime_issue_invalid_code"
                if code
                else "runtime_issue_uncoded"
            ),
        )
        if normalized not in codes:
            codes.append(normalized)
    return codes


def _build_cv_support_diagnostics(
    cv: object,
    *,
    pipeline_spec: object,
    graph_spec: object,
    runtime_trace: list[dict[str, Any]],
) -> dict[str, Any]:
    from screen_selector.cv.pipeline.method_graph_ui.compiler import (
        compile_graph_spec,
    )
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        graph_spec_semantic_digest,
    )
    from screen_selector.cv.pipeline.models import (
        pipeline_spec_semantic_digest,
    )

    issue_codes = {
        str(code)
        for entry in runtime_trace
        for code in list(entry.get("issue_codes") or [])
        if str(code).strip()
    }
    graph_plan_digest = ""
    try:
        compiled_plan = compile_graph_spec(graph_spec)
        graph_plan_digest = str(compiled_plan.plan_digest or "")
        if not compiled_plan.compatible:
            issue_codes.add("current_graph_plan_incompatible")
    except Exception:
        logger.exception("agent.cv.support_graph_plan_digest_failed")
        issue_codes.add("current_graph_plan_digest_unavailable")

    recipe_digest = str(
        getattr(cv, "_last_execution_recipe_hash", "") or ""
    ).strip().lower()
    if recipe_digest and (
        len(recipe_digest) != 64
        or any(character not in "0123456789abcdef" for character in recipe_digest)
    ):
        recipe_digest = ""
        issue_codes.add("last_accepted_recipe_digest_invalid")

    statuses: dict[str, int] = {}
    warning_entries = 0
    issue_entries = 0
    for entry in runtime_trace:
        status = str(entry.get("status") or "unknown").strip() or "unknown"
        statuses[status] = statuses.get(status, 0) + 1
        warning_entries += int(int(entry.get("warning_count") or 0) > 0)
        issue_entries += int(bool(entry.get("issue_codes")))
    source_trace_count = sum(
        1
        for entry in list(getattr(cv, "_pipeline_step_previews", None) or [])
        if isinstance(entry, Mapping)
    )
    return {
        "schema_version_semver": "0.1.0",
        "identity_scope": {
            "specs_and_plan": "current_authored_drafts",
            "recipe": "last_accepted_result",
        },
        "digests": {
            "current_linear_spec_sha256": pipeline_spec_semantic_digest(
                pipeline_spec
            ),
            "current_graph_spec_sha256": graph_spec_semantic_digest(graph_spec),
            "current_graph_plan_sha256": graph_plan_digest,
            "last_accepted_recipe_sha256": recipe_digest,
        },
        "issue_codes": sorted(issue_codes),
        "trace_summary": {
            "entries_total": source_trace_count,
            "entries_included": len(runtime_trace),
            "entries_omitted": max(0, source_trace_count - len(runtime_trace)),
            "status_counts": dict(sorted(statuses.items())),
            "warning_entries": warning_entries,
            "issue_entries": issue_entries,
        },
    }


def _materialize_cv_repro_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
    export_root = Path(str(payload.get("export_root") or "")).expanduser()
    bundle_name = str(payload.get("bundle_name") or "").strip()
    if not bundle_name:
        raise RuntimeError("CV repro bundle name is empty.")
    export_root.mkdir(parents=True, exist_ok=True)
    bundle_dir = export_root / bundle_name
    bundle_dir.mkdir(parents=True, exist_ok=False)
    files = {
        "manifest_path": bundle_dir / "agent_cv_repro_manifest.json",
        "state_path": bundle_dir / "cv_state.json",
        "pipeline_path": bundle_dir / "pipeline_spec.json",
        "graph_path": bundle_dir / "graph_spec.json",
        "runtime_path": bundle_dir / "runtime_trace.json",
        "artifacts_path": bundle_dir / "result_artifacts.json",
    }
    manifest = {
        "json_role": "agent_cv_repro_bundle",
        "schema_version_semver": "0.1.0",
        "created_at": datetime.now().astimezone().isoformat(),
        "metadata_only": True,
        "files": {
            key: path.name for key, path in files.items() if key != "manifest_path"
        },
        "program_runtime": dict(payload.get("program_runtime") or {}),
        "context_summary": dict(payload.get("context_summary") or {}),
        "support_diagnostics": dict(payload.get("support_diagnostics") or {}),
    }
    content = {
        "manifest_path": manifest,
        "state_path": payload.get("cv_state") or {},
        "pipeline_path": payload.get("pipeline_spec") or {},
        "graph_path": payload.get("graph_spec") or {},
        "runtime_path": payload.get("runtime_trace") or [],
        "artifacts_path": payload.get("result_artifacts") or {},
    }
    created_paths: list[str] = []
    for key, path in files.items():
        path.write_text(
            json.dumps(content[key], ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        created_paths.append(str(path.resolve()))
    return {
        "bundle_dir": str(bundle_dir.resolve()),
        "created_paths": created_paths,
    }


def _artifact_summary_entry(key: object, value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        size = len(value)
        kind = "mapping"
    elif isinstance(value, (list, tuple, set)):
        size = len(value)
        kind = "sequence"
    else:
        size = None
        kind = type(value).__name__
    return {
        "key": str(key or ""),
        "kind": kind,
        "size": size,
        "preview": _short_value(value),
    }


def _short_value(value: object, *, limit: int = 120) -> str:
    text = str(value)
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _build_snippet_catalog_summary(
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    try:
        from screen_selector.cv.pipeline.method_graph_ui.snippets import (
            get_method_flow_snippets,
        )

        payload = dict(request.input_payload or {})
        query = str(payload.get("query") or "").strip().lower()
        category = str(payload.get("category") or "").strip().lower()
        output_kind = str(payload.get("output_kind") or "").strip().lower()
        snippets = []
        categories: dict[str, int] = {}
        output_kinds: dict[str, int] = {}
        for snippet_id, snippet in sorted(get_method_flow_snippets().items()):
            row = {
                "snippet_id": str(snippet_id or ""),
                "title": str(getattr(snippet, "title", "") or snippet_id),
                "category": str(getattr(snippet, "category", "") or ""),
                "description": str(getattr(snippet, "description", "") or ""),
                "keywords": list(getattr(snippet, "keywords", ()) or ()),
                "export_policy": str(getattr(snippet, "export_policy", "") or ""),
                "output_kind": str(getattr(snippet, "output_kind", "") or ""),
            }
            row_category = row["category"].lower()
            row_output = row["output_kind"].lower()
            categories[row["category"]] = int(categories.get(row["category"], 0)) + 1
            output_kinds[row["output_kind"]] = (
                int(output_kinds.get(row["output_kind"], 0)) + 1
            )
            haystack = " ".join(
                [
                    row["snippet_id"],
                    row["title"],
                    row["category"],
                    row["description"],
                    row["export_policy"],
                    row["output_kind"],
                    *[str(item) for item in row["keywords"]],
                ]
            ).lower()
            if query and query not in haystack:
                continue
            if category and category != row_category:
                continue
            if output_kind and output_kind != row_output:
                continue
            snippets.append(row)
        return {
            "adapter_key": adapter_key,
            "filters": {
                "query": query,
                "category": category,
                "output_kind": output_kind,
            },
            "snippets": snippets,
            "context_summary": {
                "total_count": sum(categories.values()),
                "matched_count": len(snippets),
                "categories": categories,
                "output_kinds": output_kinds,
            },
        }, None
    except Exception as exc:
        logger.exception("agent.cv.snippet_catalog_failed")
        return None, _failed(
            spec,
            "agent.cv.snippet_catalog_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить фрагменты графа обработки: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _build_method_suggestions(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    try:
        payload = dict(request.input_payload or {})
        advisory = CVMethodAdvisory(CVRegistryMethodCatalog())
        result = advisory.suggest(
            MethodSuggestionRequest(
                query=str(payload.get("query") or "").strip().lower(),
                output_kind=str(
                    payload.get("output_kind") or payload.get("output") or ""
                )
                .strip()
                .lower(),
                family=str(payload.get("family") or "").strip().lower(),
                previous_step_type=str(payload.get("previous_step_type") or "").strip(),
                cv_mode=_resolve_requested_catalog_mode(
                    cv,
                    payload.get("cv_mode"),
                ),
                limit=clamp_limit(payload.get("limit")),
            )
        )
        result_payload = result.to_payload()
        result_payload["adapter_key"] = adapter_key
        result_payload["context_summary"]["current_method"] = _current_cv_method_name(
            cv
        )
        return result_payload, None
    except MethodAdvisoryError as exc:
        logger.error("%s details=%s", exc.code, exc.details)
        return None, _failed(
            spec,
            exc.code,
            str(exc),
            {"adapter_key": adapter_key, **exc.details},
        )
    except Exception as exc:
        logger.exception("agent.cv.method_suggestion_failed")
        return None, _failed(
            spec,
            "agent.cv.method_suggestion_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось подобрать CV method suggestions: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _build_auto_tune_preview(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    try:
        from screen_selector.cv.auto_tune.preview import (
            AutoTunePreviewError,
            AutoTunePreviewRequest,
            preview_auto_tune,
        )

        payload = dict(request.input_payload or {})
        preview_request = AutoTunePreviewRequest(
            mode=str(payload.get("mode") or "").strip(),
            current_params=(
                payload.get("current_params")
                if isinstance(payload.get("current_params"), Mapping)
                else {}
            ),
            user_goal=str(
                payload.get("user_goal") or payload.get("goal") or ""
            ).strip(),
            delegate_algorithm=bool(payload.get("delegate_algorithm")),
        )
        result = preview_auto_tune(cv, preview_request)
        result_payload = result.to_payload()
        result_payload["adapter_key"] = adapter_key
        result_payload["context_summary"] = {
            "mode": result.mode,
            "suggested_mode": result.suggested_mode,
            "changed_count": len(result.changed_keys),
            "changed_keys": list(result.changed_keys),
            "confidence": result.confidence,
            "delegate_algorithm": bool(preview_request.delegate_algorithm),
        }
        return result_payload, None
    except AutoTunePreviewError as exc:
        logger.error("%s details=%s", exc.code, exc.details)
        details = {"adapter_key": adapter_key}
        details.update(exc.details)
        return None, _failed(spec, exc.code, str(exc), details)
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_preview_failed")
        return None, _failed(
            spec,
            "agent.cv.auto_tune_preview_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось подготовить CV AutoTune preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _build_method_comparison(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    raw_methods = payload.get("methods")
    if not isinstance(raw_methods, list) or len(raw_methods) < 2:
        logger.error("agent.cv.compare_methods_missing")
        return None, _failed(
            spec,
            "agent.cv.compare_methods_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "CV method comparison требует минимум два method/step identifiers.",
            ),
            {"adapter_key": adapter_key},
        )
    try:
        advisory = CVMethodAdvisory(CVRegistryMethodCatalog())
        result = advisory.compare(
            MethodComparisonRequest(
                identifiers=tuple(
                    token
                    for token in (str(item or "").strip() for item in raw_methods)
                    if token
                ),
                cv_mode=_resolve_requested_catalog_mode(
                    cv,
                    payload.get("cv_mode"),
                ),
            )
        )
        result_payload = result.to_payload()
        result_payload["adapter_key"] = adapter_key
        return result_payload, None
    except MethodAdvisoryError as exc:
        logger.error("%s details=%s", exc.code, exc.details)
        return None, _failed(
            spec,
            exc.code,
            str(exc),
            {"adapter_key": adapter_key, **exc.details},
        )
    except Exception as exc:
        logger.exception("agent.cv.compare_methods_failed")
        return None, _failed(
            spec,
            "agent.cv.compare_methods_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сравнить CV methods: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _current_cv_method_name(cv: object) -> str:
    editor = getattr(cv, "method_params_editor", None)
    if callable(getattr(editor, "get_mode", None)):
        try:
            return str(editor.get_mode() or "").strip()
        except Exception:
            logger.exception("agent.cv.current_method_read_failed")
    return ""


def _resolve_pipeline_draft_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_pipeline_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    steps_payload = request.input_payload.get("steps")
    if not isinstance(steps_payload, list) or not steps_payload:
        logger.error("agent.cv.pipeline_draft_steps_missing")
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.pipeline_draft_steps_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline draft требует непустой список steps.",
            ),
            details={"adapter_key": adapter_key},
        )
    current_spec, current_error = _current_pipeline_spec(
        cv, spec, adapter_key=adapter_key
    )
    if current_error is not None:
        return None, current_error
    assert current_spec is not None
    draft_spec, resolution_warnings, draft_error = _build_pipeline_draft_spec(
        steps_payload,
        panel=cv,
        current_spec=current_spec,
        spec=spec,
        adapter_key=adapter_key,
    )
    if draft_error is not None:
        return None, draft_error
    assert draft_spec is not None
    validation_summary, validation_warnings = _build_pipeline_validation_summary(
        draft_spec
    )
    try:
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec

        previous_pipeline_spec_payload = serialize_pipeline_spec(current_spec)
        draft_pipeline_spec_payload = serialize_pipeline_spec(draft_spec)
    except Exception as exc:
        logger.exception("agent.cv.pipeline_draft_serialize_failed")
        return None, _failed(
            spec,
            "agent.cv.pipeline_draft_serialize_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сериализовать CV pipeline draft preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    payload = {
        "adapter_key": adapter_key,
        "context_summary": {
            "steps_before": len(list(getattr(current_spec, "steps", []) or [])),
            "steps_after": len(list(getattr(draft_spec, "steps", []) or [])),
            "validation_status": validation_summary.get("status") or "unknown",
        },
        "steps_requested": list(steps_payload),
        "draft_steps": [
            {
                "id": str(getattr(step, "id", "") or ""),
                "type": str(getattr(step, "type", "") or ""),
                "enabled": bool(getattr(step, "enabled", True)),
                "params": dict(getattr(step, "params", {}) or {}),
            }
            for step in (getattr(draft_spec, "steps", []) or [])
        ],
        "before_summary": _pipeline_spec_summary(current_spec),
        "after_summary": _pipeline_spec_summary(draft_spec),
        "previous_pipeline_spec": previous_pipeline_spec_payload,
        "previous_pipeline_authority_generation": (
            _current_pipeline_authority_generation(cv)
        ),
        "draft_pipeline_spec": draft_pipeline_spec_payload,
        "pipeline_validation": validation_summary,
        "draft_warnings": [*resolution_warnings, *validation_warnings],
    }
    return payload, None


def _resolve_pipeline_patch_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_pipeline_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    operations_payload = request.input_payload.get("operations")
    if not isinstance(operations_payload, list) or not operations_payload:
        logger.error("agent.cv.pipeline_patch_operations_missing")
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.pipeline_patch_operations_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline patch требует непустой список operations.",
            ),
            details={"adapter_key": adapter_key},
        )
    current_spec, current_error = _current_pipeline_spec(
        cv, spec, adapter_key=adapter_key
    )
    if current_error is not None:
        return None, current_error
    assert current_spec is not None
    patched_spec, normalized_ops, patch_warnings, patch_error = (
        _apply_pipeline_patch_operations(
            operations_payload,
            panel=cv,
            current_spec=current_spec,
            spec=spec,
            adapter_key=adapter_key,
        )
    )
    if patch_error is not None:
        return None, patch_error
    assert patched_spec is not None
    validation_summary, validation_warnings = _build_pipeline_validation_summary(
        patched_spec
    )
    try:
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec

        previous_pipeline_spec_payload = serialize_pipeline_spec(current_spec)
        patched_pipeline_spec_payload = serialize_pipeline_spec(patched_spec)
    except Exception as exc:
        logger.exception("agent.cv.pipeline_patch_serialize_failed")
        return None, _failed(
            spec,
            "agent.cv.pipeline_patch_serialize_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сериализовать CV pipeline patch preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    payload = {
        "adapter_key": adapter_key,
        "context_summary": {
            "steps_before": len(list(getattr(current_spec, "steps", []) or [])),
            "steps_after": len(list(getattr(patched_spec, "steps", []) or [])),
            "validation_status": validation_summary.get("status") or "unknown",
            "operations_count": len(normalized_ops),
        },
        "operations_requested": list(operations_payload),
        "operations_normalized": normalized_ops,
        "code_publications": [item["publication"] for item in normalized_ops if "publication" in item],
        "before_summary": _pipeline_spec_summary(current_spec),
        "after_summary": _pipeline_spec_summary(patched_spec),
        "structural_diff": _pipeline_structural_diff(current_spec, patched_spec),
        "previous_pipeline_spec": previous_pipeline_spec_payload,
        "previous_pipeline_authority_generation": (
            _current_pipeline_authority_generation(cv)
        ),
        "patched_pipeline_spec": patched_pipeline_spec_payload,
        "pipeline_validation": validation_summary,
        "patch_warnings": [*patch_warnings, *validation_warnings],
    }
    return payload, None


def _resolve_graph_repair_payload(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_graph_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    graph_spec, graph_error = _current_graph_spec(cv, spec, adapter_key=adapter_key)
    if graph_error is not None:
        return None, graph_error
    assert graph_spec is not None
    try:
        from copy import deepcopy
        from screen_selector.cv.pipeline.method_graph_ui.recovery import (
            apply_graph_repair,
            suggest_graph_repairs,
        )

        suggestions = list(suggest_graph_repairs(graph_spec) or [])
        if not suggestions:
            logger.error("agent.cv.graph_repair_not_needed")
            return None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.graph_repair_not_needed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "CV graph не требует repair suggestions.",
                ),
                details={"adapter_key": adapter_key},
            )
        chosen = suggestions[0]
        preview_spec = deepcopy(graph_spec)
        repair_result = apply_graph_repair(preview_spec, chosen)
        before_summary, _, before_error = _build_graph_validation_summary_from_spec(
            graph_spec,
            spec,
            adapter_key=adapter_key,
        )
        if before_error is not None:
            return None, before_error
        after_summary, _, after_error = _build_graph_validation_summary_from_spec(
            preview_spec,
            spec,
            adapter_key=adapter_key,
        )
        if after_error is not None:
            return None, after_error
        try:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                serialize_graph_spec,
            )

            previous_graph_spec_payload = serialize_graph_spec(graph_spec)
            repaired_graph_spec_payload = serialize_graph_spec(preview_spec)
        except Exception as exc:
            logger.exception("agent.cv.graph_repair_serialize_failed")
            return None, _failed(
                spec,
                "agent.cv.graph_repair_serialize_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось сериализовать CV graph repair preview: {exc}",
                ).format(exc=exc),
                {"adapter_key": adapter_key},
            )
        payload = {
            "adapter_key": adapter_key,
            "context_summary": {
                "suggestions_count": len(suggestions),
                "chosen_repair_id": str(getattr(chosen, "repair_id", "") or ""),
                "changed": bool(getattr(repair_result, "changed", False)),
                "repair_ok": bool(getattr(repair_result, "ok", False)),
            },
            "repair_suggestions": [
                {
                    "repair_id": str(getattr(item, "repair_id", "") or ""),
                    "title": str(getattr(item, "title", "") or ""),
                    "description": str(getattr(item, "description", "") or ""),
                    "severity": str(getattr(item, "severity", "") or ""),
                    "kind": str(getattr(item, "kind", "") or ""),
                    "metadata": dict(getattr(item, "metadata", {}) or {}),
                }
                for item in suggestions[:12]
            ],
            "chosen_repair": {
                "repair_id": str(getattr(chosen, "repair_id", "") or ""),
                "title": str(getattr(chosen, "title", "") or ""),
                "description": str(getattr(chosen, "description", "") or ""),
                "severity": str(getattr(chosen, "severity", "") or ""),
                "kind": str(getattr(chosen, "kind", "") or ""),
            },
            "repair_result": {
                "ok": bool(getattr(repair_result, "ok", False)),
                "changed": bool(getattr(repair_result, "changed", False)),
                "message": str(getattr(repair_result, "message", "") or ""),
                "selected_node_ids": list(
                    getattr(repair_result, "selected_node_ids", []) or []
                ),
                "selected_edge_ids": list(
                    getattr(repair_result, "selected_edge_ids", []) or []
                ),
            },
            "previous_graph_spec": previous_graph_spec_payload,
            "previous_graph_authority_generation": (
                _current_graph_authority_generation(cv)
            ),
            "repaired_graph_spec": repaired_graph_spec_payload,
            "before_graph_validation": before_summary,
            "after_graph_validation": after_summary,
        }
        return payload, None
    except Exception as exc:
        logger.exception("agent.cv.graph_repair_preview_failed")
        return None, _failed(
            spec,
            "agent.cv.graph_repair_preview_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось подготовить CV graph repair preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _resolve_graph_draft_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
    node_metadata: Mapping[int, dict] | None = None,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_graph_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    payload = dict(request.input_payload or {})
    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        logger.error("agent.cv.graph_draft_nodes_missing")
        return None, _failed(
            spec,
            "agent.cv.graph_draft_nodes_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "CV graph draft требует непустой список nodes.",
            ),
            {"adapter_key": adapter_key},
        )
    current_graph_spec, graph_error = _current_graph_spec(
        cv, spec, adapter_key=adapter_key
    )
    if graph_error is not None:
        return None, graph_error
    assert current_graph_spec is not None
    try:
        cv_mode = _resolve_requested_catalog_mode(cv, None)
    except (ValueError, RuntimeError) as exc:
        return None, _failed(spec, "agent.cv.catalog_mode_unavailable", str(exc),
                             {"adapter_key": adapter_key})
    draft_spec, normalized_nodes, connect_results, warnings, build_error = (
        _build_graph_draft_spec(
            raw_nodes,
            panel=cv,
            auto_connect=bool(payload.get("auto_connect", True)),
            cv_mode=cv_mode,
            execution_family=payload.get("execution_family", getattr(current_graph_spec, "execution_family", "frame")),
            spec=spec,
            adapter_key=adapter_key,
            node_metadata=node_metadata,
        )
    )
    if build_error is not None:
        return None, build_error
    assert draft_spec is not None
    before_summary, before_warnings, before_error = (
        _build_graph_validation_summary_from_spec(
            current_graph_spec,
            spec,
            adapter_key=adapter_key,
        )
    )
    if before_error is not None:
        return None, before_error
    after_summary, after_warnings, after_error = (
        _build_graph_validation_summary_from_spec(
            draft_spec,
            spec,
            adapter_key=adapter_key,
        )
    )
    if after_error is not None:
        return None, after_error
    try:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_spec,
        )

        previous_graph_spec_payload = serialize_graph_spec(current_graph_spec)
        draft_graph_spec_payload = serialize_graph_spec(draft_spec)
    except Exception as exc:
        logger.exception("agent.cv.graph_draft_serialize_failed")
        return None, _failed(
            spec,
            "agent.cv.graph_draft_serialize_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сериализовать CV graph draft preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    result_payload = {
        "adapter_key": adapter_key,
        "context_summary": {
            "nodes_before": len(list(getattr(current_graph_spec, "nodes", []) or [])),
            "edges_before": len(list(getattr(current_graph_spec, "edges", []) or [])),
            "nodes_after": len(list(getattr(draft_spec, "nodes", []) or [])),
            "edges_after": len(list(getattr(draft_spec, "edges", []) or [])),
            "compatible": bool(after_summary.get("compatible")),
            "blockers": (
                int((after_summary.get("finding_counts") or {}).get("blocker") or 0)
                if isinstance(after_summary.get("finding_counts"), Mapping)
                else 0
            ),
        },
        "nodes_requested": list(raw_nodes),
        "nodes_normalized": normalized_nodes,
        "draft_nodes": _graph_nodes_summary(draft_spec),
        "draft_edges": _graph_edges_summary(draft_spec),
        "connect_results": connect_results,
        "previous_graph_spec": previous_graph_spec_payload,
        "previous_graph_authority_generation": (
            _current_graph_authority_generation(cv)
        ),
        "draft_graph_spec": draft_graph_spec_payload,
        "before_graph_validation": before_summary,
        "after_graph_validation": after_summary,
        "draft_warnings": [*warnings, *before_warnings, *after_warnings],
    }
    return result_payload, None


def _resolve_graph_patch_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
    node_metadata=None,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_graph_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    payload = dict(request.input_payload or {})
    operations_payload = payload.get("operations")
    if not isinstance(operations_payload, list) or not operations_payload:
        logger.error("agent.cv.graph_patch_operations_missing")
        return None, _failed(
            spec,
            "agent.cv.graph_patch_operations_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "CV graph patch требует непустой список operations.",
            ),
            {"adapter_key": adapter_key},
        )
    current_graph_spec, graph_error = _current_graph_spec(
        cv, spec, adapter_key=adapter_key
    )
    if graph_error is not None:
        return None, graph_error
    assert current_graph_spec is not None
    patched_spec, normalized_ops, patch_warnings, patch_error = (
        _apply_graph_patch_operations(
            operations_payload,
            panel=cv,
            node_metadata=node_metadata,
            current_graph_spec=current_graph_spec,
            spec=spec,
            adapter_key=adapter_key,
        )
    )
    if patch_error is not None:
        return None, patch_error
    assert patched_spec is not None
    before_summary, before_warnings, before_error = (
        _build_graph_validation_summary_from_spec(
            current_graph_spec,
            spec,
            adapter_key=adapter_key,
        )
    )
    if before_error is not None:
        return None, before_error
    after_summary, after_warnings, after_error = (
        _build_graph_validation_summary_from_spec(
            patched_spec,
            spec,
            adapter_key=adapter_key,
        )
    )
    if after_error is not None:
        return None, after_error
    try:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_spec,
        )

        previous_graph_spec_payload = serialize_graph_spec(current_graph_spec)
        patched_graph_spec_payload = serialize_graph_spec(patched_spec)
    except Exception as exc:
        logger.exception("agent.cv.graph_patch_serialize_failed")
        return None, _failed(
            spec,
            "agent.cv.graph_patch_serialize_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось сериализовать CV graph patch preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )
    result_payload = {
        "adapter_key": adapter_key,
        "context_summary": {
            "operations_count": len(normalized_ops),
            "nodes_before": len(list(getattr(current_graph_spec, "nodes", []) or [])),
            "edges_before": len(list(getattr(current_graph_spec, "edges", []) or [])),
            "nodes_after": len(list(getattr(patched_spec, "nodes", []) or [])),
            "edges_after": len(list(getattr(patched_spec, "edges", []) or [])),
            "compatible": bool(after_summary.get("compatible")),
        },
        "operations_requested": list(operations_payload),
        "operations_normalized": normalized_ops,
        "operation_digest": _graph_operation_digest(normalized_ops),
        "code_publications": [item["publication"] for item in normalized_ops if "publication" in item],
        "before_nodes": _graph_nodes_summary(current_graph_spec),
        "after_nodes": _graph_nodes_summary(patched_spec),
        "before_edges": _graph_edges_summary(current_graph_spec),
        "after_edges": _graph_edges_summary(patched_spec),
        "structural_diff": _graph_structural_diff(current_graph_spec, patched_spec),
        "previous_graph_spec": previous_graph_spec_payload,
        "previous_graph_authority_generation": (
            _current_graph_authority_generation(cv)
        ),
        "patched_graph_spec": patched_graph_spec_payload,
        "before_graph_validation": before_summary,
        "after_graph_validation": after_summary,
        "patch_warnings": [*patch_warnings, *before_warnings, *after_warnings],
    }
    return result_payload, None


def _resolve_graph_snippet_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    _editor, editor_error = _current_graph_editor(
        cv,
        spec,
        adapter_key=adapter_key,
    )
    if editor_error is not None:
        return None, editor_error
    payload = dict(request.input_payload or {})
    snippet_id = str(payload.get("snippet_id") or payload.get("id") or "").strip()
    if not snippet_id:
        logger.error("agent.cv.snippet_id_missing")
        return None, _failed(
            spec,
            "agent.cv.snippet_id_missing",
            QCoreApplication.translate("AgentMessages", "CV snippet insertion требует snippet_id."),
            {"adapter_key": adapter_key},
        )
    current_graph_spec, graph_error = _current_graph_spec(
        cv, spec, adapter_key=adapter_key
    )
    if graph_error is not None:
        return None, graph_error
    assert current_graph_spec is not None
    try:
        from copy import deepcopy
        from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
            paste_clipboard_package,
        )
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_edge, serialize_graph_spec,
        )
        from screen_selector.cv.pipeline.method_graph_ui.snippets import (
            build_method_flow_snippet_package,
            get_method_flow_snippet,
        )

        snippet = get_method_flow_snippet(snippet_id)
        package = build_method_flow_snippet_package(snippet_id)
        if snippet is None or package is None:
            logger.error("agent.cv.snippet_unknown snippet_id=%s", snippet_id)
            return None, _failed(
                spec,
                "agent.cv.snippet_unknown",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Неизвестный фрагмент графа обработки: {snippet_id!r}",
                ).format(snippet_id=snippet_id),
                {"adapter_key": adapter_key, "snippet_id": snippet_id},
            )
        target_anchor = _graph_snippet_target_anchor(payload)
        if target_anchor is None and any(
            key in payload for key in ("target_anchor", "anchor", "position")
        ):
            logger.error("agent.cv.snippet_target_anchor_invalid")
            return None, _failed(
                spec,
                "agent.cv.snippet_target_anchor_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "CV snippet target_anchor должен быть [x, y] или mapping с x/y.",
                ),
                {"adapter_key": adapter_key, "snippet_id": snippet_id},
            )
        patched_spec = deepcopy(current_graph_spec)
        paste_result = paste_clipboard_package(
            patched_spec,
            package,
            target_anchor=target_anchor,
        )
        if not bool(getattr(paste_result, "ok", False)):
            logger.error(
                "agent.cv.snippet_paste_failed snippet_id=%s message=%s",
                snippet_id,
                getattr(paste_result, "message", ""),
            )
            return None, _failed(
                spec,
                "agent.cv.snippet_paste_failed",
                str(
                    getattr(paste_result, "message", "")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось вставить CV snippet.",
                    )
                ),
                {"adapter_key": adapter_key, "snippet_id": snippet_id},
            )
        before_summary, before_warnings, before_error = (
            _build_graph_validation_summary_from_spec(
                current_graph_spec,
                spec,
                adapter_key=adapter_key,
            )
        )
        if before_error is not None:
            return None, before_error
        after_summary, after_warnings, after_error = (
            _build_graph_validation_summary_from_spec(
                patched_spec,
                spec,
                adapter_key=adapter_key,
            )
        )
        if after_error is not None:
            return None, after_error
        previous_graph_spec_payload = serialize_graph_spec(current_graph_spec)
        patched_graph_spec_payload = serialize_graph_spec(patched_spec)
        pasted_nodes = list(getattr(paste_result, "nodes", []) or [])
        pasted_edges = list(getattr(paste_result, "edges", []) or [])
        pasted_frames = list(getattr(paste_result, "frames", []) or [])
        return {
            "adapter_key": adapter_key,
            "snippet": {
                "snippet_id": snippet_id,
                "title": str(getattr(snippet, "title", "") or snippet_id),
                "category": str(getattr(snippet, "category", "") or ""),
                "description": str(getattr(snippet, "description", "") or ""),
                "keywords": list(getattr(snippet, "keywords", ()) or ()),
                "export_policy": str(getattr(snippet, "export_policy", "") or ""),
                "output_kind": str(getattr(snippet, "output_kind", "") or ""),
            },
            "context_summary": {
                "nodes_before": len(
                    list(getattr(current_graph_spec, "nodes", []) or [])
                ),
                "edges_before": len(
                    list(getattr(current_graph_spec, "edges", []) or [])
                ),
                "nodes_after": len(list(getattr(patched_spec, "nodes", []) or [])),
                "edges_after": len(list(getattr(patched_spec, "edges", []) or [])),
                "pasted_nodes": len(pasted_nodes),
                "pasted_edges": len(pasted_edges),
                "pasted_frames": len(pasted_frames),
                "compatible": bool(after_summary.get("compatible")),
                "blockers": (
                    int((after_summary.get("finding_counts") or {}).get("blocker") or 0)
                    if isinstance(after_summary.get("finding_counts"), Mapping)
                    else 0
                ),
            },
            "target_anchor": list(target_anchor) if target_anchor is not None else None,
            "node_id_map": paste_result.node_id_map,
            "edge_id_map": paste_result.edge_id_map,
            "unresolved_inputs": [serialize_graph_edge(edge) for edge in paste_result.unresolved_inputs],
            "pasted_nodes": _graph_nodes_summary(
                type("_SnippetGraph", (), {"nodes": pasted_nodes, "edges": []})()
            ),
            "pasted_edges": _graph_edges_summary(
                type("_SnippetGraph", (), {"nodes": [], "edges": pasted_edges})()
            ),
            "previous_graph_spec": previous_graph_spec_payload,
            "previous_graph_authority_generation": (
                _current_graph_authority_generation(cv)
            ),
            "patched_graph_spec": patched_graph_spec_payload,
            "before_graph_validation": before_summary,
            "after_graph_validation": after_summary,
            "structural_diff": _graph_structural_diff(current_graph_spec, patched_spec),
            "snippet_warnings": [*before_warnings, *after_warnings],
        }, None
    except Exception as exc:
        logger.exception("agent.cv.snippet_preview_failed")
        return None, _failed(
            spec,
            "agent.cv.snippet_preview_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось подготовить CV snippet preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key, "snippet_id": snippet_id},
        )


def _resolve_save_snippet_payload(
    cv: object,
    request: ActionRequest,
    spec: ActionSpec,
    *,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    snippet_id = str(payload.get("snippet_id") or payload.get("id") or "").strip()
    title = str(payload.get("title") or snippet_id).strip()
    snippets_dir = str(payload.get("snippets_dir") or "").strip()
    if not snippet_id:
        logger.error("agent.cv.save_snippet_id_missing")
        return None, _failed(
            spec,
            "agent.cv.save_snippet_id_missing",
            QCoreApplication.translate("AgentMessages", "CV save snippet требует snippet_id."),
            {"adapter_key": adapter_key},
        )
    if not snippets_dir:
        logger.error("agent.cv.save_snippet_dir_missing")
        return None, _failed(
            spec,
            "agent.cv.save_snippet_dir_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "CV save snippet требует явный snippets_dir.",
            ),
            {"adapter_key": adapter_key, "snippet_id": snippet_id},
        )
    current_graph_spec, graph_error = _current_graph_spec(
        cv, spec, adapter_key=adapter_key
    )
    if graph_error is not None:
        return None, graph_error
    assert current_graph_spec is not None
    try:
        from screen_selector.cv.pipeline.method_graph_ui.user_snippets import (
            user_method_flow_snippet_path,
        )
        destination = user_method_flow_snippet_path(snippets_dir, snippet_id)
        from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
            build_selection_clipboard_package,
            serialize_clipboard_package,
        )

        node_ids = payload.get("node_ids")
        if not isinstance(node_ids, list) or not node_ids:
            node_ids = [
                str(node.id)
                for node in list(getattr(current_graph_spec, "nodes", []) or [])
            ]
        frame_ids = payload.get("frame_ids")
        if not isinstance(frame_ids, list):
            frame_ids = []
        package = build_selection_clipboard_package(
            current_graph_spec,
            node_ids=[str(item) for item in node_ids],
            frame_ids=[str(item) for item in frame_ids],
        )
        if package is None:
            logger.error("agent.cv.save_snippet_empty_selection")
            return None, _failed(
                spec,
                "agent.cv.save_snippet_empty_selection",
                QCoreApplication.translate(
                    "AgentMessages",
                    "CV save snippet не нашел nodes/frames для сохранения.",
                ),
                {"adapter_key": adapter_key, "snippet_id": snippet_id},
            )
        package_payload = serialize_clipboard_package(package)
    except Exception as exc:
        logger.exception("agent.cv.save_snippet_preview_failed")
        return None, _failed(
            spec,
            "agent.cv.save_snippet_preview_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось подготовить CV save snippet preview: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key, "snippet_id": snippet_id},
        )
    nodes_count = len(list(package_payload.get("nodes") or []))
    edges_count = len(list(package_payload.get("edges") or []))
    frames_count = len(list(package_payload.get("frames") or []))
    result = {
        "adapter_key": adapter_key,
        "snippets_dir": str(destination.parent),
        "destination_path": str(destination),
        "overwrite": bool(payload.get("overwrite")),
        "snippet": {
            "snippet_id": snippet_id,
            "title": title or snippet_id,
            "description": str(payload.get("description") or "").strip(),
            "keywords": [
                str(item)
                for item in list(payload.get("keywords") or [])
                if str(item or "").strip()
            ],
        },
        "package": package_payload,
        "context_summary": {
            "nodes": nodes_count,
            "edges": edges_count,
            "frames": frames_count,
        },
    }
    return result, None


def _graph_snippet_target_anchor(
    payload: Mapping[str, Any],
) -> tuple[float, float] | None:
    raw_anchor = (
        payload.get("target_anchor") or payload.get("anchor") or payload.get("position")
    )
    if raw_anchor is None:
        return None
    if isinstance(raw_anchor, Mapping):
        raw_x = raw_anchor.get("x")
        raw_y = raw_anchor.get("y")
    elif isinstance(raw_anchor, (list, tuple)) and len(raw_anchor) >= 2:
        raw_x = raw_anchor[0]
        raw_y = raw_anchor[1]
    else:
        return None
    try:
        return float(raw_x), float(raw_y)
    except Exception:
        return None


def _apply_graph_patch_operations(
    operations_payload: list[object],
    *,
    current_graph_spec,
    spec: ActionSpec,
    adapter_key: str,
    panel=None,
    node_metadata=None,
    definition_depth=0,
):
    from copy import deepcopy
    from screen_selector.cv.pipeline.method_graph_ui.edit_ops import (
        add_graph_node,
        connect_graph_nodes,
        disconnect_graph_edge,
        move_graph_edge,
        remove_graph_node,
        update_graph_node,
    )
    from screen_selector.cv.pipeline.method_graph_ui.catalog import (
        get_graph_node_authoring_catalog,
        graph_spec_cv_mode,
    )

    patched_spec = deepcopy(current_graph_spec)
    cv_mode = graph_spec_cv_mode(patched_spec)
    catalog = get_graph_node_authoring_catalog(cv_mode, execution_family=patched_spec.execution_family)
    normalized_ops: list[dict[str, Any]] = []
    warnings: list[str] = []
    batch_node_aliases: dict[str, str] = {}

    def configure_new_node(node, operation):
        patch = operation.get("params", {})
        node.params.update(seed_new_operation_params(
            panel, node.node_type, cv_mode=cv_mode, explicit_params=patch))
        if not patch:
            return None
        params, error = _normalize_graph_node_param_patch(
            node, patch, cv_mode=cv_mode, spec=spec, adapter_key=adapter_key)
        if error is not None:
            return error
        # Later connect operations in this batch already use the instance keys.
        edited = update_graph_node(patched_spec, node.id, params=params)
        if not edited.ok:
            return _failed(spec, "agent.cv.graph_patch_update_node_failed", edited.message,
                           {"adapter_key": adapter_key})
        return None

    for index, raw_op in enumerate(operations_payload):
        if not isinstance(raw_op, Mapping):
            logger.error("agent.cv.graph_patch_operation_invalid")
            return (
                None,
                normalized_ops,
                warnings,
                ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.cv.graph_patch_operation_invalid",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Каждая graph patch operation должна быть mapping payload.",
                    ),
                    details={"adapter_key": adapter_key, "operation": raw_op},
                ),
            )
        raw_op, alias_error = _expand_graph_batch_aliases(
            raw_op,
            batch_node_aliases,
            spec=spec,
            adapter_key=adapter_key,
        )
        if alias_error is not None:
            return None, normalized_ops, warnings, alias_error
        op = str(raw_op.get("op") or "").strip().lower()
        seed = (node_metadata or {}).get(index)
        if seed and (patched_spec.execution_family != "temporal" or op not in {"add_node", "update_node"}):
            return None, normalized_ops, warnings, _failed(
                spec, "agent.sequence.temporal_graph_seed_required", "Seed boxes require a temporal tracker.")
        if definition_depth and (op == "publish_code" or seed or "seed_bbox" in (raw_op.get("params") or {})):
            return None, normalized_ops, warnings, _failed(
                spec, "agent.cv.graph_definition_operation_invalid", "Unsupported nested action.")
        if op == "patch_definition":
            from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import (
                COMPOSITION_NODES, MAX_DEFINITION_DEPTH, validate_definition,
            )
            from .cv_graph_settings import publish_body

            node = _graph_node_by_id(patched_spec, raw_op.get("node_id"))
            if definition_depth >= MAX_DEFINITION_DEPTH or node is None or node.node_type not in COMPOSITION_NODES:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.graph_definition_target_invalid", "Choose a composition node by ID in the current graph.")
            try:
                definition, body = validate_definition(node.params["definition"])
                if definition["revision"] != raw_op.get("expected_revision"):
                    raise ValueError(f"Expected definition revision {definition['revision']}.")
                body_ops = raw_op["operations"]
                if not isinstance(body_ops, list) or len(body_ops) > 32:
                    raise ValueError("Provide up to 32 body operations.")
                edited, normalized, notes, error = _apply_graph_patch_operations(
                    body_ops, current_graph_spec=body, spec=spec, adapter_key=adapter_key,
                    panel=panel, definition_depth=definition_depth + 1)
                if error is not None:
                    return None, normalized_ops, warnings, error
                params = publish_body(node, raw_op, edited, normalized)
                result = update_graph_node(patched_spec, node.id, params=params)
                if not result.ok:
                    raise ValueError(result.message)
            except (TypeError, ValueError, KeyError) as exc:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.graph_definition_invalid", str(exc))
            warnings.extend(notes)
            normalized_ops.append({"op": op, "node_id": node.id,
                                   "revision": params["definition"]["revision"],
                                   "definition_id": params["definition"]["id"],
                                   "outputs": params["definition"]["outputs"],
                                   "operations": _graph_operation_digest(normalized)})
            continue
        if op in {"auto_layout", "autolayout", "layout"}:
            layout_result, layout_error = _auto_layout_graph_spec(
                patched_spec,
                raw_op,
                spec=spec,
                adapter_key=adapter_key,
            )
            if layout_error is not None:
                return None, normalized_ops, warnings, layout_error
            normalized_ops.append({"op": "auto_layout", **layout_result})
            continue
        if op in {"insert_node", "insert"}:
            token = str(
                raw_op.get("node_type")
                or raw_op.get("type")
                or raw_op.get("node")
                or ""
            ).strip()
            resolved_type, type_error = _resolve_graph_node_type_token(
                token, catalog, spec=spec, adapter_key=adapter_key,
                unknown_code="agent.cv.graph_patch_unknown_insert_node",
            )
            if type_error is not None:
                return None, normalized_ops, warnings, type_error
            edge_id, edge_error = _resolve_graph_edge_reference(
                patched_spec,
                raw_op,
                spec=spec,
                adapter_key=adapter_key,
            )
            if edge_error is not None:
                return None, normalized_ops, warnings, edge_error
            edge = next(
                (
                    item
                    for item in list(getattr(patched_spec, "edges", []) or [])
                    if str(getattr(item, "id", "") or "") == edge_id
                ),
                None,
            )
            source_node = _graph_node_by_id(
                patched_spec, getattr(edge, "source_node_id", "")
            )
            target_node = _graph_node_by_id(
                patched_spec, getattr(edge, "target_node_id", "")
            )
            if source_node is None or target_node is None:
                logger.error(
                    "agent.cv.graph_patch_insert_edge_nodes_missing edge_id=%s",
                    edge_id,
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_insert_edge_nodes_missing",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Не удалось найти узлы исходного CV graph edge.",
                        ),
                        details={"adapter_key": adapter_key, "edge_id": edge_id},
                    ),
                )
            position = _graph_midpoint_position(source_node, target_node)
            add_result = add_graph_node(
                patched_spec,
                resolved_type,
                title=str(raw_op.get("title") or "").strip() or None,
                position=position,
            )
            if not bool(getattr(add_result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_insert_add_node_failed message=%s",
                    getattr(add_result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_insert_add_node_failed",
                        message=str(
                            getattr(add_result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось добавить вставляемый graph node.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            inserted_node = getattr(add_result, "node", None)
            params_error = configure_new_node(inserted_node, raw_op)
            if params_error is not None:
                return None, normalized_ops, warnings, params_error
            source_output = _graph_port_by_key(
                getattr(source_node, "outputs", ()),
                getattr(edge, "source_port_key", ""),
            )
            target_input = _graph_port_by_key(
                getattr(target_node, "inputs", ()),
                getattr(edge, "target_port_key", ""),
            )
            inputs = [p for p in inserted_node.inputs if p.kind == getattr(source_output, "kind", None)]
            outputs = [p for p in inserted_node.outputs if p.kind == getattr(target_input, "kind", None)]
            inserted_input = _insertion_port(inputs, raw_op.get("input_port_key"))
            inserted_output = _insertion_port(outputs, raw_op.get("output_port_key"))
            if inserted_input is None or inserted_output is None:
                ambiguous = ((len(inputs) > 1 and not raw_op.get("input_port_key"))
                             or (len(outputs) > 1 and not raw_op.get("output_port_key")))
                return None, normalized_ops, warnings, ActionResult.failed(
                    kind=spec.kind, competence=spec.competence,
                    code=("agent.cv.graph_patch_insert_ports_ambiguous" if ambiguous
                          else "agent.cv.graph_patch_insert_ports_incompatible"),
                    message=("Choose compatible input_port_key and output_port_key for the inserted node. "
                             f"Inputs: {[p.key for p in inputs]}, outputs: {[p.key for p in outputs]}."),
                    details={"adapter_key": adapter_key, "node_type": resolved_type, "edge_id": edge_id,
                             "inputs": [{"key": p.key, "kind": p.kind, "label": p.label} for p in inputs],
                             "outputs": [{"key": p.key, "kind": p.kind, "label": p.label} for p in outputs]},
                )
            disconnect_result = disconnect_graph_edge(patched_spec, edge_id)
            first_result = connect_graph_nodes(
                patched_spec,
                source_node_id=str(getattr(source_node, "id", "") or ""),
                source_port_key=str(getattr(source_output, "key", "") or ""),
                target_node_id=str(getattr(inserted_node, "id", "") or ""),
                target_port_key=str(getattr(inserted_input, "key", "") or ""),
                enabled=edge.enabled,
            )
            second_result = connect_graph_nodes(
                patched_spec,
                source_node_id=str(getattr(inserted_node, "id", "") or ""),
                source_port_key=str(getattr(inserted_output, "key", "") or ""),
                target_node_id=str(getattr(target_node, "id", "") or ""),
                target_port_key=str(getattr(target_input, "key", "") or ""),
                input_order=edge.input_order,
                enabled=edge.enabled,
            )
            if not all(
                bool(getattr(result, "ok", False))
                for result in (disconnect_result, first_result, second_result)
            ):
                logger.error(
                    "agent.cv.graph_patch_insert_connect_failed edge_id=%s", edge_id
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_insert_connect_failed",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Не удалось атомарно вставить CV graph node в выбранное ребро.",
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            normalized_ops.append(
                {
                    "op": "insert_node",
                    "node_type": resolved_type,
                    "node_id": str(getattr(inserted_node, "id", "") or ""),
                    "replaced_edge_id": edge_id,
                    "input_port_key": inserted_input.key,
                    "output_port_key": inserted_output.key,
                    "input_order": edge.input_order,
                    "edge_ids": [
                        str(
                            getattr(getattr(first_result, "edge", None), "id", "") or ""
                        ),
                        str(
                            getattr(getattr(second_result, "edge", None), "id", "")
                            or ""
                        ),
                    ],
                }
            )
            alias_error = _register_graph_batch_alias(
                raw_op,
                str(getattr(inserted_node, "id", "") or ""),
                batch_node_aliases,
                spec=spec,
                adapter_key=adapter_key,
            )
            if alias_error is not None:
                return None, normalized_ops, warnings, alias_error
            if str(raw_op.get("as") or "").strip():
                normalized_ops[-1]["as"] = str(raw_op.get("as") or "").strip()
            continue
        if op in {"add_node", "append_node", "add"}:
            token = str(
                raw_op.get("node_type")
                or raw_op.get("type")
                or raw_op.get("node")
                or ""
            ).strip()
            resolved_type, type_error = _resolve_graph_node_type_token(
                token, catalog, spec=spec, adapter_key=adapter_key,
                unknown_code="agent.cv.graph_patch_unknown_node",
            )
            if type_error is not None:
                return None, normalized_ops, warnings, type_error
            title = str(raw_op.get("title") or "").strip() or None
            position = _graph_patch_position(
                raw_op, len(list(getattr(patched_spec, "nodes", []) or []))
            )
            result = add_graph_node(
                patched_spec, resolved_type, title=title, position=position
            )
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_add_node_failed message=%s",
                    getattr(result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_add_node_failed",
                        message=str(
                            getattr(result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось добавить graph node.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            node = getattr(result, "node", None)
            if seed:
                if node.node_type != "temporal_tracker":
                    return None, normalized_ops, warnings, _failed(
                        spec, "agent.sequence.temporal_graph_seed_required", "Seed boxes require a temporal tracker.")
                node.metadata.update(seed)
            params_error = configure_new_node(node, raw_op)
            if params_error is not None:
                return None, normalized_ops, warnings, params_error
            normalized_ops.append(
                {
                    "op": "add_node",
                    "node_type": resolved_type,
                    "node_id": str(getattr(node, "id", "") or ""),
                }
            )
            alias_error = _register_graph_batch_alias(
                raw_op,
                str(getattr(node, "id", "") or ""),
                batch_node_aliases,
                spec=spec,
                adapter_key=adapter_key,
            )
            if alias_error is not None:
                return None, normalized_ops, warnings, alias_error
            if str(raw_op.get("as") or "").strip():
                normalized_ops[-1]["as"] = str(raw_op.get("as") or "").strip()
            if resolved_type != token:
                warnings.append(f"normalized graph node {token!r} -> {resolved_type!r}")
            continue
        if op in {"remove_node", "delete_node"}:
            node_reference = str(
                raw_op.get("node_id") or raw_op.get("id") or raw_op.get("node") or ""
            ).strip()
            if not node_reference:
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_remove_node_reference_missing",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Graph patch remove_node требует node_id или уникальную ссылку "
                            "на узел.",
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            node_id, resolve_error = _resolve_graph_node_reference(
                patched_spec,
                node_reference,
                spec=spec,
                adapter_key=adapter_key,
            )
            if resolve_error is not None:
                return None, normalized_ops, warnings, resolve_error
            reconnect = bool(raw_op.get("reconnect", False))
            incoming = [
                edge
                for edge in list(getattr(patched_spec, "edges", []) or [])
                if str(getattr(edge, "target_node_id", "") or "") == node_id
                and bool(getattr(edge, "enabled", True))
            ]
            outgoing = [
                edge
                for edge in list(getattr(patched_spec, "edges", []) or [])
                if str(getattr(edge, "source_node_id", "") or "") == node_id
                and bool(getattr(edge, "enabled", True))
            ]
            reconnect_payload = None
            if reconnect:
                if len(incoming) != 1 or len(outgoing) != 1:
                    logger.error(
                        "agent.cv.graph_patch_remove_node_reconnect_ambiguous node_id=%s incoming=%s outgoing=%s",
                        node_id,
                        len(incoming),
                        len(outgoing),
                    )
                    return (
                        None,
                        normalized_ops,
                        warnings,
                        ActionResult.failed(
                            kind=spec.kind,
                            competence=spec.competence,
                            code="agent.cv.graph_patch_remove_node_reconnect_ambiguous",
                            message=(
                                QCoreApplication.translate(
                                    "AgentMessages",
                                    "Reconnect требует ровно одно входящее и одно "
                                    "исходящее активное ребро удаляемого узла.",
                                )
                            ),
                            details={
                                "adapter_key": adapter_key,
                                "node_id": node_id,
                                "incoming_count": len(incoming),
                                "outgoing_count": len(outgoing),
                            },
                        ),
                    )
                reconnect_payload = {
                    "input_order": outgoing[0].input_order,
                    "source_node_id": str(
                        getattr(incoming[0], "source_node_id", "") or ""
                    ),
                    "source_port_key": str(
                        getattr(incoming[0], "source_port_key", "") or ""
                    ),
                    "target_node_id": str(
                        getattr(outgoing[0], "target_node_id", "") or ""
                    ),
                    "target_port_key": str(
                        getattr(outgoing[0], "target_port_key", "") or ""
                    ),
                }
            result = remove_graph_node(patched_spec, node_id)
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_remove_node_failed message=%s",
                    getattr(result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_remove_node_failed",
                        message=str(
                            getattr(result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось удалить graph node.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            reconnected_edge_id = ""
            if reconnect_payload is not None:
                reconnect_result = connect_graph_nodes(
                    patched_spec, **reconnect_payload
                )
                if not bool(getattr(reconnect_result, "ok", False)):
                    logger.error(
                        "agent.cv.graph_patch_remove_node_reconnect_failed message=%s",
                        getattr(reconnect_result, "message", ""),
                    )
                    return (
                        None,
                        normalized_ops,
                        warnings,
                        ActionResult.failed(
                            kind=spec.kind,
                            competence=spec.competence,
                            code="agent.cv.graph_patch_remove_node_reconnect_failed",
                            message=str(
                                getattr(reconnect_result, "message", "")
                                or QCoreApplication.translate(
                                    "AgentMessages",
                                    "Не удалось соединить соседние узлы после удаления.",
                                )
                            ),
                            details={
                                "adapter_key": adapter_key,
                                "operation": dict(raw_op),
                            },
                        ),
                    )
                reconnected_edge_id = str(
                    getattr(getattr(reconnect_result, "edge", None), "id", "") or ""
                )
            normalized_ops.append(
                {
                    "op": "remove_node",
                    "node_id": node_id,
                    "reconnect": reconnect,
                    "reconnected_edge_id": reconnected_edge_id,
                }
            )
            if node_id != node_reference:
                warnings.append(
                    f"resolved graph node {node_reference!r} -> {node_id!r}"
                )
            continue
        if op in {"remove_type", "remove_node_type"}:
            token = str(
                raw_op.get("node_type")
                or raw_op.get("type")
                or raw_op.get("node")
                or ""
            ).strip()
            resolved_type, type_error = _resolve_graph_node_type_token(
                token, catalog, spec=spec, adapter_key=adapter_key,
                unknown_code="agent.cv.graph_patch_unknown_remove_node",
            )
            if type_error is not None:
                return None, normalized_ops, warnings, type_error
            node_ids = [
                str(getattr(node, "id", "") or "")
                for node in list(getattr(patched_spec, "nodes", []) or [])
                if str(getattr(node, "node_type", "") or "") == resolved_type
            ]
            for node_id in node_ids:
                result = remove_graph_node(patched_spec, node_id)
                if not bool(getattr(result, "ok", False)):
                    logger.error(
                        "agent.cv.graph_patch_remove_node_failed message=%s",
                        getattr(result, "message", ""),
                    )
                    return (
                        None,
                        normalized_ops,
                        warnings,
                        ActionResult.failed(
                            kind=spec.kind,
                            competence=spec.competence,
                            code="agent.cv.graph_patch_remove_node_failed",
                            message=str(
                                getattr(result, "message", "")
                                or QCoreApplication.translate(
                                    "AgentMessages",
                                    "Не удалось удалить graph node.",
                                )
                            ),
                            details={
                                "adapter_key": adapter_key,
                                "operation": dict(raw_op),
                            },
                        ),
                    )
            if not node_ids:
                warnings.append(f"remove_type skipped: {resolved_type!r} not present")
            normalized_ops.append(
                {
                    "op": "remove_type",
                    "node_type": resolved_type,
                    "removed": len(node_ids),
                }
            )
            continue
        if op in {"move_node", "move"}:
            node_reference = str(
                raw_op.get("node_id") or raw_op.get("id") or raw_op.get("node") or ""
            ).strip()
            raw_position = raw_op.get("position")
            if (
                not node_reference
                or not isinstance(raw_position, (list, tuple))
                or len(raw_position) < 2
            ):
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_move_payload_invalid",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Graph patch move_node требует node_id и position [x, y].",
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            try:
                position = (float(raw_position[0]), float(raw_position[1]))
            except Exception:
                logger.error(
                    "agent.cv.graph_patch_move_position_invalid position=%r",
                    raw_position,
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_move_position_invalid",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Координаты CV graph node должны быть числами.",
                        ),
                        details={"adapter_key": adapter_key, "position": raw_position},
                    ),
                )
            node_id, resolve_error = _resolve_graph_node_reference(
                patched_spec,
                node_reference,
                spec=spec,
                adapter_key=adapter_key,
            )
            if resolve_error is not None:
                return None, normalized_ops, warnings, resolve_error
            node = _graph_node_by_id(patched_spec, node_id)
            previous_position = tuple(
                getattr(node, "position", (0.0, 0.0)) or (0.0, 0.0)
            )
            node.position = position
            normalized_ops.append(
                {
                    "op": "move_node",
                    "node_id": node_id,
                    "previous_position": [
                        float(previous_position[0]),
                        float(previous_position[1]),
                    ],
                    "position": [position[0], position[1]],
                }
            )
            if node_id != node_reference:
                warnings.append(
                    f"resolved graph node {node_reference!r} -> {node_id!r}"
                )
            continue
        if op == "publish_code":
            try:
                publication = publish_node_code(patched_spec, raw_op)
            except (TypeError, ValueError) as exc:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.graph_code_publication_invalid", str(exc), {"adapter_key": adapter_key},
                )
            normalized_ops.append({"op": op, "node_id": publication["node_id"], "publication": publication})
            continue
        if op == "update_node":
            node_reference = str(
                raw_op.get("node_id") or raw_op.get("id") or ""
            ).strip()
            if not node_reference:
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_update_node_id_missing",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Graph patch update_node требует node_id.",
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            node_id, resolve_error = _resolve_graph_node_reference(
                patched_spec,
                node_reference,
                spec=spec,
                adapter_key=adapter_key,
            )
            if resolve_error is not None:
                return None, normalized_ops, warnings, resolve_error
            params = raw_op.get("params")
            normalized_params = None
            if isinstance(params, Mapping):
                node = _graph_node_by_id(patched_spec, node_id)
                if seed:
                    if node.node_type != "temporal_tracker":
                        return None, normalized_ops, warnings, _failed(
                            spec, "agent.sequence.temporal_graph_seed_required", "Seed boxes require a temporal tracker.")
                    node.metadata.update(seed)
                normalized_params, params_error = _normalize_graph_node_param_patch(
                    node,
                    params,
                    cv_mode=cv_mode,
                    spec=spec,
                    adapter_key=adapter_key,
                )
                if params_error is not None:
                    return None, normalized_ops, warnings, params_error
            result = update_graph_node(
                patched_spec,
                node_id,
                title=str(raw_op.get("title") or "").strip() or None,
                enabled=(
                    raw_op.get("enabled")
                    if isinstance(raw_op.get("enabled"), bool)
                    else None
                ),
                params=normalized_params,
            )
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_update_node_failed message=%s",
                    getattr(result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_update_node_failed",
                        message=str(
                            getattr(result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось обновить graph node.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            normalized_operation = {"op": "update_node", "node_id": node_id}
            if normalized_params is not None:
                normalized_operation["params"] = normalized_params
            normalized_ops.append(normalized_operation)
            if node_id != node_reference:
                warnings.append(
                    f"resolved graph node {node_reference!r} -> {node_id!r}"
                )
            continue
        if op == "move_edge":
            edge_id, error = _resolve_graph_edge_reference(
                patched_spec, raw_op, spec=spec, adapter_key=adapter_key)
            if error is not None:
                return None, normalized_ops, warnings, error
            order = raw_op.get("input_order")
            if type(order) is not int:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.graph_patch_input_order_missing", "move_edge requires input_order.")
            result = move_graph_edge(patched_spec, edge_id, order)
            if not result.ok:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.graph_patch_move_edge_failed", result.message)
            normalized_ops.append({"op": op, "edge_id": edge_id, "input_order": order})
            continue
        if op in {"connect", "connect_nodes"}:
            source_node_reference = str(
                raw_op.get("source_node_id") or raw_op.get("source") or ""
            ).strip()
            source_port_key = str(
                raw_op.get("source_port_key") or raw_op.get("source_port") or ""
            ).strip()
            target_node_reference = str(
                raw_op.get("target_node_id") or raw_op.get("target") or ""
            ).strip()
            target_port_key = str(
                raw_op.get("target_port_key") or raw_op.get("target_port") or ""
            ).strip()
            if (
                not source_node_reference
                or not source_port_key
                or not target_node_reference
                or not target_port_key
            ):
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_connect_payload_missing",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Graph patch connect требует "
                            "source_node_id/source_port_key/target_node_id/target_port_key.",
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            source_node_id, source_error = _resolve_graph_node_reference(
                patched_spec,
                source_node_reference,
                spec=spec,
                adapter_key=adapter_key,
            )
            if source_error is not None:
                return None, normalized_ops, warnings, source_error
            target_node_id, target_error = _resolve_graph_node_reference(
                patched_spec,
                target_node_reference,
                spec=spec,
                adapter_key=adapter_key,
            )
            if target_error is not None:
                return None, normalized_ops, warnings, target_error
            result = connect_graph_nodes(
                patched_spec,
                source_node_id=source_node_id,
                source_port_key=source_port_key,
                target_node_id=target_node_id,
                target_port_key=target_port_key,
                input_order=raw_op.get("input_order"),
                enabled=raw_op.get("enabled", True),
            )
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_connect_failed message=%s",
                    getattr(result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_connect_failed",
                        message=str(
                            getattr(result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось соединить graph nodes.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            edge = getattr(result, "edge", None)
            normalized_ops.append(
                {
                    "op": "connect",
                    "input_order": edge.input_order,
                    "enabled": edge.enabled,
                    "edge_id": str(getattr(edge, "id", "") or ""),
                    "source_node_id": source_node_id,
                    "source_port_key": source_port_key,
                    "target_node_id": target_node_id,
                    "target_port_key": target_port_key,
                }
            )
            if source_node_id != source_node_reference:
                warnings.append(
                    f"resolved graph node {source_node_reference!r} -> {source_node_id!r}"
                )
            if target_node_id != target_node_reference:
                warnings.append(
                    f"resolved graph node {target_node_reference!r} -> {target_node_id!r}"
                )
            continue
        if op in {"disconnect_edge", "disconnect"}:
            edge_id = str(raw_op.get("edge_id") or raw_op.get("id") or "").strip()
            if not edge_id:
                edge_id, resolve_error = _resolve_graph_edge_reference(
                    patched_spec,
                    raw_op,
                    spec=spec,
                    adapter_key=adapter_key,
                )
                if resolve_error is not None:
                    return None, normalized_ops, warnings, resolve_error
            result = disconnect_graph_edge(patched_spec, edge_id)
            if not bool(getattr(result, "ok", False)):
                logger.error(
                    "agent.cv.graph_patch_disconnect_edge_failed message=%s",
                    getattr(result, "message", ""),
                )
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.graph_patch_disconnect_edge_failed",
                        message=str(
                            getattr(result, "message", "")
                            or QCoreApplication.translate(
                                "AgentMessages",
                                "Не удалось удалить graph edge.",
                            )
                        ),
                        details={"adapter_key": adapter_key, "operation": dict(raw_op)},
                    ),
                )
            normalized_ops.append({"op": "disconnect_edge", "edge_id": edge_id})
            continue
        return (
            None,
            normalized_ops,
            warnings,
            ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.graph_patch_op_unsupported",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Неподдерживаемая graph patch operation: {op!r}",
                ).format(op=op),
                details={"adapter_key": adapter_key, "operation": dict(raw_op)},
            ),
        )
    return patched_spec, normalized_ops, warnings, None


def _expand_graph_batch_aliases(
    operation: Mapping[str, Any],
    aliases: Mapping[str, str],
    *,
    spec: ActionSpec,
    adapter_key: str,
) -> tuple[dict[str, Any], ActionResult | None]:
    expanded = dict(operation)
    reference_keys = (
        "node_id",
        "id",
        "node",
        "source_node_id",
        "source",
        "target_node_id",
        "target",
    )
    for key in reference_keys:
        value = expanded.get(key)
        token = str(value or "").strip()
        if not token.startswith("$"):
            continue
        alias = token[1:].strip()
        node_id = str(aliases.get(alias) or "")
        if not alias or not node_id:
            logger.error("agent.cv.graph_patch_batch_alias_missing alias=%s", alias)
            return expanded, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.graph_patch_batch_alias_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Batch alias CV graph node не найден: {token!r}",
                ).format(token=token),
                details={"adapter_key": adapter_key, "alias": alias},
            )
        expanded[key] = node_id
    return expanded, None


def _register_graph_batch_alias(
    operation: Mapping[str, Any],
    node_id: str,
    aliases: dict[str, str],
    *,
    spec: ActionSpec,
    adapter_key: str,
) -> ActionResult | None:
    alias = str(operation.get("as") or "").strip()
    if not alias:
        return None
    if alias.startswith("$"):
        alias = alias[1:].strip()
    if not alias or any(char.isspace() for char in alias):
        logger.error("agent.cv.graph_patch_batch_alias_invalid alias=%s", alias)
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_batch_alias_invalid",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Batch alias должен быть непустым идентификатором без пробелов.",
            ),
            details={"adapter_key": adapter_key, "alias": alias},
        )
    if alias in aliases:
        logger.error("agent.cv.graph_patch_batch_alias_duplicate alias=%s", alias)
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_batch_alias_duplicate",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Batch alias уже объявлен: {alias!r}",
            ).format(alias=alias),
            details={"adapter_key": adapter_key, "alias": alias},
        )
    aliases[alias] = str(node_id or "")
    return None


def _graph_patch_position(raw_op: Mapping[str, Any], index: int) -> tuple[float, float]:
    raw_position = raw_op.get("position")
    if isinstance(raw_position, (list, tuple)) and len(raw_position) >= 2:
        try:
            return float(raw_position[0]), float(raw_position[1])
        except Exception:
            logger.error(
                "agent.cv.graph_patch_position_invalid position=%r", raw_position
            )
    return float(index * 260), 0.0


def _graph_midpoint_position(
    source_node: object, target_node: object
) -> tuple[float, float]:
    source_position = tuple(getattr(source_node, "position", (0.0, 0.0)) or (0.0, 0.0))
    target_position = tuple(getattr(target_node, "position", (0.0, 0.0)) or (0.0, 0.0))
    return (
        (float(source_position[0]) + float(target_position[0])) / 2.0,
        (float(source_position[1]) + float(target_position[1])) / 2.0,
    )


def _auto_layout_graph_spec(
    graph_spec: object,
    operation: Mapping[str, Any],
    *,
    spec: ActionSpec,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    from screen_selector.cv.pipeline.method_graph_ui.graph_layout import auto_layout_graph

    try:
        horizontal_spacing = max(
            180.0,
            min(float(operation.get("horizontal_spacing", 280) or 280), 520.0),
        )
        vertical_spacing = max(
            120.0,
            min(float(operation.get("vertical_spacing", 180) or 180), 360.0),
        )
    except Exception:
        logger.error(
            "agent.cv.graph_patch_auto_layout_spacing_invalid operation=%s",
            operation,
        )
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_auto_layout_spacing_invalid",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Интервалы CV graph auto-layout должны быть числами.",
            ),
            details={"adapter_key": adapter_key, "operation": dict(operation)},
        )
    try:
        positions = auto_layout_graph(
            graph_spec,
            horizontal_spacing=horizontal_spacing,
            vertical_spacing=vertical_spacing,
        )
    except Exception as exc:
        logger.exception("agent.cv.graph_patch_auto_layout_compile_failed")
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_auto_layout_compile_failed",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Не удалось построить порядок CV graph для auto-layout: {exc}",
            ).format(exc=exc),
            details={"adapter_key": adapter_key},
        )
    return {
        "horizontal_spacing": horizontal_spacing,
        "vertical_spacing": vertical_spacing,
        "positions": {key: list(point) for key, point in positions.items()},
    }, None


def _graph_node_by_id(graph_spec: object, node_id: object):
    target = str(node_id or "")
    return next(
        (
            node
            for node in list(getattr(graph_spec, "nodes", []) or [])
            if str(getattr(node, "id", "") or "") == target
        ),
        None,
    )


def _normalize_graph_node_param_patch(
    node: object,
    patch: Mapping[str, Any],
    *,
    cv_mode: object,
    spec: ActionSpec,
    adapter_key: str,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    from screen_selector.cv.methods.core.param_normalization import (
        normalize_params_against_schema,
    )
    from screen_selector.cv.pipeline.registry import (
        get_step_definitions_from_registry,
        remap_step_param_aliases,
    )

    node_type = str(getattr(node, "node_type", "") or "").strip()
    from screen_selector.cv.pipeline.method_graph_ui.control_contracts import control_defaults, validate_control_params

    from .cv_graph_settings import graph_settings

    try:
        settings = graph_settings(node_type, node.params, patch, cv_mode)
    except (ValueError, TypeError) as exc:
        return None, _failed(spec, "agent.cv.graph_patch_node_params_invalid", str(exc),
                             {"adapter_key": adapter_key, "node_type": node_type})
    if settings is not None:
        return settings, None
    if control_defaults(node_type) is not None:
        # Control nodes are graph operations, not linear steps. Validate the
        # complete instance (e.g. a threshold change keeps its old operator).
        merged = {**node.params, **patch}
        try:
            validate_control_params(node_type, merged)
        except (ValueError, TypeError) as exc:
            return None, ActionResult.failed(kind=spec.kind, competence=spec.competence,
                code="agent.cv.graph_patch_node_params_invalid", message=str(exc),
                details={"adapter_key": adapter_key, "node_type": node_type})
        return merged, None
    remapped = remap_step_param_aliases(node_type, dict(patch))
    if node_type == "python_code":
        from .cv_pipeline_authoring import PROTECTED_CODE_PARAMS
        if set(remapped) & PROTECTED_CODE_PARAMS:
            return None, ActionResult.failed(kind=spec.kind, competence=spec.competence,
                code="agent.cv.graph_code_params_protected",
                message=QCoreApplication.translate("AgentCVCodeReview", "Источник и доверие к коду изменяются только через публикацию и подтверждение проверки."))
    try:
        _validate_structured_graph_params(node_type, remapped)
    except ValueError as exc:
        return None, ActionResult.failed(kind=spec.kind, competence=spec.competence,
                                        code="agent.cv.graph_structured_params_invalid", message=str(exc))
    definitions = get_step_definitions_from_registry(cv_mode=cv_mode)
    definition = definitions.get(node_type)
    schema = (
        tuple(getattr(definition, "params", ()) or ()) if definition is not None else ()
    )
    if not schema:
        logger.error(
            "agent.cv.graph_patch_node_params_schema_missing node_type=%s",
            node_type,
        )
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_node_params_schema_missing",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Для CV graph node {node_type!r} нет типизированной схемы параметров.",
            ).format(node_type=node_type),
            details={"adapter_key": adapter_key, "node_type": node_type},
        )
    schema_names = {
        str(getattr(param, "name", "") or "").strip()
        for param in schema
        if str(getattr(param, "name", "") or "").strip()
    }
    unknown_keys = sorted(key for key in remapped if key not in schema_names)
    if unknown_keys:
        logger.error(
            "agent.cv.graph_patch_node_params_unknown node_type=%s keys=%s",
            node_type,
            unknown_keys,
        )
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_node_params_unknown",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Неизвестные параметры CV graph node {node_type!r}: {items}.",
            ).format(node_type=node_type, items=', '.join(unknown_keys)),
            details={
                "adapter_key": adapter_key,
                "node_type": node_type,
                "unknown_keys": unknown_keys,
            },
        )
    normalized_patch = normalize_params_against_schema(
        schema,
        remapped,
        include_defaults=False,
    )
    failed_keys = sorted(key for key in remapped if key not in normalized_patch)
    if failed_keys:
        logger.error(
            "agent.cv.graph_patch_node_params_invalid node_type=%s keys=%s",
            node_type,
            failed_keys,
        )
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_node_params_invalid",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Некорректные значения параметров CV graph node: {items}.",
            ).format(items=', '.join(failed_keys)),
            details={
                "adapter_key": adapter_key,
                "node_type": node_type,
                "invalid_keys": failed_keys,
            },
        )
    merged = dict(getattr(node, "params", {}) or {})
    merged.update(normalized_patch)
    if node_type == "python_code" and merged != node.params:
        merged["trusted_code"] = False
    return merged, None


def _validate_structured_graph_params(node_type, params):
    """Validate structured graph fields with the corresponding CV owner."""
    if node_type == "python_code":
        from .cv_pipeline_authoring import PROTECTED_CODE_PARAMS
        if set(params or {}) & PROTECTED_CODE_PARAMS:
            raise ValueError("Published code and trust require the source publication/review boundary.")
    for key, value in dict(params or {}).items():
        if node_type == "ai_request" and key == "contract":
            from screen_selector.cv.programmable.contracts import resolve_contract
            resolve_contract({"contract": value}, node_type)
        elif node_type == "layout_regions" and key == "rules":
            from vision.cv_algorithms.layout_regions import validate_layout_rules
            validate_layout_rules(value)
        elif isinstance(value, Mapping) or key in {"rules", "contract"}:
            raise ValueError("Structured graph parameters are allowed only for layout_regions.rules and ai_request.contract.")


def _graph_port_by_key(ports: object, port_key: object):
    target = str(port_key or "")
    return next(
        (
            port
            for port in tuple(ports or ())
            if str(getattr(port, "key", "") or "") == target
        ),
        None,
    )


def _insertion_port(ports, key):
    if key is not None:
        return _graph_port_by_key(ports, key)
    return ports[0] if len(ports) == 1 else None


def _build_graph_draft_spec(
    nodes_payload: list[object],
    *,
    auto_connect: bool,
    cv_mode: object,
    execution_family: object,
    spec: ActionSpec,
    adapter_key: str,
    panel=None,
    node_metadata: Mapping[int, dict] | None = None,
):
    from screen_selector.cv.pipeline.method_graph_ui.catalog import (
        build_graph_node,
        get_graph_node_authoring_catalog,
    )
    from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        GraphOutputBinding,
        GraphSpec,
    )

    catalog = get_graph_node_authoring_catalog(cv_mode, execution_family=str(execution_family or "frame"))
    nodes = []
    normalized_nodes: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, raw_node in enumerate(nodes_payload):
        node_type, params, title = _resolve_graph_draft_node_payload(raw_node)
        if not node_type:
            logger.error("agent.cv.graph_draft_node_invalid index=%s", index)
            return (
                None,
                normalized_nodes,
                [],
                warnings,
                ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.cv.graph_draft_node_invalid",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "CV graph draft node #{value} не содержит node_type.",
                    ).format(value=index + 1),
                    details={"adapter_key": adapter_key, "node": raw_node},
                ),
            )
        resolved_type, type_error = _resolve_graph_node_type_token(
            node_type, catalog, spec=spec, adapter_key=adapter_key,
            unknown_code="agent.cv.graph_draft_unknown_node",
        )
        if type_error is not None:
            return None, normalized_nodes, [], warnings, type_error
        if resolved_type != node_type:
            warnings.append(f"normalized graph node {node_type!r} -> {resolved_type!r}")
        try:
            from .cv_graph_settings import graph_settings
            settings = graph_settings(resolved_type, catalog[resolved_type].default_params, params, cv_mode)
            if settings is not None:
                params = settings
            else:
                _validate_structured_graph_params(resolved_type, params)
                from screen_selector.cv.pipeline.method_graph_ui.control_contracts import validate_control_params
                validate_control_params(resolved_type, params)
                params = seed_new_operation_params(panel, resolved_type, cv_mode=cv_mode, explicit_params=params)
        except (ValueError, TypeError) as exc:
            return None, normalized_nodes, [], warnings, ActionResult.failed(
                kind=spec.kind, competence=spec.competence,
                code="agent.cv.graph_structured_params_invalid", message=str(exc))
        node = build_graph_node(
            resolved_type,
            title=title or None,
            params=params,
            position=(float(index * 260), 0.0),
            metadata={
                "agent_draft": True,
                "agent_draft_source": "ai_agent.cv.create_graph_draft",
                **(node_metadata or {}).get(index, {}),
            },
            cv_mode=cv_mode,
        )
        nodes.append(node)
        normalized_nodes.append(
            {
                "id": str(getattr(node, "id", "") or ""),
                "node_type": str(getattr(node, "node_type", "") or ""),
                "title": str(getattr(node, "title", "") or ""),
            }
        )
    result_node = next(
        (
            node
            for node in nodes
            if str(getattr(node, "node_type", "") or "")
            == "result_output"
        ),
        None,
    )
    preview_node = next(
        (
            node
            for node in nodes
            if str(getattr(node, "node_type", "") or "")
            == "preview_output"
        ),
        None,
    )
    draft_spec = GraphSpec(
        cv_mode=cv_mode,
        execution_family=str(execution_family or "frame"),
        nodes=nodes,
        edges=[],
        output_binding=GraphOutputBinding(
            result_node_id=str(getattr(result_node, "id", "") or ""),
            preview_node_id=str(getattr(preview_node, "id", "") or ""),
        ),
        metadata={
            "agent_draft": True,
            "agent_draft_source": "ai_agent.cv.create_graph_draft",
        },
    )
    connect_results: list[dict[str, Any]] = []
    if auto_connect:
        pairs = zip(nodes, nodes[1:])
        if draft_spec.execution_family == "temporal":
            sources = [node for node in nodes if node.node_type == "source_frame_stream"]
            if len(sources) != 1:
                return None, normalized_nodes, [], warnings, _failed(
                    spec, "agent.cv.graph_draft_stream_source_count",
                    "Auto-connect requires one frame stream source.")
            pairs = ((sources[0], target) for target in nodes
                     if any(p.key == "frames" and p.kind == "frame_stream" for p in target.inputs))
        for source_node, target_node in pairs:
            source_port, target_port = _first_compatible_graph_ports(
                source_node, target_node
            )
            if source_port is None or target_port is None:
                connect_results.append(
                    {
                        "ok": False,
                        "source_node_type": str(
                            getattr(source_node, "node_type", "") or ""
                        ),
                        "target_node_type": str(
                            getattr(target_node, "node_type", "") or ""
                        ),
                        "message": "No compatible output/input ports.",
                    }
                )
                continue
            result = connect_graph_nodes(
                draft_spec,
                source_node_id=str(getattr(source_node, "id", "") or ""),
                source_port_key=str(getattr(source_port, "key", "") or ""),
                target_node_id=str(getattr(target_node, "id", "") or ""),
                target_port_key=str(getattr(target_port, "key", "") or ""),
            )
            connect_results.append(
                {
                    "ok": bool(getattr(result, "ok", False)),
                    "source_node_type": str(
                        getattr(source_node, "node_type", "") or ""
                    ),
                    "source_port": str(getattr(source_port, "key", "") or ""),
                    "target_node_type": str(
                        getattr(target_node, "node_type", "") or ""
                    ),
                    "target_port": str(getattr(target_port, "key", "") or ""),
                    "message": str(getattr(result, "message", "") or ""),
                }
            )
    return draft_spec, normalized_nodes, connect_results, warnings, None


def _resolve_graph_draft_node_payload(
    raw_node: object,
) -> tuple[str, dict[str, Any], str]:
    if isinstance(raw_node, Mapping):
        node_type = str(raw_node.get("node_type") or raw_node.get("type") or "").strip()
        params = raw_node.get("params")
        title = str(raw_node.get("title") or "").strip()
        return node_type, dict(params) if isinstance(params, Mapping) else {}, title
    return str(raw_node or "").strip(), {}, ""


def _operation_type_matches(token: str, catalog: Mapping[str, Any], aliases) -> list[str]:
    """Resolve keys before titles and search aliases, regardless of catalog order."""
    if token in catalog:
        return [token]
    normalized = _normalize_token(token)
    if not normalized:
        return []
    keys = [key for key in catalog if _normalize_token(key) == normalized]
    if keys:
        return keys
    # Agents also use the operation names from the source-language manual.
    # Look up the owner's existing Qt translation before broad search terms.
    for title in dict.fromkeys((normalized, _normalize_token(QCoreApplication.translate("CVOperationNames", token)))):
        matches = [key for key, entry in catalog.items() if _normalize_token(entry.title) == title]
        if matches:
            return matches
    return [key for key, entry in catalog.items()
            if any(_normalize_token(alias) == normalized for alias in aliases(key, entry))]


def _resolve_graph_node_type_token(
    token: str,
    catalog: Mapping[str, Any],
    *,
    spec: ActionSpec,
    adapter_key: str,
    unknown_code: str,
) -> tuple[str, ActionResult | None]:
    matches = _operation_type_matches(token, catalog, _graph_node_aliases)
    if len(matches) == 1:
        return matches[0], None
    if matches:
        return "", _failed(
            spec, "agent.cv.graph_node_type_ambiguous",
            QCoreApplication.translate(
                "AgentMessages",
                "Неоднозначное название карточки {token!r}. Укажите точный node_type.",
            ).format(token=token),
            {"adapter_key": adapter_key, "reference": token, "candidate_node_types": matches},
        )
    return "", _failed(
        spec, unknown_code,
        QCoreApplication.translate(
            "AgentMessages", "Неизвестный CV graph node: {token!r}",
        ).format(token=token),
        {"adapter_key": adapter_key, "unknown_node": token},
    )


def _resolve_graph_node_reference(
    graph_spec: object,
    reference: str,
    *,
    spec: ActionSpec,
    adapter_key: str,
) -> tuple[str, ActionResult | None]:
    token = str(reference or "").strip()
    nodes = list(getattr(graph_spec, "nodes", []) or [])
    exact_id_matches = [
        node for node in nodes if str(getattr(node, "id", "") or "").strip() == token
    ]
    if exact_id_matches:
        return str(getattr(exact_id_matches[0], "id", "") or ""), None

    normalized = _normalize_token(token)
    type_matches = [
        node
        for node in nodes
        if _normalize_token(getattr(node, "node_type", "")) == normalized
    ]
    title_matches = [
        node
        for node in nodes
        if _normalize_token(getattr(node, "title", "")) == normalized
    ]
    matches = type_matches or title_matches
    if len(matches) == 1:
        return str(getattr(matches[0], "id", "") or ""), None
    if len(matches) > 1:
        candidate_ids = [str(getattr(node, "id", "") or "") for node in matches]
        logger.error(
            "agent.cv.graph_patch_node_reference_ambiguous reference=%s candidates=%s",
            token,
            candidate_ids,
        )
        return "", ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_node_reference_ambiguous",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Ссылка на CV graph node неоднозначна: {token!r}. Используйте точный "
                "node_id.",
            ).format(token=token),
            details={
                "adapter_key": adapter_key,
                "reference": token,
                "candidate_ids": candidate_ids,
            },
        )

    logger.error("agent.cv.graph_patch_node_reference_missing reference=%s", token)
    return "", ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.cv.graph_patch_node_reference_missing",
        message=QCoreApplication.translate(
            "AgentMessages",
            "CV graph node не найден: {token!r}",
        ).format(token=token),
        details={"adapter_key": adapter_key, "reference": token},
    )


def _resolve_graph_edge_reference(
    graph_spec: object,
    operation: Mapping[str, Any],
    *,
    spec: ActionSpec,
    adapter_key: str,
) -> tuple[str, ActionResult | None]:
    edge_id = str(operation.get("edge_id") or "").strip()
    if edge_id:
        if any(edge.id == edge_id for edge in graph_spec.edges):
            return edge_id, None
        return "", _failed(spec, "agent.cv.graph_patch_edge_reference_missing",
                           f"Unknown graph edge {edge_id!r}.")
    source_reference = str(
        operation.get("source_node_id") or operation.get("source") or ""
    ).strip()
    source_port_key = str(
        operation.get("source_port_key") or operation.get("source_port") or ""
    ).strip()
    target_reference = str(
        operation.get("target_node_id") or operation.get("target") or ""
    ).strip()
    target_port_key = str(
        operation.get("target_port_key") or operation.get("target_port") or ""
    ).strip()
    if (
        not source_reference
        or not source_port_key
        or not target_reference
        or not target_port_key
    ):
        logger.error("agent.cv.graph_patch_disconnect_reference_missing")
        return "", ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_disconnect_reference_missing",
            message=(
                QCoreApplication.translate(
                    "AgentMessages",
                    "Graph patch disconnect требует edge_id либо "
                    "source_node_id/source_port_key/target_node_id/target_port_key.",
                )
            ),
            details={"adapter_key": adapter_key, "operation": dict(operation)},
        )
    source_node_id, source_error = _resolve_graph_node_reference(
        graph_spec,
        source_reference,
        spec=spec,
        adapter_key=adapter_key,
    )
    if source_error is not None:
        return "", source_error
    target_node_id, target_error = _resolve_graph_node_reference(
        graph_spec,
        target_reference,
        spec=spec,
        adapter_key=adapter_key,
    )
    if target_error is not None:
        return "", target_error
    matches = [
        edge
        for edge in list(getattr(graph_spec, "edges", []) or [])
        if str(getattr(edge, "source_node_id", "") or "") == source_node_id
        and str(getattr(edge, "source_port_key", "") or "") == source_port_key
        and str(getattr(edge, "target_node_id", "") or "") == target_node_id
        and str(getattr(edge, "target_port_key", "") or "") == target_port_key
    ]
    if len(matches) == 1:
        return str(getattr(matches[0], "id", "") or ""), None
    details = {
        "adapter_key": adapter_key,
        "source_node_id": source_node_id,
        "source_port_key": source_port_key,
        "target_node_id": target_node_id,
        "target_port_key": target_port_key,
    }
    if len(matches) > 1:
        candidate_ids = [str(getattr(edge, "id", "") or "") for edge in matches]
        logger.error(
            "agent.cv.graph_patch_edge_reference_ambiguous candidates=%s",
            candidate_ids,
        )
        return "", ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.cv.graph_patch_edge_reference_ambiguous",
            message=QCoreApplication.translate(
                "AgentMessages",
                "Ссылка на CV graph edge неоднозначна. Используйте точный edge_id.",
            ),
            details={**details, "candidate_ids": candidate_ids},
        )
    logger.error("agent.cv.graph_patch_edge_reference_missing details=%s", details)
    return "", ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.cv.graph_patch_edge_reference_missing",
        message=QCoreApplication.translate(
            "AgentMessages",
            "CV graph edge между указанными портами не найден.",
        ),
        details=details,
    )


def _graph_node_aliases(node_type: str, descriptor: object) -> tuple[str, ...]:
    from screen_selector.cv.pipeline.method_graph_ui.operation_search import operation_aliases

    aliases = {
        "source_image": (
            "source",
            "input",
            "image input",
            "input image",
            "изображение",
            "вход",
        ),
        "result_output": (
            "result",
            "output",
            "sink",
            "result sink",
            "выход",
            "результат",
        ),
        "preview_output": ("preview", "preview sink", "предпросмотр"),
        "canny": ("edges", "edge", "canny edges"),
        "contours_detect": ("contours", "contour"),
    }
    return operation_aliases(node_type, descriptor) + aliases.get(node_type, ())


def _first_compatible_graph_ports(source_node: object, target_node: object):
    for output_port in tuple(getattr(source_node, "outputs", ()) or ()):
        output_kind = str(getattr(output_port, "kind", "") or "").strip()
        for input_port in tuple(getattr(target_node, "inputs", ()) or ()):
            if (
                output_kind
                and output_kind == str(getattr(input_port, "kind", "") or "").strip()
            ):
                return output_port, input_port
    return None, None


def _graph_nodes_summary(graph_spec) -> list[dict[str, Any]]:
    return [
        {
            "id": str(getattr(node, "id", "") or ""),
            "node_type": str(getattr(node, "node_type", "") or ""),
            "title": str(getattr(node, "title", "") or ""),
            "role": str(
                getattr(getattr(node, "role", ""), "value", getattr(node, "role", ""))
                or ""
            ),
            "position": [
                float(tuple(getattr(node, "position", (0.0, 0.0)) or (0.0, 0.0))[0]),
                float(tuple(getattr(node, "position", (0.0, 0.0)) or (0.0, 0.0))[1]),
            ],
            "inputs": [
                str(getattr(port, "key", "") or "")
                for port in tuple(getattr(node, "inputs", ()) or ())
            ],
            "outputs": [
                str(getattr(port, "key", "") or "")
                for port in tuple(getattr(node, "outputs", ()) or ())
            ],
        }
        for node in list(getattr(graph_spec, "nodes", []) or [])
    ]


def _graph_edges_summary(graph_spec) -> list[dict[str, Any]]:
    return [
        {
            "id": str(getattr(edge, "id", "") or ""),
            "source_node_id": str(getattr(edge, "source_node_id", "") or ""),
            "source_port_key": str(getattr(edge, "source_port_key", "") or ""),
            "target_node_id": str(getattr(edge, "target_node_id", "") or ""),
            "target_port_key": str(getattr(edge, "target_port_key", "") or ""),
            "input_order": edge.input_order,
            "enabled": edge.enabled,
        }
        for edge in list(getattr(graph_spec, "edges", []) or [])
    ]


def _graph_operation_digest(
    normalized_ops: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    digest: list[dict[str, Any]] = []
    for index, operation in enumerate(list(normalized_ops or []), start=1):
        op = str(operation.get("op") or "").strip()
        item: dict[str, Any] = {"index": index, "op": op}
        if op == "add_node":
            item.update(
                {
                    "summary": f"add {operation.get('node_type', '')}",
                    "node_id": str(operation.get("node_id") or ""),
                    "node_type": str(operation.get("node_type") or ""),
                }
            )
            if operation.get("as"):
                item["as"] = str(operation.get("as") or "")
        elif op == "insert_node":
            item.update(
                {
                    "summary": f"insert {operation.get('node_type', '')}",
                    "node_id": str(operation.get("node_id") or ""),
                    "node_type": str(operation.get("node_type") or ""),
                    "replaced_edge_id": str(operation.get("replaced_edge_id") or ""),
                    "input_port_key": operation["input_port_key"],
                    "output_port_key": operation["output_port_key"],
                    "input_order": operation["input_order"],
                    "edge_ids": list(operation.get("edge_ids") or []),
                }
            )
            if operation.get("as"):
                item["as"] = str(operation.get("as") or "")
        elif op == "remove_node":
            item.update(
                {
                    "summary": f"remove node {operation.get('node_id', '')}",
                    "node_id": str(operation.get("node_id") or ""),
                    "reconnect": bool(operation.get("reconnect", False)),
                    "reconnected_edge_id": str(
                        operation.get("reconnected_edge_id") or ""
                    ),
                }
            )
        elif op == "remove_type":
            item.update(
                {
                    "summary": f"remove type {operation.get('node_type', '')}",
                    "node_type": str(operation.get("node_type") or ""),
                    "removed": int(operation.get("removed") or 0),
                }
            )
        elif op == "publish_code":
            item.update({"summary": f"publish code {operation['node_id']}",
                         "node_id": operation["node_id"], "revision": operation["publication"]["revision"]})
        elif op == "update_node":
            params = operation.get("params")
            changed = ["title", "enabled"]
            changed_keys = [key for key in changed if key in operation]
            if isinstance(params, Mapping):
                changed_keys.extend(f"params.{key}" for key in sorted(params))
            item.update(
                {
                    "summary": f"update node {operation.get('node_id', '')}",
                    "node_id": str(operation.get("node_id") or ""),
                    "changed_keys": changed_keys,
                }
            )
        elif op == "patch_definition":
            item.update(operation, summary=f"revise {operation['node_id']} to {operation['revision']}")
        elif op == "move_edge":
            item.update(operation, summary=f"move edge {operation['edge_id']} to {operation['input_order']}")
        elif op == "connect":
            item["input_order"] = operation["input_order"]
            item.update(
                {
                    "summary": (
                        f"connect {operation.get('source_node_id', '')}:"
                        f"{operation.get('source_port_key', '')} -> "
                        f"{operation.get('target_node_id', '')}:"
                        f"{operation.get('target_port_key', '')}"
                    ),
                    "edge_id": str(operation.get("edge_id") or ""),
                    "source_node_id": str(operation.get("source_node_id") or ""),
                    "target_node_id": str(operation.get("target_node_id") or ""),
                }
            )
        elif op == "disconnect_edge":
            item.update(
                {
                    "summary": f"disconnect edge {operation.get('edge_id', '')}",
                    "edge_id": str(operation.get("edge_id") or ""),
                }
            )
        elif op == "move_node":
            item.update(
                {
                    "summary": f"move node {operation.get('node_id', '')}",
                    "node_id": str(operation.get("node_id") or ""),
                    "position": list(operation.get("position") or []),
                    "previous_position": list(operation.get("previous_position") or []),
                }
            )
        elif op == "auto_layout":
            item.update(
                {
                    "summary": "auto layout",
                    "positions_count": len(dict(operation.get("positions") or {})),
                    "horizontal_spacing": float(
                        operation.get("horizontal_spacing") or 0.0
                    ),
                    "vertical_spacing": float(operation.get("vertical_spacing") or 0.0),
                }
            )
        else:
            item["summary"] = op or "operation"
        digest.append(item)
    return digest


def _graph_structural_diff(before_graph_spec, after_graph_spec) -> dict[str, Any]:
    before_types = [
        str(getattr(node, "node_type", "") or "")
        for node in list(getattr(before_graph_spec, "nodes", []) or [])
    ]
    after_types = [
        str(getattr(node, "node_type", "") or "")
        for node in list(getattr(after_graph_spec, "nodes", []) or [])
    ]
    before_counts = _count_values(before_types)
    after_counts = _count_values(after_types)
    all_types = sorted({*before_counts.keys(), *after_counts.keys()})
    added: list[str] = []
    removed: list[str] = []
    for node_type in all_types:
        delta = int(after_counts.get(node_type, 0)) - int(
            before_counts.get(node_type, 0)
        )
        if delta > 0:
            added.extend([node_type] * delta)
        elif delta < 0:
            removed.extend([node_type] * abs(delta))
    return {
        "changed": _graph_nodes_summary(before_graph_spec)
        != _graph_nodes_summary(after_graph_spec)
        or _graph_edges_summary(before_graph_spec)
        != _graph_edges_summary(after_graph_spec),
        "added_node_types": added,
        "removed_node_types": removed,
        "edge_count_delta": len(list(getattr(after_graph_spec, "edges", []) or []))
        - len(list(getattr(before_graph_spec, "edges", []) or [])),
    }


def _count_values(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = int(counts.get(value, 0)) + 1
    return counts


def _build_pipeline_draft_spec(
    steps_payload: list[object],
    *,
    current_spec,
    spec: ActionSpec,
    adapter_key: str,
    panel=None,
):
    from screen_selector.cv.pipeline.models import PipelineSpec
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry

    # A new intent belongs to the active owner catalog. The previous draft may
    # be dormant in another mode and is retained unchanged for Undo.
    try:
        cv_mode = _resolve_requested_catalog_mode(panel, None)
    except (ValueError, RuntimeError) as exc:
        return None, [], _failed(spec, "agent.cv.catalog_mode_unavailable", str(exc),
                                 {"adapter_key": adapter_key})
    definitions = get_step_definitions_from_registry(cv_mode=cv_mode)
    draft_steps = []
    warnings: list[str] = []
    for raw in steps_payload:
        try:
            step, token = build_step(raw, definitions, _resolve_pipeline_step_type_token,
                                     panel=panel, cv_mode=cv_mode)
        except (ValueError, TypeError) as exc:
            return None, warnings, _failed(spec, "agent.cv.pipeline_draft_unknown_step", str(exc),
                                          {"adapter_key": adapter_key})
        if step.type != token:
            warnings.append(f"normalized step {token!r} -> {step.type!r}")
        draft_steps.append(step)
    if not draft_steps:
        return (
            None,
            warnings,
            ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.pipeline_draft_empty",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "После нормализации CV pipeline draft не содержит шагов.",
                ),
                details={"adapter_key": adapter_key},
            ),
        )
    draft_spec = PipelineSpec(
        version=int(getattr(current_spec, "version", 2) or 2),
        cv_mode=cv_mode,
        steps=draft_steps,
        metadata={
            "agent_draft": True,
            "agent_draft_source": "ai_agent.cv.create_pipeline_draft",
        },
    )
    return draft_spec, warnings, None


def _apply_pipeline_patch_operations(
    operations_payload: list[object],
    *,
    current_spec,
    spec: ActionSpec,
    adapter_key: str,
    panel=None,
):
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry

    definitions = get_step_definitions_from_registry(
        cv_mode=getattr(current_spec, "cv_mode", "general")
    )
    steps = [
        StepSpec(
            id=str(getattr(step, "id", "") or ""),
            type=str(getattr(step, "type", "") or ""),
            enabled=bool(getattr(step, "enabled", True)),
            params=dict(getattr(step, "params", {}) or {}),
        )
        for step in list(getattr(current_spec, "steps", []) or [])
    ]
    normalized_ops: list[dict[str, Any]] = []
    warnings: list[str] = []
    for raw_op in operations_payload:
        if not isinstance(raw_op, Mapping):
            logger.error("agent.cv.pipeline_patch_operation_invalid")
            return (
                None,
                normalized_ops,
                warnings,
                ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.cv.pipeline_patch_operation_invalid",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Каждая pipeline patch operation должна быть mapping payload.",
                    ),
                    details={"adapter_key": adapter_key},
                ),
            )
        op = str(raw_op.get("op") or "").strip().lower()
        if op in {"append", "replace_all"}:
            raw_steps = raw_op.get("steps")
            if not isinstance(raw_steps, list) or not raw_steps:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.pipeline_patch_" + op + "_steps_missing",
                    "Pipeline append/replace_all requires a nonempty steps list.",
                    {"adapter_key": adapter_key})
            added_steps = []
            try:
                for raw_step in raw_steps:
                    item, token = build_step(raw_step, definitions, _resolve_pipeline_step_type_token,
                                             panel=panel, cv_mode=current_spec.cv_mode)
                    added_steps.append(item)
                    if item.type != token:
                        warnings.append(f"normalized step {token!r} -> {item.type!r}")
            except (ValueError, TypeError) as exc:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.pipeline_patch_unknown_step", str(exc), {"adapter_key": adapter_key})
            steps = steps + added_steps if op == "append" else added_steps
            normalized_ops.append({"op": op, "steps": [item.type for item in added_steps],
                                   "step_ids": [item.id for item in added_steps]})
            continue
        if op in {"update_step", "publish_code"}:
            try:
                from .cv_pipeline_authoring import validate
                from .cv_workflow_schemas import cv_workflow_input_schemas
                validate(cv_workflow_input_schemas()["cv.patch_pipeline_spec"], {"operations": [dict(raw_op)]})
                step = find_step(steps, raw_op.get("step_id"))
                if op == "publish_code":
                    step.params = publish_step_code(step, raw_op, definitions)
                    normalized_ops.append({"op": op, "step_id": step.id,
                                           "publication": code_receipt(step)})
                else:
                    if set(raw_op) - {"op", "step_id", "params", "enabled"}:
                        raise ValueError("Unsupported step update fields.")
                    step.params = patch_step_params(step, raw_op["params"], definitions)
                    if "enabled" in raw_op:
                        step.enabled = raw_op["enabled"]
                    normalized_ops.append({"op": op, "step_id": step.id,
                                           "params": dict(raw_op["params"]), "enabled": step.enabled})
            except (ValueError, TypeError, KeyError) as exc:
                return None, normalized_ops, warnings, _failed(
                    spec, "agent.cv.pipeline_step_authoring_invalid", str(exc), {"adapter_key": adapter_key})
            continue
        if op == "remove_type":
            token = str(raw_op.get("step") or raw_op.get("type") or "").strip()
            resolved = _resolve_pipeline_step_type_token(token, definitions)
            if not resolved:
                return (
                    None,
                    normalized_ops,
                    warnings,
                    ActionResult.failed(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.pipeline_patch_unknown_remove_step",
                        message=QCoreApplication.translate(
                            "AgentMessages",
                            "Неизвестный CV pipeline step для удаления: {token!r}",
                        ).format(token=token),
                        details={"adapter_key": adapter_key, "unknown_step": token},
                    ),
                )
            before = len(steps)
            steps = [item for item in steps if item.type != resolved]
            removed = before - len(steps)
            if removed == 0:
                warnings.append(f"remove_type skipped: {resolved!r} not present")
            normalized_ops.append(
                {"op": "remove_type", "step_type": resolved, "removed": removed}
            )
            continue
        return (
            None,
            normalized_ops,
            warnings,
            ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.pipeline_patch_op_unsupported",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Неподдерживаемая pipeline patch operation: {op!r}",
                ).format(op=op),
                details={"adapter_key": adapter_key, "operation": dict(raw_op)},
            ),
        )
    patched_spec = PipelineSpec(
        version=int(getattr(current_spec, "version", 2) or 2),
        cv_mode=getattr(current_spec, "cv_mode", "general"),
        steps=steps,
        metadata=dict(getattr(current_spec, "metadata", {}) or {}),
        spec_id=str(getattr(current_spec, "spec_id", "") or ""),
        spec_kind=getattr(current_spec, "spec_kind", "linear_pipeline"),
        revision=getattr(current_spec, "revision", {}),
    )
    return patched_spec, normalized_ops, warnings, None


def _current_graph_spec(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
):
    editor = getattr(cv, "pipeline_editor", None)
    if editor is None:
        logger.error("agent.cv.pipeline_editor_missing")
        return None, _failed(
            spec,
            "agent.cv.pipeline_editor_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "Панель компьютерного зрения не содержит pipeline_editor.",
            ),
            {"adapter_key": adapter_key},
        )
    getter = getattr(editor, "get_graph_spec", None)
    if not callable(getter):
        logger.error("agent.cv.pipeline_get_graph_spec_api_unavailable")
        return None, _failed(
            spec,
            "agent.cv.pipeline_get_graph_spec_api_unavailable",
            QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline editor не предоставляет get_graph_spec().",
            ),
            {"adapter_key": adapter_key},
        )
    try:
        return getter(), None
    except Exception as exc:
        logger.exception("agent.cv.pipeline_get_graph_spec_failed")
        return None, _failed(
            spec,
            "agent.cv.pipeline_get_graph_spec_failed",
            QCoreApplication.translate(
                "AgentMessages",
                "Не удалось получить GraphSpec: {exc}",
            ).format(exc=exc),
            {"adapter_key": adapter_key},
        )


def _graph_editor_authority_generation(editor: object) -> int | None:
    getter = getattr(editor, "get_graph_authority_generation", None)
    if not callable(getter):
        return None
    generation = int(getter())
    if generation < 0:
        raise ValueError("Graph authority generation must be non-negative.")
    return generation


def _pipeline_editor_authority_generation(editor: object) -> int | None:
    getter = getattr(editor, "get_pipeline_authority_generation", None)
    if not callable(getter):
        return None
    generation = int(getter())
    if generation < 0:
        raise ValueError("Pipeline authority generation must be non-negative.")
    return generation


def _current_pipeline_authority_generation(cv: object) -> int | None:
    return _pipeline_editor_authority_generation(
        getattr(cv, "pipeline_editor", None)
    )


def _current_graph_authority_generation(cv: object) -> int | None:
    return _graph_editor_authority_generation(
        getattr(cv, "pipeline_editor", None)
    )


def _current_graph_editor(
    cv: object,
    spec: ActionSpec,
    *,
    adapter_key: str,
):
    editor = getattr(cv, "pipeline_editor", None)
    if editor is None:
        logger.error("agent.cv.pipeline_editor_missing")
        return None, _failed(
            spec,
            "agent.cv.pipeline_editor_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "Панель компьютерного зрения не содержит pipeline_editor.",
            ),
            {"adapter_key": adapter_key},
        )
    if (
        not callable(getattr(editor, "get_graph_spec", None))
        or not callable(
            getattr(editor, "apply_graph_spec_transition", None)
        )
        or not callable(
            getattr(editor, "get_graph_authority_generation", None)
        )
    ):
        logger.error("agent.cv.pipeline_graph_edit_api_unavailable")
        return None, _failed(
            spec,
            "agent.cv.pipeline_graph_edit_api_unavailable",
            QCoreApplication.translate(
                "AgentMessages",
                "CV pipeline editor не предоставляет guarded "
                "get_graph_spec()/apply_graph_spec_transition()/get_graph_authority_generation().",
            ),
            {"adapter_key": adapter_key},
        )
    return editor, None


def _resolve_pipeline_step_type_token(
    token: str, definitions: Mapping[str, Any]
) -> str:
    matches = _operation_type_matches(token, definitions, _pipeline_step_aliases)
    return matches[0] if len(matches) == 1 else ""


def _pipeline_step_aliases(step_type: str, _definition: object) -> tuple[str, ...]:
    aliases = {
        "canny": ("edges", "edge", "canny edges"),
        "contours_detect": ("contours", "contour"),
        "adaptive_threshold": ("adaptive threshold", "threshold"),
        "color_kmeans": ("color kmeans", "kmeans"),
        "text_ocr": ("ocr", "text ocr", "text"),
    }
    return aliases.get(str(step_type or "").strip(), ())


def _pipeline_spec_summary(spec) -> dict[str, Any]:
    return {
        "steps_total": len(list(getattr(spec, "steps", []) or [])),
        "step_types": [
            str(getattr(step, "type", "") or "")
            for step in list(getattr(spec, "steps", []) or [])[:16]
        ],
        "cv_mode": str(
            getattr(getattr(spec, "cv_mode", ""), "value", getattr(spec, "cv_mode", ""))
            or ""
        ),
    }


def _pipeline_structural_diff(before_spec, after_spec) -> dict[str, Any]:
    before_types = [
        str(getattr(step, "type", "") or "")
        for step in list(getattr(before_spec, "steps", []) or [])
    ]
    after_types = [
        str(getattr(step, "type", "") or "")
        for step in list(getattr(after_spec, "steps", []) or [])
    ]
    removed = list(before_types)
    added: list[str] = []
    for item in after_types:
        if item in removed:
            removed.remove(item)
        else:
            added.append(item)
    before_steps = {step.id: step for step in before_spec.steps}
    changed_step_ids = [step.id for step in after_spec.steps
                        if step.id not in before_steps or step != before_steps[step.id]]
    return {
        "before_step_types": before_types,
        "after_step_types": after_types,
        "added_step_types": added,
        "removed_step_types": removed,
        "changed_step_ids": changed_step_ids,
        "changed": before_types != after_types or bool(changed_step_ids),
    }


def _build_linear_runtime_summary_text(
    trace_entries: list[dict[str, Any]],
    metrics: Mapping[str, Any],
) -> str:
    lines = [
        "Last linear pipeline runtime",
        f"- runtime: {metrics.get('runtime') or 'linear_pipeline'}",
        f"- traced steps: {len(trace_entries)}",
    ]
    metric_steps = list(metrics.get("pipeline_steps") or [])
    if metric_steps:
        lines.append(f"- metric steps: {len(metric_steps)}")
    issues = list(metrics.get("issues") or [])
    warnings = list(metrics.get("warnings") or [])
    if issues:
        lines.append("")
        lines.append("Issues:")
        lines.extend(f"- {item}" for item in issues)
    if warnings:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"- {item}" for item in warnings)
    lines.append("")
    lines.append("Execution trace:")
    for entry in trace_entries:
        title = str(entry.get("title") or entry.get("type") or "step")
        step_type = str(entry.get("type") or "").strip()
        status = str(entry.get("status") or entry.get("runtime_state") or "unknown")
        ms = entry.get("ms")
        suffix = f"{ms} ms" if ms is not None else "n/a"
        if step_type and step_type != title:
            lines.append(f"- {title} ({step_type}) [{status}] {suffix}")
        else:
            lines.append(f"- {title} [{status}] {suffix}")
    return "\n".join(lines).strip()


def _normalize_token(value: object) -> str:
    return (
        str(value or "")
        .strip()
        .lower()
        .replace("ё", "е")
        .replace("_", " ")
        .replace("-", " ")
    )


def _resolve_requested_catalog_mode(panel: object, requested_mode: object):
    from screen_selector.cv.app_mode import parse_app_mode
    from screen_selector.cv.settings_access import (
        cv_method_catalog_mode_for_panel,
    )

    requested = str(requested_mode or "").strip()
    if requested:
        return parse_app_mode(requested)
    cv_mode = cv_method_catalog_mode_for_panel(
        panel,
        context="CVAgent.method_catalog",
    )
    if cv_mode is None:
        raise RuntimeError("CV method catalog mode is unavailable.")
    return cv_mode






def _preview_token_digest(value: object) -> str:
    token = str(value or "").strip()
    if not token:
        return ""
    return f"sha256:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"
