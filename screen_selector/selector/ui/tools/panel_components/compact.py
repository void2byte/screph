"""Compact/expanded projections of the same actions, at the existing panel width."""

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt
from PySide6.QtWidgets import QLabel, QToolButton, QVBoxLayout, QWidget
from screen_selector.selector.application.creation_tools import creation_spec_for_mode


def install(panel):
    # Hide containers, not domain-owned actions: a refresh of the selector
    # mode must not expose a compact-only command or enable a forbidden one.
    panel.advanced_sections = []
    for name, layout in (
        ("update_bg_button", panel.actions_layout),
        ("clear_project_btn", panel.project_layout),
        ("recording_codegen_btn", panel.project_layout),
        ("save_profile_change_btn", panel.save_profile_cluster_layout),
        ("save_profile_summary_btn", panel.save_profile_cluster_layout),
        ("project_folder_btn", panel.project_layout),
    ):
        widget = getattr(panel, name)
        index = layout.indexOf(widget)
        layout.removeWidget(widget)
        section = QWidget(panel)
        section.setObjectName("ToolsPanelAdvanced_" + name)
        body = QVBoxLayout(section)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(widget)
        layout.insertWidget(index, section)
        panel.advanced_sections.append(section)
    panel.active_tool_label = QLabel(panel.modes_group)
    panel.active_tool_label.setObjectName("ToolsPanelActiveTool")
    panel.active_tool_label.setTextFormat(Qt.TextFormat.PlainText)
    panel.active_tool_label.setWordWrap(True)
    panel.active_tool_label.setFixedWidth(panel.BTN_WIDTH_L)
    panel.modes_layout.addWidget(panel.active_tool_label)
    panel.advanced_toggle = QToolButton(panel.modes_group)
    panel.advanced_toggle.setObjectName("ToolsPanelAdvancedToggle")
    panel.advanced_toggle.setCheckable(True)
    panel.advanced_toggle.setFixedSize(panel.BTN_WIDTH_L, panel.BTN_HEIGHT)
    panel.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    panel.advanced_toggle.toggled.connect(lambda expanded: set_expanded(panel, expanded))
    panel.modes_layout.addWidget(panel.advanced_toggle)
    refresh(panel)


def set_expanded(panel, expanded):
    if panel.tool_preferences.expanded != bool(expanded):
        panel.tool_preferences.expanded = bool(expanded)
        panel._save_tool_preferences()
    refresh(panel)
    panel.mode_display_changed.emit(panel._current_mode_name)


def refresh(panel):
    if not hasattr(panel, "advanced_toggle"):
        return
    expanded = panel.tool_preferences.expanded
    panel.interaction_settings_button.setAccessibleName(QCoreApplication.translate(
        "ToolsPanel", "Настройки взаимодействия"
    ))
    panel.interaction_settings_button.setToolTip(QCoreApplication.translate(
        "ToolsPanel", "Настройки взаимодействия"
    ))
    blocker = QSignalBlocker(panel.advanced_toggle)
    panel.advanced_toggle.setChecked(expanded)
    del blocker
    panel.advanced_toggle.setArrowType(Qt.ArrowType.UpArrow if expanded else Qt.ArrowType.DownArrow)
    panel.advanced_toggle.setText(
        QCoreApplication.translate("ToolsPanel", "Меньше")
        if expanded
        else QCoreApplication.translate("ToolsPanel", "Дополнительно")
    )
    panel.advanced_toggle.setAccessibleName(QCoreApplication.translate("ToolsPanel", "Расширенная панель инструментов"))
    panel.advanced_toggle.setToolTip(QCoreApplication.translate("ToolsPanel",
        "Показать дополнительные действия и команды проекта. "
        "Ширина панели не меняется."
    ))
    for section in panel.advanced_sections:
        section.setVisible(expanded)
    panel.semantic_review_confirm_btn.setVisible(panel._semantic_review_pending)
    panel.semantic_review_reject_btn.setVisible(panel._semantic_review_pending)
    for shape, action in panel.shape_actions.items():
        from .catalog import SHAPE_MODE_BY_SHAPE
        button = panel.mode_buttons.get(SHAPE_MODE_BY_SHAPE[shape])
        if button is not None:
            button.setVisible(
                expanded
                or panel._current_mode_name == SHAPE_MODE_BY_SHAPE[shape]
                or len(panel._creation_spec.descriptor.allowed_shapes) > 1
            )
    current = panel.current_tool_preset()
    spec = creation_spec_for_mode(panel._current_mode_name)
    heading = QCoreApplication.translate("ToolsPanel", "Создание") if spec is not None else QCoreApplication.translate("ToolsPanel", "Текущий инструмент")
    text = panel.tool_preset_label(current) if current is not None else QCoreApplication.translate("ToolsPanel", "Выберите инструмент")
    panel.active_tool_label.setText(heading + "\n" + text)
    panel.active_tool_label.setAccessibleName(heading + ": " + text)
    panel.active_tool_label.setToolTip(text)
    panel.layout.invalidate()
    panel.refresh_scroll_content_size()
