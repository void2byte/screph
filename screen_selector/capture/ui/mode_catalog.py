"""Reference data for capture storage and recording strategies."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QT_TRANSLATE_NOOP, Qt
from PySide6.QtWidgets import QComboBox
from ui_common.combobox import set_combo_item_enabled
from screph_process.platform_support import supports_action_recording

CAPTURE_MODE_ITEMS = (
    (
        "automatic",
        QT_TRANSLATE_NOOP("UIComponentsManager", "Автоматически"),
        QT_TRANSLATE_NOOP(
            "UIComponentsManager",
            "Сохранять кадры на диск с адаптивным кэшем в памяти",
        ),
    ),
)

RECORDING_STRATEGY_ITEMS = (
    (
        "timed",
        QT_TRANSLATE_NOOP("UIComponentsManager", "По таймеру"),
        QT_TRANSLATE_NOOP(
            "UIComponentsManager",
            "Сохранять кадры по FPS-таймеру",
        ),
    ),
    (
        "action_sequence",
        QT_TRANSLATE_NOOP("UIComponentsManager", "По событиям ввода"),
        QT_TRANSLATE_NOOP(
            "UIComponentsManager",
            "Сохранять кадры вокруг событий ввода, без FPS-таймера",
        ),
    ),
)


def normalize_capture_mode(mode_name: Optional[str]) -> str:
    """Return canonical capture mode key."""
    normalized = mode_name or "automatic"
    valid_modes = {key for key, _, _ in CAPTURE_MODE_ITEMS}
    if normalized not in valid_modes:
        return "automatic"
    return normalized


def normalize_recording_strategy(strategy_name: Optional[str]) -> str:
    """Return canonical recording strategy key."""
    normalized = str(strategy_name or "timed").strip().lower()
    valid_strategies = {key for key, _, _ in RECORDING_STRATEGY_ITEMS}
    if normalized not in valid_strategies:
        return "timed"
    return normalized


def combo_current_mode(combo: Optional[QComboBox]) -> str:
    """Read current mode from combobox data."""
    if combo is None:
        return "automatic"
    return normalize_capture_mode(combo.currentData())


def combo_current_recording_strategy(combo: Optional[QComboBox]) -> str:
    """Read current recording strategy from combobox data."""
    if combo is None:
        return "timed"
    return normalize_recording_strategy(combo.currentData())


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


def populate_recording_strategy_combo(
    combo: QComboBox,
    translate: Callable[[str], str],
    current_strategy: Optional[str] = None,
) -> None:
    """Fill recording-strategy combobox with localized labels and stable keys."""
    normalized_strategy = normalize_recording_strategy(current_strategy)
    combo.clear()
    selected_index = 0
    available_items = RECORDING_STRATEGY_ITEMS
    if not supports_action_recording():
        available_items = tuple(
            item for item in available_items if item[0] != "action_sequence"
        )
        if normalized_strategy == "action_sequence":
            available_items += (
                (
                    "action_sequence",
                    QT_TRANSLATE_NOOP(
                        "UIComponentsManager",
                        "По событиям ввода (недоступно на этой платформе)",
                    ),
                    QT_TRANSLATE_NOOP(
                        "UIComponentsManager",
                        "Запись по действиям недоступна на этой платформе",
                    ),
                ),
            )
    for index, (strategy_key, label, tooltip) in enumerate(available_items):
        combo.addItem(translate(label), strategy_key)
        combo.setItemData(index, translate(tooltip), Qt.ToolTipRole)
        if strategy_key == "action_sequence" and not supports_action_recording():
            set_combo_item_enabled(combo, index, False)
        if strategy_key == normalized_strategy:
            selected_index = index
    combo.setCurrentIndex(selected_index)


def set_combo_mode(combo: Optional[QComboBox], mode_name: Optional[str]) -> None:
    """Set combobox mode by canonical id."""
    if combo is None:
        return
    normalized_mode = normalize_capture_mode(mode_name)
    for index in range(combo.count()):
        if combo.itemData(index) == normalized_mode:
            combo.setCurrentIndex(index)
            return
    if combo.count():
        combo.setCurrentIndex(0)


def set_combo_recording_strategy(
    combo: Optional[QComboBox], strategy_name: Optional[str]
) -> None:
    """Set combobox recording strategy by canonical id."""
    if combo is None:
        return
    normalized_strategy = normalize_recording_strategy(strategy_name)
    for index in range(combo.count()):
        if combo.itemData(index) == normalized_strategy:
            combo.setCurrentIndex(index)
            return
    if combo.count():
        combo.setCurrentIndex(0)
