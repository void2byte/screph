"""Acquisition lifetime, fresh authoring and real Capture/controller evidence."""

from dataclasses import replace
import json
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import TemporalInputEntry, TemporalInputSnapshot
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FILE
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.source_fingerprint import fingerprint_file
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.panel.video_workspace import VideoCvWorkspaceController
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
from screen_selector.cv.sequences.adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
from screen_selector.cv.sequences.adapters.execution import SequenceExecutionAdapter
from screen_selector.cv.sequences.authoring_recipe import build_sequence_authoring_state
from screen_selector.cv.sequences.contracts import SequenceInputPattern, SequenceMethodCardSnapshot, SequenceScope
from screen_selector.cv.sequences.input_focus import default_sequence_input_policy, resolve_sequence_active_input
from screen_selector.cv.sequences.profile_projection import project_temporal_providers
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.cv.temporal.service import TemporalRunService


def _method(pattern=SequenceInputPattern.STATEFUL_STREAM):
    return SequenceMethodCardSnapshot(
        provider_id="screph.native.scene_difference.v1", method_id="detect_scene_changes",
        display_name="Scene difference", input_pattern=pattern, output_kinds=("scene_boundary",),
        profile_ids=("test",), available=True,
        provider_capability={"supported_gap_policies": ("fail",),
            "supported_directions": ("forward", "backward"), "supported_scopes": ("offline_range",)},
    )


def _state(handoff, *, revision=1, gap=8, direction="forward", stride=1):
    return build_sequence_authoring_state(
        handoff.request, handoff.input_snapshot, authoring_revision=revision,
        parameter_revision=revision, params={"threshold": .35, "minimum_gap": gap},
        capability_plan={"ready": True, "issue_codes": (),
            "supported_gap_policies": ("fail",), "supported_directions": ("forward", "backward"),
            "supported_scopes": ("offline_range",)},
        input_snapshot_digest=handoff.input_snapshot_digest, execution_scope="offline_range",
        gap_policy="fail", direction=direction, stride=stride, processing_scale=1.0,
        pre_roll_frames=0, post_roll_frames=0, live_drop_policy="reject",
    )


@pytest.fixture
def owner():
    metadata = {"timeline_id": "timeline", "timeline_revision": 3, "source_generation": 7,
                "frame_count": 13, "current_frame": 0, "project_ref": "project-a", "project_revision": 2}
    frozen = []

    def freeze(start, end):
        snapshot = TemporalInputSnapshot(f"snapshot_{uuid4().hex}", tuple(
            TemporalInputEntry(seq, SourceFrameRef("asset", "revision", source_frame_ordinal=index))
            for seq, index in enumerate(range(start, end + 1))),
            metadata["timeline_id"], metadata["timeline_revision"])
        frozen.append(snapshot)
        return snapshot

    source = CaptureSequenceContextAdapter(
        project_ref=lambda: metadata["project_ref"], project_revision=lambda: metadata["project_revision"],
        timeline_state=lambda: metadata, frame_count=lambda: metadata["frame_count"],
        current_frame=lambda: metadata["current_frame"], freeze_range=freeze)
    handoffs, published = [], []
    authoring = SequenceCVAuthoringAdapter(source, handoffs.append, authoring_state_sink=published.append)
    return SimpleNamespace(metadata=metadata, frozen=frozen, source=source,
        handoffs=handoffs, published=published, authoring=authoring)


@pytest.mark.parametrize("pattern", [SequenceInputPattern.INDEPENDENT_FRAME,
    SequenceInputPattern.FRAME_PAIR, SequenceInputPattern.SLIDING_WINDOW, SequenceInputPattern.STATEFUL_STREAM])
def test_anchor_reuses_acquisition_but_rebuilds_representative_and_recipe(owner, pattern):
    method = _method(pattern)
    for anchor in (4, 9):
        context = owner.source.read_context(SequenceScope(0, 12, anchor))
        owner.authoring.open_in_cv(context, method)
        handoff = owner.handoffs[-1]
        owner.authoring.accept_authoring_state(_state(handoff))
        assert handoff.request.representative_frame == anchor
        assert handoff.request.summary["active_input"]["focus_frame"] == anchor
        if pattern is SequenceInputPattern.FRAME_PAIR:
            assert handoff.request.summary["frame_pair"] == (anchor - 1, anchor)
        if pattern is SequenceInputPattern.SLIDING_WINDOW:
            assert handoff.request.summary["window"] == (anchor - 1, anchor + 1)
    assert len(owner.frozen) == 1
    assert owner.handoffs[0].input_snapshot is owner.handoffs[1].input_snapshot
    assert owner.handoffs[0].request.context_digest != owner.handoffs[1].request.context_digest
    assert owner.handoffs[0].request.request_revision < owner.handoffs[1].request.request_revision
    assert owner.published[0].recipe_digest != owner.published[1].recipe_digest
    with pytest.raises(RuntimeError, match="Stale"):
        owner.authoring.accept_authoring_state(_state(owner.handoffs[0], revision=9))
    owner.authoring.close_binding()
    owner.authoring.open_in_cv(context, method)
    assert len(owner.frozen) == 2


@pytest.mark.parametrize("field,value", [("source_generation", 8), ("timeline_revision", 4),
    ("timeline_id", "other"), ("project_ref", "project-b"), ("project_revision", 3), ("frame_count", 14)])
def test_changed_acquisition_invalidates_old_context_and_late_state(owner, field, value):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    owner.authoring.open_in_cv(context, _method())
    old_state = _state(owner.handoffs[-1])
    owner.authoring.accept_authoring_state(old_state)
    owner.metadata[field] = value
    assert not owner.authoring.execution_readiness(context, _method())[0]
    with pytest.raises(RuntimeError, match="Stale|No Sequence authoring binding"):
        owner.authoring.accept_authoring_state(_state(owner.handoffs[-1], revision=2))
    fresh = owner.source.read_context(context.scope)
    assert fresh.digest != context.digest
    owner.authoring.open_in_cv(fresh, _method())
    assert len(owner.frozen) == 2
    assert owner.handoffs[-1].input_snapshot.snapshot_id != owner.handoffs[0].input_snapshot.snapshot_id


@pytest.mark.parametrize("change", ["range", "single_frame", "method", "implementation", "policy"])
def test_range_or_method_change_acquires_new_input(owner, change):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    method = _method()
    owner.authoring.open_in_cv(context, method)
    owner.authoring.accept_authoring_state(_state(owner.handoffs[-1]))
    if change == "range":
        context = owner.source.read_context(SequenceScope(3, 10, 4))
    elif change == "single_frame":
        context = owner.source.read_context(SequenceScope(4, 4, 4))
    elif change == "method":
        method = replace(method, method_id="another_method")
    elif change == "implementation":
        method = replace(method, implementation_id="another_implementation")
    else:
        method = replace(method, input_policy=replace(default_sequence_input_policy(method.input_pattern), minimum_samples=2))
    if change in {"method", "implementation", "policy"}:
        assert owner.authoring.execution_readiness(context, method) == (
            False, ("sequence_authoring_method_mismatch",))
    owner.authoring.open_in_cv(context, method)
    assert len(owner.frozen) == 2
    if change == "single_frame":
        assert len(owner.handoffs[-1].input_snapshot.entries) == 1


def test_incomplete_or_stale_representative_is_never_reused(owner):
    method = _method(SequenceInputPattern.FRAME_PAIR)
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    active = resolve_sequence_active_input(context, default_sequence_input_policy(method.input_pattern))
    owner.authoring.open_in_cv(context, method, active)
    incomplete = owner.source.read_context(SequenceScope(0, 12, 0))
    with pytest.raises(RuntimeError, match="неполон"):
        owner.authoring.open_in_cv(incomplete, method)
    with pytest.raises(RuntimeError, match="Representative input"):
        owner.authoring.open_in_cv(incomplete, method, active)
    assert len(owner.frozen) == 1


def test_late_state_between_anchor_refresh_and_activation_keeps_same_acquisition(owner):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    owner.authoring.open_in_cv(context, _method())
    stale = _state(owner.handoffs[-1])
    fresh = owner.source.read_context(SequenceScope(0, 12, 9))
    with pytest.raises(RuntimeError, match="Stale"):
        owner.authoring.accept_authoring_state(stale)
    owner.authoring.open_in_cv(fresh, _method())
    assert len(owner.frozen) == 1
    assert owner.handoffs[-1].input_snapshot is owner.handoffs[0].input_snapshot


def test_activation_failure_rolls_back_only_a_still_current_binding(owner):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    owner.authoring.open_in_cv(context, _method())
    previous = _state(owner.handoffs[-1])
    owner.authoring.accept_authoring_state(previous)

    def fail(handoff):
        owner.authoring.accept_authoring_state(_state(handoff))
        raise RuntimeError("host activation failed")

    owner.authoring._activate_cv_panel = fail
    with pytest.raises(RuntimeError, match="host activation failed"):
        owner.authoring.open_in_cv(context, _method())
    assert owner.authoring.current_authoring_state is previous
    assert owner.published == [previous]  # No failed transaction reaches the view model.
    assert owner.authoring.execution_readiness(context, _method())[0]
    owner.metadata["source_generation"] += 1
    fresh = owner.source.read_context(context.scope)
    with pytest.raises(RuntimeError, match="host activation failed"):
        owner.authoring.open_in_cv(fresh, _method())
    assert owner.authoring.current_authoring_state is None
    owner.authoring._activate_cv_panel = owner.handoffs.append
    owner.authoring.open_in_cv(fresh, _method())
    assert len(owner.frozen) == 3  # Failed new-source acquisition was released.


def test_reentrant_activation_does_not_roll_back_a_newer_binding(owner):
    context = owner.source.read_context(SequenceScope(0, 12, 4))

    def activate(handoff):
        if handoff.request.request_revision == 1:
            owner.authoring.open_in_cv(context, _method())
            raise RuntimeError("outer activation failed")
        owner.handoffs.append(handoff)
        owner.authoring.accept_authoring_state(_state(handoff))

    owner.authoring._activate_cv_panel = activate
    with pytest.raises(RuntimeError, match="outer activation failed"):
        owner.authoring.open_in_cv(context, _method())
    assert owner.authoring.current_authoring_state.request_revision == 2
    assert owner.published == [owner.authoring.current_authoring_state]
    assert owner.authoring.execution_readiness(context, _method())[0]


@pytest.mark.parametrize("during", ["metadata", "freeze", "activation"])
def test_metadata_races_never_install_a_binding(owner, during):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    if during == "metadata":
        def unstable():
            owner.metadata["source_generation"] += 1
            return owner.metadata
        owner.source._timeline_state = unstable
    elif during == "freeze":
        original = owner.source._freeze_range
        def changed(start, end):
            result = original(start, end)
            owner.metadata["source_generation"] += 1
            return result
        owner.source._freeze_range = changed
    else:
        owner.authoring._activate_cv_panel = lambda _handoff: owner.metadata.update(source_generation=8)
    with pytest.raises(RuntimeError, match="stale|unstable"):
        owner.authoring.open_in_cv(context, _method())
    assert owner.authoring.current_authoring_state is None
    assert owner.authoring.execution_readiness(context, _method())[0] is False


def test_replacement_during_freeze_also_releases_previous_binding(owner):
    context = owner.source.read_context(SequenceScope(0, 12, 4))
    owner.authoring.open_in_cv(context, _method())
    owner.authoring.accept_authoring_state(_state(owner.handoffs[-1]))
    original = owner.source._freeze_range

    def changed(start, end):
        result = original(start, end)
        owner.metadata["source_generation"] += 1
        return result

    owner.source._freeze_range = changed
    fresh = owner.source.read_context(SequenceScope(0, 9, 4))
    with pytest.raises(RuntimeError, match="stale"):
        owner.authoring.open_in_cv(fresh, _method())
    assert owner.authoring.current_authoring_state is None


def test_real_capture_controller_preserves_input_between_anchor_changes_and_ab(qtbot, tmp_path):
    paths = []
    for index in range(13):
        path = tmp_path / f"frame_{index:02}.png"
        pixels = np.full((48, 64, 3), 255 if 4 <= index < 9 else 0, dtype=np.uint8)
        assert cv2.imwrite(str(path), pixels)
        paths.append(path)
    manager = FrameManager()
    controller = None
    try:
        specs = []
        for path in paths:
            fingerprint = fingerprint_file(path)
            specs.append(MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FILE, path=str(path), frame_count=1,
                fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
                fingerprint_size_bytes=fingerprint.size_bytes,
                fingerprint_verification_level=fingerprint.verification_level.value))
        assert manager.set_external_media_sources(specs, 16, False, .8)
        capture = CaptureTemporalSourceService(manager)
        binding = TemporalProjectBinding(str(tmp_path / "project.json"), 0)
        source = CaptureSequenceContextAdapter(project_ref=lambda: binding.project_ref,
            project_revision=lambda: binding.project_generation, timeline_state=capture.revision_snapshot,
            frame_count=manager.get_frame_count, current_frame=manager.get_current_frame_number,
            freeze_range=capture.freeze_range)
        registry = build_default_temporal_provider_registry()
        method = project_temporal_providers(tuple(row for row in registry.descriptors()
            if row.provider_id == "screph.native.scene_difference.v1"))[0]
        handoffs = []
        authoring = SequenceCVAuthoringAdapter(source, handoffs.append)
        store = TemporalRunStoreService(tmp_path / "runs")
        controller = VideoCvWorkspaceController(capture, TemporalRunService(store), registry,
            project_context_provider=lambda: binding)
        outcomes, failures = [], []
        controller.run_finished.connect(outcomes.append)
        controller.run_failed.connect(failures.append)
        execution = SequenceExecutionAdapter(controller.start_sequence_request)
        rows = []
        for anchor, gap in ((0, 8), (4, 8), (9, 3)):
            context = source.read_context(SequenceScope(0, 12, anchor))
            authoring.open_in_cv(context, method)
            handoff = handoffs[-1]
            authoring.accept_authoring_state(_state(handoff, gap=gap))
            request = authoring.prepare_execution_request(execution, context=context, method=method)
            run_id = execution.submit(request)
            qtbot.waitUntil(lambda: not controller.is_running, timeout=15000)
            assert failures == []
            outcome = outcomes[-1]
            assert outcome.run_id == run_id and outcome.status.value == "completed"
            assert outcome.visited_count == outcome.requested_count == 13
            record = store.query_service().get_run(run_id)
            input_payload = store.query_service().get_run_input_snapshot(run_id)
            assert input_payload["source_catalog"]["assets"]
            observations = store.query_service().query_run_observations(run_id)
            assert len(observations) == 13
            boundaries = [obs.sequence_number for obs in observations if obs.payload["boundary"]]
            assert boundaries == ([4, 9] if gap == 3 else [4])
            rows.append(dict(anchor=anchor, minimum_gap=gap, run_id=run_id,
                snapshot_id=record.input_snapshot_id, input_hash=record.input_snapshot_hash,
                config_hash=record.config_hash, frames=outcome.visited_count, boundaries=boundaries))
        assert len({row["snapshot_id"] for row in rows}) == 1
        assert len({row["input_hash"] for row in rows}) == 1
        assert rows[0]["config_hash"] != rows[-1]["config_hash"]
        assert all(row.input_snapshot is handoffs[0].input_snapshot for row in handoffs)
        (tmp_path / "capture-controller-ab.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        previous_metadata = capture.revision_snapshot()
        previous_state = authoring.current_authoring_state
        assert manager.set_external_media_sources(specs, 16, False, .8)
        manager.restore_timeline_identity(
            previous_metadata["timeline_id"], previous_metadata["timeline_revision"])
        fresh = source.read_context(context.scope)
        assert fresh.timeline_id == context.timeline_id
        assert fresh.timeline_revision == context.timeline_revision
        assert fresh.digest != context.digest
        with pytest.raises(RuntimeError, match="sequence_source_context_stale"):
            controller.start_sequence_request(request)
        with pytest.raises(RuntimeError, match="Stale"):
            authoring.accept_authoring_state(previous_state)
        authoring.open_in_cv(fresh, method)
        assert handoffs[-1].input_snapshot.snapshot_id != handoffs[0].input_snapshot.snapshot_id
        assert handoffs[-1].input_snapshot.entries == handoffs[0].input_snapshot.entries
        (tmp_path / "capture-source-replacement.json").write_text(json.dumps({
            "previous": previous_metadata, "current": capture.revision_snapshot(),
            "old_snapshot_id": handoffs[0].input_snapshot.snapshot_id,
            "new_snapshot_id": handoffs[-1].input_snapshot.snapshot_id,
            "old_request_rejected": True, "old_authoring_state_rejected": True,
        }, indent=2), encoding="utf-8")
    finally:
        if controller is not None:
            controller.shutdown()
            qtbot.waitUntil(lambda: not controller.is_running, timeout=15000)
        manager.clear_external_source()
