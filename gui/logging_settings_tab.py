from ui_common.compact_icons import set_compact_icon
import importlib
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread

from PySide6.QtCore import QTimer, QUrl, Qt, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui.base_tab import BaseTab
from gui.crash_diagnostics import sync_gui_crash_diagnostics
from settings_modules.history_ui_actions import user_settings_action
from gui.settings_injection import require_settings_manager
from gui.support_request import prepare_support_request, support_available
from optional_features.codegen import is_codegen_mode_available
from ui_common.scroll_area import install_scroll_area_content_guard
from settings_modules.logging_settings_service import (
    LoggingSettingsPayload,
    LoggingSettingsService,
)
from utils.app_paths import get_runtime_file
from utils.crash_reporting import (
    build_diagnostics_bundle_for_report,
    export_diagnostics_bundle,
    get_diagnostics_manifest,
    get_diagnostics_manifest_for_report,
    get_crash_report_manager,
    get_crash_reports_dir,
    get_detailed_crash_diagnostics,
    get_latest_crash_report_dir,
    get_latest_saved_crash_report,
    remember_prompted_saved_crash_report,
)
from utils.diagnostics_upload import (
    DiagnosticsUploadResult,
    get_uploaded_report,
    known_upload_result,
    latest_uploaded_report,
    upload_diagnostics_bundle,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _DiagnosticsOutcome:
    result: DiagnosticsUploadResult | None = None
    saved_report: object = None
    error: str = ""
    preparation_failed: bool = False


def _upload_diagnostics(queue, cancelled, token: str, note: str) -> None:
    """Run approved I/O without retaining any Qt object or settings manager.

    Cancellation suppresses a pending upload and delivery to a deleted owner.
    An in-flight request may finish within the uploader's existing timeout;
    this daemon cannot block application shutdown or report success to closed UI.
    """
    if cancelled.is_set():
        return
    try:
        saved_report = get_latest_saved_crash_report()
        report_dir = saved_report.report_dir if saved_report is not None else None
        result = known_upload_result(report_dir) if report_dir is not None else None
        bundle_path = None
        if report_dir is not None and result is None:
            bundle_path = build_diagnostics_bundle_for_report(report_dir)
        if cancelled.is_set():
            return
        if result is not None:
            outcome = _DiagnosticsOutcome(result=result, saved_report=saved_report)
        elif report_dir is None:
            outcome = _DiagnosticsOutcome(result=upload_diagnostics_bundle(
                token, note=note, source="logging_settings_tab",
            ))
        elif bundle_path is None:
            outcome = _DiagnosticsOutcome(preparation_failed=True)
        else:
            outcome = _DiagnosticsOutcome(saved_report=saved_report, result=upload_diagnostics_bundle(
                token, bundle_path=bundle_path, report_dir=report_dir, note=note,
                source="logging_settings_tab_saved_crash",
            ))
    except Exception as exc:
        outcome = _DiagnosticsOutcome(error=str(exc) or type(exc).__name__)
    if not cancelled.is_set():
        queue.put(outcome)


class LoggingSettingsTab(BaseTab):
    _FLAG_GROUPS = (
        (
            "application",
            (
                "CORE_LOGGING",
                "GUI_LOGGING",
                "SETTINGS_MODULES_LOGGING",
                "UTILS_LOGGING",
            ),
        ),
        (
            "screen_selector",
            (
                "SCREEN_SELECTOR_LOGGING",
                "CANVAS_LOGGING",
                "SEQUENCE_LOGGING",
                "TIMELINE_LOGGING",
                "VISION_LOGGING",
            ),
        ),
        ("ai", ("LLM_LOGGING", "VOICE_CONTROL_LOGGING")),
        ("development", ("IDE_INTERACTION_LOGGING", "CODEGEN_LOGGING")),
        (
            "automation",
            (
                "INPUT_DEVICES_LOGGING",
                "AUTOMATION_MANAGER_LOGGING",
                "AUTOMATION_RUNTIME_LOGGING",
                "AUTOMATION_MANAGER_FILE_LOGGING",
            ),
        ),
    )
    _LEVEL_NAMES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="LoggingSettingsTab",
        )
        self._codegen_enabled = is_codegen_mode_available()
        self._syncing = False
        self._log_to_file_default = getattr(sys, "frozen", False)
        self.logging_settings = LoggingSettingsService(
            self.settings_manager,
            codegen_enabled=self._codegen_enabled,
            log_to_file_default=self._log_to_file_default,
        )
        self._flag_labels: dict[str, QLabel] = {}
        self._diagnostics_running = False
        self._diagnostics_cancelled = Event()
        self._diagnostics_results = Queue()
        self._diagnostics_note = ""
        self._diagnostics_thread = None
        self._diagnostics_timer = QTimer(self)
        self._diagnostics_timer.setInterval(50)
        self._diagnostics_timer.timeout.connect(self._collect_diagnostics_upload)
        self.destroyed.connect(self._diagnostics_cancelled.set)
        QApplication.instance().aboutToQuit.connect(self._cancel_diagnostics_upload)
        self._setup_ui()
        self._load_from_runtime()

    def _active_bool_keys(self) -> tuple[str, ...]:
        return self.logging_settings.active_module_flag_keys()

    def _setup_ui(self) -> None:
        self.layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        self.sections_splitter = QSplitter(Qt.Orientation.Vertical, content)
        self.sections_splitter.setObjectName("logging_settings_sections_splitter")
        self.sections_splitter.setChildrenCollapsible(False)
        self.sections_splitter.setHandleWidth(6)

        self.general_group = QGroupBox(self.tr("Основное логирование"))
        general_layout = QVBoxLayout(self.general_group)
        self.general_form = QFormLayout()
        self.general_form.setSpacing(8)
        self.root_level_label = QLabel()
        self.root_level_combo = QComboBox()
        for level_name in self._LEVEL_NAMES:
            self.root_level_combo.addItem(level_name, level_name)
        self.root_level_combo.currentIndexChanged.connect(self._on_control_changed)
        self.general_form.addRow(self.root_level_label, self.root_level_combo)
        self.log_to_file_checkbox = QCheckBox()
        self.log_to_file_checkbox.toggled.connect(self._on_control_changed)
        self.general_form.addRow(QLabel(""), self.log_to_file_checkbox)
        self.console_enabled_checkbox = QCheckBox()
        self.console_enabled_checkbox.setObjectName("logging_console_enabled_checkbox")
        self.console_enabled_checkbox.toggled.connect(self._on_control_changed)
        self.general_form.addRow(QLabel(""), self.console_enabled_checkbox)
        general_layout.addLayout(self.general_form)
        general_buttons = QHBoxLayout()
        self.open_logs_btn = QPushButton()
        self.open_logs_btn.clicked.connect(self._open_logs_folder)
        general_buttons.addWidget(self.open_logs_btn)
        general_buttons.addStretch(1)
        general_layout.addLayout(general_buttons)
        self.sections_splitter.addWidget(self.general_group)

        self.crash_group = QGroupBox(self.tr("Crash Reports"))
        crash_layout = QVBoxLayout(self.crash_group)
        self.crash_form = QFormLayout()
        self.crash_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.crash_form.setSpacing(8)
        self.crash_enabled_checkbox = QCheckBox()
        self.crash_enabled_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.crash_enabled_checkbox)
        self.detailed_crash_checkbox = QCheckBox()
        self.detailed_crash_checkbox.setObjectName("logging_detailed_crash_checkbox")
        self.detailed_crash_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.detailed_crash_checkbox)
        self.crash_auto_send_checkbox = QCheckBox()
        self.crash_auto_send_checkbox.setObjectName("logging_crash_auto_send_checkbox")
        self.crash_auto_send_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.crash_auto_send_checkbox)
        self.native_crash_checkbox = QCheckBox()
        self.native_crash_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.native_crash_checkbox)
        self.all_threads_checkbox = QCheckBox()
        self.all_threads_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.all_threads_checkbox)
        self.session_log_checkbox = QCheckBox()
        self.session_log_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.session_log_checkbox)
        self.startup_prompt_checkbox = QCheckBox()
        self.startup_prompt_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(self.startup_prompt_checkbox)
        self.keep_reports_label = QLabel()
        self.keep_reports_spin = QSpinBox()
        self.keep_reports_spin.setRange(1, 100)
        self.keep_reports_spin.valueChanged.connect(self._on_control_changed)
        self.crash_form.addRow(self.keep_reports_label, self.keep_reports_spin)
        self.report_note_label = QLabel()
        self.report_note_edit = QLineEdit()
        self.report_note_edit.setClearButtonEnabled(True)
        self.crash_form.addRow(self.report_note_label, self.report_note_edit)
        crash_layout.addLayout(self.crash_form)
        crash_buttons = QHBoxLayout()
        self.open_crash_reports_btn = QPushButton()
        self.open_crash_reports_btn.clicked.connect(self._open_crash_reports_folder)
        crash_buttons.addWidget(self.open_crash_reports_btn)
        self.export_diagnostics_btn = QPushButton()
        self.export_diagnostics_btn.clicked.connect(self._export_diagnostics_bundle)
        crash_buttons.addWidget(self.export_diagnostics_btn)
        self.send_diagnostics_btn = QPushButton()
        self.send_diagnostics_btn.clicked.connect(self._send_diagnostics_bundle)
        crash_buttons.addWidget(self.send_diagnostics_btn)
        self.write_to_developer_btn = QPushButton()
        self.write_to_developer_btn.setObjectName("logging_write_to_developer")
        self.write_to_developer_btn.clicked.connect(self._write_to_developer)
        self.write_to_developer_btn.hide()
        crash_buttons.addWidget(self.write_to_developer_btn)
        crash_buttons.addStretch(1)
        crash_layout.addLayout(crash_buttons)
        self.crash_hint_label = QLabel()
        self.crash_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.crash_hint_label.setWordWrap(True)
        crash_layout.addWidget(self.crash_hint_label)
        self.crash_status_label = QLabel()
        self.crash_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.crash_status_label.setWordWrap(True)
        crash_layout.addWidget(self.crash_status_label)
        preview_header = QHBoxLayout()
        self.bundle_preview_label = QLabel()
        self.bundle_preview_label.setTextFormat(Qt.TextFormat.PlainText)
        preview_header.addWidget(self.bundle_preview_label)
        preview_header.addStretch(1)
        self.refresh_bundle_preview_btn = QPushButton()
        self.refresh_bundle_preview_btn.clicked.connect(self._refresh_bundle_preview)
        preview_header.addWidget(self.refresh_bundle_preview_btn)
        crash_layout.addLayout(preview_header)
        self.bundle_preview_text = QPlainTextEdit()
        self.bundle_preview_text.setReadOnly(True)
        self.bundle_preview_text.setMinimumHeight(140)
        crash_layout.addWidget(self.bundle_preview_text)
        self.sections_splitter.addWidget(self.crash_group)

        self.flags_group = QGroupBox(self.tr("Флаги логирования"))
        flags_layout = QVBoxLayout(self.flags_group)
        self.flags_tree = QTreeWidget()
        self.flags_tree.setHeaderHidden(True)
        self.flags_tree.setRootIsDecorated(True)
        self.flags_tree.setIndentation(18)
        flags_layout.addWidget(self.flags_tree)
        self._flag_checks: dict[str, QCheckBox] = {}
        self._flag_group_items: dict[str, QTreeWidgetItem] = {}
        active_keys = set(self._active_bool_keys())
        grouped_keys: set[str] = set()
        for group_name, keys in self._FLAG_GROUPS:
            visible_keys = [key for key in keys if key in active_keys]
            if not visible_keys:
                continue
            group_item = QTreeWidgetItem([self._flag_group_label(group_name)])
            self.flags_tree.addTopLevelItem(group_item)
            group_item.setExpanded(True)
            self._flag_group_items[group_name] = group_item
            for key in visible_keys:
                self._add_flag_tree_item(group_item, key)
                grouped_keys.add(key)
        remaining_keys = sorted(active_keys - grouped_keys)
        if remaining_keys:
            group_item = QTreeWidgetItem([self._flag_group_label("other")])
            self.flags_tree.addTopLevelItem(group_item)
            group_item.setExpanded(True)
            self._flag_group_items["other"] = group_item
            for key in remaining_keys:
                self._add_flag_tree_item(group_item, key)
        self.sections_splitter.addWidget(self.flags_group)

        self.level_group = QGroupBox(self.tr("Уровни"))
        level_form = QFormLayout(self.level_group)
        self.codegen_level_label = QLabel()
        self.codegen_level_combo = QComboBox()
        for level_name in self._LEVEL_NAMES:
            self.codegen_level_combo.addItem(level_name, level_name)
        self.codegen_level_combo.currentIndexChanged.connect(self._on_control_changed)
        level_form.addRow(self.codegen_level_label, self.codegen_level_combo)
        self.sections_splitter.addWidget(self.level_group)
        self.level_group.setVisible(self._codegen_enabled)
        self.sections_splitter.setStretchFactor(0, 1)
        self.sections_splitter.setStretchFactor(1, 4)
        self.sections_splitter.setStretchFactor(2, 3)
        self.sections_splitter.setStretchFactor(3, 1)
        self.sections_splitter.setSizes((140, 420, 300, 100))
        content_layout.addWidget(self.sections_splitter, 1)

        controls_row = QHBoxLayout()
        self.auto_apply_check = QCheckBox(self.tr("Применять автоматически"))
        self.auto_apply_check.setChecked(True)
        self.auto_apply_check.toggled.connect(self._on_auto_apply_toggled)
        controls_row.addWidget(self.auto_apply_check)
        controls_row.addStretch(1)

        self.reload_btn = QPushButton(self.tr("Перечитать из файла"))
        self.reload_btn.clicked.connect(self._load_from_runtime)
        controls_row.addWidget(self.reload_btn)

        self.apply_btn = QPushButton(self.tr("Применить сейчас"))
        self.apply_btn.clicked.connect(self._apply_from_controls)
        controls_row.addWidget(self.apply_btn)
        content_layout.addLayout(controls_row)

        self.status_label = QLabel(self.tr("Готово"))
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        content_layout.addWidget(self.status_label)

        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        self.layout.addWidget(scroll)
        self.retranslate_ui()

    def _bool_label(self, key: str) -> str:
        labels = {
            "CORE_LOGGING": self.tr("Ядро приложения"),
            "GUI_LOGGING": self.tr("GUI"),
            "SCREEN_SELECTOR_LOGGING": self.tr("Общие логи Screen Selector"),
            "CANVAS_LOGGING": self.tr("Canvas"),
            "SEQUENCE_LOGGING": self.tr("Логи последовательностей"),
            "TIMELINE_LOGGING": self.tr("Логи таймлайна"),
            "SETTINGS_MODULES_LOGGING": self.tr("Модули настроек"),
            "LLM_LOGGING": self.tr("LLM"),
            "VOICE_CONTROL_LOGGING": self.tr("Голосовое управление"),
            "VISION_LOGGING": self.tr("Vision"),
            "IDE_INTERACTION_LOGGING": self.tr("IDE interaction"),
            "CODEGEN_LOGGING": self.tr("Screph Code"),
            "INPUT_DEVICES_LOGGING": self.tr("Устройства ввода"),
            "AUTOMATION_MANAGER_LOGGING": self.tr("Automation Manager"),
            "AUTOMATION_RUNTIME_LOGGING": self.tr("Библиотеки автоматизации"),
            "AUTOMATION_MANAGER_FILE_LOGGING": self.tr(
                "Automation Manager: файл логов"
            ),
        }
        return labels.get(key, key)

    def _flag_group_label(self, group_name: str) -> str:
        labels = {
            "application": self.tr("Приложение"),
            "screen_selector": self.tr("Screen Selector / CV"),
            "ai": self.tr("AI и голос"),
            "development": self.tr("Разработка"),
            "automation": self.tr("Автоматизация"),
            "other": self.tr("Прочее"),
        }
        return labels.get(group_name, group_name)

    def _add_flag_tree_item(
        self,
        parent: QTreeWidgetItem,
        key: str,
    ) -> None:
        item = QTreeWidgetItem(parent)
        checkbox = QCheckBox(self._bool_label(key))
        checkbox.setChecked(False)
        checkbox.toggled.connect(self._on_control_changed)
        self.flags_tree.setItemWidget(item, 0, checkbox)
        self._flag_labels[key] = checkbox
        self._flag_checks[key] = checkbox

    def _on_auto_apply_toggled(self, checked: bool) -> None:
        if checked and not self._syncing:
            self._apply_from_controls()

    def _on_control_changed(self, *_args) -> None:
        if self._syncing:
            return
        if self.auto_apply_check.isChecked():
            self._apply_from_controls()

    def _module_file_path(self) -> Path | None:
        mod = importlib.import_module("logging_config")
        file_path = getattr(mod, "__file__", "")
        if not file_path:
            return None
        path = Path(str(file_path)).resolve()
        if not path.exists() or path.suffix.lower() != ".py":
            return None
        return path

    def _root_level_default(self) -> str:
        fallback_name = logging.getLevelName(
            logging.getLogger().level if logging.getLogger().level > 0 else logging.INFO
        )
        if isinstance(fallback_name, str) and fallback_name in self._LEVEL_NAMES:
            return fallback_name
        return "INFO"

    def _load_from_runtime(self) -> None:
        try:
            payload = self.logging_settings.load_effective(
                root_level_default=self._root_level_default()
            )
            self._set_controls(
                payload.module_payload(),
                payload.general_payload(),
                payload.crash_reports,
            )
            self.status_label.setText(
                self.tr("Загружено из settings.json")
            )
            self._refresh_crash_status()
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка загрузки: {}").format(str(e))
            )
            logger.exception("Failed to load logging settings tab payload")

    def _set_controls(
        self,
        module_payload: dict[str, object],
        general_payload: dict[str, object],
        crash_payload: dict[str, object],
    ) -> None:
        self._syncing = True
        try:
            for key, cb in self._flag_checks.items():
                cb.setChecked(bool(module_payload.get(key, False)))

            if self._codegen_enabled:
                codegen_level_name = str(module_payload.get("CODEGEN_LOG_LEVEL", "INFO"))
                idx = self.codegen_level_combo.findData(codegen_level_name)
                if idx < 0:
                    idx = self.codegen_level_combo.findText(codegen_level_name)
                if idx >= 0:
                    self.codegen_level_combo.setCurrentIndex(idx)

            root_level_name = str(general_payload.get("ROOT_LOG_LEVEL", "INFO"))
            idx = self.root_level_combo.findData(root_level_name)
            if idx < 0:
                idx = self.root_level_combo.findText(root_level_name)
            if idx >= 0:
                self.root_level_combo.setCurrentIndex(idx)
            self.log_to_file_checkbox.setChecked(bool(general_payload.get("LOG_TO_FILE", False)))
            self.console_enabled_checkbox.setChecked(bool(general_payload.get("CONSOLE_ENABLED", False)))

            self.crash_enabled_checkbox.setChecked(bool(crash_payload.get("enabled", True)))
            self.detailed_crash_checkbox.setChecked(
                bool(crash_payload.get("detailed_enabled", False))
            )
            self.crash_auto_send_checkbox.setChecked(
                bool(crash_payload.get("auto_send", False))
            )
            self.native_crash_checkbox.setChecked(bool(crash_payload.get("native_enabled", True)))
            self.all_threads_checkbox.setChecked(bool(crash_payload.get("all_threads", True)))
            self.session_log_checkbox.setChecked(bool(crash_payload.get("session_log_enabled", True)))
            self.startup_prompt_checkbox.setChecked(
                bool(crash_payload.get("offer_send_on_startup", True))
            )
            self.keep_reports_spin.setValue(int(crash_payload.get("keep_reports", 10)))
        finally:
            self._syncing = False

    def _collect_module_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {}
        for key, cb in self._flag_checks.items():
            payload[key] = bool(cb.isChecked())
        if self._codegen_enabled:
            payload["CODEGEN_LOG_LEVEL"] = str(
                self.codegen_level_combo.currentData() or "INFO"
            )
        return payload

    def _collect_general_payload(self) -> dict[str, object]:
        return {
            "ROOT_LOG_LEVEL": str(self.root_level_combo.currentData() or "INFO"),
            "LOG_TO_FILE": bool(self.log_to_file_checkbox.isChecked()),
            "CONSOLE_ENABLED": bool(self.console_enabled_checkbox.isChecked()),
        }

    def _collect_crash_payload(self) -> dict[str, object]:
        return {
            "enabled": bool(self.crash_enabled_checkbox.isChecked()),
            "detailed_enabled": bool(self.detailed_crash_checkbox.isChecked()),
            "auto_send": bool(self.crash_auto_send_checkbox.isChecked()),
            "native_enabled": bool(self.native_crash_checkbox.isChecked()),
            "all_threads": bool(self.all_threads_checkbox.isChecked()),
            "session_log_enabled": bool(self.session_log_checkbox.isChecked()),
            "offer_send_on_startup": bool(self.startup_prompt_checkbox.isChecked()),
            "keep_reports": int(self.keep_reports_spin.value()),
        }

    def _build_service_payload(
        self,
        module_payload: dict[str, object],
        general_payload: dict[str, object],
        crash_payload: dict[str, object],
    ) -> LoggingSettingsPayload:
        module_flags = {
            key: bool(module_payload.get(key, False))
            for key in self._active_bool_keys()
        }
        module_levels: dict[str, str] = {}
        if self._codegen_enabled:
            module_levels["codegen"] = str(
                module_payload.get("CODEGEN_LOG_LEVEL", "INFO")
            ).strip().upper()
        return LoggingSettingsPayload(
            root_level=str(general_payload.get("ROOT_LOG_LEVEL", "INFO")),
            log_to_file=bool(general_payload.get("LOG_TO_FILE", False)),
            console_enabled=bool(general_payload.get("CONSOLE_ENABLED", False)),
            module_flags=module_flags,
            module_levels=module_levels,
            crash_reports=dict(crash_payload),
        )

    @user_settings_action
    def _apply_from_controls(self) -> None:
        try:
            module_payload = self._collect_module_payload()
            general_payload = self._collect_general_payload()
            crash_payload = self._collect_crash_payload()
            payload = self._build_service_payload(
                module_payload,
                general_payload,
                crash_payload,
            )
            self.logging_settings.save_payload(payload)
            self.logging_settings.apply_runtime(payload)
            # The detailed level applies at once; the rest at the next start.
            sync_gui_crash_diagnostics(self.settings_manager)
            self._refresh_crash_status()
            self.status_label.setText(
                self.tr(
                    "Применено через runtime и settings.json. Подробная диагностика сбоев применяется сразу, остальные настройки crash-reporting — после перезапуска."
                )
            )
            logger.info("Logging settings applied from tab via runtime/settings")
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка применения: {}").format(str(e))
            )
            logger.exception("Failed to apply logging settings from tab")

    @staticmethod
    def _wrappable_path(path) -> str:
        """A path the status label can wrap at its separators.

        A crash-session path has no spaces: as one word it set the minimum
        width of the wrapped label and scrolled the page sideways in a 900 px
        window. A zero-width space after each separator lets it wrap.
        """
        text = str(path)
        for separator in ("\\", "/", "_"):
            text = text.replace(separator, separator + "\u200b")
        return text

    def _refresh_crash_status(self) -> None:
        manager = get_crash_report_manager()
        active_dir = manager.report_dir if manager is not None else None
        latest_dir = get_latest_crash_report_dir()
        saved_report = get_latest_saved_crash_report()
        lines: list[str] = []
        if active_dir is not None and active_dir.exists():
            lines.append(
                self.tr("Текущая crash-session: {}").format(self._wrappable_path(active_dir))
            )
        elif latest_dir is not None:
            lines.append(
                self.tr("Последний crash-report: {}").format(self._wrappable_path(latest_dir))
            )
        else:
            lines.append(self.tr("Crash-report пока не создан"))
        detailed = get_detailed_crash_diagnostics(self.settings_manager)
        if detailed.source == "environment":
            lines.append(
                self.tr("Подробная диагностика сбоев включена переменной окружения SCREPH_CRASH_DIAGNOSTICS")
                if detailed.active
                else self.tr("Подробная диагностика сбоев выключена переменной окружения SCREPH_CRASH_DIAGNOSTICS")
            )
        elif detailed.source == "debug_run":
            lines.append(
                self.tr("Подробная диагностика сбоев включена запуском с --verbose")
            )
        uploaded = get_uploaded_report(saved_report.report_dir) if saved_report is not None else None
        if uploaded is not None:
            lines.append(
                self.tr("Последний отчёт о сбое уже отправлен: {}").format(uploaded.reference)
            )
        elif saved_report is not None:
            lines.append(
                self.tr("Ожидает отправки сохраненный crash-report: {}").format(
                    self._wrappable_path(saved_report.report_dir)
                )
            )
        self.crash_status_label.setText("\n".join(lines))
        self._refresh_bundle_preview()

    def _format_size(self, size_bytes: int) -> str:
        size = float(max(0, int(size_bytes)))
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024.0 or unit == "GB":
                if unit == "B":
                    return f"{int(size)} {unit}"
                return f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{int(size_bytes)} B"

    def _refresh_bundle_preview(self) -> None:
        if not hasattr(self, "bundle_preview_text"):
            return
        saved_report = get_latest_saved_crash_report()
        if saved_report is not None:
            entries = get_diagnostics_manifest_for_report(saved_report.report_dir)
            source_text = self.tr("Источник: сохраненный crash-report")
        else:
            entries = get_diagnostics_manifest()
            source_text = self.tr("Источник: текущая diagnostics session")
        if not entries:
            self.bundle_preview_text.setPlainText(
                self.tr("Нет файлов для diagnostics bundle")
            )
            return

        total_size = sum(entry.size_bytes for entry in entries)
        lines = [
            source_text,
            self.tr("Файлов: {}").format(len(entries)),
            self.tr("Размер: {}").format(self._format_size(total_size)),
            "",
        ]
        max_visible_entries = 200
        for entry in entries[:max_visible_entries]:
            lines.append(
                f"{entry.archive_path} ({self._format_size(entry.size_bytes)})"
            )
        if len(entries) > max_visible_entries:
            lines.append("")
            lines.append(
                self.tr("... и еще {} файлов").format(
                    len(entries) - max_visible_entries
                )
            )
        self.bundle_preview_text.setPlainText("\n".join(lines))

    def _open_path(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_logs_folder(self) -> None:
        self._open_path(get_runtime_file("logs"))

    def _open_crash_reports_folder(self) -> None:
        self._open_path(get_crash_reports_dir())

    def _export_diagnostics_bundle(self) -> None:
        try:
            target, _ = QFileDialog.getSaveFileName(
                self,
                self.tr("Экспортировать diagnostics bundle"),
                str(get_runtime_file("logs", "diagnostics", "diagnostics_bundle.zip")),
                self.tr("ZIP (*.zip)"),
            )
            if not target:
                return
            saved_report = get_latest_saved_crash_report()
            if saved_report is not None:
                bundle_path = build_diagnostics_bundle_for_report(
                    saved_report.report_dir,
                    destination=target,
                )
            else:
                bundle_path = export_diagnostics_bundle(destination=target)
            if bundle_path is None:
                self.status_label.setText(
                    self.tr("Нет активной crash-session или сохраненного crash-report для экспорта")
                )
                return
            self.status_label.setText(self.tr("Экспортировано: {}").format(str(bundle_path)))
            self._refresh_crash_status()
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка экспорта: {}").format(str(e))
            )
            logger.exception("Failed to export diagnostics bundle")

    def _get_auth_manager(self):
        window = self.window()
        auth_manager = getattr(window, "auth_manager", None)
        if auth_manager is not None:
            return auth_manager
        app = QApplication.instance()
        controller = getattr(app, "_screph_controller", None) if app is not None else None
        main_window = getattr(controller, "main_window", None)
        return getattr(main_window, "auth_manager", None)

    def showEvent(self, event):
        super().showEvent(event)
        # The page learns its window only after it has been placed there.
        self.write_to_developer_btn.setVisible(support_available(self.window()))

    def _write_to_developer(self) -> None:
        """Put the comment and the number of a sent report into a message. Nothing is sent."""
        saved_report = get_latest_saved_crash_report()
        report = (get_uploaded_report(saved_report.report_dir) if saved_report is not None
                  else latest_uploaded_report())
        prepare_support_request(self.window(), text=self.report_note_edit.text(), report=report)

    def _set_diagnostics_busy(self, busy: bool) -> None:
        self._diagnostics_running = busy
        self.send_diagnostics_btn.setEnabled(not busy)
        self.export_diagnostics_btn.setEnabled(not busy)
        self.report_note_edit.setEnabled(not busy)

    def _send_diagnostics_bundle(self) -> None:
        if self._diagnostics_running or self._diagnostics_cancelled.is_set():
            return
        self._set_diagnostics_busy(True)
        try:
            auth_manager = self._get_auth_manager()
            token = str(auth_manager.get_access_token() or "").strip() if auth_manager is not None else ""
            self._diagnostics_note = self.report_note_edit.text().strip()
            self.status_label.setText(self.tr("Подготовка и отправка отчета…"))
            self._diagnostics_thread = Thread(
                target=_upload_diagnostics,
                args=(self._diagnostics_results, self._diagnostics_cancelled,
                      token, self._diagnostics_note),
                name="diagnostics-upload",
                daemon=True,
            )
            self._diagnostics_thread.start()
            self._diagnostics_timer.start()
        except Exception as exc:
            self._set_diagnostics_busy(False)
            self.status_label.setText(
                self.tr("Ошибка отправки отчета: {}").format(str(exc))
            )

    @Slot()
    def _cancel_diagnostics_upload(self) -> None:
        self._diagnostics_cancelled.set()
        self._diagnostics_timer.stop()

    @Slot()
    def _collect_diagnostics_upload(self) -> None:
        if self._diagnostics_cancelled.is_set():
            return
        try:
            outcome = self._diagnostics_results.get_nowait()
        except Empty:
            return
        self._diagnostics_timer.stop()
        try:
            if outcome.error:
                self.status_label.setText(
                    self.tr("Ошибка отправки отчета: {}").format(outcome.error)
                )
                return
            if outcome.preparation_failed:
                self.status_label.setText(
                    self.tr("Не удалось подготовить сохраненный crash-report к отправке.")
                )
                return
            result = outcome.result
            if result.already_uploaded:
                # The comment stays: it has not been sent and may go into a message.
                self.status_label.setText(
                    self.tr("Отчёт {} уже отправлен. Ещё одна отправка не нужна.").format(
                        result.uploaded.reference
                    )
                )
                self._refresh_crash_status()
                return
            if result.ok:
                if result.report_id is not None:
                    self.status_label.setText(
                        self.tr("Отчет отправлен на сервер: D-{}, {}").format(
                            result.report_id, result.message
                        )
                    )
                else:
                    self.status_label.setText(
                        self.tr("Отчет отправлен на сервер: {}").format(result.message)
                    )
                if outcome.saved_report is not None:
                    remember_prompted_saved_crash_report(
                        self.settings_manager, outcome.saved_report,
                    )
                if self.report_note_edit.text().strip() == self._diagnostics_note:
                    self.report_note_edit.clear()
                self._refresh_crash_status()
                return
            self.status_label.setText(
                self.tr("Не удалось отправить отчет: {}").format(result.message)
            )
        except Exception as exc:
            self.status_label.setText(
                self.tr("Ошибка отправки отчета: {}").format(str(exc))
            )
        finally:
            self._set_diagnostics_busy(False)

    def load_config(self, config_data):
        self._load_from_runtime()

    def get_config(self):
        return {
            "module": self._collect_module_payload(),
            "general": self._collect_general_payload(),
            "crash_reports": self._collect_crash_payload(),
        }

    def retranslate_ui(self) -> None:
        if hasattr(self, "general_group"):
            self.general_group.setTitle(self.tr("Основное логирование"))
        if hasattr(self, "crash_group"):
            self.crash_group.setTitle(self.tr("Crash Reports"))
        if hasattr(self, "flags_group"):
            self.flags_group.setTitle(self.tr("Флаги логирования"))
        if hasattr(self, "_flag_group_items"):
            for group_name, item in self._flag_group_items.items():
                item.setText(0, self._flag_group_label(group_name))
        if hasattr(self, "_flag_checks"):
            for key, checkbox in self._flag_checks.items():
                checkbox.setText(self._bool_label(key))
        if hasattr(self, "level_group"):
            self.level_group.setTitle(self.tr("Уровни"))
        if hasattr(self, "root_level_label"):
            self.root_level_label.setText(self.tr("Уровень основного лога"))
        if hasattr(self, "log_to_file_checkbox"):
            self.log_to_file_checkbox.setText(self.tr("Писать основной лог в файл"))
        if hasattr(self, "console_enabled_checkbox"):
            self.console_enabled_checkbox.setText(self.tr("Показывать консоль с выводом"))
            self.console_enabled_checkbox.setToolTip(
                self.tr("В установленном приложении открывает консоль сразу; при запуске из терминала сохраняется поведение терминала.")
            )
        if hasattr(self, "open_logs_btn"):
            set_compact_icon(self.open_logs_btn, self.tr("Открыть папку логов"), glyph='folder-external')
        if hasattr(self, "crash_enabled_checkbox"):
            self.crash_enabled_checkbox.setText(self.tr("Сохранять crash-report для нештатных завершений"))
        if hasattr(self, "detailed_crash_checkbox"):
            self.detailed_crash_checkbox.setText(self.tr("Подробная диагностика сбоев"))
            self.detailed_crash_checkbox.setToolTip(
                self.tr(
                    "Записывать последние щелчки, клавиши и окна, а также периодический снимок состояния программы. "
                    "Помогает найти причину сбоя, но замедляет отклик интерфейса. Применяется сразу."
                )
            )
        if hasattr(self, "crash_auto_send_checkbox"):
            self.crash_auto_send_checkbox.setText(
                self.tr("Отправлять новый отчёт о сбое автоматически при следующем запуске")
            )
        if hasattr(self, "native_crash_checkbox"):
            self.native_crash_checkbox.setText(self.tr("Включить faulthandler для нативных сбоев"))
        if hasattr(self, "all_threads_checkbox"):
            self.all_threads_checkbox.setText(self.tr("Снимать стек всех потоков"))
        if hasattr(self, "session_log_checkbox"):
            self.session_log_checkbox.setText(self.tr("Добавлять лог текущей сессии в crash-report"))
        if hasattr(self, "startup_prompt_checkbox"):
            self.startup_prompt_checkbox.setText(
                self.tr("После сбоя предлагать отправить последний crash-report при следующем запуске")
            )
        if hasattr(self, "keep_reports_label"):
            self.keep_reports_label.setText(self.tr("Хранить последних отчетов"))
        if hasattr(self, "report_note_label"):
            self.report_note_label.setText(self.tr("Комментарий к отчету"))
        if hasattr(self, "report_note_edit"):
            self.report_note_edit.setPlaceholderText(
                self.tr("Например: crash после смены языка")
            )
        if hasattr(self, "open_crash_reports_btn"):
            set_compact_icon(self.open_crash_reports_btn, self.tr("Открыть папку crash-report"), glyph='folder-external')
        if hasattr(self, "export_diagnostics_btn"):
            self.export_diagnostics_btn.setText(self.tr("Экспортировать diagnostics bundle"))
        if hasattr(self, "send_diagnostics_btn"):
            self.send_diagnostics_btn.setText(self.tr("Отправить на сервер"))
        if hasattr(self, "write_to_developer_btn"):
            self.write_to_developer_btn.setText(self.tr("Написать разработчику"))
            self.write_to_developer_btn.setToolTip(
                self.tr("Открыть чат и добавить в сообщение комментарий и номер отправленного отчёта. Отправляете вы.")
            )
        if hasattr(self, "bundle_preview_label"):
            self.bundle_preview_label.setText(self.tr("Состав diagnostics bundle"))
        if hasattr(self, "refresh_bundle_preview_btn"):
            set_compact_icon(self.refresh_bundle_preview_btn, self.tr("Обновить состав"), glyph='refresh')
        if hasattr(self, "crash_hint_label"):
            self.crash_hint_label.setText(
                self.tr(
                    "Crash-reporting централизован через один обработчик исключений. Diagnostics bundle можно экспортировать локально или вручную отправить на сервер. Вход в аккаунт не требуется."
                )
            )
        if self._codegen_enabled and hasattr(self, "codegen_level_label"):
            self.codegen_level_label.setText(
                self.tr("Уровень логов Screph Code")
            )
        if hasattr(self, "auto_apply_check"):
            self.auto_apply_check.setText(self.tr("Применять автоматически"))
        if hasattr(self, "reload_btn"):
            self.reload_btn.setText(self.tr("Перечитать из файла"))
        if hasattr(self, "apply_btn"):
            self.apply_btn.setText(self.tr("Применить сейчас"))
        for key, label in self._flag_labels.items():
            label.setText(self._bool_label(key))
        if self._diagnostics_running:
            self.status_label.setText(self.tr("Подготовка и отправка отчета…"))
        self._refresh_crash_status()
