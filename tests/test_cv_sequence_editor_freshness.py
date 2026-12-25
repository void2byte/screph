"""Real editor freshness is independent of immutable A/B experiment validity."""

from dataclasses import replace
import json
from threading import Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FILE
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.source_fingerprint import fingerprint_file
from screen_selector.cv.panel import video_workspace as video_module
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
from screen_selector.cv.sequences.adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
from screen_selector.cv.sequences.adapters.execution import SequenceExecutionAdapter
from screen_selector.cv.sequences.adapters.experiment import SequenceExperimentAdapter
from screen_selector.cv.sequences.adapters.experiment_read import read_saved_experiment
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.contracts import (
    SequencePresentationStatus, SequenceScope, SequenceSelection, SequenceTimelineSampleRef,
)
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.cv.temporal.project_query import ProjectBoundTemporalRunQueryService, TemporalProjectScopeError
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.sequence_experiment_artifacts import SelectorSequenceExperimentPersistenceAdapter
from screen_selector.shared.selection_context import SelectionContextToken
from tests.test_canvas_object_display_mode import canvas as canvas_fixture, _source


@pytest.fixture
def editor(qtbot, tmp_path):
    specs = []
    for index in range(13):
        path = tmp_path / f"frame_{index:02}.png"
        assert cv2.imwrite(str(path), np.full((48, 64, 3), 255 if 4 <= index < 9 else 0, np.uint8))
        fingerprint = fingerprint_file(path)
        specs.append(MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FILE, path=str(path), frame_count=1,
            fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
            fingerprint_size_bytes=fingerprint.size_bytes,
            fingerprint_verification_level=fingerprint.verification_level.value))
    state = SimpleNamespace(binding=TemporalProjectBinding(str(tmp_path / "project.json"), 0), releases=[])
    manager = state.manager = FrameManager()
    assert manager.set_external_media_sources(specs, 16, False, .8)
    capture = state.capture = CaptureTemporalSourceService(manager)
    registry = build_default_temporal_provider_registry()
    store = state.store = TemporalRunStoreService(tmp_path / "runs")
    raw = state.raw = store.query_service()
    scoped = ProjectBoundTemporalRunQueryService(raw, lambda: state.binding)
    capture_widget = SimpleNamespace(get_frame_count=manager.get_frame_count,
        get_current_frame_number=manager.get_current_frame_number, go_to_frame=manager.set_current_frame,
        get_project_timeline_state=lambda: {**capture.revision_snapshot(),
            "frame_count": manager.get_frame_count(), "current_frame": manager.get_current_frame_number()})
    panel = state.panel = SimpleNamespace(
        current_selection_context_token=lambda: SelectionContextToken(source_ref="fixture", frame_ref="frame:0"),
        pipeline_editor=SimpleNamespace(),
        _capture_model=SimpleNamespace(frame_manager=manager, get_current_frame_number=manager.get_current_frame_number),
        mw=SimpleNamespace(capture_temporal_source_service=capture, temporal_run_service=TemporalRunService(store),
            temporal_run_store_service=store, temporal_project_run_query_service=scoped,
            temporal_provider_registry=registry, temporal_project_context_provider=lambda: state.binding,
            screen_capture_widget=capture_widget))
    video = state.video = panel.video_cv_workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(video)
    source = state.source = CaptureSequenceContextAdapter(project_ref=lambda: state.binding.project_ref,
        project_revision=lambda: state.binding.project_generation, timeline_state=capture.revision_snapshot,
        frame_count=manager.get_frame_count, current_frame=manager.get_current_frame_number, freeze_range=capture.freeze_range)
    authoring = state.authoring = SequenceCVAuthoringAdapter(source, video.accept_sequence_authoring_handoff, authoring_host=video)
    video.sequence_authoring_state_changed.connect(authoring.accept_authoring_state)
    execution = SequenceExecutionAdapter(video.controller.start_sequence_request)
    state.bridge = SequenceResultQueryAdapter(scoped, require_output_schema_presentation=True)
    state.experiment = SequenceExperimentAdapter(state.bridge)
    state.registry, state.specs = registry, specs
    from screen_selector.cv.sequences.profile_projection import project_temporal_providers
    method = project_temporal_providers(tuple(row for row in registry.descriptors()
        if row.provider_id == "screph.native.scene_difference.v1"))[0]
    outcomes, failures = [], []
    video.controller.run_finished.connect(outcomes.append)
    video.controller.run_failed.connect(failures.append)

    def submit(gap=None):
        if authoring.current_authoring_state is None:
            state.context = source.read_context(SequenceScope(0, 12, 9))
            authoring.open_in_cv(state.context, method)
        if gap is not None:
            video.configure_sequence(patch={"threshold": .35, "minimum_gap": gap})
        request = authoring.prepare_execution_request(execution, context=state.context, method=method)
        return execution.submit(request)

    def finish(run_id):
        qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
        assert failures == []
        assert outcomes[-1].run_id == run_id and outcomes[-1].status.value == "completed"
        assert outcomes[-1].visited_count == outcomes[-1].requested_count == 13
        return run_id

    state.submit, state.finish = submit, finish
    state.run = lambda gap=None: finish(submit(gap))
    try:
        yield state
    finally:
        for event in state.releases:
            event.set()
        video.shutdown()
        qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
        manager.clear_external_source()


def _ab(state):
    a = state.run(8)
    assert state.video._editor_result_is_current(a)
    baseline = state.experiment.pin_baseline(state.context, a)
    b = state.run(3)
    assert state.video._editor_result_is_current(b)
    assert not state.raw.get_run(a).stale and not state.raw.get_run(b).stale
    assert state.raw.get_run(a).input_snapshot_hash == state.raw.get_run(b).input_snapshot_hash
    assert state.raw.get_run(a).input_snapshot_id == state.raw.get_run(b).input_snapshot_id
    selection = SequenceSelection(state.context.digest, 1, b, 9, output_kind="scene_boundary",
        input_ref=SequenceTimelineSampleRef(state.context.digest, state.context.timeline_id, state.context.timeline_revision, 9))
    presentation = state.bridge.query_context_presentation(state.context, b, selection=selection)
    comparison = state.experiment.compare_runs(state.context, baseline, b)
    sample = state.experiment.compare_selected_input(state.context, baseline, comparison, selection, presentation)
    assert comparison.status is sample.status is SequencePresentationStatus.READY
    manifest = state.experiment.build_manifest(state.context, baseline, comparison, selection, sample)
    state.baseline, state.comparison, state.selection, state.sample, state.manifest = baseline, comparison, selection, sample, manifest
    return a, b


def test_edit_blocks_direct_actions_and_restore_requires_new_prepare(editor, monkeypatch):
    state, video = editor, editor.video
    run_id = state.run(8)
    calls = []
    def prepare(**kwargs):
        plan = SimpleNamespace(run_id=kwargs["run_id"], preview={"observation_count": 13, "lost_count": 0})
        calls.append(("prepare", plan))
        return plan
    monkeypatch.setattr(video_module, "prepare_temporal_track_apply", prepare)
    monkeypatch.setattr(video_module, "apply_temporal_track_plan",
        lambda plan, *_args, **_kwargs: calls.append(("apply", plan)) or SimpleNamespace(revision=1))
    monkeypatch.setattr(video, "_temporal_markup_service", lambda: object())
    monkeypatch.setattr(video, "_run_supports_track_apply", lambda _: True)
    monkeypatch.setattr(video, "_run_supports_stabilization", lambda _: True)
    video._sync_current_result_actions()
    assert video.prepare_track_btn.isEnabled() and video.stabilized_view_box.isEnabled()
    video._prepare_track_apply()
    old_plan = video._track_apply_plan
    assert old_plan is not None and video.apply_track_btn.isEnabled()
    video.configure_sequence(patch={"minimum_gap": 3})
    assert video._track_apply_plan is None
    assert not video.prepare_track_btn.isEnabled() and not video.apply_track_btn.isEnabled()
    assert not video.stabilized_view_box.isEnabled() and not video.open_stabilization_evidence_btn.isEnabled()
    video._prepare_track_apply()
    video._track_apply_plan = old_plan  # A retained external reference cannot bypass the entry guard.
    video._apply_track()
    assert video._open_stabilization_evidence(pair=True) == ()
    assert [kind for kind, _ in calls] == ["prepare"]
    assert not state.raw.get_run(run_id).stale
    generation = video._editor_generation
    assert video._restore_active_run_params()
    assert video._editor_generation > generation and video._editor_result_is_current(run_id)
    assert video._track_apply_plan is None and not video.apply_track_btn.isEnabled()
    assert video.prepare_track_btn.isEnabled()
    video._track_apply_plan = old_plan
    video._apply_track()
    assert [kind for kind, _ in calls] == ["prepare"]
    video._prepare_track_apply()
    assert video._track_apply_plan is not old_plan
    video._apply_track()
    assert [kind for kind, _ in calls] == ["prepare", "prepare", "apply"]


def test_edit_clears_pinned_preview_and_does_not_query_old_overlay(editor):
    state, video = editor, editor.video
    run_id = state.run(8)
    queries, publications = [], []
    state.panel.mw.canvas_view = SimpleNamespace(set_temporal_cv_overlay=publications.append,
        clear_temporal_cv_overlay=lambda: publications.append({}))
    payload = {"run_id": run_id, "regions": [{"kind": "motion", "x": 0, "y": 0, "width": 4, "height": 4}]}
    video.overlay_service = SimpleNamespace(motion_overlay=lambda *_args, **_kwargs: queries.append(run_id) or dict(payload))
    video.refresh_overlay(9)
    video.pin_node_preview_btn.setChecked(True)
    assert video.node_preview_label.text() and publications[-1]["regions"]
    before = len(queries)
    video.configure_sequence(patch={"minimum_gap": 3})
    video.refresh_overlay(9)
    video._update_inspector_preview(payload, 9)
    video._pin_node_preview_changed(True)
    assert len(queries) == before
    assert publications[-1] == {} and not video.node_preview_label.text()
    assert not video.pin_node_preview_btn.isEnabled()


@pytest.mark.parametrize("restore_back", [False, True])
def test_late_completion_after_edit_or_restore_does_not_rebind(editor, qtbot, monkeypatch, restore_back):
    state, video = editor, editor.video
    first = state.run(8)
    entered, release = Event(), Event()
    state.releases.append(release)
    original = state.capture.freeze_replay_sources
    def held(*args, **kwargs):
        entered.set()
        if not release.wait(10):
            raise RuntimeError("test release was not delivered")
        return original(*args, **kwargs)
    monkeypatch.setattr(state.capture, "freeze_replay_sources", held)
    late = state.submit()
    qtbot.waitUntil(entered.is_set, timeout=5000)
    revision = video._parameter_revision
    video.configure_sequence(patch={"minimum_gap": 3})
    if restore_back:
        video.run_history_box.setCurrentIndex(video.run_history_box.findData(first))
        assert video._restore_active_run_params()
        assert video._parameter_revision == revision
        assert video.effective_params()["minimum_gap"] == 8
    release.set()
    state.finish(late)
    assert state.raw.get_run(late).status.value == "completed" and not state.raw.get_run(late).stale
    assert not video._editor_result_is_current(late)
    assert not video.prepare_track_btn.isEnabled() and not video.pin_node_preview_btn.isEnabled()
    assert video._track_apply_plan is None


@pytest.mark.parametrize("change", ["project", "timeline", "source_generation", "partial_restore", "context_during_restore"])
def test_restore_cannot_rebind_wrong_context_or_partial_configuration(editor, monkeypatch, change):
    state, video = editor, editor.video
    run_id = state.run(8)
    if change == "project":
        state.binding = replace(state.binding, project_generation=1)
    elif change == "timeline":
        metadata = state.capture.revision_snapshot()
        state.manager.restore_timeline_identity(metadata["timeline_id"], metadata["timeline_revision"] + 1)
    elif change == "source_generation":
        metadata = state.capture.revision_snapshot()
        assert state.manager.set_external_media_sources(state.specs, 16, False, .8)
        state.manager.restore_timeline_identity(metadata["timeline_id"], metadata["timeline_revision"])
        assert state.capture.revision_snapshot()["source_generation"] != metadata["source_generation"]
    elif change == "partial_restore":
        query = state.panel.temporal_run_query_service
        config = query.get_run_config(run_id)
        monkeypatch.setattr(query, "get_run_config", lambda _: {**config, "params": {**config["params"], "minimum_gap": 10**9}})
    else:
        widget = video._param_widgets["minimum_gap"]
        original = widget.set_value
        def replace_context(value):
            original(value)
            state.binding = replace(state.binding, project_generation=1)
        monkeypatch.setattr(widget, "set_value", replace_context)
    assert video._restore_active_run_params() is False
    assert not video._editor_result_is_current(run_id)
    assert not video.prepare_track_btn.isEnabled() and not video.pin_node_preview_btn.isEnabled()
    assert video._track_apply_plan is None and not state.raw.get_run(run_id).stale
    if change == "partial_restore":
        authored = state.authoring.current_authoring_state
        assert authored.parameter_revision == video._parameter_revision
        assert dict(authored.recipe["parameters"]) == video.effective_params()


@pytest.mark.parametrize("status", ["running", "partial", "failed", "cancelled"])
def test_noncompleted_run_cannot_enable_current_actions(editor, monkeypatch, status):
    run_id = editor.run(8)
    query = editor.panel.temporal_run_query_service
    record = query.get_run(run_id)
    monkeypatch.setattr(query, "get_run", lambda _: replace(record, status=type(record.status)(status)))
    editor.video._sync_current_result_actions()
    assert not editor.video._editor_result_is_current(run_id)
    assert not editor.video.prepare_track_btn.isEnabled() and not editor.video.pin_node_preview_btn.isEnabled()


@pytest.fixture
def saved_editor_experiment(editor, qtbot, monkeypatch, tmp_path):
    original = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / "first")
    canvas = original.controller
    canvas.canvas_layer_controller = CanvasLayerController(canvas_view=canvas.view, canvas_controller=canvas, parent=original.window)
    canvas.set_image_source(_source())
    canvas.graph_manager.add_element(ScreenElement(1, 1, 4, 4, id="1", properties={
        "geometry_source_revision": canvas.geometry_source_revision_token(), "geometry_source_size_px": {"w": 160, "h": 100}}))
    project_path = tmp_path / "saved.json"
    assert canvas.save_project(str(project_path))
    editor.binding = TemporalProjectBinding(str(project_path), canvas._project_generation)
    a, b = _ab(editor)
    persistence = SelectorSequenceExperimentPersistenceAdapter(canvas.data_manager,
        current_project_ref=lambda: canvas.current_project_file_path)
    model = SequenceWorkspaceViewModel(editor.registry.descriptors, editor.bridge,
        experiment_adapter=editor.experiment, experiment_persistence=persistence)
    model.refresh(editor.context)
    model.select_provider("screph.native.scene_difference.v1")
    model.set_baseline_run(a)
    model.select_run(b)
    model.select_timeline_frame(9)
    assert model.experiment_save_eligible
    saved = model.save_current_comparison_as_experiment()
    assert saved.experiment_library.status is SequencePresentationStatus.READY
    editor.manifest = saved.experiment_library.experiments[0]
    editor.save_model = model
    assert canvas.save_project(str(project_path))
    editor.video.configure_sequence(patch={"minimum_gap": 5})
    assert not editor.raw.get_run(a).stale and not editor.raw.get_run(b).stale
    original.window.close()
    reopened = canvas_fixture.__wrapped__(qtbot, monkeypatch, tmp_path / "second")
    current = reopened.controller
    current.canvas_layer_controller = CanvasLayerController(canvas_view=current.view, canvas_controller=current, parent=reopened.window)
    assert current.load_project(str(project_path))
    assert current._project_generation != editor.context.project_revision
    fresh_store = TemporalRunStoreService(editor.raw.root)
    scoped = ProjectBoundTemporalRunQueryService(fresh_store.query_service(),
        lambda: TemporalProjectBinding(current.current_project_file_path, current._project_generation))
    bridge = SequenceResultQueryAdapter(scoped, require_output_schema_presentation=True)
    persistence = SelectorSequenceExperimentPersistenceAdapter(current.data_manager,
        current_project_ref=lambda: current.current_project_file_path)
    context = replace(editor.context, project_revision=current._project_generation,
        timeline_id="fresh-timeline", timeline_revision=17, source_frame_count=1, scope=SequenceScope(0, 0, 0))
    return SimpleNamespace(editor=editor, current=current, context=context, bridge=bridge, scoped=scoped,
        persistence=persistence, a=a, b=b, project_path=project_path)


def test_real_editor_ab_save_fresh_reopen_preserves_params_8_and_3(saved_editor_experiment, tmp_path):
    state = saved_editor_experiment
    scope = state.persistence.issue_experiment_read(state.context, state.editor.manifest.experiment_id)
    with pytest.raises(TemporalProjectScopeError):
        state.scoped.get_run(state.a)
    result = read_saved_experiment(scope, state.bridge)
    assert result.status is SequencePresentationStatus.READY
    assert result.navigation_available is False
    params = {row.name: (row.baseline_value, row.candidate_value) for row in result.parameters}
    assert params["minimum_gap"] == (8, 3) and params["threshold"] == (.35, .35)
    boundary = next(row for row in result.sample_comparison.values if row.column.path == "boundary")
    assert boundary.baseline_value is False and boundary.candidate_value is True
    with pytest.raises(TemporalProjectScopeError):
        state.scoped.get_run(state.a)
    readonly = state.scoped.immutable_experiment_reader(scope.authority)
    assert not hasattr(readonly, "build_runtime_evidence_ref")
    with pytest.raises(LookupError):
        readonly.get_run("outside-manifest")
    (tmp_path / "editor-ab-fresh-reopen.json").write_text(json.dumps({
        "baseline": state.a, "candidate": state.b, "params": params,
        "input_hash": state.editor.raw.get_run(state.a).input_snapshot_hash,
        "origin_generation": state.editor.context.project_revision,
        "reopened_generation": state.context.project_revision, "status": result.status.value,
        "boundary_at_9": [boundary.baseline_value, boundary.candidate_value],
    }, indent=2), encoding="utf-8")


@pytest.mark.parametrize("which,reason", [("a", "source_changed"), ("b", "source_changed"),
    ("a", "parameters_changed"), ("b", "parameters_changed")])
def test_hard_stale_still_rejects_pin_compare_save_and_fresh_read(saved_editor_experiment, which, reason):
    state, editor_state = saved_editor_experiment, saved_editor_experiment.editor
    stale_id = getattr(state, which)
    editor_state.store.mark_stale(stale_id, reason)
    with pytest.raises(ValueError, match="stale"):
        editor_state.experiment.pin_baseline(editor_state.context, stale_id)
    comparison = editor_state.experiment.compare_runs(editor_state.context, editor_state.baseline, state.b)
    assert comparison.issue_codes == ("sequence_compare_stale_run",)
    with pytest.raises(ValueError):
        editor_state.save_model.save_current_comparison_as_experiment()
    scope = state.persistence.issue_experiment_read(state.context, editor_state.manifest.experiment_id)
    with pytest.raises(ValueError, match="immutable completed run"):
        read_saved_experiment(scope, state.bridge)
    assert editor_state.raw.get_run(stale_id).stale_reason == reason


@pytest.mark.parametrize("document,key", [("config_snapshot.json", "execution_recipe_hash"),
    ("run_record.json", "config_hash")])
def test_changed_recipe_or_config_identity_still_blocks_save_and_read(saved_editor_experiment, document, key):
    state = saved_editor_experiment
    path = state.editor.raw.root / "runs" / state.b / document
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload[key] = "0" * 64
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        state.editor.save_model.save_current_comparison_as_experiment()
    scope = state.persistence.issue_experiment_read(state.context, state.editor.manifest.experiment_id)
    with pytest.raises(ValueError):
        read_saved_experiment(scope, state.bridge)
