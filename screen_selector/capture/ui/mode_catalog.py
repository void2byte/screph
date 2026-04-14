"""Reference data for capture mode selectors."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox

CAPTURE_MODE_ITEMS = (
    (
        "ram_images",
        "Изображения в RAM",
        "Хранить кадры в памяти с настраиваемым буфером",
    ),
    (
        "disk_images",
        "Изображения на диск",
        "Сохранять отдельные кадры в папку проекта",
    ),
)

CAPTURE_MODE_ALIASES = {
    "simple": "ram_images",
    "optimized": "disk_images",
    "encoded_disk": "disk_images",
}


def normalize_capture_mode(mode_name: Optional[str]) -> str:
    """Return canonical capture mode key."""
    normalized = CAPTURE_MODE_ALIASES.get(mode_name or "", mode_name or "ram_images")
    valid_modes = {key for key, _, _ in CAPTURE_MODE_ITEMS}
    if normalized not in valid_modes:
        return "ram_images"
    return normalized


def combo_current_mode(combo: Optional[QComboBox]) -> str:
    """Read current mode from combobox data."""
    if combo is None:
        return "ram_images"
    return normalize_capture_mode(combo.currentData())


def populate_mode_combo(
    combo: QComboBox,
    translate: Callable[[str], str],
    current_mode: Optional[str] = None,
) -> None:
    """Fill mode combobox with localized labels and stable keys."""
    normalized_mode = normalize_capture_mode(current_mode)
    combo.clear()
    selected_index = 0
    for index, (mode_key, label, tooltip) in enumerate(CAPTURE_MODE_ITEMS):
        combo.addItem(translate(label), mode_key)
        combo.setItemData(index, translate(tooltip), Qt.ToolTipRole)
        if mode_key == normalized_mode:
            selected_index = index
    combo.setCurrentIndex(selected_index)


def set_combo_mode(combo: Optional[QComboBox], mode_name: Optional[str]) -> None:
    """Set combobox mode by canonical id or legacy alias."""
    if combo is None:
        return
    normalized_mode = normalize_capture_mode(mode_name)
    for index in range(combo.count()):
        if combo.itemData(index) == normalized_mode:
            combo.setCurrentIndex(index)
            return
    if combo.count():
        combo.setCurrentIndex(0)
