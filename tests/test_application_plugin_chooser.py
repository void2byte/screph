"""Use an actual Qt folder chooser, without launching another Screph process."""
from PySide6.QtCore import Qt
from pathlib import Path
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QDialogButtonBox

from application_test_lab.plugin_scenario import _chooser_snapshot, _enter_directory


def test_real_folder_chooser_accepts_exact_nested_unicode_plugin_root(qtbot, tmp_path):
    parent = tmp_path / "ScrephPlugins"
    requested = parent / "модуль-эталон"
    requested.mkdir(parents=True)
    (parent / "unrelated-evidence").mkdir()
    dialog = QFileDialog(None, "Trusted plugin", str(parent))
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setFileMode(QFileDialog.FileMode.Directory)
    dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: _enter_directory(dialog, requested))
    qtbot.waitUntil(lambda: _chooser_snapshot(dialog, requested)["exact"])
    before = _chooser_snapshot(dialog, requested)
    assert [Path(path) for path in before["selected_files"]] == [requested]
    entered = Path(before["path_text"])
    if not entered.is_absolute():
        entered = Path(before["directory"]) / entered
    assert entered == requested
    buttons = dialog.findChild(QDialogButtonBox)
    accept = next(button for button in buttons.buttons()
                  if buttons.buttonRole(button) == QDialogButtonBox.ButtonRole.AcceptRole)
    qtbot.waitUntil(accept.isEnabled)
    with qtbot.waitSignal(dialog.accepted):
        QTest.mouseClick(accept, Qt.MouseButton.LeftButton)
    assert [Path(path) for path in dialog.selectedFiles()] == [requested]
