from contextlib import nullcontext
from dataclasses import asdict
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from screen_selector.cv.timeline import presentation_controller as controller_module
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.presentation_controller import TimelinePresentationController
from screen_selector.cv.timeline.presentation_toolbar import TimelinePresentationToolbar
from screen_selector.cv.timeline.settings import (TimelineModuleSettings, TimelineSettingsError,
    load_timeline_settings_strict, save_timeline_settings, update_timeline_settings, validate_timeline_settings)
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from screen_selector.cv.timeline.track_preferences import TimelineTrackPreferences
from screen_selector.cv.timeline.tracks.models import TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice


class _History:
    def track_write(self, *args, **kwargs):
        return nullcontext()


def _slices():
    return [TimelineTrackSlice(TimelineTrackDescriptor(track_id, title, height=48),
            tuple(TimelineTrackItem(frame, frame, "#3b82f6", anchor_frame=frame) for frame in frames))
            for track_id, title, frames in (("actions", "Действия", (3, 25, 80)),
                                          ("results", "Результаты", (10, 40, 200)))]


class _Host(QWidget):
    warning_emitted = Signal(str)

    def __init__(self):
        super().__init__()
        self._cleanup_started = False
        self._recording_state = "stopped"
        self._state = SimpleNamespace(frame_count=300, current_frame=25, can_scrub=True)
        self.header_bar = SimpleNamespace(presentation_toolbar=TimelinePresentationToolbar(self))
        self.timeline_canvas = TimelineNavigationStrip(parent=self)
        self.track_layer = TimelineTrackLayer(self)
        self.timeline_canvas.set_frame_count(300)
        self.timeline_canvas.set_visible_range(20, 50)
        self.compact = self.hover = self.expanded = None
        self.requested = []
        layout = QVBoxLayout(self)
        layout.addWidget(self.header_bar.presentation_toolbar)
        layout.addWidget(self.timeline_canvas)
        layout.addWidget(self.track_layer)

    @property
    def frame_projection(self):
        return TimelineFrameProjection(self._state.frame_count)

    def set_compact_mode(self, value):
        self.compact = value

    def set_hover_expansion_enabled(self, value):
        self.hover = value

    def set_hover_expanded(self, value):
        self.expanded = value

    def set_live_hover_preview(self, value):
        self._live_hover_preview = value

    def set_hover_popup_preview(self, value):
        self._hover_popup_preview = value

    def set_thumbnail_markup_enabled(self, value):
        self._thumbnail_markup = value

    def has_thumbnail_markup_source(self):
        return True

    def _invalidate_track_slice_cache(self, reason):
        self.invalidation = reason

    def _refresh_ui(self):
        self.track_layer.set_track_slices(self.presentation_controller.project_tracks(_slices()))
        self.presentation_controller.refresh()

    def timeline_marker_frames(self, track_id):
        return next((tuple(item.anchor_frame for item in track.items) for track in _slices()
                     if track.descriptor.track_id == track_id), ())

    def _on_canvas_go_to_frame_requested(self, frame):
        if self._state.can_scrub and self._recording_state not in {"starting", "recording"}:
            self.requested.append(frame)
            self._state.current_frame = frame


@pytest.fixture
def host(qtbot, monkeypatch, tmp_path):
    path = tmp_path / "timeline.json"
    monkeypatch.setattr(controller_module, "update_timeline_settings",
                        lambda transform: update_timeline_settings(transform, path, history=_History()))
    value = _Host()
    qtbot.addWidget(value)
    value.settings_path = path
    value.presentation_controller = TimelinePresentationController(value, TimelineModuleSettings())
    value._refresh_ui()
    value.presentation_controller.apply_settings(value.presentation_controller.settings)
    value.resize(780, 260)
    value.show()
    yield value
    value.presentation_controller.cleanup()


def test_modes_and_tool_round_trip_without_overwriting_other_owner_fields(host):
    controller = host.presentation_controller
    for mode, compact, hover, expanded in (("compact", True, False, False),
                                           ("expanded", False, False, True),
                                           ("on_hover", True, True, True)):
        controller.set_presentation_mode(mode)
        assert (host.compact, host.hover) == (compact, hover)
        if mode != "on_hover":
            assert host.expanded == expanded
        assert load_timeline_settings_strict(host.settings_path).presentation_mode == mode
    controller.set_interaction_tool("navigation")
    assert host.timeline_canvas._interaction_tool == "navigation"
    assert load_timeline_settings_strict(host.settings_path).interaction_tool == "navigation"


def test_track_profile_save_apply_delete_persists_and_projects(host):
    controller = host.presentation_controller
    controller.save_track_profile("Review", ["results", "actions"], ["actions"])
    assert [track.descriptor.track_id for track in host.track_layer._track_slices] == ["results"]
    controller.set_track_layout(["actions", "results"], [])
    controller.apply_track_profile("Review")
    saved = load_timeline_settings_strict(host.settings_path)
    assert saved.active_track_profile == "Review" and saved.hidden_tracks == ["actions"]
    controller.delete_track_profile("Review")
    saved = load_timeline_settings_strict(host.settings_path)
    assert saved.track_profiles == {} and saved.active_track_profile == ""
    assert saved.hidden_tracks == ["actions"]


def test_profile_editor_uses_draft_until_apply_and_reorders_with_buttons(host, qtbot):
    dialog = TimelineTrackPreferences(host.presentation_controller, host)
    qtbot.addWidget(dialog)
    dialog.tracks.setCurrentRow(1)
    qtbot.mouseClick(dialog.up, Qt.MouseButton.LeftButton)
    dialog.tracks.item(1).setCheckState(Qt.CheckState.Unchecked)
    assert host.presentation_controller.settings.hidden_tracks == []
    dialog._apply_layout()
    assert host.presentation_controller.settings.track_order == ["results", "actions"]
    assert host.presentation_controller.settings.hidden_tracks == ["actions"]


def test_selected_header_and_marker_shortcuts_include_offscreen_frames(host, qtbot):
    controller = host.presentation_controller
    controller.jump_marker(1)
    assert host.requested == [80]
    controller.jump_marker(-1)
    assert host.requested == [80, 25]
    layouts = host.track_layer.track_layouts()
    qtbot.mouseClick(host.track_layer, Qt.MouseButton.LeftButton,
                     pos=QPoint(8, int(layouts[1][1].center().y())))
    assert host.track_layer.selected_track_id == "results"
    assert host.requested == [80, 25]
    qtbot.keyClick(host.track_layer, Qt.Key.Key_M, Qt.KeyboardModifier.ShiftModifier)
    assert host.requested[-1] == 40
    qtbot.keyClick(host.track_layer, Qt.Key.Key_M,
                   Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert host.requested[-1] == 10
    host._recording_state = "recording"
    controller.refresh()
    assert not host.header_bar.presentation_toolbar.next_marker.isEnabled()
    qtbot.keyClick(host.track_layer, Qt.Key.Key_M, Qt.KeyboardModifier.ShiftModifier)
    assert host.requested[-1] == 10


def test_tool_keys_do_not_intercept_focused_editor(host, qtbot):
    editor = QLineEdit(host)
    editor.show()
    editor.setFocus()
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier)
    assert not host.presentation_controller.eventFilter(host.timeline_canvas, event)
    assert host.presentation_controller.settings.interaction_tool == "selection"


def test_hand_drag_on_lane_uses_canvas_viewport_and_keeps_headers_aligned(host, qtbot):
    host.track_layer.set_visible_range(20, 50)
    host.presentation_controller.set_interaction_tool("navigation")
    layer = host.track_layer
    qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=QPoint(350, 30))
    qtbot.mouseMove(layer, QPoint(200, 30))
    qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=QPoint(200, 30))
    assert host.timeline_canvas._effective_visible_range()[0] > 20
    assert host.requested == []
    host.resize(430, 260)
    QApplication.processEvents()
    assert host.timeline_canvas._timeline_rect().left() == layer.track_header_width()
    host.timeline_canvas.setFocus()
    qtbot.keyClick(host.timeline_canvas, Qt.Key.Key_H)
    assert host.presentation_controller.settings.interaction_tool == "navigation"
    qtbot.keyClick(host.timeline_canvas, Qt.Key.Key_V)
    assert host.presentation_controller.settings.interaction_tool == "selection"


def test_tool_keys_work_under_the_russian_layout(host, monkeypatch):
    from ui_common import keyboard_keys

    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "windows")
    for letter, virtual_key, tool in (("Р", 0x48, "navigation"), ("М", 0x56, "selection")):
        event = QKeyEvent(QEvent.Type.KeyPress, ord(letter), Qt.KeyboardModifier.NoModifier,
                          0, virtual_key, 0, letter.lower())
        assert host.presentation_controller.eventFilter(host.timeline_canvas, event)
        assert host.presentation_controller.settings.interaction_tool == tool


def _mouse(canvas, kind, x, y=28, modifiers=Qt.KeyboardModifier.NoModifier):
    point = QPointF(x, y)
    canvas.event(QMouseEvent(kind, point, point, Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, modifiers))


def test_hand_drag_pans_without_seeking_or_changing_selection(qtbot):
    canvas = TimelineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(320, 56)
    canvas.set_frame_count(300)
    canvas.set_visible_range(50, 149)
    canvas.set_interaction_tool("navigation")
    seeks, selections, clears = [], [], []
    canvas.go_to_frame_requested.connect(seeks.append)
    canvas.interval_selection_started.connect(lambda *args: selections.append(args))
    canvas.interval_selection_cleared.connect(lambda: clears.append(True))
    _mouse(canvas, QEvent.Type.MouseButtonPress, 180)
    _mouse(canvas, QEvent.Type.MouseMove, 100)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 100)
    assert canvas._effective_visible_range() == (77, 176)
    assert canvas.interaction_mode == canvas.INTERACTION_IDLE
    assert seeks == selections == clears == []


@pytest.mark.parametrize("ruler", [True, False])
def test_ruler_or_alt_drag_scrubs_without_selection(qtbot, ruler):
    canvas = TimelineNavigationStrip() if ruler else TimelineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(320, 60)
    canvas.set_frame_count(100)
    canvas.set_visible_range(0, 99)
    seeks, selections, boundaries = [], [], []
    canvas.go_to_frame_requested.connect(seeks.append)
    canvas.insertion_cursor_requested.connect(lambda gap, frame: boundaries.append((gap, frame)))
    canvas.interval_selection_started.connect(lambda *args: selections.append(args))
    modifier = Qt.KeyboardModifier.NoModifier if ruler else Qt.KeyboardModifier.AltModifier
    _mouse(canvas, QEvent.Type.MouseButtonPress, 40, 8 if ruler else 28, modifier)
    _mouse(canvas, QEvent.Type.MouseMove, 200, 8 if ruler else 28, modifier)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, 200, 8 if ruler else 28, modifier)
    if ruler:
        # The ruler names a place between frames; the frame left of it is shown.
        assert seeks == [] and len(boundaries) == 3 and boundaries[0][0] < boundaries[-1][0]
        assert all(gap == frame + 1 for gap, frame in boundaries)
    else:
        assert boundaries == [] and len(seeks) == 3 and seeks[0] < seeks[-1]
    assert selections == []


@pytest.mark.parametrize("patch", [{"presentation_mode": "bad"}, {"interaction_tool": "bad"},
    {"hidden_tracks": ["a", "a"]}, {"track_profiles": {"": {"order": [], "hidden": []}}},
    {"active_track_profile": "missing"}])
def test_invalid_presentation_preferences_fail_strictly(patch):
    with pytest.raises(TimelineSettingsError):
        validate_timeline_settings({**asdict(TimelineModuleSettings()), **patch})


def test_profile_store_size_guard_preserves_existing_file(tmp_path):
    path = tmp_path / "timeline.json"
    settings = TimelineModuleSettings()
    save_timeline_settings(settings, path, history=_History())
    before = path.read_bytes()
    ids = [str(index).zfill(160) for index in range(64)]
    settings.track_profiles = {str(index): {"order": ids, "hidden": ids} for index in range(24)}
    with pytest.raises(TimelineSettingsError, match="store_too_large"):
        save_timeline_settings(settings, path, history=_History())
    assert path.read_bytes() == before


def test_selection_details_list_height_tracks_rows_and_caps_at_six(qtbot):
    from screen_selector.cv.timeline.selection_list_editor import TimelineSelectionListEditor
    from screen_selector.cv.timeline.selection.models import (TimelineInterval,
        TimelineIntervalSelection, TimelineSelectionSnapshot)
    editor = TimelineSelectionListEditor()
    qtbot.addWidget(editor)
    selections = tuple(TimelineIntervalSelection(TimelineInterval(index, index),
                                                 selection_id=str(index)) for index in range(12))
    editor.set_snapshot(TimelineSelectionSnapshot(selections[:2], selections[0]))
    two_rows = editor.list_widget.height()
    editor.set_snapshot(TimelineSelectionSnapshot(selections[:6], selections[0]))
    six_rows = editor.list_widget.height()
    editor.set_snapshot(TimelineSelectionSnapshot(selections, selections[0]))
    assert editor.list_widget.height() == six_rows
    assert two_rows < six_rows
