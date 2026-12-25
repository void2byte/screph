"""Compact actions stay beside their targets and leave room for editing."""

from pathlib import Path
import sys

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

from application_test_lab.controller import LaunchSettings
from application_test_lab.demo_authoring import ScriptStore
from application_test_lab.ui.demo_recordings import DemoRecordingsWidget
from application_test_lab.ui.demo_script_editor import DemoScriptEditor
from application_test_lab.ui.session_panel import SessionPanel


def _show(qtbot, widget, width, height):
    qtbot.addWidget(widget)
    widget.resize(width, height)
    widget.show()
    qtbot.waitExposed(widget)


def _assert_inline(field, *buttons):
    right = field.geometry().right()
    for button in buttons:
        assert button.geometry().center().y() == field.geometry().center().y()
        assert button.geometry().left() > right
        assert button.width() == button.sizeHint().width()
        assert button.parentWidget().rect().contains(button.geometry())
        right = button.geometry().right()


def test_recording_actions_follow_their_own_paths(qtbot):
    widget = DemoRecordingsWidget()
    _show(qtbot, widget, 480, 400)
    _assert_inline(widget.recording_path, widget.copy_folder, widget.open_folder)
    _assert_inline(widget.video_path, widget.copy_video, widget.open_video)
    assert widget.recording_path.nextInFocusChain() is widget.copy_folder
    assert widget.open_folder.nextInFocusChain() is widget.video_path
    assert widget.video_path.nextInFocusChain() is widget.copy_video
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    widget.retranslate_ui()
    assert widget._paths.labelForField(widget._recording_row).text()
    assert widget._paths.labelForField(widget._video_row).text()


def test_session_copy_command_follows_connection_path(qtbot, tmp_path, qapp):
    descriptor = tmp_path / "control.json"
    settings = LaunchSettings(tmp_path, tmp_path / "config", tmp_path / "workspace", Path(sys.executable))
    widget = SessionPanel(settings, descriptor)
    _show(qtbot, widget, 580, 360)
    _assert_inline(widget.control_file, widget.copy_button)
    qtbot.mouseClick(widget.copy_button, Qt.MouseButton.LeftButton)
    assert f'--session "{descriptor}" status' in qapp.clipboard().text()
    widget.retranslate_ui()
    assert widget.layout().labelForField(widget._control_row).text()


def test_script_actions_do_not_expand_across_editor(qtbot, tmp_path):
    widget = DemoScriptEditor(store=ScriptStore(root=tmp_path))
    widget.set_scenario("demo.program-overview")
    _show(qtbot, widget, 900, 760)
    for name in ("reset", "export", "import", "preview"):
        button = widget.buttons[name]
        assert button.width() == button.sizeHint().width()
        assert widget.rect().contains(button.geometry())
    assert widget.buttons["copy"].geometry().center().y() == widget.buttons["save"].geometry().center().y()
    assert widget.buttons["preview"].geometry().center().y() == widget.buttons["export"].geometry().center().y()
    assert widget.buttons["reset"].nextInFocusChain() is widget.buttons["copy"]
    assert widget.buttons["copy"].nextInFocusChain() is widget.buttons["export"]
    assert widget.buttons["import"].nextInFocusChain() is widget.buttons["preview"]
