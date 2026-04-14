import logging
import os
import shutil
from typing import Dict

from PySide6.QtCore import Qt, Signal, QThread, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QMessageBox,
    QScrollArea,
    QFormLayout,
    QCheckBox,
    QComboBox,
    QProgressDialog,
)

from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)


class _SamModelLoadThread(QThread):
    finished = Signal(str, bool, str)

    def __init__(self, backend_name: str, parent=None):
        super().__init__(parent)
        self.backend_name = backend_name

    def run(self):
        try:
            from vision.sam.sam_inference import get_backend

            backend = get_backend(self.backend_name)
            backend._ensure_loaded()
            self.finished.emit(self.backend_name, True, "")
        except Exception as e:
            self.finished.emit(self.backend_name, False, str(e))


class _SamModelProvisionThread(QThread):
    finished = Signal(str, bool, str, str)

    def __init__(self, backend_name: str, parent=None):
        super().__init__(parent)
        self.backend_name = backend_name

    def run(self):
        try:
            from vision.sam.sam_inference import provision_sam_checkpoint

            checkpoint = provision_sam_checkpoint(self.backend_name)
            self.finished.emit(self.backend_name, True, str(checkpoint), "")
        except Exception as e:
            self.finished.emit(self.backend_name, False, "", str(e))


class SamModelsTab(QWidget):
    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._sam_loader_thread = None
        self._sam_provision_thread = None
        self._sam_models = {
            "SAM-Mobile": {
                "backend": "mobile_sam",
                "setting_key": "sam.mobile.checkpoint",
                "default_filename": "mobile_sam.pt",
            },
            "SAM-Fast": {
                "backend": "fast_sam",
                "setting_key": "sam.fast.checkpoint",
                "default_filename": "FastSAM-s.pt",
            },
            "SAM-Efficient": {
                "backend": "efficient_sam",
                "setting_key": "sam.efficient.checkpoint",
                "default_filename": "efficient_sam_vits.pt",
            },
        }
        self._setup_ui()
        self._connect_signals()
        self.load_settings()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        self._create_sam_storage_group()
        self._create_sam_models_group()

        self.content_layout.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll)

    def _create_sam_storage_group(self):
        group = QGroupBox(self.tr("Хранилище моделей"))
        self.sam_storage_group = group
        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.sam_models_dir_label = QLabel(self.tr("Папка моделей SAM:"))
        dir_row = QHBoxLayout()
        self.sam_models_dir_edit = QLineEdit()
        self.sam_models_dir_btn = QPushButton(self.tr("Обзор..."))
        dir_row.addWidget(self.sam_models_dir_edit)
        dir_row.addWidget(self.sam_models_dir_btn)
        layout.addRow(self.sam_models_dir_label, dir_row)

        self.sam_default_backend_label = QLabel(self.tr("SAM по умолчанию:"))
        self.sam_default_backend_combo = QComboBox()
        for name in self._sam_models.keys():
            self.sam_default_backend_combo.addItem(name, name)
        layout.addRow(self.sam_default_backend_label, self.sam_default_backend_combo)

        self.sam_autoload_chk = QCheckBox(self.tr("Автозагрузка при выборе SAM режима"))
        layout.addRow("", self.sam_autoload_chk)

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _create_sam_models_group(self):
        group = QGroupBox(self.tr("Модели SAM"))
        self.sam_models_group = group
        layout = QVBoxLayout()
        self.sam_models_widgets: Dict[str, Dict[str, QWidget]] = {}

        for model_name in self._sam_models.keys():
            row_group = QGroupBox(model_name)
            row_layout = QFormLayout()
            row_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

            path_label = QLabel(self.tr("Файл модели:"))
            path_row = QHBoxLayout()
            path_edit = QLineEdit()
            browse_btn = QPushButton(self.tr("Обзор..."))
            download_btn = QPushButton(self.tr("Загрузить"))
            remove_btn = QPushButton(self.tr("Удалить"))
            path_row.addWidget(path_edit)
            path_row.addWidget(browse_btn)
            path_row.addWidget(download_btn)
            path_row.addWidget(remove_btn)
            row_layout.addRow(path_label, path_row)

            status_label = QLabel("")
            row_layout.addRow(QLabel(self.tr("Статус:")), status_label)

            test_btn = QPushButton(self.tr("Проверить загрузку"))
            row_layout.addRow("", test_btn)

            row_group.setLayout(row_layout)
            layout.addWidget(row_group)

            self.sam_models_widgets[model_name] = {
                "path_edit": path_edit,
                "browse_btn": browse_btn,
                "download_btn": download_btn,
                "remove_btn": remove_btn,
                "status_label": status_label,
                "test_btn": test_btn,
            }

        group.setLayout(layout)
        self.content_layout.addWidget(group)

    def _connect_signals(self):
        self.sam_models_dir_btn.clicked.connect(self._on_pick_sam_models_dir)
        self.sam_models_dir_edit.editingFinished.connect(self._save_sam_settings)
        self.sam_default_backend_combo.currentIndexChanged.connect(
            self._save_sam_settings
        )
        self.sam_autoload_chk.toggled.connect(self._save_sam_settings)

        for model_name, widgets in self.sam_models_widgets.items():
            widgets["browse_btn"].clicked.connect(
                lambda *args, name=model_name: self._on_browse_sam_model(name)
            )
            widgets["download_btn"].clicked.connect(
                lambda *args, name=model_name: self._on_download_sam_model(name)
            )
            widgets["remove_btn"].clicked.connect(
                lambda *args, name=model_name: self._on_remove_sam_model(name)
            )
            widgets["test_btn"].clicked.connect(
                lambda *args, name=model_name: self._on_test_sam_model(name)
            )
            widgets["path_edit"].editingFinished.connect(self._save_sam_settings)

    def load_settings(self):
        self._update_sam_download_buttons()
        if not self.settings_manager:
            return

        try:
            models_dir = self.settings_manager.get_setting(
                "sam.models_dir",
                self._get_default_sam_models_dir(),
                expected_type=str,
            )
            self.sam_models_dir_edit.setText(str(models_dir))

            default_backend = self.settings_manager.get_setting(
                "sam.default_backend", "SAM-Efficient", expected_type=str
            )
            idx = self.sam_default_backend_combo.findData(default_backend)
            if idx >= 0:
                self.sam_default_backend_combo.setCurrentIndex(idx)

            self.sam_autoload_chk.setChecked(
                self.settings_manager.get_setting(
                    "sam.autoload", True, expected_type=bool
                )
            )

            for model_name, meta in self._sam_models.items():
                path = self.settings_manager.get_setting(
                    meta["setting_key"], "", expected_type=str
                )
                self.sam_models_widgets[model_name]["path_edit"].setText(str(path))
                self._update_sam_model_status(model_name)
        except Exception as e:
            logger.error(f"Error loading SAM settings: {e}")

    def _save_sam_settings(self, *args):
        if not self.settings_manager:
            return

        try:
            self.settings_manager.set_setting(
                "sam.models_dir", self.sam_models_dir_edit.text().strip()
            )
            self.settings_manager.set_setting(
                "sam.default_backend",
                self.sam_default_backend_combo.currentData(),
            )
            self.settings_manager.set_setting(
                "sam.autoload", self.sam_autoload_chk.isChecked()
            )

            for model_name, meta in self._sam_models.items():
                path = self.sam_models_widgets[model_name]["path_edit"].text().strip()
                self.settings_manager.set_setting(meta["setting_key"], path)
                self._update_sam_model_status(model_name)
        except Exception as e:
            logger.error(f"Error saving SAM settings: {e}")

    def _get_default_sam_models_dir(self) -> str:
        return os.fspath(get_runtime_file("ml_models", "sam"))

    def _ensure_sam_models_dir(self) -> str:
        models_dir = self.sam_models_dir_edit.text().strip()
        if not models_dir:
            models_dir = self._get_default_sam_models_dir()
            self.sam_models_dir_edit.setText(models_dir)
        os.makedirs(models_dir, exist_ok=True)
        return models_dir

    def _resolve_sam_model_path(self, model_name: str) -> str:
        widgets = self.sam_models_widgets[model_name]
        raw = widgets["path_edit"].text().strip()
        if raw:
            return raw
        models_dir = self.sam_models_dir_edit.text().strip()
        if not models_dir:
            models_dir = self._get_default_sam_models_dir()
        filename = self._sam_models[model_name]["default_filename"]
        return os.path.join(models_dir, filename)

    def _update_sam_model_status(self, model_name: str):
        path = self._resolve_sam_model_path(model_name)
        label = self.sam_models_widgets[model_name]["status_label"]
        try:
            if os.path.exists(path):
                size_mb = os.path.getsize(path) / (1024 * 1024)
                label.setText(self.tr(f"✅ найден ({size_mb:.1f} MB)"))
            else:
                label.setText(self.tr("❌ не найден"))
        except Exception as e:
            label.setText(self.tr(f"⚠️ ошибка: {e}"))

    def _on_pick_sam_models_dir(self):
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите папку моделей SAM"), self.sam_models_dir_edit.text()
        )
        if directory:
            self.sam_models_dir_edit.setText(directory)
            self._save_sam_settings()

    def _on_browse_sam_model(self, model_name: str):
        current = self.sam_models_widgets[model_name]["path_edit"].text().strip()
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите файл модели"),
            current or self.sam_models_dir_edit.text().strip(),
            "Model files (*.pt *.pth *.bin);;All Files (*.*)",
        )
        if not path:
            return

        models_dir = self._ensure_sam_models_dir()
        target_path = path
        try:
            if os.path.abspath(os.path.dirname(path)) != os.path.abspath(models_dir):
                reply = QMessageBox.question(
                    self,
                    self.tr("Импорт модели"),
                    self.tr("Скопировать файл в папку моделей SAM?"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if reply == QMessageBox.StandardButton.Yes:
                    target_path = os.path.join(models_dir, os.path.basename(path))
                    shutil.copy2(path, target_path)
        except Exception as e:
            QMessageBox.warning(self, self.tr("Ошибка"), str(e))
        self.sam_models_widgets[model_name]["path_edit"].setText(target_path)
        self._save_sam_settings()

    def _on_download_sam_model(self, model_name: str):
        meta = self._sam_models[model_name]
        backend_name = meta["backend"]
        if getattr(self, "_sam_loader_thread", None) or getattr(
            self, "_sam_provision_thread", None
        ):
            QMessageBox.information(
                self,
                self.tr("Загрузка модели"),
                self.tr("Другая загрузка уже выполняется"),
            )
            return

        self._ensure_sam_models_dir()
        self._save_sam_settings()

        from vision.sam.sam_inference import (
            get_sam_manual_provisioning_details,
            supports_managed_sam_provisioning,
        )

        if not supports_managed_sam_provisioning(backend_name):
            message, source_url = get_sam_manual_provisioning_details(backend_name)
            reply = QMessageBox.question(
                self,
                self.tr("Ручная подготовка модели"),
                self.tr(message),
                QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Open,
            )
            if reply == QMessageBox.StandardButton.Open and source_url:
                QDesktopServices.openUrl(QUrl(source_url))
            return

        dialog = QProgressDialog(
            self.tr(f"Подготовка {model_name}..."),
            self.tr("Отмена"),
            0,
            0,
            self,
        )
        dialog.setWindowTitle(self.tr("Подготовка модели"))
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAutoClose(True)
        dialog.setAutoReset(True)
        dialog.setMinimumWidth(350)

        thread = _SamModelProvisionThread(backend_name, self)

        def _finish(name: str, ok: bool, checkpoint_path: str, error: str):
            self._sam_provision_thread = None
            dialog.close()
            if ok:
                if checkpoint_path:
                    self.sam_models_widgets[model_name]["path_edit"].setText(
                        checkpoint_path
                    )
                self._save_sam_settings()
                QMessageBox.information(
                    self, self.tr("Готово"), self.tr("Модель подготовлена")
                )
            else:
                QMessageBox.warning(
                    self,
                    self.tr("Ошибка подготовки модели"),
                    self.tr(error or "Не удалось подготовить модель"),
                )

        def _cancel():
            dialog.close()
            if self._sam_provision_thread:
                self._sam_provision_thread.terminate()
                self._sam_provision_thread = None

        thread.finished.connect(_finish)
        dialog.canceled.connect(_cancel)
        self._sam_provision_thread = thread
        thread.start()
        dialog.show()

    def _on_remove_sam_model(self, model_name: str):
        path = self._resolve_sam_model_path(model_name)
        if not os.path.exists(path):
            self.sam_models_widgets[model_name]["path_edit"].setText("")
            self._save_sam_settings()
            return

        reply = QMessageBox.question(
            self,
            self.tr("Удаление модели"),
            self.tr("Удалить файл модели?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(path)
            self.sam_models_widgets[model_name]["path_edit"].setText("")
            self._save_sam_settings()
        except Exception as e:
            QMessageBox.warning(self, self.tr("Ошибка"), str(e))

    def _on_test_sam_model(self, model_name: str):
        meta = self._sam_models[model_name]
        backend_name = meta["backend"]
        self._save_sam_settings()
        dialog = QProgressDialog(
            self.tr(f"Проверка {model_name}..."),
            self.tr("Отмена"),
            0,
            0,
            self,
        )
        dialog.setWindowTitle(self.tr("Проверка модели"))
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAutoClose(True)
        dialog.setAutoReset(True)
        dialog.setMinimumWidth(350)

        thread = _SamModelLoadThread(backend_name, self)

        def _finish(name: str, ok: bool, error: str):
            dialog.close()
            if ok:
                QMessageBox.information(
                    self, self.tr("Готово"), self.tr("Модель загружена и готова")
                )
            else:
                QMessageBox.warning(
                    self,
                    self.tr("Ошибка"),
                    self.tr(error or "Не удалось загрузить модель"),
                )

        def _cancel():
            dialog.close()
            thread.terminate()

        thread.finished.connect(_finish)
        dialog.canceled.connect(_cancel)
        thread.start()
        dialog.show()

    def _update_sam_download_buttons(self):
        from vision.sam.sam_inference import supports_managed_sam_provisioning

        for model_name, meta in self._sam_models.items():
            text = (
                self.tr("Загрузить")
                if supports_managed_sam_provisioning(meta["backend"])
                else self.tr("Инструкция")
            )
            self.sam_models_widgets[model_name]["download_btn"].setText(text)

    def retranslate_ui(self):
        self.sam_storage_group.setTitle(self.tr("Хранилище моделей"))
        self.sam_models_group.setTitle(self.tr("Модели SAM"))
        self.sam_models_dir_label.setText(self.tr("Папка моделей SAM:"))
        self.sam_models_dir_btn.setText(self.tr("Обзор..."))
        self.sam_default_backend_label.setText(self.tr("SAM по умолчанию:"))
        self.sam_autoload_chk.setText(self.tr("Автозагрузка при выборе SAM режима"))
        for model_name, widgets in self.sam_models_widgets.items():
            widgets["browse_btn"].setText(self.tr("Обзор..."))
            widgets["remove_btn"].setText(self.tr("Удалить"))
            widgets["test_btn"].setText(self.tr("Проверить загрузку"))
        self._update_sam_download_buttons()
