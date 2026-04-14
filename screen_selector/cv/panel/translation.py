import logging

from PySide6.QtCore import Qt

from screen_selector.cv.panel import constants as cvp_constants
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel.help import (
    get_algo_mode_tooltips,
    get_segment_mode_tooltips,
    init_cv_tooltips,
)


logger = logging.getLogger(__name__)


def _rebuild_mode_box(panel) -> None:
    selected_ui_mode_key = cvp_constants.get_current_algo_ui_mode(panel)
    selected_method_key = cvp_constants.get_current_single_method_key(panel)

    panel.mode_box.blockSignals(True)
    cvp_constants.populate_algo_mode_box(panel, panel.mode_box, selected_ui_mode_key)
    panel.mode_box.blockSignals(False)

    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        panel.single_method_box.blockSignals(True)
        cvp_constants.populate_single_method_box(
            panel, panel.single_method_box, selected_method_key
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
            (panel.tr("Рамка"), "rect"),
            (panel.tr("Контур (лассо)"), "polygon"),
        ],
        current_segment_geometry,
    )
    panel.segment_geometry_box.setToolTip(
        panel.tr(
            "Режим обводки сегментов:\n"
            "• Рамка — прямоугольник по границам объекта\n"
            "• Контур (лассо) — точная обводка по границе сегментации"
        )
    )

    current_add_mode = panel.add_mode_box.currentData() or "polygon"
    _rebuild_data_combo(
        panel.add_mode_box,
        [
            (panel.tr("Многоугольник"), "polygon"),
            (panel.tr("Прямоугольник"), "rect"),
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
            mode_key = panel.single_method_box.itemData(
                i, Qt.ItemDataRole.UserRole + 1
            )
            if not mode_key:
                mode_key = panel.single_method_box.itemText(i)
            tip = panel._algo_mode_tooltips.get(mode_key)
            if tip:
                panel.single_method_box.setItemData(
                    i, tip, Qt.ItemDataRole.ToolTipRole
                )
    cvp_tooltips.update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())


def retranslate_panel(panel):
    panel.lbl_preset.setText(panel.tr("Пресет"))
    panel.lbl_alpha.setText(panel.tr("Прозрачность наложения"))
    panel.lbl_r.setText(panel.tr("R"))
    panel.lbl_g.setText(panel.tr("G"))
    panel.lbl_b.setText(panel.tr("B"))
    panel.lbl_session.setText(panel.tr("Сессия"))
    panel.lbl_recent.setText(panel.tr("Недавние"))
    panel.lbl_stroke.setText(panel.tr("Толщина контура"))
    panel.lbl_segment_geometry.setText(panel.tr("Обводка"))
    panel.single_method_label.setText(panel.tr("Метод обработки"))
    panel.cursor_pick_delay_label.setText(panel.tr("Задержка (мс)"))
    panel.cursor_pick_key_label.setText(panel.tr("Клавиша"))
    panel.cursor_pick_method_label.setText(panel.tr("Метод"))

    panel.cursor_pick_enabled_chk.setText(panel.tr("Включено"))
    panel.cursor_pick_trigger_key_chk.setText(panel.tr("Запуск по клавише"))
    panel.cursor_pick_trigger_hover_chk.setText(panel.tr("Запуск по задержке"))
    panel.cursor_pick_auto_chk.setText(panel.tr("Авто метод"))

    panel.apply_btn.setText(panel.tr("Применить"))
    panel.save_btn.setText(panel.tr("Сохранить"))
    panel.add_btn.setText(panel.tr("Добавить как элементы"))
    panel.reset_btn.setText(panel.tr("Сброс"))
    panel.apply_now_btn.setText(panel.tr("Обновить превью"))
    panel.clear_overlay_btn.setText(panel.tr("Очистить overlay"))
    panel.show_overlay_chk.setText(panel.tr("Показать overlay"))
    panel.fill_overlay_chk.setText(panel.tr("Заливка маски"))
    panel.pipette_btn.setText(panel.tr("Пипетка HSV"))
    panel.pick_color_btn.setText(panel.tr("Цвет overlay"))
    panel.export_svg_btn.setText(panel.tr("Экспорт SVG"))
    panel.export_png_btn.setText(panel.tr("Экспорт PNG"))
    panel.export_mask_svg_btn.setText(panel.tr("Экспорт Маски SVG"))
    panel.export_mask_png_btn.setText(panel.tr("Экспорт Маски PNG"))
    panel.export_presets_btn.setText(panel.tr("Экспорт пресетов"))
    panel.save_preset_btn.setText(panel.tr("Сохранить пресет"))
    panel.import_preset_btn.setText(panel.tr("Импорт пресета"))
    panel.save_to_results_btn.setText(panel.tr("Добавить маску в результаты"))
    panel.save_segments_btn.setText(panel.tr("Сохранить сегменты"))
    panel.edit_segment_colors_btn.setText(panel.tr("Настроить цвета..."))
    panel.apply_to_full_image_chk.setText(panel.tr("Всё изображение"))
    panel.per_segment_color_chk.setText(panel.tr("Цвет для каждого сегмента"))
    panel.live_preview_chk.setText(panel.tr("Рисовка на лету"))

    if hasattr(panel, "algo_group"):
        panel.algo_group.setTitle(panel.tr("Режим обработки (CV/AI)"))
    if hasattr(panel, "method_params_group") and panel.method_params_group is not None:
        panel.method_params_group.setTitle(panel.tr("Параметры метода"))
    if hasattr(panel, "overlay_group"):
        panel.overlay_group.setTitle(panel.tr("Наложение"))
    if hasattr(panel, "pipeline_linear_group") and panel.pipeline_linear_group is not None:
        panel.pipeline_linear_group.setTitle(panel.tr("Линейный pipeline"))
    if hasattr(panel, "pipeline_graph_group") and panel.pipeline_graph_group is not None:
        panel.pipeline_graph_group.setTitle(panel.tr("Граф методов"))
    if hasattr(panel, "session_group"):
        panel.session_group.setTitle(panel.tr("Сессия"))
    if hasattr(panel, "actions_group"):
        panel.actions_group.setTitle(panel.tr("Действия"))
    if hasattr(panel, "pipette_group"):
        panel.pipette_group.setTitle(panel.tr("Пипетка HSV"))

    try:
        if hasattr(panel, "delegate_algo_chk"):
            panel.delegate_algo_chk.setText(panel.tr("AI выбор метода"))
            panel.delegate_algo_chk.setToolTip(
                panel.tr(
                    "Сценарий 1: сначала автоматически выбрать метод,\n"
                    "а затем подобрать параметры для него.\n"
                    "В LLM-режимах используется анализ изображения моделью."
                )
            )
        if hasattr(panel, "auto_apply_future_chk"):
            panel.auto_apply_future_chk.setText(panel.tr("Применять автоматически"))
            panel.auto_apply_future_chk.setToolTip(
                panel.tr(
                    "Автоматически применять текущий CV-метод к будущим выделенным областям.\n"
                    "Полезно, когда нужно быстро просматривать серию похожих ROI."
                )
            )
    except Exception as exc:
        logger.debug("CVPanel translation: failed to retranslate auto-tune controls: %s", exc)

    try:
        if hasattr(panel, "auto_apply_future_chk"):
            panel.auto_apply_future_chk.setToolTip(
                panel.tr(
                    "Автоматически повторять сценарий кнопки «Параметры» для будущих выделенных областей.\n"
                    "Если включён AI выбор метода, для новой ROI будет заново выполнен выбор метода и подбор параметров."
                )
            )
    except Exception as exc:
        logger.debug(
            "CVPanel translation: failed to update auto-apply-future tooltip: %s",
            exc,
        )

    _rebuild_mode_box(panel)
    _rebuild_segment_mode_box(panel)
    _rebuild_geometry_combos(panel)

    try:
        init_cv_tooltips(panel)
    except Exception as exc:
        logger.debug("CVPanel translation: failed to reinitialize tooltips: %s", exc)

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
