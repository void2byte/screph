from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from screen_selector.cv.timeline.interval_controls import TimelinePlaybackScopePicker
from screen_selector.cv.timeline.selection_list_editor import TimelineSelectionListEditor
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
from screen_selector.cv.timeline.selection.controller import IntervalSelectionController


def _selection():
    return TimelineIntervalSelection(
        interval=TimelineInterval(2, 6), is_draft=False,
        source="timeline", selection_id="sel-one", label="One",
    )


def test_numeric_bounds_are_one_based_inclusive_and_emit_zero_based(qtbot):
    editor = TimelineSelectionListEditor()
    qtbot.addWidget(editor)
    editor.set_frame_count(20)
    selection = _selection()
    editor.set_snapshot(TimelineSelectionSnapshot(selections=(selection,), active=selection))
    bounds = editor.bounds_editor
    assert bounds.start_spin.value() == 3
    assert bounds.end_spin.value() == 7
    assert bounds.count_label.text().endswith("5")
    updates = []
    editor.interval_bounds_requested.connect(lambda *args: updates.append(args))
    editor.show()
    bounds.start_spin.setFocus()
    bounds.start_spin.selectAll()
    qtbot.keyClicks(bounds.start_spin, "5")
    qtbot.keyClick(bounds.start_spin, Qt.Key.Key_Return)
    assert updates == [(selection.selection_id, 4, 6)]
    assert bounds.count_label.text().endswith("3")


def test_numeric_crossed_bounds_move_other_endpoint_and_respect_source_limit(qtbot):
    editor = TimelineSelectionListEditor()
    qtbot.addWidget(editor)
    editor.set_frame_count(10)
    selection = _selection()
    editor.set_snapshot(TimelineSelectionSnapshot(selections=(selection,), active=selection))
    bounds = editor.bounds_editor
    bounds.start_spin.setValue(9)
    assert bounds.end_spin.value() == 9
    assert bounds.count_label.text().endswith("1")
    bounds.end_spin.setValue(4)
    assert bounds.start_spin.value() == 4
    bounds.end_spin.setValue(500)
    assert bounds.end_spin.value() == 10
    editor.set_snapshot(None)
    assert not bounds.isEnabled()
    assert bounds.count_label.text().endswith("0")


def test_repeated_snapshot_keeps_pending_numeric_bounds_and_old_owner(qtbot):
    editor = TimelineSelectionListEditor()
    qtbot.addWidget(editor)
    editor.set_frame_count(20)
    selection = _selection()
    snapshot = TimelineSelectionSnapshot(selections=(selection,), active=selection)
    editor.set_snapshot(snapshot)
    bounds = editor.bounds_editor
    bounds.start_spin.setValue(5)
    editor.set_snapshot(snapshot)
    assert bounds.start_spin.value() == 5
    emitted = []
    editor.interval_bounds_requested.connect(lambda *args: emitted.append(args))
    bounds._commit_bounds()
    assert emitted == [(selection.selection_id, 4, 6)]
    other = replace(selection, selection_id="other", interval=TimelineInterval(8, 9))
    editor.set_snapshot(TimelineSelectionSnapshot(selections=(other,), active=other))
    assert bounds.start_spin.value() == 9
    assert bounds.end_spin.value() == 10


def test_exact_bounds_preserve_id_metadata_and_history(qapp):
    controller = IntervalSelectionController()
    selection = _selection()
    original = TimelineSelectionSnapshot(selections=(selection,), active=selection)
    controller.restore_snapshot(original)
    edited = controller.update_interval_bounds(selection.selection_id, 4, 9)
    assert edited.active == replace(selection, interval=TimelineInterval(4, 9))
    assert controller.undo() == original
    assert controller.redo() == edited
    assert controller.update_interval_bounds("stale-id", 1, 2) == edited
    with pytest.raises(ValueError):
        controller.update_interval_bounds(selection.selection_id, 9, 4)


def test_playback_scope_picker_has_stable_modes_and_translates_without_changing_mode(qtbot):
    picker = TimelinePlaybackScopePicker()
    changes = []
    picker.scope_changed.connect(changes.append)
    assert picker.mode == "whole"
    picker.set_mode("selected")
    picker.retranslate_ui()
    assert picker.mode == "selected"
    assert changes == ["selected"]
    # The choices are menu actions of one exclusive group, named for tests.
    assert [action.objectName() for action in picker.actions.values()] == [
        "timelinePlaybackScope_whole", "timelinePlaybackScope_active", "timelinePlaybackScope_selected"]
    assert picker.group.isExclusive() and picker.actions["selected"].isChecked()
    assert all(action.text() for action in picker.actions.values())
    picker.actions["active"].trigger()
    assert picker.mode == "active" and changes == ["selected", "active"]
    with pytest.raises(ValueError):
        picker.set_mode("unknown")
