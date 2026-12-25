import logging

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    UI_MODE_INVALID,
    UI_MODE_NO_PROCESSING,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_algo_visible_groups,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    restore_algo_mode_selection,
)
from screen_selector.cv.panel.settings_access import (
    cv_panel_settings_action,
    cv_panel_settings_for_panel,
    save_cv_panel_last_mode_for_panel,
)
from vision.model_settings_access import sam_autoload_for_panel
from .panel_block import set_block_available


logger = logging.getLogger(__name__)


def _update_auto_tune_toolbar_block_visibility(panel) -> None:
    controls = getattr(panel, "processing_agent_controls", None)
    if controls is not None:
        controls.refresh()
        return
    block = getattr(panel, "auto_tune_toolbar_block", None)
    if block is None:
        return

    widgets = (
        getattr(panel, "auto_tune_btn", None),
        getattr(panel, "delegate_algo_chk", None),
        getattr(panel, "auto_tune_mode_combo", None),
        getattr(panel, "auto_tune_model_combo", None),
        getattr(panel, "llm_debug_toggle_chk", None),
        getattr(panel, "auto_tune_prompt_mode_btn", None),
        getattr(panel, "auto_tune_prompt_mic_btn", None),
        getattr(panel, "llm_settings_btn", None),
        getattr(panel, "auto_tune_status_card", None),
    )

    for widget in widgets:
        try:
            if widget is None:
                continue
            # `isVisible()` stays False while the parent toolbar block itself is hidden
            # or the panel has not been shown yet, which can deadlock the whole row.
            if not widget.isHidden():
                block.setVisible(True)
                if getattr(panel, "auto_tune_section", None) is not None:
                    set_block_available(panel.auto_tune_section, True)
                return
        except Exception:
            continue

    block.setVisible(False)
    if getattr(panel, "auto_tune_section", None) is not None:
        set_block_available(panel.auto_tune_section, False)


def _set_metrics_text_safely(panel, text: str) -> None:
    try:
        from screen_selector.cv.history.integration import _set_translated_metrics_status

        _set_translated_metrics_status(panel, text, context="CVPanelMode")
    except Exception as exc:
        logger.debug("CVPanel: failed to update metrics label: %s", exc)


def _linear_pipeline_has_enabled_steps(panel) -> bool:
    editor = getattr(panel, "pipeline_editor", None)
    getter = getattr(editor, "get_spec", None)
    if not callable(getter):
        return True
    try:
        spec = getter()
        return any(
            bool(getattr(step, "enabled", False))
            for step in tuple(getattr(spec, "steps", ()) or ())
        )
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to inspect linear pipeline on mode change: %s",
            exc,
        )
        return True


def _graph_has_operation_nodes(panel) -> bool:
    editor = getattr(panel, "pipeline_editor", None)
    getter = getattr(editor, "get_runtime_graph_spec", None)
    if not callable(getter):
        return True
    try:
        from ..pipeline.method_graph_ui.models import GraphNodeRole

        spec = getter()
        if spec is None:
            # The graph runtime is not the active one; let apply decide.
            return True
        return any(
            bool(getattr(node, "enabled", True))
            and GraphNodeRole(node.role)
            in {GraphNodeRole.METHOD, GraphNodeRole.CONTROL}
            for node in tuple(getattr(spec, "nodes", ()) or ())
        )
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to inspect processing graph on mode change: %s",
            exc,
        )
        return True


def update_visible_groups_for_mode(panel):
    # mode_key: the "mode key" (does not always match the visible text).
    # Stored in the QComboBox as itemData(UserRole+1) to support localization/aliases.
    mode_key = get_current_algo_mode_key(panel)
    ui_mode = get_current_algo_ui_mode(panel)
    # Restoring a preset/method deliberately blocks combo signals. Refresh the
    # description from the same selected state instead of leaving an old hint.
    from .tooltips import update_algo_mode_tooltip

    update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())
    # External dependency: get_algo_visible_groups defines the set of UI groups for a given mode.
    visible = set(get_algo_visible_groups(ui_mode))
    visible.add("single_method_row")
    all_keys = [
        "single_method_row",
        "point_prompt_group",
        "method_params_group",
        "pipeline_linear_group",
        "pipeline_graph_group",
    ]
    for key in all_keys:
        grp = getattr(panel, key, None)
        if grp is not None:
            set_block_available(grp, key in visible)
    pipeline_stage = getattr(panel, "pipeline_stage", None)
    if pipeline_stage is not None:
        pipeline_stage.setVisible(ui_mode in {UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH})
    automatic_section = getattr(panel, "automatic_section", None)
    if automatic_section is not None:
        set_block_available(automatic_section, ui_mode not in {UI_MODE_INVALID, UI_MODE_NO_PROCESSING})
    point_prompt_group = getattr(panel, "point_prompt_group", None)
    point_prompt_methods = getattr(panel, "point_prompt_method_box", None)
    if point_prompt_group is not None:
        set_block_available(point_prompt_group,
            ui_mode not in {UI_MODE_INVALID, UI_MODE_NO_PROCESSING}
            and point_prompt_methods is not None
            and point_prompt_methods.count() > 0
        )
    refresh_point_prompt = getattr(
        panel,
        "refresh_point_prompt_correction_ui",
        None,
    )
    if callable(refresh_point_prompt):
        refresh_point_prompt()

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
            QCoreApplication.translate('CVPanelMode', "Выбран некорректный режим обработки. Проверьте состояние панели.")
        )
    else:
        panel.apply_to_full_image_chk.setEnabled(True)

    if ui_mode == UI_MODE_NO_PROCESSING:
        # The reset logic must not be triggered while the state is being restored.
        if not getattr(panel, "_restoring_ui_state", False):
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(False)
            panel.apply_to_full_image_chk.blockSignals(False)
        panel.apply_to_full_image_chk.setToolTip(
            QCoreApplication.translate('CVPanelMode', "Выберите алгоритм обработки")
        )
    else:
        panel.apply_to_full_image_chk.setToolTip(
            QCoreApplication.translate('CVPanelMode',
                "Обработать всё изображение (не только выделенный ROI).\n"
                "При включении нажмите «Запустить и сохранить» для обработки всего изображения."
            )
        )

    try:
        if hasattr(panel, "method_params_editor") and panel.method_params_editor:
            if "method_params_group" in visible:
                # External dependency: MethodParamsEditor itself decides which controls/parameters to show.
                panel.method_params_editor.set_mode(mode_key)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to sync method params editor mode=%s: %s",
            mode_key,
            exc,
        )

    # The set of modes for which the auto-tune button and algorithm delegation UI are visible.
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
        panel.auto_tune_btn.setVisible(False)
        panel.delegate_algo_chk.setVisible(True)
        if hasattr(panel, "auto_tune_mode_combo") and panel.auto_tune_mode_combo is not None:
            panel.auto_tune_mode_combo.setVisible(True)
        if hasattr(panel, "auto_tune_model_combo") and panel.auto_tune_model_combo is not None:
            panel.auto_tune_model_combo.setVisible(True)
        if hasattr(panel, "llm_debug_toggle_chk") and panel.llm_debug_toggle_chk is not None:
            panel.llm_debug_toggle_chk.setVisible(True)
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
        if hasattr(panel, "auto_tune_mode_combo") and panel.auto_tune_mode_combo is not None:
            panel.auto_tune_mode_combo.setVisible(False)
        if hasattr(panel, "auto_tune_model_combo") and panel.auto_tune_model_combo is not None:
            panel.auto_tune_model_combo.setVisible(False)
        if hasattr(panel, "llm_debug_toggle_chk") and panel.llm_debug_toggle_chk is not None:
            panel.llm_debug_toggle_chk.setVisible(False)
        if hasattr(panel, "auto_tune_prompt_mode_btn") and panel.auto_tune_prompt_mode_btn is not None:
            panel.auto_tune_prompt_mode_btn.setVisible(False)
        if hasattr(panel, "auto_tune_prompt_mic_btn") and panel.auto_tune_prompt_mic_btn is not None:
            panel.auto_tune_prompt_mic_btn.setVisible(False)
        panel.llm_settings_btn.setVisible(False)
        if hasattr(panel, "auto_tune_status_card"):
            panel.auto_tune_status_card.setVisible(False)
        if hasattr(panel, "auto_tune_status_label"):
            panel.auto_tune_status_label.setVisible(False)

    if hasattr(panel, "auto_apply_future_chk"):
        panel.auto_apply_future_chk.setVisible(ui_mode != UI_MODE_NO_PROCESSING)
    if hasattr(panel, "auto_recalculate_result_chk"):
        panel.auto_recalculate_result_chk.setVisible(
            ui_mode not in {UI_MODE_INVALID, UI_MODE_NO_PROCESSING}
        )
    _update_auto_tune_toolbar_block_visibility(panel)
    controller = getattr(panel, "method_selection", None)
    if controller is not None:
        controller.sync()


def _project_mode_change(panel, mode_key, ui_mode) -> bool:
    """Show the selected mode and remember it; False stops the mode change."""
    try:
        update_visible_groups_for_mode(panel)
        try:
            save_last_mode(panel)
        except Exception as exc:
            logger.debug("CVPanel: failed to persist last mode: %s", exc)
    except Exception:
        logger.exception(
            "CVPanel: failed to update UI for mode change mode=%s ui_mode=%s",
            mode_key,
            ui_mode,
        )
        return False
    if ui_mode == UI_MODE_INVALID or mode_key == ALGO_MODE_INVALID:
        _set_metrics_text_safely(
            panel,
            QT_TRANSLATE_NOOP('CVPanelMode', "Выбран некорректный режим обработки. Проверьте список режимов."),
        )
        return False
    try:
        if hasattr(panel, "method_params_editor") and panel.method_params_editor:
            panel.method_params_editor.set_mode(mode_key)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to set method params editor after mode change mode=%s: %s",
            mode_key,
            exc,
        )
    return True


def on_mode_changed(panel, *args):
    from screen_selector.cv.methods.core.model_preloader import cancel_preload
    cancel_preload(panel)  # Including restoration/invalid-mode early returns.
    # Central point of reaction to a mode change: updates the UI and (by default) reruns apply().
    mode_key = get_current_algo_mode_key(panel)
    ui_mode = get_current_algo_ui_mode(panel)
    # The mode, the parameters of a newly opened operation and the editor tab
    # are written by different owners; one mode change is one settings commit.
    with cv_panel_settings_action(panel):
        projected = _project_mode_change(panel, mode_key, ui_mode)
    if not projected:
        return

    if bool(getattr(panel, "_restoring_selection_analysis_state", False)):
        logger.debug(
            "CVPanel: projected object-specific ROI processing state without recalculation"
        )
        return

    from ..pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        scope.authored()
        return

    # Preload the SAM model when a SAM method is selected
    try:
        from screen_selector.cv.methods.core.model_preloader import (
            is_sam_mode,
            preload_model,
            cancel_preload,
        )

        if is_sam_mode(mode_key) and sam_autoload_for_panel(panel):
            preload_model(panel, mode_key)
        else:
            cancel_preload(panel)
    except Exception as exc:
        logger.debug("SAM preload skipped: %s", exc)

    if (
        ui_mode == UI_MODE_PIPELINE_LINEAR
        and not _linear_pipeline_has_enabled_steps(panel)
    ):
        panel._params_dirty = False
        _set_metrics_text_safely(
            panel,
            QT_TRANSLATE_NOOP(
                "CVPanelMode",
                "Цепочка пуста. Добавьте или включите хотя бы один шаг.",
            ),
        )
        logger.info(
            "CVPanel: empty linear pipeline selected; automatic apply skipped"
        )
        return

    if (
        ui_mode == UI_MODE_PIPELINE_GRAPH
        and not _graph_has_operation_nodes(panel)
    ):
        # Opening an empty graph is not a failed calculation.
        panel._params_dirty = False
        _set_metrics_text_safely(
            panel,
            QT_TRANSLATE_NOOP(
                "CVPanelMode",
                "В графе нет операций. Добавьте хотя бы одну операцию.",
            ),
        )
        logger.info(
            "CVPanel: processing graph without operations selected; "
            "automatic apply skipped"
        )
        return

    request_recalculate = getattr(panel, "request_auto_recalculate_result", None)
    if callable(request_recalculate):
        request_recalculate("mode_changed")
    else:
        panel.apply()


def save_last_mode(panel):
    from ..pipeline.authoring_scope import active_authoring_scope
    if active_authoring_scope(panel) is not None:
        return
    # Save the last selected mode so that it can be restored at the next launch.
    try:
        state = {
            "ui_mode": get_current_algo_ui_mode(panel),
            "single_method": get_current_algo_mode_key(panel),
        }
        save_cv_panel_last_mode_for_panel(panel, state)
    except Exception as exc:
        logger.debug(
            "CVPanel: failed to save last mode state=%s: %s",
            state if "state" in locals() else None,
            exc,
        )


def restore_last_mode(panel):
    # Restoring the last mode: it is important not to trigger currentTextChanged signals.
    try:
        last_mode = cv_panel_settings_for_panel(panel).last_mode
        if isinstance(last_mode, dict) and last_mode:
            if restore_algo_mode_selection(panel, last_mode, emit_signal=False):
                update_visible_groups_for_mode(panel)
                return
        if last_mode:
            logger.debug("CVPanel: ignoring obsolete text-only mode selection")
    except Exception as exc:
        logger.debug("CVPanel: failed to restore last mode: %s", exc)


def reset_params(panel):
    # Reset the algorithm parameters to defaults via MethodParamsEditor, then apply().
    mode = get_current_algo_mode_key(panel)
    if hasattr(panel, "method_params_editor") and panel.method_params_editor:
        panel.method_params_editor.set_mode(mode)
        panel.method_params_editor.reset_to_defaults()
    panel.apply()
