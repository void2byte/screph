from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.selection.models import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.selection_list_editor import TimelineSelectionListEditor


_APP = QApplication.instance() or QApplication([])


def _snapshot(*, tags=(), label="Segment", note="note") -> TimelineSelectionSnapshot:
    selection = TimelineIntervalSelection(
        interval=TimelineInterval(2, 6),
        is_draft=False,
        source="timeline",
        selection_id="sel_001",
        label=label,
        tags=tuple(tags),
        note=note,
    )
    return TimelineSelectionSnapshot(
        selections=(selection,),
        active=selection,
    )


def test_selection_list_editor_shows_current_dataset_split_state():
    editor = TimelineSelectionListEditor()
    editor.set_snapshot(_snapshot(tags=("train", "review")))

    assert editor.split_status_label.text() == "Текущий split: Train"
    assert editor.train_button.isChecked()
    assert not editor.val_button.isChecked()
    assert not editor.test_button.isChecked()
    assert not editor.clear_split_button.isChecked()


def test_selection_list_editor_auto_applies_metadata_after_edit():
    editor = TimelineSelectionListEditor()
    editor.set_snapshot(_snapshot())
    updates = []
    editor.metadata_update_requested.connect(
        lambda selection_id, label, tags, note: updates.append(
            (selection_id, label, tuple(tags), note)
        )
    )

    editor.label_edit.setText("Refined Segment")
    QTest.qWait(350)

    assert updates == [("sel_001", "Refined Segment", (), "note")]


def test_selection_list_editor_updates_split_buttons_immediately_after_click():
    editor = TimelineSelectionListEditor()
    editor.set_snapshot(_snapshot(tags=("val",)))
    requested = []
    editor.dataset_split_requested.connect(
        lambda selection_id, split: requested.append((selection_id, split))
    )

    editor.test_button.click()

    assert requested == [("sel_001", "test")]
    assert editor.split_status_label.text() == "Текущий split: Test"
    assert editor.test_button.isChecked()
    assert not editor.val_button.isChecked()


def test_selection_list_editor_exposes_undo_redo_buttons_and_state():
    editor = TimelineSelectionListEditor()
    triggered = []
    editor.undo_requested.connect(lambda: triggered.append("undo"))
    editor.redo_requested.connect(lambda: triggered.append("redo"))

    editor.set_history_state(True, False)
    editor.undo_button.click()
    editor.redo_button.click()

    assert editor.undo_button.text() == "Отменить"
    assert editor.redo_button.text() == "Повторить"
    assert editor.undo_button.isEnabled()
    assert not editor.redo_button.isEnabled()
    assert triggered == ["undo"]


@pytest.mark.parametrize(
    ("field", "text", "expected_label", "expected_tags"),
    [
        ("label_edit", "Renamed", "Renamed", ()),
        ("tags_edit", "review, train", "Segment", ("review", "train")),
    ],
)
def test_switching_interval_flushes_pending_metadata_to_previous_interval(
    qtbot, field, text, expected_label, expected_tags
):
    editor = TimelineSelectionListEditor()
    qtbot.addWidget(editor)
    first = _snapshot().active
    second = replace(first, selection_id="sel_002", label="Second", note="other")
    selections = {first.selection_id: first, second.selection_id: second}
    active_id = first.selection_id
    events = []

    def refresh():
        editor.set_snapshot(TimelineSelectionSnapshot(
            selections=tuple(selections.values()), active=selections[active_id]
        ))

    def update_metadata(selection_id, label, tags, note):
        selections[selection_id] = replace(
            selections[selection_id], label=label, tags=tuple(tags), note=note
        )
        events.append(("metadata", selection_id))
        # The real coordinator synchronously refreshes the editor after a commit.
        refresh()

    def activate(selection_id):
        nonlocal active_id
        active_id = selection_id
        events.append(("active", selection_id))
        refresh()

    editor.metadata_update_requested.connect(update_metadata)
    editor.active_selection_requested.connect(activate)
    refresh()
    editor._auto_apply_timer.setInterval(60_000)
    editor.resize(500, 400)
    editor.show()
    control = getattr(editor, field)
    control.setFocus()
    control.selectAll()
    qtbot.keyClicks(control, text)
    assert editor._auto_apply_timer.isActive()
    position = editor.list_widget.visualItemRect(editor.list_widget.item(1)).center()
    qtbot.mouseClick(editor.list_widget.viewport(), Qt.MouseButton.LeftButton, pos=position)

    assert events == [("metadata", first.selection_id), ("active", second.selection_id)]
    assert selections[first.selection_id].label == expected_label
    assert selections[first.selection_id].tags == expected_tags
    assert selections[second.selection_id] == second
    assert editor.label_edit.text() == "Second"
    assert not editor._auto_apply_timer.isActive()
