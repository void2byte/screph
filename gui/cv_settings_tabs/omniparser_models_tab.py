"""
OmniParser model settings tab

GUI for managing OmniParser V2 models.
The model management logic is moved to vision.omniparser.

Documentation: see vision/cv_algorithms/OMNIPARSER.md
"""

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.palette import make_secondary

from html import escape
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
from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor

from gui.base_tab import BaseTab
from settings_modules.history_ui_actions import user_settings_action
from gui.cv_settings_view_model import (
    OmniParserSettingsViewModel,
)
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from vision.model_asset_status import (
    ModelAssetStatus,
    omniparser_model_status,
)
from vision.model_asset_verification import (
    persist_model_asset_verification_status,
)

from vision.omniparser.download_worker import OmniParserBatchDownloader
from vision.omniparser.model_manager import OmniParserModelManager
from vision.omniparser.models_registry import (
    OMNIPARSER_MODELS,
    get_recommended_models,
)

logger = logging.getLogger(__name__)


def _plain_tooltip_html(value, default: str = "") -> str:
    safe_text = escape(str(value if value is not None else default), quote=False)
    return f"<qt>{safe_text.replace(chr(10), '<br>')}</qt>"


class OmniParserModelsTab(BaseTab):
    """OmniParser model settings tab"""

    runtime_dependencies_requested = Signal(str)

    def __init__(self, settings_manager=None, parent=None):
        if settings_manager is None:
            raise ValueError("OmniParserModelsTab requires an injected settings_manager")
        super().__init__(parent, settings_manager=settings_manager)
        self.settings_manager = settings_manager
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._runtime_dependency_component = None
        self._runtime_dependency_subscription = None
        self.destroyed.connect(self._unsubscribe_runtime_dependency_status)
        self._model_manager = OmniParserModelManager()
        self._download_worker = None
        self.setup_ui()
        self._download_progress_hide_timer = QTimer(self)
        self._download_progress_hide_timer.setSingleShot(True)
        self._download_progress_hide_timer.timeout.connect(self.download_progress.hide)
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._on_runtime_dependency_snapshot,
            )
        )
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
        make_secondary(info_text, "padding: 5px;")
        info_layout.addWidget(info_text)

        docs_layout = QHBoxLayout()
        docs_label = QLabel(self.tr("Документация:"))
        self.docs_link = QPushButton("OMNIPARSER.md")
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
        set_compact_icon(self.models_dir_button, self.tr("Выбрать папку моделей OmniParser"), glyph='folder-open')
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

        self.ml_runtime_group = QGroupBox(self.tr("ML runtime"))
        ml_runtime_layout = QHBoxLayout(self.ml_runtime_group)
        self.ml_runtime_status_label = QLabel("")
        self.ml_runtime_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.ml_runtime_status_label.setWordWrap(True)
        make_secondary(self.ml_runtime_status_label, "font-size: 10pt;")
        self.ml_runtime_refresh_button = QPushButton(self.tr("Проверить runtime"))
        self.ml_runtime_refresh_button.setToolTip(
            self.tr("Обновить состояние ml.runtime в общем менеджере")
        )
        self.ml_runtime_open_button = QPushButton(self.tr("Зависимости..."))
        self.ml_runtime_open_button.setToolTip(
            self.tr("Открыть ML-блок в общем менеджере зависимостей")
        )
        ml_runtime_layout.addWidget(self.ml_runtime_status_label, 1)
        ml_runtime_layout.addWidget(self.ml_runtime_refresh_button)
        ml_runtime_layout.addWidget(self.ml_runtime_open_button)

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
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.status_label)

        self.bulk_download_hint = QLabel(
            self.tr(
                "Выделите одну или несколько моделей в таблице и нажмите «Скачать выбранные»"
            )
        )
        make_secondary(self.bulk_download_hint)
        self.bulk_download_hint.setWordWrap(True)

        buttons_layout = QHBoxLayout()

        self.download_selected_button = QPushButton(self.tr("Скачать выбранные"))
        set_compact_icon(self.download_selected_button, self.tr("Скачать выбранные"), glyph='download',
                         tooltip=self.tr("Загрузить одну или несколько выбранных моделей"))

        self.delete_button = QPushButton(self.tr("Удалить"))
        self.delete_button.setToolTip(self.tr("Удалить выбранную модель с диска"))

        self.refresh_button = QPushButton(self.tr("Обновить"))
        set_compact_icon(self.refresh_button, self.tr("Обновить"), glyph='refresh',
                         tooltip=self.tr("Перепроверить наличие моделей на диске"))
        self.verify_hash_button = QPushButton(self.tr("Проверить SHA"))
        set_compact_icon(self.verify_hash_button, self.tr("Проверить SHA"), glyph='shield-check',
                         tooltip=self.tr("Явно проверить SHA-256 выбранных моделей"))

        buttons_layout.addWidget(self.download_selected_button)
        buttons_layout.addWidget(self.delete_button)
        buttons_layout.addWidget(self.refresh_button)
        buttons_layout.addWidget(self.verify_hash_button)

        self.open_folder_button = QPushButton(self.tr("Открыть папку моделей"))
        set_compact_icon(self.open_folder_button, self.tr("Открыть папку моделей"), glyph='folder-external',
                         tooltip=self.tr("Открыть папку с моделями в проводнике"))
        buttons_layout.addWidget(self.open_folder_button)
        buttons_layout.addStretch(1)

        models_layout.addWidget(self.models_table)
        models_layout.addWidget(self.download_progress)
        models_layout.addWidget(self.status_label)
        models_layout.addWidget(self.bulk_download_hint)
        models_layout.addLayout(buttons_layout)

        self.models_group.setLayout(models_layout)

        content_layout.addWidget(self.info_group)
        content_layout.addWidget(self.main_group)
        content_layout.addWidget(self.ml_runtime_group)
        content_layout.addWidget(self.models_group)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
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
        self.verify_hash_button.clicked.connect(
            lambda _checked=False: self.verify_selected_model_hashes()
        )
        self.open_folder_button.clicked.connect(self._on_open_folder_clicked)
        self.ml_runtime_refresh_button.clicked.connect(
            lambda _checked=False: self.refresh_runtime_dependency_status()
        )
        self.ml_runtime_open_button.clicked.connect(
            lambda _checked=False: self._request_runtime_dependencies_tab()
        )

    def populate_models_table(self):
        self.models_table.setRowCount(0)

        for i, (model_id, info) in enumerate(OMNIPARSER_MODELS.items()):
            self.models_table.insertRow(i)

            name_item = QTableWidgetItem(info.name)
            name_item.setToolTip(_plain_tooltip_html(
                QCoreApplication.translate("VisionMessages", info.description)))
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

            status_item = QTableWidgetItem()
            self._apply_model_asset_status_item(
                status_item,
                self._model_asset_status(model_id),
            )
            self.models_table.setItem(i, 4, status_item)

    def refresh_models_status(self):
        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            if name_item:
                model_id = name_item.data(Qt.ItemDataRole.UserRole)
                status_item = self.models_table.item(i, 4)
                if status_item:
                    self._apply_model_asset_status_item(
                        status_item,
                        self._model_asset_status(model_id),
                    )

        self.status_label.setText(self.tr("Статус моделей обновлён"))
        # Bound to the label: a page closed within these three seconds must not
        # receive the callback for its deleted widget.
        QTimer.singleShot(3000, self.status_label, self.status_label.clear)

    def verify_selected_model_hashes(self):
        rows = sorted({item.row() for item in self.models_table.selectedItems()})
        if not rows:
            notifications.information(
                self,
                self.tr("Проверка моделей"),
                self.tr("Выберите одну или несколько моделей для SHA-проверки."),
            )
            return

        checked = 0
        verified = 0
        broken = 0
        persist_failed = 0
        messages = []
        for row in rows:
            name_item = self.models_table.item(row, 0)
            status_item = self.models_table.item(row, 4)
            if name_item is None or status_item is None:
                continue
            model_id = name_item.data(Qt.ItemDataRole.UserRole)
            if not model_id:
                continue
            status = omniparser_model_status(
                str(model_id),
                models_dir=self._model_manager.models_dir,
                validate_hash=True,
            )
            if not persist_model_asset_verification_status(
                self.settings_manager,
                status,
                context="OmniParserModelsTab.verify_selected",
                asset_label=str(model_id),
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
                messages.append(f"{model_id}: {status.verification_message}")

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

    def _model_asset_status(
        self,
        model_id: str,
        *,
        validate_hash: bool = False,
    ) -> ModelAssetStatus:
        return omniparser_model_status(
            model_id,
            models_dir=self._model_manager.models_dir,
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
            notifications.information(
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
            notifications.warning(
                self,
                self.tr("Загрузка в процессе"),
                self.tr("Дождитесь завершения текущей загрузки"),
            )
            return

        self._download_progress_hide_timer.stop()
        self.download_progress.setVisible(True)
        self.download_progress.setValue(0)
        self.download_progress.setFormat(self.tr("Подготовка к загрузке..."))

        self.download_selected_button.setEnabled(False)
        self.delete_button.setEnabled(False)
        self.models_dir_edit.setEnabled(False)
        self.models_dir_button.setEnabled(False)

        self._download_worker = OmniParserBatchDownloader(model_ids, self._model_manager.models_dir)
        self.destroyed.connect(self._download_worker.cancel)
        self._download_worker.model_started.connect(self._on_model_download_started)
        self._download_worker.model_progress.connect(self._on_download_progress)
        self._download_worker.model_finished.connect(self._on_model_downloaded)
        self._download_worker.all_finished.connect(self._on_download_finished)

        self._download_worker.start()

    @Slot(str)
    def _on_model_download_started(self, model_key: str):
        self.download_progress.setFormat(self.tr("Загрузка {}...").format(model_key))

    @Slot(str, float)
    def _on_download_progress(self, model_key: str, percent: float):
        self.download_progress.setValue(int(percent))

    @Slot(str, bool, str)
    def _on_model_downloaded(self, model_id: str, success: bool, error_msg: str):
        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            if name_item and name_item.data(Qt.ItemDataRole.UserRole) == model_id:
                status_item = self.models_table.item(i, 4)
                if status_item:
                    if success:
                        status = self._model_asset_status(
                            model_id,
                            validate_hash=True,
                        )
                        if not persist_model_asset_verification_status(
                            self.settings_manager,
                            status,
                            context="OmniParserModelsTab.download_finished",
                            asset_label=str(model_id),
                            log=logger,
                        ):
                            error_msg = self.tr(
                                "Модель загружена, но состояние SHA-проверки "
                                "не сохранено."
                            )
                        self._apply_model_asset_status_item(
                            status_item,
                            status,
                        )
                        if error_msg:
                            status_item.setToolTip(
                                status_item.toolTip() + "\n" + error_msg
                            )
                    else:
                        status_item.setText(self.tr("Ошибка"))
                        status_item.setForeground(QColor("#F44336"))
                        status_item.setToolTip(error_msg)
                break

        if not success and error_msg:
            logger.warning(f"Error loading {model_id}: {error_msg}")

    @Slot(int, int)
    def _on_download_finished(self, success_count: int, fail_count: int):
        self.download_progress.setValue(100)
        self.download_progress.setFormat(self.tr("Загрузка завершена!"))

        self._download_progress_hide_timer.start(2000)

        self.download_selected_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        self.models_dir_edit.setEnabled(True)
        self.models_dir_button.setEnabled(True)

        self._download_worker = None

        if fail_count == 0:
            notifications.information(
                self,
                self.tr("Загрузка завершена"),
                self.tr("Успешно загружено моделей: {}").format(success_count),
            )
        else:
            notifications.warning(
                self,
                self.tr("Загрузка завершена"),
                self.tr("Загружено: {}, ошибок: {}").format(
                    success_count, fail_count
                ),
            )

    def _on_delete_clicked(self):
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

        reply = QMessageBox.question(
            self,
            self.tr("Подтверждение удаления"),
            self.tr("Вы уверены, что хотите удалить выбранные модели?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted = 0
        delete_failed = 0
        persist_failed = 0
        for row in selected_rows:
            name_item = self.models_table.item(row, 0)
            if name_item:
                model_id = name_item.data(Qt.ItemDataRole.UserRole)
                if self._model_manager.delete_model(model_id):
                    deleted += 1
                    status = self._model_asset_status(
                        str(model_id),
                        validate_hash=True,
                    )
                    if not persist_model_asset_verification_status(
                        self.settings_manager,
                        status,
                        context="OmniParserModelsTab.delete_model",
                        asset_label=str(model_id),
                        log=logger,
                    ):
                        persist_failed += 1
                else:
                    delete_failed += 1

        self.refresh_models_status()

        if deleted > 0 or delete_failed or persist_failed:
            message = self.tr("Удалено моделей: {}").format(deleted)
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
            notifications.warning(
                self,
                self.tr("Файл не найден"),
                self.tr("Файл документации не найден:\n{}").format(doc_path),
            )

    def is_gpu_enabled(self) -> bool:
        return self.gpu_checkbox.isChecked()

    def are_models_ready(self) -> bool:
        recommended = get_recommended_models()
        for model_id in recommended.values():
            if not self._model_manager.check_model_exists(model_id):
                return False
        return True

    def get_config(self) -> dict:
        return {
            "models_dir": self.models_dir_edit.text(),
            "gpu_enabled": self.gpu_checkbox.isChecked(),
        }

    def set_config(self, config: dict):
        # Projection of persisted settings is not a manual persistence action.
        with QSignalBlocker(self.models_dir_edit), QSignalBlocker(self.gpu_checkbox):
            if "models_dir" in config:
                models_dir = str(config["models_dir"] or "").strip()
                if models_dir:
                    self.models_dir_edit.setText(models_dir)
                    self._model_manager.models_dir = models_dir
            if "gpu_enabled" in config:
                self.gpu_checkbox.setChecked(config["gpu_enabled"])

        self.refresh_models_status()

    def load_settings(self):
        view_model = OmniParserSettingsViewModel.load(
            self.settings_manager,
            fallback_models_dir=self._model_manager.models_dir,
        )
        self.set_config(view_model.__dict__)

    @user_settings_action
    def _save_settings(self, *args):
        OmniParserSettingsViewModel(
            models_dir=self.models_dir_edit.text().strip(),
            gpu_enabled=self.gpu_checkbox.isChecked(),
        ).persist(self.settings_manager)
        self._model_manager.models_dir = self.models_dir_edit.text().strip()

    def get_settings(self) -> dict:
        return OmniParserSettingsViewModel(
            models_dir=self.models_dir_edit.text().strip(),
            gpu_enabled=self.gpu_checkbox.isChecked(),
        ).__dict__.copy()

    def retranslate_ui(self):
        self.info_group.setTitle(self.tr("О модуле OmniParser"))
        self.main_group.setTitle(self.tr("Основные настройки"))
        self.ml_runtime_group.setTitle(self.tr("ML runtime"))
        self.models_group.setTitle(self.tr("Модели OmniParser"))

        self.models_dir_label.setText(self.tr("Директория для моделей:"))
        set_compact_icon(self.models_dir_button, self.tr("Выбрать папку моделей OmniParser"), glyph='folder-open')
        self.gpu_label.setText(self.tr("Использовать GPU:"))
        self.ml_runtime_refresh_button.setText(self.tr("Проверить runtime"))
        self.ml_runtime_open_button.setText(self.tr("Зависимости..."))
        self._update_ml_runtime_dependency_status_label()

        set_compact_icon(self.download_selected_button, self.tr("Скачать выбранные"), glyph='download',
                         tooltip=self.tr("Загрузить одну или несколько выбранных моделей"))
        self.delete_button.setText(self.tr("Удалить"))
        set_compact_icon(self.refresh_button, self.tr("Обновить"), glyph='refresh',
                         tooltip=self.tr("Перепроверить наличие моделей на диске"))
        set_compact_icon(self.verify_hash_button, self.tr("Проверить SHA"), glyph='shield-check',
                         tooltip=self.tr("Явно проверить SHA-256 выбранных моделей"))
        set_compact_icon(self.open_folder_button, self.tr("Открыть папку моделей"), glyph='folder-external',
                         tooltip=self.tr("Открыть папку с моделями в проводнике"))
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
