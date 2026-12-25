from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from voice_control.ui.settings_tab import SettingsTabRecognizer


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def test_live_apply_listens_to_password_field_text_changed(qt_app):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    key_edit = QLineEdit(widget)
    key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    layout.addWidget(key_edit)
    calls = []
    tab = SimpleNamespace(
        _live_connected_widgets=set(),
        _schedule_live_apply=lambda recognizer_type: calls.append(recognizer_type),
    )

    SettingsTabRecognizer._connect_widget_live_settings_signals(tab, "openai", widget)
    SettingsTabRecognizer._connect_widget_live_settings_signals(tab, "openai", widget)
    key_edit.setText("sk-new-key")

    assert calls == ["openai"]
    widget.deleteLater()
