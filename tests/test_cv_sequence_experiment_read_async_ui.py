"""Bounded Qt experiment reading stays responsive and revokes late results."""

from dataclasses import dataclass, replace
from threading import Event, get_ident

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QTableWidgetItem
from shiboken6 import isValid

from screen_selector.cv.sequences.contracts import (
    SequenceExperimentReadPresentation, SequencePresentationStatus,
)
from screen_selector.cv.sequences.ui import experiment_read_worker
from test_cv_sequence_experiment_read_ui import _saved_read
from test_cv_sequence_workspace_ui import _PresentationQuery, _workspace


@dataclass(frozen=True)
class _Request:
    request_id: str
    live_context_digest: str


def _install_model(monkeypatch, widget):
    model = widget._view_model
    state = {"snapshot": widget.snapshot, "request": None, "completed": []}
    gui_thread = get_ident()

    def prepare(experiment_id):
        assert get_ident() == gui_thread
        request = _Request(experiment_id, state["snapshot"].context.digest)
        state["request"] = request
        state["snapshot"] = replace(state["snapshot"], experiment_read=SequenceExperimentReadPresentation(
            experiment_id, SequencePresentationStatus.LOADING,
        ))
        return request

    def complete(request_id, result=None, error="", cancelled=False):
        assert get_ident() == gui_thread
        state["completed"].append(request_id)
        assert state["request"].request_id == request_id
        state["request"] = None
        read = (SequenceExperimentReadPresentation(request_id, SequencePresentationStatus.CANCELLED)
                if cancelled else SequenceExperimentReadPresentation(
                    request_id, SequencePresentationStatus.UNAVAILABLE, message=error,
                ) if error else result)
        state["snapshot"] = replace(state["snapshot"], experiment_read=read)
        return state["snapshot"]

    def clear():
        state["request"] = None
        state["snapshot"] = replace(state["snapshot"], experiment_read=None)
        return state["snapshot"]

    def cancel():
        state["request"] = None
        read = state["snapshot"].experiment_read
        state["snapshot"] = replace(state["snapshot"], experiment_read=SequenceExperimentReadPresentation(
            read.experiment_id, SequencePresentationStatus.CANCELLED,
        ))
        return state["snapshot"]

    monkeypatch.setattr(model, "prepare_saved_experiment_read", prepare)
    monkeypatch.setattr(model, "complete_saved_experiment_read", complete)
    monkeypatch.setattr(model, "clear_saved_experiment", clear)
    monkeypatch.setattr(model, "cancel_saved_experiment_read", cancel)
    monkeypatch.setattr(model, "select_run", lambda _run_id: clear())
    monkeypatch.setattr(model, "snapshot", lambda: state["snapshot"])
    return state


def _activate(widget, experiment_id):
    item = QTableWidgetItem(experiment_id)
    item.setData(Qt.ItemDataRole.UserRole, experiment_id)
    widget.experiment_table.setRowCount(1)
    widget.experiment_table.setItem(0, 0, item)
    widget.experiment_table.cellDoubleClicked.emit(0, 0)


def test_delayed_read_keeps_heartbeat_and_keyboard_working(qtbot, monkeypatch):
    widget, _ = _workspace(qtbot, run_query=_PresentationQuery())
    state = _install_model(monkeypatch, widget)
    started, release = Event(), Event()
    gui_thread = get_ident()

    def read(request, cancelled):
        assert get_ident() != gui_thread
        started.set()
        assert release.wait(5)
        return replace(_saved_read(), experiment_id=request.request_id)

    monkeypatch.setattr(experiment_read_worker, "read_saved_experiment_file", read)
    editor = QLineEdit()
    qtbot.addWidget(editor)
    editor.show()
    ticks = []
    timer = QTimer(editor)
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start()
    _activate(widget, "first")
    try:
        qtbot.waitUntil(started.is_set)
        assert widget.snapshot.experiment_read.status is SequencePresentationStatus.LOADING
        assert widget.experiment_read_cancel_button.isEnabled()
        assert widget.experiment_read_clear_button.isEnabled()
        editor.setFocus()
        qtbot.keyClicks(editor, "still responsive")
        qtbot.waitUntil(lambda: len(ticks) >= 3)
        assert editor.text() == "still responsive"
        assert state["completed"] == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: widget.snapshot.experiment_read.status is SequencePresentationStatus.READY)
    assert state["completed"] == ["first"]
    assert not widget.experiment_read_cancel_button.isEnabled()
    assert widget.experiment_read_parameters.item(1, 2).text() == "3"


def test_replacement_has_one_active_and_only_newest_pending(qtbot, monkeypatch):
    widget, _ = _workspace(qtbot, run_query=_PresentationQuery())
    state = _install_model(monkeypatch, widget)
    started, release = Event(), Event()
    calls = []
    events = []

    def read(request, cancelled):
        calls.append(request.request_id)
        events.append(cancelled)
        if request.request_id == "first":
            started.set()
            assert release.wait(5)  # Deliberately returns stale data after revocation.
        return replace(_saved_read(), experiment_id=request.request_id)

    monkeypatch.setattr(experiment_read_worker, "read_saved_experiment_file", read)
    _activate(widget, "first")
    try:
        qtbot.waitUntil(started.is_set)
        _activate(widget, "discarded")
        discarded = widget._experiment_read_pending[1]
        _activate(widget, "newest")
        assert events[0].is_set()
        assert discarded.is_set()
        assert calls == ["first"]
        assert widget._experiment_read_pending[0].request_id == "newest"
        assert widget.snapshot.experiment_read.experiment_id == "newest"
    finally:
        release.set()
    qtbot.waitUntil(lambda: widget.snapshot.experiment_read.status is SequencePresentationStatus.READY)
    assert calls == ["first", "newest"]
    assert state["completed"] == ["newest"]
    assert widget.snapshot.experiment_read.experiment_id == "newest"


@pytest.mark.parametrize("action", ["cancel", "clear", "context", "context_digest", "live_run", "close", "delete"])
def test_cancellation_and_teardown_never_publish_late_data(qtbot, monkeypatch, action):
    widget, _ = _workspace(qtbot, run_query=_PresentationQuery())
    state = _install_model(monkeypatch, widget)
    started, release, finished = Event(), Event(), Event()
    events = []

    def read(request, cancelled):
        events.append(cancelled)
        started.set()
        try:
            assert release.wait(5)
            return replace(_saved_read(), experiment_id=request.request_id)
        finally:
            finished.set()

    monkeypatch.setattr(experiment_read_worker, "read_saved_experiment_file", read)
    _activate(widget, "first")
    try:
        qtbot.waitUntil(started.is_set)
        if action == "cancel":
            widget.experiment_read_cancel_button.click()
            assert widget.snapshot.experiment_read.status is SequencePresentationStatus.CANCELLED
            assert not widget.experiment_read_cancel_button.isEnabled()
            assert all(not p.boolean_lanes for p in widget.experiment_read_plots.values())
            widget.experiment_read_cancel_button.setText("old label")
            widget.retranslate_ui()
            assert widget.experiment_read_cancel_button.text() != "old label"
        elif action == "clear":
            widget.experiment_read_clear_button.click()
            assert widget.experiment_read_panel.isHidden()
        elif action == "context":
            widget._render_invalidated_context()
            assert widget.experiment_read_panel.isHidden()
        elif action == "context_digest":
            current = widget.snapshot
            changed = replace(current, context=replace(
                current.context, project_revision=current.context.project_revision + 1,
            ))
            widget._render(changed)
        elif action == "live_run":
            widget.select_run(widget.snapshot.selected_run_id)
            assert widget.experiment_read_panel.isHidden()
        elif action == "close":
            widget.close()
        else:
            widget.deleteLater()
            qtbot.waitUntil(lambda: not isValid(widget))
        assert events[0].is_set()
    finally:
        release.set()
    qtbot.waitUntil(finished.is_set)
    if action != "delete":
        qtbot.waitUntil(lambda: widget._experiment_read_active is None)
    # Qt disconnects a deleted receiver; other paths revoke before completion.
    assert state["completed"] == []


def test_worker_error_is_explicit_and_releases_slot(qtbot, monkeypatch):
    widget, _ = _workspace(qtbot, run_query=_PresentationQuery())
    state = _install_model(monkeypatch, widget)

    def fail(request, cancelled):
        raise ValueError("artifact_hash_mismatch")

    monkeypatch.setattr(experiment_read_worker, "read_saved_experiment_file", fail)
    _activate(widget, "broken")
    qtbot.waitUntil(lambda: widget.snapshot.experiment_read.status is SequencePresentationStatus.UNAVAILABLE)
    assert "artifact_hash_mismatch" in widget.experiment_read_status.text()
    assert state["completed"] == ["broken"]
    assert widget._experiment_read_active is None
    assert not widget.experiment_read_cancel_button.isEnabled()
