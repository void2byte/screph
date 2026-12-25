"""Timeline actions reuse the reviewed dataset job with an immutable frame choice."""

import json
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from learning_data import DetectionDraftStore
from llm.core.contracts import LLMInvokeResponse
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.ui.shell.timeline_dataset_actions import TimelineDatasetActions
from test_learning_dataset_assistant import dataset, dataset_ui, response_for, MODEL
from test_learning_timeline_agent import timeline_for

__all__ = ("dataset", "dataset_ui")


@pytest.fixture
def handoff(dataset_ui, qtbot, monkeypatch, tmp_path):
    owner, *_ = dataset_ui
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "timeline-selection.json",
    )
    manager, capture = timeline_for(owner.workspace)
    window = owner.workspace._main_window
    window.learning_workspace = owner.workspace
    owner.workspace.dataset_assistant = owner
    central = QWidget(window)
    window.setCentralWidget(central)
    layout = QVBoxLayout(central)
    timeline = CVAdvancedTimelineWidget(parent=central)
    layout.addWidget(timeline)
    tabs = window.capture_tabs = QTabWidget(central)
    layout.addWidget(tabs)
    tabs.addTab(QWidget(tabs), "Capture")
    window.learning_workspace_tab = QWidget(tabs)
    tabs.addTab(window.learning_workspace_tab, "Learning")
    # Exercise Capture's public selection semantics/normalization with the real
    # timeline and frame manager; only the outer window composition is bounded.
    port = SimpleNamespace(
        view=SimpleNamespace(get_timeline_selection_snapshot=timeline.get_interval_selection_snapshot),
        model=SimpleNamespace(frame_manager=manager),
    )
    capture.get_selected_timeline_frame_ranges = (
        lambda: tuple(ScreenCaptureController._selected_timeline_frame_ranges(port))
    )
    timeline.set_frame_count(manager.get_frame_count())
    actions = TimelineDatasetActions(window)
    actions.bind(timeline)
    window.show()
    yield owner, timeline, manager, capture, actions
    actions.bind(None)
    timeline.cleanup()


def select_frames(timeline, *frames):
    for frame in frames:
        timeline.set_current_frame(frame)
        timeline.selection_toolbar.add_frame_button.click()


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_context_menu_sends_frozen_sparse_frames_and_user_task_only_after_start(
    handoff, dataset, monkeypatch, qtbot
):
    owner, timeline, _, capture, _ = handoff
    store, _ = dataset
    select_frames(timeline, 0, 2)
    assert capture.get_selected_timeline_frame_ranges() == ((0, 0), (2, 2))
    timeline.set_current_frame(1)  # The cursor is not the selected batch.
    calls = []

    def invoke(_runtime, request):
        payload = json.loads(request.user_prompt)
        with Image.open(request.image_paths[0]) as pixels:
            color = pixels.convert("RGB").getpixel((0, 0))
        calls.append((payload["user_instructions"], color))
        sample = next(row for row in owner._plan.samples if row.sample_id == payload["sample_id"])
        return LLMInvokeResponse(
            response_for(owner._plan, sample), MODEL.profile_id, MODEL.model_id,
            image_sent=True,
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    assert timeline._can_annotate_selected_frames()
    dispatched = []
    timeline.annotate_selected_frames_requested.connect(lambda: dispatched.append(True))
    build_menu = timeline._build_interval_selection_context_menu

    def choose_annotation(selection_id):
        menu, actions = build_menu(selection_id)
        action = actions["annotate_frames"]
        assert action.isEnabled() and action.isVisible()
        def click_action():
            qtbot.mouseClick(menu, Qt.MouseButton.LeftButton,
                             pos=menu.actionGeometry(action).center())
        QTimer.singleShot(0, click_action)
        QTimer.singleShot(2000, menu.close)  # Bound a native popup failure.
        return menu, actions

    monkeypatch.setattr(timeline, "_build_interval_selection_context_menu", choose_annotation)
    active = timeline.get_active_interval_selection()
    timeline._on_interval_selection_context_menu_requested(
        {"selection_id": active.selection_id, "is_active": True}, None
    )
    assert dispatched
    dialog = owner.dialog
    assert dialog.annotation_source.currentData() == "timeline"
    assert dialog._timeline_ranges == ((0, 0), (2, 2))
    assert "1, 3" in dialog.timeline_selection_summary.text()
    assert not calls and not owner.jobs.is_running
    assert owner.workspace._main_window.capture_tabs.currentWidget() is owner.workspace._main_window.learning_workspace_tab
    timeline.clear_interval_selection()  # Must not turn the request into all frames.
    select_frames(timeline, 1)
    instructions = "Разметь кошек и собак; не включай фон в рамки."
    dialog.annotation_prompt.setPlainText(instructions)
    before = store.revision
    qtbot.mouseClick(dialog.starts["annotation"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: owner._job_outcome in {"reviewing", "failed", "invalidated"},
        timeout=15000,
    )
    assert owner._job_outcome == "reviewing", dialog.status.text()
    assert calls == [(instructions, (255, 0, 255)), (instructions, (0, 255, 255))]
    assert owner._timeline_input.ranges == ((0, 0), (2, 2))
    assert owner._source_summary["selected"] == 2
    assert store.revision == before  # Proposals remain reviewed inputs.


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
@pytest.mark.parametrize("change", ["source", "dataset", "empty"])
def test_opened_selection_never_falls_back_to_new_source_or_all_frames(
    handoff, monkeypatch, change
):
    owner, timeline, manager, _, _ = handoff
    select_frames(timeline, 0)
    prepared = []
    monkeypatch.setattr(owner.submissions, "prepare", lambda arguments: prepared.append(arguments))
    if change == "empty":
        timeline.clear_interval_selection()
    owner.open_timeline_selection()
    if change == "source":
        manager.restore_timeline_identity("replacement", manager.timeline_revision)
    elif change == "dataset":
        monkeypatch.setattr(owner, "_context_revision", lambda: "replaced dataset")
    owner.start("annotation")
    assert not prepared
    assert not owner.jobs.is_running
    assert owner.dialog.status.text()


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
@pytest.mark.parametrize("pending", ["review", "queued"])
def test_toolbar_handoff_rebind_and_busy_task_preserve_existing_review(handoff, qtbot, pending):
    owner, timeline, _, _, bridge = handoff
    select_frames(timeline, 1)
    timeline.selection_toolbar.annotate_action.trigger()
    assert owner.dialog._timeline_ranges == ((1, 1),)
    original_request = owner._timeline_request
    owner.dialog.annotation_prompt.setPlainText("Сохранить это задание")
    if pending == "review":
        owner._results["pending-review"] = object()
    else:
        # Actual owner state after preparation, before queued _next dispatch.
        owner._job_outcome = "running"
        owner._queue.append("pending-image")
    select_frames(timeline, 2)
    timeline.selection_toolbar.annotate_action.trigger()
    assert owner._timeline_request == original_request
    assert owner.dialog.annotation_prompt.toPlainText() == "Сохранить это задание"
    if pending == "review":
        assert "pending-review" in owner._results
    else:
        assert owner._queue == ["pending-image"]
        assert not owner.jobs.is_running
    owner._results.clear()
    owner._queue.clear()
    owner._job_outcome = "idle"
    replacement = CVAdvancedTimelineWidget(parent=timeline.parentWidget())
    qtbot.addWidget(replacement)
    try:
        bridge.bind(replacement)
        assert not timeline.selection_toolbar.annotate_action.isVisible()
        assert replacement.selection_toolbar.annotate_action.isVisible()
        assert not replacement.selection_toolbar.annotate_action.isEnabled()
        owner._timeline_request = None
        timeline.annotate_selected_frames_requested.emit()
        assert owner._timeline_request is None
    finally:
        bridge.bind(None)
        replacement.cleanup()


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_annotation_action_disabled_for_empty_draft_and_recording(handoff):
    _, timeline, _, _, _ = handoff
    assert not timeline.selection_toolbar.annotate_action.isEnabled()
    select_frames(timeline, 0)
    assert timeline.selection_toolbar.annotate_action.isEnabled()
    timeline.set_recording_state("recording")
    assert not timeline.selection_toolbar.annotate_action.isEnabled()
    timeline.set_recording_state("stopped")
    timeline._on_interval_selection_started(1, True)
    assert not timeline.selection_toolbar.annotate_action.isEnabled()
    menu, actions = timeline._build_interval_selection_context_menu("")
    assert not actions["annotate_frames"].isEnabled()
    menu.deleteLater()
