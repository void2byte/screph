"""
Интеграция истории с CVPanel.

Содержит функции для инициализации и использования
истории обработки в панели CV.
"""

from typing import Dict, Any
from screen_selector.cv.contracts import CVPanelLike
import numpy as np

from .manager import HistoryManager, HistoryState
from .widgets import HistoryToolbar
from ..panel.constants import get_current_algo_mode_key, set_current_algo_mode
from ..utils import get_logger

logger = get_logger(__name__)


def init_history(panel: CVPanelLike, max_size: int = 20) -> None:
    """
    Инициализирует историю для панели.

    Args:
        panel: CVPanel для инициализации
        max_size: Максимальный размер истории
    """
    panel._history_manager = HistoryManager(max_size=max_size)
    panel._history_toolbar = HistoryToolbar(panel._history_manager, panel)

    # Подключить сигналы
    panel._history_manager.state_restored.connect(
        lambda state: _restore_state(panel, state)
    )
    panel._history_toolbar.undo_requested.connect(lambda: panel._history_manager.undo())
    panel._history_toolbar.redo_requested.connect(lambda: panel._history_manager.redo())
    panel._history_toolbar.state_selected.connect(
        lambda state_id: panel._history_manager.jump_to(state_id)
    )

    logger.debug("History initialized")


def save_to_history(panel: CVPanelLike, preview_qimg=None) -> None:
    """
    Сохранить текущее состояние в историю.

    Args:
        panel: CVPanel
        preview_qimg: QImage для миниатюры (опционально)
    """
    if not hasattr(panel, "_history_manager"):
        return

    # Создать состояние
    state = HistoryState(
        mode=get_current_algo_mode_key(panel),
        parameters=_get_panel_parameters(panel),
        mask=panel.last_mask.copy() if panel.last_mask is not None else None,
        contours=(
            [c.copy() for c in panel.last_contours] if panel.last_contours else None
        ),
        metrics=(
            getattr(panel, "last_metrics", {}).copy()
            if hasattr(panel, "last_metrics")
            else {}
        ),
    )

    # Создать миниатюру
    if preview_qimg is not None:
        state.create_thumbnail(preview_qimg)
    elif hasattr(panel, "preview") and panel.preview.pixmap():
        state.create_thumbnail(panel.preview.pixmap().toImage())

    panel._history_manager.push(state)
    logger.debug(f"Saved to history: {state.display_name}")


def _get_panel_parameters(panel: CVPanelLike) -> Dict[str, Any]:
    """Получить текущие параметры панели."""
    params = {}

    editor = getattr(panel, "method_params_editor", None)
    if editor:
        try:
            editor.set_mode(get_current_algo_mode_key(panel))
            params["__method_params"] = editor.get_params()
        except Exception:
            params["__method_params"] = {}

    numeric_attrs = [
        "alpha_slider",
        "color_r",
        "color_g",
        "color_b",
        "stroke_width",
        "dH",
        "dS",
        "dV",
    ]

    for attr in numeric_attrs:
        widget = getattr(panel, attr, None)
        if widget is not None and hasattr(widget, "value"):
            params[attr] = widget.value()

    # Чекбоксы
    checkbox_attrs = [
        "apply_to_full_image_chk",
        "live_preview_chk",
        "show_overlay_chk",
        "fill_overlay_chk",
        "per_segment_color_chk",
    ]

    for attr in checkbox_attrs:
        widget = getattr(panel, attr, None)
        if widget is not None and hasattr(widget, "isChecked"):
            params[attr] = widget.isChecked()

    return params


def _set_panel_parameters(panel: CVPanelLike, params: Dict[str, Any]) -> None:
    """Установить параметры панели."""
    for attr, value in params.items():
        if attr == "__method_params":
            editor = getattr(panel, "method_params_editor", None)
            if editor and isinstance(value, dict):
                try:
                    editor.set_mode(get_current_algo_mode_key(panel))
                    editor.update_params(value)
                except Exception:
                    pass
            continue
        widget = getattr(panel, attr, None)
        if widget is None:
            continue

        try:
            if hasattr(widget, "setValue"):
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)
            elif hasattr(widget, "setChecked"):
                widget.blockSignals(True)
                widget.setChecked(value)
                widget.blockSignals(False)
        except Exception as e:
            logger.warning(f"Failed to set {attr}: {e}")


def _restore_state(panel: CVPanelLike, state: HistoryState) -> None:
    """Восстановить состояние из истории."""
    logger.debug(f"Restoring state: {state.display_name}")

    try:
        set_current_algo_mode(panel, state.mode)
    except Exception:
        pass

    # Восстановить параметры
    _set_panel_parameters(panel, state.parameters)

    # Восстановить результаты
    panel.last_mask = state.mask.copy() if state.mask is not None else None
    panel.last_contours = [c.copy() for c in state.contours] if state.contours else None
    if hasattr(panel, "last_metrics"):
        panel.last_metrics = state.metrics.copy()

    # Обновить UI
    try:
        from ..panel.overlay import update_overlay_for_roi

        update_overlay_for_roi(panel)
    except Exception as e:
        logger.warning(f"Failed to update overlay: {e}")

    # Обновить превью
    if state.thumbnail is not None:
        panel.preview.setPixmap(
            state.thumbnail.scaled(
                panel.preview.width() or 200, panel.preview.height() or 150
            )
        )


def can_undo(panel: CVPanelLike) -> bool:
    """Можно ли отменить."""
    manager = getattr(panel, "_history_manager", None)
    return manager.can_undo() if manager else False


def can_redo(panel: CVPanelLike) -> bool:
    """Можно ли повторить."""
    manager = getattr(panel, "_history_manager", None)
    return manager.can_redo() if manager else False


def undo(panel: CVPanelLike) -> None:
    """Отменить последнее действие."""
    manager = getattr(panel, "_history_manager", None)
    if manager:
        manager.undo()


def redo(panel: CVPanelLike) -> None:
    """Повторить отменённое действие."""
    manager = getattr(panel, "_history_manager", None)
    if manager:
        manager.redo()


