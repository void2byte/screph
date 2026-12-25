"""Typed handoff to the existing CV panel authoring surface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
)
from screen_selector.cv.panel.context_ports import CVPanelCompiledArtifact

from ..contracts import (
    SequenceActiveInput,
    SequenceAuthoringRequest,
    SequenceAuthoringStateSnapshot,
    SequenceContext,
    SequenceExecutionRequest,
    SequenceFramePairRef,
    SequenceMethodCardSnapshot,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)
from ..authoring_recipe import (
    build_sequence_authoring_state,
    temporal_input_snapshot_digest,
)
from ..input_focus import (
    default_sequence_input_policy,
    resolve_sequence_active_input,
)
from .capture_source import CaptureSequenceContextAdapter, SequenceCaptureInputIdentity
from screph_process.messages import translate


@dataclass(frozen=True, slots=True)
class PreparedSequenceCVAuthoring:
    """Transient typed handoff; the snapshot remains Capture-owned."""

    request: SequenceAuthoringRequest
    input_snapshot: TemporalInputSnapshot
    authored_artifact: CVPanelCompiledArtifact | None = None
    source_generation: int | None = None
    input_snapshot_digest: str = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.input_snapshot, TemporalInputSnapshot):
            raise TypeError("input_snapshot must be a TemporalInputSnapshot.")
        if self.input_snapshot.snapshot_id != self.request.source_snapshot_ref:
            raise ValueError("Frozen snapshot identity does not match the request.")
        if self.authored_artifact is not None:
            if not isinstance(
                self.authored_artifact,
                CVPanelCompiledArtifact,
            ):
                raise TypeError("authored_artifact must be a CVPanelCompiledArtifact.")
            if (
                self.authored_artifact.artifact_ref
                != self.request.authored_artifact_ref
                or self.request.provider_id != self.authored_artifact.artifact_ref
            ):
                raise ValueError(
                    "Compiled artifact identity does not match the request."
                )
        elif self.request.authored_artifact_ref:
            raise ValueError(
                "Named artifact request requires a compiled artifact snapshot."
            )
        object.__setattr__(
            self,
            "input_snapshot_digest",
            temporal_input_snapshot_digest(self.input_snapshot),
        )


class SequenceExecutionRequestBuilderLike(Protocol):
    def prepare_from_authoring(
        self,
        handoff: object,
        *,
        authoring_state: SequenceAuthoringStateSnapshot | None = None,
    ) -> SequenceExecutionRequest: ...


@dataclass(frozen=True, slots=True)
class _AuthoringInputBinding:
    context: SequenceContext
    identity: SequenceCaptureInputIdentity
    method_identity: tuple[object, ...]


def _method_input_identity(method, authored_artifact=None) -> tuple[object, ...]:
    return (
        method.provider_id, method.method_id, method.algorithm_id,
        method.implementation_id, method.input_pattern,
        method.input_policy or default_sequence_input_policy(method.input_pattern),
        str(method.authored_artifact_ref or "").strip(),
        method.compiled_plan_digest or (
            authored_artifact.compiled_plan_digest if authored_artifact else ""
        ),
    )


class SequenceCVAuthoringAdapter:
    """Freezes exact input, then activates the existing CV authoring UI."""

    def __init__(
        self,
        capture_source: CaptureSequenceContextAdapter,
        activate_cv_panel: Callable[[PreparedSequenceCVAuthoring], Any],
        *,
        authoring_host: Any | None = None,
        authoring_state_sink: (
            Callable[[SequenceAuthoringStateSnapshot], Any] | None
        ) = None,
        resolve_authored_artifact: (
            Callable[[str], CVPanelCompiledArtifact] | None
        ) = None,
    ) -> None:
        self._capture_source = capture_source
        self._activate_cv_panel = activate_cv_panel
        # The host is exposed as a presentation seam only.  SequenceWorkspace
        # can mount its existing compact editor inline without learning about
        # the concrete Video CV workspace type.
        self.authoring_host = authoring_host
        self._authoring_state_sink = authoring_state_sink
        self._resolve_authored_artifact = resolve_authored_artifact
        self._request_revision = 0
        self._active_handoff: PreparedSequenceCVAuthoring | None = None
        self._active_input_binding: _AuthoringInputBinding | None = None
        self._current_state: SequenceAuthoringStateSnapshot | None = None
        self._last_authoring_revision = 0
        self._activating_handoff: PreparedSequenceCVAuthoring | None = None

    def open_in_cv(
        self,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        active_input: SequenceActiveInput | None = None,
    ) -> SequenceAuthoringRequest:
        prepared, input_binding = self._prepare_handoff(
            context,
            method,
            active_input,
        )
        request = prepared.request
        previous_handoff = self._active_handoff
        previous_input_binding = self._active_input_binding
        previous_state = self._current_state
        previous_revision = self._last_authoring_revision
        previous_activation = self._activating_handoff
        self._active_handoff = prepared
        self._active_input_binding = input_binding
        self._current_state = None
        self._last_authoring_revision = 0
        self._activating_handoff = prepared
        try:
            self._activate_cv_panel(prepared)
            if not self._binding_is_current(input_binding):
                raise RuntimeError("sequence_authoring_context_stale: context changed during activation.")
            if (
                self._active_handoff is prepared
                and self._current_state is not None
                and self._authoring_state_sink is not None
            ):
                self._authoring_state_sink(self._current_state)
        except Exception:
            # Activation can publish synchronously or even open a newer binding.
            # Roll back only our transaction, and never resurrect a stale source.
            if self._active_handoff is prepared:
                if self._binding_is_current(previous_input_binding):
                    self._active_handoff = previous_handoff
                    self._active_input_binding = previous_input_binding
                    self._current_state = previous_state
                    self._last_authoring_revision = previous_revision
                else:
                    self.close_binding()
            raise
        finally:
            if self._activating_handoff is prepared:
                self._activating_handoff = previous_activation
        return request

    def _prepare_handoff(
        self,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        active_input: SequenceActiveInput | None = None,
    ) -> tuple[PreparedSequenceCVAuthoring, _AuthoringInputBinding]:
        """Freeze and bind exact input without deciding which UI consumes it."""

        self._release_stale_input()
        if not context.source_ready or context.scope is None:
            raise RuntimeError(translate(
                "CVMessages",
                "Для подготовки метода нужен непустой источник кадров.",
            ))
        if not method.available:
            raise RuntimeError(
                method.unavailable_reason or translate(
                    "CVMessages",
                    "Выбранный CV provider недоступен.",
                )
            )
        policy = method.input_policy or default_sequence_input_policy(
            method.input_pattern
        )
        resolved_input = resolve_sequence_active_input(
            context,
            policy,
        )
        if resolved_input is None:
            raise RuntimeError(translate(
                "CVMessages",
                "Не удалось построить representative input для метода.",
            ))
        if (
            resolved_input.input_pattern is not method.input_pattern
            or resolved_input.focus_sample.context_digest != context.digest
            or (active_input is not None and active_input != resolved_input)
        ):
            raise RuntimeError(
                translate("CVMessages", "Representative input принадлежит другому method/context.")
            )
        if not resolved_input.complete:
            issues = ", ".join(resolved_input.issue_codes) or "incomplete_input"
            raise RuntimeError(
                translate(
                    "CVMessages",
                    "Representative input неполон; измените anchor/range ({issues}).",
                ).format(issues=issues)
            )

        artifact_ref = str(method.authored_artifact_ref or "").strip()
        authored_artifact = None
        if artifact_ref:
            if self._resolve_authored_artifact is None:
                raise RuntimeError("Named CV artifact resolver is unavailable.")
            authored_artifact = self._resolve_authored_artifact(artifact_ref)
            if not isinstance(
                authored_artifact,
                CVPanelCompiledArtifact,
            ):
                raise TypeError(
                    "Named CV artifact resolver returned an invalid snapshot."
                )
            if authored_artifact.artifact_ref != artifact_ref or (
                method.compiled_plan_digest
                and authored_artifact.compiled_plan_digest
                != method.compiled_plan_digest
            ):
                raise RuntimeError("Named CV artifact changed after method projection.")
        input_identity = self._capture_source.input_identity(context)
        method_identity = _method_input_identity(method, authored_artifact)
        previous_binding = self._active_input_binding
        try:
            if (
                self._active_handoff is not None
                and previous_binding is not None
                and previous_binding.identity == input_identity
                and previous_binding.method_identity == method_identity
            ):
                frozen = self._active_handoff.input_snapshot
            else:
                frozen = self._capture_source.freeze_scope(context.scope)
            if (
                self._capture_source.input_identity(context) != input_identity
                or frozen.timeline_id != context.timeline_id
                or frozen.timeline_revision != context.timeline_revision
            ):
                raise RuntimeError(
                    translate(
                        "CVMessages",
                        "Источник изменился во время подготовки; обновите рабочее "
                        "пространство.",
                    )
                )
        except Exception:
            self._release_stale_input()
            raise
        self._request_revision += 1
        summary = self._build_summary(context, method, resolved_input)
        request = SequenceAuthoringRequest(
            request_revision=self._request_revision,
            context_digest=context.digest,
            project_ref=context.project_ref,
            project_revision=context.project_revision,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            source_snapshot_ref=frozen.snapshot_id,
            scope=context.scope,
            representative_frame=context.scope.anchor_frame,
            provider_id=method.provider_id,
            method_id=method.method_id,
            input_pattern=method.input_pattern,
            summary=summary,
            authored_artifact_ref=artifact_ref,
        )
        prepared = PreparedSequenceCVAuthoring(
            request=request,
            input_snapshot=frozen,
            authored_artifact=authored_artifact,
            source_generation=input_identity.source_generation,
        )
        return prepared, _AuthoringInputBinding(context, input_identity, method_identity)

    @property
    def current_authoring_state(
        self,
    ) -> SequenceAuthoringStateSnapshot | None:
        return self._current_state

    def execution_readiness(
        self,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
    ) -> tuple[bool, tuple[str, ...]]:
        """Check the active immutable binding without reading CV widgets."""

        if not isinstance(context, SequenceContext):
            raise TypeError("context must be a SequenceContext.")
        if not isinstance(method, SequenceMethodCardSnapshot):
            raise TypeError("method must be a SequenceMethodCardSnapshot.")
        if not method.available:
            return False, method.capability_issue_codes or ("sequence_capability_unavailable",)
        self._release_stale_input()
        handoff = self._active_handoff
        state = self._current_state
        if handoff is None:
            return False, ("sequence_authoring_binding_required",)
        if state is None:
            return False, ("sequence_authored_recipe_unavailable",)
        request = handoff.request
        if (
            request.context_digest != context.digest
            or request.project_ref != context.project_ref
            or request.project_revision != context.project_revision
            or request.timeline_id != context.timeline_id
            or request.timeline_revision != context.timeline_revision
            or not self._binding_is_current(self._active_input_binding)
        ):
            return False, ("sequence_authoring_context_stale",)
        if (
            request.provider_id != method.provider_id
            or request.method_id != method.method_id
            or request.input_pattern is not method.input_pattern
            or request.authored_artifact_ref != method.authored_artifact_ref
            or self._active_input_binding.method_identity
            != _method_input_identity(method, handoff.authored_artifact)
        ):
            return False, ("sequence_authoring_method_mismatch",)
        if not state.ready:
            return False, state.issue_codes or ("sequence_capability_unavailable",)
        return True, ()

    def default_execution_readiness(
        self,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        active_input: SequenceActiveInput | None = None,
    ) -> tuple[bool, tuple[str, ...]]:
        """Check whether declared provider defaults may run without CV authoring."""

        if not isinstance(context, SequenceContext):
            raise TypeError("context must be a SequenceContext.")
        if not isinstance(method, SequenceMethodCardSnapshot):
            raise TypeError("method must be a SequenceMethodCardSnapshot.")
        if not context.source_ready or context.scope is None:
            return False, ("sequence_source_unavailable",)
        if not method.available:
            return False, ("sequence_capability_unavailable",)
        if method.authored_artifact_ref:
            return False, ("sequence_named_artifact_authoring_required",)
        if not method.default_execution_supported:
            return False, method.default_execution_issue_codes or (
                "sequence_default_execution_unsupported",
            )
        if method.authoring_revision:
            return False, ("sequence_authored_recipe_requires_refresh",)

        handoff = self._active_handoff
        if handoff is not None:
            request = handoff.request
            same_method = bool(
                request.provider_id == method.provider_id
                and request.method_id == method.method_id
                and request.input_pattern is method.input_pattern
                and request.authored_artifact_ref == method.authored_artifact_ref
            )
            if same_method:
                authored_ready, authored_issues = self.execution_readiness(
                    context,
                    method,
                )
                return False, (
                    ("sequence_authored_recipe_available",)
                    if authored_ready
                    else authored_issues
                )

        policy = method.input_policy or default_sequence_input_policy(
            method.input_pattern
        )
        resolved_input = active_input or resolve_sequence_active_input(
            context,
            policy,
        )
        if resolved_input is None:
            return False, ("sequence_active_input_unavailable",)
        if (
            resolved_input.input_pattern is not method.input_pattern
            or resolved_input.focus_sample.context_digest != context.digest
        ):
            return False, ("sequence_active_input_context_mismatch",)
        if not resolved_input.complete:
            return False, resolved_input.issue_codes or (
                "sequence_active_input_incomplete",
            )
        return True, ()

    def prepare_default_execution_request(
        self,
        execution_builder: SequenceExecutionRequestBuilderLike,
        *,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        active_input: SequenceActiveInput | None = None,
    ) -> SequenceExecutionRequest:
        """Build the existing exact recipe from owner-declared safe defaults."""

        ready, issue_codes = self.default_execution_readiness(
            context,
            method,
            active_input,
        )
        if not ready:
            codes = ", ".join(issue_codes) or "sequence_execution_unavailable"
            raise RuntimeError(f"Sequence default execution is not ready: {codes}.")
        prepared, _input_binding = self._prepare_handoff(context, method, active_input)
        provider_capability = dict(method.provider_capability or {})
        supported_gap_policies = tuple(
            str(item or "").strip()
            for item in tuple(
                provider_capability.get("supported_gap_policies") or ()
            )
            if str(item or "").strip()
        )
        supported_directions = tuple(
            str(item or "").strip()
            for item in tuple(
                provider_capability.get("supported_directions") or ()
            )
            if str(item or "").strip()
        )
        supported_scopes = tuple(
            str(item or "").strip()
            for item in tuple(
                provider_capability.get("supported_scopes") or ()
            )
            if str(item or "").strip()
        )
        if (
            not supported_gap_policies
            or not supported_directions
            or "offline_range" not in supported_scopes
        ):
            raise RuntimeError(
                "Sequence provider default capability contract is incomplete."
            )
        default_gap_policy = supported_gap_policies[0]
        default_direction = supported_directions[0]
        capability_plan = {
            "ready": True,
            "issue_codes": (),
            "supported_input_patterns": (method.input_pattern.value,),
            "supported_scopes": supported_scopes,
            "supported_directions": supported_directions,
            "supported_gap_policies": supported_gap_policies,
            "supported_execution_targets": ("run",),
            "configuration_source": "temporal_provider_defaults",
            "provider_contract": provider_capability,
        }
        default_state = build_sequence_authoring_state(
            prepared.request,
            prepared.input_snapshot,
            authoring_revision=1,
            parameter_revision=0,
            params=dict(method.default_params),
            capability_plan=capability_plan,
            input_snapshot_digest=prepared.input_snapshot_digest,
            execution_scope="offline_range",
            gap_policy=default_gap_policy,
            direction=default_direction,
            stride=1,
            processing_scale=1.0,
            pre_roll_frames=0,
            post_roll_frames=0,
            live_drop_policy="reject",
        )
        prepare = getattr(execution_builder, "prepare_from_authoring", None)
        if not callable(prepare):
            raise TypeError("execution_builder must provide prepare_from_authoring().")
        return prepare(prepared, authoring_state=default_state)

    def prepare_execution_request(
        self,
        execution_builder: SequenceExecutionRequestBuilderLike,
        *,
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
    ) -> SequenceExecutionRequest:
        """Materialize the current exact recipe through the execution port."""

        ready, issue_codes = self.execution_readiness(context, method)
        if not ready:
            codes = ", ".join(issue_codes) or "sequence_execution_unavailable"
            raise RuntimeError(f"Sequence execution binding is not ready: {codes}.")
        handoff = self._active_handoff
        state = self._current_state
        assert handoff is not None and state is not None
        prepare = getattr(execution_builder, "prepare_from_authoring", None)
        if not callable(prepare):
            raise TypeError("execution_builder must provide prepare_from_authoring().")
        return prepare(handoff, authoring_state=state)

    def accept_authoring_state(
        self,
        state: SequenceAuthoringStateSnapshot,
    ) -> SequenceAuthoringStateSnapshot:
        """Accept one host publication only for the active binding token."""

        if not isinstance(state, SequenceAuthoringStateSnapshot):
            raise TypeError("authoring state must be a SequenceAuthoringStateSnapshot.")
        handoff = self._active_handoff
        if handoff is None:
            raise RuntimeError("No Sequence authoring binding is active.")
        if not self._binding_is_current(self._active_input_binding):
            self._release_stale_input()
            raise RuntimeError("Stale or foreign Sequence authoring state was rejected.")
        request = handoff.request
        if (
            state.request_revision != request.request_revision
            or state.context_digest != request.context_digest
            or state.project_ref != request.project_ref
            or state.project_revision != request.project_revision
            or state.timeline_id != request.timeline_id
            or state.timeline_revision != request.timeline_revision
            or state.source_snapshot_ref != request.source_snapshot_ref
            or state.input_snapshot_digest != handoff.input_snapshot_digest
            or state.provider_id != request.provider_id
            or state.method_id != request.method_id
            or state.input_pattern is not request.input_pattern
            or (
                request.authored_artifact_ref
                and (
                    state.execution_definition.get("artifact_ref")
                    != request.authored_artifact_ref
                    or handoff.authored_artifact is None
                    or state.compiled_plan_digest
                    != handoff.authored_artifact.compiled_plan_digest
                )
            )
        ):
            raise RuntimeError(
                "Stale or foreign Sequence authoring state was rejected."
            )
        if state.authoring_revision <= self._last_authoring_revision:
            raise RuntimeError("Out-of-order Sequence authoring state was rejected.")
        previous_state = self._current_state
        previous_revision = self._last_authoring_revision
        self._current_state = state
        self._last_authoring_revision = state.authoring_revision
        try:
            if (
                self._authoring_state_sink is not None
                and self._activating_handoff is not handoff
            ):
                self._authoring_state_sink(state)
        except Exception:
            if self._active_handoff is handoff:
                self._current_state = previous_state
                self._last_authoring_revision = previous_revision
            raise
        return state

    def close_binding(self) -> None:
        self._active_handoff = None
        self._active_input_binding = None
        self._current_state = None
        self._last_authoring_revision = 0

    def _binding_is_current(self, binding: _AuthoringInputBinding | None) -> bool:
        if binding is None:
            return False
        try:
            return self._capture_source.input_identity(binding.context) == binding.identity
        except RuntimeError:
            return False

    def _release_stale_input(self) -> None:
        binding = self._active_input_binding
        if binding is None:
            return
        try:
            if self._capture_source.input_is_current(binding.identity):
                return
        except RuntimeError:
            pass
        self.close_binding()

    @staticmethod
    def _build_summary(
        context: SequenceContext,
        method: SequenceMethodCardSnapshot,
        active_input: SequenceActiveInput,
    ) -> dict[str, object]:
        assert context.scope is not None
        summary: dict[str, object] = {
            "range": (
                context.scope.start_frame,
                context.scope.end_frame,
            ),
            "anchor_frame": context.scope.anchor_frame,
            "frame_count": context.scope.frame_count,
            "output_kinds": method.output_kinds,
            "active_input": _active_input_summary(active_input),
        }
        input_ref = active_input.input_ref
        if isinstance(input_ref, SequenceFramePairRef):
            summary["frame_pair"] = (
                input_ref.reference.timeline_frame_index,
                input_ref.target.timeline_frame_index,
            )
        elif isinstance(input_ref, SequenceWindowRef):
            summary["window"] = (
                input_ref.first.timeline_frame_index,
                input_ref.last.timeline_frame_index,
            )
        return summary


def _active_input_summary(
    active_input: SequenceActiveInput,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "pattern": active_input.input_pattern.value,
        "complete": active_input.complete,
        "focus_frame": active_input.focus_sample.timeline_frame_index,
        "issue_codes": active_input.issue_codes,
        "anchor_role": active_input.policy.anchor_role.value,
        "boundary_policy": active_input.policy.boundary_policy.value,
    }
    input_ref = active_input.input_ref
    if isinstance(input_ref, SequenceFramePairRef):
        payload.update(
            {
                "kind": "pair",
                "reference_frame": input_ref.reference.timeline_frame_index,
                "target_frame": input_ref.target.timeline_frame_index,
                "delta_frames": input_ref.delta_frames,
            }
        )
    elif isinstance(input_ref, SequenceWindowRef):
        payload.update(
            {
                "kind": "window",
                "start_frame": input_ref.first.timeline_frame_index,
                "end_frame": input_ref.last.timeline_frame_index,
                "requested_start_frame": input_ref.requested_start_frame,
                "requested_end_frame": input_ref.requested_end_frame,
                "clipped_before": input_ref.clipped_before,
                "clipped_after": input_ref.clipped_after,
            }
        )
    elif isinstance(input_ref, SequenceTimelineSampleRef):
        payload["kind"] = "sample"
        payload["frame"] = input_ref.timeline_frame_index
    else:
        payload["kind"] = "unavailable"
    return payload


__all__ = [
    "PreparedSequenceCVAuthoring",
    "SequenceCVAuthoringAdapter",
]
