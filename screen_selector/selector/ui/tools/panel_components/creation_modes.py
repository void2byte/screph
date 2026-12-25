"""Creation modes.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from ui_common.combobox import set_combo_item_enabled
from screen_selector.selector.application.tool_preferences import ToolPreset

from screen_selector.selector.application.creation_tools import (
    CREATION_INTENT_CATALOG,
    CreationIntent,
    CreationSpec,
    SHAPE_POINT,
    creation_intent_descriptor,
    creation_spec,
    creation_spec_for_mode,
    parse_creation_intent,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_kind_allowed_for_owner,
    feature_profile_for_owner,
)

if TYPE_CHECKING:
    from ..panel import ToolsPanel

import logging

logger = logging.getLogger("screen_selector.selector.ui.tools.panel")

from .catalog import (
    LASSO_SHAPES,
    SHAPE_BY_SHAPE_MODE,
    TOOL_MODE_BY_NAME,
    TOOL_MODE_CATALOG,
    ToolModeDescriptor,
    find_tool_mode,
    matching_tool_modes,
    tool_modes_by_feature_kind,
    tool_modes_by_panel_group,
    tool_modes_by_purpose,
    tool_modes_by_shape,
)
from . import project_status


def set_mode(panel: ToolsPanel, mode: str) -> None:
    descriptor = panel.mode_descriptor(mode)
    if descriptor is not None and not panel._descriptor_allowed_by_app_mode(descriptor):
        panel._report_feature_mode_blocked(descriptor, "set_mode")
        return
    logger.debug("Mode selected: %s", mode)
    panel.mode_changed.emit(mode)
    panel.set_current_mode_display(mode)


def activate_mode(panel: ToolsPanel, mode: str) -> bool:
    if mode == "universal":
        return panel.activate_tool_preset(
            ToolPreset("universal", panel.relation_type().value)
        )
    if mode in SHAPE_BY_SHAPE_MODE:
        return panel._select_shape_action(SHAPE_BY_SHAPE_MODE[mode])
    spec = creation_spec_for_mode(mode)
    if spec is not None:
        return panel._activate_creation_spec(spec, operation="activate_mode")
    descriptor = panel.mode_descriptor(mode)
    if descriptor is not None and not panel._descriptor_allowed_by_app_mode(descriptor):
        panel._report_feature_mode_blocked(descriptor, "activate_mode")
        return False
    if descriptor is None:
        return False
    return panel.activate_tool_preset(
        ToolPreset(mode, panel.relation_type().value if mode == "relation" else "")
    )


def current_mode_descriptor(panel: ToolsPanel) -> ToolModeDescriptor | None:
    return panel.mode_descriptor(panel._current_mode_name)


def current_creation_spec(panel: ToolsPanel) -> CreationSpec:
    return panel._creation_spec


def on_creation_intent_activated(panel: ToolsPanel, index: int) -> None:
    intent_value = str(panel.creation_intent_combo.itemData(index) or "")
    if not intent_value:
        logger.error("ToolsPanel: creation intent combo emitted empty data.")
        return
    action = panel.creation_intent_actions.get(parse_creation_intent(intent_value))
    if action is None:
        logger.error("ToolsPanel: unknown creation intent %s.", intent_value)
        return
    action.trigger()


def select_creation_intent(panel: ToolsPanel, intent: object) -> bool:
    normalized_intent = parse_creation_intent(intent)
    intent_descriptor = creation_intent_descriptor(normalized_intent)
    shape = (
        panel._creation_spec.shape
        if normalized_intent is panel._creation_spec.intent
        else panel.tool_preferences.last_shapes.get(
            normalized_intent.value, intent_descriptor.default_shape
        )
    )
    return panel._activate_creation_spec(
        creation_spec(normalized_intent, shape),
        operation="select_creation_intent",
    )


def select_creation_shape(panel: ToolsPanel, shape: object) -> bool:
    normalized_shape = str(shape or "").strip()
    intent_descriptor = panel._creation_spec.descriptor
    if normalized_shape not in intent_descriptor.allowed_shapes:
        logger.info(
            "ToolsPanel: shape %s is unavailable for creation intent %s.",
            normalized_shape,
            panel._creation_spec.intent.value,
        )
        panel._sync_creation_controls()
        return False
    return panel._activate_creation_spec(
        CreationSpec(panel._creation_spec.intent, normalized_shape),
        operation="select_creation_shape",
    )


def activate_creation_spec(
    panel: ToolsPanel,
    spec: CreationSpec,
    *,
    operation: str,
) -> bool:
    descriptor = panel.mode_descriptor(spec.mode.value)
    if descriptor is None:
        logger.error("ToolsPanel: descriptor missing for %s.", spec.mode.value)
        return False
    if not panel._descriptor_allowed_by_app_mode(descriptor):
        panel._report_feature_mode_blocked(descriptor, operation)
        panel._sync_creation_controls()
        return False
    # Point tools need the click even when it lands on an existing frame.
    # Choosing the intent explicitly activates the dedicated interaction mode.
    if panel._current_mode_name == "universal" and spec.shape != SHAPE_POINT:
        if panel.tool_activation_guard is not None and not panel.tool_activation_guard():
            panel._sync_creation_controls()
            return False
        panel._creation_spec = spec
        panel.tool_preferences.last_shapes[spec.intent.value] = spec.shape
        panel._save_tool_preferences()
        panel._sync_creation_controls()
        panel.creation_spec_changed.emit(spec)
        panel.mode_display_changed.emit(panel._current_mode_name)
        return True
    return panel.activate_tool_preset(ToolPreset(spec.mode.value))


def mode_catalog(panel: ToolsPanel) -> tuple[ToolModeDescriptor, ...]:
    return TOOL_MODE_CATALOG


def mode_descriptor(panel: ToolsPanel, mode: str) -> ToolModeDescriptor | None:
    return TOOL_MODE_BY_NAME.get(str(mode or ""))


def mode_groups_by_purpose(
    panel: ToolsPanel,
) -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return tool_modes_by_purpose()


def mode_groups_by_panel_group(
    panel: ToolsPanel,
) -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return tool_modes_by_panel_group()


def mode_groups_by_shape(
    panel: ToolsPanel,
) -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return tool_modes_by_shape()


def mode_groups_by_feature_kind(
    panel: ToolsPanel,
) -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return tool_modes_by_feature_kind()


def find_mode_by_semantics(
    panel: ToolsPanel,
    *,
    purpose: str,
    shape: str = "",
    feature_kind: str = "",
) -> ToolModeDescriptor | None:
    return find_tool_mode(
        purpose=purpose,
        shape=shape,
        feature_kind=feature_kind,
    )


def matching_modes_by_semantics(
    panel: ToolsPanel,
    *,
    panel_group: str = "",
    purpose: str = "",
    shape: str = "",
    feature_kind: str = "",
) -> tuple[ToolModeDescriptor, ...]:
    return matching_tool_modes(
        panel_group=panel_group,
        purpose=purpose,
        shape=shape,
        feature_kind=feature_kind,
    )


def set_mode_by_semantics(
    panel: ToolsPanel,
    *,
    purpose: str,
    shape: str = "",
    feature_kind: str = "",
) -> bool:
    descriptor = find_tool_mode(
        purpose=purpose,
        shape=shape,
        feature_kind=feature_kind,
    )
    if descriptor is None:
        logger.error(
            "ToolsPanel: semantic mode not found purpose=%s shape=%s feature_kind=%s",
            purpose,
            shape,
            feature_kind,
        )
        return False
    if not panel._descriptor_allowed_by_app_mode(descriptor):
        panel._report_feature_mode_blocked(descriptor, "set_mode_by_semantics")
        return False
    panel.set_mode(descriptor.mode)
    return True


def refresh_mode_feature_profile(panel: ToolsPanel) -> bool:
    profile = feature_profile_for_owner(
        panel,
        context="ToolsPanel.refresh_mode_feature_profile",
    )
    for intent_descriptor in CREATION_INTENT_CATALOG:
        enabled = not intent_descriptor.is_feature or profile.allows_feature_kind(
            intent_descriptor.feature_kind
        )
        action = panel.creation_intent_actions.get(intent_descriptor.intent)
        if action is not None:
            action.setEnabled(enabled)
        panel._set_creation_intent_enabled(intent_descriptor.intent, enabled)

    spec_changed = False
    if panel._creation_spec.feature_kind and not profile.allows_feature_kind(
        panel._creation_spec.feature_kind
    ):
        panel._creation_spec = creation_spec(CreationIntent.ELEMENT)
        spec_changed = True

    active_spec = creation_spec_for_mode(panel._current_mode_name)
    if (
        active_spec is not None
        and active_spec.feature_kind
        and not profile.allows_feature_kind(active_spec.feature_kind)
    ):
        # A selector-profile transition must update the real canvas mode as
        # well as the controls.  Keeping a blocked feature mode active while
        # the combo shows "Element" would recreate the contradiction this
        # model is intended to prevent.
        panel.set_mode("select")

    panel._sync_creation_controls()
    project_status.refresh_recording_codegen_widget(panel)
    if spec_changed:
        panel.creation_spec_changed.emit(panel._creation_spec)
    return spec_changed


def descriptor_allowed_by_app_mode(
    panel: ToolsPanel, descriptor: ToolModeDescriptor
) -> bool:
    if not descriptor.feature_kind:
        return True
    return panel._feature_kind_allowed_by_selector_mode(descriptor.feature_kind)


def feature_kind_allowed_by_selector_mode(panel: ToolsPanel, feature_kind: str) -> bool:
    return feature_kind_allowed_for_owner(
        panel,
        feature_kind,
        context="ToolsPanel.feature_kind_allowed",
    )


def report_feature_mode_blocked(
    panel: ToolsPanel,
    descriptor: ToolModeDescriptor | None,
    operation: str,
    *,
    feature_kind: str = "",
) -> None:
    profile = feature_profile_for_owner(
        panel,
        context="ToolsPanel.feature_mode_blocked",
    )
    mode = descriptor.mode if descriptor is not None else ""
    kind = feature_kind or (descriptor.feature_kind if descriptor is not None else "")
    message = QCoreApplication.translate(
        "ToolsPanel",
        "Инструмент признака недоступен для режима селектора {mode}: " "{tool}.",
    ).format(
        mode=profile.mode.value,
        tool=mode or kind or "unknown",
    )
    logger.error(
        "ToolsPanel: feature mode blocked operation=%s mode=%s "
        "feature_kind=%s selector_mode=%s",
        operation,
        mode,
        kind,
        profile.mode.value,
    )
    window = panel.window()
    status_bar = getattr(window, "statusBar", None)
    if callable(status_bar):
        bar = status_bar()
        if bar is not None:
            bar.showMessage(message, 5000)


def set_creation_intent_enabled(
    panel: ToolsPanel, intent: object, enabled: bool
) -> None:
    index = panel.creation_intent_combo.findData(parse_creation_intent(intent).value)
    if index < 0:
        return
    set_combo_item_enabled(panel.creation_intent_combo, index, bool(enabled))


def set_current_mode_display(panel: ToolsPanel, mode_name: str) -> None:
    panel._current_mode_name = str(mode_name or "")
    previous_spec = panel._creation_spec
    mode_spec = creation_spec_for_mode(mode_name)
    if mode_spec is not None:
        panel._creation_spec = mode_spec
        if mode_spec.shape in LASSO_SHAPES:
            panel._last_lasso_shape = mode_spec.shape
    profile_changed_spec = panel.refresh_mode_feature_profile()
    panel._sync_creation_controls()
    if not profile_changed_spec and panel._creation_spec != previous_spec:
        panel.creation_spec_changed.emit(panel._creation_spec)
    panel.mode_display_changed.emit(panel._current_mode_name)
