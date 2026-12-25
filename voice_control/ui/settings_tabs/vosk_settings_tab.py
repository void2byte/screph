"""
Settings tab for Vosk.
"""

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
import os
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QPushButton,
    QFileDialog,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QLabel,
    QScrollArea,
    QToolButton,
)
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
import json  # For parsing the model list, if it is in JSON
import subprocess
from typing import Any

# Import the new modules
from voice_control.runtime_paths import get_voice_runtime_file
from voice_control.settings_access import get_voice_settings_backend
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.assets import managed_asset_specs_for_component
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from voice_control.utils.vosk_paths import (
    find_vosk_model_layout_issues,
    get_vosk_models_dir,
)
from voice_control.utils.cooperative_loader_worker import (
    CooperativeLoaderWorker,
)
from voice_control.utils.vosk_model_install import (
    VoskModelInstallError,
    remove_managed_vosk_model,
    resolve_managed_vosk_model_path,
    validate_model_identity,
)
from voice_control.utils.vosk_model_loader import (
    VoskModelManager,
    VoskModelTester,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from .recording_limit import (
    add_recording_limit_row,
    retranslate_recording_limit_row,
)
from .recognizer_settings_view_models import (
    VoskRecognizerSettingsViewModel,
)
from .vosk_model_downloader import VoskModelDownloader, VoskModelRegistry

# from voice_control.recognizers.base_recognizer import BaseRecognizer # If needed

logger = logging.getLogger(__name__)


def _request_worker_interruptions(workers) -> None:
    for worker in tuple(workers):
        request_interruption = getattr(worker, "requestInterruption", None)
        if callable(request_interruption):
            request_interruption()


class VoskModelsLoaderThread(CooperativeLoaderWorker):
    models_loaded = Signal(list)
    error = Signal(str)

    def __init__(self, parent=None):
        del parent
        super().__init__(worker_name="VoskModelRegistryLoad")

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            models = VoskModelRegistry.get_available_models()
            if self.isInterruptionRequested():
                return
            self.models_loaded.emit(models)
        except Exception as e:
            if self.isInterruptionRequested():
                return
            logger.error(f"Error during background loading of the Vosk model list: {e}")
            self.error.emit(str(e))


class LazyComboBox(QComboBox):
    popupRequested = Signal()

    def showPopup(self):
        self.popupRequested.emit()
        super().showPopup()


class VoskSettingsTab(QWidget):
    runtime_dependencies_requested = Signal(str)

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)
        self.settings_manager: Any = settings_manager or get_voice_settings_backend()
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._runtime_dependency_component = None
        self._runtime_dependency_subscription = None
        self.destroyed.connect(self._unsubscribe_runtime_dependency_status)
        self.available_models = []
        self._stt_models = []  # Filtered list of STT models
        self._background_workers = []
        background_workers = self._background_workers
        self.destroyed.connect(
            lambda *_args: _request_worker_interruptions(background_workers)
        )
        self._models_loader_thread = None
        self.download_thread = None
        self._models_loaded = False
        self._models_loading = False
        self._init_ui()
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._on_runtime_dependency_snapshot,
            )
        )
        self._populate_vosk_options()

        # RAM refresh timer
        self._ram_timer = QTimer(self)
        self._ram_timer.timeout.connect(self._update_ram_usage)

    def retranslate_ui(self):
        self.vosk_settings_group.setTitle(self.tr("Настройки Vosk"))
        self.current_model_hint_label.setText(
            self.tr(
                "Укажите путь к уже установленной модели или выберите её ниже в разделах скачивания и установленных моделей."
            )
        )
        self.vosk_model_path_edit.setPlaceholderText(
            self.tr("Укажите путь к модели Vosk")
        )
        set_compact_icon(self.vosk_browse_model_button, self.tr("Выбрать папку модели Vosk"), glyph='folder-open',
                         tooltip=self.tr("Выбрать папку с моделью Vosk"))
        self.vosk_model_path_edit.setToolTip(
            self.tr("Укажите путь к папке модели Vosk")
        )

        # Update the form label texts directly
        if hasattr(self, "label_model_path"):
            self.label_model_path.setText(self.tr("Путь к модели:"))
        if hasattr(self, "label_model_status"):
            self.label_model_status.setText(self.tr("Статус модели:"))
        if hasattr(self, "label_runtime_dependency_status"):
            self.label_runtime_dependency_status.setText(self.tr("Runtime:"))
        if hasattr(self, "label_lang_filter"):
            self.label_lang_filter.setText(self.tr("Язык модели:"))
        if hasattr(self, "label_model_selection"):
            self.label_model_selection.setText(self.tr("Выберите модель:"))
        if hasattr(self, "label_progress"):
            self.label_progress.setText(self.tr("Прогресс:"))
        if hasattr(self, "label_mode"):
            self.label_mode.setText(self.tr("Режим работы:"))
        if hasattr(self, "label_sample_rate"):
            self.label_sample_rate.setText(self.tr("Частота дискретизации (Гц):"))
        retranslate_recording_limit_row(self)

        self.vosk_model_selection_combo.setToolTip(
            self.tr("Выберите модель из списка доступных для скачивания.")
        )
        self.vosk_download_model_button.setText(self.tr("Скачать выбранную"))
        self.vosk_download_model_button.setToolTip(
            self.tr("Скачать и распаковать выбранную модель")
        )
        self.vosk_sample_rate_combo.setToolTip(
            self.tr(
                "Убедитесь, что выбранная частота дискретизации соответствует модели Vosk."
            )
        )
        self.vosk_test_model_button.setText(self.tr("Проверить модель"))
        self.vosk_test_model_button.setToolTip(
            self.tr("Проверить корректность модели и возможность её загрузки.")
        )
        set_compact_icon(self.open_models_folder_button, self.tr("Открыть папку моделей"), glyph='folder-external',
                         tooltip=self.tr("Открыть папку со скачанными моделями в проводнике"))
        if hasattr(self, "refresh_runtime_dependencies_button"):
            self.refresh_runtime_dependencies_button.setText(self.tr("Проверить"))
            self.refresh_runtime_dependencies_button.setToolTip(
                self.tr("Обновить состояние voice.local в общем менеджере")
            )
        if hasattr(self, "open_runtime_dependencies_button"):
            self.open_runtime_dependencies_button.setText(self.tr("Зависимости..."))
            self.open_runtime_dependencies_button.setToolTip(
                self.tr("Открыть общие runtime-зависимости")
            )
        self.vosk_download_progress_bar.setToolTip(
            self.tr("Ход скачивания выбранной модели")
        )
        if hasattr(self, "label_download"):
            self.label_download.setText("")

        # Model download group
        if hasattr(self, "vosk_download_group"):
            self.vosk_download_group.setTitle(self.tr("Скачивание модели"))

        # Quick actions (now in the download group)
        self.quick_ru_button.setText(self.tr("Русская (small)"))
        self.quick_en_button.setText(self.tr("Английская (small)"))
        self.quick_ru_button.setToolTip(
            self.tr("Скачать vosk-model-small-ru-0.22 (45 MB)")
        )
        self.quick_en_button.setToolTip(
            self.tr("Скачать vosk-model-small-en-us-0.15 (40 MB)")
        )
        self.quick_help_button.setToolTip(
            self.tr("Показать подсказки по выбору моделей Vosk")
        )
        self.quick_help_label.setText(
            self.tr(
                "<h3>Выбор модели Vosk</h3>"
                "<p>Для слабого или среднего ПК лучше подходят <b>small</b> модели: они требуют меньше памяти и быстрее запускаются.</p>"
                "<ul>"
                "<li><b>Русский:</b> vosk-model-small-ru-0.22 (45 MB)</li>"
                "<li><b>Английский (US):</b> vosk-model-small-en-us-0.15 (40 MB)</li>"
                "</ul>"
                "<p>Более крупные модели точнее, но требуют заметно больше RAM и CPU.</p>"
                "<p>Официальные модели: <a href=\"https://alphacephei.com/vosk/models\">alphacephei.com/vosk/models</a><br>"
                "Установка: <a href=\"https://alphacephei.com/vosk/install\">alphacephei.com/vosk/install</a></p>"
            )
        )
        self._update_quick_help_button_text()

        # Installed models group
        if hasattr(self, "vosk_installed_group"):
            self.vosk_installed_group.setTitle(self.tr("Установленные модели"))
        if hasattr(self, "use_model_button"):
            self.use_model_button.setText(self.tr("Использовать"))
            self.use_model_button.setToolTip(
                self.tr("Установить выбранную модель как текущую")
            )
        if hasattr(self, "delete_model_button"):
            self.delete_model_button.setText(self.tr("Удалить"))
            self.delete_model_button.setToolTip(self.tr("Удалить выбранную модель"))
        if hasattr(self, "refresh_models_button"):
            set_compact_icon(self.refresh_models_button, self.tr("Обновить"), glyph='refresh',
                             tooltip=self.tr("Обновить список установленных моделей"))

        # Update the mode texts
        self.vosk_mode_combo.setItemText(0, self.tr("Пакетный (Batch)"))
        self.vosk_mode_combo.setItemText(1, self.tr("Потоковый (Streaming)"))
        self.vosk_mode_combo.setToolTip(
            self.tr(
                "Выберите режим работы распознавания.\nПотоковый режим позволяет получать результаты в реальном времени."
            )
        )

        if self.vosk_model_selection_combo.count() > 0:
            self.vosk_model_selection_combo.setItemText(
                0, self.tr("Выберите модель...")
            )
        if hasattr(self, "runtime_dependency_status_label"):
            self._update_runtime_dependency_status_label()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _unsubscribe_runtime_dependency_status(self, *_args) -> None:
        subscription = getattr(self, "_runtime_dependency_subscription", None)
        if subscription is None:
            return
        try:
            subscription.unsubscribe()
        finally:
            self._runtime_dependency_subscription = None

    def refresh_on_open(self) -> None:
        self._refresh_installed_models()
        self._load_runtime_dependency_status(refresh=False, show_dialog=False)
        if not self._ram_timer.isActive():
            self._ram_timer.start(2000)
            QTimer.singleShot(0, self._update_ram_usage)

    def hideEvent(self, event) -> None:
        self._ram_timer.stop()
        super().hideEvent(event)

    def refresh_runtime_dependency_status(self) -> None:
        self._load_runtime_dependency_status(refresh=True, show_dialog=True)

    def _load_runtime_dependency_status(
        self,
        *,
        refresh: bool,
        show_dialog: bool = False,
    ) -> None:
        try:
            snapshot = (
                self._runtime_dependency_service.refresh_status()
                if refresh
                else self._runtime_dependency_service.load_snapshot()
            )
            self._on_runtime_dependency_snapshot(snapshot)
        except (RuntimeDependencyServiceError, RuntimeDependencyStateError) as exc:
            logger.error("Error checking the voice.local runtime dependency: %s", exc)
            self.runtime_dependency_status_label.setText(
                self.tr("Ошибка проверки voice.local: {}").format(exc)
            )
            self.runtime_dependency_status_label.setStyleSheet("color: red;")
            if show_dialog:
                notifications.critical(
                    self,
                    self.tr("Runtime-зависимости"),
                    self.tr("Не удалось проверить voice.local:\n{}").format(exc),
                )

    def _on_runtime_dependency_snapshot(
        self,
        snapshot: RuntimeDependencySnapshot,
    ) -> None:
        component = None
        for item in snapshot.components:
            if item.id == "voice.local":
                component = item
                break
        self._runtime_dependency_component = component
        self._update_runtime_dependency_status_label()
        self._apply_managed_model_path_if_ready()

    def _update_runtime_dependency_status_label(self) -> None:
        component = self._runtime_dependency_component
        asset_ready, asset_path, missing_files = self._managed_voice_model_status()
        if component is None:
            self.runtime_dependency_status_label.setText(
                self.tr("voice.local не найден в общем manifest зависимостей")
            )
            self.runtime_dependency_status_label.setStyleSheet("color: red;")
            return

        status_text = self._runtime_dependency_status_text(component.status)
        source_text = self._runtime_dependency_source_text(component.selected_source)
        if asset_ready:
            model_text = self.tr("модель: {}").format(asset_path)
        elif asset_path:
            model_text = self.tr("модель не установлена: {}").format(asset_path)
        else:
            model_text = self.tr("managed-модель не описана")
        if missing_files:
            model_text = self.tr("модель повреждена, нет: {}").format(
                ", ".join(missing_files)
            )

        self.runtime_dependency_status_label.setText(
            self.tr(
                "{title}: {status}; источник: {source}; локально: {size}; "
                "экономия глобально: {savings}; {model}."
            ).format(
                title=component.title,
                status=status_text,
                source=source_text,
                size=self._format_dependency_mb(component.estimated_local_size_mb),
                savings=self._format_dependency_mb(
                    component.estimated_saved_mb_if_global
                ),
                model=model_text,
            )
        )
        if component.status == "valid" and asset_ready:
            color = "green"
        elif component.status in {"missing", "unknown"}:
            color = "#F57C00"
        else:
            color = "red"
        self.runtime_dependency_status_label.setStyleSheet(f"color: {color};")

    def _managed_voice_model_status(self) -> tuple[bool, str, list[str]]:
        specs = managed_asset_specs_for_component("voice.local")
        if not specs:
            return False, "", []
        spec = specs[0]
        target = spec.resolve_target()
        missing = []
        for relative_file in spec.required_files:
            parts = [
                part
                for part in str(relative_file).replace("\\", "/").split("/")
                if part
            ]
            if ".." in parts:
                missing.append(relative_file)
                continue
            if not (target.joinpath(*parts)).is_file():
                missing.append(relative_file)
        return target.exists() and not missing, os.fspath(target), missing

    def _apply_managed_model_path_if_ready(self) -> None:
        if self.vosk_model_path_edit.text().strip():
            return
        ready, model_path, _missing = self._managed_voice_model_status()
        if not ready or not model_path:
            return
        self.vosk_model_path_edit.setText(model_path)
        logger.info(
            "The Vosk model path was filled from runtime_dependencies.components.voice.local: %s",
            model_path,
        )

    def _request_runtime_dependencies_tab(self) -> None:
        self.runtime_dependencies_requested.emit("voice.local")

    def _runtime_dependency_status_text(self, status: str) -> str:
        mapping = {
            "valid": self.tr("готово"),
            "missing": self.tr("отсутствует"),
            "broken": self.tr("ошибка"),
            "unknown": self.tr("не проверено"),
            "skipped": self.tr("отключено"),
        }
        return mapping.get(status, status)

    def _runtime_dependency_source_text(self, source: str) -> str:
        mapping = {
            "local": self.tr("ScrephData"),
            "global": self.tr("глобально"),
            "custom": self.tr("свой путь"),
            "install_global": self.tr("глобальная установка"),
            "skip": self.tr("не устанавливать"),
        }
        return mapping.get(source, source)

    def _format_dependency_mb(self, value: int) -> str:
        value = max(0, int(value or 0))
        if value >= 1024:
            return f"{value / 1024:.1f} GB"
        return f"{value} MB"

    def _init_ui(self):
        # Use self.layout if it is set
        if not self.layout():
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout = self.layout()
            layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # Remove the frame of the scroll area
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(12, 12, 12, 12)

        # ===== GROUP 1: Current model settings =====
        self.vosk_settings_group = QGroupBox()
        vosk_form_layout = QFormLayout(self.vosk_settings_group)
        vosk_form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        vosk_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.current_model_hint_label = QLabel()
        self.current_model_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.current_model_hint_label.setWordWrap(True)
        make_secondary(self.current_model_hint_label)
        vosk_form_layout.addRow(self.current_model_hint_label)

        self.vosk_model_path_edit = QLineEdit()
        self.vosk_model_path_edit.textChanged.connect(self._update_model_status)
        self.vosk_browse_model_button = QPushButton("...")
        set_compact_icon(self.vosk_browse_model_button, self.tr("Выбрать папку модели Vosk"), glyph='folder-open',
                         tooltip=self.tr("Выбрать папку с моделью Vosk"))
        self.vosk_browse_model_button.clicked.connect(self._browse_vosk_model)
        # Model status indicator
        self.model_status_label = QLabel()
        self.model_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.model_status_label.setWordWrap(True)
        make_secondary(self.model_status_label)
        # Model path row: field + button
        model_path_layout = QHBoxLayout()
        model_path_layout.addWidget(self.vosk_model_path_edit)
        self.vosk_browse_model_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        model_path_layout.addWidget(self.vosk_browse_model_button)
        self.label_model_path = QLabel(self.tr("Путь к модели:"))
        vosk_form_layout.addRow(self.label_model_path, model_path_layout)
        self.label_model_status = QLabel()
        vosk_form_layout.addRow(self.label_model_status, self.model_status_label)

        self.runtime_dependency_status_label = QLabel()
        self.runtime_dependency_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.runtime_dependency_status_label.setWordWrap(True)
        make_secondary(self.runtime_dependency_status_label)
        self.refresh_runtime_dependencies_button = QPushButton(self.tr("Проверить"))
        self.refresh_runtime_dependencies_button.clicked.connect(
            lambda _checked=False: self.refresh_runtime_dependency_status()
        )
        self.open_runtime_dependencies_button = QPushButton(
            self.tr("Зависимости...")
        )
        self.open_runtime_dependencies_button.clicked.connect(
            lambda _checked=False: self._request_runtime_dependencies_tab()
        )
        runtime_dependency_row = QHBoxLayout()
        self.refresh_runtime_dependencies_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        self.open_runtime_dependencies_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        runtime_dependency_row.addWidget(self.refresh_runtime_dependencies_button)
        runtime_dependency_row.addWidget(self.open_runtime_dependencies_button)
        runtime_dependency_row.addStretch()
        self.label_runtime_dependency_status = QLabel(self.tr("Runtime:"))
        vosk_form_layout.addRow(
            self.label_runtime_dependency_status,
            self.runtime_dependency_status_label,
        )
        vosk_form_layout.addRow(runtime_dependency_row)

        self.vosk_sample_rate_combo = QComboBox()
        self.label_sample_rate = QLabel(self.tr("Частота дискретизации (Гц):"))
        vosk_form_layout.addRow(self.label_sample_rate, self.vosk_sample_rate_combo)

        # Operating mode: batch or streaming
        self.vosk_mode_combo = QComboBox()
        self.label_mode = QLabel(self.tr("Режим работы:"))
        vosk_form_layout.addRow(self.label_mode, self.vosk_mode_combo)
        add_recording_limit_row(self, vosk_form_layout)

        # Buttons for checking and opening the folder
        self.vosk_test_model_button = QPushButton(self.tr("Проверить модель"))
        self.vosk_test_model_button.clicked.connect(self._test_model_loading)
        self.open_models_folder_button = QPushButton(
            self.tr("Открыть папку моделей")
        )
        set_compact_icon(self.open_models_folder_button, self.tr("Открыть папку моделей"), glyph='folder-external',
                         tooltip=self.tr("Открыть папку со скачанными моделями в проводнике"))
        self.open_models_folder_button.clicked.connect(self._open_models_folder)
        test_row = QHBoxLayout()
        self.vosk_test_model_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.open_models_folder_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        test_row.addWidget(self.vosk_test_model_button)
        test_row.addWidget(self.open_models_folder_button)
        test_row.addStretch()
        self.label_test = QLabel("")
        vosk_form_layout.addRow(self.label_test, test_row)

        # Display of the models' RAM usage
        self.ram_usage_label = QLabel(self.tr("RAM: вычисление..."))
        self.ram_usage_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.ram_usage_label, "font-size: 11px;")
        self.ram_usage_label.setToolTip(
            self.tr(
                "Память, занимаемая загруженными моделями (обновляется каждые 2 сек)"
            )
        )
        vosk_form_layout.addRow(self.tr("Использование памяти:"), self.ram_usage_label)

        # The language field was removed - the model determines the language automatically
        self.vosk_language_combo = QComboBox()  # Hidden, for compatibility
        self.vosk_language_combo.setVisible(False)

        content_layout.addWidget(self.vosk_settings_group)

        # ===== GROUP 2: Model download + Quick actions =====
        self.vosk_download_group = QGroupBox(self.tr("Скачивание модели"))
        download_main_layout = QVBoxLayout(self.vosk_download_group)

        # Quick actions at the start of the download group
        quick_layout = QHBoxLayout()
        self.quick_ru_button = QPushButton(self.tr("Русская (small)"))
        self.quick_en_button = QPushButton(self.tr("Английская (small)"))
        self.quick_help_button = QToolButton()
        self.quick_help_button.setCheckable(True)
        self.quick_help_button.setChecked(False)
        self.quick_help_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.quick_help_button.setArrowType(Qt.ArrowType.RightArrow)
        self.quick_ru_button.setToolTip(
            self.tr("Скачать vosk-model-small-ru-0.22 (45 MB)")
        )
        self.quick_en_button.setToolTip(
            self.tr("Скачать vosk-model-small-en-us-0.15 (40 MB)")
        )
        self.quick_help_button.setToolTip(
            self.tr("Показать подсказки по выбору моделей Vosk")
        )
        for btn in (self.quick_ru_button, self.quick_en_button, self.quick_help_button):
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.quick_ru_button.clicked.connect(self._quick_download_ru_model)
        self.quick_en_button.clicked.connect(self._quick_download_en_model)
        self.quick_help_button.toggled.connect(self._toggle_quick_help)
        quick_layout.addWidget(self.quick_ru_button)
        quick_layout.addWidget(self.quick_en_button)
        quick_layout.addWidget(self.quick_help_button)
        quick_layout.addStretch()
        download_main_layout.addLayout(quick_layout)

        self.quick_help_label = QLabel()
        self.quick_help_label.setTextFormat(Qt.RichText)
        self.quick_help_label.setOpenExternalLinks(True)
        self.quick_help_label.setWordWrap(True)
        self.quick_help_label.setVisible(False)
        self.quick_help_label.setStyleSheet(
            "background-color: rgba(100, 100, 100, 30); padding: 8px; border-radius: 4px;"
        )
        download_main_layout.addWidget(self.quick_help_label)

        # Separator
        from PySide6.QtWidgets import QFrame

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        separator.setStyleSheet("margin: 8px 0;")
        download_main_layout.addWidget(separator)

        # Advanced model selection
        download_form_layout = QFormLayout()
        download_form_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.vosk_lang_filter_combo = LazyComboBox()
        self.label_lang_filter = QLabel(self.tr("Язык модели:"))
        download_form_layout.addRow(self.label_lang_filter, self.vosk_lang_filter_combo)
        self.vosk_lang_filter_combo.currentIndexChanged.connect(
            self._on_lang_filter_changed
        )
        self.vosk_lang_filter_combo.popupRequested.connect(self._ensure_models_loaded)

        self.vosk_model_selection_combo = LazyComboBox()
        self.label_model_selection = QLabel(self.tr("Выберите модель:"))
        download_form_layout.addRow(
            self.label_model_selection, self.vosk_model_selection_combo
        )
        # The model path is updated only after a download, not on selection in the list
        self.vosk_model_selection_combo.popupRequested.connect(
            self._ensure_models_loaded
        )

        self.vosk_download_model_button = QPushButton(
            self.tr("Скачать выбранную")
        )
        self.vosk_download_model_button.clicked.connect(
            self._download_selected_vosk_model
        )
        download_row = QHBoxLayout()
        self.vosk_download_model_button.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        download_row.addWidget(self.vosk_download_model_button)
        download_row.addStretch()
        self.label_download = QLabel("")
        download_form_layout.addRow(self.label_download, download_row)

        self.vosk_download_progress_bar = QProgressBar()
        self.vosk_download_progress_bar.setVisible(False)
        self.label_progress = QLabel(self.tr("Прогресс:"))
        self.label_progress.setVisible(False)
        download_form_layout.addRow(
            self.label_progress, self.vosk_download_progress_bar
        )

        download_main_layout.addLayout(download_form_layout)
        content_layout.addWidget(self.vosk_download_group)

        # ===== GROUP 3: Installed models =====
        self.vosk_installed_group = QGroupBox(self.tr("Установленные модели"))
        installed_layout = QVBoxLayout(self.vosk_installed_group)

        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        self.installed_models_list = QListWidget()
        self.installed_models_list.setMaximumHeight(120)
        self.installed_models_list.itemDoubleClicked.connect(
            self._on_installed_model_double_clicked
        )
        installed_layout.addWidget(self.installed_models_list)

        installed_buttons = QHBoxLayout()
        self.use_model_button = QPushButton(self.tr("Использовать"))
        self.use_model_button.clicked.connect(self._use_selected_installed_model)
        self.delete_model_button = QPushButton(self.tr("Удалить"))
        self.delete_model_button.clicked.connect(self._delete_selected_installed_model)
        self.refresh_models_button = QPushButton(self.tr("Обновить"))
        set_compact_icon(self.refresh_models_button, self.tr("Обновить"), glyph='refresh',
                         tooltip=self.tr("Обновить список установленных моделей"))
        self.refresh_models_button.clicked.connect(self._refresh_installed_models)
        for btn in (
            self.use_model_button,
            self.delete_model_button,
            self.refresh_models_button,
        ):
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        installed_buttons.addWidget(self.use_model_button)
        installed_buttons.addWidget(self.delete_model_button)
        installed_buttons.addWidget(self.refresh_models_button)
        installed_buttons.addStretch()
        installed_layout.addLayout(installed_buttons)

        content_layout.addWidget(self.vosk_installed_group)

        content_layout.addStretch()

        # Finish the scroll area
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        layout.addWidget(scroll)

        self.retranslate_ui()
        self._apply_layout_standards()
        self._init_models_placeholder()

    def _apply_layout_standards(self):
        """Applies the size standards to the interface elements."""
        # Size constants
        BUTTON_MIN_WIDTH = 130
        COMBO_MIN_WIDTH = 200
        LINEEDIT_MIN_WIDTH = 300

        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        form = self.vosk_settings_group.layout()
        if form:
            form.setContentsMargins(8, 8, 8, 8)
            form.setSpacing(8)
        # Input fields
        self.vosk_model_path_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed
        )
        self.vosk_model_path_edit.setMinimumWidth(LINEEDIT_MIN_WIDTH)
        self.vosk_model_path_edit.setMinimumHeight(28)

        # Combo boxes - minimum width
        combos = [
            self.vosk_model_selection_combo,
            self.vosk_sample_rate_combo,
            self.vosk_mode_combo,
        ]
        if hasattr(self, "vosk_lang_filter_combo"):
            combos.append(self.vosk_lang_filter_combo)

        for c in combos:
            c.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            c.setMinimumWidth(COMBO_MIN_WIDTH)
            c.setMinimumHeight(28)

        # Buttons with text - minimum width
        buttons_with_text = [
            self.vosk_download_model_button,
            self.vosk_test_model_button,
            self.quick_ru_button,
            self.quick_en_button,
            self.quick_help_button,
        ]
        if hasattr(self, "use_model_button"):
            buttons_with_text.extend(
                [
                    self.use_model_button,
                    self.delete_model_button,
                ]
            )
        for btn in buttons_with_text:
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setMinimumWidth(BUTTON_MIN_WIDTH)
            btn.setMinimumHeight(28)

        # Small buttons (icons)
        small_buttons = [self.vosk_browse_model_button, self.open_models_folder_button]
        if hasattr(self, "refresh_models_button"):
            small_buttons.append(self.refresh_models_button)
        for btn in small_buttons:
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setMinimumWidth(28)
            btn.setMinimumHeight(28)

    def _get_cache_path(self):
        return os.fspath(get_voice_runtime_file("vosk_models_cache.json"))

    def _apply_models_to_combo(self, models):
        self.available_models = models or []

        # Filter: STT models only (exclude obsolete, spk, tts, recasepunc)
        NON_STT_TYPES = {"spk", "tts"}
        self._stt_models = []
        for m in self.available_models:
            # Skip the obsolete ones
            if str(m.get("obsolete", "false")).lower() == "true":
                continue
            # Skip non-STT types
            model_type = m.get("type", "").lower()
            if model_type in NON_STT_TYPES:
                continue
            # Skip punctuation models
            name = m.get("name", "").lower()
            if "recasepunc" in name:
                continue
            self._stt_models.append(m)

        # Fill the language list
        self._populate_lang_filter()

        # Refresh the model list
        self._update_models_for_lang()

    def _populate_lang_filter(self):
        """Fills the language drop-down list."""
        self.vosk_lang_filter_combo.blockSignals(True)
        self.vosk_lang_filter_combo.clear()
        self.vosk_lang_filter_combo.addItem(self.tr("Все языки"), "all")

        # Collect the unique languages
        langs = {}
        for m in self._stt_models:
            lang = m.get("lang", "")
            lang_text = m.get("lang_text", lang.upper())
            if lang and lang not in langs:
                langs[lang] = lang_text

        # Sort alphabetically
        for lang, lang_text in sorted(langs.items(), key=lambda x: x[1]):
            self.vosk_lang_filter_combo.addItem(f"{lang_text} ({lang})", lang)

        self.vosk_lang_filter_combo.blockSignals(False)

    def _on_lang_filter_changed(self, index):
        """Language filter change handler."""
        self._update_models_for_lang()
        # Auto-select the first model (usually small)
        if self.vosk_model_selection_combo.count() > 1:
            self.vosk_model_selection_combo.setCurrentIndex(1)

    def _update_models_for_lang(self):
        """Refreshes the list of models for the selected language."""
        selected_lang = self.vosk_lang_filter_combo.currentData()

        self.vosk_model_selection_combo.blockSignals(True)
        self.vosk_model_selection_combo.clear()
        self.vosk_model_selection_combo.addItem(self.tr("Выберите модель..."), None)

        # Filter by language
        if selected_lang == "all":
            filtered = self._stt_models
        else:
            filtered = [
                m for m in self._stt_models if m.get("lang", "") == selected_lang
            ]

        # Sort: small first, then by name
        sorted_models = sorted(
            filtered,
            key=lambda x: (not "small" in x.get("name", "").lower(), x.get("name", "")),
        )

        for model_info in sorted_models:
            name = model_info.get("name") or ""
            size_mb = model_info.get("size_mb", 0)

            # Size format: just MB
            if size_mb >= 1000:
                size_text = f"{size_mb / 1000:.1f} GB"
            else:
                size_text = f"{int(size_mb)} MB"

            display_text = f"{name} ({size_text})"
            self.vosk_model_selection_combo.addItem(display_text, model_info)
        self.vosk_model_selection_combo.blockSignals(False)

    def _load_cached_models(self):
        cache_path = self._get_cache_path()
        models = None
        try:
            if os.path.exists(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    models = data
        except Exception as e:
            logger.error(f"Error reading the Vosk model cache: {e}")
        if models is None:
            models = VoskModelRegistry.AVAILABLE_MODELS_FALLBACK
        if not models:
            models = VoskModelRegistry.AVAILABLE_MODELS_FALLBACK
        self._apply_models_to_combo(models)

    def _save_models_cache(self, models):
        cache_path = self._get_cache_path()
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(models, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Error saving the Vosk model cache: {e}")

    def _start_models_loader_thread(self):
        if (
            self._models_loader_thread is not None
            and self._models_loader_thread.isRunning()
        ):
            return
        self._models_loader_thread = VoskModelsLoaderThread(self)
        self._models_loader_thread.models_loaded.connect(self._on_models_loaded)
        self._models_loader_thread.error.connect(self._on_models_load_error)
        self._remember_background_worker(self._models_loader_thread)
        try:
            self._models_loader_thread.start()
        except RuntimeError as exc:
            self._models_loading = False
            logger.info(
                "Background loading of the Vosk catalog is already running: %s",
                exc,
            )

    def _remember_background_worker(self, worker) -> None:
        self._background_workers[:] = [
            existing
            for existing in self._background_workers
            if existing is worker or existing.isRunning()
        ]
        if worker not in self._background_workers:
            self._background_workers.append(worker)

    def _ensure_models_loaded(self):
        if self._models_loading or self._models_loaded:
            return
        self._models_loading = True
        self._load_available_vosk_models()

    def _init_models_placeholder(self):
        self.vosk_lang_filter_combo.blockSignals(True)
        self.vosk_lang_filter_combo.clear()
        self.vosk_lang_filter_combo.addItem(
            self.tr("Откройте список для загрузки"), "all"
        )
        self.vosk_lang_filter_combo.blockSignals(False)

        self.vosk_model_selection_combo.blockSignals(True)
        self.vosk_model_selection_combo.clear()
        self.vosk_model_selection_combo.addItem(
            self.tr("Откройте список для загрузки"), None
        )
        self.vosk_model_selection_combo.blockSignals(False)

    def _update_quick_help_button_text(self) -> None:
        self.quick_help_button.setText(
            self.tr("Скрыть быструю справку")
            if self.quick_help_button.isChecked()
            else self.tr("Показать быструю справку")
        )

    def _toggle_quick_help(self, checked: bool) -> None:
        self.quick_help_button.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self._update_quick_help_button_text()
        self.quick_help_label.setVisible(bool(checked))

    def _populate_vosk_options(self):
        logger.debug("Filling in options for Vosk...")
        # Languages (this is mostly informational, since the model determines the language)
        # It can be left empty or popular ones added, but with a caveat
        self.vosk_language_combo.addItem("", "auto")
        self.vosk_language_combo.addItem("", "ru")
        self.vosk_language_combo.addItem("", "en")
        # TODO: It may be worth removing this or making it read-only if the language is tied to the model
        # This combo box is now more for information if the model is specified manually

        # Sample rates (typical for Vosk models)
        self.vosk_sample_rate_combo.addItem("16000", "16000")
        self.vosk_sample_rate_combo.addItem("8000", "8000")
        self.vosk_sample_rate_combo.addItem(
            "48000", "48000"
        )  # Some models may support
        # TODO: Fill in the current rates that are usually used with Vosk

        # Operating modes
        self.vosk_mode_combo.addItem(self.tr("Пакетный (Batch)"), "batch")
        self.vosk_mode_combo.addItem(self.tr("Потоковый (Streaming)"), "streaming")

    def _browse_vosk_model(self):
        # Determine the initial directory for the dialog
        initial_dir = os.fspath(get_vosk_models_dir())
        current_path = self.vosk_model_path_edit.text()
        if current_path and os.path.exists(current_path):
            if os.path.isdir(current_path):
                initial_dir = current_path
            else:
                initial_dir = os.path.dirname(current_path)

        # Vosk models are usually directories
        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите папку с моделью Vosk"), initial_dir
        )
        if dir_path:
            self.vosk_model_path_edit.setText(dir_path)
            logger.info(f"Vosk model folder selected: {dir_path}")

    def _update_model_status(self, path: str = None):
        """Updates the model status indicator."""
        if path is None:
            path = self.vosk_model_path_edit.text().strip()

        if not path:
            self.model_status_label.setText("")
            self.model_status_label.setToolTip("")
            return

        if os.path.isdir(path):
            layout_issues = find_vosk_model_layout_issues(path)
            if not layout_issues:
                status_text = self.tr("Модель найдена и валидна")
                self.model_status_label.setText(status_text)
                self.model_status_label.setToolTip(
                    self.tr("Структура модели корректна")
                )
                self.model_status_label.setStyleSheet("color: green;")
            else:
                status_text = self.tr(
                    "Папка модели неполная: не хватает обязательных файлов"
                )
                self.model_status_label.setText(status_text)
                self.model_status_label.setToolTip(
                    self.tr("Структура модели не прошла проверку")
                )
                self.model_status_label.setStyleSheet("color: orange;")
        else:
            status_text = self.tr("Папка модели не найдена")
            self.model_status_label.setText(status_text)
            self.model_status_label.setToolTip(self.tr("Папка не найдена"))
            self.model_status_label.setStyleSheet("color: red;")

    def _open_models_folder(self):
        """Opens the models folder in the file explorer."""
        models_dir = self._get_models_directory()

        if not os.path.exists(models_dir):
            os.makedirs(models_dir, exist_ok=True)

        try:
            if os.name == "nt":  # Windows
                subprocess.run(["explorer", models_dir], check=False)
            elif os.name == "posix":  # Linux/Mac
                subprocess.run(["xdg-open", models_dir], check=False)
            logger.info(f"Models folder opened: {models_dir}")
        except Exception as e:
            logger.error(f"Error opening the models folder: {e}")
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Не удалось открыть папку: {}").format(models_dir),
            )

    def _get_models_directory(self) -> str:
        """Returns the path to the models directory."""
        return os.fspath(get_vosk_models_dir())

    def _refresh_installed_models(self):
        """Refreshes the list of installed models."""
        self.installed_models_list.clear()
        models_dir = self._get_models_directory()

        if not os.path.exists(models_dir):
            return

        try:
            for name in sorted(os.listdir(models_dir)):
                model_path = os.path.join(models_dir, name)
                if os.path.isdir(model_path):
                    # Check whether this looks like a Vosk model
                    has_model_files = any(
                        os.path.exists(os.path.join(model_path, f))
                        for f in ["am/final.mdl", "conf/mfcc.conf", "graph", "ivector"]
                    )
                    if has_model_files:
                        from PySide6.QtWidgets import QListWidgetItem

                        item = QListWidgetItem(name)
                        item.setData(Qt.UserRole, model_path)
                        self.installed_models_list.addItem(item)
        except Exception as e:
            logger.error(f"Error refreshing the model list: {e}")

    def _on_installed_model_double_clicked(self, item):
        """Handler of a double click on a model: sets it as the current one."""
        self._use_selected_installed_model()

    def _use_selected_installed_model(self):
        """Sets the selected model as the current one."""
        current_item = self.installed_models_list.currentItem()
        if not current_item:
            notifications.warning(
                self, self.tr("Ошибка"), self.tr("Выберите модель из списка")
            )
            return

        model_path = current_item.data(Qt.UserRole)
        if model_path and os.path.exists(model_path):
            self.vosk_model_path_edit.setText(model_path)
            logger.info(f"Installed model selected: {model_path}")

    def _delete_selected_installed_model(self):
        """Deletes the selected model."""
        current_item = self.installed_models_list.currentItem()
        if not current_item:
            notifications.warning(
                self, self.tr("Ошибка"), self.tr("Выберите модель из списка")
            )
            return

        model_path = current_item.data(Qt.UserRole)
        model_name = os.path.basename(model_path)

        reply = QMessageBox.question(
            self,
            self.tr("Подтверждение удаления"),
            self.tr("Вы уверены, что хотите удалить модель '{model_name}'?\n\nЭто действие нельзя отменить.").format(
                model_name=model_name
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            try:
                remove_managed_vosk_model(
                    VoskModelRegistry.get_project_models_dir(),
                    model_path,
                )
                logger.info(f"Model deleted: {model_path}")
                self._refresh_installed_models()

                # If the deleted model was the current one, clear the path
                if self.vosk_model_path_edit.text() == model_path:
                    self.vosk_model_path_edit.clear()

                notifications.information(
                    self,
                    self.tr("Успех"),
                    self.tr("Модель '{}' удалена").format(model_name),
                )
            except Exception as e:
                logger.error(f"Error deleting the model: {e}")
                notifications.critical(
                    self,
                    self.tr("Ошибка"),
                    self.tr("Не удалось удалить модель: {}").format(e),
                )

    def get_settings(self) -> dict:
        config = self._current_view_model().to_runtime_settings_dict()
        if not config.get("model_path"):
            logger.warning("The Vosk model path is not specified.")
        return config

    def set_settings(self, config: dict):
        self.vosk_model_path_edit.setText(config.get("model_path", ""))

        lang = config.get("language", "auto")
        index = self.vosk_language_combo.findData(lang)
        if index != -1:
            self.vosk_language_combo.setCurrentIndex(index)

        sample_rate = str(config.get("sample_rate", "16000"))
        index = self.vosk_sample_rate_combo.findData(sample_rate)
        if index != -1:
            self.vosk_sample_rate_combo.setCurrentIndex(index)

        mode = config.get("mode", "streaming")
        index = self.vosk_mode_combo.findData(mode)
        if index != -1:
            self.vosk_mode_combo.setCurrentIndex(index)

        logger.debug(f"Vosk settings loaded: {config}")

    def _apply_view_model(self, view_model: VoskRecognizerSettingsViewModel) -> None:
        self.vosk_model_path_edit.setText(view_model.model_path)

        lang_index = self.vosk_language_combo.findData(view_model.language)
        if lang_index != -1:
            self.vosk_language_combo.setCurrentIndex(lang_index)

        sample_rate_index = self.vosk_sample_rate_combo.findData(
            str(view_model.sample_rate)
        )
        if sample_rate_index != -1:
            self.vosk_sample_rate_combo.setCurrentIndex(sample_rate_index)

        mode_index = self.vosk_mode_combo.findData(view_model.mode)
        if mode_index != -1:
            self.vosk_mode_combo.setCurrentIndex(mode_index)

        if hasattr(self, "recording_max_duration_spin"):
            self.recording_max_duration_spin.setValue(view_model.max_duration)

    def _current_view_model(self) -> VoskRecognizerSettingsViewModel:
        return VoskRecognizerSettingsViewModel(
            model_path=self.vosk_model_path_edit.text().strip(),
            language=str(self.vosk_language_combo.currentData() or "auto"),
            sample_rate=int(self.vosk_sample_rate_combo.currentData() or 16000),
            mode=str(self.vosk_mode_combo.currentData() or "batch"),
            # Downloaded executable punctuation models are disabled in the
            # secure Vosk session path until a signed in-process adapter exists.
            punctuation_enabled=False,
            punctuation_model_path="",
            max_duration=self.recording_max_duration_spin.value(),
        )

    def is_valid(self, *, show_message: bool = True) -> bool:
        model_path = self.vosk_model_path_edit.text().strip()
        if not model_path:
            logger.warning("[Vosk] The model path is not specified")
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Ошибка Vosk"),
                    self.tr("Укажите путь к модели Vosk."),
                )
            return False
        if not os.path.exists(model_path):
            logger.warning(f"[Vosk] The model path does not exist: {model_path}")
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Ошибка Vosk"),
                    self.tr(
                        "Указанный путь к модели Vosk не существует: {}\n\n"
                        "Скачайте модель распознавания (STT) в разделе 'Скачивание модели'."
                    ).format(model_path),
                )
            return False
        if not os.path.isdir(model_path):
            logger.warning(f"[Vosk] The model path is not a folder: {model_path}")
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Ошибка Vosk"),
                    self.tr(
                        "Указанный путь к модели Vosk не является папкой: {}"
                    ).format(model_path),
                )
            return False

        layout_issues = find_vosk_model_layout_issues(model_path)
        if layout_issues:
            logger.warning(
                "[Vosk] The model folder is incomplete: %s",
                "; ".join(layout_issues),
            )
            if show_message:
                notifications.warning(
                    self,
                    self.tr("Ошибка Vosk"),
                    self.tr(
                        "Папка модели Vosk неполная: не хватает обязательных файлов."
                    ),
                )
            return False

        logger.info(f"[Vosk] Model path check: {model_path} - OK")
        return True

    def save_specific_settings(self, settings: Any):
        """Saves Vosk-specific settings (inside voice_recognition.vosk)."""
        view_model = self._current_view_model()
        view_model.persist(settings)

        logger.info(
            "Vosk-specific settings saved, mode=%s",
            view_model.mode,
        )

    def load_specific_settings(self, settings: Any):
        """Loads Vosk-specific settings from voice_recognition.vosk."""
        view_model = VoskRecognizerSettingsViewModel.load(settings)
        self._apply_view_model(view_model)

        logger.info("Vosk-specific settings loaded, mode=%s", view_model.mode)

    MODELS_URL = "https://alphacephei.com/vosk/models/model-list.json"  # Presumed URL of the model list
    # Real model links may differ; this is an example
    # Example structure of model-list.json:
    # [
    #   {"name": "vosk-model-small-ru-0.22", "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip", "lang": "ru", "size_mb": 45},
    #   {"name": "vosk-model-small-en-us-0.15", "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip", "lang": "en-us", "size_mb": 40}
    # ]
    # The site https://alphacephei.com/vosk/models has no direct JSON; you have to parse the HTML or find another source
    # For now use a stub if the real list cannot be obtained
    # The list of available models has been moved to VoskModelRegistry

    def _load_available_vosk_models(self):
        self._load_cached_models()
        self._start_models_loader_thread()

    def _on_models_loaded(self, models):
        if not isinstance(models, list):
            return
        logger.info(f"A list of {len(models)} Vosk models loaded.")
        self._save_models_cache(models)
        self._apply_models_to_combo(models)
        self._models_loaded = True
        self._models_loading = False

    def _on_models_load_error(self, message):
        logger.error(f"Error during background loading of the Vosk model list: {message}")
        notifications.critical(
            self,
            self.tr("Ошибка загрузки моделей"),
            self.tr(
                "Не удалось загрузить список моделей Vosk.\nБудет использован сохранённый или встроенный список.\n\nОшибка: {}"
            ).format(message),
        )
        self._models_loading = False

    def _update_model_path_from_selection(self, index):
        model_data = self.vosk_model_selection_combo.itemData(index)
        if model_data:
            try:
                _url, model_name = validate_model_identity(
                    model_data.get("url"),
                    model_data.get("model_dir_name"),
                )
                target_model_path = resolve_managed_vosk_model_path(
                    VoskModelRegistry.get_project_models_dir(),
                    model_name,
                )
            except VoskModelInstallError:
                logger.warning("Rejected unsafe Vosk registry model entry")
                return
            self.vosk_model_path_edit.setText(os.fspath(target_model_path))
            # The language and rate can also be updated if they are present in model_data
            lang_index = self.vosk_language_combo.findData(
                model_data.get("lang", "auto")
            )
            if lang_index != -1:
                self.vosk_language_combo.setCurrentIndex(lang_index)
            # The sample rate is usually 16000 for most models; it can be added to model_data if needed

    def _find_recommended_model(self, lang_code: str) -> dict:
        """Finds the recommended model for the given language (preferably 'small')."""
        try:
            for model in self.available_models:
                if (
                    model.get("lang", "").startswith(lang_code)
                    and "small" in model.get("name", "").lower()
                ):
                    return model
        except Exception:
            pass
        # Fallback to the recommended stable models
        if lang_code == "ru":
            return {
                "name": "vosk-model-small-ru-0.22",
                "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
                "model_dir_name": "vosk-model-small-ru-0.22",
                "lang": "ru",
                "size_mb": 45,
            }
        # en-us as the most commonly used one for English
        return {
            "name": "vosk-model-small-en-us-0.15",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
            "model_dir_name": "vosk-model-small-en-us-0.15",
            "lang": "en-us",
            "size_mb": 40,
        }

    def _start_download_model(self, model_data: dict):
        """Starts downloading the specified model, reusing the current download logic."""
        if not model_data or "url" not in model_data:
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Не удалось определить данные модели для скачивания."),
            )
            return

        download_dir = VoskModelRegistry.get_project_models_dir()
        os.makedirs(download_dir, exist_ok=True)
        try:
            model_url, model_dir_name = validate_model_identity(
                model_data.get("url"),
                model_data.get("model_dir_name"),
            )
            target_model_path = os.fspath(
                resolve_managed_vosk_model_path(
                    download_dir,
                    model_dir_name,
                )
            )
        except VoskModelInstallError as error:
            logger.warning("Rejected unsafe Vosk registry entry: %s", error)
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Источник или имя модели не прошли проверку безопасности."),
            )
            return
        model_name = str(model_data.get("name") or model_dir_name)

        if os.path.exists(target_model_path):
            reply = QMessageBox.question(
                self,
                self.tr("Модель существует"),
                self.tr("Папка с моделью '{}' уже существует. Перекачать?").format(
                    model_dir_name
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                self.vosk_model_path_edit.setText(target_model_path)
                return

        self.vosk_download_model_button.setEnabled(False)
        self.vosk_download_progress_bar.setVisible(True)
        self.vosk_download_progress_bar.setValue(0)

        self.download_thread = VoskModelDownloader(
            model_url, download_dir, model_name, model_dir_name
        )
        self.download_thread.progress.connect(self.vosk_download_progress_bar.setValue)
        self.download_thread.finished_signal.connect(self._on_download_finished)
        self.download_thread.error_signal.connect(self._on_download_error)
        self._remember_background_worker(self.download_thread)
        self.download_thread.start()

    def _quick_download_ru_model(self):
        model = self._find_recommended_model("ru")
        self._start_download_model(model)

    def _quick_download_en_model(self):
        model = self._find_recommended_model("en")
        self._start_download_model(model)

    def _open_quick_help(self):
        """Compatibility: expands the built-in quick help."""
        self.quick_help_button.setChecked(True)

    def _download_selected_vosk_model(self):
        current_index = self.vosk_model_selection_combo.currentIndex()
        if current_index <= 0:  # Skip "Select a model..."
            notifications.information(
                self,
                self.tr("Скачивание модели"),
                self.tr("Пожалуйста, выберите модель для скачивания."),
            )
            return

        download_dir = VoskModelRegistry.get_project_models_dir()
        os.makedirs(download_dir, exist_ok=True)
        model_data = self.vosk_model_selection_combo.itemData(current_index)
        try:
            model_url, model_dir_name = validate_model_identity(
                model_data.get("url"),
                model_data.get("model_dir_name"),
            )
            target_model_path = os.fspath(
                resolve_managed_vosk_model_path(download_dir, model_dir_name)
            )
        except VoskModelInstallError as error:
            logger.warning("Rejected unsafe Vosk registry entry: %s", error)
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Источник или имя модели не прошли проверку безопасности."),
            )
            return
        model_name = str(model_data.get("name") or model_dir_name)

        if os.path.exists(target_model_path):
            reply = QMessageBox.question(
                self,
                self.tr("Модель существует"),
                self.tr("Папка с моделью '{}' уже существует. Перекачать?").format(
                    model_dir_name
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                self.vosk_model_path_edit.setText(
                    target_model_path
                )  # Set the path to an existing one
                return

        self.vosk_download_model_button.setEnabled(False)
        self.vosk_download_progress_bar.setVisible(True)
        self.vosk_download_progress_bar.setValue(0)

        self.download_thread = VoskModelDownloader(
            model_url, download_dir, model_name, model_dir_name
        )
        self.download_thread.progress.connect(self.vosk_download_progress_bar.setValue)
        self.download_thread.finished_signal.connect(self._on_download_finished)
        self.download_thread.error_signal.connect(self._on_download_error)
        self._remember_background_worker(self.download_thread)
        self.download_thread.start()

    def _on_download_finished(self, final_model_path):
        self.vosk_download_model_button.setEnabled(True)
        self.vosk_download_progress_bar.setVisible(False)
        notifications.information(
            self,
            self.tr("Скачивание завершено"),
            self.tr("Модель '{}' успешно скачана и распакована в:\n{}").format(
                os.path.basename(final_model_path), final_model_path
            ),
        )
        self.vosk_model_path_edit.setText(final_model_path)
        # Update the language if it is present in the model data
        current_index = self.vosk_model_selection_combo.currentIndex()
        if current_index > 0:
            model_data = self.vosk_model_selection_combo.itemData(current_index)
            lang_code = model_data.get("lang", "auto")
            lang_idx = self.vosk_language_combo.findData(lang_code)
            if lang_idx != -1:
                self.vosk_language_combo.setCurrentIndex(lang_idx)

    def _on_download_error(self, error_message):
        self.vosk_download_model_button.setEnabled(True)
        self.vosk_download_progress_bar.setVisible(False)
        notifications.critical(
            self,
            self.tr("Ошибка скачивания"),
            self.tr("Не удалось скачать модель:\n{}").format(error_message),
        )

    def _test_model_loading(self):
        """Tests model loading, showing a progress dialog."""
        model_path = self.vosk_model_path_edit.text().strip()
        if not model_path:
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Укажите путь к модели для тестирования."),
            )
            return

        # Check that the path is valid before testing
        is_valid, error_msg = VoskModelTester.validate_model_path(model_path)
        if not is_valid:
            notifications.warning(self, self.tr("Ошибка модели"), error_msg)
            return

        # Start testing with a progress dialog
        success, model, recognizer = VoskModelTester.test_model_loading(
            model_path, self
        )

        if success:
            notifications.information(
                self,
                self.tr("Тест успешен"),
                self.tr(
                    "Модель '{}' успешно загружена в память!\n\nМодель готова к использованию для распознавания речи."
                ).format(os.path.basename(model_path)),
            )
        else:
            notifications.warning(
                self,
                self.tr("Тест не пройден"),
                self.tr("Загрузка модели была отменена или произошла ошибка."),
            )

    def _update_ram_usage(self):
        """Updates the display of the models' RAM usage."""
        try:
            import psutil

            # Get the memory usage of the current process
            process = psutil.Process()
            memory_info = process.memory_info()

            # RSS (Resident Set Size) - memory actually in use
            rss_mb = memory_info.rss / (1024 * 1024)

            # Determine the status of the loaded models
            models_status = []

            # Check the Vosk model
            try:
                manager = VoskModelManager.instance()
                model_info = manager.get_model_info()
                if manager.is_model_loaded() and model_info:
                    model_name = model_info.get("name") or "Vosk"
                    models_status.append(f"STT: {model_name}")
            except Exception:
                logger.debug("Failed to get the Vosk model status", exc_info=True)

            # Build the text
            if models_status:
                models_text = ", ".join(models_status)
                text = f"RAM: {rss_mb:.0f} MB ({models_text})"
                color = (
                    "#388E3C"
                    if rss_mb < 2000
                    else "#F57C00" if rss_mb < 4000 else "#D32F2F"
                )
            else:
                text = QCoreApplication.translate(
                    "VoiceMessages",
                    "RAM: {rss_mb:.0f} MB (модели не загружены)",
                ).format(rss_mb=rss_mb)
                color = "#666"

            self.ram_usage_label.setText(text)
            self.ram_usage_label.setStyleSheet(f"color: {color}; font-size: 11px;")

        except ImportError:
            self.ram_usage_label.setText(self.tr("RAM: psutil не установлен"))
            self.ram_usage_label.setStyleSheet("color: #999; font-size: 11px;")
        except Exception as e:
            logger.debug(f"Error updating RAM: {e}")
            self.ram_usage_label.setText(self.tr("RAM: ошибка"))


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    import sys
    from PySide6.QtCore import QCoreApplication

    logging.basicConfig(level=logging.DEBUG)

    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; max-width: 300px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }\n"
        "QComboBox QAbstractItemView { max-width: 300px; }"
    )
    window = VoskSettingsTab()
    window.setWindowTitle(
        QCoreApplication.translate(
            "VoskSettingsTab",
            "Тест вкладки настроек Vosk",
        )
    )
    window.show()
    sys.exit(app.exec())
