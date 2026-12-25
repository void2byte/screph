"""Layout.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.application.creation_tools import (
    CREATION_INTENT_CATALOG,
    SHAPE_PATH,
)
from ui_common.assets import load_icon
from ui_common.combobox import set_combo_item_flags
from ui_common.icons import themed_icon
from ui_common.palette import SECONDARY_TEXT, set_secondary_style_sheet

if TYPE_CHECKING:
    from ..panel import ToolsPanel

import logging

logger = logging.getLogger("screen_selector.selector.ui.tools.panel")


def _tool_mode_icon(mode: str):
    if mode == "navigate":
        return themed_icon("hand")
    return load_icon(CANVAS_TOOL_MODE_ICONS[mode])

from .catalog import (
    CANVAS_TOOL_MODE_ICONS,
    DIRECT_REGION_SHAPES,
    EDIT_TOOL_MODES,
    SHAPE_BY_SHAPE_MODE,
    SHAPE_MODE_BY_SHAPE,
    TOOL_MODE_CATALOG,
)
from .menus import _place_tool_menu_below_icon
from .project_status import ModifiedBadge, ProjectStateLine
from .intent_picker import CreationIntentCombo, CreationIntentDelegate, GROUP_ROLE, group_start


def init_ui(panel: ToolsPanel) -> None:
    panel._init_mode_actions()
    panel._init_markup_controls()

    panel.delete_btn = panel._create_button(
        on_click=lambda: panel.delete_requested.emit()
    )
    panel.actions_layout.addWidget(panel.delete_btn)

    panel.update_bg_button = panel._create_button(
        on_click=lambda: panel.update_background_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.update_bg_button,
        QCoreApplication.translate("ToolsPanel", "Снимок экрана (F5)"),
        glyph="camera",
    )
    panel.actions_layout.addWidget(panel.update_bg_button)

    panel.voice_annotate_btn = panel._create_button(
        on_click=lambda: panel.voice_annotation_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.voice_annotate_btn,
        QCoreApplication.translate(
            "ToolsPanel", "Голосовая аннотация выбранного объекта"
        ),
        glyph="mic-note",
    )
    panel.actions_layout.addWidget(panel.voice_annotate_btn)

    panel.agent_voice_task_btn = panel._create_button(
        on_click=lambda: panel.agent_voice_task_requested.emit()
    )
    # A click that took the focus would end the recording and then start another one.
    panel.agent_voice_task_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    panel.actions_layout.addWidget(panel.agent_voice_task_btn)

    panel.semantic_review_row_layout = QHBoxLayout()
    panel.semantic_review_row_layout.setContentsMargins(0, 0, 0, 0)
    panel.semantic_review_row_layout.setSpacing(4)
    panel.semantic_review_confirm_btn = panel._create_button(
        text="✓",
        width=panel.BTN_WIDTH_M,
        align_left=False,
        on_click=lambda: panel.semantic_review_confirm_requested.emit(),
    )
    panel.semantic_review_reject_btn = panel._create_button(
        text="×",
        width=panel.BTN_WIDTH_M,
        align_left=False,
        on_click=lambda: panel.semantic_review_reject_requested.emit(),
    )
    panel.semantic_review_confirm_btn.setEnabled(False)
    panel.semantic_review_reject_btn.setEnabled(False)
    panel.semantic_review_row_layout.addWidget(panel.semantic_review_confirm_btn)
    panel.semantic_review_row_layout.addWidget(panel.semantic_review_reject_btn)
    panel.semantic_review_row_layout.addStretch(1)
    panel.actions_layout.addLayout(panel.semantic_review_row_layout)

    panel.magnifier_btn = panel._create_button(
        checkable=True, width=panel.BTN_HEIGHT, align_left=False
    )
    set_compact_icon(
        panel.magnifier_btn,
        QCoreApplication.translate("ToolsPanel", "Лупа"),
        glyph="search",
    )
    panel.magnifier_btn.toggled.connect(panel.on_magnifier_toggled)
    panel.view_layout.addWidget(panel.magnifier_btn)

    # --- Collapsible magnifier settings spoiler ---
    panel._mag_spoiler_open = False

    panel._mag_spoiler_toggle = QPushButton(panel)
    panel._mag_spoiler_toggle.setFixedWidth(panel.BTN_WIDTH_L)
    panel._mag_spoiler_toggle.setFixedHeight(18)
    panel._mag_spoiler_toggle.setFlat(True)
    panel._mag_spoiler_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
    # Secondary color, not mid: mid on the panel background is nearly
    # invisible in both themes, and these two lines are the only state of
    # the magnifier shown while its settings are folded.
    set_secondary_style_sheet(
        panel._mag_spoiler_toggle,
        f"text-align:left; padding:0 4px; color:{SECONDARY_TEXT}; border:none;",
    )
    panel._mag_spoiler_toggle.clicked.connect(panel._toggle_mag_spoiler)

    panel._mag_summary_btn = panel._create_button(
        height=panel.SAVE_PROFILE_SUMMARY_HEIGHT,
        flat=True,
        on_click=panel._toggle_mag_spoiler,
    )
    set_secondary_style_sheet(
        panel._mag_summary_btn,
        f"text-align:left; padding:0 2px; border:none; color:{SECONDARY_TEXT};",
    )

    panel._mag_spoiler_body = QWidget(panel)
    panel._mag_spoiler_body.setVisible(False)
    body_layout = QVBoxLayout(panel._mag_spoiler_body)
    body_layout.setContentsMargins(4, 2, 4, 2)
    body_layout.setSpacing(4)

    panel._mag_mode_combo = QComboBox(panel._mag_spoiler_body)
    panel._mag_mode_combo.setFixedWidth(panel.BTN_WIDTH_L)
    panel._mag_mode_combo.addItem("", "context")
    panel._mag_mode_combo.addItem("", "detail")
    panel._mag_mode_combo.addItem("", "values")
    panel._mag_mode_combo.setCurrentIndex(1)
    panel._mag_mode_combo.currentIndexChanged.connect(panel._emit_mag_settings)
    body_layout.addWidget(panel._mag_mode_combo)

    panel._mag_grid_check = QCheckBox("", panel._mag_spoiler_body)
    panel._mag_grid_check.setChecked(True)
    panel._mag_grid_check.toggled.connect(panel._emit_mag_settings)
    body_layout.addWidget(panel._mag_grid_check)

    panel._mag_cross_check = QCheckBox("", panel._mag_spoiler_body)
    panel._mag_cross_check.setChecked(True)
    panel._mag_cross_check.toggled.connect(panel._emit_mag_settings)
    body_layout.addWidget(panel._mag_cross_check)

    panel._mag_frames_check = QCheckBox("", panel._mag_spoiler_body)
    panel._mag_frames_check.setChecked(True)
    panel._mag_frames_check.toggled.connect(panel._emit_mag_settings)
    body_layout.addWidget(panel._mag_frames_check)

    panel._mag_cluster_layout = QVBoxLayout()
    panel._mag_cluster_layout.setContentsMargins(0, 0, 0, 0)
    panel._mag_cluster_layout.setSpacing(panel.SAVE_PROFILE_CLUSTER_SPACING)
    panel._mag_cluster_layout.addWidget(panel._mag_spoiler_toggle)
    panel._mag_cluster_layout.addWidget(panel._mag_summary_btn)
    panel._mag_cluster_layout.addWidget(panel._mag_spoiler_body)
    panel.view_layout.addLayout(panel._mag_cluster_layout)
    panel._refresh_mag_spoiler_label()

    panel.zoom_row_layout = QHBoxLayout()
    panel.zoom_row_layout.setContentsMargins(0, 0, 0, 0)
    panel.zoom_row_layout.setSpacing(4)

    panel.zoom_plus_btn = panel._create_button(
        text="+",
        width=panel.BTN_WIDTH_S,
        align_left=False,
        on_click=lambda: panel.zoom_in_requested.emit(),
    )
    panel.zoom_row_layout.addWidget(panel.zoom_plus_btn)

    panel.zoom_reset_btn = panel._create_button(
        text="100%",
        width=panel.BTN_WIDTH_M,
        align_left=False,
        on_click=lambda: panel.reset_zoom_requested.emit(),
    )
    panel.zoom_row_layout.addWidget(panel.zoom_reset_btn)

    panel.zoom_minus_btn = panel._create_button(
        text="−",
        width=panel.BTN_WIDTH_S,
        align_left=False,
        on_click=lambda: panel.zoom_out_requested.emit(),
    )
    panel.zoom_row_layout.addWidget(panel.zoom_minus_btn)
    panel.zoom_row_layout.addStretch(1)
    panel.view_layout.addLayout(panel.zoom_row_layout)

    panel.zoom_fit_btn = panel._create_button(
        on_click=lambda: panel.fit_zoom_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.zoom_fit_btn,
        QCoreApplication.translate("ToolsPanel", "Вписать изображение"),
        glyph="fit",
    )
    panel.zoom_fit_btn.setObjectName("selectorFitImageButton")
    panel.view_layout.addWidget(panel.zoom_fit_btn)

    panel.fullscreen_btn = panel._create_button(
        width=panel.BTN_HEIGHT, align_left=False
    )
    set_compact_icon(
        panel.fullscreen_btn,
        QCoreApplication.translate("ToolsPanel", "Полный экран"),
        glyph="fullscreen",
    )
    if panel.parent() and hasattr(panel.parent(), "toggle_full_screen_mode"):
        panel.fullscreen_btn.clicked.connect(panel.parent().toggle_full_screen_mode)
    else:
        logger.warning(
            "Failed to connect the full-screen button: parent or method not found."
        )
        panel.fullscreen_btn.setEnabled(False)
    panel.view_layout.addWidget(panel.fullscreen_btn)

    panel.zoom_in_shortcut = QShortcut(QKeySequence("Ctrl+="), panel)
    panel.zoom_in_shortcut.activated.connect(panel.zoom_in_requested.emit)
    panel.zoom_out_shortcut = QShortcut(QKeySequence("Ctrl+-"), panel)
    panel.zoom_out_shortcut.activated.connect(panel.zoom_out_requested.emit)
    panel.reset_zoom_shortcut = QShortcut(QKeySequence("Ctrl+0"), panel)
    panel.reset_zoom_shortcut.activated.connect(panel.reset_zoom_requested.emit)

    # File commands and the project name stay reachable at any dock height:
    # a host that scrolls the panel takes this bar out of the scrolled part.
    panel.project_bar = QWidget(panel)
    panel.project_bar.setObjectName("ToolsPanelProjectBar")
    panel.project_bar_layout = QVBoxLayout(panel.project_bar)
    # Aligned with the buttons inside the framed groups below.
    panel.project_bar_layout.setContentsMargins(
        panel.GROUP_MARGIN + 3, 0, panel.GROUP_MARGIN, 0
    )
    panel.project_bar_layout.setSpacing(panel.GROUP_SPACING)

    panel.new_project_btn = panel._create_button(
        on_click=lambda: panel.new_project_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.new_project_btn,
        QCoreApplication.translate("ToolsPanel", "Новый проект"),
        glyph="file-add",
    )
    panel.project_bar_layout.addWidget(panel.new_project_btn)
    panel.capture_screenshot_shortcut = QShortcut(QKeySequence("F5"), panel)
    panel.capture_screenshot_shortcut.activated.connect(panel.update_background_requested.emit)

    panel.load_btn = QToolButton(panel)
    panel.load_btn.setObjectName("SelectorOpen")
    panel.load_btn.setFixedHeight(panel.BTN_HEIGHT)
    panel.load_btn.setFixedWidth(panel.BTN_HEIGHT + 12)
    panel.load_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    panel.load_btn.clicked.connect(panel.load_requested.emit)
    panel.load_menu = QMenu(panel.load_btn)
    panel.load_menu.setObjectName("SelectorOpenMenu")
    panel.load_menu.setToolTipsVisible(True)
    panel.load_menu.aboutToShow.connect(panel.project_open_menu_requested.emit)
    panel.load_btn.setMenu(panel.load_menu)
    from .project_open import populate
    populate(panel)
    set_compact_icon(
        panel.load_btn,
        QCoreApplication.translate("ToolsPanel", "Открыть проект"),
        glyph="folder-open",
    )
    panel.project_bar_layout.addWidget(panel.load_btn)

    panel.save_btn = QToolButton(panel)
    panel.save_btn.setObjectName("SelectorSave")
    panel.save_btn.setFixedHeight(panel.BTN_HEIGHT)
    panel.save_btn.setFixedWidth(panel.BTN_HEIGHT + 12)
    panel.save_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    panel.save_btn.clicked.connect(panel.save_requested.emit)
    panel.save_menu = QMenu(panel.save_btn)
    panel.save_menu.setObjectName("SelectorSaveMenu")
    panel.save_only_action = panel.save_menu.addAction("")
    panel.save_only_action.setObjectName("SelectorSaveOnly")
    panel.save_only_action.triggered.connect(panel.save_only_requested.emit)
    panel.save_btn.setMenu(panel.save_menu)
    set_compact_icon(
        panel.save_btn,
        QCoreApplication.translate("ToolsPanel", "Сохранить"),
        glyph="save",
    )
    panel.project_bar_layout.addWidget(panel.save_btn)
    panel.save_modified_badge = ModifiedBadge(panel.save_btn)

    panel.save_profile_change_btn = panel._create_button(
        height=panel.SAVE_PROFILE_CHANGE_HEIGHT,
        flat=True,
        on_click=lambda: panel.save_profile_settings_requested.emit(),
    )
    panel.save_profile_change_btn.setStyleSheet(
        "text-align:left; padding:0 2px; color: palette(link); border:none;"
    )

    panel.save_profile_summary_btn = panel._create_button(
        height=panel.SAVE_PROFILE_SUMMARY_HEIGHT,
        flat=True,
        on_click=lambda: panel.save_profile_settings_requested.emit(),
    )
    panel.save_profile_summary_btn.setStyleSheet(
        "text-align:left; padding:0 2px; border:none;"
    )

    panel.save_profile_cluster_layout = QVBoxLayout()
    panel.save_profile_cluster_layout.setContentsMargins(0, 0, 0, 0)
    panel.save_profile_cluster_layout.setSpacing(panel.SAVE_PROFILE_CLUSTER_SPACING)
    panel.save_profile_cluster_layout.addWidget(panel.save_profile_change_btn)
    panel.save_profile_cluster_layout.addWidget(panel.save_profile_summary_btn)
    panel.project_layout.addLayout(panel.save_profile_cluster_layout)

    panel.clear_project_btn = panel._create_button(
        on_click=panel.clear_project_requested.emit
    )
    panel.clear_project_btn.setObjectName("clearCurrentProjectButton")
    panel.project_layout.addWidget(panel.clear_project_btn)

    panel.open_result_btn = panel._create_button(
        on_click=lambda: panel.open_result_requested.emit()
    )
    panel.project_layout.addWidget(panel.open_result_btn)

    panel.open_code_tool_btn = panel._create_button(
        on_click=lambda: panel.open_code_tool_requested.emit()
    )
    panel.open_code_tool_btn.setObjectName("SelectorSendToCode")
    panel.project_layout.addWidget(panel.open_code_tool_btn)

    panel.recording_codegen_btn = panel._create_button(
        on_click=lambda: panel.recording_codegen_requested.emit()
    )
    panel.recording_codegen_btn.setObjectName("recordingCodegenButton")
    panel.project_layout.addWidget(panel.recording_codegen_btn)

    panel.settings_btn = panel._create_button(
        on_click=lambda: panel.settings_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.settings_btn,
        QCoreApplication.translate("ToolsPanel", "Настройки"),
        glyph="settings",
    )
    panel.project_layout.addWidget(panel.settings_btn)

    panel.current_project_label = QLabel(panel)
    panel.current_project_label.setTextFormat(Qt.TextFormat.PlainText)
    panel.current_project_label.setFixedWidth(panel.BTN_WIDTH_L)
    panel.current_project_label.setFixedHeight(panel.BTN_HEIGHT)
    panel.current_project_label.setAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    panel.current_project_label.setStyleSheet(
        "padding: 0 6px; "
        "border: 1px solid palette(mid); "
        "border-radius: 4px; "
        "background: palette(base);"
    )
    panel.project_bar_layout.addWidget(panel.current_project_label)

    panel.project_state_line = ProjectStateLine(
        panel.project_bar,
        width=panel.BTN_WIDTH_L,
        height=panel.PROJECT_STATE_HEIGHT,
    )
    panel.project_state_line.hovered.connect(panel.project_state_hovered.emit)
    panel.project_bar_layout.addWidget(panel.project_state_line)

    panel.project_save_note = panel._create_button(
        height=panel.PROJECT_STATE_HEIGHT,
        flat=True,
        on_click=lambda: panel.save_profile_settings_requested.emit(),
    )
    panel.project_save_note.setObjectName("ToolsPanelSaveNote")
    panel.project_save_note.setStyleSheet(
        "text-align:left; padding:0 2px; color: palette(link); border:none;"
    )
    panel.project_save_note.hide()
    panel.project_bar_layout.addWidget(panel.project_save_note)

    panel.project_folder_btn = panel._create_button(
        on_click=lambda: panel.current_project_requested.emit(),
        width=panel.BTN_HEIGHT,
        align_left=False,
    )
    set_compact_icon(
        panel.project_folder_btn,
        QCoreApplication.translate("ToolsPanel", "Папка проекта"),
        glyph="folder-external",
    )
    panel.project_layout.addWidget(panel.project_folder_btn)

    from .compact import install
    install(panel)
    _compose_compact_action_rows(panel)


def _compose_compact_action_rows(panel: ToolsPanel) -> None:
    """Keep related actions together without changing widget ownership."""
    def pack(layout, widgets):
        index = min(layout.indexOf(widget) for widget in widgets)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for widget in widgets:
            layout.removeWidget(widget)
            row.addWidget(widget)
        row.addStretch(1)
        layout.insertLayout(index, row)
        return row

    # Advanced controls remain inside their existing visibility containers.
    panel.annotation_actions_row = pack(
        panel.actions_layout,
        (panel.update_bg_button.parentWidget(), panel.voice_annotate_btn),
    )
    panel.view_actions_row = pack(
        panel.view_layout,
        (panel.magnifier_btn, panel.zoom_fit_btn, panel.fullscreen_btn),
    )
    panel.project_file_actions_row = pack(
        panel.project_bar_layout,
        (panel.new_project_btn, panel.load_btn, panel.save_btn),
    )
    panel.project_options_row = pack(
        panel.project_layout,
        (panel.settings_btn, panel.project_folder_btn.parentWidget()),
    )


def init_mode_actions(panel: ToolsPanel) -> None:
    panel.edit_action_group = QActionGroup(panel)
    panel.edit_action_group.setExclusive(True)

    for descriptor in TOOL_MODE_CATALOG:
        action = QAction(descriptor.mode, panel)
        action.setData(descriptor.mode)
        if descriptor.mode in EDIT_TOOL_MODES:
            action.setCheckable(True)
            if descriptor.mode != "universal":
                panel.edit_action_group.addAction(action)
            action.setIcon(_tool_mode_icon(descriptor.mode))
        action.triggered.connect(
            lambda checked=False, mode=descriptor.mode: panel.activate_mode(mode)
        )
        panel.mode_actions[descriptor.mode] = action

    panel.shape_action_group = QActionGroup(panel)
    panel.shape_action_group.setExclusive(True)
    for shape, mode in SHAPE_MODE_BY_SHAPE.items():
        action = QAction(load_icon(CANVAS_TOOL_MODE_ICONS[mode]), mode, panel)
        action.setData(shape)
        action.setCheckable(True)
        action.triggered.connect(
            lambda checked=False, selected_shape=shape: (
                panel._select_shape_action(selected_shape)
            )
        )
        panel.shape_action_group.addAction(action)
        panel.shape_actions[shape] = action

    panel.creation_intent_action_group = QActionGroup(panel)
    panel.creation_intent_action_group.setExclusive(True)
    for descriptor in CREATION_INTENT_CATALOG:
        action = QAction(descriptor.intent.value, panel)
        action.setData(descriptor.intent.value)
        action.setCheckable(True)
        action.triggered.connect(
            lambda checked=False, intent=descriptor.intent: (
                panel.select_creation_intent(intent)
            )
        )
        panel.creation_intent_action_group.addAction(action)
        panel.creation_intent_actions[descriptor.intent] = action


def init_markup_controls(panel: ToolsPanel) -> None:
    panel.modes_group.setTitle("")
    panel.modes_header = QWidget(panel.modes_group)
    panel.modes_header.setObjectName("ToolsPanelModesHeader")
    header_layout = QHBoxLayout(panel.modes_header)
    header_layout.setContentsMargins(0, 0, 0, 0)
    header_layout.setSpacing(4)
    panel.modes_heading = QLabel(panel.modes_header)
    panel.modes_heading.setObjectName("ToolsPanelModesHeading")
    heading_font = QFont(panel.modes_group.font())
    heading_font.setBold(True)
    panel.modes_heading.setFont(heading_font)
    header_layout.addWidget(panel.modes_heading)
    header_layout.addStretch(1)
    panel.interaction_settings_button = QToolButton(panel.modes_header)
    panel.interaction_settings_button.setObjectName("canvasInteractionSettings")
    panel.interaction_settings_button.setFixedSize(24, 24)
    panel.interaction_settings_button.setIcon(themed_icon("settings", "muted"))
    panel.interaction_settings_button.setIconSize(QSize(14, 14))
    panel.interaction_settings_button.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonIconOnly
    )
    panel.interaction_settings_button.setAutoRaise(True)
    panel.interaction_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
    panel.interaction_settings_button.setStyleSheet(
        "QToolButton { border: none; padding: 0; color: palette(mid); }"
        "QToolButton:hover { background: palette(alternate-base); border-radius: 3px; }"
    )
    header_layout.addWidget(panel.interaction_settings_button)
    panel.modes_layout.addWidget(panel.modes_header)

    panel.tool_options_menu = panel.universal_tool_menu(panel)
    panel.edit_tools_grid = QGridLayout()
    panel.edit_tools_grid.setContentsMargins(0, 0, 0, 0)
    panel.edit_tools_grid.setSpacing(4)
    panel.edit_tools_grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    # The whole set of edit tools stays beside the universal one, folded or
    # not: a dedicated tool does one thing where overlapping frames compete.
    panel.edit_tool_order = EDIT_TOOL_MODES
    columns = max(1, (panel.BTN_WIDTH_L + 4) // (panel.BTN_WIDTH_S + 4))
    for index, mode in enumerate(panel.edit_tool_order):
        button = panel._create_action_tool_button(panel.mode_actions[mode])
        button.setObjectName(f"ToolsPanelModeButton_{mode}")
        if mode == "relation":
            panel.relation_menu = panel._build_relation_type_menu(button)
            button.setMenu(panel.relation_menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            _place_tool_menu_below_icon(
                button,
                width=panel.BTN_WIDTH_S,
                height=panel.BTN_HEIGHT + 8,
            )
        panel.mode_buttons[mode] = button
        row, column = divmod(index, columns)
        panel.edit_tools_grid.addWidget(button, row, column, Qt.AlignmentFlag.AlignTop)
    panel.modes_layout.addLayout(panel.edit_tools_grid)

    panel.creation_intent_label = QLabel(panel)
    panel.creation_intent_label.setObjectName("ToolsPanelCreationIntentLabel")
    panel.modes_layout.addWidget(panel.creation_intent_label)

    panel.creation_intent_combo = CreationIntentCombo(panel)
    panel.creation_intent_combo.setObjectName("ToolsPanelCreationIntentCombo")
    panel.creation_intent_combo.setFixedWidth(panel.BTN_WIDTH_L)
    panel.creation_intent_combo.setMinimumHeight(panel.BTN_HEIGHT)
    panel.creation_intent_combo.setItemDelegate(
        CreationIntentDelegate(panel.creation_intent_combo)
    )
    panel.creation_intent_combo.setCursor(Qt.CursorShape.PointingHandCursor)
    panel.creation_intent_combo.setSizePolicy(
        QSizePolicy.Policy.Fixed,
        QSizePolicy.Policy.Fixed,
    )
    for descriptor in CREATION_INTENT_CATALOG:
        group = group_start(descriptor.intent.value)
        if group:
            index = panel.creation_intent_combo.count()
            panel.creation_intent_combo.addItem("", None)
            panel.creation_intent_combo.setItemData(index, group, GROUP_ROLE)
            set_combo_item_flags(panel.creation_intent_combo, index, Qt.ItemFlag.NoItemFlags)
            font = QFont(panel.creation_intent_combo.font())
            font.setBold(True)
            panel.creation_intent_combo.setItemData(index, font, Qt.ItemDataRole.FontRole)
        panel.creation_intent_combo.addItem("", descriptor.intent.value)
    panel.creation_intent_combo.activated.connect(panel._on_creation_intent_activated)
    panel.modes_layout.addWidget(panel.creation_intent_combo)

    panel.creation_shape_label = QLabel(panel)
    panel.creation_shape_label.setObjectName("ToolsPanelCreationShapeLabel")
    panel.modes_layout.addWidget(panel.creation_shape_label)

    panel.creation_shape_row = panel._create_tool_row()
    for shape in DIRECT_REGION_SHAPES:
        mode = SHAPE_MODE_BY_SHAPE[shape]
        button = panel._create_action_tool_button(panel.shape_actions[shape])
        button.setObjectName(f"ToolsPanelShapeButton_{shape}")
        if shape == SHAPE_PATH:
            panel.lasso_menu = panel._build_lasso_menu(
                button,
                include_options=True,
            )
            button.setMenu(panel.lasso_menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            _place_tool_menu_below_icon(
                button,
                width=panel.BTN_WIDTH_S,
                height=panel.BTN_HEIGHT + 8,
            )
        panel.mode_buttons[mode] = button
        panel.creation_shape_row.addWidget(button)
    panel.modes_layout.addLayout(panel.creation_shape_row)
