"""Lifetime-safe updates of flat standard combo-box models.

PySide registers a wrapper by native address and is not told when Qt deletes a
``QStandardItem``. A wrapper taken with ``combo.model().item(row)`` therefore
stays registered after the row is cleared or the combo box itself is destroyed,
for as long as Python still holds the model's wrapper. The next Qt object at
that address then reaches Python with the item's type: an event filter that
calls it as an event ends the process, far from the owner of the wrapper.
Rows are switched through the model by index instead.
"""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox
from shiboken6 import delete

# QStandardItem stores its flags as the data of this role.
_FLAGS_ROLE = Qt.ItemDataRole.UserRole - 1


def _row_index(combo: QComboBox, row: int):
    return combo.model().index(row, combo.modelColumn(), combo.rootModelIndex())


def set_combo_item_flags(combo: QComboBox, row: int, flags: Qt.ItemFlag) -> bool:
    """Set the flags of one row without wrapping its native item.

    Returns False for a row the combo box does not have, like ``setData``.
    """
    index = _row_index(combo, row)
    if not index.isValid():
        return False
    if combo.model().flags(index) == flags:
        return True
    return combo.model().setData(index, flags.value, _FLAGS_ROLE)


def set_combo_item_enabled(combo: QComboBox, row: int, enabled: bool) -> bool:
    """Make one row available or unavailable without wrapping its native item."""
    index = _row_index(combo, row)
    if not index.isValid():
        return False
    flags = combo.model().flags(index)
    enabled_flag = Qt.ItemFlag.ItemIsEnabled
    return set_combo_item_flags(combo, row, flags | enabled_flag if enabled else flags & ~enabled_flag)


def combo_item_enabled(combo: QComboBox, row: int) -> bool:
    """Whether one row can be chosen; False for a row the combo box does not have."""
    index = _row_index(combo, row)
    return index.isValid() and bool(combo.model().flags(index) & Qt.ItemFlag.ItemIsEnabled)


def clear_standard_combo_items(combo: QComboBox) -> None:
    """Clear a QStandardItemModel, explicitly invalidating its item wrappers.

    PySide 6.6 can retain QStandardItem wrappers after QComboBox.clear().
    Reusing their native addresses can then return the wrong Python type for
    an unrelated Qt object. takeRow transfers ownership before deletion.
    The combo, its model and their connections remain intact.
    """
    model = combo.model()
    with QSignalBlocker(combo):
        while model.rowCount():
            for item in model.takeRow(model.rowCount() - 1):
                if item is not None:
                    delete(item)
