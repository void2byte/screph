"""
Режимы работы сегментации: применение ко всему изображению и выбор сегментов кликом.
"""

import logging

from . import SEGMENTATION_CLICK_MODES
from screen_selector.cv.panel.constants import get_current_algo_mode_key

logger = logging.getLogger(__name__)


def on_apply_to_full_image_toggled(panel, checked: bool):
    """
    Обработчик переключения режима 'Всё изображение' для панели CV.
    """
    if checked:
        base = panel.mw.canvas_view.base_pixmap
        if not base or base.isNull():
            logger.warning("CVPanel: Нет изображения для обработки")
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
            return
        mode = get_current_algo_mode_key(panel)
        if mode == "без обработки":
            logger.warning("CVPanel: Выберите алгоритм обработки")
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
            return
        logger.info("CVPanel: Режим 'Всё изображение' включён. Применяю %s...", mode)
        panel.apply()
        if mode in SEGMENTATION_CLICK_MODES:
            enable_segment_click_mode(panel)
    else:
        disable_segment_click_mode(panel)
        panel._clear_full_image_data()
        logger.info("CVPanel: Режим 'Всё изображение' выключен, полная маска очищена")
    try:
        sm = getattr(panel.mw, "settings_manager", None)
        if sm:
            sm.set_setting(
                "cv_panel.apply_to_full_image",
                bool(panel.apply_to_full_image_chk.isChecked()),
            )
    except Exception:
        pass


def enable_segment_click_mode(panel):
    """
    Включает режим выбора сегмента кликом и переводит тулбар в режим SELECT.
    """
    panel._segment_click_handler.enable()
    try:
        if hasattr(panel.mw, "set_mode"):
            panel.mw.set_mode("select")
            logger.debug(
                "CVPanel: Панель инструментов переключена в режим SELECT для выбора сегментов"
            )
    except Exception as e:
        logger.warning(
            "CVPanel: Не удалось переключить режим панели инструментов: %s", e
        )


def disable_segment_click_mode(panel):
    """
    Выключает режим выбора сегмента кликом и очищает overlay.
    """
    panel._segment_click_handler.disable()
    try:
        if hasattr(panel.mw, "canvas_view") and hasattr(
            panel.mw.canvas_view, "cv_overlay_image"
        ):
            panel.mw.canvas_view.cv_overlay_image = None
            panel.mw.canvas_view.update()
    except Exception:
        pass


def is_segment_click_mode_active(panel) -> bool:
    """
    Проверяет, активен ли режим выбора сегмента кликом.
    """
    return panel._segment_click_handler.is_active


def on_toolbar_mode_changed(panel, new_mode: str):
    """
    Реагирует на смену режима тулбара — отключает выбор сегментов для неселектных режимов.
    """
    if not panel._segment_click_handler.is_active:
        return
    non_select_modes = [
        "resize",
        "move",
        "create",
        "create_ellipse",
        "create_polygon",
        "create_lasso",
        "hierarchy",
    ]
    if new_mode.lower() in non_select_modes:
        logger.info(
            "CVPanel: Режим панели инструментов изменён на '%s', отключаю режим выбора сегментов",
            new_mode,
        )
        disable_segment_click_mode(panel)
