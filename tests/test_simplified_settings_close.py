"""Reject has the same discard semantics in both interaction modes."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from settings_modules import selector_settings_dialog as module


class _Dialog(module.SelectorSettingsDialog):
    def __init__(self, simplified, calls):
        QDialog.__init__(self)
        self.settings_manager = SimpleNamespace(
            get_setting=lambda key, **kwargs: simplified,
            is_dirty=lambda: True,
            save_settings=lambda: calls.append("save"),
            load_settings=lambda: calls.append("load"),
        )


@pytest.mark.parametrize("simplified", (True, False))
@pytest.mark.parametrize("action", ("cancel", "escape", "close"))
def test_close_discards_without_prompt_or_backend_write(qtbot, monkeypatch, simplified, action):
    calls = []
    dialog = _Dialog(simplified, calls)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: pytest.fail("Unexpected prompt"))
    dialog.show()
    if action == "cancel":
        dialog.reject()
    elif action == "escape":
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close()
    assert calls == []
    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Rejected
