from ui_common.compact_icons import set_compact_icon
from ui_common import notifications
from ui_common.palette import make_secondary

import logging
import os
import shutil
from typing import Dict

from PySide6.QtCore import Qt, Signal, Slot, QThread, QUrl, QSignalBlocker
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

from gui.cv_settings_view_model import SamModelsSettingsViewModel
from settings_modules.history_ui_actions import user_settings_action
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from vision.model_asset_status import ModelAssetStatus, sam_checkpoint_status
from vision.model_asset_verification import (
    persist_model_asset_verification_status,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)
_SAM_OPERATION_CANCELED = "__screph_sam_operation_canceled__"





class _SamModelProvisionThread(QThread):
    finished = Signal(str, bool, str, str)

    def __init__(self, backend_name: str, settings_manager=None, parent=None):
        super().__init__(parent)
        self.backend_name = backend_name
        self.settings_manager = settings_manager

    def run(self):
        try:
            if self.isInterruptionRequested():
                self.finished.emit(
                    self.backend_name, False, "", _SAM_OPERATION_CANCELED
                )
                return
            from vision.sam.sam_inference import provision_sam_checkpoint

            checkpoint = provision_sam_checkpoint(
                self.backend_name,
                settings_manager=self.settings_manager,
            )
            if self.isInterruptionRequested():
                self.finished.emit(
                    self.backend_name, False, "", _SAM_OPERATION_CANCELED
                )
                return
            self.finished.emit(self.backend_name, True, str(checkpoint), "")
        except Exception as e:
            self.finished.emit(self.backend_name, False, "", str(e))


class SamModelsTab(QWidget):
    runtime_dependencies_requested = Signal(str)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._runtime_dependency_component = None
        self._runtime_dependency_subscription = None
        self.destroyed.connect(self._unsubscribe_runtime_dependency_status)
        self._sam_provision_thread = None
        self._sam_provision_dialog = None
        self._sam_provision_model_name = None
        self._view_model = SamModelsSettingsViewModel()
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
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._on_runtime_dependency_snapshot,
            )
        )
        self.load_settings()
        self._load_runtime_dependency_status(refresh=False)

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

    def _request_runtime_dependencies_tab(self) -> None:
        self.runtime_dependencies_requested.emit("ml.runtime")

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
        self._create_ml_runtime_group()
        self._create_sam_models_group()

        self.content_layout.addStretch(1)
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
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
        set_compact_icon(self.sam_models_dir_btn, self.tr("Выбрать папку моделей SAM"), glyph='folder-open')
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

    def _create_ml_runtime_group(self):
        group = QGroupBox(self.tr("ML runtime"))
        self.ml_runtime_group = group
        layout = QHBoxLayout(group)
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
        layout.addWidget(self.ml_runtime_status_label, 1)
        layout.addWidget(self.ml_runtime_refresh_button)
        layout.addWidget(self.ml_runtime_open_button)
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
            set_compact_icon(browse_btn, self.tr("Выбрать файл модели SAM"), glyph='file-open')
            download_btn = QPushButton(self.tr("Загрузить"))
            set_compact_icon(download_btn, self.tr("Загрузить"), glyph='download')
            remove_btn = QPushButton(self.tr("Удалить"))
            path_row.addWidget(path_edit)
            path_row.addWidget(browse_btn)
            path_row.addWidget(download_btn)
            path_row.addWidget(remove_btn)
            row_layout.addRow(path_label, path_row)

            status_label = QLabel("")
            status_label.setTextFormat(Qt.TextFormat.PlainText)
            row_layout.addRow(QLabel(self.tr("Статус:")), status_label)

            test_btn = QPushButton(self.tr("Проверить загрузку"))
            verify_btn = QPushButton(self.tr("Проверить SHA"))
            set_compact_icon(verify_btn, self.tr("Проверить SHA"), glyph='shield-check',
                             tooltip=self.tr("Явно проверить SHA-256 checkpoint, если pin известен"))
            verify_row = QHBoxLayout()
            verify_row.addWidget(test_btn)
            verify_row.addWidget(verify_btn)
            verify_row.addStretch(1)
            row_layout.addRow("", verify_row)

            row_group.setLayout(row_layout)
            layout.addWidget(row_group)

            self.sam_models_widgets[model_name] = {
                "path_edit": path_edit,
                "browse_btn": browse_btn,
                "download_btn": download_btn,
                "remove_btn": remove_btn,
                "status_label": status_label,
                "test_btn": test_btn,
                "verify_btn": verify_btn,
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
        self.ml_runtime_refresh_button.clicked.connect(
            lambda _checked=False: self.refresh_runtime_dependency_status()
        )
        self.ml_runtime_open_button.clicked.connect(
            lambda _checked=False: self._request_runtime_dependencies_tab()
        )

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
            widgets["verify_btn"].clicked.connect(
                lambda *args, name=model_name: self._on_verify_sam_model_hash(name)
            )
            widgets["path_edit"].editingFinished.connect(self._save_sam_settings)

    def load_settings(self):
        self._update_sam_download_buttons()
        if not self.settings_manager:
            return

        try:
            self._view_model = SamModelsSettingsViewModel.load(
                self.settings_manager,
                fallback_models_dir=self._get_default_sam_models_dir(),
            )
            blockers = [
                QSignalBlocker(self.sam_default_backend_combo),
                QSignalBlocker(self.sam_autoload_chk),
            ]
            self.sam_models_dir_edit.setText(self._view_model.models_dir)

            idx = self.sam_default_backend_combo.findData(
                self._view_model.default_backend
            )
            if idx >= 0:
                self.sam_default_backend_combo.setCurrentIndex(idx)

            self.sam_autoload_chk.setChecked(self._view_model.autoload)

            for model_name, path in self._view_model.checkpoint_path_by_model_name().items():
                self.sam_models_widgets[model_name]["path_edit"].setText(path)
                self._update_sam_model_status(model_name)
            del blockers
        except Exception as e:
            logger.error(f"Error loading SAM settings: {e}")

    @user_settings_action
    def _save_sam_settings(self, *args):
        if not self.settings_manager:
            return

        try:
            self._view_model = self._view_model.from_widget_values(
                models_dir=self.sam_models_dir_edit.text(),
                default_backend=self.sam_default_backend_combo.currentData(),
                autoload=self.sam_autoload_chk.isChecked(),
                mobile_checkpoint=self.sam_models_widgets["SAM-Mobile"][
                    "path_edit"
                ].text(),
                fast_checkpoint=self.sam_models_widgets["SAM-Fast"]["path_edit"].text(),
                efficient_checkpoint=self.sam_models_widgets["SAM-Efficient"][
                    "path_edit"
                ].text(),
                fallback_models_dir=self._get_default_sam_models_dir(),
            )
            self._view_model.persist(self.settings_manager)

            for model_name in self._sam_models:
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
            status = sam_checkpoint_status(
                self._sam_models[model_name]["backend"],
                checkpoint_path=path,
            )
            self._apply_sam_model_status_label(model_name, status)
        except Exception as e:
            logger.exception("Failed to update SAM model status for %s", model_name)
            label.setText(self.tr("Ошибка: {}").format(e))
            label.setStyleSheet("color: #C62828;")

    def _apply_sam_model_status_label(
        self,
        model_name: str,
        status: ModelAssetStatus,
    ) -> None:
        label = self.sam_models_widgets[model_name]["status_label"]
        label.setText(self._model_asset_status_text(status))
        label.setToolTip(self._model_asset_status_tooltip(status))
        if status.status == "valid":
            label.setStyleSheet("color: #2E7D32;")
        elif status.status == "missing":
            label.setStyleSheet("color: #F57C00;")
        else:
            label.setStyleSheet("color: #C62828;")

    def _model_asset_status_text(self, status: ModelAssetStatus) -> str:
        if status.status == "valid":
            return self.tr("найден ({:.1f} MB)").format(status.actual_size_mb)
        if status.status == "missing":
            return self.tr("не найден")
        return self.tr("поврежден ({})").format(
            ", ".join(status.broken_files or status.missing_files) or status.status
        )

    def _model_asset_status_tooltip(self, status: ModelAssetStatus) -> str:
        lines = [
            self.tr("Путь: {}").format(status.path),
            self.tr("Статус: {}").format(status.status),
        ]
        if status.actual_size_mb:
            lines.append(self.tr("Размер: {:.1f} MB").format(status.actual_size_mb))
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

    def _on_verify_sam_model_hash(self, model_name: str):
        path = self._resolve_sam_model_path(model_name)
        try:
            status = sam_checkpoint_status(
                self._sam_models[model_name]["backend"],
                checkpoint_path=path,
                validate_hash=True,
            )
            persisted = persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="SamModelsTab.verify_model",
                asset_label=model_name,
                log=logger,
            )
            self._apply_sam_model_status_label(model_name, status)
        except Exception as exc:
            logger.exception("Failed to verify SAM model hash for %s", model_name)
            notifications.warning(
                self,
                self.tr("Проверка модели"),
                self.tr("Не удалось проверить модель:\n{}").format(exc),
            )
            return

        message = self.tr("Статус: {status}\n{details}").format(
            status=status.status,
            details=status.verification_message or status.repair_hint,
        )
        if not persisted:
            message = (
                message
                + "\n"
                + self.tr("Не удалось сохранить состояние проверки модели.")
            )
        if status.status == "broken" or not persisted:
            notifications.warning(self, self.tr("Проверка модели"), message)
        else:
            notifications.information(self, self.tr("Проверка модели"), message)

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
            self.tr("Файлы моделей (*.pt *.pth *.bin);;Все файлы (*.*)"),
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
            notifications.warning(self, self.tr("Ошибка"), str(e))
        self.sam_models_widgets[model_name]["path_edit"].setText(target_path)
        self._save_sam_settings()
        status = sam_checkpoint_status(
            self._sam_models[model_name]["backend"],
            checkpoint_path=target_path,
            validate_hash=True,
        )
        persisted = persist_model_asset_verification_status(
            self.settings_manager,
            status,
            context="SamModelsTab.browse_model",
            asset_label=model_name,
            log=logger,
        )
        self._apply_sam_model_status_label(model_name, status)
        if status.status == "broken" or not persisted:
            message = self.tr("Модель выбрана.\nСтатус: {status}").format(
                status=status.status,
            )
            if status.verification_message:
                message = message + "\n" + status.verification_message
            if not persisted:
                message = (
                    message
                    + "\n"
                    + self.tr("Не удалось сохранить состояние проверки модели.")
                )
            notifications.warning(self, self.tr("Проверка модели"), message)

    def _on_download_sam_model(self, model_name: str):
        meta = self._sam_models[model_name]
        backend_name = meta["backend"]
        from screen_selector.cv.methods.core.model_preloader import has_active_preload
        if has_active_preload() or self._sam_provision_thread is not None:
            notifications.information(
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
            message, source_url = get_sam_manual_provisioning_details(
                backend_name,
                settings_manager=self.settings_manager,
            )
            from ui_common.non_blocking_dialogs import show_non_blocking_message_box

            def open_source(button):
                if button == QMessageBox.StandardButton.Open and source_url:
                    QDesktopServices.openUrl(QUrl(source_url))

            show_non_blocking_message_box(
                self, icon=QMessageBox.Icon.Information,
                title=self.tr("Ручная подготовка модели"), text=message,
                buttons=QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close,
                default_button=QMessageBox.StandardButton.Open, on_button=open_source,
            )
            return

        dialog = QProgressDialog(
            self.tr("Подготовка {}...").format(model_name),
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

        thread = _SamModelProvisionThread(
            backend_name,
            self.settings_manager,
            self,
        )

        self._sam_provision_thread = thread
        self._sam_provision_dialog = dialog
        self._sam_provision_model_name = model_name
        thread.finished.connect(
            self._on_sam_provision_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        dialog.canceled.connect(self._cancel_sam_provision)
        thread.start()
        dialog.show()

    @Slot(str, bool, str, str)
    def _on_sam_provision_finished(
        self,
        backend_name: str,
        ok: bool,
        checkpoint_path: str,
        error: str,
    ):
        dialog = self._sam_provision_dialog
        model_name = self._sam_provision_model_name or self._model_name_for_backend(
            backend_name
        )
        self._sam_provision_thread = None
        self._sam_provision_dialog = None
        self._sam_provision_model_name = None

        if dialog is not None:
            dialog.close()

        if error == _SAM_OPERATION_CANCELED:
            logger.info("SAM model provisioning canceled: %s", backend_name)
            return

        if ok:
            if checkpoint_path and model_name in self.sam_models_widgets:
                self.sam_models_widgets[model_name]["path_edit"].setText(checkpoint_path)
            self._save_sam_settings()
            status = sam_checkpoint_status(
                backend_name,
                checkpoint_path=checkpoint_path
                or self._resolve_sam_model_path(model_name),
                validate_hash=True,
            )
            persisted = persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="SamModelsTab.provision_finished",
                asset_label=model_name,
                log=logger,
            )
            self._apply_sam_model_status_label(model_name, status)
            message = self.tr("Модель подготовлена.\nСтатус: {status}").format(
                status=status.status,
            )
            if status.verification_message:
                message = message + "\n" + status.verification_message
            if not persisted:
                message = (
                    message
                    + "\n"
                    + self.tr("Не удалось сохранить состояние проверки модели.")
                )
            if status.status == "broken" or not persisted:
                notifications.warning(self, self.tr("Готово"), message)
            else:
                notifications.information(self, self.tr("Готово"), message)
            return

        notifications.warning(
            self,
            self.tr("Ошибка подготовки модели"),
            error or self.tr("Не удалось подготовить модель"),
        )

    @Slot()
    def _cancel_sam_provision(self):
        dialog = self._sam_provision_dialog
        if dialog is not None:
            dialog.close()
        if self._sam_provision_thread:
            self._sam_provision_thread.requestInterruption()
            logger.info("SAM model provisioning cancellation requested")

    def _model_name_for_backend(self, backend_name: str) -> str:
        for model_name, meta in self._sam_models.items():
            if meta.get("backend") == backend_name:
                return model_name
        return str(backend_name or "")

    def _on_remove_sam_model(self, model_name: str):
        path = self._resolve_sam_model_path(model_name)
        if not os.path.exists(path):
            self.sam_models_widgets[model_name]["path_edit"].setText("")
            self._save_sam_settings()
            status = sam_checkpoint_status(
                self._sam_models[model_name]["backend"],
                checkpoint_path=self._resolve_sam_model_path(model_name),
                validate_hash=True,
            )
            persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="SamModelsTab.remove_missing_model",
                asset_label=model_name,
                log=logger,
            )
            self._apply_sam_model_status_label(model_name, status)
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
            status = sam_checkpoint_status(
                self._sam_models[model_name]["backend"],
                checkpoint_path=self._resolve_sam_model_path(model_name),
                validate_hash=True,
            )
            persisted = persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="SamModelsTab.remove_model",
                asset_label=model_name,
                log=logger,
            )
            self._apply_sam_model_status_label(model_name, status)
            if not persisted:
                notifications.warning(
                    self,
                    self.tr("Удаление модели"),
                    self.tr("Модель удалена, но состояние проверки не сохранено."),
                )
        except Exception as e:
            notifications.warning(self, self.tr("Ошибка"), str(e))

    def _on_test_sam_model(self, model_name: str):
        from screen_selector.cv.methods.core.model_preloader import has_active_preload, preload_model
        if self._sam_provision_thread is not None or has_active_preload():
            notifications.information(self, self.tr("Проверка модели"),
                                      self.tr("Другая операция с моделью уже выполняется"))
            return
        self._save_sam_settings()
        preload_model(self, model_name, settings_manager=self.settings_manager, notify_success=True)





    def _update_sam_download_buttons(self):
        from vision.sam.sam_inference import supports_managed_sam_provisioning

        for model_name, meta in self._sam_models.items():
            managed = supports_managed_sam_provisioning(meta["backend"])
            text = (
                self.tr("Загрузить")
                if managed
                else self.tr("Инструкция")
            )
            set_compact_icon(self.sam_models_widgets[model_name]["download_btn"], text,
                             glyph="download" if managed else "info")

    def retranslate_ui(self):
        self.sam_storage_group.setTitle(self.tr("Хранилище моделей"))
        self.sam_models_group.setTitle(self.tr("Модели SAM"))
        self.ml_runtime_group.setTitle(self.tr("ML runtime"))
        set_compact_icon(self.ml_runtime_refresh_button, self.tr("Проверить runtime"), glyph='refresh',
                         tooltip=self.tr("Обновить состояние ml.runtime в общем менеджере"))
        self.ml_runtime_open_button.setText(self.tr("Зависимости..."))
        self.sam_models_dir_label.setText(self.tr("Папка моделей SAM:"))
        set_compact_icon(self.sam_models_dir_btn, self.tr("Выбрать папку моделей SAM"), glyph='folder-open')
        self.sam_default_backend_label.setText(self.tr("SAM по умолчанию:"))
        self.sam_autoload_chk.setText(self.tr("Автозагрузка при выборе SAM режима"))
        for model_name, widgets in self.sam_models_widgets.items():
            set_compact_icon(widgets["browse_btn"], self.tr("Выбрать файл модели SAM"), glyph='file-open')
            widgets["remove_btn"].setText(self.tr("Удалить"))
            widgets["test_btn"].setText(self.tr("Проверить загрузку"))
            set_compact_icon(widgets["verify_btn"], self.tr("Проверить SHA"), glyph='shield-check',
                             tooltip=self.tr("Явно проверить SHA-256 checkpoint, если pin известен"))
        self._update_sam_download_buttons()
        self._update_ml_runtime_dependency_status_label()
