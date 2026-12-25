"""Main-window tab for runtime dependency status and source policy."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from settings_modules.history_ui_actions import user_settings_action

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from ui_common.combobox import set_combo_item_enabled

import json
import logging
import weakref
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui.base_tab import BaseTab
from gui.settings_injection import require_settings_manager
from gui.runtime_python_environment_dialog import RuntimePythonEnvironmentDialog
from gui.windows_long_paths import WindowsLongPathsButton
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.external_pack_download import (
    RuntimeExternalPackDownloadError,
    RuntimeExternalPackPublicationManifest,
    clear_external_pack_download_cache,
    download_external_pack_archive,
    fetch_external_pack_publication_manifest,
    inspect_external_pack_download_cache,
    latest_external_pack_archive_path,
)
from runtime.dependencies.installer import RuntimeDependencyInstaller, RuntimeDependencyInstallResult
from runtime.qt_jobs import JobCancelled, QtJobController
from runtime.dependencies.manifest import (
    SOURCE_CUSTOM,
    SOURCE_GLOBAL,
    SOURCE_INSTALL_GLOBAL,
    SOURCE_LOCAL,
    SOURCE_SKIP,
)
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.shutdown_thread import ShutdownThread
from shiboken6 import isValid


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuntimeMutationProjection:
    result: RuntimeDependencyInstallResult
    projection_error: str = ""


class RuntimeExternalPackDownloadWorker(QObject):
    progress = Signal(str, int, int)
    completed = Signal(object)
    failed = Signal(str)
    canceled = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        archive_url: str,
        component_id: str,
        expected_signer_thumbprint: str,
        require_trusted_chain: bool,
    ) -> None:
        super().__init__()
        self._archive_url = archive_url
        self._component_id = component_id
        self._expected_signer_thumbprint = expected_signer_thumbprint
        self._require_trusted_chain = require_trusted_chain
        self._cancel_requested = False

    def cancel(self) -> None:
        self._cancel_requested = True

    def run(self) -> None:
        try:
            result = download_external_pack_archive(
                archive_url=self._archive_url,
                component_id=self._component_id,
                expected_signer_thumbprint=self._expected_signer_thumbprint,
                require_trusted_chain=self._require_trusted_chain,
                progress_callback=self._on_progress,
                cancellation_callback=lambda: self._cancel_requested,
            )
            self.completed.emit(result)
        except RuntimeExternalPackDownloadError as exc:
            if self._cancel_requested or "canceled" in str(exc).lower():
                logger.info("Runtime dependency external pack download canceled")
                self.canceled.emit(str(exc))
                return
            logger.exception("Runtime dependency external pack download failed")
            self.failed.emit(str(exc))
        except Exception as exc:
            logger.exception("Runtime dependency external pack download failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finished.emit()

    def _on_progress(self, label: str, bytes_read: int, total: int) -> None:
        if self._cancel_requested:
            raise RuntimeExternalPackDownloadError(
                "ML runtime pack download was canceled."
            )
        self.progress.emit(label, int(bytes_read), int(total))


class RuntimeExternalPackPublicationPreflightWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        archive_url: str,
        component_id: str,
        expected_signer_thumbprint: str,
        require_trusted_chain: bool,
    ) -> None:
        super().__init__()
        self._archive_url = archive_url
        self._component_id = component_id
        self._expected_signer_thumbprint = expected_signer_thumbprint
        self._require_trusted_chain = require_trusted_chain

    def run(self) -> None:
        try:
            result = fetch_external_pack_publication_manifest(
                archive_url=self._archive_url,
                component_id=self._component_id,
                expected_signer_thumbprint=self._expected_signer_thumbprint,
                require_trusted_chain=self._require_trusted_chain,
            )
            self.completed.emit(result)
        except RuntimeExternalPackDownloadError as exc:
            logger.exception("Runtime dependency publication preflight failed")
            self.failed.emit(str(exc))
        except Exception as exc:
            logger.exception("Runtime dependency publication preflight failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finished.emit()


class RuntimeDependenciesTab(BaseTab):
    """Shared dependency status/settings UI over RuntimeDependencyService."""

    _COLUMNS = (
        "enabled",
        "component",
        "source",
        "status",
        "selected_path",
        "global_path",
        "size",
        "savings",
        "custom_path",
    )

    def __init__(self, settings_manager=None, parent=None):
        self.settings_manager = require_settings_manager(
            settings_manager,
            owner="RuntimeDependenciesTab",
        )
        super().__init__(parent, settings_manager=self.settings_manager)
        self._service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        self._snapshot = RuntimeDependencySnapshot.empty()
        self._populating = False
        self._package_checkboxes: dict[tuple[str, str], QCheckBox] = {}
        self._external_payload_edits: dict[str, QLineEdit] = {}
        self._ml_pack_download_url_edit: QLineEdit | None = None
        self._ml_pack_signer_thumbprint_edit: QLineEdit | None = None
        self._ml_pack_trusted_chain_checkbox: QCheckBox | None = None
        self._ml_pack_publication_preflight_button: QPushButton | None = None
        self._ml_pack_publication_status_label: QLabel | None = None
        self._ml_pack_cache_status_label: QLabel | None = None
        self._ml_pack_use_downloaded_button: QPushButton | None = None
        self._ml_pack_open_cache_button: QPushButton | None = None
        self._ml_pack_clear_cache_button: QPushButton | None = None
        self._ml_pack_publication_thread: QThread | None = None
        self._ml_pack_publication_worker: (
            RuntimeExternalPackPublicationPreflightWorker | None
        ) = None
        self._ml_pack_download_button: QPushButton | None = None
        self._ml_pack_download_thread: QThread | None = None
        self._ml_pack_download_worker: RuntimeExternalPackDownloadWorker | None = None
        self._ml_pack_download_progress: QProgressDialog | None = None
        self.diagnostics_button: QPushButton | None = None
        self._status_serial = 0
        self._status_request = None
        self._pending_status_operation: str | None = None
        self._status_cancel_requested = False
        self._runtime_status_closed = False
        self._status_job = QtJobController(self, current_context_revision=self._status_revision)
        self._status_job.finished.connect(self._on_status_finished)
        self._install_job = QtJobController(self)
        self._install_job.finished.connect(self._on_install_finished)
        self._install_job.cleanup_blocked.connect(self._on_install_cleanup_blocked)
        self._install_operation = None
        self._install_request = None
        self._mutation_kind = "install"
        self._mutation_projection = None
        self._setup_ui()
        self._load_snapshot(refresh=False)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        descriptions = []
        if self._install_job.is_running:
            descriptions.append(
                self.tr("Удаление компонентов будет отменено; приложение дождётся освобождения ресурсов установщика.")
                if self._mutation_kind == "remove" else
                self.tr("Установка компонентов будет отменена; приложение дождётся освобождения ресурсов установщика."))
        thread = self._ml_pack_download_thread
        if thread is not None and isValid(thread) and thread.isRunning():
            descriptions.append(self.tr("Загрузка runtime-пакета будет отменена; незавершённый пакет не будет подключён."))
        thread = self._ml_pack_publication_thread
        if thread is not None and isValid(thread) and thread.isRunning():
            descriptions.append(self.tr("Проверка публикации runtime-пакета ещё выполняется; приложение дождётся завершения запроса."))
        return descriptions

    def _retain_pack_transfer(self, thread: QThread, worker: QObject) -> ShutdownThread:
        # These raw threads must outlive a closed/deleted settings widget.
        owner_ref = weakref.ref(self)

        def request_stop():
            owner = owner_ref()
            if isValid(thread) and thread.isRunning() and owner is not None and isValid(owner):
                owner._runtime_status_closed = True
                owner._pending_status_operation = None
            if isValid(worker):
                cancel = getattr(worker, "cancel", None)
                if callable(cancel):
                    cancel()
        return ShutdownThread(thread, worker, request_stop=request_stop, owner=self)

    def _setup_ui(self) -> None:
        self.layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        self.summary_group = QGroupBox()
        summary_layout = QVBoxLayout(self.summary_group)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.policy_label = QLabel()
        self.policy_label.setWordWrap(True)
        summary_layout.addWidget(self.summary_label)
        summary_layout.addWidget(self.policy_label)
        content_layout.addWidget(self.summary_group)

        controls_row = QHBoxLayout()
        self.refresh_button = QPushButton()
        self.refresh_button.clicked.connect(self._refresh_status)
        controls_row.addWidget(self.refresh_button)
        self.install_local_button = QPushButton()
        self.install_local_button.clicked.connect(self._install_local_dependencies)
        controls_row.addWidget(self.install_local_button)
        self.remove_local_button = QPushButton()
        self.remove_local_button.clicked.connect(self._remove_local_dependencies)
        controls_row.addWidget(self.remove_local_button)
        controls_row.addStretch(1)
        content_layout.addLayout(controls_row)
        controls_row = QHBoxLayout()
        self.use_detected_globals_button = QPushButton()
        self.use_detected_globals_button.clicked.connect(
            self._use_detected_globals
        )
        controls_row.addWidget(self.use_detected_globals_button)
        self.advanced_checkbox = QCheckBox()
        self.advanced_checkbox.setChecked(
            self._service.load_advanced_mode_enabled()
        )
        self.advanced_checkbox.toggled.connect(self._on_advanced_toggled)
        controls_row.addWidget(self.advanced_checkbox)
        self.diagnostics_button = QPushButton()
        self.diagnostics_button.clicked.connect(
            self._show_runtime_dependency_diagnostics
        )
        self.diagnostics_button.setVisible(self.advanced_checkbox.isChecked())
        controls_row.addWidget(self.diagnostics_button)
        self.windows_long_paths_button = WindowsLongPathsButton(self)
        controls_row.addWidget(self.windows_long_paths_button)
        controls_row.addStretch(1)
        content_layout.addLayout(controls_row)

        self.dependencies_group = QGroupBox()
        table_layout = QVBoxLayout(self.dependencies_group)
        self.dependencies_table = QTableWidget()
        self.dependencies_table.setColumnCount(len(self._COLUMNS))
        self.dependencies_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.dependencies_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.dependencies_table.verticalHeader().setVisible(False)
        # Paths have no spaces: wrapped at «\» they showed only «C:...».
        # One line with the middle elided keeps the drive and the file name.
        self.dependencies_table.setWordWrap(False)
        self.dependencies_table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.dependencies_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        table_layout.addWidget(self.dependencies_table)
        content_layout.addWidget(self.dependencies_group)

        self.packages_group = QGroupBox()
        self.packages_layout = QVBoxLayout(self.packages_group)
        content_layout.addWidget(self.packages_group)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        content_layout.addWidget(self.status_label)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        self.layout.addWidget(scroll)
        self.retranslate_ui()

    def _load_snapshot(self, *, refresh: bool) -> None:
        try:
            if refresh:
                self._reflect_current_policy()
                self._populate_table()
                self._update_summary()
                self._queue_status_check("refresh")
                return
            self._snapshot = self._service.load_snapshot()
            self._populate_table()
            self._update_summary()
            self.status_label.setText(self.tr("Готово"))
        except (RuntimeDependencyServiceError, RuntimeDependencyStateError) as exc:
            logger.exception("Failed to load runtime dependency snapshot")
            self.status_label.setText(
                self.tr("Ошибка проверки зависимостей: {}").format(exc)
            )
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Не удалось загрузить состояние зависимостей:\n{}").format(
                    exc
                ),
                help_topic="models",
            )

    def _refresh_status(self) -> None:
        if self._status_job.is_running:
            self._status_serial += 1
            self._status_cancel_requested = True
            self._pending_status_operation = None
            self._status_job.cancel("Runtime dependency check was cancelled.")
            self.status_label.setText(self.tr("Отмена проверки…"))
            return
        self._load_snapshot(refresh=True)

    def refresh_on_open(self) -> None:
        self._load_snapshot(refresh=True)

    def _status_revision(self) -> str:
        return json.dumps(self._service.load_policy(), sort_keys=True, ensure_ascii=False) + f":{self._status_serial}"

    def _reflect_current_policy(self) -> None:
        policy = self._service.load_policy()
        components = []
        for component in self._snapshot.components:
            current = policy.get(component.id, {})
            changes = {
                "enabled": bool(current.get("enabled", component.enabled)),
                "selected_source": str(current.get("selected_source", component.selected_source)),
                "custom_path": str(current.get("custom_path", component.custom_path)),
                "external_payload_path": str(current.get("external_payload_path", component.external_payload_path)),
                "package_overrides": current.get("package_overrides", component.package_overrides),
            }
            if any(getattr(component, key) != value for key, value in changes.items()):
                component = replace(component, **changes, status="unknown", path="", version="", last_error="")
            components.append(component)
        self._snapshot = replace(self._snapshot, components=tuple(components))

    def _queue_status_check(self, operation: str) -> None:
        if self._runtime_status_closed:
            return
        self._status_serial += 1
        self._status_cancel_requested = False
        if self._status_job.is_running:
            self._pending_status_operation = operation
            self._status_job.cancel("A newer dependency check was requested.")
            return
        self._start_status_check(operation)

    def _start_status_check(self, operation: str) -> None:
        service = self._service
        try:
            revision = self._status_revision()
            policy = service.load_policy()
            python_ids = tuple(
                component.id for component in service.manifest.components
                if component.probe_kind != "executable"
                and SOURCE_CUSTOM in component.available_sources()
                and bool(policy.get(component.id, {}).get("enabled", component.default_checked))
            )
            executable_ids = tuple(
                component.id for component in service.manifest.components
                if component.probe_kind == "executable"
                and SOURCE_GLOBAL in component.available_sources()
                and bool(policy.get(component.id, {}).get("enabled", component.default_checked))
            )

            def execute(_request, token):
                token.checkpoint()
                if operation == "refresh":
                    snapshot = service.refresh_status(
                        save=False, notify=False, cancel_check=token.checkpoint
                    )
                    return snapshot, ()
                choices = []
                for component_id in python_ids:
                    token.checkpoint()
                    candidates = service.python_candidates_for_component(
                        component_id, cancel_check=token.checkpoint
                    )
                    candidate = next((item for item in candidates if item.is_valid and item.path), None)
                    if candidate is not None:
                        choices.append((component_id, candidate.path, True))
                if executable_ids:
                    snapshot = service.refresh_status(
                        component_ids=executable_ids, save=False, notify=False,
                        cancel_check=token.checkpoint,
                    )
                    for component in snapshot.components:
                        if component.id in executable_ids and component.global_status == "valid":
                            choices.append((component.id, component.detected_global_path, False))
                return None, tuple(choices)

            self._status_request = self._status_job.start(
                f"runtime_dependency_{operation}", execute, context_revision=revision
            )
            self.status_label.setText(self.tr("Проверяем компоненты и среды…"))
        except Exception as exc:
            self._status_request = self._status_job.active_request
            logger.exception("Failed to start runtime dependency check")
            self.status_label.setText(self.tr("Ошибка проверки зависимостей: {}").format(exc))
        self._update_status_controls()

    def _update_status_controls(self) -> None:
        installing = self._install_job.is_running
        checking = self._status_job.is_running
        self.install_local_button.setEnabled(not checking or installing)
        self.remove_local_button.setEnabled(not checking and not installing)
        self.use_detected_globals_button.setEnabled(not checking and not installing)
        set_compact_icon(self.refresh_button, self.tr("Отменить проверку") if checking else self.tr("Проверить заново"), glyph="stop" if checking else "refresh")

    def _on_status_finished(self, result) -> None:
        if self._runtime_status_closed or self._status_request is None or result.request.job_id != self._status_request.job_id:
            return
        self._status_request = None
        if self._pending_status_operation is not None:
            operation, self._pending_status_operation = self._pending_status_operation, None
            self._start_status_check(operation)
            return
        self._update_status_controls()
        if self._status_cancel_requested and result.status.value in {"succeeded", "stale", "cancelled"}:
            self.status_label.setText(self.tr("Проверка отменена."))
            return
        if result.status.value == "stale":
            self._load_snapshot(refresh=True)
            return
        if not result.ok:
            if result.status.value == "cancelled":
                self.status_label.setText(self.tr("Проверка отменена."))
            else:
                message = result.error.message if result.error else ""
                self.status_label.setText(self.tr("Ошибка проверки зависимостей: {}").format(message))
            return
        try:
            snapshot, choices = result.value
            if snapshot is not None:
                self._service.state_store.save(snapshot)
                self._snapshot = snapshot
                self._populate_table()
                self._update_summary()
                self._service.subscription_hub.notify(snapshot)
                self.status_label.setText(self.tr("Готово"))
                return
            for component_id, path, is_python in choices:
                if is_python:
                    self._service.set_component_custom_path(component_id, path)
                else:
                    self._service.set_component_source(component_id, SOURCE_GLOBAL)
            if not choices:
                notifications.information(
                    self, self.tr("Компоненты и среды"),
                    self.tr("Совместимые глобальные зависимости не найдены."),
                )
                self.status_label.setText(self.tr("Готово"))
            else:
                self._load_snapshot(refresh=True)
        except (RuntimeDependencyServiceError, RuntimeDependencyStateError) as exc:
            self._show_save_error(exc)
            self._load_snapshot(refresh=True)

    def closeEvent(self, event) -> None:
        self._runtime_status_closed = True
        self._pending_status_operation = None
        self._status_job.shutdown()
        self._install_job.shutdown()
        worker = self._ml_pack_download_worker
        if worker is not None and isValid(worker):
            worker.cancel()
        for dialog in self.findChildren(RuntimePythonEnvironmentDialog):
            dialog.reject()
        super().closeEvent(event)

    def _populate_table(self) -> None:
        self._populating = True
        try:
            components = list(self._snapshot.components)
            self.dependencies_table.setRowCount(len(components))
            advanced = self.advanced_checkbox.isChecked()
            for row, component in enumerate(components):
                self._populate_row(row, component, advanced=advanced)
            has_python_choice = any(self._is_python_component(item.id) and SOURCE_CUSTOM in item.available_sources for item in components)
            self.dependencies_table.setColumnHidden(8, not advanced and not has_python_choice)
            self._populate_package_controls(components)
        finally:
            self._populating = False

    def _populate_row(
        self,
        row: int,
        component: RuntimeDependencyComponentState,
        *,
        advanced: bool,
    ) -> None:
        enabled_checkbox = QCheckBox()
        enabled_checkbox.setChecked(component.enabled)
        enabled_checkbox.toggled.connect(
            lambda checked, component_id=component.id: self._on_enabled_changed(
                component_id,
                checked,
            )
        )
        self.dependencies_table.setCellWidget(row, 0, enabled_checkbox)

        title_item = QTableWidgetItem(component.title)
        title_item.setToolTip(
            self.tr('{0}\nFeature gate: {1}').format(component.id, component.feature_gate)
        )
        self.dependencies_table.setItem(row, 1, title_item)

        source_combo = QComboBox()
        self._fill_source_combo(source_combo, component, advanced=advanced)
        source_combo.currentIndexChanged.connect(
            lambda _index, component_id=component.id, combo=source_combo:
            self._on_source_changed(component_id, combo)
        )
        self.dependencies_table.setCellWidget(row, 2, source_combo)

        status_item = QTableWidgetItem(self._status_text(component.status))
        status_item.setToolTip(component.last_error)
        self.dependencies_table.setItem(row, 3, status_item)
        for column, path in (
            (4, component.path or ""),
            (5, component.detected_global_path or ""),
        ):
            path_item = QTableWidgetItem(path)
            path_item.setToolTip(path)
            self.dependencies_table.setItem(row, column, path_item)
        self.dependencies_table.setItem(
            row,
            6,
            QTableWidgetItem(self._format_mb(component.estimated_local_size_mb)),
        )
        self.dependencies_table.setItem(
            row,
            7,
            QTableWidgetItem(
                self._format_mb(component.estimated_saved_mb_if_global)
            ),
        )

        is_python = self._is_python_component(component.id)
        custom_button = QPushButton(self.tr("Выбрать Python…") if is_python else self.tr("Путь..."))
        set_compact_icon(
            custom_button,
            self.tr("Выбрать Python…") if is_python else self.tr("Выбрать исполняемый файл зависимости"),
            glyph="file-open",
        )
        custom_button.setObjectName(f"runtimePythonChoose_{component.id}" if is_python else f"runtimeCustomPath_{component.id}")
        custom_button.clicked.connect(
            lambda _checked=False, component_id=component.id:
            self._choose_custom_path(component_id)
        )
        custom_button.setEnabled(SOURCE_CUSTOM in component.available_sources)
        custom_button.setVisible(is_python or advanced)
        self.dependencies_table.setCellWidget(row, 8, custom_button)

    def _fill_source_combo(
        self,
        combo: QComboBox,
        component: RuntimeDependencyComponentState,
        *,
        advanced: bool,
    ) -> None:
        options = [
            (SOURCE_LOCAL, self.tr("Локально в ScrephData")),
            (
                SOURCE_GLOBAL,
                self.tr("Найдено глобально")
                if component.global_status == "valid"
                else self.tr("Глобально не найдено"),
            ),
            (SOURCE_CUSTOM, self.tr("Свой путь")),
            (SOURCE_SKIP, self.tr("Не устанавливать")),
        ]
        if advanced or component.selected_source == SOURCE_INSTALL_GLOBAL:
            options.append((SOURCE_INSTALL_GLOBAL, self.tr("Установить глобально")))
        for source, label in options:
            if source in component.available_sources:
                combo.addItem(label, source)
        index = combo.findData(component.selected_source)
        if index < 0:
            # Preserve an unavailable persisted choice visibly until the user
            # explicitly chooses a supported source. Do not rewrite policy.
            combo.addItem(self.tr("Недоступно на этой платформе"), component.selected_source)
            index = combo.count() - 1
            set_combo_item_enabled(combo, index, False)
        combo.setCurrentIndex(max(0, index))

    def _update_summary(self) -> None:
        components = list(self._snapshot.components)
        total = len(components)
        valid = sum(1 for component in components if component.status == "valid")
        missing = sum(1 for component in components if component.status == "missing")
        broken = sum(1 for component in components if component.status == "broken")
        skipped = sum(1 for component in components if component.status == "skipped")
        local_size = sum(
            component.estimated_local_size_mb
            for component in components
            if component.enabled and component.selected_source == SOURCE_LOCAL
        )
        savings = sum(
            component.estimated_saved_mb_if_global
            for component in components
            if component.enabled and component.global_status == "valid"
        )
        self.summary_label.setText(
            self.tr(
                "Компонентов: {total}. Готово: {valid}. Отсутствует: {missing}. "
                "Ошибки: {broken}. Отключено: {skipped}."
            ).format(
                total=total,
                valid=valid,
                missing=missing,
                broken=broken,
                skipped=skipped,
            )
        )
        self.policy_label.setText(
            self.tr(
                "По умолчанию выбран локальный runtime в ScrephData: {size}. "
                "Найденные глобальные компоненты могут сэкономить: {savings}."
            ).format(
                size=self._format_mb(local_size),
                savings=self._format_mb(savings),
            )
        )

    def _populate_package_controls(
        self,
        components: list[RuntimeDependencyComponentState],
    ) -> None:
        self._clear_layout(self.packages_layout)
        self._package_checkboxes.clear()
        self._external_payload_edits.clear()
        self._ml_pack_download_url_edit = None
        self._ml_pack_signer_thumbprint_edit = None
        self._ml_pack_trusted_chain_checkbox = None
        self._ml_pack_publication_preflight_button = None
        self._ml_pack_publication_status_label = None
        self._ml_pack_cache_status_label = None
        self._ml_pack_use_downloaded_button = None
        self._ml_pack_open_cache_button = None
        self._ml_pack_clear_cache_button = None
        self._ml_pack_download_button = None
        components_by_id = {component.id: component for component in components}
        visible = False
        for manifest_component in self._service.manifest.components:
            if not manifest_component.packages:
                continue
            if SOURCE_LOCAL not in manifest_component.available_sources():
                continue
            component_state = components_by_id.get(manifest_component.id)
            if component_state is None:
                continue
            visible = True
            title = QLabel(
                self.tr("{title}: пакеты и размер локальной установки").format(
                    title=component_state.title,
                )
            )
            self.packages_layout.addWidget(title)
            external_row = QHBoxLayout()
            external_label = QLabel(self.tr("Offline pack:"))
            external_row.addWidget(external_label)
            external_edit = QLineEdit()
            external_edit.setText(component_state.external_payload_path)
            external_edit.setPlaceholderText(
                self.tr("Путь к zip или распакованному Screph ML Runtime Pack")
            )
            external_edit.editingFinished.connect(
                lambda component_id=manifest_component.id,
                edit=external_edit: self._on_external_payload_path_changed(
                    component_id,
                    edit.text(),
                )
            )
            external_row.addWidget(external_edit, 1)
            external_button = QPushButton(self.tr("Папка..."))
            set_compact_icon(external_button, self.tr("Выбрать папку pack"), glyph='folder-open')
            external_button.clicked.connect(
                lambda _checked=False,
                component_id=manifest_component.id: self._choose_external_payload_path(
                    component_id,
                )
            )
            external_row.addWidget(external_button)
            external_file_button = QPushButton(self.tr("Файл..."))
            set_compact_icon(external_file_button, self.tr("Выбрать файл pack"), glyph='file-open')
            external_file_button.clicked.connect(
                lambda _checked=False,
                component_id=manifest_component.id: self._choose_external_payload_file(
                    component_id,
                )
            )
            external_row.addWidget(external_file_button)
            verify_external_button = QPushButton(self.tr("Проверить pack"))
            set_compact_icon(verify_external_button, self.tr("Проверить pack"), glyph='shield-check',
                             tooltip=self.tr(
                    "Проверяет zip/папку pack по manifest, lock, SHA-256 и SBOM. "
                    "Zip может быть подготовлен в локальный cache ScrephData."
                ))
            verify_external_button.clicked.connect(
                lambda _checked=False,
                component_id=manifest_component.id: self._verify_external_payload(
                    component_id,
                )
            )
            external_row.addWidget(verify_external_button)
            self.packages_layout.addLayout(external_row)
            self._external_payload_edits[manifest_component.id] = external_edit
            if manifest_component.id == "ml.runtime":
                self._populate_ml_pack_download_controls(component_state)
            for package in manifest_component.packages:
                package_policy = component_state.package_overrides.get(
                    package.id,
                    package.default_settings,
                )
                checkbox = QCheckBox(
                    self.tr("{title} ({size})").format(
                        title=package.title,
                        size=self._format_mb(package.estimated_local_size_mb),
                    )
                )
                checkbox.setChecked(
                    bool(package_policy.get("enabled", package.default_checked))
                )
                checkbox.setToolTip(
                    self.tr(
                        "{description}\nPackage: {package}\nImports: {imports}"
                    ).format(
                        description=package.description,
                        package=package.root_requirement,
                        imports=", ".join(package.import_names),
                    )
                )
                checkbox.toggled.connect(
                    lambda checked,
                    component_id=manifest_component.id,
                    package_id=package.id: self._on_package_enabled_changed(
                        component_id,
                        package_id,
                        checked,
                    )
                )
                self.packages_layout.addWidget(checkbox)
                self._package_checkboxes[(manifest_component.id, package.id)] = checkbox
        self.packages_group.setVisible(visible)

    def _populate_ml_pack_download_controls(
        self,
        component_state: RuntimeDependencyComponentState,
    ) -> None:
        url_row = QHBoxLayout()
        url_label = QLabel(self.tr("Pack/publication URL:"))
        url_row.addWidget(url_label)
        url_edit = QLineEdit()
        url_edit.setText(self._service.load_ml_runtime_pack_download_url())
        url_edit.setPlaceholderText(
            self.tr(
                "https://screph.com/runtime-dependencies/ml.runtime/latest/publication.json"
            )
        )
        url_edit.editingFinished.connect(self._on_ml_pack_download_url_changed)
        url_row.addWidget(url_edit, 1)
        self.packages_layout.addLayout(url_row)
        url_row = QHBoxLayout()
        download_button = QPushButton(self.tr("Скачать pack"))
        set_compact_icon(download_button, self.tr("Скачать pack"), glyph='download',
                         tooltip=self.tr(
                "Принимает URL на publication.json или прямой URL zip. "
                "Скачивает zip и обязательные sidecar-файлы .manifest.json, "
                ".sha256, .p7s и .signature.json, затем проверяет подпись и SBOM."
            ))
        download_button.clicked.connect(
            lambda _checked=False: self._download_external_payload("ml.runtime")
        )
        download_button.setEnabled(self._ml_pack_download_thread is None)
        url_row.addWidget(download_button)
        preflight_button = QPushButton(self.tr("Проверить публикацию"))
        preflight_button.setToolTip(
            self.tr(
                "Скачивает только publication.json. Если указан прямой URL zip, "
                "manifest ищется рядом; если указан latest/publication.json, "
                "archive URL берется из него."
            )
        )
        preflight_button.clicked.connect(
            lambda _checked=False: self._preflight_ml_pack_publication("ml.runtime")
        )
        preflight_button.setEnabled(
            self._ml_pack_publication_thread is None
            and self._ml_pack_download_thread is None
        )
        url_row.addWidget(preflight_button)
        url_row.addStretch(1)
        self.packages_layout.addLayout(url_row)
        self._ml_pack_download_url_edit = url_edit
        self._ml_pack_download_button = download_button
        self._ml_pack_publication_preflight_button = preflight_button

        publication_status = QLabel(self.tr("publication.json еще не проверен."))
        publication_status.setWordWrap(True)
        self.packages_layout.addWidget(publication_status)
        self._ml_pack_publication_status_label = publication_status

        cache_row = QHBoxLayout()
        cache_label = QLabel(
            self._ml_pack_cache_status_text("ml.runtime", component_state)
        )
        cache_label.setWordWrap(True)
        self.packages_layout.addWidget(cache_label)
        use_downloaded_button = QPushButton(self.tr("Использовать скачанный"))
        use_downloaded_button.setToolTip(
            self.tr(
                "Выбирает последний скачанный ML pack из managed download cache "
                "как active Offline pack."
            )
        )
        use_downloaded_button.clicked.connect(self._use_downloaded_ml_pack)
        use_downloaded_button.setEnabled(
            self._ml_pack_download_thread is None
            and self._can_use_downloaded_ml_pack(component_state)
        )
        cache_row.addWidget(use_downloaded_button)
        open_cache_button = QPushButton(self.tr("Открыть папку"))
        set_compact_icon(open_cache_button, self.tr("Открыть папку"), glyph='folder-external',
                         tooltip=self.tr("Открывает управляемый download cache ML pack внутри ScrephData."))
        open_cache_button.clicked.connect(self._open_ml_pack_download_cache)
        cache_row.addWidget(open_cache_button)
        clear_cache_button = QPushButton(self.tr("Очистить скачанный pack"))
        clear_cache_button.setToolTip(
            self.tr(
                "Удаляет скачанный ML pack и sidecar-файлы только из "
                "управляемого download cache внутри ScrephData."
            )
        )
        clear_cache_button.clicked.connect(self._clear_downloaded_ml_pack)
        clear_cache_button.setEnabled(self._ml_pack_download_thread is None)
        cache_row.addWidget(clear_cache_button)
        cache_row.addStretch(1)
        self.packages_layout.addLayout(cache_row)
        self._ml_pack_cache_status_label = cache_label
        self._ml_pack_use_downloaded_button = use_downloaded_button
        self._ml_pack_open_cache_button = open_cache_button
        self._ml_pack_clear_cache_button = clear_cache_button

        advanced_row = QHBoxLayout()
        signer_label = QLabel(self.tr("Signer thumbprint:"))
        advanced_row.addWidget(signer_label)
        signer_edit = QLineEdit()
        signer_edit.setText(
            self._service.load_ml_runtime_pack_expected_signer_thumbprint()
        )
        signer_edit.setPlaceholderText(
            self.tr("Можно оставить пустым, если включен trusted chain")
        )
        signer_edit.editingFinished.connect(
            self._on_ml_pack_signer_thumbprint_changed
        )
        advanced_row.addWidget(signer_edit, 1)
        trusted_checkbox = QCheckBox(self.tr("Требовать trusted chain"))
        trusted_checkbox.setChecked(
            self._service.load_ml_runtime_pack_require_trusted_chain()
        )
        trusted_checkbox.toggled.connect(self._on_ml_pack_trusted_chain_changed)
        advanced_row.addWidget(trusted_checkbox)
        is_advanced = self.advanced_checkbox.isChecked()
        signer_label.setVisible(is_advanced)
        signer_edit.setVisible(is_advanced)
        trusted_checkbox.setVisible(is_advanced)
        self.packages_layout.addLayout(advanced_row)
        self._ml_pack_signer_thumbprint_edit = signer_edit
        self._ml_pack_trusted_chain_checkbox = trusted_checkbox

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            child_layout = item.layout()
            if child_layout is not None:
                self._clear_layout(child_layout)

    @user_settings_action
    def _on_enabled_changed(self, component_id: str, checked: bool) -> None:
        if self._populating:
            return
        try:
            self._service.set_component_enabled(component_id, checked)
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_package_enabled_changed(
        self,
        component_id: str,
        package_id: str,
        checked: bool,
    ) -> None:
        if self._populating:
            return
        try:
            self._service.set_component_package_enabled(
                component_id,
                package_id,
                checked,
            )
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_external_payload_path_changed(
        self,
        component_id: str,
        path_value: str,
    ) -> None:
        if self._populating:
            return
        try:
            self._service.set_component_external_payload_path(
                component_id,
                path_value,
            )
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_ml_pack_download_url_changed(self) -> None:
        if self._populating or self._ml_pack_download_url_edit is None:
            return
        try:
            self._service.set_ml_runtime_pack_download_url(
                self._ml_pack_download_url_edit.text(),
            )
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_ml_pack_signer_thumbprint_changed(self) -> None:
        if self._populating or self._ml_pack_signer_thumbprint_edit is None:
            return
        try:
            self._service.set_ml_runtime_pack_expected_signer_thumbprint(
                self._ml_pack_signer_thumbprint_edit.text(),
            )
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_ml_pack_trusted_chain_changed(self, checked: bool) -> None:
        if self._populating:
            return
        try:
            self._service.set_ml_runtime_pack_require_trusted_chain(checked)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_source_changed(self, component_id: str, combo: QComboBox) -> None:
        if self._populating:
            return
        source = str(combo.currentData() or "")
        try:
            if self._is_python_component(component_id) and source in {SOURCE_GLOBAL, SOURCE_CUSTOM}:
                persisted = self._service.load_policy()[component_id]["selected_source"]
                blocked = combo.blockSignals(True)
                try:
                    combo.setCurrentIndex(combo.findData(persisted))
                finally:
                    combo.blockSignals(blocked)
                self._choose_python_environment(component_id)
                return
            self._service.set_component_source(component_id, source)
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    @user_settings_action
    def _on_advanced_toggled(self, checked: bool) -> None:
        if self._populating:
            return
        try:
            self._service.set_advanced_mode_enabled(checked)
            if self.diagnostics_button is not None:
                self.diagnostics_button.setVisible(checked)
            self._populate_table()
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    def _show_runtime_dependency_diagnostics(self) -> None:
        try:
            payload = {
                "state_path": str(self._service.state_store.path),
                "effective_policy": self._service.load_policy(),
                "last_snapshot": self._snapshot.to_dict(),
            }
            text = json.dumps(payload, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.exception("Failed to build runtime dependency diagnostics")
            notifications.critical(
                self,
                self.tr("Диагностика зависимостей"),
                self.tr("Не удалось собрать диагностику зависимостей:\n{}").format(
                    exc
                ),
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Диагностика зависимостей"))
        dialog.setObjectName("runtimeDependencyDiagnostics")
        dialog.resize(900, 650)
        layout = QVBoxLayout(dialog)
        privacy_note = QLabel(
            self.tr(
                "Диагностика показывает локальный снимок среды и политики. "
                "Данные отображаются только здесь, без отправки данных наружу."
            ),
            dialog,
        )
        privacy_note.setWordWrap(True)
        layout.addWidget(privacy_note)
        text_edit = QPlainTextEdit(dialog)
        text_edit.setReadOnly(True)
        text_edit.setPlainText(text)
        layout.addWidget(text_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        show_non_blocking_dialog(dialog, owner=self)

    @user_settings_action
    def _choose_custom_path(self, component_id: str) -> None:
        if self._is_python_component(component_id):
            self._choose_python_environment(component_id)
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите исполняемый файл зависимости"),
            "",
            self.tr("Исполняемые файлы (*.exe);;Все файлы (*)"),
        )
        if not path:
            return
        try:
            self._service.set_component_custom_path(component_id, path)
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    def _is_python_component(self, component_id: str) -> bool:
        component = self._service.manifest.by_id().get(component_id)
        return component is not None and component.probe_kind != "executable"

    def _choose_python_environment(self, component_id: str) -> None:
        for dialog in self.findChildren(RuntimePythonEnvironmentDialog):
            if dialog.component_id == component_id and dialog.isVisible():
                dialog.raise_()
                dialog.activateWindow()
                return
        dialog = RuntimePythonEnvironmentDialog(self._service, component_id, self)
        dialog.python_selected.connect(self._on_python_environment_selected)
        show_non_blocking_dialog(dialog, owner=self)
        dialog.refresh_candidates()

    def _on_python_environment_selected(self, _path: str) -> None:
        self._load_snapshot(refresh=True)

    def _choose_external_payload_path(self, component_id: str) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self.tr("Выберите папку runtime pack"),
            "",
        )
        if not path:
            return
        try:
            self._service.set_component_external_payload_path(component_id, path)
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    def _choose_external_payload_file(self, component_id: str) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите архив Screph ML Runtime Pack"),
            "",
            self.tr("Zip архивы (*.zip);;Все файлы (*)"),
        )
        if not path:
            return
        try:
            self._service.set_component_external_payload_path(component_id, path)
            self._load_snapshot(refresh=True)
        except RuntimeDependencyServiceError as exc:
            self._show_save_error(exc)

    def _verify_external_payload(self, component_id: str) -> None:
        try:
            self._snapshot = self._service.refresh_status()
            installer = RuntimeDependencyInstaller(manifest=self._service.manifest)
            targets = tuple(
                target
                for target in installer.build_targets(
                    self._snapshot,
                    include_valid=True,
                )
                if target.component_id == component_id
            )
            if not targets:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr(
                        "Для выбранного компонента нет активной локальной установки. "
                        "Включите компонент и выберите локальный источник."
                    ),
                )
                return
            issues = installer.validate_target_payloads(targets)
            if issues:
                issue_text = "\n".join(
                    f"{item.get('component_id')}: {item.get('message')}"
                    for item in issues
                )
                notifications.critical(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Runtime pack не прошел проверку.\n\n{}").format(
                        issue_text
                    ),
                )
                self._load_snapshot(refresh=True)
                return
            notifications.information(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Runtime pack проверен: manifest, lock, SHA-256 и SBOM готовы."),
            )
            self._load_snapshot(refresh=True)
        except Exception as exc:
            logger.exception("Failed to verify runtime dependency external payload")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка проверки runtime pack:\n{}").format(exc),
            )

    def _component_state(
        self,
        component_id: str,
    ) -> RuntimeDependencyComponentState | None:
        for component in self._snapshot.components:
            if component.id == component_id:
                return component
        return None

    def _can_use_downloaded_ml_pack(
        self,
        component_state: RuntimeDependencyComponentState | None = None,
    ) -> bool:
        component_state = component_state or self._component_state("ml.runtime")
        if component_state is None:
            return False
        return bool(
            component_state.downloaded_external_payload_path
            and component_state.external_payload_status != "active_downloaded"
        )

    def _ml_pack_cache_status_text(
        self,
        component_id: str,
        component_state: RuntimeDependencyComponentState | None = None,
    ) -> str:
        component_state = component_state or self._component_state(component_id)
        try:
            cache = inspect_external_pack_download_cache(component_id=component_id)
        except RuntimeExternalPackDownloadError as exc:
            return self.tr("Download cache недоступен: {}").format(exc)
        file_count = len(cache.file_paths) + len(cache.temp_paths)
        if file_count <= 0:
            base = self.tr("Download cache пуст.")
        else:
            base = self.tr("Download cache: {size}, файлов: {count}.").format(
                size=self._format_bytes(cache.total_size_bytes),
                count=file_count,
            )
        if component_state is None:
            return base
        active_path = component_state.external_payload_path or "-"
        downloaded_path = component_state.downloaded_external_payload_path or "-"
        status = component_state.external_payload_status
        if status == "cache_error":
            return self.tr("Download cache недоступен: {}").format(
                component_state.external_payload_error or "unknown"
            )
        if status == "download_canceled":
            message = self.tr("{base}\nПоследняя загрузка отменена: {error}").format(
                base=base,
                error=component_state.external_payload_error or "unknown",
            )
            if component_state.downloaded_external_payload_path:
                message = self.tr(
                    "{message}\nВ cache есть ранее скачанный pack: {path}"
                ).format(
                    message=message,
                    path=component_state.downloaded_external_payload_path,
                )
            return message
        if status == "active_downloaded":
            return self.tr("{base}\nАктивен скачанный pack: {path}").format(
                base=base,
                path=active_path,
            )
        if status == "downloaded_not_selected":
            return self.tr("{base}\nСкачанный pack не выбран: {path}").format(
                base=base,
                path=downloaded_path,
            )
        if status == "active_missing":
            message = self.tr("{base}\nВыбранный pack отсутствует: {path}").format(
                base=base,
                path=active_path,
            )
            if component_state.downloaded_external_payload_path:
                message = self.tr(
                    "{message}\nВ cache есть скачанный pack, но он не выбран."
                ).format(message=message)
            return message
        if (
            status == "active_external"
            and component_state.downloaded_external_payload_path
        ):
            return self.tr(
                "{base}\nАктивен другой offline pack: {path}\n"
                "Скачанный pack в cache не выбран."
            ).format(
                base=base,
                path=active_path,
            )
        return base

    def _refresh_ml_pack_cache_status(self) -> None:
        if self._ml_pack_cache_status_label is not None:
            component_state = self._component_state("ml.runtime")
            self._ml_pack_cache_status_label.setText(
                self._ml_pack_cache_status_text("ml.runtime", component_state)
            )
        if self._ml_pack_use_downloaded_button is not None:
            self._ml_pack_use_downloaded_button.setEnabled(
                self._ml_pack_download_thread is None
                and self._can_use_downloaded_ml_pack()
            )

    def _open_ml_pack_download_cache(self) -> None:
        try:
            cache = inspect_external_pack_download_cache(component_id="ml.runtime")
            cache.download_dir.mkdir(parents=True, exist_ok=True)
            opened = QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(cache.download_dir))
            )
            if not opened:
                raise RuntimeExternalPackDownloadError(
                    f"Failed to open download cache folder: {cache.download_dir}"
                )
        except Exception as exc:
            logger.exception("Failed to open ML runtime pack download cache")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка открытия download cache:\n{}").format(exc),
            )

    def _use_downloaded_ml_pack(self) -> None:
        try:
            cache = inspect_external_pack_download_cache(component_id="ml.runtime")
            archive_path = latest_external_pack_archive_path(cache)
            if archive_path is None:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("В download cache нет скачанного ML runtime pack."),
                )
                self._refresh_ml_pack_cache_status()
                return
            self._service.set_component_external_payload_path(
                "ml.runtime",
                str(archive_path),
            )
            self._load_snapshot(refresh=True)
            notifications.information(
                self,
                self.tr("Компоненты и среды"),
                self.tr(
                    "Скачанный ML runtime pack выбран как active Offline pack.\n\n"
                    "Файл: {path}"
                ).format(path=archive_path),
            )
        except Exception as exc:
            logger.exception("Failed to select downloaded ML runtime pack")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка выбора скачанного ML runtime pack:\n{}").format(exc),
            )

    def _clear_downloaded_ml_pack(self) -> None:
        try:
            if self._ml_pack_download_thread is not None:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Дождитесь завершения загрузки ML runtime pack."),
                )
                return
            cache = inspect_external_pack_download_cache(component_id="ml.runtime")
            file_count = len(cache.file_paths) + len(cache.temp_paths)
            if file_count <= 0:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Download cache уже пуст."),
                )
                self._refresh_ml_pack_cache_status()
                return
            answer = QMessageBox.question(
                self,
                self.tr("Очистка ML runtime pack"),
                self.tr(
                    "Будут удалены скачанный ML pack и sidecar-файлы из "
                    "download cache ScrephData.\n\nРазмер: {size}\nФайлов: {count}\n\n"
                    "Продолжить?"
                ).format(
                    size=self._format_bytes(cache.total_size_bytes),
                    count=file_count,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            removed = clear_external_pack_download_cache(component_id="ml.runtime")
            self._clear_ml_external_payload_if_cache_owned(removed.download_dir)
            self._refresh_ml_pack_cache_status()
            self._load_snapshot(refresh=True)
            notifications.information(
                self,
                self.tr("Компоненты и среды"),
                self.tr(
                    "Download cache очищен.\n\nУдалено: {size}\nФайлов: {count}"
                ).format(
                    size=self._format_bytes(removed.total_size_bytes),
                    count=file_count,
                ),
            )
        except Exception as exc:
            logger.exception("Failed to clear ML runtime pack download cache")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка очистки download cache:\n{}").format(exc),
            )

    def _clear_ml_external_payload_if_cache_owned(self, cache_dir: Path) -> None:
        policy = self._service.load_policy()
        component_policy = policy.get("ml.runtime", {})
        external_payload_path = str(
            component_policy.get("external_payload_path") or ""
        ).strip()
        if not external_payload_path:
            return
        payload_path = Path(external_payload_path).expanduser()
        try:
            payload_path.resolve(strict=False).relative_to(
                cache_dir.resolve(strict=False)
            )
        except ValueError:
            return
        self._service.set_component_external_payload_path("ml.runtime", "")

    def _persist_ml_pack_download_controls(self) -> tuple[str, str, bool]:
        if self._ml_pack_download_url_edit is not None:
            self._service.set_ml_runtime_pack_download_url(
                self._ml_pack_download_url_edit.text()
            )
        if self._ml_pack_signer_thumbprint_edit is not None:
            self._service.set_ml_runtime_pack_expected_signer_thumbprint(
                self._ml_pack_signer_thumbprint_edit.text()
            )
        if self._ml_pack_trusted_chain_checkbox is not None:
            self._service.set_ml_runtime_pack_require_trusted_chain(
                self._ml_pack_trusted_chain_checkbox.isChecked()
            )
        url = self._service.load_ml_runtime_pack_download_url()
        expected_signer = self._service.load_ml_runtime_pack_expected_signer_thumbprint()
        require_trusted_chain = (
            self._service.load_ml_runtime_pack_require_trusted_chain()
        )
        return url, expected_signer, require_trusted_chain

    def _ensure_ml_pack_download_settings_ready(
        self,
        *,
        url: str,
        expected_signer: str,
        require_trusted_chain: bool,
    ) -> bool:
        if SOURCE_LOCAL not in self._service.manifest.component("ml.runtime").available_sources():
            notifications.information(self, self.tr("Компоненты и среды"), self.tr(
                "Установка этого пакета пока недоступна на этой платформе."
            ))
            return False
        if not url:
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr(
                    "URL для ML runtime pack не задан. Укажите HTTPS URL "
                    "на publication.json/zip или задайте SCREPH_ML_RUNTIME_PACK_URL."
                ),
            )
            return False
        if not expected_signer and not require_trusted_chain:
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr(
                    "Политика подписи ML runtime pack неполная. "
                    "Включите trusted chain или укажите signer thumbprint."
                ),
            )
            return False
        return True

    def _preflight_ml_pack_publication(self, component_id: str) -> None:
        try:
            if self._ml_pack_publication_thread is not None:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Проверка publication.json уже выполняется."),
                )
                return
            if self._ml_pack_download_thread is not None:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Дождитесь завершения загрузки ML runtime pack."),
                )
                return
            if component_id != "ml.runtime":
                raise RuntimeDependencyServiceError(
                    f"Publication preflight is not configured for {component_id}"
                )
            url, expected_signer, require_trusted_chain = (
                self._persist_ml_pack_download_controls()
            )
            if not self._ensure_ml_pack_download_settings_ready(
                url=url,
                expected_signer=expected_signer,
                require_trusted_chain=require_trusted_chain,
            ):
                return
            if self._ml_pack_publication_status_label is not None:
                self._ml_pack_publication_status_label.setText(
                    self.tr("Проверка publication.json...")
                )
            self._set_ml_pack_publication_preflight_running(True)
            thread = QThread()
            worker = RuntimeExternalPackPublicationPreflightWorker(
                archive_url=url,
                component_id=component_id,
                expected_signer_thumbprint=expected_signer,
                require_trusted_chain=require_trusted_chain,
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.completed.connect(self._on_ml_pack_publication_preflight_completed)
            worker.failed.connect(self._on_ml_pack_publication_preflight_failed)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            self._ml_pack_publication_thread = thread
            self._ml_pack_publication_worker = worker
            retained = self._retain_pack_transfer(thread, worker)
            retained.finished.connect(self._clear_ml_pack_publication_preflight_job)
            thread.start()
        except Exception as exc:
            logger.exception("Failed to preflight ML runtime pack publication")
            self._set_ml_pack_publication_preflight_running(False)
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка проверки publication.json:\n{}").format(exc),
            )

    def _on_ml_pack_publication_preflight_completed(
        self,
        result: RuntimeExternalPackPublicationManifest,
    ) -> None:
        if self._runtime_status_closed:
            return
        details = self._format_publication_preflight_details(result)
        if self._ml_pack_publication_status_label is not None:
            self._ml_pack_publication_status_label.setText(details)
        notifications.information(
            self,
            self.tr("Компоненты и среды"),
            self.tr("publication.json проверен.\n\n{}").format(details),
        )

    def _on_ml_pack_publication_preflight_failed(self, message: str) -> None:
        if self._runtime_status_closed:
            return
        if self._ml_pack_publication_status_label is not None:
            self._ml_pack_publication_status_label.setText(
                self.tr("publication.json не прошел проверку: {}").format(message)
            )
        notifications.critical(
            self,
            self.tr("Компоненты и среды"),
            self.tr("publication.json не прошел проверку:\n{}").format(message),
        )

    def _format_publication_preflight_details(
        self,
        result: RuntimeExternalPackPublicationManifest,
    ) -> str:
        signer = result.signature_signer_thumbprint or (
            result.signature_expected_signer_thumbprint
        )
        signer_subject = result.signature_signer_subject or "-"
        certificate_window = "{} - {}".format(
            result.signature_certificate_not_before_utc or "?",
            result.signature_certificate_not_after_utc or "?",
        )
        chain = (
            self.tr("да")
            if result.signature_trusted_chain_required
            else self.tr("нет")
        )
        sidecars = self._format_publication_sidecar_details(result)
        signature_policy = self._format_publication_signature_policy(result)
        install_size_bytes = self._component_estimated_install_size_bytes(
            result.component_id
        )
        total_size_bytes = result.download_cache_size_bytes + install_size_bytes
        return self.tr(
            "Version: {version}\n"
            "Channel: {channel}\n"
            "Publication manifest URL: {manifest_url}\n"
            "Archive: {archive} ({size})\n"
            "Archive URL: {archive_url}\n"
            "Required sidecars:\n{sidecars}\n"
            "Download cache: {cache_size}\n"
            "Wheelhouse payload: {wheelhouse_size}\n"
            "Estimated local install: {install_size}\n"
            "Estimated total disk usage: {total_size}\n"
            "SBOM packages: {packages}\n"
            "Signature policy: {signature_policy}\n"
            "Signer: {subject} ({signer})\n"
            "Certificate: {certificate}\n"
            "Trusted chain required: {chain}"
        ).format(
            version=result.version or "-",
            channel=result.channel or "-",
            manifest_url=result.manifest_url or "-",
            archive=result.archive_filename or "-",
            archive_url=result.archive_url or "-",
            size=self._format_bytes(result.archive_size_bytes),
            sidecars=sidecars,
            cache_size=self._format_bytes(result.download_cache_size_bytes),
            wheelhouse_size=self._format_bytes(result.sbom_wheelhouse_size_bytes),
            install_size=self._format_bytes(install_size_bytes),
            total_size=self._format_bytes(total_size_bytes),
            packages=result.sbom_package_count,
            signature_policy=signature_policy,
            subject=signer_subject,
            signer=signer or "-",
            certificate=certificate_window,
            chain=chain,
        )

    def _format_publication_sidecar_details(
        self,
        result: RuntimeExternalPackPublicationManifest,
    ) -> str:
        payload = result.raw_payload if isinstance(result.raw_payload, dict) else {}
        sidecars = payload.get("sidecars")
        if not isinstance(sidecars, dict):
            return self.tr("  - sidecars block is missing")
        lines: list[str] = []
        labels = {
            "manifest": ".manifest.json",
            "sha256": ".sha256",
            "signature": ".p7s",
            "signature_metadata": ".signature.json",
        }
        for key in ("manifest", "sha256", "signature", "signature_metadata"):
            sidecar = sidecars.get(key)
            if not isinstance(sidecar, dict):
                lines.append(
                    self.tr("  - {label}: missing").format(
                        label=labels.get(key, key),
                    )
                )
                continue
            filename = str(sidecar.get("filename") or labels.get(key, key))
            size = self._format_bytes(int(sidecar.get("size_bytes") or 0))
            url = str(sidecar.get("url") or "-")
            lines.append(f"  - {filename} ({size}): {url}")
        return "\n".join(lines)

    def _format_publication_signature_policy(
        self,
        result: RuntimeExternalPackPublicationManifest,
    ) -> str:
        expected = result.signature_expected_signer_thumbprint or "-"
        chain = (
            self.tr("trusted chain")
            if result.signature_trusted_chain_required
            else self.tr("thumbprint-only")
        )
        return self.tr("{chain}; expected signer: {expected}").format(
            chain=chain,
            expected=expected,
        )

    def _component_estimated_install_size_bytes(self, component_id: str) -> int:
        for component in self._snapshot.components:
            if component.id == component_id:
                return max(0, int(component.estimated_local_size_mb or 0)) * 1024 * 1024
        return 0

    def _clear_ml_pack_publication_preflight_job(self) -> None:
        self._ml_pack_publication_thread = None
        self._ml_pack_publication_worker = None
        if not isValid(self) or self._runtime_status_closed:
            return
        self._set_ml_pack_publication_preflight_running(False)

    def _set_ml_pack_publication_preflight_running(self, running: bool) -> None:
        if self._ml_pack_publication_preflight_button is not None:
            self._ml_pack_publication_preflight_button.setEnabled(not running)
        if self._ml_pack_download_button is not None:
            self._ml_pack_download_button.setEnabled(
                not running and self._ml_pack_download_thread is None
            )

    def _download_external_payload(self, component_id: str) -> None:
        try:
            if self._ml_pack_download_thread is not None:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Загрузка ML runtime pack уже выполняется."),
                )
                return
            if component_id != "ml.runtime":
                raise RuntimeDependencyServiceError(
                    f"Download is not configured for {component_id}"
                )
            url, expected_signer, require_trusted_chain = (
                self._persist_ml_pack_download_controls()
            )
            if not self._ensure_ml_pack_download_settings_ready(
                url=url,
                expected_signer=expected_signer,
                require_trusted_chain=require_trusted_chain,
            ):
                return
            progress = QProgressDialog(
                self.tr("Скачивание ML runtime pack..."),
                self.tr("Отмена"),
                0,
                100,
                self,
            )
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(0)
            progress.canceled.connect(self._cancel_ml_pack_download)
            self._ml_pack_download_progress = progress
            self._set_ml_pack_download_running(True)

            thread = QThread()
            worker = RuntimeExternalPackDownloadWorker(
                archive_url=url,
                component_id=component_id,
                expected_signer_thumbprint=expected_signer,
                require_trusted_chain=require_trusted_chain,
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.progress.connect(self._on_ml_pack_download_progress)
            worker.completed.connect(
                lambda result, target_component_id=component_id:
                self._on_ml_pack_download_completed(target_component_id, result)
                if isValid(self) and not self._runtime_status_closed else None
            )
            worker.failed.connect(self._on_ml_pack_download_failed)
            worker.canceled.connect(self._on_ml_pack_download_canceled)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            self._ml_pack_download_thread = thread
            self._ml_pack_download_worker = worker
            retained = self._retain_pack_transfer(thread, worker)
            retained.finished.connect(self._clear_ml_pack_download_job)
            thread.start()
        except Exception as exc:
            logger.exception("Failed to download runtime dependency external payload")
            self._close_ml_pack_download_progress()
            self._set_ml_pack_download_running(False)
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка загрузки runtime pack:\n{}").format(exc),
            )

    def _cancel_ml_pack_download(self) -> None:
        worker = self._ml_pack_download_worker
        if worker is not None:
            worker.cancel()
        progress = self._ml_pack_download_progress
        if progress is not None:
            progress.setLabelText(self.tr("Отмена загрузки ML runtime pack..."))

    def _on_ml_pack_download_progress(
        self,
        label: str,
        bytes_read: int,
        total: int,
    ) -> None:
        if self._runtime_status_closed:
            return
        progress = self._ml_pack_download_progress
        if progress is None:
            return
        progress.setLabelText(
            self.tr("Скачивание {label}: {done} / {total}").format(
                label=label,
                done=self._format_bytes(bytes_read),
                total=self._format_bytes(total) if total else "?",
            )
        )
        if total > 0:
            progress.setValue(min(100, int(bytes_read * 100 / total)))
        else:
            progress.setValue(0)

    def _on_ml_pack_download_completed(self, component_id: str, result: object) -> None:
        if self._runtime_status_closed:
            return
        self._close_ml_pack_download_progress(final_value=100)
        try:
            self._service.set_component_external_payload_path(
                component_id,
                str(result.archive_path),
            )
            self._load_snapshot(refresh=True)
            self._refresh_ml_pack_cache_status()
            signer = result.signature_payload.get("live_signature", {})
            signer_thumbprint = ""
            if isinstance(signer, dict):
                signer_thumbprint = str(signer.get("signer_thumbprint") or "")
            notifications.information(
                self,
                self.tr("Компоненты и среды"),
                self.tr(
                    "ML runtime pack скачан и проверен.\n\nФайл: {path}\nSigner: {signer}"
                ).format(path=result.archive_path, signer=signer_thumbprint or "-"),
            )
        except Exception as exc:
            logger.exception("Failed to save downloaded runtime dependency pack")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("ML runtime pack скачан, но путь не сохранен:\n{}").format(
                    exc
                ),
            )

    def _on_ml_pack_download_failed(self, message: str) -> None:
        if self._runtime_status_closed:
            return
        self._close_ml_pack_download_progress()
        self._refresh_ml_pack_cache_status()
        notifications.critical(
            self,
            self.tr("Компоненты и среды"),
            self.tr("Ошибка загрузки runtime pack:\n{}").format(message),
            help_topic="models",
        )

    def _on_ml_pack_download_canceled(self, message: str) -> None:
        if self._runtime_status_closed:
            return
        self._close_ml_pack_download_progress()
        try:
            self._snapshot = (
                self._service.mark_component_external_payload_download_canceled(
                    "ml.runtime",
                    message,
                )
            )
        except Exception as exc:
            logger.exception("Failed to persist ML runtime pack cancel state")
            notifications.warning(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Загрузка отменена, но состояние не сохранено:\n{}").format(
                    exc
                ),
            )
        self._refresh_ml_pack_cache_status()
        self.status_label.setText(
            self.tr("Загрузка ML runtime pack отменена: {}").format(message)
        )
        notifications.information(
            self,
            self.tr("Компоненты и среды"),
            self.tr(
                "Загрузка ML runtime pack отменена. Временные файлы очищены."
            ),
        )

    def _close_ml_pack_download_progress(self, *, final_value: int | None = None) -> None:
        progress = self._ml_pack_download_progress
        if progress is None:
            return
        if final_value is not None:
            progress.setValue(final_value)
        progress.close()

    def _clear_ml_pack_download_job(self) -> None:
        self._ml_pack_download_thread = None
        self._ml_pack_download_worker = None
        self._ml_pack_download_progress = None
        if not isValid(self) or self._runtime_status_closed:
            return
        self._set_ml_pack_download_running(False)

    def _set_ml_pack_download_running(self, running: bool) -> None:
        if self._ml_pack_download_button is not None:
            self._ml_pack_download_button.setEnabled(not running)
        if self._ml_pack_publication_preflight_button is not None:
            self._ml_pack_publication_preflight_button.setEnabled(
                not running and self._ml_pack_publication_thread is None
            )
        if self._ml_pack_use_downloaded_button is not None:
            self._ml_pack_use_downloaded_button.setEnabled(
                not running and self._can_use_downloaded_ml_pack()
            )
        if self._ml_pack_open_cache_button is not None:
            self._ml_pack_open_cache_button.setEnabled(not running)
        if self._ml_pack_clear_cache_button is not None:
            self._ml_pack_clear_cache_button.setEnabled(not running)

    def _use_detected_globals(self) -> None:
        self._queue_status_check("globals")

    def _install_local_dependencies(self) -> None:
        if self._status_job.is_running:
            return
        if self._install_job.is_running:
            if self._install_job.cleanup_error_code:
                self._install_job.retry_cleanup()
            else:
                self._install_job.cancel(self.tr("Операция с runtime-компонентами отменена."))
            return
        try:
            snapshot = self._snapshot
            selected_ids = self._selected_component_ids()
            installer = RuntimeDependencyInstaller(manifest=self._service.manifest)
            targets = installer.build_targets(
                snapshot,
                include_valid=bool(selected_ids),
            )
            if selected_ids:
                targets = tuple(
                    target for target in targets if target.component_id in selected_ids
                )
            if not targets:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Нет выбранных локальных зависимостей для установки."),
                )
                return
            self._service.require_current_policy(snapshot)
            component_states = {
                component.id: component for component in snapshot.components
            }
            operation = installer.create_install_operation(targets, component_states=component_states)
            self._start_runtime_mutation(operation, kind="install")
        except Exception as exc:
            if self._install_job.is_running:
                self._install_request = self._install_job.active_request
                self._set_install_busy(True)
            logger.exception("Failed to install local runtime dependencies")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка установки зависимостей:\n{}").format(exc),
            )

    def _start_runtime_mutation(self, operation, *, kind):
        service = self._service
        self._mutation_kind = kind
        self._install_operation = operation  # Publish before QThread start.
        # A plain per-job receipt crosses only after the worker's finished
        # signal. Keep it even if QtJob observes a late cancellation.
        projection_outcome = {}
        self._mutation_projection = projection_outcome

        def execute(_request, _token):
            outcome = operation.run(wait_for_cleanup=True)
            result = outcome.result
            projection_error = ""
            try:
                # These are confirmed target facts, including partial success
                # before another target failed or cancellation was observed.
                if result.refreshed_snapshot is not None:
                    service.state_store.save(result.refreshed_snapshot)
                if kind == "remove" and result.ok:
                    service.refresh_status(save=True)
            except Exception as error:
                logger.exception("Runtime mutation completed with a status projection error")
                projection_error = str(error)
            projection = RuntimeMutationProjection(result, projection_error)
            projection_outcome["receipt"] = projection
            if result.code == "install_cancelled":
                raise JobCancelled(result.message)
            if not result.ok:
                # Keep the primary mutation error even when a late Cancel
                # arrives before QtJob's final cancellation checkpoint.
                raise RuntimeError(f"{result.code}: {result.message}\n{result.errors}\n{result.log_path}")
            return projection

        self._install_request = self._install_job.start(
            f"runtime_dependency_{kind}", execute, resource=operation)
        self._set_install_busy(True)

    def _set_install_busy(self, busy):
        for widget in (self.refresh_button, self.remove_local_button, self.use_detected_globals_button,
                       self.advanced_checkbox, self.dependencies_table, self.packages_group):
            widget.setEnabled(not busy)
        self.retranslate_ui()
        self._update_status_controls()

    def _on_install_cleanup_blocked(self, request, _code):
        if self._install_request is not None and request.generation == self._install_request.generation:
            self.retranslate_ui()

    def _on_install_finished(self, job_result):
        request = self._install_request
        if request is None or request.generation != job_result.request.generation:
            return
        removing = self._mutation_kind == "remove"
        projection = (self._mutation_projection or {}).get("receipt")
        self._mutation_projection = None
        self._install_request = None
        self._install_operation = None
        self._set_install_busy(False)
        self._load_snapshot(refresh=False)
        if projection is None:
            if job_result.error and job_result.error.code.value == "cancelled":
                return
            message = job_result.error.message if job_result.error else ""
            notifications.critical(self, self.tr("Компоненты и среды"),
                                   (self.tr("Ошибка удаления зависимостей:\n{}") if removing else
                                    self.tr("Ошибка установки зависимостей:\n{}")).format(message))
            return
        result = projection.result
        if result.code == "install_cancelled" and not projection.projection_error:
            return
        if not result.ok:
            message = f"{result.code}: {result.message}\n{result.errors}\n{result.log_path}"
            if projection.projection_error:
                message += "\n" + self.tr("Статус не обновлён: {}").format(projection.projection_error)
            notifications.critical(
                self, self.tr("Компоненты и среды"),
                (self.tr("Ошибка удаления зависимостей:\n{}") if removing else
                 self.tr("Ошибка установки зависимостей:\n{}")).format(message))
            return
        if projection.projection_error:
            notifications.warning(
                self, self.tr("Компоненты и среды"),
                self.tr("Операция завершена, статус не обновлён.\n{error}\nЛог: {log}")
                .format(error=projection.projection_error, log=result.log_path))
            return
        notifications.information(self, self.tr("Компоненты и среды"),
                                  (self.tr("Удаление завершено.\nЛог: {}") if removing else
                                   self.tr("Установка завершена.\nЛог: {}")).format(result.log_path))

    def _remove_local_dependencies(self) -> None:
        if self._status_job.is_running or self._install_job.is_running:
            return
        try:
            snapshot = self._snapshot
            selected_ids = self._selected_component_ids()
            if not selected_ids:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Выберите локальные компоненты для удаления."),
                )
                return
            installer = RuntimeDependencyInstaller(manifest=self._service.manifest)
            targets = installer.build_remove_targets(
                snapshot,
                selected_component_ids=sorted(selected_ids),
            )
            if not targets:
                notifications.information(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Для выбранных компонентов нет локальных данных удаления."),
                )
                self._load_snapshot(refresh=True)
                return
            remove_issues = installer.validate_remove_targets(
                targets,
                snapshot=snapshot,
            )
            if remove_issues:
                issue_text = "\n".join(
                    f"{item.get('component_id')}: {item.get('message')}"
                    for item in remove_issues
                )
                notifications.critical(
                    self,
                    self.tr("Компоненты и среды"),
                    self.tr("Нельзя удалить выбранные компоненты.\n\n{}").format(
                        issue_text
                    ),
                )
                return
            target_names = "\n".join(
                f"- {target.title} ({target.component_id})" for target in targets
            )
            answer = QMessageBox.question(
                self,
                self.tr("Удаление зависимостей"),
                self.tr(
                    "Будут удалены локальные runtime-данные выбранных компонентов "
                    "из ScrephData.\n\n{targets}\n\nПродолжить?"
                ).format(targets=target_names),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            if self._status_job.is_running or self._install_job.is_running:
                return
            self._service.require_current_policy(snapshot)
            operation = installer.create_remove_operation(targets, snapshot=snapshot)
            self._start_runtime_mutation(operation, kind="remove")
        except Exception as exc:
            if self._install_job.is_running:
                self._install_request = self._install_job.active_request
                self._set_install_busy(True)
            logger.exception("Failed to remove local runtime dependencies")
            notifications.critical(
                self,
                self.tr("Компоненты и среды"),
                self.tr("Ошибка удаления зависимостей:\n{}").format(exc),
            )

    def _selected_component_ids(self) -> set[str]:
        selected: set[str] = set()
        for index in self.dependencies_table.selectionModel().selectedRows():
            row = index.row()
            item = self.dependencies_table.item(row, 1)
            if item is None:
                continue
            tooltip = str(item.toolTip() or "")
            component_id = tooltip.splitlines()[0].strip()
            if component_id:
                selected.add(component_id)
        return selected

    def focus_component(self, component_id: str) -> bool:
        component_id = str(component_id or "").strip()
        if not component_id:
            return False
        if not self._snapshot.components:
            self._load_snapshot(refresh=False)
        for row in range(self.dependencies_table.rowCount()):
            item = self.dependencies_table.item(row, 1)
            if item is None:
                continue
            tooltip = str(item.toolTip() or "")
            if tooltip.splitlines()[0].strip() != component_id:
                continue
            self.dependencies_table.selectRow(row)
            self.dependencies_table.scrollToItem(item)
            return True
        logger.error("Runtime dependency component is not visible: %s", component_id)
        return False

    def _show_save_error(self, exc: Exception) -> None:
        logger.exception("Failed to save runtime dependency settings")
        self.status_label.setText(
            self.tr("Ошибка сохранения настройки зависимости: {}").format(exc)
        )
        notifications.critical(
            self,
            self.tr("Компоненты и среды"),
            self.tr("Не удалось сохранить настройку:\n{}").format(exc),
        )

    def _status_text(self, status: str) -> str:
        mapping = {
            "valid": self.tr("Готово"),
            "missing": self.tr("Отсутствует"),
            "broken": self.tr("Ошибка"),
            "unknown": self.tr("Не проверено"),
            "unavailable": self.tr("Недоступно на этой платформе"),
            "skipped": self.tr("Отключено"),
        }
        return mapping.get(status, status)

    def _format_mb(self, value: int) -> str:
        value = max(0, int(value or 0))
        if value >= 1024:
            return f"{value / 1024:.1f} GB"
        return f"{value} MB"

    def _format_bytes(self, value: int) -> str:
        value = max(0, int(value or 0))
        if value >= 1024 * 1024 * 1024:
            return f"{value / (1024 * 1024 * 1024):.1f} GB"
        if value >= 1024 * 1024:
            return f"{value / (1024 * 1024):.1f} MB"
        if value >= 1024:
            return f"{value / 1024:.1f} KB"
        return f"{value} B"

    def load_config(self, config_data):
        _ = config_data
        self._load_snapshot(refresh=False)

    def get_config(self):
        return {"runtime_dependencies": self._service.load_policy()}

    def retranslate_ui(self) -> None:
        if not hasattr(self, "summary_group"):
            return
        self.summary_group.setTitle(self.tr("Состояние компонентов и сред"))
        self.dependencies_group.setTitle(self.tr("Компоненты"))
        self.packages_group.setTitle(self.tr("Пакеты зависимостей ML"))
        set_compact_icon(self.refresh_button, self.tr("Проверить заново"), glyph='refresh')
        if self._install_job.is_running:
            label = (self.tr("Повторить освобождение ресурсов") if self._install_job.cleanup_error_code
                     else self.tr("Отменить удаление") if self._mutation_kind == "remove"
                     else self.tr("Отменить установку"))
        else:
            label = self.tr("Установить/починить локально")
        self.install_local_button.setText(label)
        self.install_local_button.setObjectName("runtime_dependency_install")
        self.remove_local_button.setText(self.tr("Удалить локально"))
        self.use_detected_globals_button.setText(
            self.tr("Использовать найденные глобально")
        )
        self.advanced_checkbox.setText(self.tr("Расширенные настройки"))
        if self.diagnostics_button is not None:
            self.diagnostics_button.setText(self.tr("Диагностика"))
            self.diagnostics_button.setToolTip(
                self.tr(
                    "Показывает действующие настройки и последнее состояние "
                    "компонентов и сред."
                )
            )
        self.dependencies_table.setHorizontalHeaderLabels(
            [
                self.tr("Вкл."),
                self.tr("Компонент"),
                self.tr("Источник"),
                self.tr("Статус"),
                self.tr("Выбранный путь"),
                self.tr("Глобальный путь"),
                self.tr("Размер"),
                self.tr("Экономия"),
                self.tr("Среда / путь"),
            ]
        )
        self._update_summary()
        if self._snapshot.components:
            self._populate_table()
        self._update_status_controls()
        for dialog in self.findChildren(RuntimePythonEnvironmentDialog):
            dialog.retranslate_ui()
