"""
Tab of general application settings
"""

import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QGroupBox,
    QComboBox,
    QApplication,
    QScrollArea,
    QCheckBox,
)
from PySide6.QtCore import Qt, Signal, QSignalBlocker
from i18n.translation_manager import get_translation_manager

from gui.base_tab import BaseTab
from gui.settings_injection import require_settings_manager
from gui.settings_view_model import SettingsViewModel, persist_simplified_mode
from settings_modules.history_ui_actions import user_settings_action
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.interaction_policy import is_simplified_mode
from ui_common.information_popover import InformationButton
from settings_modules.tabs.program_mode_tab import ProgramModeSettingsTab

# Logging setup
logger = logging.getLogger(__name__)


class SettingsTab(BaseTab):
    """Tab of general application settings"""

    simplified_mode_changed = Signal(bool)

    def __init__(
        self,
        settings_manager=None,
        *,
        active_element_selector_provider=None,
        updates_controller=None,
        parent=None,
    ):
        super().__init__(parent)

        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="SettingsTab",
        )
        self._view_model = SettingsViewModel.load(self.settings_manager)
        self.active_element_selector_provider = active_element_selector_provider
        self.updates_controller = updates_controller

        # Get the translation manager
        self.translation_manager = get_translation_manager(self.settings_manager)
        self.current_language = self.translation_manager.current_language

        # Connect to the language change signal
        self.translation_manager.language_changed.connect(
            self.on_language_changed_from_manager
        )

        # UI initialization
        self.setup_ui()

    def setup_ui(self):
        """Interface setup"""
        # Use self.layout from BaseTab, set zero margins
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area to prevent the UI from being squeezed
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # ProgramMode is a whole-application concern and has one public home:
        # General Settings. The provider resolves the currently active Selector
        # at click time, because this page can be created before the project UI.
        self.program_mode_tab = ProgramModeSettingsTab(
            self.settings_manager,
            active_element_selector_provider=self._program_mode_owner,
        )

        self.interaction_group = QGroupBox()
        interaction_layout = QVBoxLayout(self.interaction_group)
        self.simplified_mode_checkbox = QCheckBox()
        self.simplified_mode_checkbox.setObjectName("general_simplified_mode")
        self.simplified_mode_checkbox.setChecked(is_simplified_mode(self.settings_manager))
        self.simplified_mode_info = InformationButton(self.interaction_group)
        self.simplified_mode_info.setObjectName("generalSimplifiedModeInfo")
        interaction_row = QHBoxLayout()
        interaction_row.addWidget(self.simplified_mode_checkbox)
        interaction_row.addWidget(self.simplified_mode_info)
        interaction_row.addStretch(1)
        interaction_layout.addLayout(interaction_row)

        # Interface theme group
        self.theme_group = QGroupBox(self.tr("Настройки темы"))
        theme_layout = QHBoxLayout()
        self.theme_label = QLabel(self.tr("Тема интерфейса:"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(
            [self.tr("Системная"), self.tr("Светлая"), self.tr("Темная")]
        )
        self.theme_combo.setCurrentIndex(
            self._theme_index_for_mode(self._view_model.theme)
        )
        theme_layout.addWidget(self.theme_label)
        theme_layout.addWidget(self.theme_combo)
        theme_layout.addStretch()
        self.theme_group.setLayout(theme_layout)

        # Language settings group
        self.language_group = QGroupBox(self.tr("Настройки языка"))
        language_layout = QVBoxLayout()

        # Create the language selection widgets
        language_selection_layout = QHBoxLayout()
        self.language_label = QLabel(self.tr("Язык интерфейса:"))
        self.language_combo = self.translation_manager.create_language_selection_widget(
            self, "combobox"
        )

        language_selection_layout.addWidget(self.language_label)
        language_selection_layout.addWidget(self.language_combo)
        language_selection_layout.addStretch()

        # Add the widgets to the layout
        language_layout.addLayout(language_selection_layout)

        # Set the layout for the group
        self.language_group.setLayout(language_layout)

        # Add the groups to the content layout
        content_layout.addWidget(self.program_mode_tab)
        content_layout.addWidget(self.interaction_group)
        content_layout.addWidget(self.theme_group)
        content_layout.addWidget(self.language_group)
        from gui.demonstration_settings import DemonstrationSettingsGroup
        self.demonstrations_group = DemonstrationSettingsGroup(content, settings_manager=self.settings_manager)
        from application_test_lab.demo_playback import demonstration_playback
        self._demonstration_player = demonstration_playback()
        self._demonstration_player.state_changed.connect(self.demonstrations_group.set_playback_state)
        self.demonstrations_group.set_playback_state(
            self._demonstration_player.busy, self._demonstration_player.message)
        self.demonstrations_group.run_requested.connect(self._run_demonstrations)
        self.demonstrations_group.stop_requested.connect(self._demonstration_player.stop)
        content_layout.addWidget(self.demonstrations_group)
        from gui.account_updates import AccountUpdatesWidget
        self.updates_widget = AccountUpdatesWidget(
            self.settings_manager, content, controller=self.updates_controller,
        )
        # The widget's own margins suit the account tab; here its group must
        # line up with the other groups of the page.
        self.updates_widget.layout().setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.updates_widget)

        # Add a stretching widget to fill the space
        content_layout.addStretch(1)

        # Finish the scroll area
        self.scroll.setWidget(content)
        install_scroll_area_content_guard(self.scroll, content)
        self.layout.addWidget(self.scroll)

        # Connect the signals
        self.connect_signals()

        # Initial translation setup
        self.retranslate_ui()

    def _run_demonstrations(self, scenario_ids):
        self._demonstration_player.start(scenario_ids, self.settings_manager)

    def _program_mode_owner(self):
        """Resolve the sole live Selector-owned mode coordinator."""
        provider = self.active_element_selector_provider
        if not callable(provider):
            return None
        try:
            active_selector = provider()
        except Exception:
            logger.exception("Program mode active Selector provider failed")
            return None
        return active_selector

    def connect_signals(self):
        """Connecting signals"""
        # Language switching is already handled by TranslationManager inside the created combobox
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self.simplified_mode_checkbox.toggled.connect(self._on_simplified_mode_changed)

    @user_settings_action
    def _on_simplified_mode_changed(self, enabled: bool):
        persist_simplified_mode(self.settings_manager, enabled)
        effective = is_simplified_mode(self.settings_manager)
        with QSignalBlocker(self.simplified_mode_checkbox):
            self.simplified_mode_checkbox.setChecked(effective)
        self.simplified_mode_changed.emit(effective)

    def focus_program_mode_section(self) -> None:
        """Show the upper block for choosing the project's target platform."""
        self.program_mode_tab.refresh_runtime_status()
        self.scroll.ensureWidgetVisible(self.program_mode_tab, 0, 0)

    def refresh_program_mode_runtime(self) -> None:
        """Resolve the active Selector again and update mode availability."""
        self.program_mode_tab.refresh_runtime_status()

    @staticmethod
    def _theme_index_for_mode(mode: str) -> int:
        idx_map = {"system": 0, "light": 1, "dark": 2}
        return idx_map.get(str(mode or "").strip().lower(), 0)

    def on_language_changed(self):
        # The handler is no longer needed, TranslationManager drives the language change logic
        pass

    @user_settings_action
    def _on_theme_changed(self, index: int):
        try:
            if index not in (0, 1, 2):
                return
            mode = ("system", "light", "dark")[index]
            self._view_model = self._view_model.with_theme(mode)
            self._view_model.persist(self.settings_manager)
            self._apply_color_scheme(mode)
        except Exception as e:
            logger.error(f"Theme change error: {e}")

    def on_language_changed_from_manager(self, language_code):
        """Handles the language change signal from TranslationManager"""
        try:
            self.current_language = language_code

            # Synchronize the selected item by language code
            self.language_combo.blockSignals(True)
            idx = self.language_combo.findData(language_code)
            if idx >= 0:
                self.language_combo.setCurrentIndex(idx)
            self.language_combo.blockSignals(False)

            # Update the interface translations
            self.retranslate_ui()

            logger.info(f"Interface language of settings_tab updated to {language_code}")

        except Exception as e:
            logger.error(f"Error while handling the language change in settings_tab: {e}")

    def _apply_color_scheme(self, mode: str = None):
        app = QApplication.instance()
        if not app:
            return
        try:
            from gui.theme import (
                apply_global_theme,
                apply_titlebar_scheme_from_settings,
            )
        except Exception:
            apply_global_theme = None
            apply_titlebar_scheme_from_settings = None
        if mode is None:
            mode = self._view_model.theme
        if apply_global_theme:
            try:
                apply_global_theme(app, settings_manager=self.settings_manager)
            except Exception:
                pass
        try:
            if apply_titlebar_scheme_from_settings:
                apply_titlebar_scheme_from_settings(self.settings_manager)
        except Exception:
            pass

    def load_config(self, config_data):
        """Loading settings from the configuration

        Args:
            config_data: Dictionary with settings
        """
        try:
            logger.debug("General settings loaded from the settings")
        except Exception as e:
            logger.error(f"Error while loading general settings: {str(e)}", exc_info=True)

    def get_config(self):
        """Getting the current settings

        Returns:
            dict: Dictionary with settings
        """
        return {}

    def retranslate_ui(self):
        """Updating interface translations"""
        # Update the group titles
        if hasattr(self, "interaction_group"):
            self.interaction_group.setTitle(self.tr("Работа с интерфейсом"))
            self.simplified_mode_checkbox.setText(self.tr("Упрощённый режим"))
            self.simplified_mode_info.set_content(
                self.tr("Упрощённый режим"),
                self.tr(
                    "Ведёт по этапам «Источник → Область → Обработка → Результат» "
                    "и раскрывает нужные элементы управления.\n\n"
                    "Автоматически применяет настроенную обработку и пропускает "
                    "повторные подтверждения обычных действий. Голосовая аннотация "
                    "открывается по ручной команде.\n\n"
                    "Ручная настройка и остановка операций остаются доступны. "
                    "Переключение действует сразу."
                ),
            )
        if hasattr(self, "theme_group"):
            self.theme_group.setTitle(self.tr("Настройки темы"))
        if hasattr(self, "language_group"):
            self.language_group.setTitle(self.tr("Настройки языка"))
        if hasattr(self, "updates_widget"):
            self.updates_widget.retranslate_ui()
        if hasattr(self, "program_mode_tab"):
            self.program_mode_tab.retranslate_ui()
        if hasattr(self, "demonstrations_group"):
            self.demonstrations_group.retranslate_ui()

        # Update the labels
        if hasattr(self, "theme_label"):
            self.theme_label.setText(self.tr("Тема интерфейса:"))
        if hasattr(self, "theme_combo"):
            self.theme_combo.blockSignals(True)
            self.theme_combo.clear()
            self.theme_combo.addItems(
                [self.tr("Системная"), self.tr("Светлая"), self.tr("Темная")]
            )
            self.theme_combo.setCurrentIndex(
                self._theme_index_for_mode(self._view_model.theme)
            )
            self.theme_combo.blockSignals(False)
        if hasattr(self, "language_label"):
            self.language_label.setText(self.tr("Язык интерфейса:"))
        # The language combobox is managed by TranslationManager; do not reinitialize the items
        if hasattr(self, "language_combo"):
            try:
                self.language_combo.blockSignals(True)
                idx = self.language_combo.findData(self.current_language)
                if idx >= 0:
                    self.language_combo.setCurrentIndex(idx)
            finally:
                self.language_combo.blockSignals(False)
