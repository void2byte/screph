"""Typed command seam to the existing temporal execution service."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any
from uuid import uuid4

from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
)

from ..contracts import (
    SEQUENCE_EXECUTABLE_GAP_POLICIES,
    SEQUENCE_EXECUTABLE_SCOPES,
    SEQUENCE_EXECUTABLE_TARGETS,
    SEQUENCE_UNAVAILABLE_INPUT_PATTERN_ISSUES,
    SEQUENCE_UNAVAILABLE_EXECUTION_TARGET_ISSUES,
    SequenceAuthoringStateSnapshot,
    SequenceContext,
    SequenceExecutionPreflight,
    SequenceExecutionRequest,
    SequenceExecutionTarget,
    SequenceInputPattern,
    SequenceMethodCardSnapshot,
)


sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


class SequenceExecutionPreflightError(RuntimeError):
    def __init__(self, report: SequenceExecutionPreflight) -> None:
        self.report = report
        codes = ", ".join(report.issue_codes) or "unknown"
        super().__init__(f"Sequence execution preflight failed: {codes}.")


class SequenceExecutionAdapter:
    """Builds immutable sequence requests and delegates to one submitter.

    The adapter is deliberately algorithm-free. A production submitter is
    expected to be the existing Video CV/temporal command path; the sequence
    workspace must not instantiate processors or readers itself.
    """

    def __init__(
        self,
        submit: Callable[[SequenceExecutionRequest], Any] | None = None,
        *,
        cancel: Callable[[], Any] | None = None,
        is_running: Callable[[], bool] | None = None,
        can_cancel_active: Callable[[], bool] | None = None,
        request_id_factory: Callable[[], str] | None = None,
        progress: Callable[[], tuple[int, int] | None] | None = None,
    ) -> None:
        self._submit = submit
        self._cancel = cancel
        self._is_running = is_running
        self._can_cancel_active = can_cancel_active
        self._progress = progress
        self._request_id_factory = request_id_factory or (
            lambda: f"sequence_request_{uuid4().hex}"
        )

    @property
    def can_submit(self) -> bool:
        return self._submit is not None

    @property
    def can_cancel(self) -> bool:
        return self._cancel is not None

    @property
    def can_cancel_active(self) -> bool:
        if self._cancel is None:
            return False
        if self._can_cancel_active is not None:
            return self.is_running and bool(self._can_cancel_active())
        return self.is_running

    @property
    def progress(self) -> tuple[int, int] | None:
        """(visited, requested) frames the owner's active run last reported.

        ``None`` when nothing runs or the owner does not report progress; the
        adapter keeps no copy of it.
        """
        if self._progress is None or not self.is_running:
            return None
        value = self._progress()
        if value is None:
            return None
        visited, requested = value
        return int(visited), int(requested)

    @property
    def is_running(self) -> bool:
        """Read the owner controller; this adapter keeps no mirrored job state."""

        return (
            bool(self._is_running())
            if self._is_running is not None
            else False
        )

    def prepare(
        self,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        input_snapshot: TemporalInputSnapshot,
        *,
        request_id: str | None = None,
        source_generation: int | None = None,
        execution_target: SequenceExecutionTarget = (
            SequenceExecutionTarget.RUN
        ),
        execution_scope: str = "offline_range",
        params: Mapping[str, Any] | None = None,
        parameter_revision: int = 0,
        recipe_digest: str = "",
        compiled_plan_digest: str = "",
        capability_plan: Mapping[str, Any] | None = None,
        execution_definition: Mapping[str, Any] | None = None,
        owner_id: str = "sequence_workspace",
        cancellation_group: str = "",
        gap_policy: str = "",
        direction: str = "forward",
        stride: int = 1,
        processing_scale: float = 1.0,
        pre_roll_frames: int = 0,
        post_roll_frames: int = 0,
        live_drop_policy: str = "reject",
    ) -> SequenceExecutionRequest:
        if not context.source_ready or context.scope is None:
            raise RuntimeError(
                "A ready sequence context and scope are required for execution."
            )
        if not isinstance(method, SequenceMethodCardSnapshot):
            raise TypeError(
                "method must be a SequenceMethodCardSnapshot."
            )
        if not method.available:
            raise RuntimeError(
                method.unavailable_reason
                or "The selected sequence method is unavailable."
            )
        if not isinstance(input_snapshot, TemporalInputSnapshot):
            raise TypeError(
                "input_snapshot must be a TemporalInputSnapshot."
            )
        expected_snapshot = str(context.source_snapshot_ref or "")
        if expected_snapshot and expected_snapshot != input_snapshot.snapshot_id:
            raise RuntimeError(
                "Frozen input snapshot does not belong to the sequence context."
            )
        resolved_request_id = str(request_id or self._request_id_factory())
        resolved_cancellation_group = str(cancellation_group or "").strip()
        if not resolved_cancellation_group:
            resolved_cancellation_group = (
                f"{owner_id}:{resolved_request_id}"
            )
        resolved_capability_plan = dict(capability_plan or {})
        provider_contract = dict(method.provider_capability or {})
        if provider_contract:
            resolved_capability_plan.setdefault(
                "provider_contract",
                provider_contract,
            )
            for key in (
                "supported_gap_policies",
                "supported_directions",
                "supported_scopes",
            ):
                if key not in resolved_capability_plan:
                    resolved_capability_plan[key] = tuple(
                        provider_contract.get(key) or ()
                    )
        resolved_gap_policy = str(gap_policy or "").strip()
        if not resolved_gap_policy:
            declared_gap_policies = tuple(
                str(item or "").strip()
                for item in tuple(
                    resolved_capability_plan.get(
                        "supported_gap_policies",
                        (),
                    )
                    or ()
                )
                if str(item or "").strip()
            )
            if not declared_gap_policies:
                raise ValueError(
                    "Sequence execution requires a provider-owned gap policy."
                )
            resolved_gap_policy = declared_gap_policies[0]
        return SequenceExecutionRequest(
            request_id=resolved_request_id,
            project_ref=context.project_ref,
            project_revision=context.project_revision,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            source_snapshot_ref=input_snapshot.snapshot_id,
            scope=context.scope,
            provider_id=method.provider_id,
            method_id=method.method_id,
            input_pattern=method.input_pattern,
            input_snapshot=input_snapshot,
            source_generation=source_generation,
            execution_target=(
                execution_target
                if isinstance(execution_target, SequenceExecutionTarget)
                else SequenceExecutionTarget(str(execution_target))
            ),
            execution_scope=execution_scope,
            params=dict(params or {}),
            parameter_revision=parameter_revision,
            recipe_digest=recipe_digest,
            compiled_plan_digest=compiled_plan_digest,
            capability_plan=resolved_capability_plan,
            execution_definition=dict(execution_definition or {}),
            owner_id=owner_id,
            cancellation_group=resolved_cancellation_group,
            gap_policy=resolved_gap_policy,
            direction=direction,
            stride=stride,
            processing_scale=processing_scale,
            pre_roll_frames=pre_roll_frames,
            post_roll_frames=post_roll_frames,
            live_drop_policy=live_drop_policy,
        )

    def prepare_from_authoring(
        self,
        handoff: object,
        *,
        authoring_state: SequenceAuthoringStateSnapshot | None = None,
        params: Mapping[str, Any] | None = None,
        parameter_revision: int = 0,
        execution_scope: str = "offline_range",
        recipe_digest: str = "",
        compiled_plan_digest: str = "",
        capability_plan: Mapping[str, Any] | None = None,
        execution_definition: Mapping[str, Any] | None = None,
        owner_id: str = "sequence_workspace",
        cancellation_group: str = "",
        gap_policy: str = "",
        direction: str = "forward",
        stride: int = 1,
        processing_scale: float = 1.0,
        pre_roll_frames: int = 0,
        post_roll_frames: int = 0,
        live_drop_policy: str = "reject",
    ) -> SequenceExecutionRequest:
        """Lower a previously validated CV-panel handoff into a run command."""

        request = getattr(handoff, "request", None)
        input_snapshot = getattr(handoff, "input_snapshot", None)
        if request is None or input_snapshot is None:
            raise TypeError(
                "handoff must expose request and input_snapshot."
            )
        if not isinstance(input_snapshot, TemporalInputSnapshot):
            raise TypeError(
                "handoff.input_snapshot must be a TemporalInputSnapshot."
            )
        if not getattr(request, "source_snapshot_ref", ""):
            raise ValueError("handoff request has no source snapshot reference.")
        if authoring_state is not None:
            if not isinstance(
                authoring_state,
                SequenceAuthoringStateSnapshot,
            ):
                raise TypeError(
                    "authoring_state must be a "
                    "SequenceAuthoringStateSnapshot."
                )
            if (
                authoring_state.request_revision
                != int(request.request_revision)
                or authoring_state.context_digest
                != str(request.context_digest)
                or authoring_state.source_snapshot_ref
                != str(request.source_snapshot_ref)
                or authoring_state.provider_id
                != str(request.provider_id)
                or authoring_state.method_id != str(request.method_id)
                or authoring_state.input_pattern is not request.input_pattern
                or (
                    getattr(handoff, "input_snapshot_digest", "")
                    and authoring_state.input_snapshot_digest
                    != str(handoff.input_snapshot_digest)
                )
                or (
                    str(
                        getattr(
                            request,
                            "authored_artifact_ref",
                            "",
                        )
                        or ""
                    )
                    and (
                        authoring_state.execution_definition.get(
                            "artifact_ref"
                        )
                        != request.authored_artifact_ref
                        or not authoring_state.compiled_plan_digest
                    )
                )
            ):
                raise RuntimeError(
                    "Authored recipe does not belong to this Sequence handoff."
                )
            recipe = authoring_state.recipe
            recipe_params = recipe.get("parameters")
            recipe_execution = recipe.get("execution")
            if not isinstance(recipe_params, Mapping) or not isinstance(
                recipe_execution,
                Mapping,
            ):
                raise ValueError(
                    "Authored Sequence recipe has no execution parameters."
                )
            params = dict(recipe_params)
            parameter_revision = authoring_state.parameter_revision
            execution_scope = str(
                recipe_execution.get("scope") or ""
            )
            recipe_digest = authoring_state.recipe_digest
            compiled_plan_digest = authoring_state.compiled_plan_digest
            capability_plan = dict(authoring_state.capability_plan)
            execution_definition = dict(
                authoring_state.execution_definition
            )
            gap_policy = str(
                recipe_execution.get("gap_policy") or ""
            )
            direction = str(recipe_execution.get("direction") or "")
            stride = int(recipe_execution.get("stride", 0))
            processing_scale = float(
                recipe_execution.get("processing_scale", 0.0)
            )
            pre_roll_frames = int(
                recipe_execution.get("pre_roll_frames", -1)
            )
            post_roll_frames = int(
                recipe_execution.get("post_roll_frames", -1)
            )
            live_drop_policy = str(
                recipe_execution.get("live_drop_policy") or ""
            )
        resolved_request_id = str(self._request_id_factory())
        resolved_cancellation_group = str(cancellation_group or "").strip()
        if not resolved_cancellation_group:
            resolved_cancellation_group = (
                f"{owner_id}:{resolved_request_id}"
            )
        return SequenceExecutionRequest(
            request_id=resolved_request_id,
            project_ref=str(request.project_ref),
            project_revision=int(request.project_revision),
            timeline_id=str(request.timeline_id),
            timeline_revision=int(request.timeline_revision),
            source_snapshot_ref=str(request.source_snapshot_ref),
            scope=request.scope,
            provider_id=str(request.provider_id),
            method_id=str(request.method_id),
            input_pattern=request.input_pattern,
            input_snapshot=input_snapshot,
            source_generation=handoff.source_generation,
            execution_target=SequenceExecutionTarget.RUN,
            execution_scope=execution_scope,
            params=dict(params or {}),
            parameter_revision=parameter_revision,
            recipe_digest=recipe_digest,
            compiled_plan_digest=compiled_plan_digest,
            capability_plan=dict(capability_plan or {}),
            execution_definition=dict(execution_definition or {}),
            owner_id=owner_id,
            cancellation_group=resolved_cancellation_group,
            gap_policy=gap_policy,
            direction=direction,
            stride=stride,
            processing_scale=processing_scale,
            pre_roll_frames=pre_roll_frames,
            post_roll_frames=post_roll_frames,
            live_drop_policy=live_drop_policy,
        )

    def preflight(
        self,
        request: SequenceExecutionRequest,
    ) -> SequenceExecutionPreflight:
        if not isinstance(request, SequenceExecutionRequest):
            raise TypeError(
                "preflight expects a SequenceExecutionRequest."
            )
        issues: list[str] = []
        if (
            request.input_pattern is SequenceInputPattern.FRAME_PAIR
            and len(request.input_snapshot.entries) < 2
        ):
            issues.append("sequence_frame_pair_requires_two_frames")
        unsupported_pattern_issue = (
            SEQUENCE_UNAVAILABLE_INPUT_PATTERN_ISSUES.get(
                request.input_pattern
            )
        )
        if unsupported_pattern_issue:
            issues.append(unsupported_pattern_issue)
        unsupported_target_issue = (
            SEQUENCE_UNAVAILABLE_EXECUTION_TARGET_ISSUES.get(
                request.execution_target
            )
        )
        if unsupported_target_issue:
            issues.append(unsupported_target_issue)
        scope_issue = ""
        if request.execution_scope not in SEQUENCE_EXECUTABLE_SCOPES:
            scope_issue = (
                "sequence_live_execution_contract_unavailable"
                if request.execution_scope == "live"
                else "sequence_execution_scope_unsupported"
            )
            issues.append(scope_issue)
        if request.pre_roll_frames or request.post_roll_frames:
            issues.append(
                "sequence_pre_post_roll_contract_unavailable"
            )
        if request.capability_plan.get("ready") is False:
            reason_code = str(
                request.capability_plan.get("reason_code")
                or "sequence_capability_unavailable"
            ).strip()
            issues.append(reason_code)
        declared_issues = request.capability_plan.get("issue_codes")
        if isinstance(declared_issues, (tuple, list, set, frozenset)):
            issues.extend(
                str(item).strip()
                for item in declared_issues
                if str(item).strip()
            )
        if request.capability_plan.get("stale") is True:
            issues.append("sequence_context_stale")

        def _declared_values(key: str) -> set[str] | None:
            if key not in request.capability_plan:
                return None
            raw_values = request.capability_plan.get(key)
            if not isinstance(raw_values, (tuple, list, set, frozenset)):
                return set()
            return {
                str(getattr(value, "value", value))
                for value in raw_values
            }

        supported_patterns = _declared_values("supported_input_patterns")
        if (
            supported_patterns is not None
            and request.input_pattern.value not in supported_patterns
        ):
            issues.append("sequence_input_pattern_unsupported")
        supported_targets = _declared_values(
            "supported_execution_targets"
        )
        if (
            supported_targets is not None
            and request.execution_target.value not in supported_targets
            and not unsupported_target_issue
        ):
            issues.append("sequence_execution_target_unsupported")
        supported_scopes = _declared_values("supported_scopes")
        if (
            supported_scopes is not None
            and request.execution_scope not in supported_scopes
            and not scope_issue
        ):
            issues.append("sequence_execution_scope_unsupported")
        supported_gap_policies = _declared_values(
            "supported_gap_policies"
        )
        if (
            supported_gap_policies is not None
            and request.gap_policy not in supported_gap_policies
        ):
            issues.append("sequence_gap_policy_unsupported")
        supported_directions = _declared_values("supported_directions")
        if (
            supported_directions is not None
            and request.direction not in supported_directions
        ):
            issues.append("sequence_direction_unsupported")
        if (
            request.execution_target not in SEQUENCE_EXECUTABLE_TARGETS
            and not unsupported_target_issue
        ):
            issues.append("sequence_execution_target_unsupported")
        if request.gap_policy not in SEQUENCE_EXECUTABLE_GAP_POLICIES:
            issues.append("sequence_gap_policy_unsupported")
        issues = list(dict.fromkeys(issues))
        report = SequenceExecutionPreflight(
            request_id=request.request_id,
            ready=not issues,
            issue_codes=tuple(issues),
        )
        if not report.ready:
            sequence_logger.warning(
                "Sequence execution preflight blocked: request_id=%s "
                "provider=%s method=%s input_pattern=%s target=%s scope=%s "
                "range=%s-%s input_frames=%s issue_count=%s issues=%s",
                request.request_id,
                request.provider_id,
                request.method_id,
                request.input_pattern.value,
                request.execution_target.value,
                request.execution_scope,
                request.scope.start_frame,
                request.scope.end_frame,
                len(request.input_snapshot.entries),
                len(report.issue_codes),
                report.issue_codes[:12],
            )
        return report

    def submit(self, request: SequenceExecutionRequest) -> Any:
        if not isinstance(request, SequenceExecutionRequest):
            raise TypeError(
                "submit expects a SequenceExecutionRequest."
            )
        if self._submit is None:
            sequence_logger.error(
                "Sequence execution submit blocked: request_id=%s "
                "provider=%s blocker=submitter_unbound",
                request.request_id,
                request.provider_id,
            )
            raise RuntimeError("No sequence execution submitter is bound.")
        report = self.preflight(request)
        if not report.ready:
            raise SequenceExecutionPreflightError(report)
        sequence_logger.info(
            "Sequence execution submit requested: request_id=%s provider=%s "
            "method=%s range=%s-%s input_frames=%s parameter_revision=%s "
            "configuration_source=%s",
            request.request_id,
            request.provider_id,
            request.method_id,
            request.scope.start_frame,
            request.scope.end_frame,
            len(request.input_snapshot.entries),
            request.parameter_revision,
            str(
                request.capability_plan.get(
                    "configuration_source",
                    "authored",
                )
            )[:64],
        )
        try:
            result = self._submit(request)
        except Exception as exc:
            sequence_logger.error(
                "Sequence execution submit failed: request_id=%s provider=%s "
                "method=%s error_type=%s error=%s",
                request.request_id,
                request.provider_id,
                request.method_id,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            raise
        run_id = str(
            result
            if isinstance(result, (str, int))
            else getattr(result, "run_id", "")
        )[:128]
        sequence_logger.info(
            "Sequence execution submit accepted: request_id=%s run_id=%s "
            "result_type=%s",
            request.request_id,
            run_id or "unavailable",
            type(result).__name__,
        )
        return result

    def cancel(self) -> Any:
        """Delegate cancellation to the same controller that owns submit."""

        if self._cancel is None:
            sequence_logger.error(
                "Sequence execution cancellation blocked: "
                "blocker=cancel_port_unbound"
            )
            raise RuntimeError(
                "No sequence execution cancellation port is bound."
            )
        if not self.can_cancel_active:
            sequence_logger.warning(
                "Sequence execution cancellation blocked: "
                "blocker=active_run_not_owned"
            )
            raise RuntimeError(
                "The active execution is not owned by the Sequence workspace."
            )
        sequence_logger.info("Sequence execution cancellation requested")
        try:
            result = self._cancel()
        except Exception as exc:
            sequence_logger.error(
                "Sequence execution cancellation failed: "
                "error_type=%s error=%s",
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            raise
        sequence_logger.info("Sequence execution cancellation accepted")
        return result


def preflight_sequence_execution_request(
    request: SequenceExecutionRequest,
) -> SequenceExecutionPreflight:
    """Run the shared stateless preflight at any public submit boundary."""

    return SequenceExecutionAdapter().preflight(request)


__all__ = [
    "SequenceExecutionAdapter",
    "SequenceExecutionPreflightError",
    "preflight_sequence_execution_request",
]
