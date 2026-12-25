
from ui_common.compact_icons import set_compact_icon
import logging

from PySide6.QtCore import QCoreApplication, Qt

from screen_selector.cv.panel import constants as cvp_constants
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel.help import (
    get_algo_mode_tooltips,
    get_segment_mode_tooltips,
    init_cv_tooltips,
    retranslate_help_buttons,
)
from screen_selector.cv.panel.method_catalog import available_single_method_entries

logger = logging.getLogger(__name__)


def retranslate_selection_context_status(panel) -> None:
    """Render the selection status again from its canonical semantic state."""
    from screen_selector.cv.history import (
        mark_context_current,
        mark_context_edit_pending,
        mark_context_stale,
    )

    status = str(getattr(panel, "_selection_context_status", "current") or "current")
    if status == "current":
        mark_context_current(panel)
    elif status == "editing":
        mark_context_edit_pending(panel)
    elif status == "stale":
        mark_context_stale(
            panel,
            str(getattr(panel, "_selection_context_stale_reason", "") or ""),
        )
    else:
        raise ValueError(f"Unknown CV selection context status: {status!r}")


def retranslate_presentation_panel(panel) -> None:
    """Retranslate the compact presentation role without main-panel controls."""
    mode_labels = {
        "no_processing": QCoreApplication.translate("panel", "Без обработки"),
        "single_method": QCoreApplication.translate("panel", "Одна операция"),
        "pipeline_linear": QCoreApplication.translate("panel", "Цепочка"),
        "pipeline_graph": QCoreApplication.translate("panel", "Граф"),
    }
    for index in range(panel.mode_box.count()):
        key = str(
            panel.mode_box.itemData(index, cvp_constants.MODE_KEY_ROLE)
            or panel.mode_box.itemData(index)
            or ""
        )
        if key in mode_labels:
            panel.mode_box.setItemText(index, mode_labels[key])

    selected_method_key = cvp_constants.get_current_single_method_key(panel)
    panel.single_method_box.blockSignals(True)
    try:
        cvp_constants.populate_single_method_box(
            panel,
            panel.single_method_box,
            selected_method_key,
            method_entries=available_single_method_entries(
                panel,
                presentation=True,
            ),
        )
    finally:
        panel.single_method_box.blockSignals(False)

    panel.apply_to_full_image_chk.setText(
        QCoreApplication.translate("panel", "Всё изображение")
    )
    set_compact_icon(
        panel.reset_btn,
        QCoreApplication.translate("panel", "Сбросить параметры"),
        glyph="reset",
    )
    retranslate = getattr(panel.method_params_editor, "retranslate_ui", None)
    if callable(retranslate):
        retranslate()
    panel.pipeline_editor.retranslate_ui()


def _rebuild_mode_box(panel) -> None:
    selected_ui_mode_key = cvp_constants.get_current_algo_ui_mode(panel)
    selected_method_key = cvp_constants.get_current_single_method_key(panel)

    panel.mode_box.blockSignals(True)
    cvp_constants.populate_algo_mode_box(panel, panel.mode_box, selected_ui_mode_key)
    panel.mode_box.blockSignals(False)

    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        panel.single_method_box.blockSignals(True)
        cvp_constants.populate_single_method_box(
            panel,
            panel.single_method_box,
            selected_method_key,
            method_entries=available_single_method_entries(panel),
        )
        panel.single_method_box.blockSignals(False)


def _rebuild_segment_mode_box(panel) -> None:
    selected_mode_key = cvp_constants.get_current_segment_mode_key(panel)

    panel.save_segments_mode_box.blockSignals(True)
    cvp_constants.populate_segment_mode_box(
        panel, panel.save_segments_mode_box, selected_mode_key
    )
    panel.save_segments_mode_box.blockSignals(False)


def _rebuild_data_combo(combo_box, items, selected_data: str | None) -> None:
    combo_box.blockSignals(True)
    combo_box.clear()

    selected_index = -1
    for text, data in items:
        combo_box.addItem(text, data)
        idx = combo_box.count() - 1
        if data == selected_data:
            selected_index = idx

    if selected_index >= 0:
        combo_box.setCurrentIndex(selected_index)
    combo_box.blockSignals(False)


def _rebuild_geometry_combos(panel) -> None:
    current_segment_geometry = panel.segment_geometry_box.currentData() or "rect"
    _rebuild_data_combo(
        panel.segment_geometry_box,
        [
            (QCoreApplication.translate("panel", "Рамка"), "rect"),
            (QCoreApplication.translate("panel", "Контур (лассо)"), "polygon"),
        ],
        current_segment_geometry,
    )
    panel.segment_geometry_box.setToolTip(
        QCoreApplication.translate(
            "panel",
            "Режим обводки сегментов:\n"
            "• Рамка — прямоугольник по границам объекта\n"
            "• Контур (лассо) — точная обводка по границе сегментации",
        )
    )

    current_add_mode = panel.add_mode_box.currentData() or "polygon"
    _rebuild_data_combo(
        panel.add_mode_box,
        [
            (QCoreApplication.translate("panel", "Многоугольник"), "polygon"),
            (QCoreApplication.translate("panel", "Прямоугольник"), "rect"),
        ],
        current_add_mode,
    )


def _apply_algo_tooltip_items(panel) -> None:
    panel._algo_mode_tooltips = get_algo_mode_tooltips(panel)
    for i in range(panel.mode_box.count()):
        mode_key = panel.mode_box.itemData(i, Qt.ItemDataRole.UserRole + 1)
        if not mode_key:
            mode_key = panel.mode_box.itemText(i)
        tip = panel._algo_mode_tooltips.get(mode_key)
        if tip:
            panel.mode_box.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)
    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        for i in range(panel.single_method_box.count()):
            mode_key = panel.single_method_box.itemData(i, Qt.ItemDataRole.UserRole + 1)
            if not mode_key:
                mode_key = panel.single_method_box.itemText(i)
            tip = panel._algo_mode_tooltips.get(mode_key)
            if tip:
                panel.single_method_box.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)
    cvp_tooltips.update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())


def retranslate_panel(panel):
    if hasattr(panel, "depth_result_button"):
        panel.depth_result_button.setText(QCoreApplication.translate("DepthCVMethod", "Просмотреть карту глубины…"))
    from screen_selector.cv.panel.compute_cost_control import (
        retranslate_compute_cost_control,
    )

    retranslate_compute_cost_control(panel)
    if hasattr(panel, "variant_lab_button"):
        panel.variant_lab_button.setText(QCoreApplication.translate("VariantLabWidget", "Варианты"))
        panel.variant_lab_button.setAccessibleName(QCoreApplication.translate("VariantLabWidget", "Открыть сравнение вариантов"))
    panel.lbl_preset.setText(QCoreApplication.translate("panel", "Набор параметров"))
    from screen_selector.cv.presets.manager import retranslate_presets

    retranslate_presets(panel)
    panel.lbl_alpha.setText(
        QCoreApplication.translate("panel", "Прозрачность наложения")
    )
    panel.lbl_r.setText(QCoreApplication.translate("panel", "R"))
    panel.lbl_g.setText(QCoreApplication.translate("panel", "G"))
    panel.lbl_b.setText(QCoreApplication.translate("panel", "B"))
    panel.lbl_session.setText(QCoreApplication.translate("panel", "Сессия"))
    panel.lbl_recent.setText(QCoreApplication.translate("panel", "Недавние"))
    panel.lbl_stroke.setText(QCoreApplication.translate("panel", "Толщина контура"))
    panel.lbl_segment_geometry.setText(QCoreApplication.translate("panel", "Обводка"))
    panel.single_method_label.setText(
        QCoreApplication.translate("panel", "Операция")
    )
    from .panel_layout import align_scheme_form_labels

    align_scheme_form_labels(panel)
    controller = getattr(panel, "method_selection", None)
    if controller is not None:
        controller.retranslate_ui()
    panel.point_prompt_method_label.setText(
        QCoreApplication.translate("panel", "Операция")
    )
    panel.point_prompt_scope_label.setText(
        QCoreApplication.translate("panel", "Область")
    )
    panel.point_prompt_enabled_chk.setText(
        QCoreApplication.translate("panel", "Инструмент активен")
    )
    panel.point_prompt_auto_chk.setText(
        QCoreApplication.translate("panel", "Автовыбор операции")
    )
    panel.point_prompt_brush_label.setText(QCoreApplication.translate("panel", "Brush"))
    panel.point_prompt_brush_radius_label.setText(
        QCoreApplication.translate("panel", "Radius")
    )
    panel.point_prompt_start_correction_btn.setText(
        QCoreApplication.translate("panel", "Начать correction")
    )
    set_compact_icon(
        panel.point_prompt_correction_undo_btn,
        QCoreApplication.translate("panel", "Отменить исправление маски"),
        glyph="undo",
    )
    set_compact_icon(
        panel.point_prompt_correction_redo_btn,
        QCoreApplication.translate("panel", "Повторить исправление маски"),
        glyph="redo",
    )
    panel.point_prompt_cancel_correction_btn.setText(
        QCoreApplication.translate("panel", "Cancel")
    )
    panel.point_prompt_remove_islands_btn.setText(
        QCoreApplication.translate("panel", "Удалить островки")
    )
    panel.point_prompt_fill_holes_btn.setText(
        QCoreApplication.translate("panel", "Заполнить отверстия")
    )
    panel.point_prompt_min_component_btn.setText(
        QCoreApplication.translate("panel", "Мин. компонент")
    )
    panel.point_prompt_simplify_btn.setText(
        QCoreApplication.translate("panel", "Simplify")
    )
    panel.point_prompt_vector_preview_btn.setText(
        QCoreApplication.translate("panel", "Geometry V1 preview")
    )
    panel.point_prompt_publish_correction_btn.setText(
        QCoreApplication.translate("panel", "Publish correction")
    )
    panel.point_prompt_apply_selected_btn.setText(
        QCoreApplication.translate("panel", "Apply selected")
    )
    if panel.point_prompt_correction_operation_box.count() >= 2:
        panel.point_prompt_correction_operation_box.setItemText(
            0,
            QCoreApplication.translate("panel", "Add"),
        )
        panel.point_prompt_correction_operation_box.setItemText(
            1,
            QCoreApplication.translate("panel", "Subtract"),
        )

    panel.save_btn.setText(QCoreApplication.translate("panel", "Сохранить"))
    panel.add_btn.setText(QCoreApplication.translate("panel", "Добавить как элементы"))
    set_compact_icon(
        panel.reset_btn,
        QCoreApplication.translate("panel", "Сбросить параметры"),
        glyph="reset",
    )
    from ..pipeline.authoring_scope import active_trial_scope
    trial = active_trial_scope(panel)
    panel.apply_now_btn.setText(
        QCoreApplication.translate("TrialEditorScope", "Пересчитать проверку") if trial else
        QCoreApplication.translate("panel", "Запустить и сохранить")
    )
    panel.apply_now_btn.setToolTip(
        QCoreApplication.translate("TrialEditorScope", "Пересчитать пробный результат без изменения разметки и обычных результатов.") if trial else QCoreApplication.translate(
            "panel",
            "Запустить текущую операцию, цепочку или граф и сохранить результат",
        )
    )
    panel.clear_overlay_btn.setText(
        QCoreApplication.translate("panel", "Очистить наложение")
    )
    panel.show_overlay_chk.setText(
        QCoreApplication.translate("panel", "Показать наложение")
    )
    panel.fill_overlay_chk.setText(QCoreApplication.translate("panel", "Заливка маски"))
    set_compact_icon(
        panel.pipette_btn,
        QCoreApplication.translate("panel", "Пипетка HSV"),
        glyph="pipette",
    )
    set_compact_icon(
        panel.pick_color_btn,
        QCoreApplication.translate("panel", "Цвет наложения"),
        glyph="palette",
    )
    panel.export_svg_btn.setText(QCoreApplication.translate("panel", "Экспорт SVG"))
    panel.export_png_btn.setText(QCoreApplication.translate("panel", "Экспорт PNG"))
    panel.export_mask_svg_btn.setText(
        QCoreApplication.translate("panel", "Экспорт маски SVG")
    )
    panel.export_mask_png_btn.setText(
        QCoreApplication.translate("panel", "Экспорт маски PNG")
    )
    panel.export_presets_btn.setText(
        QCoreApplication.translate("panel", "Экспорт наборов параметров")
    )
    panel.save_preset_btn.setText(
        QCoreApplication.translate("panel", "Сохранить набор параметров…")
    )
    panel.import_preset_btn.setText(
        QCoreApplication.translate("panel", "Импортировать набор параметров…")
    )
    panel.save_to_results_btn.setText(
        QCoreApplication.translate("panel", "Добавить маску в результаты")
    )
    panel.save_segments_btn.setText(
        QCoreApplication.translate("panel", "Сохранить сегменты")
    )
    set_compact_icon(
        panel.edit_segment_colors_btn,
        QCoreApplication.translate("panel", "Настроить цвета сегментов"),
        glyph="palette-layers",
    )
    panel.apply_to_full_image_chk.setText(
        QCoreApplication.translate("panel", "Всё изображение")
    )
    panel.per_segment_color_chk.setText(
        QCoreApplication.translate("panel", "Цвет для каждого сегмента")
    )
    if hasattr(panel, "algo_group"):
        panel.algo_group.setTitle(
            QCoreApplication.translate("panel", "Построение схемы")
        )
    if hasattr(panel, "method_params_group") and panel.method_params_group is not None:
        panel.method_params_group.setTitle(
            QCoreApplication.translate("panel", "Параметры шага")
        )
    if hasattr(panel, "cv_configuration_stage_group"):
        panel.cv_configuration_stage_group.setTitle(
            QCoreApplication.translate("panel", "Настройка обработки")
        )
    if hasattr(panel, "overlay_group"):
        panel.overlay_group.setTitle(QCoreApplication.translate("panel", "Наложение"))
    if hasattr(panel, "preview_overlay_group"):
        panel.preview_overlay_group.setTitle(
            QCoreApplication.translate("panel", "Превью и наложение")
        )
    if (
        hasattr(panel, "pipeline_linear_group")
        and panel.pipeline_linear_group is not None
    ):
        panel.pipeline_linear_group.setTitle(
            QCoreApplication.translate("panel", "Цепочка")
        )
    if (
        hasattr(panel, "pipeline_graph_group")
        and panel.pipeline_graph_group is not None
    ):
        panel.pipeline_graph_group.setTitle(
            QCoreApplication.translate("panel", "Граф обработки")
        )
    if hasattr(panel, "cv_workspace_stage_group"):
        panel.cv_workspace_stage_group.setTitle(
            QCoreApplication.translate("panel", "Инструменты режима")
        )
    if hasattr(panel, "session_group"):
        panel.session_group.setTitle(QCoreApplication.translate("panel", "Сессия"))
    if hasattr(panel, "point_prompt_group"):
        panel.point_prompt_group.setTitle(
            QCoreApplication.translate("panel", "Point prompt")
        )
    if hasattr(panel, "segments_group") and panel.segments_group is not None:
        panel.segments_group.setTitle(
            QCoreApplication.translate("panel", "Сохранение сегментов")
        )
    if hasattr(panel, "actions_group"):
        panel.actions_group.setTitle(QCoreApplication.translate("panel", "Действия"))
    if hasattr(panel, "pipette_group"):
        panel.pipette_group.setTitle(QCoreApplication.translate("panel", "Пипетка HSV"))
    if hasattr(panel, "secondary_controls_group"):
        panel.secondary_controls_group.setTitle(
            QCoreApplication.translate(
                "panel",
                "Сессия, экспорт и доп. действия",
            )
        )

    try:
        if hasattr(panel, "delegate_algo_chk"):
            panel.delegate_algo_chk.setText(
                QCoreApplication.translate("panel", "Делегировать выбор операции")
            )
            panel.delegate_algo_chk.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Сценарий 1: сначала автоматически выбрать операцию,\n"
                    "а затем подобрать её параметры.\n"
                    "Для анализа изображения используется VLM.",
                )
            )
        if hasattr(panel, "auto_tune_mode_combo"):
            panel.auto_tune_mode_combo.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Выберите VLM для анализа изображения моделью или эвристики для локального частичного подбора.",
                )
            )
        if hasattr(panel, "auto_tune_model_combo"):
            panel.auto_tune_model_combo.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Модель для CV auto-tune. Список собирается из доступных LLM-подключений.",
                )
            )
        if hasattr(panel, "auto_apply_future_chk"):
            from screen_selector.cv.auto_tune.new_region_prompt import retranslate_new_region_control
            retranslate_new_region_control(panel)
            background = getattr(panel, "background_auto_tune", None)
            if background is not None:
                background.retranslate_ui()
            panel.auto_apply_future_chk.setText(
                QCoreApplication.translate("panel", "Применять автоматически")
            )
            panel.auto_apply_future_chk.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Для новой рамки использует текущую операцию или схему и её параметры "
                    "как начальную настройку, запускает расчёт и сохраняет результат в эту рамку.\n"
                    "Смена кадра или выбор существующей рамки не создаёт новое выделение. "
                    "Подбор операции и параметров запускается отдельно кнопкой автоподбора.\n"
                    "Если выделение, геометрия или исходный кадр изменятся во время обработки, "
                    "устаревший результат будет отброшен.",
                )
            )
        if hasattr(panel, "auto_recalculate_result_chk"):
            panel.auto_recalculate_result_chk.setText(
                QCoreApplication.translate("panel", "Автопересчёт результата")
            )
            panel.auto_recalculate_result_chk.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Автоматически рассчитывать несохранённый результат для новой рамки "
                    "и при изменении параметров, структуры обработки или входного изображения. "
                    "Готовые результаты других рамок восстанавливаются из истории. "
                    "Сложные расчёты можно отложить: их настройки сохраняются с рамкой. "
                    "Вычисленный результат сохраняется отдельно.",
                )
            )
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to retranslate auto-tune controls: %s", exc
        )

    try:
        if hasattr(panel, "llm_debug_toggle_chk"):
            panel.llm_debug_toggle_chk.setText(
                QCoreApplication.translate("panel", "Диагностика auto-tune")
            )
            panel.llm_debug_toggle_chk.setToolTip(
                QCoreApplication.translate(
                    "panel",
                    "Показывать справа панель диагностики автоподбора: анализ области обработки, входные данные и итоговое решение.",
                )
            )
        if hasattr(panel, "llm_debug_text"):
            panel.llm_debug_text.setPlaceholderText(
                QCoreApplication.translate(
                    "panel",
                    "Здесь будет диагностика автоподбора: анализ области обработки, входные данные и итоговое решение.",
                )
            )
        if hasattr(panel, "llm_decision_debug_view"):
            panel.llm_decision_debug_view.retranslate_ui()
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to update auto-tune diagnostics texts: %s",
            exc,
        )

    _rebuild_mode_box(panel)
    _rebuild_segment_mode_box(panel)
    _rebuild_geometry_combos(panel)

    method_params_editor = getattr(panel, "method_params_editor", None)
    retranslate = getattr(method_params_editor, "retranslate_ui", None)
    if callable(retranslate):
        retranslate()

    try:
        init_cv_tooltips(panel)
    except Exception as exc:
        logger.debug("CVPanel translation: failed to reinitialize tooltips: %s", exc)

    try:
        retranslate_help_buttons(panel)
    except Exception as exc:
        logger.debug("CVPanel translation: failed to retranslate help buttons: %s", exc)

    try:
        if hasattr(panel, "pipeline_editor") and panel.pipeline_editor is not None:
            panel.pipeline_editor.retranslate_texts()
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to retranslate pipeline editor texts: %s",
            exc,
        )

    try:
        _apply_algo_tooltip_items(panel)
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to rebuild algo tooltip items after retranslate: %s",
            exc,
        )

    try:
        panel._segment_mode_tooltips = get_segment_mode_tooltips(panel)
        cvp_tooltips.update_save_mode_tooltip(
            panel, panel.save_segments_mode_box.currentIndex()
        )
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to rebuild save-mode tooltip items after retranslate: %s",
            exc,
        )

    try:
        from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

        refresh_panel_auto_tune_ui(panel)
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to refresh auto-tune UI after retranslate: %s",
            exc,
        )

    if hasattr(panel, "metrics_label"):
        from screen_selector.cv.history.integration import retranslate_metrics_status

        retranslate_metrics_status(panel)
    from .panel_sections import retranslate_layout_sections

    retranslate_layout_sections(panel)
    roi_router = getattr(panel, "roi_source_router", None)
    if roi_router is not None:
        roi_router.retranslate_ui()
