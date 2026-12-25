from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.execution import (
    SequenceExecutionAdapter,
    SequenceExecutionPreflightError,
)
from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    PreparedSequenceCVAuthoring,
    SequenceCVAuthoringAdapter,
)
from screen_selector.cv.sequences.authoring_recipe import (
    build_sequence_authoring_state,
)
from screen_selector.cv.sequences.contracts import (
    SequenceAuthoringRequest,
    SequenceContext,
    SequenceExecutionRequest,
    SequenceExecutionTarget,
    SequenceInputPattern,
    SequenceMethodCardSnapshot,
    SequenceScope,
)


def _snapshot(
    *,
    snapshot_id: str = "snapshot-a",
    timeline_id: str = "timeline-a",
    timeline_revision: int = 2,
) -> TemporalInputSnapshot:
    entries = tuple(
        TemporalInputEntry(
            sequence,
            SourceFrameRef(
                "asset-a",
                "revision-a",
                source_frame_ordinal=sequence,
            ),
        )
        for sequence in range(3)
    )
    return TemporalInputSnapshot(
        snapshot_id,
        entries,
        timeline_id,
        timeline_revision,
    )


def _context() -> SequenceContext:
    return SequenceContext(
        project_ref="project-a",
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=3,
        scope=SequenceScope(0, 2, 1),
        source_snapshot_ref="snapshot-a",
        context_revision=1,
    )


def _method() -> SequenceMethodCardSnapshot:
    return SequenceMethodCardSnapshot(
        provider_id="tracker",
        method_id="track_single_bbox",
        display_name="Tracker",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        output_kinds=("track_observation",),
        profile_ids=("tracking.general_object_2d",),
        available=True,
        provider_capability={
            "supported_gap_policies": ("fail",),
            "supported_directions": ("forward", "backward"),
            "supported_scopes": ("offline_range",),
        },
    )


def _authoring_source(context, snapshot):
    source = CaptureSequenceContextAdapter(
        project_ref=lambda: context.project_ref,
        project_revision=lambda: context.project_revision,
        timeline_state=lambda: {"timeline_id": context.timeline_id,
            "timeline_revision": context.timeline_revision, "source_generation": 0},
        frame_count=lambda: context.source_frame_count,
        current_frame=lambda: context.scope.anchor_frame,
        freeze_range=lambda _start, _end: snapshot,
    )
    return source, source.read_context(context.scope)


def test_execution_adapter_builds_one_immutable_request_and_submits_it(caplog):
    submitted = []
    adapter = SequenceExecutionAdapter(
        lambda request: submitted.append(request) or "run-a",
        request_id_factory=lambda: "request-a",
    )

    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        params={"threshold": 0.7},
        parameter_revision=3,
        recipe_digest="recipe-a",
        compiled_plan_digest="plan-a",
        capability_plan={"ready": True},
        owner_id="sequence:test",
        cancellation_group="sequence:test:run",
    )

    assert isinstance(request, SequenceExecutionRequest)
    assert request.request_id == "request-a"
    assert request.source_snapshot_ref == "snapshot-a"
    assert request.scope == SequenceScope(0, 2, 1)
    assert request.params == {"threshold": 0.7}
    assert request.recipe_digest == "recipe-a"
    assert request.compiled_plan_digest == "plan-a"
    with caplog.at_level(
        "INFO",
        logger="screen_selector.cv.sequence_runtime",
    ):
        assert adapter.submit(request) == "run-a"
    assert submitted == [request]
    assert "Sequence execution submit requested" in caplog.text
    assert "request_id=request-a" in caplog.text
    assert "run_id=run-a" in caplog.text
    assert "threshold" not in caplog.text
    assert "0.7" not in caplog.text
    with pytest.raises(TypeError):
        request.params["threshold"] = 0.2


def test_exact_authoring_recipe_roundtrips_into_execution_request():
    context = _context()
    input_snapshot = _snapshot()
    authoring_request = SequenceAuthoringRequest(
        request_revision=2,
        context_digest=context.digest,
        project_ref=context.project_ref,
        project_revision=context.project_revision,
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        source_snapshot_ref=input_snapshot.snapshot_id,
        scope=context.scope,
        representative_frame=1,
        provider_id="tracker",
        method_id="track_single_bbox",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
    )
    handoff = PreparedSequenceCVAuthoring(
        authoring_request,
        input_snapshot,
    )
    state = build_sequence_authoring_state(
        authoring_request,
        input_snapshot,
        authoring_revision=5,
        parameter_revision=3,
        params={"threshold": 0.7},
        capability_plan={
            "ready": True,
            "issue_codes": (),
            "supported_input_patterns": ("stateful_stream",),
            "supported_scopes": ("offline_range",),
            "supported_directions": ("forward",),
        },
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=0.5,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )

    execution = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-authored",
    ).prepare_from_authoring(
        handoff,
        authoring_state=state,
    )

    assert execution.params == {"threshold": 0.7}
    assert execution.parameter_revision == 3
    assert execution.recipe_digest == state.recipe_digest
    assert execution.processing_scale == 0.5
    assert execution.capability_plan["ready"] is True
    with pytest.raises(TypeError):
        state.capability_plan["ready"] = False
    with pytest.raises(ValueError, match="content"):
        replace(state, capability_plan={"ready": False})


def test_operator_command_uses_current_binding_and_owner_cancel_port():
    context = _context()
    input_snapshot = _snapshot()
    source, context = _authoring_source(context, input_snapshot)
    activated = []
    authoring = SequenceCVAuthoringAdapter(
        source,
        activated.append,
    )
    request = authoring.open_in_cv(context, _method())
    handoff = activated[0]
    state = build_sequence_authoring_state(
        request,
        input_snapshot,
        authoring_revision=1,
        parameter_revision=2,
        params={"threshold": 0.8},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
    )
    authoring.accept_authoring_state(state)
    lifecycle = {"running": False, "owned": False, "cancelled": False}
    submitted = []

    def _submit(execution_request):
        submitted.append(execution_request)
        lifecycle["running"] = True
        lifecycle["owned"] = True
        return "run-sequence"

    def _cancel():
        lifecycle["cancelled"] = True
        lifecycle["running"] = False

    execution = SequenceExecutionAdapter(
        _submit,
        cancel=_cancel,
        is_running=lambda: lifecycle["running"],
        can_cancel_active=lambda: lifecycle["owned"],
        request_id_factory=lambda: "request-operator",
    )

    execution_request = authoring.prepare_execution_request(
        execution,
        context=context,
        method=_method(),
    )
    assert execution.submit(execution_request) == "run-sequence"
    assert submitted[0].source_snapshot_ref == input_snapshot.snapshot_id
    assert submitted[0].recipe_digest == state.recipe_digest
    assert execution.is_running is True
    assert execution.can_cancel_active is True

    execution.cancel()

    assert lifecycle["cancelled"] is True
    assert execution.is_running is False
    stale_context = replace(
        context,
        scope=SequenceScope(0, 2, 2),
        context_revision=2,
    )
    ready, issue_codes = authoring.execution_readiness(
        stale_context,
        _method(),
    )
    assert ready is False
    assert issue_codes == ("sequence_authoring_context_stale",)


def test_owner_declared_defaults_build_exact_recipe_without_opening_cv():
    context = _context()
    input_snapshot = _snapshot()
    source, context = _authoring_source(context, input_snapshot)
    activated = []
    authoring = SequenceCVAuthoringAdapter(
        source,
        activated.append,
    )
    method = replace(
        _method(),
        provider_id="flow",
        method_id="estimate_optical_flow",
        input_pattern=SequenceInputPattern.FRAME_PAIR,
        requires_seed_bbox=False,
        default_execution_supported=True,
        default_params={"levels": 3, "window_size": 15},
        provider_capability={
            "supported_gap_policies": ("explicit_gap",),
            "supported_directions": ("forward", "backward"),
            "supported_scopes": ("offline_range",),
        },
    )
    execution = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-defaults"
    )

    ready, issues = authoring.default_execution_readiness(context, method)
    request = authoring.prepare_default_execution_request(
        execution,
        context=context,
        method=method,
    )

    assert ready is True
    assert issues == ()
    assert activated == []
    assert request.params == {"levels": 3, "window_size": 15}
    assert request.recipe_digest
    assert request.capability_plan["configuration_source"] == (
        "temporal_provider_defaults"
    )
    assert execution.preflight(request).ready is True


def test_default_execution_does_not_hide_required_calibration():
    method = replace(
        _method(),
        provider_id="odometry",
        method_id="estimate_visual_odometry",
        requires_seed_bbox=False,
        default_execution_issue_codes=(
            "sequence_camera_calibration_required",
        ),
    )
    authoring = SequenceCVAuthoringAdapter(
        SimpleNamespace(freeze_scope=lambda _scope: _snapshot()),
        lambda _handoff: None,
    )

    ready, issues = authoring.default_execution_readiness(
        _context(),
        method,
    )

    assert ready is False
    assert issues == ("sequence_camera_calibration_required",)
    with pytest.raises(RuntimeError, match="camera_calibration_required"):
        authoring.prepare_default_execution_request(
            SequenceExecutionAdapter(),
            context=_context(),
            method=method,
        )


def test_execution_request_rejects_stale_frozen_timeline_identity():
    adapter = SequenceExecutionAdapter(request_id_factory=lambda: "request-a")

    with pytest.raises(ValueError, match="timeline_revision"):
        adapter.prepare(
            _context(),
            _method(),
            _snapshot(timeline_revision=3),
        )


def test_execution_adapter_rejects_unavailable_method_before_submit():
    unavailable = SequenceMethodCardSnapshot(
        provider_id="tracker",
        method_id="track_single_bbox",
        display_name="Tracker",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        output_kinds=("track_observation",),
        profile_ids=("tracking.general_object_2d",),
        available=False,
        unavailable_reason="backend missing",
    )

    with pytest.raises(RuntimeError, match="backend missing"):
        SequenceExecutionAdapter().prepare(
            _context(),
            unavailable,
            _snapshot(),
        )


def test_execution_adapter_blocks_declared_capability_failure_before_submit(caplog):
    submitted = []
    adapter = SequenceExecutionAdapter(
        lambda request: submitted.append(request),
        request_id_factory=lambda: "request-a",
    )
    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        capability_plan={
            "ready": False,
            "reason_code": "reader_direction_unsupported",
        },
    )

    with caplog.at_level(
        "WARNING",
        logger="screen_selector.cv.sequence_runtime",
    ):
        report = adapter.preflight(request)
    assert report.ready is False
    assert report.issue_codes == ("reader_direction_unsupported",)
    with pytest.raises(
        SequenceExecutionPreflightError,
        match="reader_direction_unsupported",
    ):
        adapter.submit(request)
    assert submitted == []
    assert "Sequence execution preflight blocked" in caplog.text
    assert "issues=('reader_direction_unsupported',)" in caplog.text


def test_execution_preflight_uses_only_explicit_capability_declarations():
    adapter = SequenceExecutionAdapter(request_id_factory=lambda: "request-a")
    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        execution_scope="offline_range",
        capability_plan={
            "supported_input_patterns": ("frame_pair",),
            "supported_scopes": ("window_preview",),
            "supported_directions": ("backward",),
            "stale": True,
        },
    )

    report = adapter.preflight(request)

    assert report.ready is False
    assert report.issue_codes == (
        "sequence_context_stale",
        "sequence_input_pattern_unsupported",
        "sequence_execution_scope_unsupported",
        "sequence_direction_unsupported",
    )


@pytest.mark.parametrize(
    ("input_pattern", "issue_code"),
    (
        (
            SequenceInputPattern.MULTI_STREAM,
            "sequence_multi_stream_source_contract_unavailable",
        ),
        (
            SequenceInputPattern.OFFLINE_GLOBAL,
            "sequence_offline_global_execution_contract_unavailable",
        ),
    ),
)
def test_execution_preflight_rejects_unimplemented_global_input_contracts(
    input_pattern,
    issue_code,
):
    method = replace(_method(), input_pattern=input_pattern)
    adapter = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-unimplemented-pattern"
    )
    request = adapter.prepare(
        _context(),
        method,
        _snapshot(),
        capability_plan={
            "ready": True,
            "supported_input_patterns": (input_pattern.value,),
        },
    )

    report = adapter.preflight(request)

    assert report.ready is False
    assert issue_code in report.issue_codes


@pytest.mark.parametrize(
    ("execution_target", "issue_code"),
    (
        (
            SequenceExecutionTarget.PREVIEW,
            "sequence_preview_execution_contract_unavailable",
        ),
        (
            SequenceExecutionTarget.RETRY,
            "sequence_retry_checkpoint_contract_unavailable",
        ),
    ),
)
def test_execution_preflight_rejects_preview_and_retry_run_fallback(
    execution_target,
    issue_code,
):
    adapter = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-unimplemented-target"
    )
    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        execution_target=execution_target,
        capability_plan={
            "ready": True,
            "supported_execution_targets": (
                execution_target.value,
            ),
        },
    )

    report = adapter.preflight(request)

    assert report.ready is False
    assert report.issue_codes == (issue_code,)


@pytest.mark.parametrize(
    ("execution_scope", "issue_code"),
    (
        (
            "live",
            "sequence_live_execution_contract_unavailable",
        ),
        (
            "window_preview",
            "sequence_execution_scope_unsupported",
        ),
    ),
)
def test_execution_preflight_rejects_unowned_sequence_scopes(
    execution_scope,
    issue_code,
):
    adapter = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-unimplemented-scope"
    )
    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        execution_scope=execution_scope,
        capability_plan={
            "ready": True,
            "supported_scopes": (execution_scope,),
        },
    )

    report = adapter.preflight(request)

    assert report.ready is False
    assert report.issue_codes == (issue_code,)


def test_execution_preflight_rejects_unmaterialized_pre_post_roll():
    adapter = SequenceExecutionAdapter(
        request_id_factory=lambda: "request-pre-roll"
    )
    request = adapter.prepare(
        _context(),
        _method(),
        _snapshot(),
        pre_roll_frames=2,
        post_roll_frames=3,
        capability_plan={"ready": True},
    )

    report = adapter.preflight(request)

    assert report.ready is False
    assert report.issue_codes == (
        "sequence_pre_post_roll_contract_unavailable",
    )
