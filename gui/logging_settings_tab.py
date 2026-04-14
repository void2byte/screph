import importlib
import logging
import re
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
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
    QVBoxLayout,
    QWidget,
)

from gui.base_tab import BaseTab
from optional_features.codegen import is_codegen_mode_available
from settings_modules.settings_manager import SettingsManager
from utils.app_paths import get_default_log_file_path, get_runtime_file
from utils.crash_reporting import (
    build_diagnostics_bundle_for_report,
    export_diagnostics_bundle,
    get_diagnostics_manifest,
    get_diagnostics_manifest_for_report,
    get_crash_report_manager,
    get_crash_reports_dir,
    get_latest_crash_report_dir,
    get_latest_saved_crash_report,
    remember_prompted_saved_crash_report,
)
from utils.diagnostics_upload import upload_diagnostics_bundle


logger = logging.getLogger(__name__)


class LoggingSettingsTab(BaseTab):
    _MODULE_FLAG_SETTING_PREFIX = "logging.module_flags."
    _MODULE_LEVEL_SETTING_KEY = "logging.module_levels.codegen"
    _BOOL_KEYS = (
        "CORE_LOGGING",
        "GUI_LOGGING",
        "SCREEN_SELECTOR_LOGGING",
        "SETTINGS_MODULES_LOGGING",
        "LLM_LOGGING",
        "VOICE_CONTROL_LOGGING",
        "VISION_LOGGING",
        "IDE_INTERACTION_LOGGING",
        "CODEGEN_LOGGING",
        "INPUT_DEVICES_LOGGING",
        "AUTOMATION_MANAGER_LOGGING",
        "AUTOMATION_RUNTIME_LOGGING",
        "AUTOMATION_MANAGER_FILE_LOGGING",
    )
    _LEVEL_NAMES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings_manager = SettingsManager.instance()
        self._codegen_enabled = is_codegen_mode_available()
        self._syncing = False
        self._log_to_file_default = getattr(sys, "frozen", False)
        self._flag_labels: dict[str, QLabel] = {}
        self._setup_ui()
        self._load_from_runtime()

    def _active_bool_keys(self) -> tuple[str, ...]:
        if self._codegen_enabled:
            return self._BOOL_KEYS
        return tuple(key for key in self._BOOL_KEYS if key != "CODEGEN_LOGGING")

    def _setup_ui(self) -> None:
        self.layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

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
        general_layout.addLayout(self.general_form)
        general_buttons = QHBoxLayout()
        self.open_logs_btn = QPushButton()
        self.open_logs_btn.clicked.connect(self._open_logs_folder)
        general_buttons.addWidget(self.open_logs_btn)
        general_buttons.addStretch(1)
        general_layout.addLayout(general_buttons)
        content_layout.addWidget(self.general_group)

        self.crash_group = QGroupBox(self.tr("Crash Reports"))
        crash_layout = QVBoxLayout(self.crash_group)
        self.crash_form = QFormLayout()
        self.crash_form.setSpacing(8)
        self.crash_enabled_checkbox = QCheckBox()
        self.crash_enabled_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(QLabel(""), self.crash_enabled_checkbox)
        self.native_crash_checkbox = QCheckBox()
        self.native_crash_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(QLabel(""), self.native_crash_checkbox)
        self.all_threads_checkbox = QCheckBox()
        self.all_threads_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(QLabel(""), self.all_threads_checkbox)
        self.session_log_checkbox = QCheckBox()
        self.session_log_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(QLabel(""), self.session_log_checkbox)
        self.startup_prompt_checkbox = QCheckBox()
        self.startup_prompt_checkbox.toggled.connect(self._on_control_changed)
        self.crash_form.addRow(QLabel(""), self.startup_prompt_checkbox)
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
        crash_buttons.addStretch(1)
        crash_layout.addLayout(crash_buttons)
        self.crash_hint_label = QLabel()
        self.crash_hint_label.setWordWrap(True)
        crash_layout.addWidget(self.crash_hint_label)
        self.crash_status_label = QLabel()
        self.crash_status_label.setWordWrap(True)
        crash_layout.addWidget(self.crash_status_label)
        preview_header = QHBoxLayout()
        self.bundle_preview_label = QLabel()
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
        content_layout.addWidget(self.crash_group)

        self.flags_group = QGroupBox(self.tr("Флаги логирования"))
        self.flags_form = QFormLayout(self.flags_group)
        self.flags_form.setSpacing(8)
        self._flag_checks: dict[str, QCheckBox] = {}
        for key in self._active_bool_keys():
            cb = QCheckBox()
            cb.setChecked(False)
            cb.toggled.connect(self._on_control_changed)
            label = QLabel(self._bool_label(key))
            self._flag_labels[key] = label
            self._flag_checks[key] = cb
            self.flags_form.addRow(label, cb)
        content_layout.addWidget(self.flags_group)

        self.level_group = QGroupBox(self.tr("Уровни"))
        level_form = QFormLayout(self.level_group)
        self.codegen_level_label = QLabel()
        self.codegen_level_combo = QComboBox()
        for level_name in self._LEVEL_NAMES:
            self.codegen_level_combo.addItem(level_name, level_name)
        self.codegen_level_combo.currentIndexChanged.connect(self._on_control_changed)
        level_form.addRow(self.codegen_level_label, self.codegen_level_combo)
        content_layout.addWidget(self.level_group)
        self.level_group.setVisible(self._codegen_enabled)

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
        self.status_label.setWordWrap(True)
        content_layout.addWidget(self.status_label)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        self.layout.addWidget(scroll)
        self.retranslate_ui()

    def _bool_label(self, key: str) -> str:
        labels = {
            "CORE_LOGGING": self.tr("Ядро приложения"),
            "GUI_LOGGING": self.tr("GUI"),
            "SCREEN_SELECTOR_LOGGING": self.tr("Screen Selector"),
            "SETTINGS_MODULES_LOGGING": self.tr("Модули настроек"),
            "LLM_LOGGING": self.tr("LLM"),
            "VOICE_CONTROL_LOGGING": self.tr("Голосовое управление"),
            "VISION_LOGGING": self.tr("Vision"),
            "IDE_INTERACTION_LOGGING": self.tr("IDE interaction"),
            "CODEGEN_LOGGING": self.tr("Screph Code"),
            "INPUT_DEVICES_LOGGING": self.tr("Устройства ввода"),
            "AUTOMATION_MANAGER_LOGGING": self.tr("Automation Manager"),
            "AUTOMATION_RUNTIME_LOGGING": self.tr("Automation Runtime"),
            "AUTOMATION_MANAGER_FILE_LOGGING": self.tr(
                "Automation Manager: файл логов"
            ),
        }
        return labels.get(key, key)

    def _on_auto_apply_toggled(self, checked: bool) -> None:
        if checked and not self._syncing:
            self._apply_from_controls()

    def _on_control_changed(self, *_args) -> None:
        if self._syncing:
            return
        if self.auto_apply_check.isChecked():
            self._apply_from_controls()

    def _get_logging_module(self):
        mod = importlib.import_module("logging_config")
        return importlib.reload(mod)

    def _module_file_path(self) -> Path | None:
        mod = importlib.import_module("logging_config")
        file_path = getattr(mod, "__file__", "")
        if not file_path:
            return None
        path = Path(str(file_path)).resolve()
        if not path.exists() or path.suffix.lower() != ".py":
            return None
        return path

    def _module_payload_from_settings(
        self, base_payload: dict[str, object]
    ) -> dict[str, object]:
        payload = dict(base_payload)
        for key in self._active_bool_keys():
            value = self.settings_manager.get_setting(
                f"{self._MODULE_FLAG_SETTING_PREFIX}{key}",
                None,
            )
            if value is not None:
                payload[key] = bool(value)

        if self._codegen_enabled:
            level_name = str(
                self.settings_manager.get_setting(
                    self._MODULE_LEVEL_SETTING_KEY,
                    payload.get("CODEGEN_LOG_LEVEL", "INFO"),
                    expected_type=str,
                )
                or payload.get("CODEGEN_LOG_LEVEL", "INFO")
            ).strip().upper()
            if level_name in self._LEVEL_NAMES:
                payload["CODEGEN_LOG_LEVEL"] = level_name
        return payload

    def _root_level_from_settings(self) -> str:
        fallback_name = logging.getLevelName(
            logging.getLogger().level if logging.getLogger().level > 0 else logging.INFO
        )
        level_name = str(
            self.settings_manager.get_setting(
                "logging.level", fallback_name, expected_type=str
            )
            or fallback_name
        ).strip().upper()
        if level_name not in self._LEVEL_NAMES:
            level_name = "INFO"
        return level_name

    def _crash_settings_payload(self) -> dict[str, object]:
        keep_reports = self.settings_manager.get_setting(
            "logging.crash_reports.keep_reports", 10, expected_type=int
        )
        try:
            keep_reports = int(keep_reports)
        except Exception:
            keep_reports = 10
        return {
            "enabled": bool(
                self.settings_manager.get_setting(
                    "logging.crash_reports.enabled", True, expected_type=bool
                )
            ),
            "native_enabled": bool(
                self.settings_manager.get_setting(
                    "logging.crash_reports.native_enabled", True, expected_type=bool
                )
            ),
            "all_threads": bool(
                self.settings_manager.get_setting(
                    "logging.crash_reports.all_threads", True, expected_type=bool
                )
            ),
            "session_log_enabled": bool(
                self.settings_manager.get_setting(
                    "logging.crash_reports.session_log_enabled", True, expected_type=bool
                )
            ),
            "offer_send_on_startup": bool(
                self.settings_manager.get_setting(
                    "logging.crash_reports.offer_send_on_startup",
                    True,
                    expected_type=bool,
                )
            ),
            "keep_reports": max(1, min(100, keep_reports)),
        }

    def _load_from_runtime(self) -> None:
        try:
            mod = self._get_logging_module()
            module_payload = self._module_payload_from_settings(
                self._payload_from_module(mod)
            )
            general_payload = {
                "ROOT_LOG_LEVEL": self._root_level_from_settings(),
                "LOG_TO_FILE": bool(
                    self.settings_manager.get_setting(
                        "logging.to_file",
                        self._log_to_file_default,
                        expected_type=bool,
                    )
                ),
            }
            crash_payload = self._crash_settings_payload()
            self._set_controls(module_payload, general_payload, crash_payload)
            source_label = (
                self.tr("logging_config.py и settings.json")
                if self._module_file_path() is not None
                else self.tr("runtime logging_config и settings.json")
            )
            self.status_label.setText(
                self.tr("Загружено из {}").format(source_label)
            )
            self._refresh_crash_status()
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка загрузки: {}").format(str(e))
            )
            logger.exception("Failed to load logging settings tab payload")

    def _payload_from_module(self, mod) -> dict[str, object]:
        out: dict[str, object] = {}
        for key in self._active_bool_keys():
            out[key] = bool(getattr(mod, key, False))
        if self._codegen_enabled:
            raw_level = getattr(mod, "CODEGEN_LOG_LEVEL", logging.INFO)
            level_name = logging.getLevelName(int(raw_level))
            if not isinstance(level_name, str) or level_name not in self._LEVEL_NAMES:
                level_name = "INFO"
            out["CODEGEN_LOG_LEVEL"] = level_name
        return out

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

            self.crash_enabled_checkbox.setChecked(bool(crash_payload.get("enabled", True)))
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
        }

    def _collect_crash_payload(self) -> dict[str, object]:
        return {
            "enabled": bool(self.crash_enabled_checkbox.isChecked()),
            "native_enabled": bool(self.native_crash_checkbox.isChecked()),
            "all_threads": bool(self.all_threads_checkbox.isChecked()),
            "session_log_enabled": bool(self.session_log_checkbox.isChecked()),
            "offer_send_on_startup": bool(self.startup_prompt_checkbox.isChecked()),
            "keep_reports": int(self.keep_reports_spin.value()),
        }

    def _replace_assignment(self, text: str, key: str, value_expr: str) -> str:
        pattern = re.compile(rf"(?m)^({re.escape(key)}\s*=\s*)(.+)$")
        repl = rf"\1{value_expr}"
        updated, n = pattern.subn(repl, text, count=1)
        if n == 0:
            raise ValueError(f"Ключ {key} не найден в logging_config.py")
        return updated

    def _save_logging_module_payload(self, payload: dict[str, object]) -> Path:
        config_path = self._module_file_path()
        if config_path is None:
            raise FileNotFoundError("logging_config.py недоступен как редактируемый файл")
        text = config_path.read_text(encoding="utf-8-sig")
        for key in self._active_bool_keys():
            val = "True" if bool(payload.get(key, False)) else "False"
            text = self._replace_assignment(text, key, val)
        if self._codegen_enabled:
            level_name = str(payload.get("CODEGEN_LOG_LEVEL", "INFO")).strip().upper()
            if level_name not in self._LEVEL_NAMES:
                level_name = "INFO"
            text = self._replace_assignment(
                text, "CODEGEN_LOG_LEVEL", f"logging.{level_name}"
            )
        config_path.write_text(text, encoding="utf-8")
        return config_path

    def _save_settings_payload(
        self,
        module_payload: dict[str, object],
        general_payload: dict[str, object],
        crash_payload: dict[str, object],
    ) -> None:
        for key in self._active_bool_keys():
            self.settings_manager.set_setting(
                f"{self._MODULE_FLAG_SETTING_PREFIX}{key}",
                bool(module_payload.get(key, False)),
            )
        if self._codegen_enabled:
            self.settings_manager.set_setting(
                self._MODULE_LEVEL_SETTING_KEY,
                str(module_payload.get("CODEGEN_LOG_LEVEL", "INFO")).strip().upper(),
            )
        self.settings_manager.set_setting(
            "logging.level", str(general_payload.get("ROOT_LOG_LEVEL", "INFO"))
        )
        self.settings_manager.set_setting(
            "logging.to_file", bool(general_payload.get("LOG_TO_FILE", False))
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.enabled", bool(crash_payload.get("enabled", True))
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.native_enabled",
            bool(crash_payload.get("native_enabled", True)),
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.all_threads",
            bool(crash_payload.get("all_threads", True)),
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.session_log_enabled",
            bool(crash_payload.get("session_log_enabled", True)),
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.offer_send_on_startup",
            bool(crash_payload.get("offer_send_on_startup", True)),
        )
        self.settings_manager.set_setting(
            "logging.crash_reports.keep_reports",
            int(crash_payload.get("keep_reports", 10)),
        )

    def _apply_runtime(self, general_payload: dict[str, object]) -> None:
        mod = self._get_logging_module()
        module_payload = self._module_payload_from_settings(
            self._collect_module_payload()
        )
        for key in self._active_bool_keys():
            setattr(mod, key, bool(module_payload.get(key, False)))
        if self._codegen_enabled:
            level_name = str(
                module_payload.get("CODEGEN_LOG_LEVEL", "INFO")
            ).strip().upper()
            setattr(mod, "CODEGEN_LOG_LEVEL", getattr(logging, level_name, logging.INFO))
        root_level_name = str(general_payload.get("ROOT_LOG_LEVEL", "INFO")).upper()
        root_level = getattr(logging, root_level_name, logging.INFO)
        log_file = None
        if bool(general_payload.get("LOG_TO_FILE", False)):
            log_file = str(get_default_log_file_path())
            try:
                Path(log_file).parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        mod.setup_logging(log_level=root_level, log_file=log_file, clear_log=False)

    def _apply_from_controls(self) -> None:
        try:
            module_payload = self._collect_module_payload()
            general_payload = self._collect_general_payload()
            crash_payload = self._collect_crash_payload()
            path: Path | None = None
            try:
                path = self._save_logging_module_payload(module_payload)
            except FileNotFoundError:
                path = None
            self._save_settings_payload(module_payload, general_payload, crash_payload)
            self._apply_runtime(general_payload)
            self._refresh_crash_status()
            if path is not None:
                self.status_label.setText(
                    self.tr("Применено: {}. Настройки crash-reporting полностью вступят в силу после перезапуска.").format(
                        str(path)
                    )
                )
                logger.info("Logging settings applied from tab path=%s", str(path))
            else:
                self.status_label.setText(
                    self.tr(
                        "Применено через runtime и settings.json. Настройки crash-reporting полностью вступят в силу после перезапуска."
                    )
                )
                logger.info(
                    "Logging settings applied from tab via runtime/settings fallback"
                )
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка применения: {}").format(str(e))
            )
            logger.exception("Failed to apply logging settings from tab")

    def _refresh_crash_status(self) -> None:
        manager = get_crash_report_manager()
        active_dir = manager.report_dir if manager is not None else None
        latest_dir = get_latest_crash_report_dir()
        saved_report = get_latest_saved_crash_report()
        lines: list[str] = []
        if active_dir is not None and active_dir.exists():
            lines.append(
                self.tr("Текущая crash-session: {}").format(str(active_dir))
            )
        elif latest_dir is not None:
            lines.append(
                self.tr("Последний crash-report: {}").format(str(latest_dir))
            )
        else:
            lines.append(self.tr("Crash-report пока не создан"))
        if saved_report is not None:
            lines.append(
                self.tr("Ожидает отправки сохраненный crash-report: {}").format(
                    str(saved_report.report_dir)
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
                "ZIP (*.zip)",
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

    def _send_diagnostics_bundle(self) -> None:
        auth_manager = self._get_auth_manager()
        if auth_manager is None:
            self.status_label.setText(
                self.tr("Не найден auth manager. Откройте вкладку через основное окно настроек.")
            )
            return

        try:
            token = str(auth_manager.get_access_token() or "").strip()
        except Exception as e:
            logger.error("Failed to read auth token for diagnostics upload: %s", e)
            token = ""

        if not token:
            self.status_label.setText(
                self.tr("Для отправки отчета нужно войти в аккаунт на вкладке Аккаунт.")
            )
            return

        self.send_diagnostics_btn.setEnabled(False)
        try:
            saved_report = get_latest_saved_crash_report()
            bundle_path = None
            source = "logging_settings_tab"
            if saved_report is not None:
                bundle_path = build_diagnostics_bundle_for_report(saved_report.report_dir)
                source = "logging_settings_tab_saved_crash"
                if bundle_path is None:
                    self.status_label.setText(
                        self.tr("Не удалось подготовить сохраненный crash-report к отправке.")
                    )
                    return
            result = upload_diagnostics_bundle(
                token,
                bundle_path=bundle_path,
                note=self.report_note_edit.text().strip(),
                source=source,
            )
            if result.ok:
                if result.report_id is not None:
                    self.status_label.setText(
                        self.tr("Отчет отправлен на сервер: #{}, {}").format(
                            result.report_id, result.message
                        )
                    )
                else:
                    self.status_label.setText(
                        self.tr("Отчет отправлен на сервер: {}").format(result.message)
                    )
                if saved_report is not None:
                    remember_prompted_saved_crash_report(
                        self.settings_manager,
                        saved_report,
                    )
                self.report_note_edit.clear()
                self._refresh_crash_status()
                return

            self.status_label.setText(
                self.tr("Не удалось отправить отчет: {}").format(result.message)
            )
        except Exception as e:
            self.status_label.setText(
                self.tr("Ошибка отправки отчета: {}").format(str(e))
            )
            logger.exception("Failed to upload diagnostics bundle")
        finally:
            self.send_diagnostics_btn.setEnabled(True)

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
        if hasattr(self, "level_group"):
            self.level_group.setTitle(self.tr("Уровни"))
        if hasattr(self, "root_level_label"):
            self.root_level_label.setText(self.tr("Уровень основного лога"))
        if hasattr(self, "log_to_file_checkbox"):
            self.log_to_file_checkbox.setText(self.tr("Писать основной лог в файл"))
        if hasattr(self, "open_logs_btn"):
            self.open_logs_btn.setText(self.tr("Открыть папку логов"))
        if hasattr(self, "crash_enabled_checkbox"):
            self.crash_enabled_checkbox.setText(self.tr("Сохранять crash-report для нештатных завершений"))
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
            self.open_crash_reports_btn.setText(self.tr("Открыть папку crash-report"))
        if hasattr(self, "export_diagnostics_btn"):
            self.export_diagnostics_btn.setText(self.tr("Экспортировать diagnostics bundle"))
        if hasattr(self, "send_diagnostics_btn"):
            self.send_diagnostics_btn.setText(self.tr("Отправить на сервер"))
        if hasattr(self, "bundle_preview_label"):
            self.bundle_preview_label.setText(self.tr("Состав diagnostics bundle"))
        if hasattr(self, "refresh_bundle_preview_btn"):
            self.refresh_bundle_preview_btn.setText(self.tr("Обновить состав"))
        if hasattr(self, "crash_hint_label"):
            self.crash_hint_label.setText(
                self.tr(
                    "Crash-reporting централизован через один обработчик исключений. Diagnostics bundle можно экспортировать локально или вручную отправить на сервер из-под авторизованного аккаунта."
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
        self._refresh_crash_status()
