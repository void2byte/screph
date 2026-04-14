"""
Вкладка настроек моделей OmniParser

GUI для управления моделями OmniParser V2.
Логика управления моделями вынесена в vision.omniparser.

Документация: см. vision/cv_algorithms/OMNIPARSER.md
"""

import os
import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor

from gui.base_tab import BaseTab

from settings_modules.settings_manager import SettingsManager

from vision.omniparser import (
    OmniParserModelManager,
    ModelDownloadWorker,
    MODELS_REGISTRY,
    get_recommended_models,
)

logger = logging.getLogger(__name__)


class OmniParserModelsTab(BaseTab):
    """Вкладка настроек моделей OmniParser"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.settings_manager = SettingsManager.instance()
        self._model_manager = OmniParserModelManager()
        self._download_worker = None
        self.setup_ui()

    def setup_ui(self):
        self.layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        self.info_group = QGroupBox(self.tr("О модуле OmniParser"))
        info_layout = QVBoxLayout()

        info_text = QLabel(
            self.tr(
                "OmniParser V2 — модуль от Microsoft для детекции UI элементов на скриншотах.\n"
                "Определяет кнопки, иконки, поля ввода и другие интерактивные элементы.\n"
                "Поддерживает генерацию текстовых описаний (captioning)."
            )
        )
        info_text.setWordWrap(True)
        info_text.setStyleSheet("color: #888; padding: 5px;")
        info_layout.addWidget(info_text)

        docs_layout = QHBoxLayout()
        docs_label = QLabel(self.tr("Документация:"))
        self.docs_link = QPushButton("📖 OMNIPARSER.md")
        self.docs_link.setFlat(True)
        self.docs_link.setStyleSheet("color: #2196F3; text-decoration: underline;")
        self.docs_link.clicked.connect(self._open_documentation)
        docs_layout.addWidget(docs_label)
        docs_layout.addWidget(self.docs_link)
        docs_layout.addStretch()
        info_layout.addLayout(docs_layout)

        self.info_group.setLayout(info_layout)

        self.main_group = QGroupBox(self.tr("Основные настройки"))
        main_layout = QVBoxLayout()

        models_dir_layout = QHBoxLayout()
        self.models_dir_label = QLabel(self.tr("Директория для моделей:"))
        self.models_dir_edit = QLineEdit(self._model_manager.models_dir)
        self.models_dir_button = QPushButton(self.tr("Обзор..."))
        models_dir_layout.addWidget(self.models_dir_label)
        models_dir_layout.addWidget(self.models_dir_edit, 1)
        models_dir_layout.addWidget(self.models_dir_button)
        main_layout.addLayout(models_dir_layout)

        gpu_layout = QHBoxLayout()
        self.gpu_label = QLabel(self.tr("Использовать GPU:"))
        self.gpu_checkbox = QCheckBox()
        self.gpu_checkbox.setToolTip(
            self.tr("Использовать CUDA для ускорения инференса (требуется NVIDIA GPU)")
        )
        gpu_layout.addWidget(self.gpu_label)
        gpu_layout.addWidget(self.gpu_checkbox)
        gpu_layout.addStretch()
        main_layout.addLayout(gpu_layout)

        self.main_group.setLayout(main_layout)

        self.models_group = QGroupBox(self.tr("Модели OmniParser"))
        models_layout = QVBoxLayout()

        self.models_table = QTableWidget()
        self.models_table.setColumnCount(5)
        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Модель"),
                self.tr("Версия"),
                self.tr("Размер"),
                self.tr("RAM"),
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
        self.models_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.models_table.setMinimumHeight(200)

        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setTextVisible(True)
        self.download_progress.setFormat(self.tr("Загрузка: %p%"))

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #888;")

        self.bulk_download_hint = QLabel(
            self.tr(
                "Выделите одну или несколько моделей в таблице и нажмите «Скачать выбранные»"
            )
        )
        self.bulk_download_hint.setStyleSheet("color: #888;")
        self.bulk_download_hint.setWordWrap(True)

        buttons_layout = QHBoxLayout()

        self.download_selected_button = QPushButton(self.tr("⬇ Скачать выбранные"))
        self.download_selected_button.setToolTip(
            self.tr("Загрузить одну или несколько выбранных моделей")
        )

        self.delete_button = QPushButton(self.tr("🗑 Удалить"))
        self.delete_button.setToolTip(self.tr("Удалить выбранную модель с диска"))

        self.refresh_button = QPushButton(self.tr("🔄 Обновить"))
        self.refresh_button.setToolTip(
            self.tr("Перепроверить наличие моделей на диске")
        )

        buttons_layout.addWidget(self.download_selected_button)
        buttons_layout.addWidget(self.delete_button)
        buttons_layout.addWidget(self.refresh_button)

        buttons_layout2 = QHBoxLayout()
        self.open_folder_button = QPushButton(self.tr("📂 Открыть папку моделей"))
        self.open_folder_button.setToolTip(
            self.tr("Открыть папку с моделями в проводнике")
        )
        buttons_layout2.addWidget(self.open_folder_button)
        buttons_layout2.addStretch()

        models_layout.addWidget(self.models_table)
        models_layout.addWidget(self.download_progress)
        models_layout.addWidget(self.status_label)
        models_layout.addWidget(self.bulk_download_hint)
        models_layout.addLayout(buttons_layout)
        models_layout.addLayout(buttons_layout2)

        self.models_group.setLayout(models_layout)

        self.system_group = QGroupBox(self.tr("Системная информация"))
        system_layout = QVBoxLayout()

        cuda_layout = QHBoxLayout()
        self.cuda_label = QLabel(self.tr("CUDA доступна:"))
        self.cuda_status_label = QLabel()
        self._update_cuda_status()
        cuda_layout.addWidget(self.cuda_label)
        cuda_layout.addWidget(self.cuda_status_label)
        cuda_layout.addStretch()
        system_layout.addLayout(cuda_layout)

        pytorch_layout = QHBoxLayout()
        self.pytorch_label = QLabel(self.tr("PyTorch:"))
        self.pytorch_version_label = QLabel()
        self._update_pytorch_version()
        pytorch_layout.addWidget(self.pytorch_label)
        pytorch_layout.addWidget(self.pytorch_version_label)
        pytorch_layout.addStretch()
        system_layout.addLayout(pytorch_layout)

        self.system_group.setLayout(system_layout)

        content_layout.addWidget(self.info_group)
        content_layout.addWidget(self.main_group)
        content_layout.addWidget(self.models_group)
        content_layout.addWidget(self.system_group)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        self.populate_models_table()
        self.connect_signals()
        self.retranslate_ui()

    def connect_signals(self):
        self.models_dir_button.clicked.connect(self._on_models_dir_button_clicked)
        self.models_dir_edit.editingFinished.connect(self._save_settings)
        self.gpu_checkbox.toggled.connect(self._save_settings)
        self.download_selected_button.clicked.connect(self._on_download_selected_clicked)
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.refresh_button.clicked.connect(self.refresh_models_status)
        self.open_folder_button.clicked.connect(self._on_open_folder_clicked)

    def populate_models_table(self):
        self.models_table.setRowCount(0)

        for i, (model_id, info) in enumerate(MODELS_REGISTRY.items()):
            self.models_table.insertRow(i)

            name_item = QTableWidgetItem(info.name)
            name_item.setToolTip(info.description)
            name_item.setData(Qt.ItemDataRole.UserRole, model_id)
            self.models_table.setItem(i, 0, name_item)

            version_item = QTableWidgetItem(info.version)
            self.models_table.setItem(i, 1, version_item)

            size_mb = info.size_mb
            if size_mb >= 1000:
                size_text = f"{size_mb/1000:.1f} GB"
            else:
                size_text = f"{size_mb:.0f} MB"
            size_item = QTableWidgetItem(size_text)
            self.models_table.setItem(i, 2, size_item)

            ram_mb = info.ram_mb
            if ram_mb >= 1000:
                ram_text = f"~{ram_mb/1000:.1f} GB"
            else:
                ram_text = f"~{ram_mb} MB"
            ram_item = QTableWidgetItem(ram_text)
            self.models_table.setItem(i, 3, ram_item)

            is_loaded = self._model_manager.check_model_exists(model_id)
            status_item = QTableWidgetItem(
                self.tr("✅ Загружена") if is_loaded else self.tr("⬇ Не загружена")
            )
            status_item.setForeground(QColor("#4CAF50" if is_loaded else "#999"))
            self.models_table.setItem(i, 4, status_item)

    def refresh_models_status(self):
        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            if name_item:
                model_id = name_item.data(Qt.ItemDataRole.UserRole)
                is_loaded = self._model_manager.check_model_exists(model_id)
                status_item = self.models_table.item(i, 4)
                if status_item:
                    status_item.setText(
                        self.tr("✅ Загружена") if is_loaded else self.tr("⬇ Не загружена")
                    )
                    status_item.setForeground(QColor("#4CAF50" if is_loaded else "#999"))

        self.status_label.setText(self.tr("Статус моделей обновлён"))
        QTimer.singleShot(3000, lambda: self.status_label.setText(""))

    def _on_models_dir_button_clicked(self):
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите директорию для моделей")
        )
        if directory:
            self.models_dir_edit.setText(directory)
            self._model_manager.models_dir = directory
            self._save_settings()
            self.refresh_models_status()

    def _on_download_selected_clicked(self):
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            QMessageBox.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для загрузки"),
            )
            return

        models = []
        for row in selected_rows:
            name_item = self.models_table.item(row, 0)
            if name_item:
                model_id = name_item.data(Qt.ItemDataRole.UserRole)
                if model_id:
                    models.append(model_id)

        self._start_download(models)

    def _start_download(self, model_ids: list):
        if not model_ids:
            return

        if self._download_worker is not None:
            QMessageBox.warning(
                self,
                self.tr("Загрузка в процессе"),
                self.tr("Дождитесь завершения текущей загрузки"),
            )
            return

        self.download_progress.setVisible(True)
        self.download_progress.setValue(0)
        self.download_progress.setFormat(self.tr("Подготовка к загрузке..."))

        self.download_selected_button.setEnabled(False)
        self.delete_button.setEnabled(False)

        self._download_worker = ModelDownloadWorker(model_ids, self._model_manager.models_dir)
        self._download_worker.model_started.connect(
            lambda mk: self.download_progress.setFormat(self.tr(f"Загрузка {mk}..."))
        )
        self._download_worker.model_progress.connect(self._on_download_progress)
        self._download_worker.model_finished.connect(self._on_model_downloaded)
        self._download_worker.all_finished.connect(self._on_download_finished)

        self._download_worker.start()

    def _on_download_progress(self, model_key: str, percent: float):
        self.download_progress.setValue(int(percent))

    def _on_model_downloaded(self, model_id: str, success: bool, error_msg: str):
        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            if name_item and name_item.data(Qt.ItemDataRole.UserRole) == model_id:
                status_item = self.models_table.item(i, 4)
                if status_item:
                    if success:
                        status_item.setText(self.tr("✅ Загружена"))
                        status_item.setForeground(QColor("#4CAF50"))
                    else:
                        status_item.setText(self.tr("❌ Ошибка"))
                        status_item.setForeground(QColor("#F44336"))
                break

        if not success and error_msg:
            logger.warning(f"Ошибка загрузки {model_id}: {error_msg}")

    def _on_download_finished(self, success_count: int, fail_count: int):
        self.download_progress.setValue(100)
        self.download_progress.setFormat(self.tr("Загрузка завершена!"))

        QTimer.singleShot(2000, lambda: self.download_progress.setVisible(False))

        self.download_selected_button.setEnabled(True)
        self.delete_button.setEnabled(True)

        self._download_worker = None

        if fail_count == 0:
            QMessageBox.information(
                self,
                self.tr("Загрузка завершена"),
                self.tr(f"Успешно загружено моделей: {success_count}"),
            )
        else:
            QMessageBox.warning(
                self,
                self.tr("Загрузка завершена"),
                self.tr(f"Загружено: {success_count}, ошибок: {fail_count}"),
            )

    def _on_download_error(self, error_msg: str):
        self.download_progress.setVisible(False)
        self.download_selected_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        self._download_worker = None

        QMessageBox.warning(
            self,
            self.tr("Ошибка загрузки"),
            self.tr(f"Произошла ошибка при загрузке:\n{error_msg}"),
        )

    def _on_delete_clicked(self):
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            QMessageBox.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для удаления"),
            )
            return

        reply = QMessageBox.question(
            self,
            self.tr("Подтверждение удаления"),
            self.tr("Вы уверены, что хотите удалить выбранные модели?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted = 0
        for row in selected_rows:
            name_item = self.models_table.item(row, 0)
            if name_item:
                model_id = name_item.data(Qt.ItemDataRole.UserRole)
                if self._model_manager.delete_model(model_id):
                    deleted += 1

        self.refresh_models_status()

        if deleted > 0:
            QMessageBox.information(
                self,
                self.tr("Удаление завершено"),
                self.tr(f"Удалено моделей: {deleted}"),
            )

    def _on_open_folder_clicked(self):
        import subprocess
        import sys

        folder = self._model_manager.models_dir
        if not os.path.exists(folder):
            os.makedirs(folder, exist_ok=True)

        if sys.platform == "win32":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.run(["open", folder])
        else:
            subprocess.run(["xdg-open", folder])

    def _open_documentation(self):
        import subprocess
        import sys

        doc_path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "..",
            "vision",
            "cv_algorithms",
            "OMNIPARSER.md",
        )
        doc_path = os.path.normpath(doc_path)

        if os.path.exists(doc_path):
            if sys.platform == "win32":
                os.startfile(doc_path)
            elif sys.platform == "darwin":
                subprocess.run(["open", doc_path])
            else:
                subprocess.run(["xdg-open", doc_path])
        else:
            QMessageBox.warning(
                self,
                self.tr("Файл не найден"),
                self.tr(f"Файл документации не найден:\n{doc_path}"),
            )

    def _update_cuda_status(self):
        try:
            import torch

            if torch.cuda.is_available():
                device_name = torch.cuda.get_device_name(0)
                self.cuda_status_label.setText(f"✅ {device_name}")
                self.cuda_status_label.setStyleSheet("color: #4CAF50;")
            else:
                self.cuda_status_label.setText("❌ Недоступна (CPU режим)")
                self.cuda_status_label.setStyleSheet("color: #F44336;")
        except ImportError:
            self.cuda_status_label.setText("❌ PyTorch не установлен")
            self.cuda_status_label.setStyleSheet("color: #F44336;")

    def _update_pytorch_version(self):
        try:
            import torch

            self.pytorch_version_label.setText(f"v{torch.__version__}")
            self.pytorch_version_label.setStyleSheet("color: #666;")
        except ImportError:
            self.pytorch_version_label.setText("Не установлен")
            self.pytorch_version_label.setStyleSheet("color: #F44336;")

    def is_gpu_enabled(self) -> bool:
        return self.gpu_checkbox.isChecked()

    def are_models_ready(self) -> bool:
        recommended = get_recommended_models()
        for model_id in recommended:
            if not self._model_manager.check_model_exists(model_id):
                return False
        return True

    def get_config(self) -> dict:
        return {
            "models_dir": self.models_dir_edit.text(),
            "gpu_enabled": self.gpu_checkbox.isChecked(),
        }

    def set_config(self, config: dict):
        if "gpu_enabled" in config:
            self.gpu_checkbox.setChecked(config["gpu_enabled"])

        self.refresh_models_status()

    def load_settings(self):
        models_dir = self.settings_manager.get_setting(
            "omniparser.models_dir", self._model_manager.models_dir, expected_type=str
        )
        gpu_enabled = self.settings_manager.get_setting(
            "omniparser.gpu_enabled", False, expected_type=bool
        )
        self.set_config(
            {
                "models_dir": models_dir,
                "gpu_enabled": gpu_enabled,
            }
        )

    def _save_settings(self, *args):
        self.settings_manager.set_setting(
            "omniparser.models_dir", self.models_dir_edit.text().strip()
        )
        self.settings_manager.set_setting(
            "omniparser.gpu_enabled", self.gpu_checkbox.isChecked()
        )

    def retranslate_ui(self):
        self.info_group.setTitle(self.tr("О модуле OmniParser"))
        self.main_group.setTitle(self.tr("Основные настройки"))
        self.models_group.setTitle(self.tr("Модели OmniParser"))
        self.system_group.setTitle(self.tr("Системная информация"))

        self.models_dir_label.setText(self.tr("Директория для моделей:"))
        self.models_dir_button.setText(self.tr("Обзор..."))
        self.gpu_label.setText(self.tr("Использовать GPU:"))
        self.cuda_label.setText(self.tr("CUDA доступна:"))
        self.pytorch_label.setText(self.tr("PyTorch:"))

        self.download_selected_button.setText(self.tr("⬇ Скачать выбранные"))
        self.delete_button.setText(self.tr("🗑 Удалить"))
        self.refresh_button.setText(self.tr("🔄 Обновить"))
        self.open_folder_button.setText(self.tr("📂 Открыть папку моделей"))
        self.bulk_download_hint.setText(
            self.tr("Выделите одну или несколько моделей в таблице и нажмите «Скачать выбранные»")
        )

        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Модель"),
                self.tr("Версия"),
                self.tr("Размер"),
                self.tr("RAM"),
                self.tr("Статус"),
            ]
        )
