"""
Element selector toolbar.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping

from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.application.creation_tools import (
    SHAPE_PATH,
    CreationIntent,
    CreationSpec,
    creation_spec,
    creation_spec_for_mode,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.application.project_state import ProjectState
from screen_selector.selector.application.tool_preferences import ToolPreferences, ToolPreset

from ..context_menu import popup_context_menu
from .panel_components import (
    creation_modes,
    layout,
    magnifier,
    menus,
    presentation,
    project_status,
    translation,
    tool_history,
)
from .panel_components.catalog import (
    CANVAS_TOOL_PALETTE_ROWS,
    EDIT_TOOL_MODES,
    LASSO_SHAPES,
    SHAPE_MODE_BY_SHAPE,
    ToolModeDescriptor,
)
from .panel_components.image_edit import ImageEditBlock
from .panel_components.palette import CanvasToolPalette

logger = logging.getLogger(__name__)


class ToolsPanel(QWidget):
    """
    Narrow selector toolbar with a compact saving block.
    """

    mode_changed = Signal(str)
    mode_display_changed = Signal(str)
    click_create_changed = Signal(bool)
    creation_spec_changed = Signal(object)
    delete_requested = Signal()
    new_project_requested = Signal()
    clear_project_requested = Signal()
    save_requested = Signal()
    save_only_requested = Signal()
    load_requested = Signal()
    project_open_menu_requested = Signal()
    open_project_file_requested = Signal()
    open_project_path_requested = Signal(str)
    browse_projects_requested = Signal(str)
    update_background_requested = Signal()
    voice_annotation_requested = Signal()
    agent_voice_task_requested = Signal()
    semantic_review_confirm_requested = Signal()
    semantic_review_reject_requested = Signal()
    magnifier_toggle_requested = Signal(bool)
    magnifier_settings_changed = Signal(str, bool, bool, bool)
    magnetic_lasso_options_changed = Signal(int, int, int)
    relation_type_changed = Signal(str)
    zoom_in_requested = Signal()
    zoom_out_requested = Signal()
    reset_zoom_requested = Signal()
    fit_zoom_requested = Signal()
    pan_x_changed = Signal(int)
    pan_y_changed = Signal(int)
    settings_requested = Signal()
    save_profile_settings_requested = Signal()
    open_result_requested = Signal()
    open_code_tool_requested = Signal()
    recording_codegen_requested = Signal()
    current_project_requested = Signal()
    project_state_hovered = Signal()

    # Wide enough for the longest Russian caption, "Open result".
    BTN_WIDTH_L = 122
    BTN_WIDTH_M = 52
    BTN_WIDTH_S = 26
    BTN_HEIGHT = 26
    PROJECT_STATE_HEIGHT = 17
    SAVE_PROFILE_CHANGE_HEIGHT = 18
    SAVE_PROFILE_SUMMARY_HEIGHT = 40
    SAVE_PROFILE_CLUSTER_SPACING = 2
    PANEL_MARGIN = 8
    PANEL_SPACING = 8
    GROUP_MARGIN = 8
    GROUP_SPACING = 6
    BUTTON_SIDE_PADDING = 8
    PANEL_WIDTH_EXTRA = (PANEL_MARGIN * 2) + (GROUP_MARGIN * 2) + 4

    def __init__(
        self, parent=None, translation_manager=None, settings_manager=None,
        *, local_state_service=None, tool_activation_guard=None,
    ):
        super().__init__(parent)
        self.setAutoFillBackground(True)
        self.translation_manager = translation_manager
        self.settings_manager = settings_manager
        from .shortcut_catalog import get_shortcut_service
        self.shortcut_service = get_shortcut_service(settings_manager)
        self.local_state_service = local_state_service
        self.tool_activation_guard = tool_activation_guard
        self.canvas_palette_settings_adapter = None
        self.tool_preferences = ToolPreferences.from_payload(
            local_state_service.load_tool_preferences() if local_state_service else {}
        )
        self._click_create = self.tool_preferences.click_create
        self.click_create_applier = None
        self._previous_tool_preset = None
        if self.translation_manager:
            self.translation_manager.register_widget(self)

        self.mode_buttons: Dict[str, QToolButton] = {}
        self.mode_actions: Dict[str, QAction] = {}
        self.creation_intent_actions: Dict[CreationIntent, QAction] = {}
        self.shape_actions: Dict[str, QAction] = {}
        self._mode_texts: Dict[str, str] = {}
        self._mode_tooltips: Dict[str, str] = {}
        self._mode_summaries: Dict[str, str] = {}
        self._mode_details: Dict[str, str] = {}
        self._creation_spec = creation_spec(
            CreationIntent.ELEMENT, self.tool_preferences.last_shapes.get("element")
        )
        self._current_mode_name = ""
        self.canvas_tools_adapter = None
        self._last_lasso_shape = SHAPE_PATH
        self._project_state = ProjectState(opening=True)
        self._save_profile_line1 = "—"
        self._save_profile_line2 = "—"
        self._save_profile_action_line = QCoreApplication.translate(
            "SelectorMessages",
            "Изменить...",
        )
        self._save_profile_is_default = False
        self._save_prepares_environment = False
        self._code_tool_name = "—"
        self._code_tool_enabled = True
        self._semantic_review_pending = False
        self._semantic_review_preview: dict[str, Any] = {}
        self._relation_type = EdgeType.HIERARCHY
        self.relation_type_actions: dict[EdgeType, QAction] = {}

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(
            self.PANEL_MARGIN,
            self.PANEL_MARGIN,
            self.PANEL_MARGIN,
            self.PANEL_MARGIN,
        )
        self.layout.setSpacing(self.PANEL_SPACING)
        self.layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)

        self.modes_group = QGroupBox(self)
        self.modes_layout = QVBoxLayout(self.modes_group)
        self.modes_layout.setContentsMargins(
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
        )
        self.modes_layout.setSpacing(self.GROUP_SPACING)

        self.actions_group = QGroupBox(self)
        self.actions_layout = QVBoxLayout(self.actions_group)
        self.actions_layout.setContentsMargins(
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
        )
        self.actions_layout.setSpacing(self.GROUP_SPACING)

        self.view_group = QGroupBox(self)
        self.view_layout = QVBoxLayout(self.view_group)
        self.view_layout.setContentsMargins(
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
        )
        self.view_layout.setSpacing(self.GROUP_SPACING)

        self.project_group = QGroupBox(self)
        self.project_layout = QVBoxLayout(self.project_group)
        self.project_layout.setContentsMargins(
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
            self.GROUP_MARGIN,
        )
        self.project_layout.setSpacing(self.GROUP_SPACING)

        self.init_ui()
        # Source-image editing: collapsed by default, between tools and actions.
        self.image_edit_group = ImageEditBlock(self)

        self.layout.addWidget(self.project_bar)
        self.layout.addWidget(self.modes_group)
        self.layout.addWidget(self.image_edit_group)
        self.layout.addWidget(self.actions_group)
        self.layout.addWidget(self.view_group)
        self.layout.addStretch(1)
        self.layout.addWidget(self.project_group)

        self.setFixedWidth(self.BTN_WIDTH_L + self.PANEL_WIDTH_EXTRA)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.retranslate_ui()
        self.refresh_mode_feature_profile()
        self.refresh_scroll_content_size()
        from .panel_components.shortcuts import PickerShortcutFilter
        self._picker_shortcuts = PickerShortcutFilter(self)
        self.shortcut_service.changed.connect(self.retranslate_ui)

    def sizeHint(self) -> QSize:
        return QSize(
            self.BTN_WIDTH_L + self.PANEL_WIDTH_EXTRA,
            self._content_height_hint(),
        )

    def minimumSizeHint(self) -> QSize:
        return QSize(
            self.BTN_WIDTH_L + self.PANEL_WIDTH_EXTRA,
            self._content_height_hint(),
        )

    def _content_height_hint(self) -> int:
        layout_hint = self.layout.sizeHint().height() if self.layout is not None else 0
        return max(layout_hint, self.BTN_HEIGHT)

    def refresh_scroll_content_size(self) -> None:
        """Keep fixed-height controls scrollable instead of vertically compressed."""
        self.setMinimumHeight(self._content_height_hint())
        self.setFixedWidth(self.BTN_WIDTH_L + self.PANEL_WIDTH_EXTRA)
        self.updateGeometry()

    def take_project_bar(self) -> QWidget:
        """Hand the file commands and project name to a host that keeps them
        outside the scrolled part of the panel. The panel still owns them."""
        self.layout.removeWidget(self.project_bar)
        self.refresh_scroll_content_size()
        return self.project_bar

    def init_ui(self) -> None:
        return layout.init_ui(self)

    def _init_mode_actions(self) -> None:
        return layout.init_mode_actions(self)

    def _init_markup_controls(self) -> None:
        return layout.init_markup_controls(self)

    def _select_shape_action(self, shape: str) -> bool:
        previous_shape = self._last_lasso_shape
        if shape in LASSO_SHAPES:
            self._last_lasso_shape = shape
        activated = self.select_creation_shape(shape)
        if not activated:
            self._last_lasso_shape = previous_shape
        self._sync_lasso_button_action()
        return activated

    def current_lasso_action(self) -> QAction:
        return self.shape_actions[self._last_lasso_shape]

    def _sync_lasso_button_action(self) -> None:
        button = self.mode_buttons.get("create_lasso")
        if button is None:
            return
        button.setDefaultAction(self.current_lasso_action())
        if hasattr(self, "lasso_menu"):
            button.setMenu(self.lasso_menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    def _setting_int(self, key: str, default: int) -> int:
        manager = self.settings_manager
        getter = getattr(manager, "get_setting", None)
        if not callable(getter):
            return default
        try:
            return int(getter(key, default, expected_type=int))
        except TypeError:
            try:
                return int(getter(key, default))
            except (TypeError, ValueError, RuntimeError):
                return default
        except (ValueError, RuntimeError):
            return default

    def _build_relation_type_menu(self, parent: QWidget) -> QMenu:
        return menus.build_relation_type_menu(self, parent)

    def universal_tool_menu(self, parent: QWidget) -> QMenu:
        from .panel_components.tool_options import create_menu
        return create_menu(self, parent)

    def relation_type_menu(self, parent: QWidget) -> QMenu:
        return menus.relation_type_menu(self, parent)

    def _select_relation_type(self, edge_type: EdgeType | str) -> None:
        return menus.select_relation_type(self, edge_type)

    def relation_type(self) -> EdgeType:
        return menus.relation_type(self)

    def set_relation_type(self, edge_type: EdgeType | str) -> None:
        return menus.set_relation_type(self, edge_type)

    def _build_lasso_menu(
        self,
        parent: QWidget,
        *,
        include_options: bool,
    ) -> QMenu:
        return menus.build_lasso_menu(self, parent, include_options=include_options)

    def lasso_variant_menu(self, parent: QWidget) -> QMenu:
        return menus.lasso_variant_menu(self, parent)

    @staticmethod
    def _add_lasso_option_spin(
        menu: QMenu,
        *,
        minimum: int,
        maximum: int,
        value: int,
    ) -> QSpinBox:
        return menus.add_lasso_option_spin(
            menu, minimum=minimum, maximum=maximum, value=value
        )

    def magnetic_lasso_options(self) -> tuple[int, int, int]:
        return menus.magnetic_lasso_options(self)

    def _emit_magnetic_lasso_options(self, _value: int = 0) -> None:
        return menus.emit_magnetic_lasso_options(self, _value)

    def _create_tool_row(self) -> QHBoxLayout:
        return presentation.create_tool_row(self)

    def _create_action_tool_button(self, action: QAction) -> QToolButton:
        return presentation.create_action_tool_button(self, action)

    def _create_button(
        self,
        *,
        text: str = "",
        width: int | None = None,
        height: int | None = None,
        checkable: bool = False,
        flat: bool = False,
        align_left: bool | None = None,
        on_click=None,
    ) -> QPushButton:
        return presentation.create_button(
            self,
            text=text,
            width=width,
            height=height,
            checkable=checkable,
            flat=flat,
            align_left=align_left,
            on_click=on_click,
        )

    def _button_style(
        self,
        *,
        align_left: bool = True,
        selected: bool = False,
    ) -> str:
        return presentation.button_style(self, align_left=align_left, selected=selected)

    def _tooltip_width(self) -> int:
        return presentation.tooltip_width(self)

    def _tooltip_html(
        self,
        summary: str,
        width: int,
        *,
        details: str | None = None,
    ) -> str:
        return presentation.tooltip_html(self, summary, width, details=details)

    def set_semantic_review_pending(
        self,
        pending: bool,
        preview: Mapping[str, Any] | None = None,
    ) -> None:
        return presentation.set_semantic_review_pending(self, pending, preview)

    def semantic_review_pending(self) -> bool:
        return presentation.semantic_review_pending(self)

    def _semantic_review_summary(self) -> str:
        return presentation.semantic_review_summary(self)

    def _update_semantic_review_tooltips(self, width: int) -> None:
        return presentation.update_semantic_review_tooltips(self, width)

    def _set_mode_button_content(
        self,
        mode: str,
        *,
        text: str,
        summary: str,
        width: int,
        details: str | None = None,
    ) -> None:
        return presentation.set_mode_button_content(
            self, mode, text=text, summary=summary, width=width, details=details
        )

    def mode_tooltip(self, mode: str) -> str:
        return presentation.mode_tooltip(self, mode)

    def mode_text(self, mode: str) -> str:
        return presentation.mode_text(self, mode)

    def mode_summary(self, mode: str) -> str:
        return presentation.mode_summary(self, mode)

    def canvas_tool_palette_tooltip(self, mode: str) -> str:
        return presentation.canvas_tool_palette_tooltip(self, mode)

    def direct_mode_button_names(self) -> tuple[str, ...]:
        return tuple(self.mode_buttons.keys())

    def canvas_tool_palette_modes(self) -> tuple[str, ...]:
        return tuple(mode for row in CANVAS_TOOL_PALETTE_ROWS for mode in row)

    def create_canvas_tool_palette(self, parent=None) -> "CanvasToolPalette":
        return CanvasToolPalette(self, parent=parent or self)

    def show_canvas_tool_palette(
        self,
        global_pos,
        *,
        parent=None,
    ) -> "CanvasToolPalette":
        palette = self.create_canvas_tool_palette(parent=parent)
        popup_context_menu(palette, global_pos)
        return palette

    def set_mode(self, mode: str) -> None:
        return creation_modes.set_mode(self, mode)

    def activate_mode(self, mode: str) -> bool:
        return creation_modes.activate_mode(self, mode)

    def current_tool_preset(self):
        return tool_history.current_preset(self)

    def activate_tool_preset(self, preset: ToolPreset) -> bool:
        return tool_history.activate_preset(self, preset)

    def previous_tool_preset(self):
        return tool_history.previous_preset(self)

    def activate_previous_tool(self) -> bool:
        previous = self.previous_tool_preset()
        return previous is not None and self.activate_tool_preset(previous)

    @property
    def click_create(self) -> bool:
        """Experimental option of the universal tool: a click starts a shape."""
        return self._click_create

    def set_click_create(self, enabled: bool, persist: bool = True) -> bool:
        """Switch the option through the Canvas owner; the tool does not change."""

        enabled = bool(enabled)
        if self._click_create != enabled:
            if self.tool_activation_guard is not None and not self.tool_activation_guard():
                return False
            apply_option = self.click_create_applier
            if callable(apply_option) and apply_option(enabled) is False:
                return False
            self._click_create = enabled
            self.click_create_changed.emit(enabled)
        if persist and self.tool_preferences.click_create != enabled:
            self.tool_preferences.click_create = enabled
            self._save_tool_preferences()
        return True

    def tool_preset_available(self, preset: ToolPreset) -> bool:
        return tool_history.preset_available(self, preset)

    def tool_preset_label(self, preset: ToolPreset, *, compact: bool = False) -> str:
        return tool_history.preset_label(self, preset, compact=compact)

    def _save_tool_preferences(self) -> None:
        if self.local_state_service is not None:
            self.local_state_service.save_tool_preferences(
                self.tool_preferences.to_payload()
            )

    def toggle_pinned_tool(self, preset: ToolPreset) -> bool:
        before = tuple(self.tool_preferences.pinned)
        self.tool_preferences.toggle_pin(preset)
        changed = tuple(self.tool_preferences.pinned) != before
        if changed:
            self._save_tool_preferences()
        return changed

    def _current_mode_descriptor(self) -> ToolModeDescriptor | None:
        return creation_modes.current_mode_descriptor(self)

    def current_creation_spec(self) -> CreationSpec:
        return creation_modes.current_creation_spec(self)

    def _on_creation_intent_activated(self, index: int) -> None:
        return creation_modes.on_creation_intent_activated(self, index)

    def select_creation_intent(self, intent: object) -> bool:
        return creation_modes.select_creation_intent(self, intent)

    def select_creation_shape(self, shape: object) -> bool:
        return creation_modes.select_creation_shape(self, shape)

    def _activate_creation_spec(
        self,
        spec: CreationSpec,
        *,
        operation: str,
    ) -> bool:
        return creation_modes.activate_creation_spec(self, spec, operation=operation)

    def mode_catalog(self) -> tuple[ToolModeDescriptor, ...]:
        return creation_modes.mode_catalog(self)

    def mode_descriptor(self, mode: str) -> ToolModeDescriptor | None:
        return creation_modes.mode_descriptor(self, mode)

    def mode_groups_by_purpose(self) -> dict[str, tuple[ToolModeDescriptor, ...]]:
        return creation_modes.mode_groups_by_purpose(self)

    def mode_groups_by_panel_group(self) -> dict[str, tuple[ToolModeDescriptor, ...]]:
        return creation_modes.mode_groups_by_panel_group(self)

    def mode_groups_by_shape(self) -> dict[str, tuple[ToolModeDescriptor, ...]]:
        return creation_modes.mode_groups_by_shape(self)

    def mode_groups_by_feature_kind(self) -> dict[str, tuple[ToolModeDescriptor, ...]]:
        return creation_modes.mode_groups_by_feature_kind(self)

    def find_mode_by_semantics(
        self,
        *,
        purpose: str,
        shape: str = "",
        feature_kind: str = "",
    ) -> ToolModeDescriptor | None:
        return creation_modes.find_mode_by_semantics(
            self, purpose=purpose, shape=shape, feature_kind=feature_kind
        )

    def matching_modes_by_semantics(
        self,
        *,
        panel_group: str = "",
        purpose: str = "",
        shape: str = "",
        feature_kind: str = "",
    ) -> tuple[ToolModeDescriptor, ...]:
        return creation_modes.matching_modes_by_semantics(
            self,
            panel_group=panel_group,
            purpose=purpose,
            shape=shape,
            feature_kind=feature_kind,
        )

    def set_mode_by_semantics(
        self,
        *,
        purpose: str,
        shape: str = "",
        feature_kind: str = "",
    ) -> bool:
        return creation_modes.set_mode_by_semantics(
            self, purpose=purpose, shape=shape, feature_kind=feature_kind
        )

    def refresh_mode_feature_profile(self) -> bool:
        return creation_modes.refresh_mode_feature_profile(self)

    def _descriptor_allowed_by_app_mode(self, descriptor: ToolModeDescriptor) -> bool:
        return creation_modes.descriptor_allowed_by_app_mode(self, descriptor)

    def _feature_kind_allowed_by_selector_mode(self, feature_kind: str) -> bool:
        return creation_modes.feature_kind_allowed_by_selector_mode(self, feature_kind)

    def _report_feature_mode_blocked(
        self,
        descriptor: ToolModeDescriptor | None,
        operation: str,
        *,
        feature_kind: str = "",
    ) -> None:
        return creation_modes.report_feature_mode_blocked(
            self, descriptor, operation, feature_kind=feature_kind
        )

    def _set_creation_intent_enabled(self, intent: object, enabled: bool) -> None:
        return creation_modes.set_creation_intent_enabled(self, intent, enabled)

    def set_current_mode_display(self, mode_name: str) -> None:
        return creation_modes.set_current_mode_display(self, mode_name)

    def _direct_mode_name_for_display(self, mode_name: str) -> str:
        normalized_mode = str(mode_name or "")
        if normalized_mode in EDIT_TOOL_MODES:
            return normalized_mode
        spec = creation_spec_for_mode(normalized_mode)
        if spec is None:
            return ""
        if spec.shape in LASSO_SHAPES:
            return "create_lasso"
        return SHAPE_MODE_BY_SHAPE.get(spec.shape, "")

    def _sync_creation_controls(self) -> None:
        return presentation.sync_creation_controls(self)

    def _creation_intent_labels(self) -> dict[CreationIntent, str]:
        return presentation.creation_intent_labels(self)

    def creation_intent_text(self, intent: object | None = None) -> str:
        return presentation.creation_intent_text(self, intent)

    def creation_intent_short_text(self, intent: object | None = None) -> str:
        return presentation.creation_intent_short_text(self, intent)

    def _refresh_creation_intent_content(self, width: int) -> None:
        return presentation.refresh_creation_intent_content(self, width)

    def _refresh_shape_action_content(self) -> None:
        return presentation.refresh_shape_action_content(self)

    def on_magnifier_toggled(self, checked: bool) -> None:
        return magnifier.on_magnifier_toggled(self, checked)

    def _toggle_mag_spoiler(self) -> None:
        return magnifier.toggle_mag_spoiler(self)

    def _refresh_mag_spoiler_label(self) -> None:
        return magnifier.refresh_mag_spoiler_label(self)

    def _refresh_mag_summary(self) -> None:
        return magnifier.refresh_mag_summary(self)

    def _emit_mag_settings(self) -> None:
        return magnifier.emit_mag_settings(self)

    def magnifier_settings(self) -> tuple[str, bool, bool, bool]:
        return magnifier.magnifier_settings(self)

    def apply_magnifier_settings(
        self,
        mode: str,
        grid: bool,
        crosshair: bool,
        frames: bool,
    ) -> None:
        """Sync spoiler controls from external state without re-emitting the signal."""

        return magnifier.apply_magnifier_settings(self, mode, grid, crosshair, frames)

    def set_magnifier_button_checked(self, checked: bool) -> None:
        return magnifier.set_magnifier_button_checked(self, checked)

    def set_pan_x_range(self, min_x: int, max_x: int) -> None:
        _ = (min_x, max_x)

    def set_pan_y_range(self, min_y: int, max_y: int) -> None:
        _ = (min_y, max_y)

    def set_pan_slider_values(self, x: int | None = None, y: int | None = None) -> None:
        _ = (x, y)

    def keyPressEvent(self, event) -> None:
        super().keyPressEvent(event)

    def set_project_state(self, state: ProjectState) -> None:
        """Show the name, the phrase and the marks of the open project."""
        return project_status.set_project_state(self, state)

    def set_save_profile_view(
        self,
        *,
        line1: str,
        line2: str,
        action_line: str,
        is_default: bool = False,
        prepares_environment: bool = False,
    ) -> None:
        return project_status.set_save_profile_view(
            self,
            line1=line1,
            line2=line2,
            action_line=action_line,
            is_default=is_default,
            prepares_environment=prepares_environment,
        )

    def set_code_tool_view(self, *, editor_name: str, enabled: bool = True) -> None:
        return project_status.set_code_tool_view(
            self, editor_name=editor_name, enabled=enabled
        )

    def _refresh_project_state(self) -> None:
        return project_status.refresh_project_state(self)

    def _refresh_save_profile_widgets(self) -> None:
        return project_status.refresh_save_profile_widgets(self)

    def _refresh_code_tool_widget(self) -> None:
        return project_status.refresh_code_tool_widget(self)

    def bind_image_edit_controller(self, controller, canvas=None) -> None:
        """Project the source-image edit draft owned by ``controller``."""
        self.image_edit_group.bind(controller, canvas)

    def retranslate_ui(self) -> None:
        translation.retranslate_ui(self)
        image_edit = getattr(self, "image_edit_group", None)
        if image_edit is not None:
            image_edit.retranslate_ui()
