"""Controlled Qt presentation checks; no provider, model or Desktop calls."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QLabel, QMenu, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from ai_agent.ui.subagents import SubagentsPanel
from ui_common.agents_stop import StopAllAgentsButton


class Workspace(QWidget):
    conversation_changed = Signal(str)


class Child(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self.close_calls = 0
        self.views = SimpleNamespace()
        self.views.stop_all_button = StopAllAgentsButton(self)
        layout = QVBoxLayout(self)
        for name in ("history_panel", "conversation_controls", "llm_model_selector", "codex_desktop_btn",
                     "reopen_codex_btn", "task_mode_combo", "composer_frame"):
            widget = QWidget(self)
            widget.setObjectName(name)
            setattr(self.views, name, widget)
            layout.addWidget(widget)
        self.views.composer_menu = QMenu(self)
        self.views.offer_compact = lambda _available: None
        self.views.decisions = SimpleNamespace(offer_explanation=lambda _offered: None)
        self.views.conversation_controls.set_displayed = self.views.conversation_controls.setVisible
        self.views.conversation_controls.options_menu = QMenu(self)
        self.views.composer_menu.addMenu(self.views.conversation_controls.options_menu)
        self.review = QPushButton("Review owner proposal", self)
        self.review.setObjectName("controlledChildReview")
        layout.addWidget(self.review)
        self.transcript = QLabel("Full child transcript", self)
        layout.addWidget(self.transcript)

    def closeEvent(self, event):
        self.close_calls += 1
        super().closeEvent(event)


class Coordinator(QObject):
    changed = Signal()

    def __init__(self, workspace, children):
        super().__init__()
        self.workspace = workspace
        self.children = children
        self.rows = [{"operation_id": key, "session_id": "private-child-" + key,
                      "label": "Task " + key, "state": "running", "terminal": False,
                      "cleanup_complete": False} for key in children]
        self.opened = []
        self.cancelled = []
        self.released = []

    def subagents(self, parent):
        assert parent is self.workspace
        return [dict(row) for row in self.rows]

    def open_child(self, parent, operation_id):
        assert parent is self.workspace
        self.opened.append(operation_id)
        return self.children[operation_id]

    def cancel_child(self, parent, operation_id):
        assert parent is self.workspace
        self.cancelled.append(operation_id)
        next(row for row in self.rows if row["operation_id"] == operation_id)["state"] = "cancelling"
        self.changed.emit()
        return {"state": "cancelling", "cleanup_complete": False}

    def release_child(self, parent, operation_id):
        assert parent is self.workspace
        self.released.append(operation_id)


@pytest.fixture
def surface(qtbot):
    workspace = Workspace()
    qtbot.addWidget(workspace)
    workspace.resize(960, 720)
    layout = QVBoxLayout(workspace)
    children = {"one": Child(), "two": Child()}
    for child in children.values():
        qtbot.addWidget(child)
    coordinator = Coordinator(workspace, children)
    panel = SubagentsPanel(workspace, coordinator=coordinator)
    layout.addWidget(panel)
    workspace.show()
    yield workspace, panel, coordinator, children
    if isValid(panel):
        panel.detach_views()


def test_parent_rows_open_embedded_review_without_history_and_stop_exact_child(surface, qtbot):
    workspace, panel, service, children = surface
    service.rows[0]["label"] = "<b>Untrusted name</b>"
    service.rows[1].update(state="completed", terminal=True, cleanup_complete=True)
    service.changed.emit()
    first, second = panel._rows["one"], panel._rows["two"]
    assert first.label.text() == "<b>Untrusted name</b>"
    assert first.label.textFormat() == Qt.TextFormat.PlainText
    assert first.stop.isEnabled() and not second.stop.isEnabled()
    qtbot.mouseClick(first.open, Qt.MouseButton.LeftButton)
    child = children["one"]
    assert service.opened == ["one"]
    assert panel.detail.isVisible() and panel.detail.parentWidget() is workspace
    assert child.parentWidget() is panel.detail.host and not child.isWindow()
    assert child.transcript.isVisible() and child.review.isVisible()
    reviewed = []
    child.review.clicked.connect(lambda: reviewed.append("same-owner-review"))
    qtbot.mouseClick(child.review, Qt.MouseButton.LeftButton)
    assert reviewed == ["same-owner-review"]
    assert child.views.history_panel.isHidden() and child.views.conversation_controls.isHidden()
    assert child.views.llm_model_selector.isHidden()
    assert child.views.composer_frame.isHidden()
    assert child.views.conversation_controls.options_menu.menuAction() not in child.views.composer_menu.actions()
    qtbot.mouseClick(first.stop, Qt.MouseButton.LeftButton)
    assert service.cancelled == ["one"] and not first.stop.isEnabled()
    assert children["one"].close_calls == children["two"].close_calls == 0


def test_viewer_close_keeps_running_owner_and_reuses_single_parent_detail(surface, qtbot):
    workspace, panel, service, children = surface
    child = children["one"]
    panel.open_child("one")
    dialog = panel.detail
    dialog.reject()
    assert not dialog.isVisible() and child.parentWidget() is None and child.isWindow()
    assert child.isHidden() and child.close_calls == 0 and service.cancelled == []
    assert service.released == ["one"]
    panel.open_child("one")
    assert panel.detail is dialog and child.parentWidget() is dialog.host
    # Switching viewers detaches the previous live technical owner.
    panel.open_child("two")
    assert child.parentWidget() is None and child.isHidden() and child.close_calls == 0
    assert children["two"].parentWidget() is dialog.host
    assert service.released == ["one", "one"]
    workspace.close()
    assert children["two"].parentWidget() is None and not dialog.isVisible()
    assert service.released == ["one", "one", "two"]
    service.rows[0]["state"] = "awaiting_confirmation"
    service.changed.emit()
    assert not dialog.isVisible()  # Late callbacks cannot reopen a closed parent.
    assert service.cancelled == []  # Root Stop owns execution cancellation.


def test_review_transition_opens_parent_detail_once_and_language_change_retranslates(surface, qtbot, monkeypatch):
    _, panel, service, children = surface
    service.rows[0]["state"] = "awaiting_confirmation"
    service.changed.emit()
    assert panel.detail.isVisible() and children["one"].parentWidget() is panel.detail.host
    panel.detail.reject()
    service.changed.emit()
    assert not panel.detail.isVisible()
    service.rows[0]["state"] = "running"
    service.changed.emit()
    service.rows[0]["state"] = "awaiting_user_input"
    service.changed.emit()
    assert panel.detail.isVisible() and service.opened == ["one", "one"]
    monkeypatch.setattr(SubagentsPanel, "tr", lambda self, text: "translated: " + text)
    QCoreApplication.sendEvent(panel, QEvent(QEvent.Type.LanguageChange))
    assert panel.title.text() == "translated: Субагенты"
    assert panel._rows["one"].open.text() == "translated: Переписка"
    assert panel._rows["one"].status.text() == "translated: Ожидает ответа"
    assert panel._rows["one"].stop.accessibleName().startswith("translated: ")


def test_parent_deletion_detaches_child_before_qt_deletes_viewer(qtbot):
    # This test deliberately destroys its parent, so it owns that deletion
    # rather than registering an already deleted wrapper for qtbot.close().
    workspace = Workspace()
    child = Child()
    qtbot.addWidget(child)
    service = Coordinator(workspace, {"one": child})
    panel = SubagentsPanel(workspace, coordinator=service)
    QVBoxLayout(workspace).addWidget(panel)
    workspace.show()
    panel.open_child("one")
    workspace.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(workspace) and not isValid(panel)
    assert isValid(child) and child.parentWidget() is None and child.close_calls == 0
    assert service.cancelled == []
    service.changed.emit()  # QObject receiver disconnected on deletion.


def test_panel_deletion_releases_view_without_deleting_technical_owner(surface, qtbot):
    workspace, panel, service, children = surface
    child = children["one"]
    panel.open_child("one")
    detail = panel.detail
    panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert isValid(workspace) and not isValid(panel) and not isValid(detail)
    assert isValid(child) and child.parentWidget() is None and child.close_calls == 0
    service.changed.emit()
    assert not service.cancelled


def test_long_child_history_scrolls_without_displacing_parent_composer(surface, qtbot):
    workspace, panel, service, _ = surface
    for number in range(126):
        service.rows.append({"operation_id": f"history-{number}", "session_id": f"private-{number}",
                             "label": f"Historical child {number}", "state": "completed",
                             "terminal": True, "cleanup_complete": True})
    composer = QPushButton("Parent composer", workspace)
    workspace.layout().addWidget(composer)
    service.changed.emit()
    qtbot.waitUntil(lambda: panel.scroll.verticalScrollBar().maximum() > 0)
    assert len(panel._rows) == 128
    assert panel.scroll.height() <= panel.scroll.maximumHeight()
    assert panel.height() < workspace.height() // 2
    assert composer.isVisible() and composer.geometry().bottom() <= workspace.height()


def test_completed_child_detail_clears_when_parent_conversation_changes(surface, qtbot):
    workspace, panel, service, children = surface
    service.rows[0].update(state="completed", terminal=True, cleanup_complete=True)
    service.changed.emit()
    panel.open_child("one")
    panel._review_shown.add("one")
    assert panel.detail.isVisible()
    service.rows = []  # The coordinator now projects the new parent's store.
    workspace.conversation_changed.emit("another-parent-session")
    assert not panel.detail.isVisible() and panel.detail._child is None
    assert children["one"].parentWidget() is None and children["one"].close_calls == 0
    assert not panel._rows and not panel._data and not panel._review_shown
    assert panel.isHidden() and service.released == ["one"] and not service.cancelled
