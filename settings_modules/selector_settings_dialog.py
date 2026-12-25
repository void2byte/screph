"""
Module with the settings dialog window for the element selector.
"""

from ui_common import notifications

import logging
from typing import Any, Dict, Optional

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QPushButton,
    QDialogButtonBox,
    QLabel,
)
from PySide6.QtCore import QEvent, Qt, Signal

from settings_modules.tabs.file_settings_tab import FileSettingsTab
from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab
from settings_modules.tabs.ui_settings_tab import UISettingsTab
from ai_agent.external.access import ACCESS_KEY
from ai_agent.external.activity import external_agent_activity
from ai_agent.settings_tab import AIAgentSettingsTab
from selection_semantics.settings_tab import SemanticSelectionSettingsTab
from settings_core import SettingsValidationError
from settings_core.stores import deep_merge
from settings_core.requirements import require_settings_manager
from settings_modules.selector_settings_draft import SelectorSettingsDraft
from settings_modules.settings_manager import SettingsPatchConflictError
from settings_modules.history_ui_actions import user_settings_action

# Set up the logger
logger = logging.getLogger(__name__)


class SelectorSettingsDialog(QDialog):
    """Settings dialog window for the element selector"""

    settings_changed = Signal(dict)

    def __init__(
        self,
        settings_manager: Optional[Any] = None,
        active_element_selector=None,
        parent=None,
    ):
        """
        Settings dialog initialization

        Args:
            settings_manager: Settings manager
            active_element_selector: Active element selection dialog
            parent: Parent widget
        """
        super().__init__(parent)

        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="SelectorSettingsDialog",
        )
        self._draft = SelectorSettingsDraft(self.settings_manager)
        self._pending_runtime_values: Dict[str, Any] = {}
        self.active_element_selector = active_element_selector
        self.settings_tabs = []

        # Configure the window
        self.setObjectName("selectorSettingsDialog")
        self.setWindowTitle(self.tr("Настройки разметки"))
        self.setMinimumSize(600, 400)
        self.setModal(True)

        # Create the interface
        self._init_ui()

        # Load the settings into all tabs
        self._load_settings()
        self._draft.capture_controls(self.get_settings())

        # Initialize the translations
        self.retranslate_ui()

        logger.debug("Element selector settings dialog initialized")

    def _init_ui(self):
        """Initializing the user interface"""
        # Main layout
        main_layout = QVBoxLayout()
        self.setLayout(main_layout)

        self.draft_note = QLabel(self)
        self.draft_note.setWordWrap(True)
        main_layout.addWidget(self.draft_note)

        # Create the tabbed widget
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        # Create the settings tabs
        self._create_selection_tab()  # Selection settings tab
        self._create_semantic_selection_tab()  # Semantic commands tab
        self._create_ai_agent_tab()  # Agents tab
        self._create_ui_tab()  # Interface settings tab (includes the magnifier)
        self._create_files_tab()  # File settings tab

        # The "OK", "Apply" and "Cancel" buttons
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box = button_box
        button_box.setObjectName("selectorSettingsButtons")
        button_box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("selectorSettingsOkButton")
        button_box.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("selectorSettingsCancelButton")
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)

        # The "Apply" button applies the settings without closing the dialog
        apply_button = button_box.button(QDialogButtonBox.StandardButton.Apply)
        apply_button.setObjectName("selectorSettingsApplyButton")
        apply_button.clicked.connect(self.apply_settings)

        main_layout.addWidget(button_box)

    def _create_selection_tab(self):
        """Creating the selection settings tab"""
        selection_tab = SelectionSettingsTab(self._draft)
        self.tab_widget.addTab(selection_tab, self.tr("Выделение"))
        self.settings_tabs.append(selection_tab)

        # Connect the settings change signal
        selection_tab.settings_changed.connect(self._on_tab_settings_changed)

    def _create_ui_tab(self):
        """Creating the interface settings tab (includes the magnifier settings)"""
        ui_tab = UISettingsTab(self._draft)
        self.tab_widget.addTab(ui_tab, self.tr("Интерфейс"))
        self.settings_tabs.append(ui_tab)

        # Connect the settings change signal
        ui_tab.settings_changed.connect(self._on_tab_settings_changed)

    def _create_semantic_selection_tab(self):
        """Creating the semantic commands tab."""
        semantic_tab = SemanticSelectionSettingsTab(
            self._draft,
            visual_context_preview_provider=(
                self._semantic_visual_context_preview_payload
                if self.active_element_selector is not None
                else None
            ),
        )
        self.tab_widget.addTab(semantic_tab, self.tr("Семантика"))
        self.settings_tabs.append(semantic_tab)

        semantic_tab.settings_changed.connect(self._on_tab_settings_changed)

    def _create_ai_agent_tab(self):
        """Creating the settings tab of the agents."""
        agent_tab = AIAgentSettingsTab(self._draft)
        self.agent_tab = agent_tab
        # Native Codex preferences have a different persistence owner and
        # cannot participate in this atomic user-settings draft.
        agent_tab.skills_tab.browser.toggle_button.hide()
        self.agent_draft_note = QLabel(agent_tab.skills_tab)
        self.agent_draft_note.setObjectName("selectorAgentSkillDraftNote")
        self.agent_draft_note.setWordWrap(True)
        agent_tab.skills_tab.layout.insertWidget(0, self.agent_draft_note)
        self.tab_widget.addTab(agent_tab, self.tr("Агенты"))
        self.settings_tabs.append(agent_tab)

        agent_tab.settings_changed.connect(self._on_tab_settings_changed)

    def _semantic_visual_context_preview_payload(self) -> Dict[str, Any]:
        selector = self.active_element_selector
        if selector is None:
            raise RuntimeError(
                "selection_semantics.visual_context_preview_unavailable: "
                "active selector is missing"
            )
        router = getattr(selector, "semantic_command_router", None)
        if router is None:
            raise RuntimeError(
                "selection_semantics.visual_context_preview_unavailable: "
                "semantic command router is missing"
            )
        payload_provider = getattr(router, "current_visual_context_payload", None)
        if not callable(payload_provider):
            raise RuntimeError(
                "selection_semantics.visual_context_preview_unavailable: "
                "semantic command router cannot provide visual context payload"
            )
        payload = payload_provider(source="settings_visual_context_preview")
        if not isinstance(payload, dict):
            raise RuntimeError(
                "selection_semantics.visual_context_preview_unavailable: "
                "semantic command router returned invalid visual context payload"
            )
        return dict(payload)

    def _create_files_tab(self):
        """Creating the file settings tab"""
        files_tab = FileSettingsTab(self._draft)
        self.tab_widget.addTab(files_tab, self.tr("Файлы и форматы"))
        self.settings_tabs.append(files_tab)

        # Connect the settings change signal
        files_tab.settings_changed.connect(self._on_tab_settings_changed)

    def _load_settings(self):
        """Loading the settings into all tabs"""
        # Settings are loaded automatically in the tab constructors
        logger.debug("Settings loaded into all tabs")

    def _on_tab_settings_changed(self, settings: Dict[str, Any]):
        """Edits stay in controls; nested direct writers use the local draft."""

    def _apply_settings_to_active_dialog(self, settings: Dict[str, Any]):
        """
        Applies the settings to the active element selection dialog

        Args:
            settings: Dictionary with the settings
        """
        if "magnifier" in settings:
            self.active_element_selector.apply_magnifier_settings(
                settings["magnifier"]
            )

        # Apply the selection style to Canvas
        if (
            "selection" in settings
            and hasattr(self.active_element_selector, "canvas_view")
            and self.active_element_selector.canvas_view
        ):
            sel = settings["selection"]
            if isinstance(sel, dict) and "geometry" in sel:
                controller = getattr(
                    self.active_element_selector,
                    "canvas_controller",
                    None,
                )
                refresh = getattr(controller, "update_view", None)
                if callable(refresh):
                    refresh()

            if (
                isinstance(sel, dict)
                and "voice_microphone_prewarm_mode" in sel
            ):
                voice_handler = getattr(
                    self.active_element_selector,
                    "voice_annotation_handler",
                    None,
                )
                apply_microphone_mode = getattr(
                    voice_handler,
                    "apply_microphone_prewarm_mode",
                    None,
                )
                if callable(apply_microphone_mode):
                    apply_microphone_mode(
                        sel["voice_microphone_prewarm_mode"]
                    )

        if "selection_semantics" in settings:
            semantic_settings = settings["selection_semantics"]
            for attr_name in (
                "semantic_command_bridge",
                "semantic_command_router",
            ):
                target = getattr(self.active_element_selector, attr_name, None)
                if target is None:
                    continue
                applier = getattr(target, "apply_settings", None)
                reloader = getattr(target, "reload_settings", None)
                if callable(applier):
                    applier(semantic_settings)
                elif callable(reloader):
                    reloader()
            if not any(
                getattr(self.active_element_selector, attr_name, None) is not None
                for attr_name in (
                    "semantic_command_bridge",
                    "semantic_command_router",
                )
            ):
                logger.debug(
                    "selection_semantics settings changed before semantic bridge/router creation"
                )

        if "ai_agent" in settings:
            from ai_agent.ui.selector_integration import (
                apply_selector_agent_settings,
            )

            apply_selector_agent_settings(
                self.active_element_selector,
                settings,
            )

        logger.debug(
            "Settings applied to the active element selection dialog in real time"
        )


    @user_settings_action
    def apply_settings(self) -> bool:
        """Validate and persist one patch before notifying runtime consumers."""
        for tab in self.settings_tabs:
            validator = getattr(tab, "validate_settings", None)
            if callable(validator) and not validator():
                self.tab_widget.setCurrentWidget(tab)
                return False
        controls = self.get_settings()
        patch, expected = self._draft.changes(controls)
        if not patch:
            return self._apply_pending_runtime_settings()
        try:
            saved = self.settings_manager.apply_settings_patch(patch, expected)
        except SettingsPatchConflictError as exc:
            notifications.warning(
                self, self.tr("Настройки изменились в другом окне"),
                self.tr("Изменения не применены. Закройте и снова откройте настройки, "
                        "чтобы загрузить актуальные значения. Конфликт: {keys}").format(
                    keys=", ".join(exc.keys)),
            )
            return False
        except (SettingsValidationError, KeyError, ValueError) as exc:
            notifications.warning(
                self, self.tr("Проверьте настройки"),
                self.tr("Изменения не применены: {error}").format(error=str(exc)),
            )
            return False
        if not saved:
            notifications.warning(
                self, self.tr("Ошибка сохранения настроек"),
                self.tr("Не удалось сохранить настройки. Изменения не применены. "
                        "Диалог остаётся открытым; повторите попытку."),
            )
            return False
        self._draft.applied(controls, patch)
        self._pending_runtime_values.update(patch)
        return self._apply_pending_runtime_settings()

    def _apply_pending_runtime_settings(self) -> bool:
        if not self._pending_runtime_values:
            return True
        try:
            # Retry from the current saved settings, including any intervening
            # edits; a successful save is never rolled back after runtime failure.
            pending = {key: self.settings_manager.get_setting(key, value)
                       for key, value in self._pending_runtime_values.items()}
            settings = self._draft.nested(pending)
            effective = {key: self.settings_manager.get_setting(key, value)
                         for key, value in settings.items()}
            if "selector.canvas.cursor_hints_enabled" in pending:
                from screen_selector.selector.ui.canvas.cursor_hints import (
                    apply_cursor_hints_to_open_windows,
                    read_cursor_hints_enabled,
                )
                apply_cursor_hints_to_open_windows(read_cursor_hints_enabled(self.settings_manager))
            if any(key.startswith("selection.style.") for key in pending):
                from settings_modules.applicators.selector import SelectorSettingsApplicator

                SelectorSettingsApplicator(
                    self.settings_manager
                ).apply_canvas_style_to_open_windows()
            if ACCESS_KEY in pending:
                external_agent_activity().access_changed.emit()
            if self.active_element_selector:
                self._apply_settings_to_active_dialog(effective)
        except Exception:
            logger.exception("Settings saved, but applying them to Selector did not finish")
            notifications.warning(
                self, self.tr("Ошибка применения настроек"),
                self.tr("Настройки сохранены, но не все применены к открытому Selector. "
                        "Повторите нажатие «Применить»."),
            )
            return False
        self._pending_runtime_values.clear()
        self.settings_changed.emit(settings)
        return True

    def accept(self):
        """Handler for the "OK" button click """
        # Do not accept the dialog until writing the settings has finished successfully.
        if not self.apply_settings():
            return

        # Close the dialog
        super().accept()

    def reject(self):
        """Cancel, Escape and window close discard only unapplied local edits."""
        super().reject()

    def get_settings(self) -> Dict[str, Any]:
        """
        Getting all dialog settings

        Returns:
            Dict[str, Any]: Dictionary with the settings
        """
        all_settings = {}
        for tab in self.settings_tabs:
            tab_settings = tab.get_settings()
            deep_merge(all_settings, tab_settings)
        if hasattr(self, "agent_tab"):
            # The nested rule editor has its own local Apply button; the
            # enclosing Apply also includes the rule currently being edited.
            deep_merge(all_settings, {
                "agent_skills": {"rules": self.agent_tab.skills_tab.rule_values()},
            })
        return all_settings

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "settings_tabs"):
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        """Updates the interface translations"""
        self.setWindowTitle(self.tr("Настройки разметки"))

        self.draft_note.setText(self.tr(
            "Изменения вступают в силу после нажатия «Применить» или «ОК». "
            "«Отмена», Escape и закрытие окна отбрасывают неприменённые изменения."
        ))
        for standard, text in (
            (QDialogButtonBox.StandardButton.Ok, self.tr("ОК")),
            (QDialogButtonBox.StandardButton.Apply, self.tr("Применить")),
            (QDialogButtonBox.StandardButton.Cancel, self.tr("Отмена")),
        ):
            self.button_box.button(standard).setText(text)

        # Update the tab titles
        if hasattr(self, "tab_widget") and self.tab_widget.count() > 0:
            tab_titles = [
                self.tr("Выделение"),
                self.tr("Семантика"),
                self.tr("Агенты"),
                self.tr("Интерфейс"),
                self.tr("Файлы и форматы"),
            ]

            for i, title in enumerate(tab_titles):
                if i < self.tab_widget.count():
                    self.tab_widget.setTabText(i, title)

        # Update the translations in all tabs
        for tab in self.settings_tabs:
            if hasattr(tab, "retranslate_ui"):
                tab.retranslate_ui()
        if hasattr(self, "agent_draft_note"):
            self.agent_draft_note.setText(self.tr(
                "Доступность навыка в Screph задаётся индивидуальным правилом и "
                "применяется вместе с этим диалогом. Источник Codex настраивается "
                "в общих настройках, раздел «Агенты»."
            ))
