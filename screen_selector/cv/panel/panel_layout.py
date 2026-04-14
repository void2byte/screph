import logging

from PySide6.QtWidgets import (
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QGroupBox,
    QLabel,
    QSizePolicy,
    QWidget,
)
from PySide6.QtCore import Qt
from screen_selector.cv.widgets import CollapsibleGroup
from .help import HelpButton, get_group_help

logger = logging.getLogger(__name__)


def configure_cv_panel_layout(panel):
    # Получаем переводимые справочные тексты
    group_help = get_group_help()
    # Root container for the whole CV panel
    panel.setContentsMargins(0, 0, 0, 0)

    # Main vertical stack: top controls, advanced groups, bottom action row
    root = QVBoxLayout(panel)
    root.setContentsMargins(8, 8, 8, 8)
    root.setSpacing(4)

    top_strip = QVBoxLayout()
    top_strip.setSpacing(4)
    top_strip_added = False
    panel.capture_bar_host = QWidget(panel)
    panel.capture_bar_host_layout = QVBoxLayout(panel.capture_bar_host)
    panel.capture_bar_host_layout.setContentsMargins(0, 0, 0, 0)
    panel.capture_bar_host_layout.setSpacing(0)
    if hasattr(panel, "capture_bar") and panel.capture_bar:
        panel.capture_bar_host_layout.addWidget(panel.capture_bar)
    panel.capture_bar_host.setVisible(bool(getattr(panel, "capture_bar", None)))
    top_strip.addWidget(panel.capture_bar_host)
    top_strip_added = True

    # Two columns: left = controls, right = preview/metrics
    columns = QHBoxLayout()
    columns.setSpacing(4)
    root.addLayout(columns)

    left_col = QVBoxLayout()
    right_col = QVBoxLayout()
    columns.addLayout(left_col, 1)
    columns.addLayout(right_col, 1)

    # --- Row 1a: Algo + Thresholds / Row 1b: HSV + Overlay ---
    panel.mode_box.setMaximumWidth(240)
    panel.single_method_box.setMaximumWidth(260)
    panel.preset_box.setMaximumWidth(240)
    panel.save_segments_mode_box.setMaximumWidth(300)
    panel.session_id_edit.setMaximumWidth(240)
    algo_group = QGroupBox(panel)
    panel.algo_group = algo_group
    algo_v = QVBoxLayout(algo_group)
    algo_v.setContentsMargins(4, 4, 4, 4)
    algo_v.setSpacing(4)
    algo_help = HelpButton(panel, group_help.get("algo", ""))
    hdr = QHBoxLayout()
    hdr.addWidget(panel.mode_box)
    hdr.addWidget(panel.apply_to_full_image_chk)
    hdr.addStretch()
    hdr.addWidget(algo_help)
    algo_v.addLayout(hdr)
    panel.single_method_row = QGroupBox(panel)
    panel.single_method_row.setFlat(True)
    single_method_layout = QHBoxLayout(panel.single_method_row)
    single_method_layout.setContentsMargins(0, 0, 0, 0)
    single_method_layout.setSpacing(6)
    single_method_layout.addWidget(panel.single_method_label)
    single_method_layout.addWidget(panel.single_method_box)
    single_method_layout.addStretch()
    algo_v.addWidget(panel.single_method_row)
    algo_preset_h = QHBoxLayout()
    algo_preset_h.addWidget(panel.lbl_preset)
    algo_preset_h.addWidget(panel.preset_box)
    algo_v.addLayout(algo_preset_h)
    cursor_pick_h = QHBoxLayout()
    cursor_pick_h.addWidget(panel.cursor_pick_auto_chk)
    cursor_pick_h.addSpacing(8)
    cursor_pick_h.addWidget(panel.cursor_pick_method_label)
    cursor_pick_h.addWidget(panel.cursor_pick_method_box)
    cursor_pick_h.addStretch()
    cursor_pick_form = QFormLayout()
    cursor_pick_form.setContentsMargins(0, 0, 0, 0)
    cursor_pick_form.setSpacing(4)
    cursor_pick_form.addRow(panel.cursor_pick_enabled_chk)
    cursor_pick_form.addRow(
        panel.cursor_pick_trigger_key_chk, panel.cursor_pick_key_edit
    )
    cursor_pick_form.addRow(
        panel.cursor_pick_trigger_hover_chk, panel.cursor_pick_delay_spin
    )
    panel.cursor_pick_group = QGroupBox(panel.tr("Под курсором"), panel)
    cursor_pick_group_layout = QVBoxLayout(panel.cursor_pick_group)
    cursor_pick_group_layout.setContentsMargins(4, 4, 4, 4)
    cursor_pick_group_layout.setSpacing(4)
    cursor_pick_group_layout.addLayout(cursor_pick_h)
    cursor_pick_group_layout.addLayout(cursor_pick_form)
    algo_v.addWidget(panel.cursor_pick_group)
    segment_geometry_h = QHBoxLayout()
    segment_geometry_h.addWidget(panel.lbl_segment_geometry)
    panel.segment_geometry_box.setMaximumWidth(140)
    segment_geometry_h.addWidget(panel.segment_geometry_box)
    segment_geometry_h.addStretch()
    algo_v.addLayout(segment_geometry_h)
    row1_top = QHBoxLayout()
    row1_top.setSpacing(6)
    row1_top.addWidget(algo_group)
    if (
        hasattr(panel, "mode_description_label")
        and panel.mode_description_label is not None
    ):
        panel.mode_description_label.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        row1_top.addWidget(panel.mode_description_label, 1)

    panel.thr_group = None
    panel.hsv_group = None

    # Строка live preview и кнопка "Применить" - ОТДЕЛЬНАЯ для всех режимов
    row_auto_tune = QHBoxLayout()
    row_auto_tune.setSpacing(6)
    row_live_preview = QHBoxLayout()
    row_live_preview.setSpacing(6)
    row_live_preview.addWidget(panel.live_preview_chk)
    row_live_preview.addWidget(panel.apply_now_btn)

    # Тулбар истории (Undo/Redo)
    if hasattr(panel, "_history_toolbar") and panel._history_toolbar:
        row_live_preview.addWidget(panel._history_toolbar)

    row_live_preview.addStretch()

    # Overlay block: alpha, RGB, stroke, visibility toggles
    panel.alpha_slider.setMaximumWidth(280)
    panel.stroke_width.setMaximumWidth(80)
    overlay_group = QGroupBox(panel)
    panel.overlay_group = overlay_group
    overlay_v = QVBoxLayout(overlay_group)
    overlay_v.setContentsMargins(4, 4, 4, 4)
    overlay_v.setSpacing(4)
    ol = QHBoxLayout()
    ol.setSpacing(6)
    ol.addWidget(panel.lbl_alpha)
    ol.addWidget(panel.alpha_slider)
    ol.addWidget(panel.lbl_r)
    ol.addWidget(panel.color_r)
    ol.addWidget(panel.lbl_g)
    ol.addWidget(panel.color_g)
    ol.addWidget(panel.lbl_b)
    ol.addWidget(panel.color_b)
    ol.addWidget(panel.lbl_stroke)
    ol.addWidget(panel.stroke_width)
    overlay_v.addLayout(ol)
    ovctrl = QHBoxLayout()
    ovctrl.setSpacing(6)
    ovctrl.addWidget(panel.show_overlay_chk)
    ovctrl.addWidget(panel.fill_overlay_chk)
    ovctrl.addWidget(panel.pick_color_btn)
    overlay_v.addLayout(ovctrl)

    # Строка с Overlay (ниже настроек алгоритмов)
    row_overlay = QHBoxLayout()
    row_overlay.setSpacing(6)
    row_overlay.addWidget(overlay_group)
    row_overlay.addStretch()

    row1_top.addStretch()
    left_col.addLayout(row1_top)
    # row_live_preview и row_overlay будут добавлены ПОСЛЕ всех блоков настроек алгоритмов

    method_params_c = CollapsibleGroup(
        panel.tr("Параметры метода"),
        HelpButton(panel, group_help.get("algo", "")),
        panel,
    )
    try:
        from ..methods.core.params_editor import MethodParamsEditor

        panel.method_params_editor = MethodParamsEditor(panel, method_params_c)
        method_params_c.setContent(panel.method_params_editor)
    except Exception:
        logger.exception("Failed to create MethodParamsEditor")
        panel.method_params_editor = None
        method_params_c.setContent(QLabel(panel.tr("Параметры методов недоступны"), panel))
    panel.method_params_group = method_params_c
    left_col.addWidget(method_params_c)

    try:
        from ..pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace

        panel.pipeline_editor = CVMethodFlowWorkspace(panel)
        panel.pipeline_linear_editor = getattr(panel.pipeline_editor, "linear_editor", None)
        panel.pipeline_graph_editor = getattr(panel.pipeline_editor, "graph_host", None)
        panel.pipeline_linear_group = getattr(panel.pipeline_editor, "linear_group", None)
        panel.pipeline_graph_group = getattr(panel.pipeline_editor, "graph_group", None)
        left_col.addWidget(panel.pipeline_editor)
    except Exception:
        logger.exception("Failed to create PipelineEditor")
        panel.pipeline_editor = None
        panel.pipeline_linear_editor = None
        panel.pipeline_graph_editor = None
        panel.pipeline_linear_group = None
        panel.pipeline_graph_group = None
        left_col.addWidget(QLabel(panel.tr("Пайплайн недоступен"), panel))

    # Right column: preview + metrics label
    right_col.addWidget(panel.preview_outputs_bar)
    panel.preview.setFixedHeight(160)
    panel.preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    right_col.addWidget(panel.preview)
    right_col.addWidget(panel.metrics_label)

    # LLM debug text (показывает запросы/ответы LLM)
    if hasattr(panel, "llm_debug_text"):
        right_col.addWidget(panel.llm_debug_text)

    panel.morph_group = None
    panel.kmeans_group = None
    panel.grabcut_group = None
    panel.superpixels_group = None
    panel.yolo_group = None
    panel.ocr_group = None
    panel.omniparser_group = None
    panel.hough_lines_group = None
    panel.hough_circles_group = None
    panel.connected_components_group = None
    panel.contours_group = None

    # Добавляем Live Preview и Overlay ПОСЛЕ всех блоков настроек алгоритмов
    left_col.addLayout(row_live_preview)  # Live Preview (для ВСЕХ режимов)
    row_auto_tune.addWidget(panel.auto_tune_btn)
    row_auto_tune.addWidget(panel.delegate_algo_chk)
    row_auto_tune.addWidget(panel.auto_apply_future_chk)
    row_auto_tune.addWidget(panel.llm_settings_btn)
    if hasattr(panel, "_progress_widget") and panel._progress_widget:
        row_auto_tune.addWidget(panel._progress_widget)
    row_auto_tune.addStretch()
    top_auto_tune_row = QHBoxLayout()
    top_auto_tune_row.setSpacing(8)
    top_auto_tune_row.addLayout(row_auto_tune, 1)
    top_strip.addLayout(top_auto_tune_row)
    if top_strip_added or hasattr(panel, "auto_tune_btn"):
        root.insertLayout(0, top_strip)
    if hasattr(panel, "auto_tune_status_card") and panel.auto_tune_status_card:
        top_auto_tune_row.addWidget(panel.auto_tune_status_card)
    left_col.addLayout(row_overlay)  # Overlay

    # --- Row 4: Session + segments / Row 5: actions + export + pipette ---
    panel.session_id_edit.setMaximumWidth(240)
    session_group = QGroupBox(panel)
    panel.session_group = session_group
    sl = QHBoxLayout(session_group)
    sl.setSpacing(6)
    sl.addWidget(panel.lbl_session)
    sl.addWidget(panel.session_id_edit)
    sl.addWidget(panel.lbl_recent)
    sl.addWidget(panel.recent_sessions_box)
    row4_top = QHBoxLayout()
    row4_top.setSpacing(4)
    row4_top.addWidget(session_group)

    # Segment save block: mode + save + color options
    segments_c = CollapsibleGroup(
        panel.tr("Сохранение сегментов"),
        HelpButton(panel, group_help.get("actions", "")),
        panel,
    )
    sbody = QVBoxLayout()
    sbody.setSpacing(6)
    srow1 = QHBoxLayout()
    srow1.setSpacing(6)
    srow1.addWidget(panel.save_segments_mode_box)
    srow1.addWidget(panel.save_segments_btn)
    sbody.addLayout(srow1)
    srow2 = QHBoxLayout()
    srow2.setSpacing(6)
    srow2.addWidget(panel.per_segment_color_chk)
    srow2.addWidget(panel.edit_segment_colors_btn)
    sbody.addLayout(srow2)
    segments_c.setContentLayout(sbody)
    row4_top.addWidget(segments_c)

    # Main actions group: split into two logical rows
    actions_group = QGroupBox(panel)
    panel.actions_group = actions_group
    actions_v = QVBoxLayout(actions_group)
    actions_v.setSpacing(4)

    actions_top = QHBoxLayout()
    actions_top.setSpacing(4)
    # Processing / adding
    actions_top.addWidget(panel.apply_btn)
    actions_top.addWidget(panel.add_btn)
    actions_top.addWidget(panel.add_mode_box)
    actions_top.addWidget(panel.pipette_btn)
    actions_top.addStretch()

    actions_bottom = QHBoxLayout()
    actions_bottom.setSpacing(4)
    # Saving / reset / overlay cleanup
    actions_bottom.addWidget(panel.save_btn)
    actions_bottom.addWidget(panel.save_to_results_btn)
    actions_bottom.addWidget(panel.reset_btn)
    actions_bottom.addWidget(panel.clear_overlay_btn)
    actions_bottom.addStretch()

    actions_v.addLayout(actions_top)
    actions_v.addLayout(actions_bottom)
    row4_top.addWidget(actions_group)
    row4_top.addStretch()
    left_col.addLayout(row4_top)

    export_group = QGroupBox(panel)
    export_lay = QHBoxLayout(export_group)
    export_lay.setSpacing(6)
    export_lay.addWidget(panel.export_svg_btn)
    export_lay.addWidget(panel.export_png_btn)
    export_lay.addWidget(panel.export_mask_svg_btn)
    export_lay.addWidget(panel.export_mask_png_btn)
    export_lay.addWidget(panel.export_presets_btn)

    # Pipette HSV deltas (used with pipette tool)
    pipette_group = QGroupBox(panel)
    panel.pipette_group = pipette_group
    pipette_v = QHBoxLayout(pipette_group)
    pipette_v.setSpacing(4)
    pipette_v.addWidget(QLabel(panel.tr("ΔH"), panel))
    pipette_v.addWidget(panel.dH)
    pipette_v.addWidget(QLabel(panel.tr("ΔS"), panel))
    pipette_v.addWidget(panel.dS)
    pipette_v.addWidget(QLabel(panel.tr("ΔV"), panel))
    pipette_v.addWidget(panel.dV)
    row4_bottom = QHBoxLayout()
    row4_bottom.setSpacing(4)
    row4_bottom.addWidget(export_group)
    row4_bottom.addWidget(pipette_group)
    row4_bottom.addStretch()
    left_col.addLayout(row4_bottom)

    left_col.addStretch()
    right_col.addStretch()

    # Size policies: allow vertical stretch for all groups
    for group in [
        algo_group,
        overlay_group,
        method_params_c,
        session_group,
        segments_c,
        actions_group,
        export_group,
        pipette_group,
    ]:
        group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    if getattr(panel, "pipeline_editor", None) is not None:
        panel.pipeline_editor.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Expanding,
        )


def _wrap(panel, layout):
    # Helper: wrap inner layout into QWidget for use in QFormLayout rows
    from PySide6.QtWidgets import QWidget

    w = QWidget(panel)
    w.setLayout(layout)
    return w

