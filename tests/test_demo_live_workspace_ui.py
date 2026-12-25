"""Real authoring widgets against the live workspace's finite adapter contract."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette, QTextCursor
from PySide6.QtWidgets import QPushButton

from application_test_lab.demo_authoring import default_scene, empty_script, validate_script
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.ui.demo_live_workspace import DemoLiveWorkspaceWindow
from screph_character.action_picker import AnimatedActionPicker


SCENARIO = "demo.program-overview"


class WorkspaceAdapter(QObject):
    changed = Signal()
    document_changed = Signal(dict)
    rejected = Signal(str)
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.cards = scene_cards(SCENARIO)
        self._document = self._expanded(empty_script(SCENARIO))
        self.saved, self.applied, self.recovered = [], [], []
        self.cancel_calls = self.restore_calls = self.release_calls = 0
        self.state = {
            "scenario_id": SCENARIO, "paused": False, "closed": False,
            "active_s": 12.5, "scene_key": self.cards[0].key, "status": "playing",
            "scenes": [{"key": card.key, "title": card.title,
                        "status": "running" if index == 0 else "upcoming"}
                       for index, card in enumerate(self.cards)],
            "timeline": [
                {"scene_key": self.cards[0].key, "command_index": 0, "kind": "narration",
                 "label": "Предыдущая реплика", "status": "completed", "started_s": 0., "finished_s": 4.},
                {"scene_key": self.cards[0].key, "command_index": 1, "kind": "action",
                 "label": "Открыть проект", "status": "running", "started_s": 4., "finished_s": None},
                {"scene_key": self.cards[1].key, "command_index": 0, "kind": "narration",
                 "label": "Объяснить следующий шаг", "status": "upcoming", "started_s": None, "finished_s": None},
            ], "events": [], "message": "", "hold_seconds": 2.,
            "restore_available": True, "release_available": True,
        }

    def _expanded(self, document):
        value = validate_script(document)
        value["scenes"] = {card.key: deepcopy(value["scenes"].get(card.key, default_scene(card)))
                           for card in self.cards}
        return value

    def document(self):
        return deepcopy(self._document)

    def snapshot(self):
        return deepcopy(self.state)

    def save_document(self, document):
        value = self._expanded(document)
        changed = value != self._document
        self._document = value
        self.saved.append(deepcopy(value))
        if changed:
            self.document_changed.emit(self.document())
        self.changed.emit()
        return {"applied_scene_keys": [], "deferred_scene_keys": []}

    def apply_document(self, document):
        if not self.state["paused"]:
            raise ValueError("Pause before applying")
        self.applied.append(deepcopy(document))
        return self.save_document(document)

    def toggle_pause(self):
        self.state["paused"] = not self.state["paused"]
        self.changed.emit()

    def set_hold_seconds(self, seconds):
        self.state["hold_seconds"] = float(seconds)

    def restore_zoom(self):
        self.restore_calls += 1

    def release_character(self):
        self.release_calls += 1

    def cancel(self):
        self.cancel_calls += 1
        self.state["closed"] = True
        self.closed.emit()

    def save_recovery_json(self, text):
        self.recovered.append(text)


@pytest.fixture
def workspace(qtbot, qapp):
    adapter = WorkspaceAdapter()
    window = DemoLiveWorkspaceWindow(adapter)
    qtbot.addWidget(window)
    window.show()
    if qapp.platformName() == "windows":
        window.activateWindow()
        qtbot.waitUntil(window.isActiveWindow)
    yield window, adapter
    if window.isVisible():
        # Finish through the adapter so an intentionally invalid draft can be
        # recovered without leaving a live top-level window after a failure.
        adapter.closed.emit()
    assert not window.isVisible()


def replace_text(edit, text):
    cursor = edit.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    cursor.insertText(text)
    edit.setTextCursor(cursor)


def test_pause_and_selection_do_not_advance_playback(workspace, qtbot):
    window, adapter = workspace
    assert not window.apply.isEnabled()
    assert not any("next" in button.objectName().lower() for button in window.findChildren(QPushButton))
    before = adapter.snapshot()
    window.editor.scenes.setCurrentRow(1)
    assert adapter.snapshot() == before
    assert window.editor._key == adapter.cards[1].key
    qtbot.mouseClick(window.apply, Qt.MouseButton.LeftButton)
    assert not adapter.applied
    qtbot.mouseClick(window.pause, Qt.MouseButton.LeftButton)
    assert adapter.state["paused"] and window.apply.isEnabled()
    for label, row in zip(window.strip_values, adapter.state["timeline"]):
        assert row["label"] in label.text()
    qtbot.mouseClick(window.apply, Qt.MouseButton.LeftButton)
    assert len(adapter.applied) == 1
    assert adapter.state["scene_key"] == before["scene_key"]
    window.hold.setValue(3.5)
    assert adapter.state["hold_seconds"] == 3.5
    qtbot.mouseClick(window.restore, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(window.release, Qt.MouseButton.LeftButton)
    assert adapter.restore_calls == adapter.release_calls == 1


def test_form_autosave_ack_preserves_undo_and_cursor(workspace, qtbot):
    window, adapter = workspace
    window.editor.tabs.setCurrentWidget(window.editor.texts)
    edit = window.editor.text_fields["speech_text"]
    original = edit.toPlainText()
    edit.moveCursor(QTextCursor.MoveOperation.End)
    edit.setFocus()
    qtbot.keyClicks(edit, " Updated.")
    expected, position = edit.toPlainText(), edit.textCursor().position()
    key = window.editor._key
    qtbot.waitUntil(lambda: any(value["scenes"][key]["speech_text"] == expected for value in adapter.saved))
    assert edit.document().isUndoAvailable()
    assert edit.textCursor().position() == position
    qtbot.keyClick(edit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert edit.toPlainText() == original
    assert not adapter.applied


def test_json_and_form_share_draft_invalid_json_is_not_lost(workspace, qtbot):
    window, adapter = workspace
    key = window.editor._key
    window.tabs.setCurrentWidget(window.json_page)
    document = json.loads(window.json_edit.toPlainText())
    document["scenes"].setdefault(key, default_scene(adapter.cards[0]))["title"] = "Авторский заголовок"
    raw = json.dumps(document, ensure_ascii=False, indent=2)
    replace_text(window.json_edit, raw)
    qtbot.waitUntil(lambda: adapter.document()["scenes"][key]["title"] == "Авторский заголовок")
    assert window.json_edit.document().isUndoAvailable()
    window.tabs.setCurrentWidget(window.editor)
    assert window.editor.text_fields["title"].toPlainText() == "Авторский заголовок"
    window.tabs.setCurrentWidget(window.json_page)
    invalid = '{"scenes": [ unfinished'
    replace_text(window.json_edit, invalid)
    qtbot.waitUntil(lambda: not window._json_timer.isActive())
    window.tabs.setCurrentWidget(window.editor)
    assert window.tabs.currentWidget() is window.json_page
    assert window.json_edit.toPlainText() == invalid
    assert adapter.document()["scenes"][key]["title"] == "Авторский заголовок"
    assert not adapter.applied


def test_close_recovers_invalid_json_cancels_and_stops_timers(workspace):
    window, adapter = workspace
    window.tabs.setCurrentWidget(window.json_page)
    invalid = '{"unfinished":'
    replace_text(window.json_edit, invalid)
    window.close()
    assert not window.isVisible()
    assert adapter.cancel_calls == 1
    assert invalid in adapter.recovered
    assert not window._json_timer.isActive()
    assert not window.editor._timer.isActive()
    assert not window.editor.score.action._timer.isActive()


def test_dirty_json_and_external_recorded_gesture_survive_autosave(workspace, qtbot):
    window, adapter = workspace
    key = window.editor._key
    window.tabs.setCurrentWidget(window.json_page)
    candidate = json.loads(window.json_edit.toPlainText())
    candidate["scenes"].setdefault(key, default_scene(adapter.cards[0]))["title"] = "Правка во время записи"
    raw = json.dumps(candidate, ensure_ascii=False, indent=2)
    replace_text(window.json_edit, raw)
    gesture = {"id": "a" * 32, "kind": "character_action", "at_seconds": 0., "seconds": 2.,
               "host": {"class": "QWidget", "name": "demoHost"}, "action": "wave"}
    external = adapter.document()
    external["scenes"][key]["gestures"].append(gesture)
    adapter.save_document(external)
    assert window.json_edit.toPlainText() == raw
    qtbot.waitUntil(lambda: adapter.document()["scenes"][key]["title"] == "Правка во время записи")
    assert adapter.document()["scenes"][key]["gestures"] == [gesture]
    assert window.json_edit.document().isUndoAvailable()
    window.tabs.setCurrentWidget(window.editor)
    scene = window.editor.document_for(SCENARIO)["scenes"][key]
    assert scene["title"] == "Правка во время записи" and scene["gestures"] == [gesture]


def test_runner_finish_recovers_draft_without_repeated_cancel(workspace):
    window, adapter = workspace
    window.tabs.setCurrentWidget(window.json_page)
    invalid = '[ unfinished'
    replace_text(window.json_edit, invalid)
    adapter.closed.emit()
    assert not window.isVisible()
    assert adapter.cancel_calls == 0
    assert invalid in adapter.recovered
    adapter.closed.emit()
    assert adapter.recovered.count(invalid) == 1


def test_compact_speech_preview_reuses_live_text_and_closes_with_editor(workspace, qtbot):
    window, _ = workspace
    score = window.editor.score
    original = score.clean_text
    assert score.clean_preview is not None
    qtbot.mouseClick(score.clean_preview, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(score._clean_menu.isVisible)
    assert score.clean_text is original and original.isVisible() and original.isReadOnly()
    assert original.toPlainText()
    qtbot.keyClick(original, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not score._clean_menu.isVisible())
    speech = window.editor.text_fields["speech_text"]
    speech.moveCursor(QTextCursor.MoveOperation.End)
    speech.insertPlainText(" Обновлено.")
    qtbot.mouseClick(score.clean_preview, Qt.MouseButton.LeftButton)
    assert original.toPlainText().endswith(" Обновлено.")
    window.editor.tabs.setCurrentWidget(window.editor.texts)
    assert not score._clean_menu.isVisible()


@pytest.mark.parametrize("width,height,dark", [(1080, 800, False), (900, 700, True)])
def test_component_layout_and_screenshot(workspace, qapp, qtbot, width, height, dark):
    window, adapter = workspace
    old_font, old_palette = QFont(qapp.font()), QPalette(qapp.palette())
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
        qapp.setFont(QFont("Segoe UI", 10))
    try:
        if dark:
            palette = QPalette(old_palette)
            for role, color in ((QPalette.Window, "#24282e"), (QPalette.WindowText, "#ededed"),
                                (QPalette.Base, "#1b1f24"), (QPalette.Text, "#ededed"),
                                (QPalette.Button, "#30363e"), (QPalette.ButtonText, "#ededed"),
                                (QPalette.Highlight, "#305c91"), (QPalette.HighlightedText, "#ffffff")):
                palette.setColor(role, QColor(color))
            qapp.setPalette(palette)
        window.resize(width, height)
        window.editor.tabs.setCurrentWidget(window.editor.score)
        assert isinstance(window.editor.score.action, AnimatedActionPicker)
        qtbot.waitUntil(lambda: window.layout().geometry().width() == window.width())
        output = Path(__file__).resolve().parents[1] / "screph_character/artifacts/live-workspace"
        if qapp.platformName() == "windows":
            output /= "native"
        output.mkdir(parents=True, exist_ok=True)
        assert window.grab().save(str(output / f"workspace-{width}x{height}-{'dark' if dark else 'light'}.png"))
        assert window.width() == width and window.height() == height, {
            widget.objectName(): (widget.minimumSizeHint().width(), widget.minimumSizeHint().height())
            for widget in (window, window.tabs, window.editor, window.editor.tabs, window.editor.score)
        }
        assert window.rect().contains(window.stop.geometry())
        assert window.rect().contains(window.status.geometry())
        assert window.tabs.count() == 3
        picker = window.editor.score.action
        picker.showPopup()
        qtbot.waitUntil(lambda: picker.preview_seconds >= .5)
        assert picker.view().window().grab().save(str(output / f"actions-{'dark' if dark else 'light'}.png"))
        picker.hidePopup()
    finally:
        qapp.setFont(old_font)
        qapp.setPalette(old_palette)
