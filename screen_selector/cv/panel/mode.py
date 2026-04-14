import logging

from PySide6.QtCore import Qt

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    UI_MODE_CURSOR_PICK,
    UI_MODE_INVALID,
    UI_MODE_NO_PROCESSING,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_algo_visible_groups,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    get_live_preview_state_key,
    restore_algo_mode_selection,
)


logger = logging.getLogger(__name__)


def _set_metrics_text_safely(panel, text: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("CVPanel: failed to update metrics label: %s", exc)


def update_visible_groups_for_mode(panel):
    # mode_key: "ключ режима" (не всегда совпадает с видимым текстом).
    # Сохраняется в QComboBox как itemData(UserRole+1), чтобы поддерживать локализацию/алиасы.
    mode_key = get_current_algo_mode_key(panel)
    ui_mode = get_current_algo_ui_mode(panel)
    # Внешняя зависимость: get_algo_visible_groups задаёт набор UI-групп для конкретного режима.
    visible = set(get_algo_visible_groups(ui_mode))
    all_keys = [
        "single_method_row",
        "cursor_pick_group",
        "method_params_group",
        "pipeline_linear_group",
        "pipeline_graph_group",
    ]
    for key in all_keys:
        grp = getattr(panel, key, None)
        if grp is not None:
            grp.setVisible(key in visible)

    if ui_mode in {UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH}:
        try:
            workspace = getattr(panel, "pipeline_editor", None)
            selector = getattr(workspace, "select_runtime_mode", None)
            if callable(selector):
                selector(ui_mode)
        except Exception as exc:
            logger.debug("CVPanel: failed to sync pipeline runtime mode: %s", exc)

    if ui_mode == UI_MODE_INVALID or mode_key == ALGO_MODE_INVALID:
        panel.apply_to_full_image_chk.setEnabled(False)
        panel.apply_to_full_image_chk.setToolTip(
            panel.tr("Выбран некорректный режим обработки. Проверьте состояние панели.")
        )
    else:
        panel.apply_to_full_image_chk.setEnabled(True)

    if ui_mode == UI_MODE_NO_PROCESSING:
        # При восстановлении состояния нельзя триггерить логику сброса.
        if not getattr(panel, "_restoring_ui_state", False):
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
        panel.apply_to_full_image_chk.setToolTip(
            panel.tr("Выберите алгоритм обработки")
        )
    else:
        panel.apply_to_full_image_chk.setToolTip(
            panel.tr(
                "Обработать всё изображение (не только выделенный ROI).\n"
                "При включении нажмите 'Применить' для обработки всего скриншота."
            )
        )

    try:
        if hasattr(panel, "method_params_editor") and panel.method_params_editor:
            if "method_params_group" in visible:
                # Внешняя зависимость: MethodParamsEditor сам решает, какие контролы/параметры показывать.
                panel.method_params_editor.set_mode(mode_key)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to sync method params editor mode=%s: %s",
            mode_key,
            exc,
        )

    # Набор режимов, для которых видна кнопка автоподбора и UI делегирования алгоритма.
    auto_tune_supported = {
        "Edges",
        "Color",
        "Color-KMeans",
        "Text / OCR",
        "Seg-GrabCut",
        "Seg-Watershed",
        "Hough-Lines",
        "Hough-Circles",
        "Contours",
        "Connected-Components",
        "MSER",
    }
    if ui_mode == UI_MODE_SINGLE_METHOD and mode_key in auto_tune_supported:
        panel.auto_tune_btn.setVisible(True)
        panel.delegate_algo_chk.setVisible(True)
        panel.llm_settings_btn.setVisible(True)
        if hasattr(panel, "auto_tune_status_card"):
            panel.auto_tune_status_card.setVisible(True)
        if hasattr(panel, "auto_tune_status_label"):
            panel.auto_tune_status_label.setVisible(True)
        try:
            from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

            refresh_panel_auto_tune_ui(panel)
        except Exception as exc:
            logger.debug(
                "CVPanel: failed to refresh auto-tune UI for mode=%s: %s",
                mode_key,
                exc,
            )
    else:
        panel.auto_tune_btn.setVisible(False)
        panel.delegate_algo_chk.setVisible(False)
        panel.llm_settings_btn.setVisible(False)
        if hasattr(panel, "auto_tune_status_card"):
            panel.auto_tune_status_card.setVisible(False)
        if hasattr(panel, "auto_tune_status_label"):
            panel.auto_tune_status_label.setVisible(False)

    if hasattr(panel, "auto_apply_future_chk"):
        panel.auto_apply_future_chk.setVisible(ui_mode != UI_MODE_NO_PROCESSING)


def on_mode_changed(panel, *args):
    # Центральная точка реакции на смену режима: обновляет UI и (по умолчанию) перезапускает apply().
    mode_key = get_current_algo_mode_key(panel)
    ui_mode = get_current_algo_ui_mode(panel)
    state_key = get_live_preview_state_key(panel)
    try:
        update_visible_groups_for_mode(panel)
        try:
            save_last_mode(panel)
        except Exception as exc:
            logger.debug("CVPanel: failed to persist last mode: %s", exc)
    except Exception as exc:
        logger.exception(
            "CVPanel: failed to update UI for mode change mode=%s ui_mode=%s",
            mode_key,
            ui_mode,
        )
        return
    saved_state = panel._live_preview_states.get(state_key)
    if saved_state is None:
        saved_state = panel._live_preview_states.get(mode_key, True)
    panel.live_preview_chk.blockSignals(True)
    panel.live_preview_chk.setChecked(saved_state)
    panel.live_preview_chk.blockSignals(False)
    panel.apply_now_btn.setVisible(not saved_state)
    if ui_mode == UI_MODE_INVALID or mode_key == ALGO_MODE_INVALID:
        _set_metrics_text_safely(
            panel,
            panel.tr("Выбран некорректный режим обработки. Проверьте список режимов."),
        )
        return
    try:
        if hasattr(panel, "method_params_editor") and panel.method_params_editor:
            panel.method_params_editor.set_mode(mode_key)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to set method params editor after mode change mode=%s: %s",
            mode_key,
            exc,
        )

    # Предзагрузка SAM-модели при выборе SAM-метода
    try:
        from screen_selector.cv.methods.core.model_preloader import (
            is_sam_mode,
            preload_model,
        )

        autoload = True
        try:
            sm = getattr(panel.mw, "settings_manager", None)
            if sm:
                autoload = sm.get_setting("sam.autoload", True, expected_type=bool)
        except Exception as exc:
            logger.debug("CVPanel: failed to read SAM autoload setting: %s", exc)

        if is_sam_mode(mode_key) and autoload:
            preload_model(panel, mode_key)
    except Exception as exc:
        logger.debug("SAM preload skipped: %s", exc)

    # Внешняя зависимость: apply() уходит в apply_handler.execute_apply и обновляет last_* и overlay.
    panel.apply()


def save_last_mode(panel):
    # Сохранение последнего выбранного режима, чтобы при следующем запуске восстановить его.
    try:
        state = {
            "ui_mode": get_current_algo_ui_mode(panel),
            "single_method": get_current_algo_mode_key(panel),
        }
        if hasattr(panel.mw, "settings_manager") and panel.mw.settings_manager:
            panel.mw.settings_manager.set_setting("cv_panel.last_mode", state)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to save last mode state=%s: %s",
            state if "state" in locals() else None,
            exc,
        )


def restore_last_mode(panel):
    # Восстановление последнего режима: важно не дёргать сигналы currentTextChanged.
    try:
        if hasattr(panel.mw, "settings_manager") and panel.mw.settings_manager:
            last_mode = panel.mw.settings_manager.get_setting(
                "cv_panel.last_mode", None
            )
            if isinstance(last_mode, dict) and last_mode:
                if restore_algo_mode_selection(panel, last_mode, emit_signal=False):
                    update_visible_groups_for_mode(panel)
                    return
            if last_mode:
                legacy_state = {
                    "ui_mode": get_current_algo_ui_mode(panel),
                    "single_method": str(last_mode),
                }
                if str(last_mode) == "Под курсором":
                    legacy_state["ui_mode"] = UI_MODE_CURSOR_PICK
                elif str(last_mode) == "без обработки":
                    legacy_state["ui_mode"] = UI_MODE_NO_PROCESSING
                elif str(last_mode) == "Pipeline":
                    legacy_state["ui_mode"] = UI_MODE_PIPELINE_LINEAR
                elif str(last_mode) == "Граф методов":
                    legacy_state["ui_mode"] = UI_MODE_PIPELINE_GRAPH
                if restore_algo_mode_selection(panel, legacy_state, emit_signal=False):
                    update_visible_groups_for_mode(panel)
    except Exception as exc:
        logger.debug("CVPanel: failed to restore last mode: %s", exc)


def reset_params(panel):
    # Сброс параметров алгоритма к дефолтным через MethodParamsEditor и последующий apply().
    mode = get_current_algo_mode_key(panel)
    if hasattr(panel, "method_params_editor") and panel.method_params_editor:
        panel.method_params_editor.set_mode(mode)
        panel.method_params_editor.reset_to_defaults()
    panel.apply()
