"""Palette.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from screen_selector.selector.application.creation_tools import (
    CREATION_INTENT_CATALOG,
)

from .catalog import CANVAS_TOOL_PALETTE_ROWS, EDIT_TOOL_MODES, SHAPE_BY_SHAPE_MODE
from .menus import _place_tool_menu_below_icon
from .palette_settings import CanvasPaletteSettingsSpoiler
from screen_selector.selector.ui.context_menu import add_owned_submenu


class CanvasToolPalette(QMenu):
    """Stable quick presets plus the shared canonical toolbar controls."""

    BUTTON_SIZE = 34
    ICON_SIZE = 18
    WHEEL_STEP = 120
    PIXEL_WHEEL_STEP = 40

    def __init__(self, tools_panel, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CanvasToolPalette")
        self.setToolTipsVisible(True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._tools_panel = tools_panel
        self.buttons: Dict[str, QToolButton] = {}
        # Snapshot the order once: usage updates must never move a target under
        # the pointer while this popup is open.
        self.pinned_presets = tuple(tools_panel.tool_preferences.pinned)
        already_visible = {*self.pinned_presets, tools_panel.current_tool_preset()}
        self.recent_presets = tuple(
            preset
            for preset in tools_panel.tool_preferences.recent
            if preset not in already_visible
        )[:4]
        self.frequent_presets = tuple(
            preset
            for preset in tools_panel.tool_preferences.frequent(limit=64)
            if preset not in already_visible
        )[:6]
        self.preset_actions = []
        self.current_action = self.addAction("")
        self.current_action.setEnabled(False)
        self.previous_action = self.addAction("")
        self.previous_action.setObjectName("CanvasToolPalettePrevious")
        self.previous_action.triggered.connect(tools_panel.activate_previous_tool)
        self.pin_action = self.addAction("")
        self.pin_action.setObjectName("CanvasToolPalettePinCurrent")
        self.pin_action.triggered.connect(self._toggle_current_pin)
        self.pinned_section = self._add_header()
        for slot, preset in enumerate(self.pinned_presets, 1):
            self._add_preset(self, preset, slot=slot)
        self.pinned_section.setVisible(bool(self.pinned_presets))
        self.recent_section = self._add_header()
        for preset in self.recent_presets:
            self._add_preset(self, preset)
        self.recent_section.setVisible(bool(self.recent_presets))
        self.frequent_menu = add_owned_submenu(self, "")
        for preset in self.frequent_presets:
            self._add_preset(self.frequent_menu, preset)
        self.frequent_menu.menuAction().setVisible(bool(self.frequent_presets))
        self.pins_menu = add_owned_submenu(self, "")
        self._pin_commands = []
        self._pin_branches = []
        for preset in self.pinned_presets:
            branch = add_owned_submenu(
                self.pins_menu, tools_panel.tool_preset_label(preset, compact=True)
            )
            self._pin_branches.append((branch, preset))
            for direction in (-1, 1):
                action = branch.addAction("")
                action.triggered.connect(
                    lambda checked=False, p=preset, d=direction: self._move_pin(p, d)
                )
                action.setEnabled(
                    0
                    <= self.pinned_presets.index(preset) + direction
                    < len(self.pinned_presets)
                )
                self._pin_commands.append((action, direction))
            action = branch.addAction("")
            action.triggered.connect(
                lambda checked=False, p=preset: tools_panel.toggle_pinned_tool(p)
            )
            self._pin_commands.append((action, 0))
        self.pins_menu.menuAction().setVisible(bool(self.pinned_presets))
        self.controls_section = self._add_header()

        body = QWidget(self)
        body.setObjectName("CanvasToolPaletteBody")
        body.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        controls_layout = QVBoxLayout(body)
        controls_layout.setContentsMargins(6, 6, 6, 6)
        controls_layout.setSpacing(4)

        intent_row = QHBoxLayout()
        intent_row.setContentsMargins(0, 0, 0, 0)
        intent_row.setSpacing(4)

        self.intent_button = QToolButton(body)
        self.intent_button.setObjectName("CanvasToolPaletteCreationIntent")
        self.intent_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.intent_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.intent_button.setMinimumWidth(
            (self.BUTTON_SIZE * 4) + (intent_row.spacing() * 3)
        )
        self.intent_button.setMinimumHeight(tools_panel.BTN_HEIGHT)
        self.intent_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.intent_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.intent_button.setAttribute(
            Qt.WidgetAttribute.WA_AlwaysShowToolTips,
            True,
        )
        self.intent_menu = QMenu(self.intent_button)
        self.intent_menu.setObjectName("CanvasToolPaletteCreationIntentMenu")
        self.intent_menu.setToolTipsVisible(True)
        for descriptor in CREATION_INTENT_CATALOG:
            self.intent_menu.addAction(
                tools_panel.creation_intent_actions[descriptor.intent]
            )
        self.intent_button.setMenu(self.intent_menu)
        self.intent_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        intent_row.addWidget(self.intent_button)

        controls_layout.addLayout(intent_row)

        self._mode_rows = []
        for modes in CANVAS_TOOL_PALETTE_ROWS:
            row_host = QWidget(body)
            row = QHBoxLayout(row_host)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            for mode in modes:
                button = self._create_mode_button(mode, body)
                self.buttons[mode] = button
                row.addWidget(button)
            row.addStretch(1)
            self._mode_rows.append((row_host, modes))
            controls_layout.addWidget(row_host)

        adapter = tools_panel.canvas_palette_settings_adapter
        self.settings_spoiler = (
            CanvasPaletteSettingsSpoiler(adapter, body) if adapter is not None else None
        )
        if self.settings_spoiler is not None:
            self.settings_spoiler.geometry_changed.connect(
                self._refresh_settings_geometry
            )
            controls_layout.addWidget(self.settings_spoiler)

        widget_action = QWidgetAction(self)
        widget_action.setDefaultWidget(body)
        self.addAction(widget_action)
        self._body = body
        self._widget_action = widget_action

        self.setStyleSheet(
            "QMenu#CanvasToolPalette {"
            "  padding: 0;"
            "  border: 1px solid palette(mid);"
            "  border-radius: 6px;"
            "  background: palette(window);"
            "}"
            "QWidget#CanvasToolPaletteBody { background: palette(window); }"
            "QToolButton {"
            "  border: 1px solid transparent;"
            "  border-radius: 4px;"
            "  background: transparent;"
            "}"
            "QToolButton:hover {"
            "  border-color: palette(mid);"
            "  background: palette(alternate-base);"
            "}"
            "QToolButton:checked {"
            "  border-color: palette(highlight);"
            "  background: palette(alternate-base);"
            "}"
            "QToolButton:disabled { opacity: 0.45; }"
            "QToolButton#CanvasToolPaletteCreationIntent { border: 1px solid palette(mid); }"
            'QToolButton#CanvasToolPaletteCreationIntent[activeIntent="true"] {'
            "  border-color: palette(highlight);"
            "  background: palette(alternate-base);"
            "}"
        )
        self._install_wheel_routing(self._body)
        self._install_wheel_routing(self.intent_button)
        self._install_wheel_routing(self.intent_menu)
        for button in self.buttons.values():
            self._install_wheel_routing(button)
            if button.menu() is not None:
                self._install_wheel_routing(button.menu())
        self._install_wheel_routing(self.frequent_menu)
        self._install_wheel_routing(self.pins_menu)
        for branch, _preset in self._pin_branches:
            self._install_wheel_routing(branch)
        tools_panel.shortcut_service.changed.connect(self._sync_from_panel)
        tools_panel.mode_display_changed.connect(self._sync_from_panel)
        tools_panel.creation_spec_changed.connect(self._sync_from_panel)
        self._sync_from_panel()

    def _add_header(self):
        # QMenu.addSection text is ignored by some platform styles.
        label = QLabel(self)
        label.setContentsMargins(8, 6, 8, 2)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        action = QWidgetAction(self)
        action.setDefaultWidget(label)
        action.changed.connect(lambda: label.setText(action.text()))
        self.addAction(action)
        return action

    def _add_preset(self, menu, preset, *, slot=None):
        action = menu.addAction("")
        action.setObjectName(
            f"CanvasToolPreset_{slot or preset.mode}_{preset.relation_type}"
        )
        action.setEnabled(self._tools_panel.tool_preset_available(preset))
        action.triggered.connect(
            lambda checked=False: self._tools_panel.activate_tool_preset(preset)
        )
        self.preset_actions.append((action, preset, slot))

    def _toggle_current_pin(self):
        preset = self._tools_panel.current_tool_preset()
        if preset is not None:
            self._tools_panel.toggle_pinned_tool(preset)

    def _move_pin(self, preset, direction):
        if self._tools_panel.tool_preferences.move_pin(preset, direction):
            self._tools_panel._save_tool_preferences()

    def keyPressEvent(self, event):
        from .shortcuts import handle_key
        if handle_key(self._tools_panel, event):
            return
        slot = event.key() - Qt.Key.Key_1
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and 0 <= slot < len(
            self.pinned_presets
        ):
            if not event.isAutoRepeat() and self._tools_panel.activate_tool_preset(
                self.pinned_presets[slot]
            ):
                self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        from .shortcuts import handle_key, matching_command
        if (watched is self.intent_menu
                and event.type() == QEvent.Type.MouseButtonPress):
            global_pos = event.globalPosition().toPoint()
            if (not self.intent_menu.geometry().contains(global_pos)
                    and not self.geometry().contains(global_pos)):
                # Qt may close only the nested native QMenu for a press sent
                # outside both popups. Dismiss the owned palette in the same
                # event, before its context-menu lifetime is released.
                event.accept()
                self.intent_menu.close()
                self.close()
                return True
        if self.isVisible():
            if event.type() == QEvent.Type.ShortcutOverride and matching_command(self._tools_panel, event):
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress and handle_key(self._tools_panel, event):
                return True
        if event.type() == QEvent.Type.Wheel and self.isVisible():
            self._cycle_creation_intent(event)
            return True
        return super().eventFilter(watched, event)

    def wheelEvent(self, event):
        if self.isVisible():
            self._cycle_creation_intent(event)
        else:
            super().wheelEvent(event)

    def showEvent(self, event):
        self._wheel_delta = 0
        self._wheel_unit = None
        if self.settings_spoiler is not None:
            self.settings_spoiler.sync()
        super().showEvent(event)
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def hideEvent(self, event):
        self.intent_menu.close()
        super().hideEvent(event)

    def _install_wheel_routing(self, widget: QWidget) -> None:
        widget.installEventFilter(self)

    def _refresh_settings_geometry(self) -> None:
        self._body.setMinimumSize(QSize(0, 0))
        self.settings_spoiler.layout().invalidate()
        self.settings_spoiler.layout().activate()
        self._body.layout().invalidate()
        self._body.layout().activate()
        self._body.setMinimumSize(self._body.minimumSizeHint())
        self._body.adjustSize()
        self._widget_action.setVisible(False)
        self._widget_action.setVisible(True)
        self.updateGeometry()
        self.resize(self.sizeHint())
        screen = self.screen()
        if self.isVisible() and screen is not None:
            bounds = screen.availableGeometry()
            max_x = max(bounds.left(), bounds.right() - self.width() + 1)
            max_y = max(bounds.top(), bounds.bottom() - self.height() + 1)
            self.move(
                min(max(self.x(), bounds.left()), max_x),
                min(max(self.y(), bounds.top()), max_y),
            )

    def _cycle_creation_intent(self, event) -> None:
        delta = event.angleDelta().y()
        if not delta:
            delta = event.pixelDelta().y()
            step = self.PIXEL_WHEEL_STEP
        else:
            step = self.WHEEL_STEP
        if delta:
            # Angle units and trackpad pixels cannot share a remainder.
            if self._wheel_unit != step:
                self._wheel_delta = 0
                self._wheel_unit = step
            self._wheel_delta = getattr(self, "_wheel_delta", 0) + delta
            while abs(self._wheel_delta) >= step:
                direction = -1 if self._wheel_delta > 0 else 1
                self._wheel_delta -= step if self._wheel_delta > 0 else -step
                if not self._activate_adjacent_creation_intent(direction):
                    self._wheel_delta = 0
                    break
        event.accept()

    def _activate_adjacent_creation_intent(self, direction: int) -> bool:
        intents = tuple(descriptor.intent for descriptor in CREATION_INTENT_CATALOG)
        current = self._tools_panel.current_creation_spec().intent
        try:
            index = intents.index(current)
        except ValueError:
            return False
        for candidate_index in range(
            index + direction, len(intents) if direction > 0 else -1, direction
        ):
            action = self._tools_panel.creation_intent_actions[intents[candidate_index]]
            if action.isEnabled():
                return self._tools_panel.select_creation_intent(
                    intents[candidate_index]
                )
        return False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_body"):
            self._sync_from_panel()

    def _create_mode_button(self, mode: str, parent: QWidget) -> QToolButton:
        button = QToolButton(parent)
        button.setObjectName(f"CanvasToolPaletteButton_{mode}")
        button.setProperty("toolMode", mode)
        button.setFixedSize(self.BUTTON_SIZE, self.BUTTON_SIZE)
        if mode in {"relation", "universal"}:
            action = self._tools_panel.mode_actions[mode]
            button.setMenu(
                self._tools_panel.universal_tool_menu(button)
                if mode == "universal"
                else self._tools_panel.relation_type_menu(button)
            )
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            _place_tool_menu_below_icon(
                button,
                width=self.BUTTON_SIZE,
                height=self.BUTTON_SIZE,
            )
        elif mode in EDIT_TOOL_MODES:
            action = self._tools_panel.mode_actions[mode]
        elif mode == "create_lasso":
            action = self._tools_panel.current_lasso_action()
            button.setMenu(self._tools_panel.lasso_variant_menu(button))
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            _place_tool_menu_below_icon(
                button,
                width=self.BUTTON_SIZE,
                height=self.BUTTON_SIZE,
            )
        else:
            action = self._tools_panel.shape_actions[SHAPE_BY_SHAPE_MODE[mode]]
        button.setDefaultAction(action)
        button.setIconSize(QSize(self.ICON_SIZE, self.ICON_SIZE))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setAutoRaise(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        button.clicked.connect(self.close)
        return button

    def _sync_from_panel(self, _payload=None) -> None:
        current = self._tools_panel.current_tool_preset()
        self.current_action.setText(
            self.tr("Текущий: {tool}").format(
                tool=(
                    self._tools_panel.tool_preset_label(current, compact=True)
                    if current
                    else "—"
                )
            )
        )
        self.current_action.setToolTip(
            self._tools_panel.tool_preset_label(current) if current else ""
        )
        from .shortcuts import command_display
        self.previous_action.setText(self.tr("Предыдущий инструмент") + "\t" + command_display(self._tools_panel, "canvas.tool.previous"))
        previous = self._tools_panel.previous_tool_preset()
        self.previous_action.setEnabled(previous is not None)
        self.previous_action.setToolTip(
            self._tools_panel.tool_preset_label(previous) if previous else ""
        )
        pinned = current in self._tools_panel.tool_preferences.pinned
        self.pin_action.setText(
            self.tr("Открепить текущий инструмент")
            if pinned
            else self.tr("Закрепить текущий инструмент")
        )
        self.pin_action.setEnabled(
            current is not None and (pinned or len(self.pinned_presets) < 6)
        )
        self.pinned_section.setText(self.tr("Закреплённые · клавиши 1–6"))
        self.recent_section.setText(self.tr("Недавние"))
        self.frequent_menu.setTitle(self.tr("Часто выбираемые"))
        self.frequent_menu.setToolTip(
            self.tr(
                "Число успешных переключений на этом компьютере. Повторный выбор текущего инструмента не учитывается."
            )
        )
        self.pins_menu.setTitle(self.tr("Порядок закреплённых"))
        for branch, preset in self._pin_branches:
            branch.setTitle(self._tools_panel.tool_preset_label(preset, compact=True))
        for action, direction in self._pin_commands:
            action.setText(
                self.tr("Выше")
                if direction < 0
                else self.tr("Ниже") if direction > 0 else self.tr("Открепить")
            )
        self.controls_section.setText(self.tr("Все инструменты · назначение и форма"))
        for action, preset, slot in self.preset_actions:
            label = self._tools_panel.tool_preset_label(preset, compact=True)
            action.setText(f"{slot}. {label}" if slot else label)
            action.setToolTip(self._tools_panel.tool_preset_label(preset))
            action.setEnabled(self._tools_panel.tool_preset_available(preset))
            action.setVisible(self._tools_panel.tool_preset_available(preset))
        visible_pinned = any(
            self._tools_panel.tool_preset_available(preset)
            for preset in self.pinned_presets
        )
        visible_recent = any(
            self._tools_panel.tool_preset_available(preset)
            for preset in self.recent_presets
        )
        visible_frequent = any(
            self._tools_panel.tool_preset_available(preset)
            for preset in self.frequent_presets
        )
        self.pinned_section.setVisible(visible_pinned)
        self.recent_section.setVisible(visible_recent)
        self.frequent_menu.menuAction().setVisible(visible_frequent)
        self.pins_menu.menuAction().setVisible(visible_pinned)
        for branch, preset in self._pin_branches:
            branch.menuAction().setVisible(
                self._tools_panel.tool_preset_available(preset)
            )
        self.intent_button.setEnabled(
            self._tools_panel.creation_intent_combo.isEnabled()
        )
        # Opening/cancelling a native menu must not toggle the active tool.
        active_intent = self._tools_panel.creation_intent_actions[
            self._tools_panel.current_creation_spec().intent
        ].isChecked()
        if self.intent_button.property("activeIntent") != active_intent:
            self.intent_button.setProperty("activeIntent", active_intent)
            self.intent_button.style().unpolish(self.intent_button)
            self.intent_button.style().polish(self.intent_button)
            self.intent_button.update()
        self.intent_button.setText(
            self.tr("Создать: {intent}").format(
                intent=self._tools_panel.creation_intent_short_text()
            )
        )
        self.intent_button.setToolTip(self._tools_panel.creation_intent_combo.toolTip())
        self.intent_button.setAccessibleName(
            self.tr("Создать: {intent}").format(
                intent=self._tools_panel.creation_intent_text()
            )
        )
        self.intent_button.setAccessibleDescription(
            self._tools_panel.creation_intent_combo.accessibleDescription()
        )
        lasso_button = self.buttons.get("create_lasso")
        if lasso_button is not None:
            lasso_menu = lasso_button.menu()
            lasso_button.setDefaultAction(self._tools_panel.current_lasso_action())
            if lasso_menu is not None:
                lasso_button.setMenu(lasso_menu)
            lasso_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        # Every tool of both rows is always offered: the palette is the same
        # full set as the panel, at the pointer.
        for button in self.buttons.values():
            action = button.defaultAction()
            if action is not None:
                button.setAccessibleName(action.text())
                button.setStatusTip(action.text())
        self._body.ensurePolished()
        self._body.layout().activate()
        self._body.setMinimumSize(self._body.minimumSizeHint())
