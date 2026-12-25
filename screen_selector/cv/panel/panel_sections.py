"""Optional editing, automation and result controls for the processing panel.

Only widget placement lives here; signals and state remain with their owners.
"""

from ui_common.compact_icons import set_compact_icon
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFormLayout, QGroupBox, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from .panel_block import PanelBlock
from .help import HelpButton, get_widget_tooltips
from screen_selector.cv.widgets.flow_layout import FlowLayout


def configure_point_prompt_layout(panel):
    point_prompt_h = FlowLayout()
    point_prompt_h.addWidget(panel.point_prompt_auto_chk)
    point_prompt_h.addWidget(panel.point_prompt_method_label)
    point_prompt_h.addWidget(panel.point_prompt_method_box)
    point_prompt_form = QFormLayout()
    point_prompt_form.setContentsMargins(0, 0, 0, 0)
    point_prompt_form.setSpacing(4)
    point_prompt_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    point_prompt_form.addRow(panel.point_prompt_enabled_chk)
    point_prompt_form.addRow(
        panel.point_prompt_scope_label, panel.point_prompt_scope_box
    )
    panel.point_prompt_group = PanelBlock(
        QCoreApplication.translate("panel", "Point prompt"),
        None,
        panel,
    )
    _point_prompt_body = QVBoxLayout()
    _point_prompt_body.setContentsMargins(0, 0, 0, 0)
    _point_prompt_body.setSpacing(4)
    _point_prompt_body.addLayout(point_prompt_h)
    _point_prompt_body.addLayout(point_prompt_form)
    _point_prompt_body.addWidget(panel.point_prompt_start_correction_btn)
    point_prompt_brush_h = FlowLayout()
    point_prompt_brush_h.addWidget(panel.point_prompt_brush_label)
    point_prompt_brush_h.addWidget(panel.point_prompt_correction_operation_box)
    point_prompt_brush_h.addWidget(panel.point_prompt_brush_radius_label)
    point_prompt_brush_h.addWidget(panel.point_prompt_correction_brush_radius)
    _point_prompt_body.addLayout(point_prompt_brush_h)
    point_prompt_history_h = FlowLayout()
    point_prompt_history_h.addWidget(panel.point_prompt_correction_undo_btn)
    point_prompt_history_h.addWidget(panel.point_prompt_correction_redo_btn)
    point_prompt_history_h.addWidget(panel.point_prompt_cancel_correction_btn)
    _point_prompt_body.addLayout(point_prompt_history_h)
    point_prompt_islands_h = FlowLayout()
    point_prompt_islands_h.addWidget(panel.point_prompt_remove_islands_threshold)
    point_prompt_islands_h.addWidget(panel.point_prompt_remove_islands_btn)
    point_prompt_islands_h.addWidget(panel.point_prompt_fill_holes_btn)
    _point_prompt_body.addLayout(point_prompt_islands_h)
    point_prompt_cleanup_h = FlowLayout()
    point_prompt_cleanup_h.addWidget(panel.point_prompt_min_component_threshold)
    point_prompt_cleanup_h.addWidget(panel.point_prompt_min_component_btn)
    point_prompt_cleanup_h.addWidget(panel.point_prompt_simplify_epsilon)
    point_prompt_cleanup_h.addWidget(panel.point_prompt_simplify_btn)
    _point_prompt_body.addLayout(point_prompt_cleanup_h)
    _point_prompt_body.addWidget(panel.point_prompt_vector_preview_btn)
    _point_prompt_body.addWidget(panel.point_prompt_vector_components)
    point_prompt_publish_h = FlowLayout()
    point_prompt_publish_h.addWidget(panel.point_prompt_publish_correction_btn)
    point_prompt_publish_h.addWidget(panel.point_prompt_apply_selected_btn)
    _point_prompt_body.addLayout(point_prompt_publish_h)
    panel.point_prompt_group.setContentLayout(_point_prompt_body)


def create_overlay_group(panel):
    panel.alpha_slider.setMaximumWidth(200)
    panel.stroke_width.setMaximumWidth(60)
    overlay_group = PanelBlock(QCoreApplication.translate("panel", "Наложение"), parent=panel)
    panel.overlay_group = overlay_group
    overlay_v = QVBoxLayout()
    overlay_v.setContentsMargins(2, 2, 2, 2)
    overlay_v.setSpacing(2)
    ol = QFormLayout()
    ol.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    ol.setSpacing(4)
    ol.addRow(panel.lbl_alpha, panel.alpha_slider)
    rgb = FlowLayout()
    for label, spin in ((panel.lbl_r, panel.color_r), (panel.lbl_g, panel.color_g), (panel.lbl_b, panel.color_b)):
        pair = QHBoxLayout()
        pair.addWidget(label)
        pair.addWidget(spin)
        rgb.addWidget(_wrap(panel, pair))
    ol.addRow(rgb)
    ol.addRow(panel.lbl_stroke, panel.stroke_width)
    overlay_v.addLayout(ol)
    ovctrl = FlowLayout()
    ovctrl.setSpacing(4)
    ovctrl.addWidget(panel.show_overlay_chk)
    ovctrl.addWidget(panel.fill_overlay_chk)
    ovctrl.addWidget(panel.pick_color_btn)
    ovctrl.addWidget(panel.clear_overlay_btn)
    overlay_v.addLayout(ovctrl)
    overlay_group.setContentLayout(overlay_v)

    return overlay_group


def configure_assisted_controls(panel, auto_tune_layout, preview_overlay_layout):
    automatic_controls = QVBoxLayout()
    if hasattr(panel, "auto_compute_cost_chk"):
        automatic_controls.addWidget(panel.auto_compute_cost_chk)
    panel.automatic_section = PanelBlock(
        QCoreApplication.translate("panel", "Дополнительные настройки расчёта"), parent=panel,
    )
    panel.automatic_section.setContentLayout(automatic_controls)
    if hasattr(panel, "_progress_widget") and panel._progress_widget:
        preview_overlay_layout.addWidget(panel._progress_widget)
    from .agent_controls import ProcessingAgentControls
    ProcessingAgentControls(panel, auto_tune_layout)



def configure_result_actions(panel, right_col):
    # --- Horizontal action row (in cv_compact_controls_widget) ---
    panel.cv_compact_controls_widget = QWidget(panel.cv_right_column_widget)
    compact_col = QVBoxLayout(panel.cv_compact_controls_widget)
    compact_col.setContentsMargins(0, 0, 0, 0)
    compact_col.setSpacing(2)
    right_col.addWidget(panel.cv_compact_controls_widget)

    # Keep the action toolbar narrow enough that it cannot dictate the minimum
    # width of the sizeable work blocks above it.
    actions_bar = FlowLayout()
    actions_bar.setSpacing(4)
    actions_bar.addWidget(panel.save_to_results_btn)
    actions_bar.addWidget(panel.add_btn)
    actions_bar.addWidget(panel.add_mode_box)

    actions_group = QGroupBox(QCoreApplication.translate("panel", "Действия"), panel)
    panel.actions_group = actions_group
    actions_v = QVBoxLayout(actions_group)
    actions_v.setContentsMargins(6, 6, 6, 6)
    actions_v.setSpacing(0)
    actions_v.addLayout(actions_bar)

    # Extension visibility is separate from the existing action availability.
    # This unframed wrapper is deliberately absent from saved layout blocks.
    panel.result_actions_section = PanelBlock(
        QCoreApplication.translate("panel", "Действия с результатом"), parent=panel, framed=False)
    panel.result_actions_section.setObjectName("cvResultActionsSurface")
    panel.result_actions_section.setContent(actions_group, follow_visibility=True)
    compact_col.addWidget(panel.result_actions_section)

    # --- Session, segments, export, pipette — collapsible secondary controls ---
    panel.session_id_edit.setMaximumWidth(240)
    session_group = QGroupBox(panel)
    panel.session_group = session_group
    session_group.setFlat(True)
    sl = QFormLayout(session_group)
    sl.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    sl.setContentsMargins(0, 0, 0, 0)
    sl.setSpacing(4)
    sl.addRow(panel.lbl_session, panel.session_id_edit)
    sl.addRow(panel.lbl_recent, panel.recent_sessions_box)
    sl.addRow(panel.save_btn)

    # Segment save block: mode + save + color options
    segments_c = PanelBlock(
        QCoreApplication.translate("panel", "Сохранение сегментов"),
        HelpButton(panel, "actions"),
        panel,
    )
    panel.segments_group = segments_c
    sbody = QVBoxLayout()
    sbody.setSpacing(4)
    srow1 = FlowLayout()
    srow1.setSpacing(4)
    srow1.addWidget(panel.save_segments_mode_box)
    srow1.addWidget(panel.save_segments_btn)
    sbody.addLayout(srow1)
    srow2 = FlowLayout()
    srow2.setSpacing(4)
    srow2.addWidget(panel.per_segment_color_chk)
    srow2.addWidget(panel.edit_segment_colors_btn)
    sbody.addLayout(srow2)
    segments_c.setContentLayout(sbody)

    export_group = QGroupBox(panel)
    panel.export_group = export_group
    export_group.setFlat(True)
    export_lay = FlowLayout(export_group)
    export_lay.setContentsMargins(0, 0, 0, 0)
    export_lay.setSpacing(4)
    export_lay.addWidget(panel.export_svg_btn)
    export_lay.addWidget(panel.export_png_btn)
    export_lay.addWidget(panel.export_mask_svg_btn)
    export_lay.addWidget(panel.export_mask_png_btn)
    export_lay.addWidget(panel.export_presets_btn)

    # Pipette HSV deltas (used with pipette tool)
    pipette_group = QGroupBox(panel)
    panel.pipette_group = pipette_group
    pipette_group.setFlat(True)
    pipette_v = FlowLayout(pipette_group)
    pipette_v.setContentsMargins(0, 0, 0, 0)
    pipette_v.setSpacing(4)
    pipette_v.addWidget(QLabel(QCoreApplication.translate("panel", "ΔH"), panel))
    pipette_v.addWidget(panel.dH)
    pipette_v.addWidget(QLabel(QCoreApplication.translate("panel", "ΔS"), panel))
    pipette_v.addWidget(panel.dS)
    pipette_v.addWidget(QLabel(QCoreApplication.translate("panel", "ΔV"), panel))
    pipette_v.addWidget(panel.dV)
    pipette_v.addWidget(panel.pipette_btn)

    # Secondary actions keep their own position and user-selected presentation.
    secondary_c = PanelBlock(
        QCoreApplication.translate("panel", "Сессия, экспорт и доп. действия"),
        None,
        panel,
    )
    panel.secondary_controls_group = secondary_c
    secondary_body = QVBoxLayout()
    panel.secondary_controls_layout = secondary_body
    secondary_body.setSpacing(4)
    secondary_body.addWidget(session_group)
    secondary_body.addWidget(segments_c)
    secondary_body.addWidget(export_group)
    secondary_body.addWidget(pipette_group)
    secondary_c.setContentLayout(secondary_body)

    # Use flat QWidget to avoid double-header (GroupBox over CollapsibleGroup)
    panel.output_actions_group = QWidget()
    output_actions_layout = QVBoxLayout(panel.output_actions_group)
    output_actions_layout.setContentsMargins(0, 0, 0, 0)
    output_actions_layout.setSpacing(0)
    output_actions_layout.addWidget(secondary_c)

    compact_col.addWidget(panel.output_actions_group)

def _wrap(panel, layout):
    # Helper: wrap inner layout into QWidget for use in QFormLayout rows
    from PySide6.QtWidgets import QWidget

    w = QWidget(panel)
    w.setLayout(layout)
    return w


def retranslate_layout_sections(panel):
    titles = {
        "mode_tools_section": QCoreApplication.translate("panel", "Инструменты режима"),
        "diagnostics_section": QCoreApplication.translate("panel", "Диагностика и контекст агента"),
        "automatic_section": QCoreApplication.translate("panel", "Дополнительные настройки расчёта"),
        "actions_group": QCoreApplication.translate("panel", "Действия с результатом"),
        "result_actions_section": QCoreApplication.translate("panel", "Действия с результатом"),
        "preview_overlay_group": QCoreApplication.translate("panel", "Расчёт"),
    }
    for name, title in titles.items():
        widget = getattr(panel, name, None)
        if widget is not None:
            widget.setTitle(title)
    panel.save_btn.setText(QCoreApplication.translate("panel", "Сохранить результаты обработки"))
    set_compact_icon(
        panel.reset_btn,
        QCoreApplication.translate("panel", "Сбросить параметры"),
        glyph="reset",
        tooltip=get_widget_tooltips()["reset_btn"],
    )
    if getattr(panel, "layout_controller", None) is not None:
        panel.layout_controller.retranslate_ui()
