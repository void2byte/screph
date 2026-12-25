"""Explicit weights and runtime preparation for the selected sequence model.

The GUI performs only a cheap file-size inspection. Integrity verification,
downloads and isolated model loading belong to cancellable background jobs.
"""

from __future__ import annotations

import json
from queue import Empty, SimpleQueue

from PySide6.QtCore import QCoreApplication, QTimer, Slot
from PySide6.QtWidgets import QGroupBox, QGridLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from runtime.qt_jobs import JobStatus, QtJobController
from screen_selector.cv.methods.runtime_dependency_ui import open_runtime_dependency_settings_from_panel
from utils.server_client import download_url_to_file
from vision.sequence_models.assets import sequence_model_asset


class SequenceModelSetupCard(QGroupBox):
    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self.setObjectName("sequence_model_setup")
        self._panel = panel
        self._environment = None
        self._descriptor = None
        self._params = {}
        self._context_key = ""
        self._status = ""
        self._detail = ""
        self._progress_queue = SimpleQueue()
        self._jobs = QtJobController(self, current_context_revision=lambda: self._context_key)
        self._jobs.finished.connect(self._finished)
        self._jobs.idle.connect(self._idle)
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._drain_progress)
        layout = QVBoxLayout(self)
        self.asset_label = QLabel(self)
        self.asset_label.setWordWrap(True)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("sequence_model_status")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("sequence_model_progress")
        self.progress.hide()
        layout.addWidget(self.asset_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)
        buttons = QGridLayout()
        self.install_button = QPushButton(self)
        self.check_button = QPushButton(self)
        self.dependencies_button = QPushButton(self)
        self.cancel_button = QPushButton(self)
        for index, (button, name) in enumerate(((self.install_button, "install"), (self.check_button, "check"),
                             (self.dependencies_button, "dependencies"), (self.cancel_button, "cancel"))):
            button.setObjectName(f"sequence_model_{name}")
            buttons.addWidget(button, index // 2, index % 2)
        layout.addLayout(buttons)
        self.install_button.clicked.connect(self._install)
        self.check_button.clicked.connect(self._check)
        self.cancel_button.clicked.connect(self._cancel)
        self.dependencies_button.clicked.connect(self._open_dependencies)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        self.retranslate_ui()
        self.hide()

    @property
    def is_running(self):
        return self._jobs.is_running

    def bind_selection(self, descriptor, params, environment):
        adapter_id = str(getattr(descriptor, "model_adapter_id", "") or "")
        params = dict(params)
        key = json.dumps((adapter_id, params), sort_keys=True)
        changed = key != self._context_key or environment is not self._environment
        if changed and self.is_running:
            self._jobs.cancel("Sequence model selection changed.")
        self._context_key = key
        self._environment = environment
        self._descriptor = descriptor
        self._params = params
        self.setVisible(bool(adapter_id))
        if not adapter_id:
            return
        if changed:
            self._detail = ""
            self._inspect_file()
        self.retranslate_ui()

    def _inspect_file(self):
        if self._environment is None:
            self._status = "environment_missing"
            return
        try:
            asset = sequence_model_asset(str(self._params.get("model_id", "")))
            path = self._environment.model_path(asset.model_id)
            self._status = "unchecked" if path.is_file() and path.stat().st_size == asset.size_bytes else (
                "broken" if path.exists() else "missing")
        except Exception as exc:
            self._status = "failed"
            self._detail = f"{type(exc).__name__}: {exc}"

    def retranslate_ui(self):
        self.setTitle(self.tr("Подготовка модели"))
        self.install_button.setText(self.tr("Установить веса"))
        self.check_button.setText(self.tr("Проверить модель"))
        self.dependencies_button.setText(self.tr("Зависимости"))
        self.cancel_button.setText(self.tr("Отмена"))
        self.install_button.setToolTip(self.tr("Загрузить официальные веса и проверить размер и SHA-256."))
        self.check_button.setToolTip(self.tr("Проверить веса и загрузить модель в выбранной среде на выбранном устройстве."))
        self.dependencies_button.setToolTip(self.tr("Открыть выбор среды и установку пакетов ML runtime."))
        if getattr(self._descriptor, "model_adapter_id", ""):
            try:
                asset = sequence_model_asset(str(self._params.get("model_id", "")))
                self.asset_label.setText(self.tr("{model} · {size:.1f} МБ · лицензия кода {license}").format(
                    model=asset.display_name, size=asset.size_bytes / 1_000_000, license=asset.license_id))
                self.asset_label.setToolTip(asset.terms_url)
            except Exception:
                self.asset_label.setText(self.tr("Модель не найдена в каталоге весов."))
        labels = {
            "environment_missing": self.tr("Среда модели не подключена. Откройте настройки зависимостей."),
            "missing": self.tr("Веса отсутствуют. Установите веса, затем проверьте модель."),
            "broken": self.tr("Размер весов не совпадает с каталогом. Переустановите веса."),
            "unchecked": self.tr("Веса найдены. Проверка целостности и загрузки модели ещё не выполнена."),
            "installing": self.tr("Загрузка и проверка весов…"),
            "checking": self.tr("Проверка весов, среды и устройства…"),
            "checked": self.tr("Модель успешно загружена в выбранной среде на выбранном устройстве."),
            "cancelled": self.tr("Подготовка модели отменена."),
            "failed": self.tr("Подготовка модели завершилась ошибкой."),
        }
        self.status_label.setText(labels.get(self._status, "") + (f"\n{self._detail}" if self._detail else ""))
        self._update_buttons()

    def _update_buttons(self):
        busy = self.is_running
        enabled = self._environment is not None and bool(getattr(self._descriptor, "model_adapter_id", ""))
        self.install_button.setEnabled(enabled and not busy)
        self.check_button.setEnabled(enabled and not busy)
        self.dependencies_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.cancel_button.setVisible(busy)

    def _start(self, operation, execute):
        self._detail = ""
        try:
            self._jobs.start(operation, execute, context_revision=self._context_key)
        except Exception as exc:
            self._status = "failed"
            self._detail = f"{type(exc).__name__}: {exc}"
        else:
            self._status = "installing" if operation == "sequence_model_install" else "checking"
            self.progress.setRange(0, 0)
            self.progress.show()
            self._timer.start()
        self.retranslate_ui()

    @Slot()
    def _install(self):
        if self._environment is None or self.is_running:
            return
        try:
            asset = sequence_model_asset(str(self._params.get("model_id", "")))
        except Exception as exc:
            self._status, self._detail = "failed", str(exc)
            self.retranslate_ui()
            return
        environment, queue, key = self._environment, self._progress_queue, self._context_key
        def execute(_request, token):
            def cancellation_requested():
                token.checkpoint()
                return False
            def download_to(path):
                token.checkpoint()
                download_url_to_file(url=asset.url, destination=path, label=asset.display_name,
                    max_bytes=asset.size_bytes,
                    allowed_redirect_hosts=("release-assets.githubusercontent.com", "objects.githubusercontent.com"),
                    progress_callback=lambda _label, received, total: queue.put((key, received, total)),
                    cancellation_callback=cancellation_requested)
                token.checkpoint()
            path = environment.install_model(asset.model_id, download_to)
            token.checkpoint()
            return str(path)
        self._start("sequence_model_install", execute)

    @Slot()
    def _check(self):
        if self._environment is None or self.is_running:
            return
        environment = self._environment
        params = dict(self._params)
        adapter_id = self._descriptor.model_adapter_id
        parameters = {param.name: params[param.name] for param in self._descriptor.params
                      if param.name not in {"model_id", "device"} and param.name in params}
        def execute(_request, token):
            token.checkpoint()
            try:
                result = environment.check_model(str(params["model_id"]), adapter_id,
                    str(params.get("device", "cpu")), parameters=parameters,
                    cancellation_callback=lambda: token.is_cancelled)
            except Exception:
                token.checkpoint()
                raise
            token.checkpoint()
            return result
        self._start("sequence_model_check", execute)

    @Slot()
    def _cancel(self):
        self._jobs.cancel("Sequence model preparation cancelled.")
        self.cancel_button.setEnabled(False)

    @Slot()
    def _open_dependencies(self):
        component_id = getattr(self._descriptor, "runtime_component_id", "ml.runtime") or "ml.runtime"
        if not open_runtime_dependency_settings_from_panel(self._panel, component_id):
            self._status = "failed"
            self._detail = self.tr("Не удалось открыть настройки зависимостей.")
            self.retranslate_ui()

    @Slot()
    def _drain_progress(self):
        latest = None
        while True:
            try:
                progress = self._progress_queue.get_nowait()
            except Empty:
                break
            if progress[0] == self._context_key:
                latest = progress
        if latest is not None:
            _, received, total = latest
            if total > 0:
                self.progress.setRange(0, 100)
                self.progress.setValue(min(100, int(received * 100 / total)))

    @Slot(object)
    def _finished(self, result):
        if result.status == JobStatus.STALE or result.request.context_revision != self._context_key:
            return
        if result.status == JobStatus.CANCELLED:
            self._status = "cancelled"
        elif result.status != JobStatus.SUCCEEDED:
            self._status = "failed"
            self._detail = result.error.message if result.error else ""
        elif result.request.operation == "sequence_model_install":
            self._inspect_file()
        else:
            report = dict(result.value or {})
            success = report.get("status") == "valid"
            self._status = "checked" if success else "failed"
            self._detail = "" if success else str(report.get("error") or report.get("reason") or report.get("status") or "")
        self.retranslate_ui()

    @Slot(object)
    def _idle(self, _request):
        self._timer.stop()
        self._drain_progress()
        self.progress.hide()
        self._update_buttons()

    @Slot()
    def shutdown(self):
        self._timer.stop()
        self._jobs.shutdown()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
