"""Menus.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QSpinBox, QToolButton, QWidget, QWidgetAction

from screen_selector.selector.application.creation_tools import (
    SHAPE_MAGNETIC_PATH,
    SHAPE_PATH,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.domain.relation_types import RELATION_TYPE_SPECS

if TYPE_CHECKING:
    from ..panel import ToolsPanel

import logging

logger = logging.getLogger("screen_selector.selector.ui.tools.panel")


def build_relation_type_menu(panel: ToolsPanel, parent: QWidget) -> QMenu:
    menu = QMenu(parent)
    menu.setObjectName("ToolsPanelRelationTypeMenu")
    action_group = QActionGroup(menu)
    action_group.setExclusive(True)
    panel.relation_type_action_group = action_group
    for spec in RELATION_TYPE_SPECS:
        if not spec.manual_tool:
            continue
        edge_type = spec.edge_type
        action = QAction(menu)
        action.setData(edge_type.value)
        action.setCheckable(True)
        action.triggered.connect(
            lambda checked=False, selected_type=edge_type: (
                panel._select_relation_type(selected_type)
            )
        )
        action_group.addAction(action)
        menu.addAction(action)
        panel.relation_type_actions[edge_type] = action
    panel.relation_type_actions[panel._relation_type].setChecked(True)
    return menu


def relation_type_menu(panel: ToolsPanel, parent: QWidget) -> QMenu:
    menu = QMenu(parent)
    menu.setObjectName("ToolsPanelRelationTypeMenu")
    for spec in RELATION_TYPE_SPECS:
        if not spec.manual_tool:
            continue
        menu.addAction(panel.relation_type_actions[spec.edge_type])
    return menu


def select_relation_type(panel: ToolsPanel, edge_type: EdgeType | str) -> None:
    from screen_selector.selector.application.tool_preferences import ToolPreset

    resolved = (
        edge_type
        if isinstance(edge_type, EdgeType)
        else EdgeType.from_string(str(edge_type))
    )
    mode = "universal" if panel._current_mode_name == "universal" else "relation"
    if not panel.activate_tool_preset(ToolPreset(mode, resolved.value)):
        panel.set_relation_type(panel._relation_type)


def relation_type(panel: ToolsPanel) -> EdgeType:
    return panel._relation_type


def set_relation_type(panel: ToolsPanel, edge_type: EdgeType | str) -> None:
    resolved = (
        edge_type
        if isinstance(edge_type, EdgeType)
        else EdgeType.from_string(str(edge_type))
    )
    panel._relation_type = resolved
    action = panel.relation_type_actions.get(resolved)
    if action is None:
        raise RuntimeError(
            f"Relation type is absent from ToolsPanel menu: {resolved.value}"
        )
    action.setChecked(True)


def build_lasso_menu(
    panel: ToolsPanel,
    parent: QWidget,
    *,
    include_options: bool,
) -> QMenu:
    menu = QMenu(parent)
    menu.setObjectName("ToolsPanelLassoMenu")
    menu.addAction(panel.shape_actions[SHAPE_PATH])
    menu.addAction(panel.shape_actions[SHAPE_MAGNETIC_PATH])
    if include_options:
        menu.addSeparator()
        panel.magnetic_lasso_options_menu = menu.addMenu("")
        panel.magnetic_lasso_options_menu.setObjectName(
            "ToolsPanelMagneticLassoOptionsMenu"
        )
        panel.magnetic_lasso_width_spin = panel._add_lasso_option_spin(
            panel.magnetic_lasso_options_menu,
            minimum=1,
            maximum=256,
            value=panel._setting_int(
                "selection.geometry.magnetic_lasso_width",
                18,
            ),
        )
        panel.magnetic_lasso_contrast_spin = panel._add_lasso_option_spin(
            panel.magnetic_lasso_options_menu,
            minimum=1,
            maximum=100,
            value=panel._setting_int(
                "selection.geometry.magnetic_lasso_contrast",
                20,
            ),
        )
        panel.magnetic_lasso_frequency_spin = panel._add_lasso_option_spin(
            panel.magnetic_lasso_options_menu,
            minimum=0,
            maximum=100,
            value=panel._setting_int(
                "selection.geometry.magnetic_lasso_frequency",
                57,
            ),
        )
        for spin in (
            panel.magnetic_lasso_width_spin,
            panel.magnetic_lasso_contrast_spin,
            panel.magnetic_lasso_frequency_spin,
        ):
            spin.valueChanged.connect(panel._emit_magnetic_lasso_options)
    return menu


def lasso_variant_menu(panel: ToolsPanel, parent: QWidget) -> QMenu:
    return panel._build_lasso_menu(parent, include_options=False)


def add_lasso_option_spin(
    menu: QMenu,
    *,
    minimum: int,
    maximum: int,
    value: int,
) -> QSpinBox:
    spin = QSpinBox(menu)
    spin.setRange(minimum, maximum)
    spin.setValue(max(minimum, min(maximum, value)))
    spin.setFixedWidth(150)
    action = QWidgetAction(menu)
    action.setDefaultWidget(spin)
    menu.addAction(action)
    return spin


def magnetic_lasso_options(panel: ToolsPanel) -> tuple[int, int, int]:
    return (
        panel.magnetic_lasso_width_spin.value(),
        panel.magnetic_lasso_contrast_spin.value(),
        panel.magnetic_lasso_frequency_spin.value(),
    )


def emit_magnetic_lasso_options(panel: ToolsPanel, _value: int = 0) -> None:
    width, contrast, frequency = panel.magnetic_lasso_options()
    setter = getattr(panel.settings_manager, "set_setting", None)
    if callable(setter):
        try:
            setter("selection.geometry.magnetic_lasso_width", width)
            setter("selection.geometry.magnetic_lasso_contrast", contrast)
            setter("selection.geometry.magnetic_lasso_frequency", frequency)
        except Exception:
            logger.exception("Failed to save the magnetic lasso parameters.")
    panel.magnetic_lasso_options_changed.emit(width, contrast, frequency)


def _place_tool_menu_below_icon(
    button: QToolButton,
    *,
    width: int,
    height: int,
) -> None:
    """Reserve a bottom strip for the menu arrow instead of covering the icon."""
    strip_height = 8
    button.setFixedSize(width, height)
    button.setStyleSheet(
        button.styleSheet()
        + (
            "QToolButton::menu-button {"
            " subcontrol-origin:border;"
            " subcontrol-position:bottom center;"
            f" width:{max(1, width - 2)}px;"
            f" height:{strip_height}px;"
            " border:none;"
            " border-top:1px solid palette(mid);"
            "}"
            "QToolButton::menu-arrow {"
            " subcontrol-origin:padding;"
            " subcontrol-position:center;"
            "}"
        )
    )
