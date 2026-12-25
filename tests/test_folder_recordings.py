"""The owner and the window of recordings into folders: jobs, states and the way to the timeline."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import screph_action_recording
from screph_action_recording import control
from screph_action_recording.session import RecordingFailed
from screen_selector.capture.application import folder_recordings as module
from screen_selector.capture.application.folder_recordings import FolderRecordings
from screen_selector.capture.domain.capture_settings import ActionSequenceSettings
from tests.test_agent_capture_timeline_commands import _source, timeline  # noqa: F401
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401
from tests.test_recording_clip import capture, recording  # noqa: F401


class Recorder:
    """Answers like the background recordings of the library, without processes."""

    def __init__(self, folder: Path):
        self.folder, self.running, self.started = folder, {}, []

    def start(self, machine, *, window, output, **settings):
        self.started.append({"machine": machine.describe(), "window": window.to_dict(), "output": output, **settings})
        key = f"rec-{len(self.started)}"
        self.running[key] = {"id": key, "state": "recording", "folder": str(self.folder), "frames": 1, "actions": 0,
                             "machine": machine.describe(), "window": {"title": "Program"}, "elapsed_ms": 61_000}
        return self.handle(key)

    def handle(self, key):
        def act(state=None, **changes):
            self.running[key].update(changes, **({"state": state} if state else {}))
            return dict(self.running[key])

        def stop():
            return {**self.running.pop(key), "state": "finished"}
        return SimpleNamespace(
            id=key, last=dict(self.running[key]), status=act, stop=stop,
            pause=lambda: act("paused"), resume=lambda: act("recording"),
            snapshot=lambda: act(frames=self.running[key]["frames"] + 1), describe=lambda text: act(description=text))

    def active(self):
        return [self.handle(key) for key in self.running]

    def find(self, which=None):
        for key, row in self.running.items():
            if which in (None, key) or Path(row["folder"]) == Path(which):
                return self.handle(key)
        raise RecordingFailed("no_recording", "not running")


@pytest.fixture
def recorder(monkeypatch, recording):  # noqa: F811
    found = Recorder(recording)
    monkeypatch.setattr(control, "start_background_recording", found.start)
    monkeypatch.setattr(control, "active_recordings", found.active)
    monkeypatch.setattr(control, "find_recording", found.find)
    monkeypatch.setattr(screph_action_recording, "list_windows", lambda _machine: {
        "machine": {}, "windows": [
            {"process": name, "title": title, "handle": handle, "class_name": "c", "minimized": minimized}
            for name, title, handle, minimized in (
                ("game.exe", "Program", 7, False), ("note.exe", "One", 8, False), ("note.exe", "Two", 9, True))]},
        raising=False)
    monkeypatch.setattr("screph_action_recording.machines.known_ssh_hosts", lambda: ["pc-1", "pc-2"])
    monkeypatch.setattr("screph_process.platform_support.supports_action_recording", lambda: True)
    return found


@pytest.fixture
def owner(capture, recorder, tmp_path):  # noqa: F811
    controller, _ = capture
    state = SimpleNamespace(allowed=True, project=tmp_path / "project")
    recordings = FolderRecordings(controller, project_folder=lambda: state.project, allowed=lambda: state.allowed,
                                  parent=controller)
    recordings.state = state
    yield recordings
    recordings._timer.stop()


def _done(qtbot, owner, job):
    qtbot.waitUntil(lambda: owner.job(job["job_id"])["state"] != "running", timeout=20_000)
    return owner.job(job["job_id"])


def test_a_recording_is_started_with_the_settings_and_becomes_a_clip_when_it_ends(owner, recorder, qtbot, tmp_path):
    settings = owner._capture.model.capture_settings
    settings.update_action_sequence_settings(capture_after_delay_ms=70, show_overlay=True, overlay_notice_seconds=3)
    assert [row["name"] for row in owner.machines()] == ["local", "pc-1", "pc-2"]
    job = owner.start(machine={"kind": "ssh", "name": "pc-2"}, window={"process": "game"}, folder=str(tmp_path / "out"),
                      description=" Mark the button ", overlay=False, to_timeline=True, label="Login")
    assert job["state"] == "running" and _done(qtbot, owner, job)["state"] == "completed"
    asked, = recorder.started
    assert (asked["machine"], asked["window"]) == ({"kind": "ssh", "name": "pc-2"}, {"process": "game"})
    assert (asked["output"], asked["description"], asked["overlay"]) == (tmp_path / "out", "Mark the button", False)
    assert asked["options"].capture_after_delay_ms == 70 and asked["notice_seconds"] == 3
    assert settings.action_sequence_settings.folder_machine == "pc-2" and owner.default_folder() == tmp_path / "out"

    row, = owner.recordings()
    assert row["running"] and owner._timer.isActive()
    assert _done(qtbot, owner, owner.command(row["id"], "snapshot"))["result"]["frames"] == 2
    assert _done(qtbot, owner, owner.command(row["id"], "pause"))["result"]["state"] == "paused"
    added = []
    owner.job_finished.connect(lambda job: added.append(job) if job["kind"] == "add" else None)
    # The person at the other machine or a limit may end it as well: the poll notices.
    del recorder.running[row["id"]]
    qtbot.waitUntil(lambda: bool(added), timeout=20_000)
    assert added[0]["state"] == "completed", added
    manager = owner._capture.model.frame_manager
    clip = manager.get_timeline_media_clips()[-1]
    assert (clip["label"], clip["description"], clip["frame_count"]) == ("Login", "Mark the button", 5)
    assert Path(clip["source_path"]).is_relative_to(tmp_path / "project")
    assert owner.recordings()[0]["state"] == "finished" and not owner._timer.isActive()
    steps = owner.clip_steps(clip["clip_id"])["steps"]
    assert [frame["frame_index"] for step in steps for frame in step["frames"]] == [2, 3, 4, 5, 6, 6]


def test_adding_ends_when_canvas_shows_the_frame(owner, recorder, qtbot):
    """An agent's next command is refused while the image under its markup still changes."""
    pending = [True]
    owner._frame_pending = lambda: pending[0]
    manager = owner._capture.model.frame_manager
    count = manager.get_frame_count()
    job = owner.add_to_timeline(str(recorder.folder))
    qtbot.waitUntil(lambda: manager.get_frame_count() == count + 5, timeout=20_000)
    qtbot.wait(400)
    assert owner.job(job["job_id"])["state"] == "running"
    pending[0] = False
    assert _done(qtbot, owner, job)["state"] == "completed"


def test_refusals_name_the_reason(owner, recorder, qtbot):
    with pytest.raises(module.FolderRecordingError, match="Выберите окно"):
        owner.start(window={})
    with pytest.raises(module.FolderRecordingError, match="недоступен"):
        owner.list_windows({"kind": "ssh", "name": "-oProxyCommand=x"})
    failed = _done(qtbot, owner, owner.command("rec-9", "stop"))
    assert (failed["state"], failed["error_code"]) == ("failed", "no_recording") and "не идёт" in failed["error"]
    owner.command("", "stop")
    started = _done(qtbot, owner, owner.start(window={"process": "game"}))["result"]
    running = _done(qtbot, owner, owner.add_to_timeline(started["folder"]))
    assert running["error_code"] == "recording_running"
    owner.state.project = None
    with pytest.raises(module.FolderRecordingError, match="Сохраните проект"):
        owner.add_to_timeline(started["folder"])
    owner.state.allowed = False
    with pytest.raises(module.FolderRecordingError, match="автоматизации GUI"):
        owner.start(window={"process": "game"})
    assert _done(qtbot, owner, owner.command(started["id"], "stop"))["result"]["state"] == "finished"


def test_a_secret_command_is_neither_shown_nor_stored(owner, recorder, qtbot):
    job = _done(qtbot, owner, owner.start(
        machine={"kind": "command", "command": ["tool", "--password", "s3cret"]}, window={"handle": 7}))
    assert job["state"] == "completed" and job["machine"] == {"kind": "command", "name": "tool"}
    assert "s3cret" not in json.dumps([owner.jobs(), owner.recordings()], default=str)
    assert owner._capture.model.capture_settings.action_sequence_settings == ActionSequenceSettings(
        **{**vars(owner._capture.model.capture_settings.action_sequence_settings), "folder_machine": ""})


def test_the_window_records_and_adds(owner, recorder, qtbot, monkeypatch):
    from screen_selector.capture.ui.folder_recording_window import FolderRecordingWindow

    window = FolderRecordingWindow(owner)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.window_combo.count() == 3, timeout=20_000)
    assert window.window_combo.currentData() is None and not window.start_button.isEnabled()
    assert "Выберите окно" in window.window_combo.placeholderText()
    window.window_combo.setCurrentIndex(0)
    window.refresh_windows()
    qtbot.waitUntil(lambda: window.window_combo.count() == 3, timeout=20_000)
    assert window.window_combo.currentData() == {"process": "game.exe"}
    assert window.window_combo.itemData(2) == {"handle": 9} and "свёрнуто" in window.window_combo.itemText(2)
    assert not window.command_edit.isVisible() and "Ctrl+Alt+S" in window.rules_label.text()
    window.description_edit.setPlainText("Mark it")
    window.start_button.click()
    assert not window.start_button.isEnabled()
    qtbot.waitUntil(lambda: window.list.topLevelItemCount() == 1, timeout=20_000)
    item = window.list.topLevelItem(0)
    assert [item.text(column) for column in range(5)] == ["Program", "идёт", "1:01", "0", "1"]
    assert window.stop_button.isEnabled() and not window.add_button.isEnabled()
    window.pause_button.click()
    qtbot.waitUntil(lambda: item.text(1) == "на паузе", timeout=20_000)
    assert not window.snapshot_button.isEnabled()
    window.timeline_check.setChecked(True)
    count = owner._capture.model.frame_manager.get_frame_count()
    window.stop_button.click()
    qtbot.waitUntil(lambda: owner._capture.model.frame_manager.get_frame_count() == count + 5, timeout=20_000)
    qtbot.waitUntil(lambda: "добавлена" in window.message_label.text(), timeout=20_000)
    assert item.text(1) == "закончена" and window.add_button.isEnabled() and not window.stop_button.isEnabled()

    window.machine_combo.setCurrentIndex(window.machine_combo.count() - 1)
    assert window.command_edit.isVisible() and "Введите команду" in window.message_label.text()
    window.machine_combo.setEditText("10.0.0.5")
    window.machine_combo.lineEdit().editingFinished.emit()
    assert window.machine() == {"kind": "ssh", "name": "10.0.0.5"} and "компьютер" in window.rules_label.text()
    owner.state.allowed = False
    window._sync_actions()
    assert not window.start_button.isEnabled() and "автоматизации GUI" in window.message_label.text()
    window.close()
    assert not owner.watched


@pytest.mark.parametrize(("language", "button", "state", "refusal"), (
    ("en_US", "Start recording", "recording", "GUI Automation"), ("zh_CN", "开始录制", "正在录制", "自动化模式")))
def test_the_texts_are_translated_in_the_contexts_the_code_uses(owner, recorder, qtbot, qapp, language, button, state, refusal):
    from PySide6.QtCore import QTranslator
    from screen_selector.capture.application.folder_recordings import message_for
    from screen_selector.capture.ui.folder_recording_window import FolderRecordingWindow

    translator = QTranslator()
    assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{language}_auto.qm"))
    recorder.start(SimpleNamespace(describe=lambda: dict(module.LOCAL)), window=SimpleNamespace(to_dict=dict), output="")
    qapp.installTranslator(translator)
    try:
        window = FolderRecordingWindow(owner)
        qtbot.addWidget(window)
        window.show()
        qtbot.waitUntil(lambda: window.list.topLevelItemCount() == 1, timeout=20_000)
        assert window.start_button.text() == button and window.list.topLevelItem(0).text(1) == state
        assert refusal in message_for("mode_not_allowed") and "Ctrl+Alt+S" in window.rules_label.text()
        assert not any("а" <= letter <= "я" for letter in window.rules_label.text().replace(str(owner.default_folder()), ""))
    finally:
        qapp.removeTranslator(translator)
