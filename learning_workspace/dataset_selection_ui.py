"""Shared presentation for Learning dataset selectors."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QFont
from ui_common.icons import themed_icon
from PySide6.QtWidgets import QComboBox

from ui_common.dataset_colors import dataset_color

from .dataset_choice import DatasetChoice


def decorate_dataset_choices(
    combo: QComboBox,
    choices: tuple[DatasetChoice, ...],
    *,
    current_path: str,
) -> None:
    """Mark the current dataset and give every dataset a stable color cue.

    Call this after adding ``choices`` to ``combo`` in the same order.  The
    caller owns labels and item data, while this helper owns only shared
    selection presentation.
    """

    blocker = QSignalBlocker(combo)
    current_index = -1
    for index, choice in enumerate(choices):
        if choice.database_path == current_path:
            current_index = index
        marker = themed_icon("dataset", backing=dataset_color(choice.draft_id).name(), max_size=12)
        font = QFont(combo.font())
        is_current = choice.database_path == current_path
        font.setBold(is_current)
        combo.setItemData(index, marker, Qt.ItemDataRole.DecorationRole)
        combo.setItemData(index, font, Qt.ItemDataRole.FontRole)
        combo.setItemData(
            index,
            Qt.CheckState.Checked if is_current else Qt.CheckState.Unchecked,
            Qt.ItemDataRole.CheckStateRole,
        )
    combo.setCurrentIndex(current_index)
    del blocker


__all__ = ["decorate_dataset_choices"]
