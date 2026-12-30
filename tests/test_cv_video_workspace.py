from __future__ import annotations

from ui_common.combobox import combo_item_enabled
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
import pytest
from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import isValid
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection

from screen_selector.cv.panel.video_workspace import (
    TEMPORAL_GRAPH_PROVIDER_ID,
    VIDEO_CV_ACTION_BUTTON_MAX_WIDTH,
    VideoCvWorkspaceController,
    VideoCvWorkspace,
)
from screen_selector.cv.widgets import CollapsibleGroup
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphEdgeSpec, GraphSpec, serialize_graph_spec,
)
from screen_selector.capture.application.temporal_reader import TemporalInputEntry, TemporalInputSnapshot
from screen_selector.capture.application.frozen_source_catalog import ReplaySourceUnsupported
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
    build_temporal_provider_registry,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.selector.application.temporal_markup_service import TemporalMarkupSnapshot
from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
from screen_selector.cv.providers import TemporalProviderParam
from screen_selector.cv.temporal import TemporalProjectBinding, TemporalRunSpec
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    PreparedSequenceCVAuthoring,
)
from screen_selector.cv.sequences.contracts import (
    SequenceAuthoringRequest,
    SequenceExecutionRequest,
    SequenceExecutionTarget,
    SequenceInputPattern,
    SequenceScope,
)
from screen_selector.shared.selection_context import SelectionContextToken


class _Capture:
    def get_frame_count(self):
        return 12


class _Settings:
    def __init__(self, mode=AppMode.GENERAL.value):
        self.mode = mode

    def get_setting(self, key, default=None, expected_type=None):
        value = self.mode if key == CV_APP_MODE_KEY else default
        return expected_type(value) if expected_type is not None else value


def _panel(**values):
    main_window = values.get("mw")
    registry = getattr(main_window, "temporal_provider_registry", None)
    if registry is not None:
        for descriptor in tuple(registry.descriptors()):
            if not hasattr(descriptor, "capability"):
                source = next(
                    item
                    for item in build_default_temporal_provider_registry().descriptors()
                    if bool(item.requires_seed_bbox)
                    == bool(
                        getattr(descriptor, "requires_seed_bbox", False)
                    )
                )
                descriptor.capability = replace(
                    source.capability,
                    method_id=str(
                        getattr(descriptor, "method_id", "")
                        or source.method_id
                    ),
                )
            if not hasattr(descriptor, "available"):
                descriptor.available = True
    return SimpleNamespace(
        current_selection_context_token=lambda: SelectionContextToken(
            source_ref="video:test",
            frame_ref="frame:0",
        ),
        **values,
    )


def test_video_workspace_shows_shared_provider_and_capture_scope(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        params=(
            TemporalProviderParam("history", "История", "int", 120, 1, 500, 1),
            TemporalProviderParam("shadows", "Тени", "bool", False),
        ),
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    mw = SimpleNamespace(
        capture_temporal_source_service=object(),
        temporal_run_service=object(),
        temporal_provider_registry=registry,
        screen_capture_widget=_Capture(),
    )
    panel = _panel(mw=mw)

    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)

    assert isinstance(workspace.group, CollapsibleGroup)
    assert workspace.group.isExpanded()
    workspace.group.setExpanded(False)
    assert workspace.group._content.isHidden()
    workspace.group.setExpanded(True)
    assert not workspace.group._content.isHidden()
    assert workspace.provider_box.currentData() == "motion.provider"
    assert workspace.start_spin.maximum() == 11
    assert workspace.end_spin.value() == 11
    assert workspace.analyze_btn.isEnabled()
    assert workspace.effective_params() == {"history": 120, "shadows": False}
    assert [
        workspace.inspector_tabs.tabText(index)
        for index in range(workspace.inspector_tabs.count())
    ] == ["Инспектор", "Предпросмотр узла", "Диагностика", "Сравнение"]
    assert workspace.workspace_splitter.orientation() == Qt.Orientation.Horizontal
    assert workspace.workspace_splitter.count() == 3
    assert workspace.workspace_splitter.widget(0) is workspace.parameters_column_widget
    assert workspace.workspace_splitter.widget(1) is workspace.inspector_tabs
    assert workspace.workspace_splitter.widget(2) is workspace.operations_column_widget
    assert workspace.minimumSizeHint().height() < 650


def test_video_workspace_wires_project_binding_provider_to_controller(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        method_id="detect_motion",
        params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    binding = TemporalProjectBinding("project-a.screph", 4)
    provider = lambda: binding
    project_query = object()
    panel = _panel(
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            temporal_project_context_provider=provider,
            temporal_project_run_query_service=project_query,
            screen_capture_widget=_Capture(),
        )
    )

    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)

    assert workspace.controller.project_context_provider is provider
    assert workspace.controller.project_context_provider() == binding
    assert panel.temporal_run_query_service is project_query


def test_video_run_selection_is_bound_to_current_timeline_and_sources():
    snapshots = {
        "current": {
            "timeline_id": "timeline-a",
            "timeline_revision": 7,
            "entries": [
                {
                    "source_frame_ref": {
                        "asset_id": "asset-a",
                        "asset_revision_id": "revision-a",
                    },
                },
            ],
        },
        "foreign-timeline": {
            "timeline_id": "timeline-b",
            "timeline_revision": 1,
            "entries": [
                {
                    "source_frame_ref": {
                        "asset_id": "asset-a",
                        "asset_revision_id": "revision-a",
                    },
                },
            ],
        },
        "stale-source": {
            "timeline_id": "timeline-a",
            "timeline_revision": 7,
            "entries": [
                {
                    "source_frame_ref": {
                        "asset_id": "asset-a",
                        "asset_revision_id": "old-revision",
                    },
                },
            ],
        },
    }
    owner = SimpleNamespace(
        _panel=SimpleNamespace(
            temporal_run_query_service=SimpleNamespace(
                get_run_input_snapshot=lambda run_id: snapshots[run_id],
            ),
        ),
        _current_temporal_timeline_identity=lambda: ("timeline-a", 7),
        _current_temporal_asset_revisions=lambda _run_id: {
            "asset-a": "revision-a",
        },
    )

    matches = VideoCvWorkspace._temporal_run_matches_current_context
    assert matches(owner, "current") is True
    assert matches(owner, "foreign-timeline") is False
    assert matches(owner, "stale-source") is False


def test_project_switch_cancels_active_run_and_rejects_stale_completion(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        method_id="detect_motion",
        params=(),
        requires_seed_bbox=False,
    )
    old_binding = TemporalProjectBinding("project-a.screph", 4)
    current_binding = [old_binding]
    panel = _panel(
        active_temporal_run_id="",
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(
                descriptors=lambda: (descriptor,)
            ),
            temporal_project_context_provider=lambda: current_binding[0],
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    cancelled = []
    actual_jobs = workspace.controller._jobs
    workspace.controller._jobs = SimpleNamespace(is_running=True)
    workspace.controller._token = SimpleNamespace(
        cancel=lambda: cancelled.append(True)
    )
    workspace.controller._active_project_binding = old_binding
    workspace.controller._active_owner_id = "sequence_workspace"
    workspace._sequence_authoring_handoff = object()
    workspace._sequence_authoring_state = object()
    current_binding[0] = TemporalProjectBinding("project-b.screph", 1)

    workspace.handle_selection_context_changed(
        refresh=True,
        reason="project_changed",
    )
    workspace._on_finished(SimpleNamespace(run_id="stale-run"))

    assert cancelled == [True]
    assert workspace._sequence_authoring_handoff is None
    assert workspace._sequence_authoring_state is None
    assert workspace.analyze_btn.text() == "Анализировать диапазон"
    assert panel.active_temporal_run_id == ""
    assert "не опубликован" in workspace.status_label.text()
    workspace.controller._jobs = actual_jobs
    workspace.controller._token = None
    workspace.controller._active_project_binding = None
    workspace.controller._active_owner_id = ""


def test_timeline_change_cancels_sequence_owned_run_and_clears_handoff(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        method_id="detect_motion",
        params=(),
        requires_seed_bbox=False,
    )
    panel = _panel(
        active_temporal_run_id="",
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(
                descriptors=lambda: (descriptor,)
            ),
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    cancelled = []
    actual_jobs = workspace.controller._jobs
    workspace.controller._jobs = SimpleNamespace(is_running=True)
    workspace.controller._token = SimpleNamespace(
        cancel=lambda: cancelled.append(True)
    )
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    frozen = TemporalInputSnapshot(
        "snapshot-sequence",
        (TemporalInputEntry(0, ref),),
        "timeline-a",
        7,
    )
    current_snapshot = [frozen]
    workspace.controller.source_service = SimpleNamespace(
        revision_snapshot=lambda: {"timeline_id": current_snapshot[0].timeline_id,
            "timeline_revision": current_snapshot[0].timeline_revision, "source_generation": 0}
    )
    workspace.controller._active_timeline_identity = ("timeline-a", 7)
    workspace.controller._active_source_generation = 0
    workspace.controller._active_owner_id = "sequence_workspace"
    workspace._sequence_authoring_handoff = object()
    workspace._sequence_authoring_state = object()
    current_snapshot[0] = replace(frozen, timeline_revision=8)

    workspace.handle_selection_context_changed(
        refresh=False,
        reason="timeline_changed",
    )
    workspace._on_finished(SimpleNamespace(run_id="stale-timeline-run"))

    assert cancelled == [True]
    assert workspace._sequence_authoring_handoff is None
    assert workspace._sequence_authoring_state is None
    assert workspace.analyze_btn.text() == "Анализировать диапазон"
    assert panel.active_temporal_run_id == ""
    assert "не опубликован" in workspace.status_label.text()
    workspace.controller._jobs = actual_jobs
    workspace.controller._token = None
    workspace.controller._active_timeline_identity = None
    workspace.controller._active_source_generation = None
    workspace.controller._active_owner_id = ""


def test_video_controller_shutdown_cancels_and_drains_shared_job(qtbot):
    controller = VideoCvWorkspaceController(
        SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "timeline-a", "timeline_revision": 1, "source_generation": 0}),
        object(),
        SimpleNamespace(),
    )
    worker_started = Event()
    poll = Event()
    finished = []
    failed = []

    def execute_request(_request):
        worker_started.set()
        while not controller._token.is_cancelled:
            poll.wait(0.01)
        return SimpleNamespace(run_id="cancelled-run")

    controller.execute_request = execute_request
    controller.run_finished.connect(finished.append)
    controller.run_failed.connect(failed.append)
    controller.start(
        start_frame=0,
        end_frame=0,
        provider_id="motion.provider",
        owner_id="sequence_workspace",
    )

    assert worker_started.wait(1.0)
    active_token = controller._token
    controller.shutdown()
    qtbot.waitUntil(lambda: not controller.is_running, timeout=2000)

    assert active_token.is_cancelled is True
    assert controller.active_owner_id == ""
    assert finished == []
    assert failed == []


def test_video_workspace_accepts_typed_sequence_handoff_and_reuses_snapshot(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    binding = TemporalProjectBinding("project-a.screph", 4)
    selected_frames = []

    class _SequenceCapture(_Capture):
        def go_to_frame(self, frame_index):
            selected_frames.append(frame_index)

        def get_project_timeline_state(self):
            return {
                "timeline_id": "timeline-a",
                "timeline_revision": 2,
            }

    panel = _panel(
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            temporal_project_context_provider=lambda: binding,
            screen_capture_widget=_SequenceCapture(),
        )
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace.pre_roll_spin.setValue(2)
    workspace.post_roll_spin.setValue(3)
    snapshot = TemporalInputSnapshot(
        "snapshot-a",
        tuple(
            TemporalInputEntry(
                sequence,
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=frame_index,
                ),
            )
            for sequence, frame_index in enumerate(range(2, 8))
        ),
        "timeline-a",
        2,
    )
    request = SequenceAuthoringRequest(
        request_revision=1,
        context_digest="digest",
        project_ref="project-a.screph",
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_snapshot_ref="snapshot-a",
        scope=SequenceScope(2, 7, 4),
        representative_frame=4,
        provider_id="motion.provider",
        method_id="detect_motion",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
    )
    handoff = PreparedSequenceCVAuthoring(request, snapshot)
    authored_states = []
    workspace.sequence_authoring_state_changed.connect(
        authored_states.append
    )

    workspace.accept_sequence_authoring_handoff(handoff)

    assert workspace.provider_box.currentData() == "motion.provider"
    assert workspace.scope_box.currentData() == "offline_range"
    assert workspace.start_spin.value() == 2
    assert workspace.end_spin.value() == 7
    assert workspace.pre_roll_spin.value() == 0
    assert workspace.post_roll_spin.value() == 0
    assert workspace.analyze_btn.text() == "Запустить обработку"
    assert "вернитесь во вкладку «Последовательности»" in (
        workspace.status_label.text()
    )
    assert selected_frames == [4]
    assert len(authored_states) == 1
    assert authored_states[0].ready is True
    assert authored_states[0].source_snapshot_ref == "snapshot-a"
    workspace.start_spin.setValue(1)
    workspace.end_spin.setValue(8)
    workspace._publish_sequence_authoring_state()
    assert authored_states[-1].ready is True
    assert "sequence_frozen_range_changed" not in authored_states[-1].issue_codes
    workspace.start_spin.setValue(2)
    workspace.end_spin.setValue(7)
    workspace.pre_roll_spin.setValue(1)
    assert authored_states[-1].ready is False
    assert "sequence_pre_post_roll_contract_unavailable" in (
        authored_states[-1].issue_codes
    )
    workspace.pre_roll_spin.setValue(0)
    assert authored_states[-1].ready is True
    states_before_direction_change = len(authored_states)
    first_recipe_digest = authored_states[-1].recipe_digest
    workspace.direction_box.setCurrentIndex(
        workspace.direction_box.findData("backward")
    )
    assert len(authored_states) == states_before_direction_change + 1
    assert authored_states[-1].recipe_digest != first_recipe_digest
    assert (
        workspace._sequence_input_snapshot_for_run(
            scope="offline_range",
            start_frame=2,
            end_frame=7,
        )
        is snapshot
    )
    assert all(field.isHidden() for field in workspace._advanced_fields)
    workspace.advanced_group.setChecked(True)
    assert all(not field.isHidden() for field in workspace._advanced_fields)
    workspace.advanced_group.setChecked(False)

    compact_host = QWidget()
    compact_host.setObjectName("sequenceSettingsTestHost")
    QVBoxLayout(compact_host)
    qtbot.addWidget(compact_host)
    mounted = workspace.mount_sequence_settings_editor(compact_host)
    assert mounted is workspace.parameters_column_widget
    assert mounted.parentWidget() is compact_host
    assert workspace.workspace_splitter.indexOf(mounted) == -1
    assert workspace.sequence_settings_direction() == "backward"
    assert ("Вперёд", "forward") in (
        workspace.sequence_settings_direction_options()
    )
    workspace.set_sequence_settings_direction("forward")
    assert workspace.direction_box.currentData() == "forward"
    workspace.set_sequence_settings_direction("backward")
    workspace.release_sequence_settings_editor(compact_host)
    assert workspace.workspace_splitter.indexOf(mounted) == 0

    action_buttons = (
        workspace.analysis_roi_btn,
        workspace.exclusion_btn,
        workspace.clear_exclusions_btn,
        workspace.analyze_btn,
        workspace.cancel_btn,
        workspace.restore_params_btn,
        workspace.previous_problem_btn,
        workspace.next_problem_btn,
        workspace.prepare_track_btn,
        workspace.apply_track_btn,
        workspace.remove_keyframe_btn,
        workspace.terminate_track_btn,
        workspace.merge_track_btn,
        workspace.export_json_btn,
        workspace.export_preview_btn,
        workspace.open_stabilization_evidence_btn,
    )
    assert all(
        button.maximumWidth() == VIDEO_CV_ACTION_BUTTON_MAX_WIDTH
        for button in action_buttons
    )
    submitted = []
    workspace.controller.start_sequence_request = (
        lambda execution_request: submitted.append(execution_request)
        or "run-a"
    )

    workspace._start()

    assert len(submitted) == 1
    assert isinstance(submitted[0], SequenceExecutionRequest)
    assert submitted[0].input_snapshot is snapshot
    assert submitted[0].project_ref == "project-a.screph"
    assert submitted[0].scope == SequenceScope(2, 7, 4)
    assert submitted[0].recipe_digest == authored_states[-1].recipe_digest
    assert submitted[0].capability_plan["ready"] is True
    assert submitted[0].direction == "backward"
    assert (
        workspace.cancel_btn.sizeHint().width()
        < VIDEO_CV_ACTION_BUTTON_MAX_WIDTH
    )
    assert workspace.stabilized_view_box.isEnabled() is False
    assert workspace.open_stabilization_evidence_btn.isEnabled() is False


def test_tracking_authoring_capability_updates_after_seed_roi(qtbot):
    descriptor = SimpleNamespace(
        display_name="Tracker",
        provider_id="tracker.provider",
        method_id="track_single_bbox",
        params=(),
        requires_seed_bbox=True,
        available=True,
    )
    binding = TemporalProjectBinding("project-a.screph", 1)

    class _SequenceCapture(_Capture):
        def get_project_timeline_state(self):
            return {
                "timeline_id": "timeline-a",
                "timeline_revision": 2,
            }

    panel = _panel(
        last_roi_rect=QRectF(10, 20, 30, 40),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(
                descriptors=lambda: (descriptor,)
            ),
            temporal_project_context_provider=lambda: binding,
            screen_capture_widget=_SequenceCapture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    refs = tuple(
        SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=index,
        )
        for index in range(2)
    )
    snapshot = TemporalInputSnapshot(
        "snapshot-tracker",
        tuple(
            TemporalInputEntry(index, ref)
            for index, ref in enumerate(refs)
        ),
        "timeline-a",
        2,
    )
    request = SequenceAuthoringRequest(
        request_revision=1,
        context_digest="digest",
        project_ref="project-a.screph",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_snapshot_ref="snapshot-tracker",
        scope=SequenceScope(0, 1, 0),
        representative_frame=0,
        provider_id="tracker.provider",
        method_id="track_single_bbox",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
    )
    states = []
    workspace.sequence_authoring_state_changed.connect(states.append)

    workspace.accept_sequence_authoring_handoff(
        PreparedSequenceCVAuthoring(request, snapshot)
    )

    assert states[-1].ready is False
    assert "temporal_provider_seed_required" in states[-1].issue_codes

    workspace._capture_seed_bbox()

    assert states[-1].ready is True
    assert states[-1].recipe["parameters"]["seed_bbox"] == [
        10.0,
        20.0,
        30.0,
        40.0,
    ]
    workspace.start_spin.setValue(3)
    workspace.end_spin.setValue(6)
    workspace._publish_sequence_authoring_state()
    assert states[-1].ready is True
    assert "sequence_frozen_range_changed" not in states[-1].issue_codes


def test_sequence_authoring_preflight_uses_provider_runtime_normalizer(qtbot):
    registry = build_temporal_provider_registry(AppMode.UAV)
    descriptor = next(
        item
        for item in registry.descriptors()
        if item.provider_id
        == "uav_calibrated_monocular_visual_odometry_opencv"
    )
    binding = TemporalProjectBinding("project-a.screph", 1)

    class _SequenceCapture(_Capture):
        def get_project_timeline_state(self):
            return {
                "timeline_id": "timeline-a",
                "timeline_revision": 2,
            }

        def go_to_frame(self, _frame_index):
            return None

    panel = _panel(
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            temporal_project_context_provider=lambda: binding,
            screen_capture_widget=_SequenceCapture(),
        )
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    snapshot = TemporalInputSnapshot(
        "snapshot-vo",
        tuple(
            TemporalInputEntry(
                sequence,
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=sequence,
                ),
            )
            for sequence in range(2)
        ),
        "timeline-a",
        2,
    )
    request = SequenceAuthoringRequest(
        request_revision=1,
        context_digest="digest",
        project_ref="project-a.screph",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_snapshot_ref="snapshot-vo",
        scope=SequenceScope(0, 1, 0),
        representative_frame=0,
        provider_id=descriptor.provider_id,
        method_id=descriptor.method_id,
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
    )
    states = []
    workspace.sequence_authoring_state_changed.connect(states.append)

    workspace.accept_sequence_authoring_handoff(
        PreparedSequenceCVAuthoring(request, snapshot)
    )

    assert states[-1].ready is False
    assert "sequence_provider_params_invalid" in states[-1].issue_codes
    assert "explicit calibration" in str(
        states[-1].capability_plan["parameter_validation_error"]
    )

    for name, value in {
        "calibration_width": 640,
        "calibration_height": 480,
        "fx": 500.0,
        "fy": 500.0,
        "cx": 320.0,
        "cy": 240.0,
    }.items():
        workspace._param_widgets[name].set_value(value)
    workspace._publish_sequence_authoring_state()

    assert states[-1].ready is True
    assert "sequence_provider_params_invalid" not in states[-1].issue_codes


def test_uav_stabilization_run_enables_monitor_switch_and_t7_launcher(qtbot):
    descriptor = next(
        item for item in build_temporal_provider_registry(AppMode.UAV).descriptors()
        if item.provider_id == "uav_sparse_stabilization_opencv"
    )
    record = SimpleNamespace(
        processor_id="uav_sparse_stabilization_opencv",
        stale=False,
        run_id="run-uav",
        status=SimpleNamespace(value="completed"),
    )
    query = SimpleNamespace(
        get_run=lambda _run_id: record,
        get_run_config=lambda _run_id: {},
        list_runs=lambda: (record,),
    )
    panel = _panel(
        active_temporal_run_id="",
        _capture_model=SimpleNamespace(get_current_frame_number=lambda: 0),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(descriptors=lambda: (descriptor,)),
            temporal_run_store_service=SimpleNamespace(query_service=lambda: query),
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace.refresh_overlay = lambda _frame: None
    workspace.refresh_scope = lambda: None
    workspace._editor_context_key = lambda: "uav-context"
    workspace._stored_run_context_is_current = lambda _run_id: True
    workspace._temporal_run_matches_current_context = lambda _run_id: True
    query.get_run_config = lambda _run_id: {
        **workspace._editor_controls_snapshot(),
        "processor_id": record.processor_id,
        "parameter_revision": workspace._parameter_revision,
    }
    calls = []
    workspace._open_stabilization_evidence = lambda *, pair: calls.append(pair) or ()
    outcome = SimpleNamespace(
        run_id="run-uav",
        status=SimpleNamespace(value="completed"),
        visited_count=2,
        requested_count=2,
        duration_ms=10.0,
        issues=(),
    )

    workspace._on_started(outcome.run_id)
    workspace._on_finished(outcome)

    assert workspace.stabilized_view_box.isEnabled() is True
    assert workspace.show_stabilization_crop_check.isEnabled() is True
    assert workspace.open_stabilization_evidence_btn.isEnabled() is True
    workspace.open_stabilization_evidence_btn.click()
    workspace.stabilized_view_box.setCurrentIndex(
        workspace.stabilized_view_box.findData("stabilized")
    )
    assert True in calls
    assert False in calls


def test_track_apply_capability_comes_from_typed_output_catalog():
    record = SimpleNamespace(
        processor_id="unrelated_provider_name",
        stale=False,
        status=SimpleNamespace(value="completed"),
    )
    query = SimpleNamespace(
        get_run=lambda _run_id: record,
        query_output_channel_page=lambda _run_id, **_kwargs: SimpleNamespace(
            items=(SimpleNamespace(output_kind="track_observation"),)
        ),
    )

    assert VideoCvWorkspace._run_supports_track_apply(
        SimpleNamespace(_panel=SimpleNamespace(temporal_run_query_service=query)),
        "run-tracks",
    )


def test_track_apply_capability_fails_closed_without_typed_output():
    record = SimpleNamespace(
        processor_id="tracker_provider_name",
        stale=False,
        status=SimpleNamespace(value="completed"),
    )
    query = SimpleNamespace(
        get_run=lambda _run_id: record,
        query_output_channel_page=lambda _run_id, **_kwargs: SimpleNamespace(
            items=(SimpleNamespace(output_kind="motion_region"),)
        ),
    )

    assert not VideoCvWorkspace._run_supports_track_apply(
        SimpleNamespace(_panel=SimpleNamespace(temporal_run_query_service=query)),
        "run-motion",
    )


def test_video_workspace_keeps_frame_only_camera_motion_on_mode_refresh(qtbot):
    settings = _Settings()
    mw = SimpleNamespace(
        settings_manager=settings,
        capture_temporal_source_service=object(),
        temporal_run_service=object(),
        temporal_provider_registry=build_default_temporal_provider_registry(),
        temporal_provider_registry_builder=build_temporal_provider_registry,
        screen_capture_widget=_Capture(),
    )
    workspace = VideoCvWorkspace(_panel(mw=mw))
    qtbot.addWidget(workspace)

    assert workspace.provider_box.findData("uav_sparse_stabilization_opencv") >= 0
    assert workspace.provider_box.findData(
        "uav_calibrated_monocular_visual_odometry_opencv"
    ) >= 0
    provider_model = workspace.provider_box.model()
    retired_items = [provider_model.item(index)
                     for index in range(workspace.provider_box.count())]
    settings.mode = AppMode.UAV.value
    workspace.refresh_from_panel()

    assert all(not isValid(item) for item in retired_items)
    assert workspace.provider_box.model() is provider_model
    assert workspace.provider_box.findData("uav_sparse_stabilization_opencv") >= 0
    assert sum(
        workspace.provider_box.itemData(index)
        == "uav_sparse_stabilization_opencv"
        for index in range(workspace.provider_box.count())
    ) == 1
    assert workspace.controller.provider_registry is mw.temporal_provider_registry


def test_video_workspace_disables_analysis_without_injected_services(qtbot):
    panel = _panel(mw=SimpleNamespace(screen_capture_widget=_Capture()))

    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)

    assert not workspace.analyze_btn.isEnabled()
    assert "не подключены" in workspace.status_label.text()


def _mode_projection_workspace(qtbot, settings, *, omit_selected=False, mw=None):
    descriptor = SimpleNamespace(
        display_name="Selected", provider_id="selected.provider", available=True,
        params=(TemporalProviderParam("history", "История", "int", 120, 1, 500, 1),),
        requires_seed_bbox=False,
    )
    original = SimpleNamespace(descriptors=lambda: (descriptor,))
    alternate = SimpleNamespace(descriptors=lambda: () if omit_selected else (descriptor,))
    if mw is None:
        mw = SimpleNamespace()
    mw.settings_manager = settings
    mw.capture_temporal_source_service = object()
    mw.temporal_run_service = object()
    mw.temporal_provider_registry = original
    mw.temporal_provider_registry_builder = lambda mode: original if mode is AppMode.GENERAL else alternate
    mw.screen_capture_widget = _Capture()
    from screen_selector.cv.sequences.adapters.named_artifacts import SequenceNamedArtifactAdapter
    mw.sequence_named_artifact_adapter = SequenceNamedArtifactAdapter(
        lambda: (), lambda _ref: None, temporal_provider_registry=original,
    )
    workspace = VideoCvWorkspace(_panel(mw=mw))
    qtbot.addWidget(workspace)
    workspace._param_widgets["history"].set_value(237)
    workspace.start_spin.setValue(3)
    workspace.end_spin.setValue(8)
    return workspace, original, alternate


@pytest.mark.parametrize("omit_selected", [False, True])
def test_video_mode_projection_retains_selection_params_and_scope_roundtrip(qtbot, omit_selected):
    settings = _Settings()
    workspace, original, alternate = _mode_projection_workspace(
        qtbot, settings, omit_selected=omit_selected,
    )
    form = workspace._param_widgets["history"]
    revision = workspace._parameter_revision
    settings.mode = AppMode.GUI_AUTOMATION.value
    workspace.refresh_from_panel()
    assert workspace.provider_box.currentData() == "selected.provider"
    assert workspace._param_widgets["history"] is form
    assert workspace.effective_params()["history"] == 237
    assert workspace._parameter_revision == revision
    assert (workspace.start_spin.value(), workspace.end_spin.value()) == (3, 8)
    assert workspace._panel.mw.sequence_named_artifact_adapter._temporal_provider_registry is alternate
    if omit_selected:
        assert not combo_item_enabled(workspace.provider_box, workspace.provider_box.currentIndex())
        assert "недоступен" in workspace.provider_box.currentText()
        assert not workspace.analyze_btn.isEnabled()
        workspace.refresh_scope()
        assert not workspace.analyze_btn.isEnabled()
    settings.mode = AppMode.GENERAL.value
    workspace.refresh_from_panel()
    assert workspace.provider_box.currentData() == "selected.provider"
    assert workspace._param_widgets["history"] is form
    assert workspace.effective_params()["history"] == 237
    assert workspace.analyze_btn.isEnabled()
    assert workspace._panel.mw.sequence_named_artifact_adapter._temporal_provider_registry is original


def test_late_program_projection_failure_restores_video_provider_params_and_registry(qtbot):
    from test_program_mode_transition import _Settings as ProgramSettings, _owner
    from screen_selector.program_mode_transition_service import ProgramModeTransitionService
    settings = ProgramSettings()
    owner = _owner(settings)
    workspace, original, _alternate = _mode_projection_workspace(
        qtbot, settings, omit_selected=True, mw=owner,
    )
    form = workspace._param_widgets["history"]
    observed = []

    class Projection:
        def preflight(self, _mode):
            return None

        def refresh(self, mode, _revision):
            workspace.refresh_from_panel()
            observed.append((mode, workspace.provider_box.currentData(), form.value()))
            if mode == AppMode.GUI_AUTOMATION.value:
                raise RuntimeError("late workspace failure")

    service = ProgramModeTransitionService(
        owner=owner, settings_manager=settings, workspace_projection=Projection(),
    )
    result = service.transition(AppMode.GUI_AUTOMATION)
    assert not result.ok
    assert result.status == "failed_rolled_back"
    assert observed == [(AppMode.GUI_AUTOMATION.value, "selected.provider", 237),
                        (AppMode.GENERAL.value, "selected.provider", 237)]
    assert service.projection_revision == 0
    assert workspace._param_widgets["history"] is form
    assert workspace.effective_params()["history"] == 237
    assert (workspace.start_spin.value(), workspace.end_spin.value()) == (3, 8)
    assert workspace.controller.provider_registry is original
    assert owner.sequence_named_artifact_adapter._temporal_provider_registry is original


def test_video_workspace_captures_seed_roi_for_tracker(qtbot):
    descriptor = SimpleNamespace(
        display_name="Tracker",
        provider_id="tracker.provider",
        params=(),
        requires_seed_bbox=True,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        last_roi_rect=QRectF(10, 20, 30, 40),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)

    workspace._capture_seed_bbox()

    assert workspace.effective_params()["seed_bbox"] == [10.0, 20.0, 30.0, 40.0]
    assert workspace.effective_params()["track_id"] == "track_1"


def test_video_workspace_window_preview_uses_bounded_playhead_range(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        _capture_model=SimpleNamespace(get_current_frame_number=lambda: 7),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    calls = []
    workspace.controller.start = lambda **kwargs: calls.append(kwargs) or "run"
    workspace.scope_box.setCurrentIndex(workspace.scope_box.findData("window_preview"))

    workspace._start()

    assert calls[0]["scope"] == "window_preview"
    assert calls[0]["start_frame"] == 2
    assert calls[0]["end_frame"] == 11


def test_video_workspace_live_scope_can_start_before_first_frame(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=registry,
            screen_capture_widget=SimpleNamespace(get_frame_count=lambda: 0),
        )
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)

    workspace.scope_box.setCurrentIndex(workspace.scope_box.findData("live"))

    assert workspace.analyze_btn.isEnabled()
    assert workspace.analyze_btn.text() == QCoreApplication.translate(
        "VideoCvWorkspace", "Начать Live анализ"
    )


def test_video_workspace_binds_configured_temporal_graph_at_run_time(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    graph = GraphSpec(execution_family="temporal")
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        pipeline_editor=SimpleNamespace(get_graph_spec=lambda: graph),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=registry, screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    calls = []
    workspace.controller.start = lambda **kwargs: calls.append(kwargs) or "run"
    workspace.provider_box.setCurrentIndex(
        workspace.provider_box.findData(TEMPORAL_GRAPH_PROVIDER_ID)
    )

    workspace._start()

    assert calls[0]["provider_id"] == TEMPORAL_GRAPH_PROVIDER_ID
    assert calls[0]["graph_spec"] is graph


def test_workspace_controller_compiles_temporal_method_graph_into_run_definition(tmp_path):
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    snapshot = TemporalInputSnapshot("snapshot", (TemporalInputEntry(0, ref),))
    source_node = build_graph_node("source_frame_stream", node_id="source")
    motion_node = build_graph_node("temporal_motion_detector", node_id="motion")
    graph = GraphSpec(
        nodes=[source_node, motion_node],
        edges=[GraphEdgeSpec("edge", "source", "frames", "motion", "frames")],
        metadata={"graph_id": "workspace_graph"},
        execution_family="temporal",
    )
    reader = SimpleNamespace(implementation_id="fake.reader")
    frozen_inputs = []

    def freeze_replay_sources(frozen, store, *, cancellation):
        frozen_inputs.append(frozen)
        raise ReplaySourceUnsupported("In-memory test reader has no replay source catalog")

    source_service = SimpleNamespace(
        freeze_range=lambda start, end: snapshot,
        create_reader=lambda frozen: reader,
        verification_snapshot=lambda frozen: {"verified": True},
        freeze_replay_sources=freeze_replay_sources,
    )
    captured = {}
    run_service = SimpleNamespace(
        store_root=tmp_path / "graph-results",
        execute=lambda **kwargs: captured.update(kwargs) or "outcome"
    )
    controller = VideoCvWorkspaceController(
        source_service, run_service, build_default_temporal_provider_registry()
    )

    outcome = controller.execute_request(
        {
            "run_id": "graph_run", "start_frame": 0, "end_frame": 0,
                "provider_id": TEMPORAL_GRAPH_PROVIDER_ID, "graph_spec": graph,
                "params": {}, "scope": "offline_range", "parameter_revision": 0,
                "gap_policy": "reset",
            "direction": "forward", "stride": 1, "processing_scale": 1.0,
            "pre_roll_frames": 0, "post_roll_frames": 0,
        }
    )

    assert outcome == "outcome"
    assert frozen_inputs == [captured["run_spec"].input_snapshot]
    assert captured["reader"] is reader
    assert "replay_unavailable" in captured["run_spec"].source_verification
    assert captured["processor"].processor_id == "temporal_graph:workspace_graph"
    assert captured["run_spec"].execution_definition["kind"] == "temporal_method_flow"
    assert captured["run_spec"].execution_definition["graph"]["metadata"]["graph_id"] == "workspace_graph"


def test_workspace_controller_lowers_sequence_request_fields_into_temporal_run_spec(tmp_path):
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(4)
    )
    snapshot = TemporalInputSnapshot(
        "snapshot-sequence",
        tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs)),
        "timeline-a",
        7,
    )
    reader = SimpleNamespace(implementation_id="fake.reader")
    frozen_inputs = []

    def freeze_replay_sources(frozen, store, *, cancellation):
        frozen_inputs.append(frozen)
        raise ReplaySourceUnsupported("In-memory test reader has no replay source catalog")

    source_service = SimpleNamespace(
        create_reader=lambda frozen: reader,
        verification_snapshot=lambda frozen: {"verified": True},
        freeze_replay_sources=freeze_replay_sources,
    )
    captured = {}
    run_service = SimpleNamespace(
        store_root=tmp_path / "sequence-results",
        execute=lambda **kwargs: captured.update(kwargs) or "outcome"
    )
    binding = TemporalProjectBinding("project-a", 3)
    controller = VideoCvWorkspaceController(
        source_service,
        run_service,
        build_default_temporal_provider_registry(),
        project_context_provider=lambda: binding,
    )

    outcome = controller.execute_request(
        {
            "run_id": "sequence-run",
            "start_frame": 0,
            "end_frame": 3,
            "provider_id": "screph.opencv.motion_mog2.v1",
            "params": {"history": 8},
            "scope": "offline_range",
            "parameter_revision": 4,
            "direction": "backward",
            "stride": 2,
            "processing_scale": 0.5,
            "pre_roll_frames": 1,
            "post_roll_frames": 2,
            "input_snapshot": snapshot,
            "project_binding": binding,
            "authored_recipe_digest": "authored-recipe",
            "compiled_plan_digest": "compiled-plan",
            "capability_plan": {"ready": True, "issue_codes": ()},
            "execution_definition": {"kind": "provider"},
        }
    )

    assert outcome == "outcome"
    run_spec = captured["run_spec"]
    assert isinstance(run_spec, TemporalRunSpec)
    assert frozen_inputs == [run_spec.input_snapshot]
    assert captured["reader"] is reader
    assert "replay_unavailable" in run_spec.source_verification
    assert run_spec.run_id == "sequence-run"
    assert run_spec.project_binding == binding
    assert run_spec.direction == "backward"
    assert run_spec.stride == 2
    assert run_spec.processing_scale == 0.5
    assert run_spec.pre_roll_frames == 1
    assert run_spec.post_roll_frames == 2
    assert run_spec.authored_recipe_digest == "authored-recipe"
    assert run_spec.compiled_plan_digest == "compiled-plan"
    assert run_spec.capability_plan["ready"] is True
    assert run_spec.execution_definition == {"kind": "provider"}
    assert run_spec.input_snapshot.snapshot_id == "snapshot-sequence_stride_2_backward"
    assert [entry.source_frame_ref.source_frame_ordinal for entry in run_spec.input_snapshot.entries] == [2, 0]
    assert captured["read_spec"].input_snapshot is run_spec.input_snapshot


def test_workspace_controller_routes_typed_sequence_request_to_same_start_path():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    snapshot = TemporalInputSnapshot(
        "snapshot-sequence",
        (TemporalInputEntry(0, ref),),
        "timeline-a",
        7,
    )
    current_snapshot = [snapshot]
    generation = [0]
    source_service = SimpleNamespace(
        revision_snapshot=lambda: {"timeline_id": current_snapshot[0].timeline_id,
            "timeline_revision": current_snapshot[0].timeline_revision, "source_generation": generation[0]}
    )
    run_service = SimpleNamespace()
    binding = TemporalProjectBinding("project-a", 3)
    controller = VideoCvWorkspaceController(
        source_service,
        run_service,
        build_default_temporal_provider_registry(),
        project_context_provider=lambda: binding,
    )
    captured = {}
    controller.start = lambda **kwargs: captured.update(kwargs) or "run-id"
    request = SequenceExecutionRequest(
        request_id="sequence-request",
        source_generation=0,
        project_ref="project-a",
        project_revision=3,
        timeline_id="timeline-a",
        timeline_revision=7,
        source_snapshot_ref="snapshot-sequence",
        scope=SequenceScope(0, 0, 0),
        provider_id="motion",
        method_id="detect_motion",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        input_snapshot=snapshot,
        execution_target=SequenceExecutionTarget.RUN,
        recipe_digest="authored-recipe",
        compiled_plan_digest="compiled-plan",
        capability_plan={"ready": True},
    )

    assert controller.start_sequence_request(request) == "run-id"
    assert captured["provider_id"] == "motion"
    assert captured["input_snapshot"] is snapshot
    assert captured["project_binding"] == binding
    assert captured["start_frame"] == 0
    assert captured["end_frame"] == 0
    assert captured["authored_recipe_digest"] == "authored-recipe"
    assert captured["compiled_plan_digest"] == "compiled-plan"
    assert captured["capability_plan"] == {"ready": True}
    for target, issue_code in (
        (
            SequenceExecutionTarget.PREVIEW,
            "sequence_preview_execution_contract_unavailable",
        ),
        (
            SequenceExecutionTarget.RETRY,
            "sequence_retry_checkpoint_contract_unavailable",
        ),
    ):
        with pytest.raises(RuntimeError, match=issue_code):
            controller.start_sequence_request(
                replace(request, execution_target=target)
            )
    for scope, issue_code in (
        (
            "live",
            "sequence_live_execution_contract_unavailable",
        ),
        (
            "window_preview",
            "sequence_execution_scope_unsupported",
        ),
    ):
        with pytest.raises(RuntimeError, match=issue_code):
            controller.start_sequence_request(
                replace(request, execution_scope=scope)
            )
    with pytest.raises(
        RuntimeError,
        match="sequence_pre_post_roll_contract_unavailable",
    ):
        controller.start_sequence_request(
            replace(request, pre_roll_frames=1)
        )
    with pytest.raises(
        RuntimeError,
        match="sequence_provider_unavailable",
    ):
        controller.start_sequence_request(
            replace(
                request,
                capability_plan={
                    "ready": False,
                    "reason_code": "sequence_provider_unavailable",
                },
            )
        )
    current_snapshot[0] = replace(snapshot, timeline_revision=8)
    with pytest.raises(
        RuntimeError,
        match="sequence_timeline_context_stale",
    ):
        controller.start_sequence_request(request)
    current_snapshot[0] = snapshot
    generation[0] += 1
    with pytest.raises(RuntimeError, match="sequence_source_context_stale"):
        controller.start_sequence_request(request)
    generation[0] = 0
    with pytest.raises(RuntimeError, match="sequence_source_context_unbound"):
        controller.start_sequence_request(replace(request, source_generation=None))
    controller.source_service = SimpleNamespace()
    with pytest.raises(
        RuntimeError,
        match="sequence_timeline_context_unavailable",
    ):
        controller.start_sequence_request(request)


@pytest.mark.parametrize("changed", ["timeline_revision", "source_generation"])
def test_sequence_run_rejects_late_completion_after_capture_context_change(
    qtbot, changed,
):
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    frozen = TemporalInputSnapshot(
        "snapshot-sequence",
        (TemporalInputEntry(0, ref),),
        "timeline-a",
        7,
    )
    current_snapshot = [frozen]
    generation = [0]
    binding = TemporalProjectBinding("project-a", 3)
    controller = VideoCvWorkspaceController(
        SimpleNamespace(
            revision_snapshot=lambda: {"timeline_id": current_snapshot[0].timeline_id,
                "timeline_revision": current_snapshot[0].timeline_revision, "source_generation": generation[0]}
        ),
        object(),
        build_default_temporal_provider_registry(),
        project_context_provider=lambda: binding,
    )
    worker_started = Event()
    release_worker = Event()
    finished = []
    failed = []

    def execute_request(_request):
        worker_started.set()
        release_worker.wait(1.0)
        return SimpleNamespace(run_id="stale-timeline-run")

    controller.execute_request = execute_request
    controller.run_finished.connect(finished.append)
    controller.run_failed.connect(failed.append)
    controller.start(
        start_frame=0,
        end_frame=0,
        provider_id="motion",
        input_snapshot=frozen,
        project_binding=binding,
        owner_id="sequence_workspace",
    )

    assert worker_started.wait(1.0)
    assert controller.active_execution_context_is_current()
    if changed == "timeline_revision":
        current_snapshot[0] = replace(frozen, timeline_revision=8)
    else:
        generation[0] += 1
    assert not controller.active_execution_context_is_current()
    release_worker.set()
    qtbot.waitUntil(lambda: not controller.is_running, timeout=2000)

    assert finished == []
    assert len(failed) == 1
    assert "context revision changed" in failed[0]


def test_restore_run_restores_persisted_temporal_graph_definition(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    graph = GraphSpec(
        metadata={"graph_id": "restored"},
        execution_family="temporal",
    )
    restored = []
    query = SimpleNamespace(
        list_runs=lambda: (),
        get_run_config=lambda _run_id: {
            "processor_id": "temporal_graph:restored",
            "params": {}, "parameter_revision": 2,
            "scope": "offline_range", "direction": "forward", "stride": 1,
            "processing_scale": 1.0, "pre_roll_frames": 0, "post_roll_frames": 0,
            "execution_definition": {
                "kind": "temporal_method_flow", "graph": serialize_graph_spec(graph),
            },
        },
        get_run_input_snapshot=lambda _run_id: {"entries": [
            {"timeline_placement": {"timeline_frame_index": frame}} for frame in (0, 11)
        ]},
    )
    store = SimpleNamespace(query_service=lambda: query)
    panel = _panel(
        active_temporal_run_id="graph_run",
        pipeline_editor=SimpleNamespace(
            get_graph_spec=lambda: restored[-1] if restored else graph,
            graph_host=SimpleNamespace(
                hydrate_graph_spec=lambda spec, **_kwargs: restored.append(spec)
            )
        ),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(descriptors=lambda: (descriptor,)),
            temporal_run_store_service=store, screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace._editor_context_key = lambda: "graph-context"
    workspace._stored_run_context_is_current = lambda _run_id: True
    panel.active_temporal_run_id = "graph_run"

    assert workspace._restore_active_run_params() is True
    assert restored[0].execution_family == "temporal"
    assert restored[0].metadata["graph_id"] == "restored"
    assert workspace.provider_box.currentData() == TEMPORAL_GRAPH_PROVIDER_ID


def test_parameter_change_preserves_stored_run_and_restore_is_explicit(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider",
        params=(TemporalProviderParam("history", "История", "int", 120, 1, 500, 1),),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    marked = []
    store = SimpleNamespace(
        mark_stale=lambda run_id, reason: marked.append((run_id, reason)),
        query_service=lambda: SimpleNamespace(
            get_run_config=lambda run_id: {
                "processor_id": "motion.provider",
                "params": {"history": 200},
                "parameter_revision": 4,
                "scope": "offline_range", "direction": "forward", "stride": 1,
                "processing_scale": 1.0, "pre_roll_frames": 0, "post_roll_frames": 0,
            },
            get_run_input_snapshot=lambda run_id: {"entries": [
                {"timeline_placement": {"timeline_frame_index": frame}} for frame in (0, 11)
            ]},
        ),
    )
    panel = _panel(
        active_temporal_run_id="run_old",
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=registry, temporal_run_store_service=store,
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace._editor_context_key = lambda: "motion-context"
    workspace._stored_run_context_is_current = lambda _run_id: True
    generation = workspace._editor_generation

    workspace._param_widgets["history"].set_value(180)
    workspace._parameters_changed()
    assert workspace._restore_active_run_params()

    assert marked == []
    assert workspace._editor_generation > generation
    assert workspace.effective_params()["history"] == 200
    assert workspace._parameter_revision == 4


def test_window_preview_parameter_change_is_debounced(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        _capture_model=SimpleNamespace(get_current_frame_number=lambda: 6),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=registry, screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    calls = []
    workspace.controller.start = lambda **kwargs: calls.append(kwargs) or "run"
    workspace.scope_box.setCurrentIndex(workspace.scope_box.findData("window_preview"))

    workspace._parameters_changed()
    workspace._parameters_changed()
    qtbot.wait(350)

    assert len(calls) == 1
    assert calls[0]["scope"] == "window_preview"
    assert calls[0]["parameter_revision"] == 3


def test_compare_controls_project_explicit_canvas_overlay_settings(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    overlays = []
    view = SimpleNamespace(
        set_temporal_cv_overlay=lambda payload: overlays.append(payload),
        clear_temporal_cv_overlay=lambda: None,
    )
    panel = _panel(
        active_temporal_run_id="run",
        _capture_model=SimpleNamespace(
            get_current_frame_number=lambda: 0,
            frame_manager=SimpleNamespace(timeline_mapping_service=lambda: object()),
        ),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=registry, screen_capture_widget=_Capture(),
            canvas_view=view,
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace.overlay_service = SimpleNamespace(
        motion_overlay=lambda *_args, **_kwargs: {
            "regions": [
                {"x": 1, "y": 2, "width": 3, "height": 4, "kind": "motion"},
                {"x": 5, "y": 6, "width": 7, "height": 8, "kind": "track", "track_id": "t"},
            ]
        }
    )
    # This test owns display controls; admission is covered with real editor runs.
    workspace._editor_result_is_current = lambda _run_id: True
    workspace.motion_layer_check.setChecked(False)
    workspace.overlay_opacity_spin.setValue(40)
    workspace.wipe_spin.setValue(65)
    workspace.outline_only_check.setChecked(True)

    workspace.refresh_overlay(0)

    assert overlays[-1]["regions"][0]["kind"] == "track"
    assert overlays[-1]["opacity"] == 0.4
    assert overlays[-1]["wipe_fraction"] == 0.65
    assert overlays[-1]["outline_only"] is True


def test_accepted_temporal_markup_renders_without_active_cv_run(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    overlays = []
    placements = {}
    lookups = []

    def resolve(frame):
        lookups.append(frame)
        return placements[frame]

    mapping = SimpleNamespace(resolve_placement=resolve)
    panel = _panel(
        _capture_model=SimpleNamespace(
            get_current_frame_number=lambda: 0,
            frame_manager=SimpleNamespace(timeline_mapping_service=lambda: mapping),
        ),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(descriptors=lambda: (descriptor,)),
            screen_capture_widget=_Capture(),
            canvas_view=SimpleNamespace(
                set_temporal_cv_overlay=lambda payload: overlays.append(payload),
                clear_temporal_cv_overlay=lambda: overlays.append({}),
            ),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    workspace._temporal_markup_service = lambda: SimpleNamespace(
        snapshot=lambda: TemporalMarkupSnapshot(
            1,
            (
                TemporalTrack(
                    "accepted", "Vehicle",
                    (TemporalTrackObservation(ref, (1, 2, 30, 40), keyframe=True),),
                ),
            ),
        )
    )

    # During project open the accepted track can arrive before its timeline.
    lookups.clear()
    workspace.refresh_overlay(0)
    assert lookups == [0]
    assert overlays[-1] == {}

    placements[0] = TimelinePlacement("timeline", 1, "clip", 0, ref)
    lookups.clear()
    workspace.refresh_overlay(0)
    assert lookups == [0]
    assert overlays[-1]["regions"][0]["kind"] == "accepted_markup"
    assert overlays[-1]["regions"][0]["track_id"] == "accepted"


def test_node_preview_can_pin_compact_playhead_output(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    panel = _panel(
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=SimpleNamespace(descriptors=lambda: (descriptor,)),
            screen_capture_widget=_Capture(),
        )
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    panel.active_temporal_run_id = "run"
    workspace._editor_result_is_current = lambda run_id: run_id == "run"
    workspace._update_inspector_preview(
        {
            "run_id": "run",
            "regions": [{"temporal_node_id": "motion"}],
            "trajectories": [], "ghosts": [],
        },
        3,
    )
    workspace.pin_node_preview_btn.setChecked(True)
    pinned = workspace.node_preview_label.text()
    workspace._update_inspector_preview(
        {"run_id": "run", "regions": [], "trajectories": [], "ghosts": []},
        4,
    )

    assert "motion" in pinned
    assert workspace.node_preview_label.text() == pinned


def test_analyze_range_prefers_active_timeline_selection(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion", provider_id="motion.provider", params=(),
        requires_seed_bbox=False,
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    panel = _panel(
        capture_bar=SimpleNamespace(
            get_active_interval_selection=lambda: TimelineIntervalSelection(
                TimelineInterval(8, 3), selection_id="selection"
            )
        ),
        mw=SimpleNamespace(
            capture_temporal_source_service=object(), temporal_run_service=object(),
            temporal_provider_registry=registry, screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    calls = []
    workspace.controller.start = lambda **kwargs: calls.append(kwargs) or "run"

    workspace._start()

    assert calls[0]["start_frame"] == 3
    assert calls[0]["end_frame"] == 8
    # The summary under the range fields is resolved by the same call as the
    # launch and names the owner the range came from.
    summary = workspace.range_summary_label.text()
    assert "3–8" in summary
    assert (calls[0]["start_frame"], calls[0]["end_frame"]) == (3, 8)

    panel.capture_bar = SimpleNamespace(get_active_interval_selection=lambda: None)
    workspace.start_spin.setValue(2)
    workspace.end_spin.setValue(5)
    workspace.refresh_run_range_summary()
    manual = workspace.range_summary_label.text()
    assert "2–5" in manual and manual != summary
    run_range = workspace._resolve_run_range("offline_range")
    assert (run_range.request_start_frame, run_range.request_end_frame) == (2, 5)
