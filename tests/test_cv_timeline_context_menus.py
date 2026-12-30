"""Real popup actions retain the frame/selection they were opened for."""

from PySide6.QtCore import QObject, QPoint, QPointF, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QImage
from PySide6.QtWidgets import QMenu
import pytest

from screen_selector.capture.domain.external_sources import (
    MediaSourceSpec,
    SOURCE_KIND_IMAGE_FOLDER,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    folder = tmp_path / "frames"
    folder.mkdir()
    paths = []
    for index in range(8):
        image = QImage(8, 6, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 20, 50, 100))
        path = folder / f"{index}.png"
        assert image.save(str(path))
        paths.append(str(path))
    manager = FrameManager()
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(folder), frame_count=len(paths),
        resolved_frame_paths=tuple(paths),
    )
    assert manager.set_external_media_sources([spec], 32, True, 0.8)
    widget = CVAdvancedTimelineWidget(frame_source=manager)
    qtbot.addWidget(widget)
    widget.set_frame_count(manager.get_frame_count())
    widget.resize(1100, 450)
    widget.show()
    qtbot.waitExposed(widget)
    yield widget, manager
    widget.cleanup()
    manager.clear_external_source()


def select(timeline, start, end):
    timeline.timeline_canvas.interval_selection_started.emit(start, True)
    timeline.timeline_canvas.interval_selection_finished.emit(start, end, True)
    return timeline.get_active_interval_selection()


def choose_popup(qtbot, monkeypatch, choose_action, during_menu=lambda: None):
    def create_menu(parent):
        menu = QMenu(parent)
        watchdog = QTimer(menu)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(menu.close)
        watchdog.start(2000)

        def click():
            action = choose_action(menu)
            assert action is not None and action.isEnabled() and action.isVisible()
            during_menu()
            qtbot.mouseClick(menu, Qt.MouseButton.LeftButton,
                            pos=menu.actionGeometry(action).center())

        QTimer.singleShot(0, click)
        return menu

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", create_menu)
    monkeypatch.setattr("screen_selector.cv.timeline.track_item_menu.QMenu", create_menu)


def action_named(name):
    return lambda menu: next(action for action in menu.actions() if action.objectName() == name)


def replace_source_generation(manager):
    identity = manager.timeline_id, manager.timeline_revision
    specs = manager.get_timeline_media_source_specs()
    assert manager.set_external_media_sources(specs, 32, True, 0.8)
    manager.restore_timeline_identity(*identity)


@pytest.mark.parametrize("reported_active", [False, True])
def test_inactive_interval_go_start_uses_owner_bounds(timeline, qtbot, monkeypatch, reported_active):
    widget, _ = timeline
    first = select(widget, 2, 3)
    select(widget, 5, 6)
    widget.set_current_frame(7)
    navigated = []
    widget.go_to_frame_requested.connect(navigated.append)
    choose_popup(qtbot, monkeypatch, action_named("goToTimelineSelectionStartAction"))
    # Native selection overlays need only identify the selected interval.
    widget.timeline_canvas.interval_selection_context_menu_requested.emit(
        {"selection_id": first.selection_id, "is_active": reported_active}, QPoint()
    )
    assert widget.get_active_interval_selection().selection_id == first.selection_id
    assert navigated == [2]
    assert widget._state.current_frame == 2


def test_timeline_menus_name_frames_and_ranges_for_a_message(timeline, monkeypatch):
    widget, manager = timeline
    named = []

    # PySide6 can still dispatch the native overload on an instance when
    # QMenu.exec is monkeypatched on the Qt class, blocking the test.
    class CancelledMenu(QMenu):
        def exec(self, *_args):
            return None

    monkeypatch.setattr("screen_selector.cv.timeline.widget.add_message_action",
                        lambda menu, _widget, references: named.append(references) or menu.addAction("Сообщить"))
    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", CancelledMenu)
    select(widget, 1, 2)
    interval = select(widget, 5, 6)
    canvas, clip = widget.timeline_canvas, manager.get_timeline_media_clips()[0]
    canvas.frame_context_menu_requested.emit(4, QPointF())
    canvas.interval_selection_context_menu_requested.emit({"selection_id": interval.selection_id}, QPoint())
    widget._on_track_item_context_menu_requested("builtin.media_clips", {"kind": "media_clip", "clip_id": clip["clip_id"]}, QPoint())
    assert [[tuple(row.values()) for row in rows] for rows in named] == [[(4, 4)], [(1, 2), (5, 6)], [(0, 7)]]
    assert widget.get_active_interval_selection() == interval and widget._state.current_frame == 0


def test_a_frame_has_no_empty_menu_in_a_program_without_agents(timeline, qtbot, monkeypatch):
    widget, _ = timeline
    strip = widget.timeline_canvas

    class UnexpectedMenu(QMenu):
        def exec(self, *_args):
            pytest.fail("There is nothing to choose from")

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", UnexpectedMenu)
    asked = []
    strip.frame_context_menu_requested.connect(lambda index, _position: asked.append(index))
    qtbot.mouseClick(strip, Qt.MouseButton.RightButton, pos=strip.frame_marker_rect(3).center().toPoint())
    assert asked == [3]


def test_removed_interval_cannot_open_menu_for_another_selection(timeline, monkeypatch):
    widget, _ = timeline
    removed = select(widget, 1, 2)
    widget.clear_interval_selection()
    current = select(widget, 5, 6)

    def unexpected_menu(_parent):
        pytest.fail("A removed selection must not open a popup.")

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", unexpected_menu)
    widget.timeline_canvas.interval_selection_context_menu_requested.emit(
        {"selection_id": removed.selection_id, "is_active": False}, QPoint()
    )
    assert widget.get_active_interval_selection() == current


@pytest.mark.parametrize("target", ["interval", "clip"])
def test_popup_navigation_respects_recording_started_before_menu(
    timeline, qtbot, monkeypatch, target
):
    widget, manager = timeline
    selection = select(widget, 2, 3)
    clip = manager.get_timeline_media_clips()[0]
    widget.set_current_frame(7)
    seeks, changes = [], []
    widget.go_to_frame_requested.connect(seeks.append)
    widget.timeline_changed.connect(changes.append)
    action = ("goToTimelineSelectionStartAction" if target == "interval"
              else "goToTimelineClipStartAction")
    choose_popup(qtbot, monkeypatch, action_named(action))

    def open_menu():
        if target == "interval":
            widget.timeline_canvas.interval_selection_context_menu_requested.emit(
                {"selection_id": selection.selection_id}, QPoint()
            )
        else:
            widget.track_layer.track_item_context_menu_requested.emit(
                "builtin.media_clips", {"kind": "media_clip", **clip}, QPoint()
            )

    widget.set_recording_state("recording")
    open_menu()
    assert widget._state.current_frame == 7
    assert seeks == changes == []

    widget.set_recording_state("stopped")
    open_menu()
    expected = 2 if target == "interval" else clip["start_frame"]
    assert widget._state.current_frame == expected
    assert seeks == changes == [expected]


def test_removed_clip_cannot_open_popup_for_stale_track(timeline, monkeypatch):
    widget, manager = timeline
    clip = manager.get_timeline_media_clips()[0]
    manager.clear_external_source()

    def unexpected_menu(_parent):
        pytest.fail("A removed clip must not open a popup for another source.")

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", unexpected_menu)
    widget.track_layer.track_item_context_menu_requested.emit(
        "builtin.media_clips", {"kind": "media_clip", **clip}, QPoint()
    )


@pytest.mark.parametrize("action_name", [
    "deleteSelectedTimelineRangeAction", "timelineAnnotateSelectedFrames",
])
@pytest.mark.parametrize("change", ["source", "generation", "selection", "recording"])
def test_interval_popup_rejects_changes_before_dispatch(
    timeline, qtbot, monkeypatch, action_name, change,
):
    widget, manager = timeline
    selected = select(widget, 1, 2)
    widget.set_dataset_annotation_available(True)
    dispatched, warnings = [], []
    widget.delete_selected_frames_requested.connect(lambda: dispatched.append("delete"))
    widget.annotate_selected_frames_requested.connect(lambda: dispatched.append("annotate"))
    widget.warning_emitted.connect(warnings.append)

    def change_target():
        if change == "source":
            manager.restore_timeline_identity("replacement", manager.timeline_revision + 1)
        elif change == "generation":
            replace_source_generation(manager)
        elif change == "selection":
            select(widget, 5, 6)
        else:
            widget.set_recording_state("recording")

    choose_popup(qtbot, monkeypatch, action_named(action_name), change_target)
    widget.timeline_canvas.interval_selection_context_menu_requested.emit(
        {"selection_id": selected.selection_id, "is_active": True}, QPoint()
    )
    assert not dispatched
    assert warnings


class _CvResults(QObject):
    result_ready = Signal(object)


def result_payload(manager, frame_index):
    return {
        "frame_index": frame_index,
        "timeline_placement": manager.timeline_mapping_service().resolve_placement(frame_index).to_dict(),
        "metrics": {
            "confidence": 0.73, "labels": ["button"],
            "detections": {"objects": 1, "class_names": ["button"]},
        },
    }


def metric_item(widget, track_id):
    track_slice, _, content_rect = next(
        row for row in widget.track_layer.track_layouts() if row[0].descriptor.track_id == track_id
    )
    assert len(track_slice.items) == 1
    item = track_slice.items[0]
    position = widget.track_layer._build_interval_item_rect(item, content_rect).center().toPoint()
    return item, position


@pytest.mark.parametrize("track_id", ["builtin.confidence", "builtin.classification", "builtin.detections"])
def test_cv_operation_signal_projects_exact_record_click_and_range_menu(
    timeline, qtbot, monkeypatch, track_id,
):
    widget, manager = timeline
    source = _CvResults()
    widget.set_timeline_metrics_source(source)
    widget.set_current_frame(7)
    source.result_ready.emit(result_payload(manager, 2))
    # An unrelated timing operation cannot move this mark to its own frame.
    source.result_ready.emit({
        "frame_index": 5,
        "timeline_placement": manager.timeline_mapping_service().resolve_placement(5).to_dict(),
        "metrics": {"elapsed_ms": 12},
    })
    qtbot.waitUntil(widget.track_layer.isVisible)
    item, position = metric_item(widget, track_id)
    record = widget.timeline_metrics_history.get_records_in_range(2, 2)[0]
    assert item.anchor_frame == 2
    assert item.metadata["record_ids"] == (record.record_id,)
    records_before = widget.timeline_metrics_history.records()
    clicked, navigated = [], []
    widget.track_item_clicked.connect(lambda lane, payload: clicked.append((lane, payload)))
    widget.go_to_frame_requested.connect(navigated.append)
    qtbot.mouseClick(widget.track_layer, Qt.MouseButton.LeftButton, pos=position)
    assert navigated == [2]
    assert widget._state.current_frame == 2
    assert clicked[0][0] == track_id
    assert clicked[0][1]["record_ids"] == (record.record_id,)
    choose_popup(qtbot, monkeypatch, action_named("selectTrackItemRangeAction"))
    qtbot.mouseClick(widget.track_layer, Qt.MouseButton.RightButton, pos=position)
    selected = widget.get_active_interval_selection()
    assert (selected.interval.start_frame, selected.interval.end_frame) == (item.start_frame, item.end_frame)
    assert widget._selection_details_expanded
    widget.update_interval_selection_metadata(selected.selection_id, label="Reviewed", tags=(), note="Keep the result")
    assert widget.timeline_metrics_history.records() == records_before


def test_replaced_source_drops_marks_and_rejects_late_cv_result(timeline, qtbot):
    widget, manager = timeline
    source = _CvResults()
    widget.set_timeline_metrics_source(source)
    old_result = result_payload(manager, 2)
    source.result_ready.emit(old_result)
    old_id = widget.timeline_metrics_history.records()[0].record_id
    assert metric_item(widget, "builtin.detections")[0].anchor_frame == 2
    manager.restore_timeline_identity("new-timeline", manager.timeline_revision + 1)
    qtbot.waitUntil(lambda: not widget.timeline_metrics_history.records())
    source.result_ready.emit(old_result)
    assert not widget.timeline_metrics_history.records()
    source.result_ready.emit(result_payload(manager, 5))
    item, _ = metric_item(widget, "builtin.detections")
    assert item.anchor_frame == 5
    assert old_id not in item.metadata["record_ids"]


@pytest.mark.parametrize("action_name", [
    "goToTimelineClipStartAction", "removeMediaClipAction", "clearTimelineMediaAction",
])
@pytest.mark.parametrize("change", ["source", "generation"])
def test_clip_popup_rejects_replacement_with_same_frame_count(
    timeline, qtbot, monkeypatch, action_name, change,
):
    widget, manager = timeline
    clip = manager.get_timeline_media_clips()[0]
    dispatched, warnings = [], []
    widget.go_to_frame_requested.connect(lambda _frame: dispatched.append("go"))
    widget.timeline_clip_remove_requested.connect(lambda _payload: dispatched.append("remove"))
    widget.timeline_media_clear_requested.connect(lambda: dispatched.append("clear"))
    widget.warning_emitted.connect(warnings.append)
    def replace_source():
        if change == "generation":
            replace_source_generation(manager)
        else:
            manager.restore_timeline_identity("replacement", manager.timeline_revision + 1)

    choose_popup(qtbot, monkeypatch, action_named(action_name), replace_source)
    widget.track_layer.track_item_context_menu_requested.emit(
        "builtin.media_clips", {"kind": "media_clip", **clip}, QPoint()
    )
    assert not dispatched
    assert warnings


@pytest.mark.parametrize("action_name,expected", [
    ("goToTimelineClipStartAction", "go"),
    ("removeMediaClipAction", "remove"),
    ("clearTimelineMediaAction", "clear"),
])
def test_clip_popup_commands_reach_capture_once(timeline, qtbot, monkeypatch, action_name, expected):
    widget, manager = timeline
    clip = manager.get_timeline_media_clips()[0]
    widget.set_current_frame(7)
    dispatched = []
    widget.go_to_frame_requested.connect(lambda frame: dispatched.append(("go", frame)))
    widget.timeline_clip_remove_requested.connect(lambda payload: dispatched.append(("remove", payload["clip_id"])))
    widget.timeline_media_clear_requested.connect(lambda: dispatched.append(("clear", None)))
    choose_popup(qtbot, monkeypatch, action_named(action_name))
    item, _, content_rect = widget.track_layer.track_layouts()[0]
    position = widget.track_layer._build_media_clip_item_rect(item.items[0], content_rect).center().toPoint()
    qtbot.mouseClick(widget.track_layer, Qt.MouseButton.RightButton, pos=position)
    # Right-click navigates to the hit before opening the menu. The chosen
    # command then emits once, including a second navigation for explicit Go.
    assert dispatched == [("go", clip["start_frame"]), (expected, {
        "go": clip["start_frame"], "remove": clip["clip_id"], "clear": None,
    }[expected])]


@pytest.mark.parametrize("surface", ["selection", "clip"])
def test_cancelled_popup_is_released(timeline, qtbot, monkeypatch, surface):
    widget, manager = timeline
    before = len(widget.findChildren(QMenu))

    def create_menu(parent):
        menu = QMenu(parent)
        QTimer.singleShot(0, menu.close)
        return menu

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", create_menu)
    for _ in range(3):
        if surface == "selection":
            selected = select(widget, 2, 3)
            widget.timeline_canvas.interval_selection_context_menu_requested.emit(
                {"selection_id": selected.selection_id, "is_active": True}, QPoint()
            )
        else:
            widget.track_layer.track_item_context_menu_requested.emit(
                "builtin.media_clips", {"kind": "media_clip", **manager.get_timeline_media_clips()[0]}, QPoint()
            )
    qtbot.waitUntil(lambda: len(widget.findChildren(QMenu)) == before)


def _attach_actions(menu):
    return {action.objectName(): action for action in menu.findChildren(QAction)
            if action.objectName().startswith(("attachImageToFrame_", "frameLayout_"))}


def test_clip_popup_attaches_an_image_file_only_to_an_image_file_frame(timeline, qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.domain.external_sources import SOURCE_KIND_IMAGE_FILE

    widget, manager = timeline
    seen, requested, wanted = [], [], ["attachImageToFrame_bottom"]
    widget.timeline_frame_image_attach_requested.connect(lambda frame, side: requested.append((frame, side)))
    widget.timeline_frame_layout_edit_requested.connect(lambda frame, edit: requested.append((frame, edit)))

    class ChoosingMenu(QMenu):
        def exec(self, *_args):
            actions = _attach_actions(self)
            seen.append(sorted(actions))
            return actions.get(wanted[0])

    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu", ChoosingMenu)
    folder_clip = manager.get_timeline_media_clips()[0]
    widget.track_layer.track_item_context_menu_requested.emit(
        "builtin.media_clips", {"kind": "media_clip", **folder_clip}, QPoint())
    assert seen == [[]] and requested == []  # a folder clip is not one image file

    paths = []
    for index in range(2):
        image = QImage(8, 6, QImage.Format.Format_RGB32)
        image.fill(QColor(200, 20 * index, 0))
        path = tmp_path / f"single-{index}.png"
        assert image.save(str(path))
        paths.append(str(path))
    specs = [MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FILE, path=path, frame_count=1, resolved_frame_paths=(path,))
             for path in paths]
    assert manager.set_external_media_sources(specs, 32, True, 0.8)
    widget.set_frame_count(manager.get_frame_count())
    second = manager.get_timeline_media_clips()[1]
    widget.track_layer.track_item_context_menu_requested.emit(
        "builtin.media_clips", {"kind": "media_clip", **second}, QPoint())
    assert seen[-1] == ["attachImageToFrame_bottom", "attachImageToFrame_pack", "attachImageToFrame_right",
                        "frameLayout_repack", "frameLayout_trim"]
    assert requested == [(1, "bottom")]
    # The images already attached to the frame are rearranged from the same menu.
    for name, expected in (("attachImageToFrame_pack", "pack"), ("frameLayout_repack", "repack"),
                           ("frameLayout_trim", "trim")):
        wanted[0] = name
        widget.track_layer.track_item_context_menu_requested.emit(
            "builtin.media_clips", {"kind": "media_clip", **second}, QPoint())
        assert requested[-1] == (1, expected)
