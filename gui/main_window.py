"""
Main window of the Screph application
"""

from ui_common import notifications

import os
import sys
import importlib.util
import logging
from screph_process.platform_support import supports_native_input
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QPushButton,
    QLabel,
    QApplication,
    QFileDialog,
    QSystemTrayIcon,
    QMenu,
    QStatusBar,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QSplitter,
    QSizePolicy,
    QFrame,
)
from PySide6.QtCore import Qt, QSize, Signal, QObject, QTranslator, QLocale, QEvent
from PySide6.QtGui import QIcon, QAction, QFont

# Import the GUI components
from ui_common.assets import load_icon
from ui_common.icon_motion import install_list_widget_icon_motion
from application_plugins.window_kinds import mark_window
from ui_common.palette import SECONDARY_TEXT, set_secondary_style_sheet
from gui.main_window_view_model import MainWindowSettingsViewModel
from gui.search import PAGE_ATTRS, PAGE_SECTIONS, SettingsSearchWidget
from gui.theme import GLOBAL_THEME_RULES, apply_settings_page_conventions, settings_page_style_sheet
from optional_features.registry import get_optional_feature_registry
from screen_selector.shared.widgets import install_global_spinbox_scrubbing

# Import the configuration
from i18n.translation_manager import get_translation_manager

# Remove the auth_callback_server import - it is now in ModernAuthManager, open_login_in_browser
from settings_modules.settings_manager import SettingsManager
from settings_modules.history_ui_actions import user_settings_action

# Logging setup
logger = logging.getLogger(__name__)
_ACCOUNT_UNAVAILABLE_LOGGED = False
_DOCS_AVAILABLE = importlib.util.find_spec("gui.docs") is not None
# Navigation column: the slim scroll bar of its style sheet and the gap the
# item delegate leaves between the icon and the page name.
_NAV_SCROLL_BAR_WIDTH = 8
_NAV_ICON_TEXT_GAP = 12
_DATA_PRIVACY_CENTER_ENABLED = str(
    os.environ.get("SCREPH_DATA_PRIVACY_CENTER_ENABLED", "1") or "1"
).strip().lower() not in {"0", "false", "off", "no"}


def _log_account_unavailable_once(reason: str = "") -> None:
    global _ACCOUNT_UNAVAILABLE_LOGGED
    if _ACCOUNT_UNAVAILABLE_LOGGED:
        return
    _ACCOUNT_UNAVAILABLE_LOGGED = True
    text = "Account UI components not available"
    details = str(reason or "").strip()
    if details:
        logger.info("%s: %s", text, details)
    else:
        logger.info(text)


class UnavailableInputSettings(QLabel):
    """Explicit platform limitation; never imports or constructs a driver UI."""

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setText(self.tr(
            "Эмуляция ввода пока доступна только в Windows. Работа с проектами и разметкой доступна на этой платформе."
        ))


class SelectorSettingsWidget(QWidget):
    """Element selection settings widget containing tabs"""

    llm_settings_requested = Signal()
    settings_committed = Signal(dict)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.settings_tabs = []
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tab_widget = QTabWidget()
        layout.addWidget(self.tab_widget)

        from settings_modules.tabs.file_settings_tab import FileSettingsTab
        from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab
        from settings_modules.tabs.ui_settings_tab import UISettingsTab
        from selection_semantics.settings_tab import SemanticSelectionSettingsTab

        # Tab initialization
        self.selection_tab = SelectionSettingsTab(self.settings_manager)
        self.semantic_tab = SemanticSelectionSettingsTab(self.settings_manager)
        self.ui_tab = UISettingsTab(self.settings_manager)  # Enables the magnifier settings
        self.files_tab = FileSettingsTab(self.settings_manager)
        self.settings_tabs = [
            self.selection_tab,
            self.semantic_tab,
            self.ui_tab,
            self.files_tab,
        ]

        # Adding tabs
        self.tab_widget.addTab(self.selection_tab, self.tr("Выделение"))
        self.tab_widget.addTab(self.semantic_tab, self.tr("Семантика"))
        self.tab_widget.addTab(self.ui_tab, self.tr("Интерфейс"))
        self.tab_widget.addTab(self.files_tab, self.tr("Файлы и форматы"))
        self.semantic_tab.llm_settings_requested.connect(
            self.llm_settings_requested.emit
        )
        for tab in self.settings_tabs:
            if hasattr(tab, "settings_changed"):
                tab.settings_changed.connect(self._on_tab_settings_changed)

    @user_settings_action
    def _on_tab_settings_changed(self, settings: dict) -> None:
        if self.settings_manager is None:
            logger.error(
                "selector_settings_widget.settings_manager_missing: cannot persist selector settings"
            )
            return
        path = settings.get("ui", {}).get("auto_save_path")
        if path is not None:
            from screen_selector.autosave_settings import autosave_path_issue

            if autosave_path_issue(path):
                self.ui_tab.validate_settings()
                return
        updater = getattr(self.settings_manager, "update_settings", None)
        if not callable(updater):
            logger.error(
                "selector_settings_widget.settings_update_unavailable: SettingsManager has no update_settings"
            )
            return
        if not updater(settings):
            logger.error("selector_settings_widget.settings_update_failed")
            return
        self.settings_committed.emit(settings)

    def get_config(self) -> dict:
        """Validate pending path input before the main window saves any page."""
        from settings_core.stores import deep_merge

        if not self.ui_tab.validate_settings():
            self.tab_widget.setCurrentWidget(self.ui_tab)
            raise ValueError(self.ui_tab.path_error.text())
        self.ui_tab.commit_pending_save_path()
        settings = {}
        for tab in self.settings_tabs:
            deep_merge(settings, tab.get_settings())
        return settings

    def retranslate_ui(self):
        """Updating translations"""
        self.tab_widget.setTabText(0, self.tr("Выделение"))
        self.tab_widget.setTabText(1, self.tr("Семантика"))
        self.tab_widget.setTabText(2, self.tr("Интерфейс"))
        self.tab_widget.setTabText(3, self.tr("Файлы и форматы"))

        # Updating translations inside the tabs
        if hasattr(self.selection_tab, "retranslate_ui"):
            self.selection_tab.retranslate_ui()
        if hasattr(self.semantic_tab, "retranslate_ui"):
            self.semantic_tab.retranslate_ui()
        if hasattr(self.ui_tab, "retranslate_ui"):
            self.ui_tab.retranslate_ui()
        if hasattr(self.files_tab, "retranslate_ui"):
            self.files_tab.retranslate_ui()


class MainWindow(QMainWindow):
    """Main window of the Screph application"""

    settings_committed = Signal(dict)
    external_agent_connection_requested = Signal()

    def __init__(
        self,
        *,
        active_element_selector_provider=None,
        voice_session_runtime=None,
    ):
        super().__init__()

        self._cleanup_started = False
        # Closing settings while another window remains only hides its pages.
        # The application barrier still checks all tasks on actual final exit.
        self.setProperty("closeKeepsBackgroundTasks", True)
        self.settings_manager = SettingsManager.instance()
        mark_window(self, "settings")
        self.active_element_selector_provider = active_element_selector_provider
        self.voice_session_runtime = voice_session_runtime
        self.tray_app = None
        self._window_settings = MainWindowSettingsViewModel.load(self.settings_manager)
        self.translation_manager = get_translation_manager(self.settings_manager)
        self.optional_features = get_optional_feature_registry()

        account_binding = self.optional_features.account_widget
        if not account_binding.available:
            _log_account_unavailable_once(account_binding.reason)
        self.account_widget = account_binding.cls(
            self,
            settings_manager=self.settings_manager,
        )
        self.auth_manager = getattr(self.account_widget, "auth_manager", None)
        from gui.account_page import AccountPage
        self.account_page = AccountPage(
            self.account_widget, self.settings_manager,
            support_available=account_binding.available, parent=self,
        )
        self.refresh_window_title()
        from ui_common.agents_stop import watch_stop_keys
        watch_stop_keys(self)
        # The name of an agent-started instance arrives with its first MCP call.
        from ai_agent.external.activity import external_agent_activity
        external_agent_activity().changed.connect(self.refresh_window_title)
        # A preferred starting size must not become a hard floor on small or
        # scaled screens. Layouts retain the controls' working minimums.
        self.resize(900, 650)
        self._initial_screen_fit_done = False

        self._page_specs = []
        self._page_widgets = []
        self._page_placeholders = []
        self._page_attr_to_index = {}
        self._connected_page_signals = set()
        self._linked_llm_cv_connected = False

        # UI initialization
        self.setup_ui()
        from gui.feedback.composition import install_account_feedback

        self.feedback_workspace = install_account_feedback(self)

        # Loading the configuration
        self.load_config()

        # Connecting signals
        self.connect_signals()

        logger.info("Main window initialized")

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_screen_fit_done:
            return
        self._initial_screen_fit_done = True
        if self.isMaximized() or self.isFullScreen():
            return
        screen = self.screen()
        if screen is None:
            return
        available = screen.availableGeometry()
        frame_extra = self.frameGeometry().size() - self.size()
        preferred = self.size().boundedTo(available.size() - frame_extra)
        self.resize(preferred.expandedTo(self.minimumSizeHint()))
        frame = self.frameGeometry()
        left = max(available.left(), min(frame.left(), available.right() - frame.width() + 1))
        top = max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1))
        self.move(left, top)

    def refresh_window_title(self):
        """Program, who started this process, when, and its PID."""
        from ai_agent.external.window_titles import process_window_title

        self.setWindowTitle(process_window_title(self.tr("Screph — Настройки и инструменты")))

    def retranslate_ui(self):
        """Updating interface translations"""
        try:
            # Update the window title
            self.refresh_window_title()

            # Update the status line
            if hasattr(self, "status_bar"):
                self.status_bar.showMessage(self.tr("Готово"))
            if hasattr(self, "settings_history_action"):
                self.settings_history_action.setText(self.tr("История изменений настроек…"))
            if hasattr(self, "application_plugins_action"):
                self.application_plugins_action.setText(self.tr("Расширения…"))
            if hasattr(self, "settings_reset_action"):
                self.settings_reset_action.setText(self.tr("Сбросить настройки по умолчанию…"))
            if hasattr(self, "data_privacy_center_action"):
                self.data_privacy_center_action.setText(
                    self.tr("Данные и приватность")
                )
            if hasattr(self, "data_privacy_tools_menu"):
                self.data_privacy_tools_menu.setTitle(
                    self.tr("Инструменты")
                )

            # Update the names of the side navigation items
            if hasattr(self, "_nav_items"):
                nav_labels = self._get_nav_labels()
                for i, (label, _icon) in enumerate(nav_labels):
                    if i < self.nav_list.count():
                        item = self.nav_list.item(i)
                        if item:
                            item.setText(label)
                            item.setToolTip(label)
                self._fit_navigation_width()

            for widget in self._iter_created_page_widgets():
                if hasattr(widget, "retranslate_ui"):
                    widget.retranslate_ui()

            # Nested speech recognition tabs
            if hasattr(self, "voice_recognition_tab") and isinstance(
                self.voice_recognition_tab, QTabWidget
            ):
                self.voice_recognition_tab.setTabText(0, self.tr("Настройки"))
                self.voice_recognition_tab.setTabText(1, self.tr("Тест распознавания"))
                self.voice_recognition_tab.setTabText(2, self.tr("Голосовые запросы"))
                self.voice_command_settings.retranslate_ui()

            logger.info("Main window UI retranslated")

        except Exception as e:
            logger.error(f"Error retranslating main window UI: {e}")

    def changeEvent(self, event):
        """Language change event handler"""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    # ── Navigation: defining the category structure ────────────────────

    def _get_nav_labels(self):
        """Returns a list of (label, icon_filename_or_empty) for navigation.

        Category titles have an empty icon string.
        """
        general_nav_labels = [
            # ── General ──
            (self.tr("ОБЩИЕ"), ""),
            (self.tr("Личный кабинет"), "nav_account.svg"),
            *(
                [(self.tr("Поддержка"), "nav_support.svg")]
                if self.account_page.support_available else []
            ),
            (self.tr("Общие настройки"), "nav_settings.svg"),
            (self.tr("Горячие клавиши"), "nav_hotkeys.svg"),
            (self.tr("Компоненты и среды"), "nav_dependencies.svg"),
            (self.tr("Настройки трея"), "nav_tray.svg"),
        ]
        base_nav_labels = general_nav_labels + [
            # ── AI / Models ──
            (self.tr("МОДЕЛИ И ОБРАБОТКА"), ""),
            (self.tr("Подключения к моделям"), "nav_llm.svg"),
            (self.tr("Настройки компьютерного зрения"), "nav_cv.svg"),
            (self.tr("Настройки обучения"), "nav_training.svg"),
            (self.tr("Модели YOLO"), "nav_yolo.svg"),
            (self.tr("Настройки разметки"), "nav_selector.svg"),
            # ── Automation ──
            (self.tr("АВТОМАТИЗАЦИЯ"), ""),
            (self.tr("Эмуляция ввода"), "nav_input.svg"),
            (self.tr("Код и IDE"), "nav_ide.svg"),
            (self.tr("ROS 2"), "nav_dependencies.svg"),
            (self.tr("Распознавание речи"), "nav_voice.svg"),
            # ── For developers ──
            (self.tr("РАЗРАБОТЧИКУ"), ""),
            (self.tr("Логирование"), "nav_logging.svg"),
            # ── Agent ──
            (self.tr("АГЕНТЫ"), ""),
            (self.tr("Агенты"), "nav_ai_agent.svg"),
            # ── Data ── (after the others: the last page is remembered by its index)
            (self.tr("ДАННЫЕ"), ""),
            (self.tr("Хранилище проектов"), "settings_files.svg"),
        ]
        docs_nav_labels = []
        if _DOCS_AVAILABLE:
            docs_nav_labels = [
                (self.tr("СПРАВКА"), ""),
                (self.tr("Документация"), "nav_docs.svg"),
            ]
        return base_nav_labels + docs_nav_labels


    # ── setup_ui ───────────────────────────────────────────────────────

    def setup_ui(self):
        """Setting up the interface with side navigation"""
        # Create the central widget
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # Main layout
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Splitter: navigation | content ──
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        # ── Left panel — navigation ──
        nav_container = QWidget()
        nav_layout = QVBoxLayout(nav_container)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(0)

        # Settings search field: with the same side margins as the navigation items
        # below it. An empty row is added to the layout before filling.
        self.search_widget = SettingsSearchWidget()
        self.search_widget.navigate_to_target.connect(self._select_search_target)
        search_row = QHBoxLayout()
        nav_layout.addLayout(search_row)
        search_row.setContentsMargins(6, 6, 6, 2)
        search_row.addWidget(self.search_widget, 1)

        # The help demonstration relates to the whole window, not to the search field:
        # the "▶" icon next to the field read as starting the search. It sits in the
        # corner of the menu bar next to the button for choosing objects for support.
        from application_test_lab.context_help import DemoHelpButton
        self.connections_help_button = DemoHelpButton("connections", self.settings_manager, self)
        self.menuBar().setCornerWidget(self.connections_help_button, Qt.Corner.TopRightCorner)

        self.nav_list = QListWidget()
        self._nav_icon_motion = install_list_widget_icon_motion(self.nav_list)
        self.nav_list.setFrameShape(QFrame.Shape.NoFrame)
        self.nav_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.nav_list.setSpacing(0)
        nav_layout.addWidget(self.nav_list)
        nav_container.setMinimumWidth(180)
        nav_container.setObjectName("settings_navigation_panel")
        self.splitter.setObjectName("settings_navigation_splitter")
        # The column border is a thin line, not a second bar next to the navigation
        # scroll bar; on hover the handle is highlighted entirely.
        self.splitter.setHandleWidth(5)
        self.splitter.setStyleSheet(
            "QSplitter#settings_navigation_splitter::handle:horizontal {"
            " background: transparent; border-left: 1px solid palette(mid); }"
            "QSplitter#settings_navigation_splitter::handle:horizontal:hover {"
            " background: palette(highlight); border-left: none; }"
        )

        # ── Right panel — content ──
        self.pages = QStackedWidget()
        self.pages.setObjectName("settings_pages")
        # Common styling of groups and fields of all settings window pages.
        self.pages.setStyleSheet(settings_page_style_sheet())
        self.pages.currentChanged.connect(self._apply_current_page_conventions)

        self.splitter.addWidget(nav_container)
        self.splitter.addWidget(self.pages)
        self.splitter.setStretchFactor(0, 0)  # keep the chosen navigation width
        self.splitter.setStretchFactor(1, 1)  # the content stretches
        self.splitter.setSizes([210, 690])

        main_layout.addWidget(self.splitter)

        self._page_specs = self._build_page_specs()
        self._page_widgets = []
        self._page_placeholders = []
        self._page_attr_to_index = {}
        for page_idx, spec in enumerate(self._page_specs):
            attr = spec["attr"]
            self._page_attr_to_index[attr] = page_idx
            if attr == "account_page":
                widget = self.account_page
                self._page_placeholders.append(None)
            else:
                widget = QWidget()
                widget.setObjectName(f"lazy_page_placeholder_{attr}")
                self._page_placeholders.append(widget)
            self._page_widgets.append(widget)
            self.pages.addWidget(widget)

        # ── Fill the side navigation ──
        self._nav_items = []  # (item, page_index_or_None)
        nav_labels = self._get_nav_labels()
        page_idx = 0

        self.nav_list.setIconSize(QSize(24, 24))

        for label, icon_file in nav_labels:
            item = QListWidgetItem()
            item.setToolTip(label)
            if not icon_file:
                # This is a category title — not clickable
                item.setText(label)
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                header_font = QFont()
                header_font.setPointSize(8)
                header_font.setBold(True)
                item.setFont(header_font)
                item.setSizeHint(QSize(0, self.NAV_HEADER_HEIGHT))
                self._nav_items.append((item, None))
            else:
                # Ordinary navigation item with an icon
                icon = load_icon(icon_file)
                if not icon.isNull():
                    item.setIcon(icon)
                item.setText(label)
                item.setSizeHint(QSize(0, self.NAV_ITEM_HEIGHT))
                if icon_file == "nav_support.svg":
                    item.setData(Qt.ItemDataRole.UserRole, "support")
                    self._nav_items.append((item, self._page_attr_to_index["account_page"]))
                else:
                    self._nav_items.append((item, page_idx))
                    page_idx += 1
            self.nav_list.addItem(item)

        # Connect the navigation selection to page switching
        self.nav_list.currentRowChanged.connect(self._on_nav_row_changed)
        self.nav_list.itemClicked.connect(self._on_nav_item_clicked)
        # ``splitterMoved`` reports only the user's own drag of the handle.
        self._nav_width_chosen = False
        self.splitter.splitterMoved.connect(self._on_nav_width_chosen)
        self._fit_navigation_width()

        # Restore the last selected tab
        self._select_page_index(self._window_settings.last_settings_page)

        # ── Status line ──
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage(self.tr("Готово"))
        self.data_privacy_tools_menu = self.menuBar().addMenu(self.tr("Инструменты"))
        self.application_plugins_action = QAction(self.tr("Расширения…"), self)
        self.application_plugins_action.setObjectName("applicationPluginsAction")
        self.application_plugins_action.triggered.connect(self.open_application_plugins)
        self.data_privacy_tools_menu.addAction(self.application_plugins_action)
        self.settings_history_action = QAction(self.tr("История изменений настроек…"), self)
        self.settings_history_action.triggered.connect(self.open_settings_history)
        self.data_privacy_tools_menu.addAction(self.settings_history_action)
        self.settings_reset_action = QAction(self.tr("Сбросить настройки по умолчанию…"), self)
        self.settings_reset_action.setObjectName("settingsResetAction")
        self.settings_reset_action.triggered.connect(self.open_settings_reset)
        self.data_privacy_tools_menu.addAction(self.settings_reset_action)
        if _DATA_PRIVACY_CENTER_ENABLED:
            self.data_privacy_center_action = QAction(
                self.tr("Данные и приватность"),
                self,
            )
            self.data_privacy_center_action.triggered.connect(
                self.open_data_privacy_center
            )
            self.data_privacy_tools_menu.addAction(
                self.data_privacy_center_action
            )
        try:
            from ai_agent.ui.settings_integration import (
                install_settings_agents_button,
            )

            install_settings_agents_button(self)
        except Exception:
            logger.exception("agent.settings_button_install_failed")

        # ── Side panel styling ──
        self._apply_nav_stylesheet()

    def _build_page_specs(self):
        specs = [
            {"attr": "account_page", "factory": lambda: self.account_page},
            {"attr": "settings_tab", "factory": self._create_settings_tab},
            {
                "attr": "hotkeys_settings_tab",
                "factory": self._create_hotkeys_settings_tab,
            },
            {
                "attr": "runtime_dependencies_tab",
                "factory": self._create_runtime_dependencies_tab,
            },
            {"attr": "tray_app_tab", "factory": self._create_tray_app_tab},
            {"attr": "llm_settings_tab", "factory": self._create_llm_settings_tab},
            {"attr": "cv_settings_tab", "factory": self._create_cv_settings_tab},
            {
                "attr": "training_execution_settings_tab",
                "factory": self._create_training_execution_settings_tab,
            },
            {"attr": "yolo_models_tab", "factory": self._create_yolo_models_tab},
            {
                "attr": "selector_settings_widget",
                "factory": self._create_selector_settings_widget,
            },
            {
                "attr": "input_emulation_tab",
                "factory": self._create_input_emulation_tab,
            },
            {
                "attr": "ide_interaction_tab",
                "factory": self._create_ide_interaction_tab,
            },
            {"attr": "ros_settings_tab", "factory": self._create_ros_settings_tab},
            {
                "attr": "voice_recognition_tab",
                "factory": self._create_voice_recognition_tab,
            },
            {
                "attr": "logging_settings_tab",
                "factory": self._create_logging_settings_tab,
            },
            {
                "attr": "agent_settings_tab",
                "factory": self._create_agent_settings_tab,
            },
            {
                "attr": "project_storage_tab",
                "factory": self._create_project_storage_tab,
            },
        ]
        if _DOCS_AVAILABLE:
            specs.append(
                {
                    "attr": "documentation_tab",
                    "factory": self._create_documentation_tab,
                }
            )
        return specs

    def _create_settings_tab(self):
        from gui.settings_tab import SettingsTab

        return SettingsTab(
            self.settings_manager,
            updates_controller=self.account_page.updates_controller,
            active_element_selector_provider=self.active_element_selector_provider,
        )

    def _create_ros_settings_tab(self):
        from ros_integration.adapters.capture import deliver_frame
        from ros_integration.ui.settings_page import RosSettingsPage

        return RosSettingsPage(
            self.settings_manager, self,
            deliver_frame=lambda frame: deliver_frame(self, frame),
        )

    def _create_hotkeys_settings_tab(self):
        from gui.hotkeys_settings_tab import HotkeysSettingsTab
        from gui.shortcut_catalog import reserved_labels, shortcut_rows
        from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service

        return HotkeysSettingsTab(
            self.settings_manager,
            get_shortcut_service(self.settings_manager),
            shortcut_rows,
            reserved_labels=reserved_labels,
            global_controller=(self.tray_app.shortcut_controller if self.tray_app is not None else None),
        )

    def _create_runtime_dependencies_tab(self):
        from gui.runtime_dependencies_tab import RuntimeDependenciesTab

        return RuntimeDependenciesTab(self.settings_manager)

    def _create_tray_app_tab(self):
        from gui.tray_app_tab import TrayAppTab

        page = TrayAppTab(self.settings_manager)
        if self.tray_app is not None:
            page.set_runtime(self.tray_app)
        return page

    def _create_llm_settings_tab(self):
        from gui.llm_settings_tab import LLMSettingsTab

        return LLMSettingsTab(self.settings_manager)

    def _create_cv_settings_tab(self):
        from gui.cv_settings_tab import CVSettingsTab

        return CVSettingsTab(self.settings_manager)

    def _create_training_execution_settings_tab(self):
        from gui.training_execution_settings_tab import TrainingExecutionSettingsTab

        return TrainingExecutionSettingsTab(self.settings_manager)

    def _create_yolo_models_tab(self):
        from gui.yolo_models_tab import YoloModelsTab

        return YoloModelsTab(self.settings_manager)

    def _create_selector_settings_widget(self):
        return SelectorSettingsWidget(self.settings_manager)

    def _create_input_emulation_tab(self):
        if not supports_native_input():
            return UnavailableInputSettings()
        from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui.input_emulation_tab import (
            InputEmulationSettingsTab,
        )

        return InputEmulationSettingsTab()

    def _create_ide_interaction_tab(self):
        from gui.ide_interaction_tab import IdeInteractionTab

        return IdeInteractionTab(self.settings_manager)

    def _create_voice_recognition_tab(self):
        from voice_control.ui.settings_tab import SettingsTabRecognizer

        voice_settings = (
            getattr(
                self.voice_session_runtime,
                "settings_adapter",
                None,
            )
            or self.settings_manager
        )
        tab = QTabWidget()
        self.voice_recognition_settings = SettingsTabRecognizer(voice_settings)
        self.voice_recognition_test = None
        test_placeholder = QWidget(tab)
        tab.addTab(self.voice_recognition_settings, self.tr("Настройки"))
        tab.addTab(test_placeholder, self.tr("Тест распознавания"))
        from ai_agent.ui.voice_settings import AgentVoiceSettingsTab

        self.voice_command_settings = AgentVoiceSettingsTab(self.settings_manager, tab)
        self.voice_command_settings.settings_changed.connect(self._on_agent_settings_changed)
        # Owner bindings synchronize changed values without reloading UI drafts.
        from gui.agent_settings_bridge import sync_voice_preferences
        self.settings_committed.connect(lambda payload: sync_voice_preferences(self, payload))
        tab.addTab(self.voice_command_settings, self.tr("Голосовые запросы"))
        tab.currentChanged.connect(
            lambda index: self._ensure_voice_recognition_test(
                tab,
                voice_settings,
                index,
            )
        )
        return tab

    def _ensure_voice_recognition_test(
        self,
        tab: QTabWidget,
        voice_settings,
        index: int,
    ):
        if index != 1:
            return None
        existing = getattr(self, "voice_recognition_test", None)
        if existing is not None:
            return existing

        from voice_control.ui.recognition_tab import RecognitionTab

        placeholder = tab.widget(1)
        recognition_test = RecognitionTab(
            voice_settings,
            session_runtime=self.voice_session_runtime,
        )
        # Replacing a tab can synchronously emit currentChanged again.
        self.voice_recognition_test = recognition_test
        tab.removeTab(1)
        if placeholder is not None:
            placeholder.deleteLater()
        tab.insertTab(
            1,
            recognition_test,
            self.tr("Тест распознавания"),
        )
        settings_applied = getattr(
            self.voice_recognition_settings,
            "settings_applied",
            None,
        )
        if settings_applied is not None and hasattr(
            recognition_test,
            "set_recognizer",
        ):
            settings_applied.connect(recognition_test.set_recognizer)
        tab.setCurrentIndex(1)
        return recognition_test

    def _create_logging_settings_tab(self):
        from gui.logging_settings_tab import LoggingSettingsTab

        return LoggingSettingsTab(self.settings_manager)

    def _create_agent_settings_tab(self):
        from ai_agent.settings_tab import AIAgentSettingsTab

        tab = AIAgentSettingsTab(self.settings_manager)
        tab.external_connection_requested.connect(self.external_agent_connection_requested.emit)
        tab.llm_settings_requested.connect(self.open_llm_settings)
        tab.voice_settings_requested.connect(lambda: self.open_related_settings("voice"))
        return tab

    def _create_project_storage_tab(self):
        from gui.project_storage_settings_tab import ProjectStorageSettingsTab

        return ProjectStorageSettingsTab(self.settings_manager)

    def _create_documentation_tab(self):
        from gui.docs.widget import DocumentationTab

        return DocumentationTab(settings_manager=self.settings_manager, open_cv_practice=self._open_cv_practice)

    def _open_cv_practice(self) -> bool:
        provider = self.active_element_selector_provider
        selector = provider() if callable(provider) else None
        if selector is None:
            tray = getattr(self, "tray_app", None)
            if tray is None:
                return False
            selector = tray.show_selector_window()
        if selector is None:
            return False
        panel = getattr(selector, "cv_panel_widget", None)
        if panel is None or not panel.open_cv_practice():
            return False
        selector.show()
        selector.raise_()
        selector.activateWindow()
        return True

    def _page_index_for_attr(self, attr: str) -> int:
        index = self._page_attr_to_index.get(attr)
        if index is None:
            logger.error("Settings page is not registered: %s", attr)
            return -1
        return index

    def _iter_created_page_widgets(self):
        for attr, widget in zip(
            (spec["attr"] for spec in self._page_specs),
            self._page_widgets,
        ):
            if getattr(self, attr, None) is widget:
                yield widget

    def _page_widget_for_attr(self, attr: str, *, create: bool = True):
        index = self._page_index_for_attr(attr)
        if index < 0:
            return None
        if create:
            return self._ensure_page_widget(index)
        widget = self._page_widgets[index]
        return widget if getattr(self, attr, None) is widget else None

    def _ensure_page_widget(self, page_idx: int):
        page_idx = max(0, min(page_idx, len(self._page_specs) - 1))
        spec = self._page_specs[page_idx]
        attr = spec["attr"]
        current = self._page_widgets[page_idx]
        existing = getattr(self, attr, None)
        if existing is current:
            return current

        try:
            widget = spec["factory"]()
        except Exception as exc:
            logger.exception("Failed to create settings page '%s'", attr)
            notifications.critical(
                self,
                self.tr("Ошибка страницы настроек"),
                self.tr("Не удалось открыть страницу настроек '{}':\n{}").format(
                    attr,
                    exc,
                ),
            )
            raise

        setattr(self, attr, widget)
        placeholder = self._page_placeholders[page_idx]
        if placeholder is not None:
            self.pages.removeWidget(placeholder)
            placeholder.deleteLater()
        self.pages.insertWidget(page_idx, widget)
        self._page_widgets[page_idx] = widget
        self._page_placeholders[page_idx] = None
        self._connect_page_signals(attr, widget)
        self._load_page_config(attr, widget)
        self._apply_page_conventions(widget)
        from gui.agent_setting_bindings import register_page
        register_page(self, attr, widget)
        logger.info("Settings page lazily initialized: %s", attr)
        return widget

    def _load_page_config(self, attr: str, widget) -> None:
        if attr in {
            "settings_tab",
            "hotkeys_settings_tab",
            "runtime_dependencies_tab",
            "input_emulation_tab",
            "ide_interaction_tab",
            "tray_app_tab",
            "ros_settings_tab",
            "yolo_models_tab",
            "logging_settings_tab",
            "agent_settings_tab",
            "training_execution_settings_tab",
        } and hasattr(widget, "load_config"):
            widget.load_config({})

    def _connect_existing_page_signals(self) -> None:
        for spec in self._page_specs:
            widget = self._page_widget_for_attr(spec["attr"], create=False)
            if widget is not None:
                self._connect_page_signals(spec["attr"], widget)

    def _connect_page_signals(self, attr: str, widget) -> None:
        if attr in self._connected_page_signals:
            self._connect_llm_cv_signals()
            return
        if attr == "voice_recognition_tab":
            voice_settings = getattr(self, "voice_recognition_settings", None)
            voice_test = getattr(self, "voice_recognition_test", None)
            if hasattr(voice_settings, "settings_applied") and hasattr(
                voice_test, "set_recognizer"
            ):
                voice_settings.settings_applied.connect(voice_test.set_recognizer)
            if hasattr(voice_settings, "runtime_dependencies_requested"):
                voice_settings.runtime_dependencies_requested.connect(
                    self.open_runtime_dependencies_settings
                )
        elif attr == "cv_settings_tab" and hasattr(
            self.cv_settings_tab,
            "runtime_dependencies_requested",
        ):
            self.cv_settings_tab.runtime_dependencies_requested.connect(
                self.open_runtime_dependencies_settings
            )
            self.cv_settings_tab.storage_settings_requested.connect(
                self.open_project_storage_settings
            )
        elif attr == "yolo_models_tab" and hasattr(
            self.yolo_models_tab,
            "runtime_dependencies_requested",
        ):
            self.yolo_models_tab.runtime_dependencies_requested.connect(
                self.open_runtime_dependencies_settings
            )
        elif attr == "ide_interaction_tab":
            widget.llm_settings_requested.connect(self.open_llm_settings)
        elif attr == "selector_settings_widget" and hasattr(
            widget, "llm_settings_requested"
        ):
            widget.llm_settings_requested.connect(self.open_llm_settings)
            widget.settings_committed.connect(self._on_selector_settings_committed)
        elif attr == "agent_settings_tab" and hasattr(widget, "settings_changed"):
            widget.settings_changed.connect(self._on_agent_settings_changed)

        self._connected_page_signals.add(attr)
        self._connect_llm_cv_signals()

    def _on_selector_settings_committed(self, settings: dict) -> None:
        """Publish selector settings and update a currently open magnifier."""
        self.settings_committed.emit(settings)
        canvas_settings = settings.get("selector", {}).get("canvas", {})
        if "cursor_hints_enabled" in canvas_settings:
            from screen_selector.selector.ui.canvas.cursor_hints import (
                apply_cursor_hints_to_open_windows, read_cursor_hints_enabled,
            )
            apply_cursor_hints_to_open_windows(read_cursor_hints_enabled(self.settings_manager))

        if "style" in settings.get("selection", {}):
            from settings_modules.applicators.selector import SelectorSettingsApplicator

            SelectorSettingsApplicator(
                self.settings_manager
            ).apply_canvas_style_to_open_windows()

        magnifier_settings = settings.get("magnifier")
        if magnifier_settings is None:
            return

        provider = self.active_element_selector_provider
        if provider is None:
            return

        try:
            selector_window = provider()
            if selector_window is not None:
                selector_window.apply_magnifier_settings(magnifier_settings)
        except Exception:
            logger.exception(
                "selector_settings_widget.magnifier_live_apply_failed"
            )

    def notify_agent_settings_committed(self, values: dict) -> dict:
        from gui.agent_settings_bridge import notify_committed
        return notify_committed(self, values)

    def prepare_agent_settings_commit(self, values: dict) -> dict:
        from gui.agent_setting_bindings import prepare_commit
        if "shortcuts.bindings" in values:
            from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
            from settings_modules.agent_settings import AgentSettingError
            _, issues = get_shortcut_service(self.settings_manager).validate(values["shortcuts.bindings"])
            if issues:
                raise AgentSettingError("shortcut_bindings_invalid")
        return prepare_commit(self, values)

    def resolve_agent_setting_target(self, key: str, result):
        from gui.agent_settings_bridge import receipt_target
        return receipt_target(self, key, result)

    def _connect_llm_cv_signals(self) -> None:
        if self._linked_llm_cv_connected:
            return
        llm_tab = getattr(self, "llm_settings_tab", None)
        cv_tab = getattr(self, "cv_settings_tab", None)
        if llm_tab is None or cv_tab is None:
            return
        if hasattr(llm_tab, "settings_changed") and hasattr(
            cv_tab, "refresh_from_external_settings"
        ):
            llm_tab.settings_changed.connect(cv_tab.refresh_from_external_settings)
        if hasattr(cv_tab, "settings_changed") and hasattr(
            llm_tab, "refresh_from_external_config"
        ):
            cv_tab.settings_changed.connect(llm_tab.refresh_from_external_config)
        self._linked_llm_cv_connected = True

    # The navigation column: wide enough for the page names, within these limits.
    NAV_WIDTH_RANGE = (210, 320)
    # Item padding and margin of the navigation style sheet, both sides.
    NAV_ITEM_CHROME = 2 * (14 + 6)
    # Row heights: with 36/32 px the list of all pages did not fit even a
    # 900 px high window and showed a scroll bar beside the splitter handle.
    NAV_ITEM_HEIGHT = 32
    NAV_HEADER_HEIGHT = 26

    def _apply_current_page_conventions(self, _index: int = -1) -> None:
        page = self.pages.currentWidget()
        if page is not None:
            self._apply_page_conventions(page)

    # Marks a tab widget of a page whose switching already re-applies the
    # page conventions.
    _CONVENTION_TABS_PROPERTY = "screph_settings_conventions_tabs"

    def _apply_page_conventions(self, page) -> None:
        """Shared form look and control widths of a settings page.

        Inner tabs may build their page when it is first shown (the CV
        subpages, the speech recognition test), after the page itself got the
        conventions, so switching such a tab applies them again.
        """
        apply_settings_page_conventions(page)
        for tabs in page.findChildren(QTabWidget):
            if not tabs.property(self._CONVENTION_TABS_PROPERTY):
                tabs.setProperty(self._CONVENTION_TABS_PROPERTY, True)
                tabs.currentChanged.connect(self._apply_current_page_conventions)

    def _on_nav_width_chosen(self, *_position) -> None:
        self._nav_width_chosen = True

    def _fit_navigation_width(self) -> None:
        """Show page names in full until the user sets the width themself.

        A fixed 210 px cut the longer names ("Model connecti…"); the names
        differ between languages, so the width follows the current texts.
        """
        if getattr(self, "_nav_width_chosen", False) or not hasattr(self, "_nav_items"):
            return
        metrics = self.nav_list.fontMetrics()
        widest = max(
            (metrics.horizontalAdvance(item.text())
             for item, page_idx in self._nav_items if page_idx is not None),
            default=0,
        )
        # The gap between icon and text and the slim scroll bar of the
        # navigation style sheet; the former 30 px reserve plus Fusion's wide
        # scroll bar left about 35 px empty after the longest name.
        needed = (
            widest + self.nav_list.iconSize().width() + self.NAV_ITEM_CHROME
            + _NAV_ICON_TEXT_GAP + _NAV_SCROLL_BAR_WIDTH
        )
        low, high = self.NAV_WIDTH_RANGE
        width = max(low, min(high, needed))
        sizes = self.splitter.sizes()
        total = sum(sizes) if sum(sizes) > 0 else 900
        if not sizes or sizes[0] != width:
            self.splitter.setSizes([width, max(1, total - width)])

    def _apply_nav_stylesheet(self):
        """Styling of the side navigation."""
        set_secondary_style_sheet(
            self.nav_list,
            """
            QListWidget {
                background: transparent;
                border: none;
                outline: none;
                padding-top: 6px;
            }
            QListWidget::item {
                padding: 6px 14px;
                border-radius: 6px;
                margin: 1px 6px;
                color: palette(text);
            }
            QListWidget::item:selected {
                background-color: palette(highlight);
                color: palette(highlighted-text);
            }
            QListWidget::item:hover:!selected {
                background-color: palette(midlight);
            }
            QListWidget::item:disabled {
                background: transparent;
                padding: 8px 14px 0px 14px;
                color: %s;
            }
            QScrollBar:vertical {
                width: %dpx;
                margin: 2px 0px 2px 0px;
                background: transparent;
                border: none;
            }
            QScrollBar::handle:vertical {
                min-height: 24px;
                border-radius: 4px;
                background: palette(mid);
            }
            QScrollBar::handle:vertical:hover {
                background: palette(highlight);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
                border: none;
                background: none;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
            }
            """ % (SECONDARY_TEXT, _NAV_SCROLL_BAR_WIDTH),
        )

    def _on_nav_row_changed(self, row: int):
        """Handling a switch of the navigation item."""
        if row < 0 or row >= len(self._nav_items):
            return
        item, page_idx = self._nav_items[row]
        if page_idx is None:
            # A category title was clicked — select the next selectable
            for next_row in range(row + 1, len(self._nav_items)):
                _, next_page = self._nav_items[next_row]
                if next_page is not None:
                    self.nav_list.setCurrentRow(next_row)
                    return
            return
        self._ensure_page_widget(page_idx)
        self.pages.setCurrentIndex(page_idx)
        if page_idx == self._page_attr_to_index["account_page"]:
            self._open_account_nav_section(item)
        # Save the last open tab
        try:
            self._window_settings = self._window_settings.with_last_settings_page(
                page_idx
            )
            self._window_settings.persist_last_settings_page(self.settings_manager)
        except Exception:
            pass

    def _on_nav_item_clicked(self, item: QListWidgetItem) -> None:
        # Clicking the selected row must still restore its account section.
        if self.nav_list.row(item) == self.nav_list.currentRow():
            page_idx = self._nav_items[self.nav_list.currentRow()][1]
            if page_idx == self._page_attr_to_index["account_page"]:
                self._open_account_nav_section(item)

    def _open_account_nav_section(self, item: QListWidgetItem) -> None:
        section = "support" if item.data(Qt.ItemDataRole.UserRole) == "support" else "profile"
        self.account_page.open_section(section)

    def _select_page_index(self, page_idx: int):
        """Select the page by widget index."""
        page_idx = max(0, min(page_idx, len(self._page_widgets) - 1))
        for row, (_item, pi) in enumerate(self._nav_items):
            if pi == page_idx:
                self.nav_list.setCurrentRow(row)
                self._ensure_page_widget(page_idx)
                self.pages.setCurrentIndex(page_idx)
                return
        # Fallback: select the first selectable
        for row, (_item, pi) in enumerate(self._nav_items):
            if pi is not None:
                self.nav_list.setCurrentRow(row)
                self._ensure_page_widget(pi)
                self.pages.setCurrentIndex(pi)
                return

    def _select_search_target(self, entry) -> None:
        from gui.search.navigation import resolve_target, reveal_target
        from gui.search.target_data import PAGE_TARGETS

        self._select_search_page(entry.page_index)
        attr = PAGE_ATTRS.get(entry.page_index)
        root = self._page_widget_for_attr(attr, create=False) if attr else None
        if root is None:
            self.search_widget.show_target_unavailable()
            return
        if (entry.source_text, entry.page_index) in PAGE_TARGETS:
            reveal_target(root)
            return
        target = resolve_target(root, entry)
        if target is None:
            self.search_widget.show_target_unavailable()
        else:
            reveal_target(target)

    def _select_search_page(self, page_id: int) -> None:
        """Resolve the search index's stable page ID to the current stack slot."""
        attr = PAGE_ATTRS.get(page_id)
        if attr is None:
            logger.error("Search result has no registered page: %s", page_id)
            return
        page_idx = self._page_index_for_attr(attr)
        if page_idx >= 0:
            self._select_page_index(page_idx)
            if attr == "account_page":
                self.account_page.open_section(PAGE_SECTIONS.get(page_id, "profile"))
            elif attr == "agent_settings_tab":
                widget = self._page_widget_for_attr(attr, create=False)
                if hasattr(widget, "open_section"):
                    widget.open_section(PAGE_SECTIONS.get(page_id, "settings"))

    def open_runtime_dependencies_settings(self, component_id: str = "") -> None:
        page_idx = self._page_index_for_attr("runtime_dependencies_tab")
        if page_idx < 0:
            return
        self._select_page_index(page_idx)
        runtime_dependencies_tab = self._page_widget_for_attr(
            "runtime_dependencies_tab"
        )
        refresh_on_open = getattr(
            runtime_dependencies_tab,
            "refresh_on_open",
            None,
        )
        if callable(refresh_on_open):
            refresh_on_open()
        focus_component = getattr(
            runtime_dependencies_tab,
            "focus_component",
            None,
        )
        if callable(focus_component) and component_id:
            focus_component(component_id)

    def open_general_settings(self) -> None:
        """Open the single public point for choosing the program mode."""
        page_idx = self._page_index_for_attr("settings_tab")
        if page_idx < 0:
            logger.error("General settings page is not registered")
            return
        self._select_page_index(page_idx)
        settings_tab = self._page_widget_for_attr("settings_tab")
        focus_modes = getattr(settings_tab, "focus_program_mode_section", None)
        if callable(focus_modes):
            focus_modes()

    def attach_tray_runtime(self, tray) -> None:
        """Attach runtime projections without constructing hidden settings pages."""
        self.tray_app = tray
        page = self._page_widget_for_attr("tray_app_tab", create=False)
        if page is not None:
            page.set_runtime(tray)
        hotkeys = self._page_widget_for_attr("hotkeys_settings_tab", create=False)
        if hotkeys is not None:
            hotkeys.set_global_controller(tray.shortcut_controller if tray is not None else None)

    def open_tray_settings(self) -> None:
        page_idx = self._page_index_for_attr("tray_app_tab")
        if page_idx >= 0:
            self._select_page_index(page_idx)

    def open_hotkeys_settings(self, global_only=False) -> None:
        page_idx = self._page_index_for_attr("hotkeys_settings_tab")
        if page_idx >= 0:
            self._select_page_index(page_idx)
            if global_only:
                self._page_widget_for_attr("hotkeys_settings_tab").select_global_scope()

    def open_project_storage_settings(self) -> None:
        page_idx = self._page_index_for_attr("project_storage_tab")
        if page_idx >= 0:
            self._select_page_index(page_idx)

    def open_related_settings(self, section: str) -> None:
        """Navigate finite owner routes; navigation never starts an operation."""
        if section == "hotkeys":
            self.open_hotkeys_settings(global_only=True)
        elif section in {"mode", "general"}:
            self.open_general_settings()
        elif section == "components":
            self.open_runtime_dependencies_settings()
        elif section in {"files", "annotation"}:
            page_idx = self._page_index_for_attr("selector_settings_widget")
            if page_idx >= 0:
                self._select_page_index(page_idx)
                page = self._page_widget_for_attr("selector_settings_widget")
                page.tab_widget.setCurrentWidget(
                    page.files_tab if section == "files" else page.selection_tab
                )
        elif section == "capture":
            page_idx = self._page_index_for_attr("cv_settings_tab")
            if page_idx >= 0:
                self._select_page_index(page_idx)
                self._page_widget_for_attr("cv_settings_tab").select_settings_subpage("capture_settings_tab")
        elif section == "voice":
            page_idx = self._page_index_for_attr("voice_recognition_tab")
            if page_idx >= 0:
                self._select_page_index(page_idx)
                self._page_widget_for_attr("voice_recognition_tab").setCurrentIndex(0)
        elif section == "documentation":
            page_idx = self._page_index_for_attr("documentation_tab")
            if page_idx >= 0:
                self._select_page_index(page_idx)
        elif section == "storage":
            self.open_project_storage_settings()
        else:
            raise ValueError(f"Unknown related settings section: {section}")

    def on_selector_window_changed(self, _selector_window=None) -> None:
        """Refresh the already open modes page after Selector starts."""
        settings_tab = self._page_widget_for_attr(
            "settings_tab",
            create=False,
        )
        if settings_tab is None:
            return
        refresh_modes = getattr(
            settings_tab,
            "refresh_program_mode_runtime",
            None,
        )
        if callable(refresh_modes):
            refresh_modes()

    def open_llm_settings(self) -> None:
        page_idx = self._page_index_for_attr("llm_settings_tab")
        if page_idx < 0:
            return
        self._select_page_index(page_idx)
        llm_settings_tab = self._page_widget_for_attr("llm_settings_tab")
        refresh = getattr(llm_settings_tab, "refresh_from_external_config", None)
        if callable(refresh):
            refresh()
        self.status_bar.showMessage(self.tr("Открыты подключения к моделям"))

    def open_ai_agent_settings(self) -> None:
        page_idx = self._page_index_for_attr("agent_settings_tab")
        if page_idx < 0:
            return
        self._select_page_index(page_idx)
        self.status_bar.showMessage(self.tr("Открыты настройки агентов"))

    def open_application_plugins(self) -> None:
        from application_plugins.launcher import open_plugin_manager
        open_plugin_manager(self, settings_manager=self.settings_manager)

    def open_data_privacy_center(self) -> None:
        """Open a separate module without importing it at application startup."""
        try:
            from data_privacy_center.launcher import (
                open_data_privacy_center,
            )

            open_data_privacy_center(self)
        except Exception as exc:
            logger.exception("data_privacy_center.open_failed")
            notifications.critical(
                self,
                self.tr("Данные и приватность"),
                self.tr("Не удалось открыть центр: {}").format(
                    type(exc).__name__
                ),
            )

    def open_settings_history(self):
        from gui.settings_history_dialog import SettingsHistoryDialog
        dialog = getattr(self, "_settings_history_dialog", None)
        if dialog is None:
            dialog = SettingsHistoryDialog(self.settings_manager, host=self, parent=self)
            self._settings_history_dialog = dialog
        else:
            dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def open_settings_reset(self):
        from gui.settings_reset_dialog import SettingsResetDialog
        dialog = getattr(self, "_settings_reset_dialog", None)
        if dialog is None:
            dialog = SettingsResetDialog(self.settings_manager, host=self, parent=self)
            self._settings_reset_dialog = dialog
        else:
            dialog.refresh_preview()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    @user_settings_action
    def _on_agent_settings_changed(self, settings: dict) -> None:
        if self.settings_manager is None:
            logger.error(
                "ai_agent_settings.settings_manager_missing: cannot persist settings"
            )
            return
        updater = getattr(self.settings_manager, "update_settings", None)
        if not callable(updater):
            logger.error(
                "ai_agent_settings.settings_update_unavailable: SettingsManager has no update_settings"
            )
            self.status_bar.showMessage(
                self.tr("Не удалось сохранить настройки агента")
            )
            return
        if not updater(settings):
            logger.error("ai_agent_settings.update_failed")
            self.status_bar.showMessage(
                self.tr("Не удалось сохранить настройки агента")
            )
            return
        self.settings_committed.emit(settings)
        self.status_bar.showMessage(self.tr("Настройки агента обновлены"))

    def connect_signals(self):
        """Connecting signals to handlers"""
        self._connect_existing_page_signals()

    def load_config(self):
        """Loading settings"""
        try:
            self.settings_manager.reload_if_changed()
            for spec in self._page_specs:
                widget = self._page_widget_for_attr(spec["attr"], create=False)
                if widget is not None:
                    self._load_page_config(spec["attr"], widget)
            self.status_bar.showMessage(self.tr("Настройки загружены"))
            logger.info("Settings loaded")
        except Exception as e:
            self.status_bar.showMessage(
                self.tr("Ошибка при загрузке настроек: {}").format(str(e))
            )
            logger.error(f"Error while loading settings: {str(e)}", exc_info=True)

    @user_settings_action
    def save_config(self) -> bool:
        """True only after the created pages and settings have been saved to disk."""
        try:
            selector_page = self._page_widget_for_attr(
                "selector_settings_widget", create=False,
            )
            if selector_page is not None:
                selector_page.get_config()
            for attr in (
                "settings_tab",
                "hotkeys_settings_tab",
                "runtime_dependencies_tab",
                "input_emulation_tab",
                "ide_interaction_tab",
                "tray_app_tab",
                "yolo_models_tab",
                "logging_settings_tab",
                "training_execution_settings_tab",
                "project_storage_tab",
            ):
                widget = self._page_widget_for_attr(attr, create=False)
                if widget is not None and hasattr(widget, "get_config"):
                    widget.get_config()

            agent_settings_tab = self._page_widget_for_attr(
                "agent_settings_tab",
                create=False,
            )
            if agent_settings_tab is not None:
                self._on_agent_settings_changed(
                    agent_settings_tab.get_config()
                )

            # Save the model connections (through their own mechanism)
            llm_settings_tab = self._page_widget_for_attr(
                "llm_settings_tab",
                create=False,
            )
            if llm_settings_tab is not None and hasattr(
                llm_settings_tab, "save_settings"
            ):
                llm_settings_tab.save_settings()
            if not self.settings_manager.save_settings():
                self.status_bar.showMessage(
                    self.tr("Не удалось запланировать сохранение настроек")
                )
                logger.error("Failed to schedule saving of settings")
                return False
            flushed = self.settings_manager.flush_pending_save()
            if not flushed or self.settings_manager.is_dirty():
                self.status_bar.showMessage(
                    self.tr("Не удалось сохранить настройки")
                )
                logger.error("Saving of settings is not confirmed after flush_pending_save")
                return False
            self.status_bar.showMessage(self.tr("Настройки сохранены"))
            logger.info("Settings saved")
            return True
        except Exception as e:
            self.status_bar.showMessage(
                self.tr("Ошибка при сохранении настроек: {}").format(str(e))
            )
            logger.error(f"Error while saving settings: {str(e)}", exc_info=True)
            return False

    def _cancel_window_voice_session(self) -> None:
        voice_test = getattr(self, "voice_recognition_test", None)
        cancel_voice = getattr(voice_test, "cancel_voice_session", None)
        if callable(cancel_voice):
            cancel_voice()

    def _cancel_agent_skills_jobs(self) -> None:
        widget = self._page_widget_for_attr("agent_settings_tab", create=False)
        cleanup = getattr(widget, "cleanup", None)
        if callable(cleanup):
            cleanup()

    def cleanup(self) -> None:
        """One-time finalization of the window; called by the owner on exit."""
        if self._cleanup_started:
            return
        # Set before callbacks: cleanup may re-enter through Qt.
        self._cleanup_started = True
        center = getattr(self, "_data_privacy_center_window", None)
        from ros_integration.ui.launcher import shutdown as shutdown_ros
        steps = (
            ("ros", lambda: shutdown_ros(self)),
            ("voice", self._cancel_window_voice_session),
            ("skills", self._cancel_agent_skills_jobs),
            ("storage", getattr(self._page_widget_for_attr("project_storage_tab", create=False), "cleanup", None)),
            ("feedback", self.feedback_workspace.cleanup),
            ("account", self.account_page.cleanup),
            ("privacy", getattr(center, "close", None)),
            ("settings", self.settings_manager.flush_pending_save),
        )
        for name, callback in steps:
            if callable(callback):
                try:
                    callback()
                except Exception:
                    logger.exception("MainWindow final cleanup failed: %s", name)
        # MainWindow receives LanguageChange from Qt and updates from the tray.
        # Nobody owns the subscriptions of the common TranslationManager here.

    def closeEvent(self, event):
        """Hide the main window, keeping Selector and the shared application runtime."""
        history_dialog = getattr(self, "_settings_history_dialog", None)
        if history_dialog is not None:
            history_dialog.close()
        reset_dialog = getattr(self, "_settings_reset_dialog", None)
        if reset_dialog is not None:
            reset_dialog.close()
        if self._cleanup_started:
            event.accept()
            return

        # Accept hides the QWidget but does not delete it without WA_DeleteOnClose.
        # Ignore here would also reject QEvent.Quit before the aboutToQuit signal.
        event.accept()

        # Finish only the current voice session, not its runtime/widget.
        try:
            self._cancel_window_voice_session()
        except Exception:
            logger.exception("Failed to cancel voice session while hiding MainWindow")
        try:
            self.settings_manager.flush_pending_save()
        except Exception:
            logger.exception("Failed to flush settings while hiding MainWindow")
        self.hide()
        logger.info("Main window hidden; resources retained for tray reopen")


def run_main_window():
    """Launching the main window of the application"""
    from ui_common.qt_application import create_application

    app = create_application(sys.argv)
    # The scrub gesture is a program-level interaction, so install it at the
    # application entry point rather than in every window/widget constructor.
    install_global_spinbox_scrubbing(app)
    app.setStyleSheet(GLOBAL_THEME_RULES)
    window = MainWindow()
    app.aboutToQuit.connect(window.cleanup)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run_main_window()
