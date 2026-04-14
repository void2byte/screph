from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    get_live_preview_state_key,
)
from screen_selector.cv.utils import get_logger


logger = get_logger(__name__)


# Эти списки используются для сериализации/восстановления состояния UI через settings_manager:
# см. save_control_values() и restore_ui_state() в соседнем модуле state.py.
CONTROL_ATTRS = [
    "alpha_slider",
    "color_r",
    "color_g",
    "color_b",
    "stroke_width",
    "dH",
    "dS",
    "dV",
]

TOGGLE_ATTRS = [
    "show_overlay_chk",
    "fill_overlay_chk",
    "per_segment_color_chk",
    "live_preview_chk",
    "apply_to_full_image_chk",
]


def connect_param_change_signals(panel):
    # Отслеживаем смену режима как "грязное состояние": пользователь мог поменять параметры
    # (в т.ч. через MethodParamsEditor, который живёт вне этого модуля).
    try:
        panel.mode_box.currentIndexChanged.connect(panel._mark_params_dirty)
    except Exception as exc:
        logger.debug("CVPanel params: failed to connect mode_box dirty signal: %s", exc)
    try:
        if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
            panel.single_method_box.currentIndexChanged.connect(panel._mark_params_dirty)
    except Exception as exc:
        logger.debug("CVPanel params: failed to connect single_method_box dirty signal: %s", exc)


def mark_params_dirty(panel, *args):
    # _params_dirty: используется для сценария "перед уходом/сменой выделения спросить, как сохранить".
    panel._params_dirty = True
    # Внешняя зависимость: panel.apply(force_save=False) — мягкое переприменение без записи результата
    # в постоянное хранилище (см. apply_handler.execute_apply и force_save).
    if panel.live_preview_chk.isChecked():
        panel.apply(force_save=False)
    save_control_values(panel)


def on_live_preview_toggled(panel, checked: bool):
    # Запоминаем состояние live preview отдельно для каждого режима алгоритма.
    state_key = get_live_preview_state_key(panel)
    if state_key:
        panel._live_preview_states[state_key] = checked
        try:
            # Внешняя зависимость: settings_manager — хранит настройки приложения между сессиями.
            sm = getattr(panel.mw, "settings_manager", None)
            if sm:
                sm.set_setting("cv_panel.live_preview_states", panel._live_preview_states)
        except Exception as exc:
            logger.debug("CVPanel params: failed to persist live preview states: %s", exc)
    panel.apply_now_btn.setVisible(not checked)
    if checked:
        # При включении live preview можно сразу обновить результат, если параметры менялись.
        if panel._params_dirty:
            panel.apply(force_save=False)
    save_control_values(panel)


def has_dirty_params(panel) -> bool:
    # "Грязность" имеет смысл только когда есть актуальное изображение/ROI.
    if not getattr(panel, "_params_dirty", False):
        return False
    if panel.last_roi is None:
        return False
    return True


def apply_or_save_if_dirty(panel, parent):
    # Используется как "охранный" шаг: не потерять изменения параметров,
    # если пользователь переключился/выделил другой элемент/уходит с панели.
    if not has_dirty_params(panel):
        return
    try:
        box = QMessageBox(parent)
    except Exception as exc:
        logger.debug("CVPanel params: failed to create dirty-params dialog: %s", exc)
        panel._params_dirty = False
        return
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(panel.tr("Изменены параметры анализа ROI"))
    box.setText(panel.tr("Параметры алгоритма были изменены. Как сохранить результат?"))
    overwrite_btn = box.addButton(panel.tr("Перезаписать"), QMessageBox.ButtonRole.AcceptRole)
    add_btn = box.addButton(panel.tr("Добавить как новый"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(panel.tr("Продолжить без сохранения"), QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(overwrite_btn)
    box.exec()
    clicked = box.clickedButton()
    if clicked == overwrite_btn:
        # Перезаписать: применяем с обычным force_save=True (по умолчанию).
        panel.apply()
    elif clicked == add_btn:
        # Добавить как новый: применяем без автосохранения, затем сохраняем маску отдельной операцией.
        prev = getattr(panel, "_auto_save_on_apply", True)
        panel._auto_save_on_apply = False
        try:
            panel.apply()
        finally:
            panel._auto_save_on_apply = prev
        try:
            panel.save_mask_to_results()
        except Exception as exc:
            logger.debug("CVPanel params: failed to save mask after add-as-new: %s", exc)
    panel._params_dirty = False


def save_control_values(panel):
    # Сохраняет часть значений виджетов в settings_manager, чтобы восстановить при следующем запуске.
    # Список полей строго ограничен CONTROL_ATTRS/TOGGLE_ATTRS, чтобы не сохранять "тяжёлые" данные.
    sm = getattr(panel.mw, "settings_manager", None)
    if not sm:
        return
    state = sm.get_setting("cv_panel.control_values", {}) or {}
    for name in CONTROL_ATTRS:
        w = getattr(panel, name, None)
        if w is None:
            continue
        try:
            state[name] = w.value()
        except Exception as exc:
            logger.debug(
                "CVPanel params: failed to snapshot control '%s' numeric value: %s",
                name,
                exc,
            )
            continue
    for name in TOGGLE_ATTRS:
        w = getattr(panel, name, None)
        if w is None:
            continue
        try:
            state[name] = bool(w.isChecked())
        except Exception as exc:
            logger.debug(
                "CVPanel params: failed to snapshot toggle '%s' checked state: %s",
                name,
                exc,
            )
            continue
    try:
        sm.set_setting("cv_panel.control_values", state)
    except Exception as exc:
        logger.debug("CVPanel params: failed to persist control values: %s", exc)
