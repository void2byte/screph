from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QWidget

from ide_interaction.codegen.terminal import panel as terminal_panel
from ide_interaction.codegen.terminal.session import ShellProfile, TerminalEvent


class FakeView(QWidget):
    ready = Signal()
    input_received = Signal(str)
    resized = Signal(int, int)
    output_consumed = Signal(int)
    title_changed = Signal(str)
    failed = Signal(str)
    activated = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.output = []
        self.closed = False
        self.enabled = False

    def set_input_enabled(self, enabled):
        self.enabled = enabled

    def set_theme(self, dark):
        pass

    def focus_terminal(self):
        pass

    def write_output(self, text):
        self.output.append(text)
        self.output_consumed.emit(len(text.encode("utf-8")))

    def clear(self):
        self.output.clear()

    def copy_selection(self):
        pass

    def paste(self):
        pass

    def shutdown(self):
        self.closed = True


class FakeSession:
    instances = []

    def __init__(self, cwd, profile, *, on_event):
        self.id = str(len(self.instances))
        self.cwd = Path(cwd)
        self.profile = profile
        self.on_event = on_event
        self.started = False
        self.closed = False
        self.input = []
        self.acks = []
        self.instances.append(self)

    def start(self):
        self.started = True
        self.on_event(TerminalEvent(self.id, "state", state="running"))

    def write(self, text):
        self.input.append(text)

    def resize(self, cols, rows):
        pass

    def acknowledge(self, count):
        self.acks.append(count)

    def close(self):
        self.closed = True

    @property
    def cleanup_complete(self):
        return self.closed


def test_terminal_group_lifecycle_and_late_events(qtbot, monkeypatch, tmp_path):
    FakeSession.instances.clear()
    monkeypatch.setattr(terminal_panel, "readiness_error", lambda: "")
    monkeypatch.setattr(terminal_panel, "shell_profiles", lambda: (
        ShellProfile("test", "Test shell", "test.exe"),
    ))
    panel = terminal_panel.TerminalPanel(
        tmp_path, session_factory=FakeSession, view_factory=FakeView,
    )
    qtbot.addWidget(panel)

    first = panel.new_terminal()
    assert first is not None and not first.session.started
    first.view.ready.emit()
    qtbot.waitUntil(lambda: first.view.enabled)
    first.session.on_event(TerminalEvent(first.session.id, "output", text="é"))
    qtbot.waitUntil(lambda: first.view.output == ["é"])
    assert first.session.acks == [2]

    next_root = tmp_path / "other"
    next_root.mkdir()
    panel.set_workspace_root(next_root)
    second = panel.split_terminal()
    assert second is not None and second.session.cwd == tmp_path
    assert second.session.profile == first.session.profile
    assert panel.tabs.count() == 1
    second.view.ready.emit()
    first.view.activated.emit()
    assert panel._active_entry() is first
    second.view.activated.emit()
    panel.hide()
    assert not first.session.closed and not second.session.closed

    panel.close_active()
    assert second.session.closed and second.view.closed
    assert not first.session.closed and panel.tabs.count() == 1
    second.session.on_event(TerminalEvent(second.session.id, "output", text="late"))
    qtbot.wait(10)
    assert second.view.output == []

    third = panel.new_terminal()
    assert third is not None and third.session.cwd == next_root
    assert panel.tabs.count() == 2
    third.view.failed.emit("renderer crashed")
    assert third.session.closed and not third.view.enabled
    assert "renderer crashed" in panel.status_label.text()
    panel.shutdown()
    assert first.session.closed and third.session.closed
    assert first.view.closed and third.view.closed
    assert panel.tabs.count() == 0


def test_split_close_selects_neighbor_and_background_exit_keeps_running_status(
    qtbot, monkeypatch, tmp_path,
):
    FakeSession.instances.clear()
    monkeypatch.setattr(terminal_panel, "readiness_error", lambda: "")
    monkeypatch.setattr(terminal_panel, "shell_profiles", lambda: (
        ShellProfile("test", "Test shell", "test.exe"),
    ))
    panel = terminal_panel.TerminalPanel(
        tmp_path, session_factory=FakeSession, view_factory=FakeView,
    )
    qtbot.addWidget(panel)
    first = panel.new_terminal()
    second = panel.split_terminal()
    third = panel.split_terminal()
    for entry in (first, second, third):
        entry.view.ready.emit()
    qtbot.waitUntil(lambda: third.view.enabled)

    second.view.activated.emit()
    panel.close_active()
    assert second.session.closed
    assert panel._active_entry() is third
    assert panel.tabs.tabText(0).endswith("(2)")

    first.session.on_event(TerminalEvent(first.session.id, "state", state="exited", exit_code=7))
    qtbot.waitUntil(lambda: first.state == "exited")
    assert panel.status_label.text() == QCoreApplication.translate("CodeTerminalPanel", "Терминал запущен.")
    assert "завершён" not in panel.tabs.tabText(0)

    monkeypatch.setattr(terminal_panel.QInputDialog, "getText", lambda *a, **k: ("Мой терминал", True))
    panel.rename_active()
    third.view.title_changed.emit("osc title")
    assert panel.tabs.tabText(0).startswith("Мой терминал")
    panel.shutdown()
