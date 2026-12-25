"""Tool parameters never activate an unrelated tool as a side effect."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu
from screen_selector.selector.domain.relation_types import RELATION_TYPE_SPECS
from screen_selector.selector.ui.relation_type_presenter import relation_type_label


def create_menu(panel, parent):
    menu = QMenu(parent)
    menu.setObjectName("ToolsPanelUniversalMenu")
    menu.setTitle(QCoreApplication.translate("ToolsPanel", "Параметры Canvas"))
    menu.setToolTipsVisible(True)
    menu.aboutToShow.connect(lambda: populate_menu(panel, menu))
    placeholder = menu.addAction(
        QCoreApplication.translate("ToolsPanel", "Откройте параметры Canvas")
    )
    placeholder.setObjectName("ToolsPanelOptionsPlaceholder")
    placeholder.setEnabled(False)
    return menu


def configure_relation_type(panel, edge_type):
    if panel.tool_activation_guard is not None and not panel.tool_activation_guard():
        return False
    if panel.relation_type() != edge_type:
        panel.set_relation_type(edge_type)
        panel.relation_type_changed.emit(edge_type.value)
        panel.mode_display_changed.emit(panel._current_mode_name)
    return True


def populate_menu(panel, menu):
    menu.clear()
    can_switch_tool = (
        panel.tool_activation_guard is None or panel.tool_activation_guard()
    )
    if not can_switch_tool:
        action = menu.addAction(QCoreApplication.translate(
            "ToolsPanel", "Завершите или отмените текущее действие, чтобы менять параметры"
        ))
        action.setObjectName("ToolsPanelOptionsGuardHint")
        action.setEnabled(False)
    adapter = panel.canvas_tools_adapter
    if adapter is not None:
        adapter.populate(menu)
        menu.addSeparator()
    relations = QMenu(QCoreApplication.translate("ToolsPanel", "Тип новой связи"), menu)
    menu.addMenu(relations)
    relations.setObjectName("UniversalRelationTypeMenu")
    group = QActionGroup(relations)
    group.setExclusive(True)
    for spec in RELATION_TYPE_SPECS:
        if not spec.manual_tool:
            continue
        action = relations.addAction(relation_type_label(spec.edge_type))
        action.setObjectName("UniversalRelationType_" + spec.edge_type.value)
        action.setData(spec.edge_type.value)
        action.setCheckable(True)
        action.setChecked(panel.relation_type() == spec.edge_type)
        action.setEnabled(can_switch_tool)
        if not can_switch_tool:
            action.setToolTip(QCoreApplication.translate(
                "ToolsPanel",
                "Завершите или отмените текущее действие, чтобы менять параметры",
            ))
        group.addAction(action)
        action.triggered.connect(
            lambda checked=False, value=spec.edge_type: configure_relation_type(panel, value)
        )
    hint = menu.addAction(QCoreApplication.translate(
        "ToolsPanel", "Выбор типа связи не переключает инструмент"
    ))
    hint.setEnabled(False)
    if not can_switch_tool:
        for action in menu.actions():
            if action.objectName() != "UniversalCreateOver":
                action.setEnabled(False)
