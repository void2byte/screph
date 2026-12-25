"""Playhead selection controls on the Capture timeline."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMenu, QSpinBox, QVBoxLayout, QWidget

from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


def _timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    timeline = CVAdvancedTimelineWidget(parent=window)
    layout.addWidget(timeline)
    editor = QLineEdit(window)
    layout.addWidget(editor)
    spin = QSpinBox(window)
    layout.addWidget(spin)
    canvas = QWidget(window)
    canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(canvas)
    timeline.set_frame_count(20)
    window.resize(1100, 420)
    window.show()
    qtbot.waitExposed(window)
    helper = timeline.frame_selection
    helper.refresh()
    return timeline, helper, editor, spin, canvas


def _ranges(timeline):
    return [
        (item.interval.normalized_start_frame, item.interval.normalized_end_frame)
        for item in timeline.get_interval_selection_snapshot().selections
    ]


def test_add_current_frame_is_idempotent_and_keeps_disjoint_ranges(
    qtbot, monkeypatch, tmp_path
):
    timeline, helper, _, _, _ = _timeline(qtbot, monkeypatch, tmp_path)
    try:
        timeline.set_current_frame(3)
        qtbot.mouseClick(timeline.selection_toolbar.add_frame_button, Qt.MouseButton.LeftButton)
        first = timeline.get_active_interval_selection()
        helper.add_current_frame()
        assert _ranges(timeline) == [(3, 3)]
        assert timeline.get_active_interval_selection().selection_id == first.selection_id

        timeline.set_current_frame(8)
        helper.add_current_frame()
        assert _ranges(timeline) == [(3, 3), (8, 8)]
        timeline.undo_interval_selection_change()
        assert _ranges(timeline) == [(3, 3)]
        timeline.redo_interval_selection_change()
        assert _ranges(timeline) == [(3, 3), (8, 8)]
        timeline.set_recording_state("recording")
        helper.refresh()
        assert not timeline.selection_toolbar.add_frame_button.isEnabled()
        assert not timeline.selection_toolbar.start_interval_action.isEnabled()
        timeline.set_recording_state("stopped")
        timeline.set_frame_count(0)
        helper.refresh()
        assert not timeline.selection_toolbar.add_frame_button.isEnabled()
        assert not timeline.selection_toolbar.start_interval_action.isEnabled()
    finally:
        timeline.cleanup()


def test_start_finish_preserves_earlier_interval_and_drops_stale_anchor(
    qtbot, monkeypatch, tmp_path
):
    timeline, helper, _, _, _ = _timeline(qtbot, monkeypatch, tmp_path)
    try:
        timeline.set_current_frame(2)
        helper.add_current_frame()
        timeline.set_current_frame(10)
        helper.start_interval()
        assert _ranges(timeline) == [(2, 2), (10, 10)]
        assert timeline.selection_toolbar.finish_interval_action.isEnabled()
        timeline.set_current_frame(6)
        helper.finish_interval()
        assert _ranges(timeline) == [(2, 2), (6, 10)]
        assert not timeline.selection_toolbar.finish_interval_action.isEnabled()
        timeline.undo_interval_selection_change()
        assert _ranges(timeline) == [(2, 2), (10, 10)]
        timeline.undo_interval_selection_change()
        assert _ranges(timeline) == [(2, 2)]
        timeline.redo_interval_selection_change()
        timeline.redo_interval_selection_change()
        assert _ranges(timeline) == [(2, 2), (6, 10)]

        timeline.set_current_frame(12)
        helper.start_interval()
        timeline._on_capture_timeline_revision_changed({"reason": "source_replaced"})
        timeline.set_current_frame(15)
        helper.finish_interval()
        assert _ranges(timeline) == [(2, 2), (6, 10), (12, 12)]
        assert not timeline.selection_toolbar.finish_interval_action.isEnabled()
    finally:
        timeline.cleanup()


def test_window_shortcuts_apply_from_canvas_but_ignore_editor(
    qtbot, monkeypatch, tmp_path
):
    timeline, helper, editor, spin, canvas = _timeline(qtbot, monkeypatch, tmp_path)
    try:
        timeline.set_current_frame(5)
        helper.set_window_shortcuts_enabled(True)
        timeline.window().activateWindow()
        canvas.setFocus()
        qtbot.waitUntil(
            lambda: canvas.hasFocus()
            and QApplication.activeWindow() is timeline.window()
        )
        assert not helper._shortcut_blocked()
        assert all(shortcut.isEnabled() for shortcut in helper._shortcuts)
        qtbot.keyClick(
            canvas, Qt.Key.Key_Space,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
        assert _ranges(timeline) == [(5, 5)]

        timeline.set_current_frame(11)
        qtbot.keyClick(
            canvas, Qt.Key.Key_Home,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        timeline.set_current_frame(14)
        qtbot.keyClick(
            canvas, Qt.Key.Key_End,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        assert _ranges(timeline) == [(5, 5), (11, 14)]

        timeline.set_current_frame(9)
        editor.setFocus()
        qtbot.waitUntil(lambda: editor.hasFocus())
        qtbot.keyClick(
            editor, Qt.Key.Key_Space,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
        assert _ranges(timeline) == [(5, 5), (11, 14)]

        spin.setFocus()
        qtbot.waitUntil(lambda: spin.hasFocus())
        qtbot.keyClick(
            spin, Qt.Key.Key_Space,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
        assert _ranges(timeline) == [(5, 5), (11, 14)]

        dialog = QDialog(timeline.window())
        qtbot.addWidget(dialog)
        dialog.setModal(False)
        dialog.show()
        qtbot.waitExposed(dialog)
        dialog.setFocus()
        qtbot.keyClick(
            dialog, Qt.Key.Key_Space,
            modifier=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
        assert _ranges(timeline) == [(5, 5), (11, 14)]
        dialog.close()
    finally:
        timeline.cleanup()


def _click(qtbot, timeline, frame, modifiers=Qt.KeyboardModifier.NoModifier, button=Qt.MouseButton.LeftButton):
    strip = timeline.timeline_canvas
    point = QPoint(round(strip._x_from_frame(frame)), round(strip._timeline_rect().center().y()))
    overlay = strip._native_selection_overlay
    if overlay is not None and overlay.isVisible() and overlay.mask().contains(overlay.mapFrom(strip, point)):
        target = overlay._plot_widget.viewport()   # the handles of the active interval lie over the strip
        qtbot.mouseClick(target, button, modifiers, target.mapFrom(strip, point))
    else:
        qtbot.mouseClick(strip, button, modifiers, point)


def test_ctrl_and_shift_select_frames_as_in_a_list_of_files(qtbot, monkeypatch, tmp_path):
    ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    timeline, helper, _, _, _ = _timeline(qtbot, monkeypatch, tmp_path)
    try:
        ranges = []   # what the sequences panel hears; it opens a frame of the range
        timeline.interval_selection_committed.connect(ranges.append)
        _click(qtbot, timeline, 3)
        assert timeline._state.current_frame == 3
        assert helper.spans() == []
        _click(qtbot, timeline, 7, ctrl)
        _click(qtbot, timeline, 12, ctrl)
        assert ranges == []
        assert helper.spans() == [(7, 7), (12, 12)]
        assert timeline._state.current_frame == 3   # choosing does not open frames
        _click(qtbot, timeline, 15, ctrl | shift)   # from the last chosen one
        assert helper.spans() == [(7, 7), (12, 15)]
        assert len(ranges) == 1
        _click(qtbot, timeline, 13, ctrl)           # the middle of the active interval
        assert helper.spans() == [(7, 7), (12, 12), (14, 15)]
        timeline.undo_interval_selection_change()
        assert helper.spans() == [(7, 7), (12, 15)]

        _click(qtbot, timeline, 5)                  # another current frame is a new anchor
        _click(qtbot, timeline, 9, shift)
        assert helper.spans() == [(5, 9)]
        _click(qtbot, timeline, 2, shift)
        assert helper.spans() == [(2, 5)]
        _click(qtbot, timeline, 4)                  # a plain click inside the interval opens the frame
        assert timeline._state.current_frame == 4
        assert helper.spans() == [(2, 5)]
    finally:
        timeline.cleanup()


def test_a_menu_is_about_the_frame_under_the_pointer_or_its_whole_selection(qtbot, monkeypatch, tmp_path):
    timeline, helper, _, _, _ = _timeline(qtbot, monkeypatch, tmp_path)
    menus = []
    monkeypatch.setattr("screen_selector.cv.timeline.widget.add_message_action",
                        lambda menu, widget, references: menus.append(references))
    monkeypatch.setattr("screen_selector.cv.timeline.widget.QMenu",
                        type("SilentMenu", (QMenu,), {"exec": lambda self, *_: None}))
    try:
        for frame in (6, 7, 12):
            _click(qtbot, timeline, frame, Qt.KeyboardModifier.ControlModifier)
        _click(qtbot, timeline, 13, button=Qt.MouseButton.RightButton)   # beside the active interval
        assert timeline._state.current_frame == 13
        assert menus == [[{"start_frame": 13, "end_frame": 13}]]
        _click(qtbot, timeline, 6, button=Qt.MouseButton.RightButton)
        assert timeline._state.current_frame == 6
        assert menus[1:] == [[{"start_frame": 6, "end_frame": 7}, {"start_frame": 12, "end_frame": 12}]]
        assert helper.references(12, 12) == menus[1]
        assert helper.references(12, 13) == [{"start_frame": 12, "end_frame": 13}]
    finally:
        timeline.cleanup()
