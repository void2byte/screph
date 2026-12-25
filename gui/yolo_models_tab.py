"""
YOLO model settings tab

GUI for managing YOLO models.
The model management logic is moved to vision.yolo.

Documentation: see vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog, show_non_blocking_action_message
from ui_common.palette import make_secondary

import os
import sys
import subprocess
import logging
from html import escape
from PySide6.QtWidgets import (
    QFormLayout,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QProgressBar,
    QMessageBox,
    QScrollArea,
)
from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPalette

from gui.base_tab import BaseTab
from settings_modules.history_ui_actions import user_settings_action
from gui.settings_injection import require_settings_manager
from gui.yolo_settings_view_model import YoloSettingsViewModel
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from vision.model_asset_status import ModelAssetStatus, yolo_model_status
from vision.model_asset_verification import (
    persist_model_asset_verification_status,
)

# Import from the centralized vision.yolo module
from vision.yolo import (
    YOLO_MODELS_REGISTRY,
    YOLO_MODELS_DIR,
    YoloModelManager,
    ModelDownloadWorker,
)

# Logging setup
logger = logging.getLogger(__name__)


def _html_text(value, default: str = "") -> str:
    if value is None:
        value = default
    return escape(str(value), quote=False)


def _html_lines(value, default: str = "") -> str:
    return _html_text(value, default).replace("\n", "<br>")


def _plain_tooltip_html(value, default: str = "") -> str:
    return f"<qt>{_html_lines(value, default)}</qt>"


class YoloModelsTab(BaseTab):
    """YOLO model settings tab"""

    runtime_dependencies_requested = Signal(str)

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)

        # Model manager
        self._model_manager = YoloModelManager()
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="YoloModelsTab",
        )
        self._view_model = YoloSettingsViewModel.load(self.settings_manager)
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._runtime_dependency_component = None
        self._runtime_dependency_subscription = None
        self.destroyed.connect(self._unsubscribe_runtime_dependency_status)

        # UI initialization
        self.setup_ui()
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._on_runtime_dependency_snapshot,
            )
        )
        self._load_runtime_dependency_status(refresh=False)

    def _request_runtime_dependencies_tab(
        self,
        component_id: str = "ml.runtime",
    ) -> None:
        self.runtime_dependencies_requested.emit(component_id)

    def _unsubscribe_runtime_dependency_status(self, *_args) -> None:
        subscription = getattr(self, "_runtime_dependency_subscription", None)
        if subscription is None:
            return
        try:
            subscription.unsubscribe()
        finally:
            self._runtime_dependency_subscription = None

    def refresh_on_open(self) -> None:
        self._load_runtime_dependency_status(refresh=True, show_dialog=False)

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
            logger.error("Error checking the runtime dependency ml.runtime: %s", exc)
            self.ml_runtime_status_label.setText(
                self.tr("Ошибка проверки ml.runtime: {}").format(exc)
            )
            self.ml_runtime_status_label.setStyleSheet("color: red;")
            if show_dialog:
                notifications.critical(
                    self,
                    self.tr("Runtime-зависимости"),
                    self.tr("Не удалось проверить ml.runtime:\n{}").format(exc),
                    help_topic="models",
                )

    def _on_runtime_dependency_snapshot(
        self,
        snapshot: RuntimeDependencySnapshot,
    ) -> None:
        component = None
        for item in snapshot.components:
            if item.id == "ml.runtime":
                component = item
                break
        self._runtime_dependency_component = component
        self._update_ml_runtime_dependency_status_label()

    def _update_ml_runtime_dependency_status_label(self) -> None:
        component = self._runtime_dependency_component
        if component is None:
            self.ml_runtime_status_label.setText(
                self.tr("ml.runtime не найден в общем manifest зависимостей")
            )
            self.ml_runtime_status_label.setStyleSheet("color: red;")
            return
        status_text = self._runtime_dependency_status_text(component.status)
        source_text = self._runtime_dependency_source_text(component.selected_source)
        # A full pack path is one unbreakable word that widened the whole page;
        # the label names the file and the tooltip keeps the full path.
        pack_path = str(component.external_payload_path or "")
        pack_text = (
            self.tr("offline pack: {}").format(os.path.basename(pack_path) or pack_path)
            if pack_path
            else self.tr("offline pack не выбран")
        )
        self.ml_runtime_status_label.setToolTip(pack_path)
        self.ml_runtime_status_label.setText(
            self.tr(
                "{title}: {status}; источник: {source}; локально: {size}; "
                "экономия глобально: {savings}; {pack}."
            ).format(
                title=component.title,
                status=status_text,
                source=source_text,
                size=self._format_dependency_mb(component.estimated_local_size_mb),
                savings=self._format_dependency_mb(
                    component.estimated_saved_mb_if_global
                ),
                pack=pack_text,
            )
        )
        if component.status == "valid":
            color = "green"
        elif component.status in {"missing", "unknown", "skipped"}:
            color = "#F57C00"
        else:
            color = "red"
        self.ml_runtime_status_label.setStyleSheet(f"color: {color};")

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

    def setup_ui(self):
        """Interface setup"""
        # Use self.layout from BaseTab
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # Main settings group
        self.main_group = QGroupBox(self.tr("Основные настройки моделей YOLO"))
        main_layout = QVBoxLayout()

        # GPU usage setting
        self.gpu_label = QLabel(self.tr("Использовать GPU:"))
        self.gpu_checkbox = QCheckBox()
        self.gpu_checkbox.setChecked(self._view_model.use_gpu)

        # Models directory setting
        models_dir_layout = QHBoxLayout()
        self.models_dir_label = QLabel(self.tr("Директория для моделей:"))
        self.models_dir_edit = QLineEdit(self._view_model.models_dir)
        self._model_manager.models_dir = self._view_model.models_dir
        self.models_dir_button = QPushButton(self.tr("Обзор..."))
        set_compact_icon(self.models_dir_button, self.tr("Выбрать папку моделей YOLO"), glyph='folder-open')
        models_dir_layout.addWidget(self.models_dir_edit)
        models_dir_layout.addWidget(self.models_dir_button)

        # Automatic model download at startup
        self.autoload_label = QLabel(self.tr("Автозагрузка моделей:"))
        self.autoload_checkbox = QCheckBox()
        self.autoload_checkbox.setChecked(self._view_model.autoload)

        # Add the widgets to the layout
        # A form keeps the checkboxes next to their captions; separate rows let
        # the captions take the spare width and left the boxes mid-page.
        main_form = QFormLayout()
        main_layout.addLayout(main_form)
        main_form.addRow(self.gpu_label, self.gpu_checkbox)
        main_form.addRow(self.models_dir_label, models_dir_layout)
        main_form.addRow(self.autoload_label, self.autoload_checkbox)

        # Active model selection group (which one to use by default)
        active_models_group = QGroupBox(self.tr("Активные модели"))
        active_models_layout = QVBoxLayout()

        # Active model for the segmentation operation
        self.active_segment_label = QLabel(self.tr("Сегментация:"))
        self.active_segment_combo = QComboBox()
        self.active_segment_combo.setToolTip(
            self.tr("Модель для операции сегментации YOLO")
        )

        # Active model for detection
        self.active_detect_label = QLabel(self.tr("Детекция:"))
        self.active_detect_combo = QComboBox()
        self.active_detect_combo.setToolTip(self.tr("Модель для детекции объектов"))

        # Active model for pose
        self.active_pose_label = QLabel(self.tr("Поза:"))
        self.active_pose_combo = QComboBox()
        self.active_pose_combo.setToolTip(self.tr("Модель для оценки позы"))

        # The themed combo boxes have a maximum width; in a form they stay
        # next to their captions instead of at the far edge of the group.
        active_models_form = QFormLayout()
        active_models_layout.addLayout(active_models_form)
        active_models_form.addRow(self.active_segment_label, self.active_segment_combo)
        active_models_form.addRow(self.active_detect_label, self.active_detect_combo)
        active_models_form.addRow(self.active_pose_label, self.active_pose_combo)
        active_models_group.setLayout(active_models_layout)

        main_layout.addWidget(active_models_group)

        # Set the layout for the group
        self.main_group.setLayout(main_layout)

        self.ml_runtime_group = QGroupBox(self.tr("ML runtime"))
        ml_runtime_layout = QHBoxLayout(self.ml_runtime_group)
        self.ml_runtime_status_label = QLabel("")
        self.ml_runtime_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.ml_runtime_status_label.setWordWrap(True)
        make_secondary(self.ml_runtime_status_label, "font-size: 10pt;")
        self.ml_runtime_refresh_button = QPushButton(self.tr("Проверить runtime"))
        set_compact_icon(self.ml_runtime_refresh_button, self.tr("Проверить runtime"), glyph='refresh',
                         tooltip=self.tr("Обновить состояние ml.runtime в общем менеджере"))
        self.ml_runtime_open_button = QPushButton(self.tr("Зависимости..."))
        self.ml_runtime_open_button.setToolTip(
            self.tr("Открыть ML-блок в общем менеджере зависимостей")
        )
        ml_runtime_layout.addWidget(self.ml_runtime_status_label, 1)
        ml_runtime_layout.addWidget(self.ml_runtime_refresh_button)
        ml_runtime_layout.addWidget(self.ml_runtime_open_button)

        # Model list group
        self.models_group = QGroupBox(self.tr("Список моделей"))
        models_layout = QVBoxLayout()

        # Create the table for the model list (extended)
        self.models_table = QTableWidget()
        self.models_table.setColumnCount(6)
        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Название"),
                self.tr("Тип"),
                self.tr("Размер"),
                self.tr("RAM"),
                self.tr("Скорость"),
                self.tr("Статус"),
            ]
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.models_table.setMouseTracking(True)
        self.models_table.cellEntered.connect(self._on_model_cell_entered)
        self.models_table.cellDoubleClicked.connect(self._on_model_double_clicked)
        self.models_table.setMinimumHeight(
            200
        )  # Add a minimum height so that it is comfortable in the scroll

        # Download progress bar
        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setTextVisible(True)
        self.download_progress.setFormat(self.tr("Загрузка: %p%"))

        # Filter and search panel
        filter_layout = QHBoxLayout()

        # Search
        self.search_label = QLabel(self.tr("Поиск:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(self.tr("Введите имя модели..."))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter_models_table)

        # Filter by type
        self.filter_label = QLabel(self.tr("Тип:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItems([self.tr("Все"), "detect", "segment", "pose"])
        self.filter_combo.currentTextChanged.connect(self._filter_models_table)

        # Sorting
        self.sort_label = QLabel(self.tr("Сортировка:"))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(
            [
                self.tr("По имени"),
                self.tr("По размеру ↑"),
                self.tr("По размеру ↓"),
                self.tr("По RAM ↑"),
                self.tr("По RAM ↓"),
                self.tr("По скорости"),
            ]
        )
        self.sort_combo.currentTextChanged.connect(self._sort_models_table)

        filter_layout.addWidget(self.search_label)
        filter_layout.addWidget(self.search_edit, 1)
        filter_layout.addWidget(self.filter_label)
        filter_layout.addWidget(self.filter_combo)
        filter_layout.addWidget(self.sort_label)
        filter_layout.addWidget(self.sort_combo)

        models_layout.addLayout(filter_layout)

        # Model management buttons (first row)
        buttons_layout = QHBoxLayout()
        self.download_model_button = QPushButton(self.tr("Загрузить"))
        set_compact_icon(self.download_model_button, self.tr("Загрузить"), glyph='download',
                         tooltip=self.tr("Загрузить выбранную модель YOLO с сервера Ultralytics"))
        self.delete_model_button = QPushButton(self.tr("Удалить с диска"))
        self.delete_model_button.setToolTip(self.tr("Удалить скачанную модель с диска"))
        self.refresh_status_button = QPushButton(self.tr("Обновить статус"))
        set_compact_icon(self.refresh_status_button, self.tr("Обновить статус"), glyph='refresh',
                         tooltip=self.tr("Перепроверить наличие моделей на диске"))
        self.verify_hash_button = QPushButton(self.tr("Проверить SHA"))
        set_compact_icon(self.verify_hash_button, self.tr("Проверить SHA"), glyph='shield-check',
                         tooltip=self.tr("Явно проверить SHA-256 выбранных моделей, если pin известен"))

        buttons_layout.addWidget(self.download_model_button)
        buttons_layout.addWidget(self.delete_model_button)
        buttons_layout.addWidget(self.refresh_status_button)
        buttons_layout.addWidget(self.verify_hash_button)
        buttons_layout.addStretch(1)

        # Model management buttons (second row)
        buttons_layout2 = QHBoxLayout()
        self.import_model_button = QPushButton(self.tr("Импорт своей модели"))
        self.import_model_button.setToolTip(self.tr("Добавить кастомную .pt модель"))
        self.show_path_button = QPushButton(self.tr("Показать путь"))
        self.show_path_button.setToolTip(
            self.tr("Показать где сохранена выбранная модель")
        )
        self.add_model_button = QPushButton(self.tr("Добавить в реестр"))
        self.remove_model_button = QPushButton(self.tr("Убрать из реестра"))

        buttons_layout2.addWidget(self.import_model_button)
        buttons_layout2.addWidget(self.show_path_button)
        buttons_layout2.addWidget(self.add_model_button)
        buttons_layout2.addWidget(self.remove_model_button)

        # Add the widgets to the layout
        models_layout.addWidget(self.models_table)
        models_layout.addWidget(self.download_progress)
        models_layout.addLayout(buttons_layout)
        models_layout.addLayout(buttons_layout2)

        # Set the layout for the group
        self.models_group.setLayout(models_layout)

        # Add the groups to the content layout
        content_layout.addWidget(self.main_group)
        content_layout.addWidget(self.ml_runtime_group)
        content_layout.addWidget(self.models_group)

        # Add a stretching widget to fill the space
        content_layout.addStretch(1)

        # Finish the scroll area
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        self.layout.addWidget(scroll)

        # Fill the model table with examples
        self.populate_models_table()
        self._load_settings_from_manager()

        # Connect the signals
        self.connect_signals()

        self.retranslate_ui()

    def connect_signals(self):
        """Connecting signals"""
        # Connect the button for choosing the models directory
        self.models_dir_button.clicked.connect(self.on_models_dir_button_clicked)
        self.models_dir_edit.editingFinished.connect(self._on_models_dir_changed)
        self.gpu_checkbox.toggled.connect(self._on_user_settings_changed)
        self.autoload_checkbox.toggled.connect(self._on_user_settings_changed)
        self.active_segment_combo.currentIndexChanged.connect(
            self._on_user_settings_changed
        )
        self.active_detect_combo.currentIndexChanged.connect(
            self._on_user_settings_changed
        )
        self.active_pose_combo.currentIndexChanged.connect(
            self._on_user_settings_changed
        )

        # Connect the model management buttons
        self.add_model_button.clicked.connect(self.on_add_model_clicked)
        self.remove_model_button.clicked.connect(self.on_remove_model_clicked)
        self.download_model_button.clicked.connect(self.on_download_model_clicked)
        self.delete_model_button.clicked.connect(self.on_delete_model_clicked)
        self.refresh_status_button.clicked.connect(self.refresh_models_status)
        self.verify_hash_button.clicked.connect(
            lambda _checked=False: self.verify_selected_model_hashes()
        )
        self.import_model_button.clicked.connect(self.on_import_model_clicked)
        self.show_path_button.clicked.connect(self.on_show_path_clicked)
        self.ml_runtime_refresh_button.clicked.connect(
            lambda _checked=False: self.refresh_runtime_dependency_status()
        )
        self.ml_runtime_open_button.clicked.connect(
            lambda _checked=False: self._request_runtime_dependencies_tab("ml.runtime")
        )

    def on_models_dir_button_clicked(self):
        """Handler for pressing the models directory selection button"""
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите директорию для моделей")
        )
        if directory:
            self.models_dir_edit.setText(directory)
            self._on_models_dir_changed()

    @user_settings_action
    def _on_models_dir_changed(self):
        new_dir = self.models_dir_edit.text().strip()
        if not new_dir:
            return
        self._model_manager.models_dir = new_dir
        self.populate_models_table()
        self._sync_yolo_settings_to_manager()

    @user_settings_action
    def _on_user_settings_changed(self, *_args):
        self._sync_yolo_settings_to_manager()

    def _sync_yolo_settings_to_manager(self):
        self._view_model = self._view_model.from_widget_values(
            use_gpu=self.gpu_checkbox.isChecked(),
            models_dir=self.models_dir_edit.text(),
            autoload=self.autoload_checkbox.isChecked(),
            active_segment_model=self.active_segment_combo.currentData() or "",
            active_detect_model=self.active_detect_combo.currentData() or "",
            active_pose_model=self.active_pose_combo.currentData() or "",
        )
        self._view_model.persist(self.settings_manager)

    def _apply_active_model_selection(self, combo: QComboBox, model_name: str) -> None:
        if not model_name:
            return
        idx = combo.findData(model_name)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _apply_view_model_to_widgets(self, *, repopulate_models: bool) -> None:
        blockers = [
            QSignalBlocker(self.gpu_checkbox),
            QSignalBlocker(self.autoload_checkbox),
            QSignalBlocker(self.active_segment_combo),
            QSignalBlocker(self.active_detect_combo),
            QSignalBlocker(self.active_pose_combo),
        ]
        self.gpu_checkbox.setChecked(self._view_model.use_gpu)
        self.models_dir_edit.setText(self._view_model.models_dir)
        self.autoload_checkbox.setChecked(self._view_model.autoload)
        self._model_manager.models_dir = self._view_model.models_dir
        if repopulate_models:
            self.populate_models_table()
        self._apply_active_model_selection(
            self.active_segment_combo,
            self._view_model.active_segment_model,
        )
        self._apply_active_model_selection(
            self.active_detect_combo,
            self._view_model.active_detect_model,
        )
        self._apply_active_model_selection(
            self.active_pose_combo,
            self._view_model.active_pose_model,
        )
        del blockers

    def _load_settings_from_manager(self):
        self._view_model = YoloSettingsViewModel.load(self.settings_manager)
        self._apply_view_model_to_widgets(repopulate_models=True)
        self._sync_yolo_settings_to_manager()

    def on_add_model_clicked(self):
        """Handler for pressing the add model button"""
        # Add a new row to the table
        row_count = self.models_table.rowCount()
        self.models_table.insertRow(row_count)

        # Fill the row with default values
        self.models_table.setItem(row_count, 0, QTableWidgetItem("yolov8n"))
        self.models_table.setItem(row_count, 1, QTableWidgetItem("8"))
        self.models_table.setItem(row_count, 2, QTableWidgetItem("detect"))

        # Create a checkbox for the "Downloaded" column
        checkbox = QCheckBox()
        self.models_table.setCellWidget(row_count, 3, checkbox)

    def on_remove_model_clicked(self):
        """Handler for pressing the delete model button"""
        # Get the selected rows
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        # Delete the rows in reverse order (so that the indices do not shift)
        for row in sorted(selected_rows, reverse=True):
            self.models_table.removeRow(row)

    def on_download_model_clicked(self):
        """Handler for pressing the button that downloads the selected model."""
        # Get the selected rows
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        # If nothing is selected, show a message
        if not selected_rows:
            notifications.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для загрузки"),
            )
            return

        # Collect the list of models to download
        models_to_download = []
        self._download_row_mapping = {}  # Mapping of model name to row

        for row in sorted(selected_rows):
            model_name = self.models_table.item(row, 0).text()
            model_type = self.models_table.item(row, 1).text()
            models_to_download.append((model_name, model_type, row))
            self._download_row_mapping[model_name] = row

        # Show the progress bar
        self.download_progress.setVisible(True)
        self.download_progress.setValue(0)
        self.download_progress.setFormat(self.tr("Подготовка к загрузке..."))
        self.download_model_button.setEnabled(False)
        self.delete_model_button.setEnabled(False)

        # Create the worker and thread
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
        self._download_thread = QThread()
        self._download_worker = ModelDownloadWorker(models_to_download, models_dir)
        self._download_worker.moveToThread(self._download_thread)

        # Connect the signals
        self._download_thread.started.connect(self._download_worker.run)
        self._download_worker.progress.connect(self._on_download_progress)
        self._download_worker.model_downloaded.connect(self._on_model_downloaded)
        self._download_worker.finished.connect(self._on_download_finished)
        self._download_worker.finished.connect(self._download_thread.quit)
        self._download_worker.finished.connect(self._download_worker.deleteLater)
        self._download_thread.finished.connect(self._download_thread.deleteLater)

        # Run
        self._download_thread.start()

    def _on_download_progress(self, progress: int, message: str):
        """Download progress handler."""
        self.download_progress.setValue(progress)
        self.download_progress.setFormat(message)

    def _on_model_downloaded(self, model_name: str, success: bool, error_msg: str):
        """Model download completion handler."""
        row = self._download_row_mapping.get(model_name)
        if row is None:
            return

        status_item = self.models_table.item(row, 5)
        if status_item:
            if success:
                models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
                status = self._model_asset_status(
                    model_name,
                    models_dir,
                    validate_hash=True,
                )
                if not persist_model_asset_verification_status(
                    self.settings_manager,
                    status,
                    context="YoloModelsTab.download_finished",
                    asset_label=model_name,
                    log=logger,
                ):
                    error_msg = self.tr(
                        "Модель загружена, но состояние SHA-проверки не сохранено."
                    )
                self._apply_model_asset_status_item(
                    status_item,
                    status,
                )
                if error_msg:
                    status_item.setToolTip(status_item.toolTip() + "\n" + error_msg)
            else:
                status_item.setText(self.tr("Ошибка"))
                status_item.setForeground(QColor("#F44336"))
                status_item.setToolTip(error_msg)

                # Show an error if this is a problem with PyTorch weights_only
                if (
                    "weights_only" in error_msg.lower()
                    or "weightsunpickler" in error_msg.lower()
                ):
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Warning)
                    box.setWindowTitle(self.tr("Ошибка загрузки модели"))
                    box.setText(
                        self.tr(
                            "Модель {} не загружена из-за несовместимости "
                            "ML runtime."
                        ).format(model_name)
                    )
                    box.setInformativeText(
                        self.tr(
                            "Проверьте или почините ML-блок в общем менеджере "
                            "зависимостей Screph. Ручное обновление ultralytics "
                            "в системном Python не используется как путь по умолчанию."
                        )
                    )
                    open_btn = box.addButton(
                        self.tr("Открыть ML-зависимости"),
                        QMessageBox.ActionRole,
                    )
                    box.addButton(self.tr("Закрыть"), QMessageBox.RejectRole)
                    show_non_blocking_action_message(
                        box, {open_btn: lambda: self._request_runtime_dependencies_tab("ml.runtime")}
                    )

    def _on_download_finished(self):
        """Handler for completion of downloading all models."""
        self.download_progress.setValue(100)
        self.download_progress.setFormat(self.tr("Загрузка завершена!"))

        # Hide the progress after 2 seconds
        QTimer.singleShot(2000, lambda: self.download_progress.setVisible(False))

        self.download_model_button.setEnabled(True)
        self.delete_model_button.setEnabled(True)

        # Update the active model comboboxes
        self._update_active_model_combos()

        # Show a success message
        total = len(self._download_row_mapping)
        notifications.information(
            self,
            self.tr("Загрузка завершена"),
            self.tr("Обработано моделей: {}").format(total),
        )

    def get_model_path(self, model_type: str = "segment") -> str:
        """Get the path to the downloaded model of the given type.

        Args:
            model_type: Model type ('detect', 'segment', 'pose')

        Returns:
            str: Model name or path, or the default value
        """
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        for i in range(self.models_table.rowCount()):
            row_type = self.models_table.item(i, 1).text()  # Type in column 1
            status_item = self.models_table.item(i, 5)  # Status in column 5
            is_loaded = status_item and status_item.text() == self.tr("Загружена")

            if row_type == model_type and is_loaded:
                model_name = self.models_table.item(i, 0).text()
                # Build the full name
                if model_type == "segment" and not model_name.endswith("-seg"):
                    return f"{model_name}-seg.pt"
                elif model_type == "pose" and not model_name.endswith("-pose"):
                    return f"{model_name}-pose.pt"
                else:
                    return f"{model_name}.pt"

        # Return the default model
        if model_type == "segment":
            return "yolov8n-seg.pt"
        elif model_type == "pose":
            return "yolov8n-pose.pt"
        else:
            return "yolov8n.pt"

    def is_gpu_enabled(self) -> bool:
        """Check whether GPU is enabled."""
        return self.gpu_checkbox.isChecked()

    def populate_models_table(self):
        """Filling the model table from the registry"""
        # Clear the table
        self.models_table.setRowCount(0)

        # Get the models directory to check existence
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        # Fill the table from the registry
        for i, (name, info) in enumerate(YOLO_MODELS_REGISTRY.items()):
            self.models_table.insertRow(i)

            # Model name
            name_item = QTableWidgetItem(name)
            name_item.setToolTip(_plain_tooltip_html(
                QCoreApplication.translate("VisionMessages", info.get("description", ""))))
            self.models_table.setItem(i, 0, name_item)

            # Model type
            type_item = QTableWidgetItem(info["type"])
            type_colors = {"detect": "#4CAF50", "segment": "#2196F3", "pose": "#FF9800"}
            type_item.setForeground(QColor(type_colors.get(info["type"], "#666")))
            self.models_table.setItem(i, 1, type_item)

            # Size on disk
            size_mb = info.get("size_mb", 0)
            if size_mb >= 100:
                size_text = f"{size_mb:.0f} MB"
            else:
                size_text = f"{size_mb:.1f} MB"
            size_item = QTableWidgetItem(size_text)
            size_item.setToolTip(
                self.tr("Параметров: {params}").format(params=info.get("params", "N/A"))
            )
            self.models_table.setItem(i, 2, size_item)

            # RAM requirements
            ram_mb = info.get("ram_mb", 0)
            if ram_mb >= 1000:
                ram_text = f"{ram_mb/1000:.1f} GB"
            else:
                ram_text = f"{ram_mb} MB"
            ram_item = QTableWidgetItem(ram_text)
            ram_item.setToolTip(self.tr("Примерное потребление RAM при инференсе"))
            self.models_table.setItem(i, 3, ram_item)

            # Speed
            speed_item = QTableWidgetItem(info.get("speed", ""))
            speed_item.setToolTip(
                _plain_tooltip_html(f"mAP@0.5: {info.get('map50', 'N/A')}")
            )
            self.models_table.setItem(i, 4, speed_item)

            # Model asset status (path, size, missing files)
            status_item = QTableWidgetItem()
            self._apply_model_asset_status_item(
                status_item,
                self._model_asset_status(name, models_dir),
            )
            self.models_table.setItem(i, 5, status_item)

        # Update the active model comboboxes
        self._update_active_model_combos()

    def _update_active_model_combos(self):
        """Update the active model selection comboboxes with the downloaded models."""
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        # Save the current choice
        current_segment = self.active_segment_combo.currentText()
        current_detect = self.active_detect_combo.currentText()
        current_pose = self.active_pose_combo.currentText()

        # Clear the comboboxes
        self.active_segment_combo.clear()
        self.active_detect_combo.clear()
        self.active_pose_combo.clear()

        # Collect the downloaded models by type
        segment_models = []
        detect_models = []
        pose_models = []

        for name, info in YOLO_MODELS_REGISTRY.items():
            if self._check_model_exists(name, models_dir):
                model_type = info.get("type", "")
                display_name = f"{name} ({info.get('size_mb', 0):.1f} MB)"
                if model_type == "segment":
                    segment_models.append((name, display_name))
                elif model_type == "detect":
                    detect_models.append((name, display_name))
                elif model_type == "pose":
                    pose_models.append((name, display_name))

        # Fill the comboboxes
        if segment_models:
            for name, display in segment_models:
                self.active_segment_combo.addItem(display, name)
        else:
            self.active_segment_combo.addItem(self.tr("Нет загруженных моделей"), "")

        if detect_models:
            for name, display in detect_models:
                self.active_detect_combo.addItem(display, name)
        else:
            self.active_detect_combo.addItem(self.tr("Нет загруженных моделей"), "")

        if pose_models:
            for name, display in pose_models:
                self.active_pose_combo.addItem(display, name)
        else:
            self.active_pose_combo.addItem(self.tr("Нет загруженных моделей"), "")

        # Restore the choice if possible
        if current_segment:
            idx = self.active_segment_combo.findText(current_segment)
            if idx >= 0:
                self.active_segment_combo.setCurrentIndex(idx)
        if current_detect:
            idx = self.active_detect_combo.findText(current_detect)
            if idx >= 0:
                self.active_detect_combo.setCurrentIndex(idx)
        if current_pose:
            idx = self.active_pose_combo.findText(current_pose)
            if idx >= 0:
                self.active_pose_combo.setCurrentIndex(idx)

    def get_active_segment_model(self) -> str:
        """Get the path to the active segmentation model for processing.

        Returns:
            str: Model file name (for example 'yolov8n-seg.pt') or an empty string
        """
        model_name = self.active_segment_combo.currentData()
        if not model_name:
            return "yolov8n-seg.pt"  # Default

        # Build the file name
        if not model_name.endswith(".pt"):
            if "-seg" not in model_name:
                model_name = f"{model_name}-seg"
            model_name = f"{model_name}.pt"

        return model_name

    def get_active_detect_model(self) -> str:
        """Get the path to the active detection model."""
        model_name = self.active_detect_combo.currentData()
        if not model_name:
            return "yolov8n.pt"
        if not model_name.endswith(".pt"):
            model_name = f"{model_name}.pt"
        return model_name

    def get_active_pose_model(self) -> str:
        """Get the path to the active pose model."""
        model_name = self.active_pose_combo.currentData()
        if not model_name:
            return "yolov8n-pose.pt"
        if not model_name.endswith(".pt"):
            if "-pose" not in model_name:
                model_name = f"{model_name}-pose"
            model_name = f"{model_name}.pt"
        return model_name

    def _check_model_exists(self, model_name: str, models_dir: str) -> bool:
        """Check whether the model exists on disk."""
        return self._model_asset_status(model_name, models_dir).is_ready

    def _model_asset_status(
        self,
        model_name: str,
        models_dir: str,
        *,
        validate_hash: bool = False,
    ) -> ModelAssetStatus:
        return yolo_model_status(
            model_name,
            models_dir=models_dir or YOLO_MODELS_DIR,
            validate_hash=validate_hash,
        )

    def _apply_model_asset_status_item(
        self,
        status_item: QTableWidgetItem,
        status: ModelAssetStatus,
    ) -> None:
        if status.status == "valid":
            status_item.setText(self.tr("Загружена"))
            status_item.setForeground(QColor("#4CAF50"))
        elif status.status == "missing":
            status_item.setText(self.tr("Не загружена"))
            status_item.setForeground(QColor("#999"))
        else:
            status_item.setText(self.tr("Ошибка"))
            status_item.setForeground(QColor("#F44336"))
        status_item.setToolTip(self._model_asset_status_tooltip(status))

    def _model_asset_status_tooltip(self, status: ModelAssetStatus) -> str:
        lines = [
            self.tr("Путь: {}").format(status.path),
            self.tr("Статус: {}").format(status.status),
        ]
        if status.expected_size_mb:
            lines.append(
                self.tr("Ожидаемый размер: {:.1f} MB").format(
                    status.expected_size_mb
                )
            )
        if status.actual_size_mb:
            lines.append(
                self.tr("Фактический размер: {:.1f} MB").format(
                    status.actual_size_mb
                )
            )
        if status.missing_files:
            lines.append(
                self.tr("Нет файлов: {}").format(", ".join(status.missing_files))
            )
        if status.broken_files:
            lines.append(
                self.tr("Повреждены: {}").format(", ".join(status.broken_files))
            )
        if status.verification_message:
            lines.append(status.verification_message)
        if status.repair_hint:
            lines.append(status.repair_hint)
        return "\n".join(lines)

    def _on_model_cell_entered(self, row: int, column: int):
        """Show a tooltip when hovering over a cell."""
        if row < 0 or row >= self.models_table.rowCount():
            return

        name_item = self.models_table.item(row, 0)
        if name_item:
            model_name = name_item.text()
            info = YOLO_MODELS_REGISTRY.get(model_name, {})

            # Build a detailed tooltip
            model_name_html = _html_text(model_name)
            tooltip = f"<h3 style='color:#2196F3;margin:0;'>{model_name_html}</h3>"
            tooltip += (
                f"<p style='color:#888;margin:4px 0;'>{_html_text(QCoreApplication.translate('VisionMessages', info.get('description', '')))}</p>"
            )
            tooltip += "<hr style='border:1px solid #444;'>"

            # Main characteristics in the table
            tooltip += "<table style='margin:4px 0;'>"
            tooltip += (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "<tr><td><b>Тип:</b></td><td>{html_text}</td></tr>",
                ).format(html_text=_html_text(info.get('type', 'N/A')))
            )
            tooltip += QCoreApplication.translate(
                "ApplicationMessages",
                "<tr><td><b>Размер:</b></td><td>{html_text} MB</td></tr>",
            ).format(html_text=_html_text(info.get('size_mb', 0)))
            tooltip += (
                f"<tr><td><b>RAM:</b></td><td>~{_html_text(info.get('ram_mb', 0))} MB</td></tr>"
            )
            tooltip += QCoreApplication.translate(
                "ApplicationMessages",
                "<tr><td><b>Параметры:</b></td><td>{html_text}</td></tr>",
            ).format(html_text=_html_text(info.get('params', 'N/A')))
            tooltip += f"<tr><td><b>mAP@0.5:</b></td><td>{_html_text(info.get('map50', 'N/A'))}%</td></tr>"
            tooltip += QCoreApplication.translate(
                "ApplicationMessages",
                "<tr><td><b>Скорость:</b></td><td>{html_text}</td></tr>",
            ).format(html_text=_html_text(info.get('speed', 'N/A')))
            tooltip += "</table>"

            # Add the category if there is one
            if info.get("category"):
                tooltip += QCoreApplication.translate(
                    "ApplicationMessages",
                    "<p style='color:#4CAF50;'><b>Категория:</b> {html_text}</p>",
                ).format(html_text=_html_text(info.get('category')))

            # Add the special type if there is one
            if info.get("special"):
                special = info.get("special")
                if special == "world":
                    tooltip += QCoreApplication.translate(
                        "ApplicationMessages",
                        "<p style='color:#FF9800;'><b>YOLO World</b> — zero-shot "
                        "детекция<br>",
                    )
                    tooltip += (
                        QCoreApplication.translate(
                            "ApplicationMessages",
                            "<i>Детектирует любые объекты по текстовому описанию!</i></p>",
                        )
                    )

            # Short excerpt from detailed_info if there is one
            if info.get("detailed_info"):
                detailed = info.get("detailed_info", "")
                # Take the first paragraph of the usage description
                start = detailed.find("\U0001F3AF ПРИМЕНЕНИЕ:")
                if start < 0:
                    start = detailed.find("ПРИМЕНЕНИЕ:")
                if start >= 0:
                    end = detailed.find("\n\n", start)
                    if end > start:
                        applications = _html_lines(detailed[start:end])
                        tooltip += f"<p style='font-size:smaller;color:#aaa;'>{applications}</p>"

            tooltip += QCoreApplication.translate(
                "ApplicationMessages",
                "<p style='color:#666;font-size:smaller;'><i>Двойной клик для полной "
                "справки</i></p>",
            )

            self.models_table.setToolTip(tooltip)

    def _on_model_double_clicked(self, row: int, column: int):
        """Show the full model help on double click."""
        if row < 0 or row >= self.models_table.rowCount():
            return

        name_item = self.models_table.item(row, 0)
        if not name_item:
            return

        model_name = name_item.text()
        info = YOLO_MODELS_REGISTRY.get(model_name, {})

        # Create a dialog with full information
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QDialogButtonBox
        from PySide6.QtCore import Qt

        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Справка: {}").format(model_name))
        dialog.setObjectName("yoloModelDetails")
        dialog.setMinimumSize(600, 500)
        dialog.resize(700, 600)

        layout = QVBoxLayout(dialog)

        # Text field with information
        text_edit = QTextEdit()
        text_edit.setReadOnly(True)

        palette = text_edit.palette()
        base_color = palette.color(QPalette.ColorRole.Base).name()
        alternate_color = palette.color(QPalette.ColorRole.AlternateBase).name()
        text_color = palette.color(QPalette.ColorRole.Text).name()
        mid_color = palette.color(QPalette.ColorRole.Mid).name()
        link_color = palette.color(QPalette.ColorRole.Link).name()

        # Build the HTML content
        html = QCoreApplication.translate(
            "ApplicationMessages",
            "\n        "
            "<style>\n            "
            "body {{ font-family: 'Segoe UI', Arial, sans-serif; background: {base_color}; "
            "color: {text_color}; }}\n            "
            "h1 {{ color: {link_color}; margin-bottom: 5px; }}\n            "
            "h2 {{ color: #4CAF50; margin-top: 20px; margin-bottom: 10px; }}\n            "
            ".badge {{ display: inline-block; padding: 3px 8px; border-radius: 4px; "
            "margin: 2px; }}\n            "
            ".type {{ background: #3f51b5; color: white; }}\n            "
            ".speed {{ background: #ff9800; color: black; }}\n            "
            ".size {{ background: #9c27b0; color: white; }}\n            "
            "table {{ border-collapse: collapse; width: 100%; margin: 10px 0; "
            "}}\n            "
            "th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid "
            "{mid_color}; }}\n            "
            "th {{ background: {alternate_color}; color: {link_color}; }}\n            "
            "pre {{ background: {alternate_color}; padding: 15px; border-radius: 8px; "
            "white-space: pre-wrap; }}\n        "
            "</style>\n        \n        "
            "<h1>{html_text}</h1>\n        "
            "<p><em>{html_text2}</em></p>\n        \n        "
            "<p>\n            "
            "<span class=\"badge type\">{html_text3}</span>\n            "
            "<span class=\"badge speed\">{html_text4}</span>\n            "
            "<span class=\"badge size\">{html_text5} MB</span>\n        "
            "</p>\n        \n        "
            "<h2>Характеристики</h2>\n        "
            "<table>\n            "
            "<tr><th>Параметр</th><th>Значение</th></tr>\n            "
            "<tr><td>Тип модели</td><td>{html_text6}</td></tr>\n            "
            "<tr><td>Размер файла</td><td>{html_text5} MB</td></tr>\n            "
            "<tr><td>Использование RAM</td><td>~{html_text7} MB</td></tr>\n            "
            "<tr><td>Количество параметров</td><td>{html_text8}</td></tr>\n            "
            "<tr><td>mAP@0.5 (точность)</td><td>{html_text9}%</td></tr>\n            "
            "<tr><td>Скорость</td><td>{html_text10}</td></tr>\n        "
            "</table>\n        ",
        ).format(
            base_color=base_color,
            text_color=text_color,
            link_color=link_color,
            mid_color=mid_color,
            alternate_color=alternate_color,
            html_text=_html_text(model_name),
            html_text2=_html_text(QCoreApplication.translate('VisionMessages', info.get('description', ''))),
            html_text3=_html_text(str(info.get('type', 'detect')).upper()),
            html_text4=_html_text(info.get('speed', '')),
            html_text5=_html_text(info.get('size_mb', 0)),
            html_text6=_html_text(info.get('type', 'detect')),
            html_text7=_html_text(info.get('ram_mb', 0)),
            html_text8=_html_text(info.get('params', 'N/A')),
            html_text9=_html_text(info.get('map50', 'N/A')),
            html_text10=_html_text(info.get('speed', 'N/A')),
        )

        # Add the category if there is one
        if info.get("category"):
            html += QCoreApplication.translate(
                "ApplicationMessages",
                "<p><b>Категория:</b> {html_text}</p>",
            ).format(html_text=_html_text(info.get('category')))

        # Add the special type
        if info.get("special") == "world":
            html += QCoreApplication.translate(
                "ApplicationMessages",
                "\n            "
                "<h2>YOLO World - Zero-Shot Detection</h2>\n            "
                "<p>Эта модель поддерживает <b>zero-shot детекцию</b> — "
                "возможность \n            "
                "находить объекты по текстовому описанию без дополнительного "
                "обучения!</p>\n            "
                "<p><b>Примеры использования:</b></p>\n            "
                "<ul>\n                "
                "<li>Поиск \"кнопка\", \"текстовое поле\", "
                "\"иконка\"</li>\n                "
                "<li>Поиск \"меню навигации\", \"строка поиска\"</li>\n                "
                "<li>Поиск любых UI элементов по описанию</li>\n            "
                "</ul>\n            ",
            )

        # Add detailed information if there is any
        if info.get("detailed_info"):
            detailed = info.get("detailed_info", "")
            html += QCoreApplication.translate(
                "ApplicationMessages",
                "<h2>Полное описание</h2><pre>{html_text}</pre>",
            ).format(html_text=_html_text(detailed))

        html += QCoreApplication.translate(
            "ApplicationMessages",
            "\n        "
            "<h2>Использование</h2>\n        "
            "<p>Для использования модели:</p>\n        "
            "<ol>\n            "
            "<li>Выберите модель в таблице</li>\n            "
            "<li>Нажмите <b>\"Загрузить\"</b> для скачивания</li>\n            "
            "<li>Выберите модель как активную в соответствующем "
            "комбобоксе</li>\n            "
            "<li>Используйте при обработке (операции Seg-YOLO или Det-YOLO)</li>\n        "
            "</ol>\n        ",
        )

        text_edit.setHtml(html)
        layout.addWidget(text_edit)

        # Buttons
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        show_non_blocking_dialog(dialog, owner=self)

    def refresh_models_status(self):
        """Update the model download status."""
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        for i in range(self.models_table.rowCount()):
            if self.models_table.isRowHidden(i):
                continue
            name_item = self.models_table.item(i, 0)
            if name_item:
                model_name = name_item.text()

                status_item = self.models_table.item(i, 5)
                if status_item:
                    self._apply_model_asset_status_item(
                        status_item,
                        self._model_asset_status(model_name, models_dir),
                    )

    def verify_selected_model_hashes(self):
        rows = sorted({item.row() for item in self.models_table.selectedItems()})
        if not rows:
            notifications.information(
                self,
                self.tr("Проверка моделей"),
                self.tr("Выберите одну или несколько моделей для SHA-проверки."),
            )
            return

        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
        checked = 0
        verified = 0
        broken = 0
        persist_failed = 0
        messages = []
        for row in rows:
            name_item = self.models_table.item(row, 0)
            status_item = self.models_table.item(row, 5)
            if name_item is None or status_item is None:
                continue
            model_name = name_item.text()
            status = yolo_model_status(
                model_name,
                models_dir=models_dir,
                validate_hash=True,
            )
            if not persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="YoloModelsTab.verify_selected",
                asset_label=model_name,
                log=logger,
            ):
                persist_failed += 1
            self._apply_model_asset_status_item(status_item, status)
            checked += 1
            if status.verified:
                verified += 1
            if status.status == "broken":
                broken += 1
            if status.verification_message:
                messages.append(f"{model_name}: {status.verification_message}")

        title = self.tr("Проверка моделей")
        summary = self.tr("Проверено: {checked}; SHA подтверждено: {verified}.").format(
            checked=checked,
            verified=verified,
        )
        if persist_failed:
            messages.append(
                self.tr(
                    "Не удалось сохранить состояние проверки для моделей: {count}."
                ).format(count=persist_failed)
            )
        if broken or persist_failed:
            notifications.warning(
                self,
                title,
                summary + "\n\n" + "\n".join(messages[:8]),
            )
        else:
            notifications.information(
                self,
                title,
                summary + ("\n\n" + "\n".join(messages[:8]) if messages else ""),
            )

    def _filter_models_table(self, *args):
        """Filtering the table by search and type."""
        search_text = self.search_edit.text().lower()
        filter_type = self.filter_combo.currentText()

        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            type_item = self.models_table.item(i, 1)

            if not name_item or not type_item:
                continue

            model_name = name_item.text().lower()
            model_type = type_item.text()

            # Check the search
            search_match = search_text in model_name if search_text else True

            # Check the type filter
            if filter_type in ["Все", self.tr("Все")]:
                type_match = True
            else:
                type_match = model_type == filter_type

            # Show/hide the row
            self.models_table.setRowHidden(i, not (search_match and type_match))

    def _sort_models_table(self, sort_option: str):
        """Table sorting."""
        self.models_table.setSortingEnabled(True)

        if "имени" in sort_option.lower() or "name" in sort_option.lower():
            self.models_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        elif "размеру ↑" in sort_option or "size ↑" in sort_option.lower():
            self.models_table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
        elif "размеру ↓" in sort_option or "size ↓" in sort_option.lower():
            self.models_table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        elif "RAM ↑" in sort_option:
            self.models_table.sortByColumn(3, Qt.SortOrder.AscendingOrder)
        elif "RAM ↓" in sort_option:
            self.models_table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        elif "скорости" in sort_option.lower() or "speed" in sort_option.lower():
            self.models_table.sortByColumn(4, Qt.SortOrder.AscendingOrder)

        self.models_table.setSortingEnabled(False)

    def on_delete_model_clicked(self):
        """Delete a downloaded model from disk."""
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            notifications.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для удаления"),
            )
            return

        # Confirmation
        reply = QMessageBox.question(
            self,
            self.tr("Удалить модель?"),
            self.tr("Вы уверены, что хотите удалить {} модель(ей) с диска?").format(
                len(selected_rows)
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted_count = 0
        delete_failed = 0
        persist_failed = 0
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        for row in selected_rows:
            name_item = self.models_table.item(row, 0)
            if not name_item:
                continue

            model_name = name_item.text()

            # Delete through the manager
            if self._model_manager.delete_model(model_name):
                deleted_count += 1
                status = self._model_asset_status(
                    model_name,
                    models_dir,
                    validate_hash=True,
                )
                if not persist_model_asset_verification_status(
                    self.settings_manager,
                    status,
                    context="YoloModelsTab.delete_model",
                    asset_label=model_name,
                    log=logger,
                ):
                    persist_failed += 1
            else:
                delete_failed += 1

        # Update the status
        self.refresh_models_status()

        message = self.tr("Удалено моделей: {}").format(deleted_count)
        if delete_failed:
            message = message + "\n" + self.tr(
                "Не удалось удалить моделей: {}"
            ).format(delete_failed)
        if persist_failed:
            message = message + "\n" + self.tr(
                "Не удалось сохранить состояние проверки для моделей: {}."
            ).format(persist_failed)
        box_method = (
            notifications.warning
            if delete_failed or persist_failed
            else notifications.information
        )
        box_method(
            self,
            self.tr("Удаление завершено"),
            message,
        )

    def on_import_model_clicked(self):
        """Import a custom model."""
        from PySide6.QtWidgets import QInputDialog

        # Choose a file
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите модель YOLO"),
            "",
            self.tr("Модели PyTorch (*.pt);;Все файлы (*)"),
        )

        if not file_path:
            return

        # Get the model name
        default_name = os.path.splitext(os.path.basename(file_path))[0]
        model_name, ok = QInputDialog.getText(
            self,
            self.tr("Имя модели"),
            self.tr("Введите имя для модели:"),
            text=default_name,
        )

        if not ok or not model_name:
            return

        # Determine the model type
        model_types = ["detect", "segment", "pose"]
        model_type, ok = QInputDialog.getItem(
            self,
            self.tr("Тип модели"),
            self.tr("Выберите тип модели:"),
            model_types,
            1 if "-seg" in model_name else (2 if "-pose" in model_name else 0),
        )

        if not ok:
            return

        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
        try:
            self._model_manager.models_dir = models_dir
            dest_path = self._model_manager.import_custom_model(
                file_path, model_name, model_type=model_type
            )
            model_name = os.path.splitext(os.path.basename(dest_path))[0]

            # Add to the registry (temporarily, at runtime)
            file_size = os.path.getsize(dest_path) / (1024 * 1024)  # MB
            YOLO_MODELS_REGISTRY.setdefault(model_name, {
                "type": model_type,
                "size_mb": round(file_size, 1),
                "ram_mb": int(file_size * 15),  # Approximate estimate
                "params": "Custom",
                "map50": "N/A",
                "speed": "Custom",
                "description": QCoreApplication.translate(
                    "ApplicationMessages",
                    "Импортированная модель из {basename}",
                ).format(basename=os.path.basename(file_path)),
            })

            # Update the table
            self.populate_models_table()
            status = self._model_asset_status(
                model_name,
                models_dir,
                validate_hash=True,
            )
            persisted = persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="YoloModelsTab.import_model",
                asset_label=model_name,
                log=logger,
            )

            message = self.tr("Модель '{}' успешно импортирована в {}").format(
                model_name, dest_path
            )
            if status.verification_message:
                message = message + "\n" + status.verification_message
            if not persisted:
                message = message + "\n" + self.tr(
                    "Не удалось сохранить состояние проверки модели."
                )
            box_method = (
                notifications.warning
                if status.status == "broken" or not persisted
                else notifications.information
            )
            box_method(
                self,
                self.tr("Импорт завершён"),
                message,
            )

        except Exception as e:
            logger.error(f"Import error: {e}")
            notifications.critical(
                self,
                self.tr("Ошибка импорта"),
                self.tr("Не удалось импортировать модель: {}").format(e),
            )

    def on_show_path_clicked(self):
        """Show the path to the selected model."""
        from PySide6.QtWidgets import QMessageBox

        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            notifications.information(
                self, self.tr("Выберите модель"), self.tr("Выберите модель из списка")
            )
            return

        row = list(selected_rows)[0]
        name_item = self.models_table.item(row, 0)
        if not name_item:
            return

        model_name = name_item.text()
        model_path = self._get_model_full_path(model_name)

        if model_path:
            # Show the path and offer to open the folder
            reply = QMessageBox.question(
                self,
                self.tr("Путь к модели"),
                self.tr("Модель: {}\n\nПуть: {}\n\nОткрыть папку?").format(
                    model_name, model_path
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )

            if reply == QMessageBox.StandardButton.Yes:
                # Open the folder in the file explorer
                folder = os.path.dirname(model_path)
                if sys.platform == "win32":
                    subprocess.run(["explorer", "/select,", model_path])
                elif sys.platform == "darwin":
                    subprocess.run(["open", "-R", model_path])
                else:
                    subprocess.run(["xdg-open", folder])
        else:
            notifications.information(
                self,
                self.tr("Модель не найдена"),
                self.tr("Модель '{}' не загружена на диск").format(model_name),
            )

    def _get_model_full_path(self, model_name: str) -> str:
        """Get the full path to the model on disk."""
        return self._model_manager.get_model_path(model_name) or ""

    def load_config(self, config_data):
        """Loading settings from the configuration.

        Args:
            config_data: Dictionary with settings
        """
        try:
            _ = config_data
            self._load_settings_from_manager()
            logger.debug("YOLO settings loaded from the settings")
        except Exception as e:
            logger.error(f"Error while loading YOLO settings: {str(e)}", exc_info=True)

    def get_config(self):
        """Getting the current settings.

        Returns:
            dict: Dictionary with settings
        """
        self._sync_yolo_settings_to_manager()
        return self._view_model.to_legacy_config_dict()

    def retranslate_ui(self):
        """Updating translations of interface elements"""
        # Main settings
        self.main_group.setTitle(self.tr("Основные настройки моделей YOLO"))
        self.gpu_label.setText(self.tr("Использовать GPU:"))
        self.models_dir_label.setText(self.tr("Директория для моделей:"))
        set_compact_icon(self.models_dir_button, self.tr("Выбрать папку моделей YOLO"), glyph='folder-open')
        self.autoload_label.setText(self.tr("Автозагрузка моделей:"))
        self.ml_runtime_group.setTitle(self.tr("ML runtime"))
        set_compact_icon(self.ml_runtime_refresh_button, self.tr("Проверить runtime"), glyph='refresh',
                         tooltip=self.tr("Обновить состояние ml.runtime в общем менеджере"))
        set_compact_icon(
            self.refresh_status_button, self.tr("Обновить статус"), glyph="refresh",
            tooltip=self.tr("Перепроверить наличие моделей на диске"),
        )
        self.ml_runtime_open_button.setText(self.tr("Зависимости..."))
        self.ml_runtime_open_button.setToolTip(
            self.tr("Открыть ML-блок в общем менеджере зависимостей")
        )
        set_compact_icon(self.verify_hash_button, self.tr("Проверить SHA"), glyph='shield-check',
                         tooltip=self.tr("Явно проверить SHA-256 выбранных моделей, если pin известен"))
        self._update_ml_runtime_dependency_status_label()

        # Model list
        self.models_group.setTitle(self.tr("Список моделей"))
        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Название"),
                self.tr("Тип"),
                self.tr("Размер"),
                self.tr("RAM"),
                self.tr("Скорость"),
                self.tr("Статус"),
            ]
        )
        self.add_model_button.setText(self.tr("Добавить модель"))
        self.remove_model_button.setText(self.tr("Удалить модель"))
        set_compact_icon(self.download_model_button, self.tr("Загрузить выбранную"), glyph='download',
                         tooltip=self.tr("Загрузить выбранную модель YOLO с сервера Ultralytics"))

        
