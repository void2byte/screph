"""A refreshed combo box must not keep wrappers of its deleted native items.

PySide keeps the wrapper of every item obtained through ``model().item()``
alive with the model. ``QComboBox.clear()`` deletes the native items without
telling the binding, so the wrappers stay registered at freed addresses and
the next Qt object allocated there arrives in Python with the wrong type —
a native crash far from its cause.
"""

import subprocess
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QComboBox

from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.settings.capture_settings_editor import (
    CaptureSettingsEditorWidget,
)
from ui_common.combobox import (
    clear_standard_combo_items,
    combo_item_enabled,
    set_combo_item_enabled,
    set_combo_item_flags,
)


class _MemorySettingsManager:
    def __init__(self) -> None:
        self.values: dict[str, object] = {"selector.app_mode": "general"}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _wrapped_items(combo: QComboBox) -> list:
    model = combo.model()
    return [model.item(row) for row in range(model.rowCount())]


def test_helper_invalidates_the_wrappers_of_the_items_it_removes(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItems(["a", "b", "c"])
    wrapped = _wrapped_items(combo)

    clear_standard_combo_items(combo)

    assert combo.count() == 0
    assert not any(shiboken6.isValid(item) for item in wrapped)


def test_capture_settings_editor_repopulates_its_source_list_without_stale_items(qtbot):
    editor = CaptureSettingsEditorWidget(
        capture_settings=CaptureSettings(settings_manager=_MemorySettingsManager())
    )
    qtbot.addWidget(editor)
    combo = editor.source_type_combo
    # The editor's availability pass wraps every row; these are those wrappers.
    wrapped = _wrapped_items(combo)
    assert wrapped
    labels = [combo.itemText(row) for row in range(combo.count())]
    selected = combo.currentData()

    QApplication.sendEvent(editor, QEvent(QEvent.Type.LanguageChange))

    assert [combo.itemText(row) for row in range(combo.count())] == labels
    assert combo.currentData() == selected
    assert not any(shiboken6.isValid(item) for item in wrapped)


def _item_wrappers() -> set[int]:
    from PySide6.QtGui import QStandardItem

    return {id(wrapper) for wrapper in shiboken6.getAllValidWrappers() if isinstance(wrapper, QStandardItem)}


def test_rows_are_switched_through_the_model_without_any_item_wrapper(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItems(["a", "b", "c"])
    before = _item_wrappers()

    assert combo_item_enabled(combo, 1)
    assert set_combo_item_enabled(combo, 1, False) and not combo_item_enabled(combo, 1)
    assert set_combo_item_enabled(combo, 1, True) and combo_item_enabled(combo, 1)
    assert set_combo_item_flags(combo, 2, Qt.ItemFlag.NoItemFlags) and not combo_item_enabled(combo, 2)
    # A row the list does not have is refused, like QAbstractItemModel.setData.
    assert not combo_item_enabled(combo, 7) and set_combo_item_enabled(combo, 7, False) is False

    assert _item_wrappers() == before
    flags = combo.model().flags(combo.model().index(1, 0))
    assert flags & Qt.ItemFlag.ItemIsSelectable  # only the availability was changed


def test_application_code_takes_no_combo_item_wrappers():
    """``model().item()`` leaves a wrapper that outlives the row and the whole list.

    The next Qt object at that address reaches Python as a QStandardItem; an event
    filter that calls it ends the process. Rows are switched with the helpers of
    ``ui_common.combobox`` (or ``QComboBox.setItemData``) instead.
    """
    root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "*.py"], cwd=root, capture_output=True, text=True, check=True)
    offenders = []
    for name in listed.stdout.splitlines():
        if (name.startswith(("tests/", "tools/")) or "/tests/" in name
                or name == "ui_common/combobox.py"):
            continue
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        offenders += [f"{name}:{number}" for number, line in enumerate(text.splitlines(), 1)
                      if ".model().item(" in line]
    assert offenders == []
