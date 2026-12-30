"""GUI defaults for image-training launchers and the optional Ray executor."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from gui.base_tab import BaseTab
from settings_modules.history_ui_actions import user_settings_action
from project_core import canonical_json_digest
from runtime.dependencies import RuntimeDependencyService
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from utils.screph_version import __version__ as SCREPH_VERSION
from training_experiments.execution import RAY_EXECUTOR, TrainingExecutionRequest
from training_experiments.ray_preflight import (
    RayClusterPreflightResult,
    run_managed_ray_cluster_preflight,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.information_popover import InformationButton


class TrainingExecutionSettingsTab(BaseTab):
    settings_changed = Signal()

    def __init__(self, settings_manager, parent=None) -> None:
        super().__init__(parent, settings_manager=settings_manager)
        self.settings_manager = settings_manager
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=settings_manager,
        )
        self._ray_probe = QtJobController(
            self,
            current_context_revision=self._ray_probe_context_revision,
        )
        self._ray_probe.finished.connect(self._on_ray_probe_finished)
        self._setup_ui()
        self.load_config({})
        self._connect_ray_probe_invalidation()

    def _setup_ui(self) -> None:
        outer = self.layout
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        self.title_label = QLabel(self.tr("Настройки обучения"), content)
        self.title_label.setObjectName("trainingExecutionSettingsTitle")
        self.training_info = InformationButton(content)
        self.training_info.setObjectName("trainingExecutionSettingsInfo")
        heading_row = QHBoxLayout()
        heading_row.addWidget(self.title_label)
        heading_row.addWidget(self.training_info)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)

        defaults = QGroupBox(self.tr("Запуск по умолчанию"), content)
        defaults_form = QFormLayout(defaults)
        self.executor_combo = QComboBox(defaults)
        self.executor_combo.addItem(self.tr("На этом компьютере"), "local")
        self.executor_combo.addItem(self.tr("Ray-кластер · экспериментально"), "ray")
        defaults_form.addRow(self.tr("Исполнитель:"), self.executor_combo)
        self.lifecycle_combo = QComboBox(defaults)
        self.lifecycle_combo.addItem(
            self.tr("Фоновый — Screph можно закрыть"), "detached"
        )
        self.lifecycle_combo.addItem(self.tr("Связанный с окном Screph"), "attached")
        self.lifecycle_combo.setToolTip(
            self.tr(
                "Оба варианта запускают один и тот же supervisor. Связанный "
                "вариант завершается вместе со Screph."
            )
        )
        defaults_form.addRow(self.tr("Локальный процесс:"), self.lifecycle_combo)
        layout.addWidget(defaults)

        self.ray_group = QGroupBox(
            self.tr("Ray · классификация · экспериментально"), content
        )
        ray_form = QFormLayout(self.ray_group)
        self.dashboard_edit = QLineEdit(self.ray_group)
        self.dashboard_edit.setPlaceholderText("https://ray-head:8265")
        dashboard_label_host = QWidget(self.ray_group)
        dashboard_label_layout = QHBoxLayout(dashboard_label_host)
        dashboard_label_layout.setContentsMargins(0, 0, 0, 0)
        self.dashboard_label = QLabel(self.tr("Ray Dashboard URL:"), dashboard_label_host)
        self.dashboard_label.setBuddy(self.dashboard_edit)
        self.ray_info = InformationButton(dashboard_label_host)
        self.ray_info.setObjectName("trainingRaySettingsInfo")
        dashboard_label_layout.addWidget(self.dashboard_label)
        dashboard_label_layout.addWidget(self.ray_info)
        ray_form.addRow(dashboard_label_host, self.dashboard_edit)

        auth_token_row = QWidget(self.ray_group)
        auth_token_layout = QHBoxLayout(auth_token_row)
        auth_token_layout.setContentsMargins(0, 0, 0, 0)
        self.auth_token_edit = QLineEdit(auth_token_row)
        self.auth_token_edit.setPlaceholderText(
            self.tr("Необязательно для локального туннеля")
        )
        self.auth_token_edit.setToolTip(
            self.tr(
                "Screph сохраняет только путь. Сам bearer token читается из "
                "локального файла при обращении к Ray Jobs."
            )
        )
        self.auth_token_browse = QPushButton(self.tr("Обзор…"), auth_token_row)
        self.auth_token_browse.clicked.connect(self._browse_auth_token)
        auth_token_layout.addWidget(self.auth_token_edit, 1)
        auth_token_layout.addWidget(self.auth_token_browse)
        ray_form.addRow(self.tr("Файл токена Ray:"), auth_token_row)

        local_exchange_row = QWidget(self.ray_group)
        local_exchange_layout = QHBoxLayout(local_exchange_row)
        local_exchange_layout.setContentsMargins(0, 0, 0, 0)
        self.local_exchange_edit = QLineEdit(local_exchange_row)
        self.local_exchange_browse = QPushButton(self.tr("Обзор…"), local_exchange_row)
        self.local_exchange_browse.clicked.connect(self._browse_exchange_root)
        local_exchange_layout.addWidget(self.local_exchange_edit, 1)
        local_exchange_layout.addWidget(self.local_exchange_browse)
        ray_form.addRow(self.tr("Общая папка в Screph:"), local_exchange_row)
        self.cluster_exchange_edit = QLineEdit(self.ray_group)
        self.cluster_exchange_edit.setPlaceholderText("/mnt/screph-training")
        ray_form.addRow(self.tr("Та же папка на кластере:"), self.cluster_exchange_edit)
        self.storage_edit = QLineEdit(self.ray_group)
        self.storage_edit.setPlaceholderText(
            QCoreApplication.translate('TrainingExecutionSettingsTab', 's3://bucket/ray-train или /mnt/ray-results')
        )
        ray_form.addRow(self.tr("Хранилище Ray Train:"), self.storage_edit)
        self.workers_spin = QSpinBox(self.ray_group)
        self.workers_spin.setRange(1, 64)
        ray_form.addRow(self.tr("Рабочих процессов:"), self.workers_spin)
        self.gpu_checkbox = QCheckBox(
            self.tr("Одна GPU на каждый рабочий процесс"), self.ray_group
        )
        ray_form.addRow(self.gpu_checkbox)
        test_row = QWidget(self.ray_group)
        test_layout = QHBoxLayout(test_row)
        test_layout.setContentsMargins(0, 0, 0, 0)
        self.test_button = QPushButton(self.tr("Проверить Ray"), test_row)
        self.test_button.clicked.connect(self._test_connection)
        self.test_status = QLabel(test_row)
        self.test_status.setWordWrap(True)
        test_layout.addWidget(self.test_button)
        test_layout.addWidget(self.test_status, 1)
        ray_form.addRow(test_row)
        self.test_details_button = QPushButton(
            self.tr("Технические сведения"),
            self.ray_group,
        )
        self.test_details_button.setCheckable(True)
        self.test_details_button.setVisible(False)
        self.test_details = QLabel(self.ray_group)
        self.test_details.setWordWrap(True)
        self.test_details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.test_details.setVisible(False)
        self.test_details_button.toggled.connect(self.test_details.setVisible)
        ray_form.addRow(self.test_details_button)
        ray_form.addRow(self.test_details)
        layout.addWidget(self.ray_group)

        self.save_button = QPushButton(self.tr("Сохранить настройки"), content)
        self.save_button.clicked.connect(self._save_clicked)
        layout.addWidget(self.save_button)
        layout.addStretch(1)
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        outer.addWidget(scroll)
        self.executor_combo.currentIndexChanged.connect(self._sync_enabled)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        if hasattr(self, 'storage_edit'):
            self.storage_edit.setPlaceholderText(QCoreApplication.translate('TrainingExecutionSettingsTab', 's3://bucket/ray-train или /mnt/ray-results'))
        if hasattr(self, "title_label"):
            self.title_label.setText(self.tr("Настройки обучения"))
            self.training_info.set_content(
                self.tr("Как применяются настройки обучения"),
                self.tr(
                    "Выберите, где запускать обучение: на этом компьютере или "
                    "в Ray-кластере. Здесь сохраняются значения по умолчанию; "
                    "перед каждым запуском их можно изменить в окне обучения.\n\n"
                    "Для локального запуска выберите, продолжать ли обучение "
                    "после закрытия Screph. Ray для этого не требуется."
                ),
            )
            self.ray_group.setTitle(self.tr("Ray · классификация · экспериментально"))
            self.dashboard_label.setText(self.tr("Ray Dashboard URL:"))
            self.ray_info.set_content(
                self.tr("Подготовка Ray-кластера"),
                self.tr(
                    "Распределённое обучение сейчас доступно только для классификации. "
                    "Обнаружение объектов и сегментация пока не поддерживаются.\n\n"
                    "На кластере должны быть установлены Ray Train, совместимые "
                    "PyTorch и TorchVision и пакет Screph-ML-Workers. Укажите адрес Ray, "
                    "общую папку с путями со стороны Screph и кластера, хранилище "
                    "результатов, число рабочих процессов и использование GPU.\n\n"
                    "«Проверить Ray» проверяет окружение, доступные ресурсы, общую "
                    "папку и хранилище результатов. Перед обучением проверка "
                    "повторяется для выбранных параметров."
                ),
            )

    def load_config(self, _config: dict) -> None:
        get = self.settings_manager.get_setting
        self._select(
            self.executor_combo, get("training.execution.default_executor", "local")
        )
        self._select(
            self.lifecycle_combo,
            get("training.execution.local_lifecycle", "detached"),
        )
        self.dashboard_edit.setText(
            str(get("training.execution.ray.dashboard_url", "http://127.0.0.1:8265"))
        )
        self.auth_token_edit.setText(
            str(get("training.execution.ray.auth_token_path", ""))
        )
        self.local_exchange_edit.setText(
            str(get("training.execution.ray.local_exchange_root", ""))
        )
        self.cluster_exchange_edit.setText(
            str(get("training.execution.ray.cluster_exchange_root", ""))
        )
        self.storage_edit.setText(str(get("training.execution.ray.storage_path", "")))
        self.workers_spin.setValue(int(get("training.execution.ray.num_workers", 2)))
        self.gpu_checkbox.setChecked(bool(get("training.execution.ray.use_gpu", True)))
        self._sync_enabled()

    def get_config(self) -> dict[str, object]:
        request = self.execution_request()
        values = {
            "training.execution.default_executor": request.executor,
            "training.execution.local_lifecycle": request.local_lifecycle,
            "training.execution.ray.dashboard_url": request.ray_dashboard_url,
            "training.execution.ray.auth_token_path": request.ray_auth_token_path,
            "training.execution.ray.local_exchange_root": request.local_exchange_root,
            "training.execution.ray.cluster_exchange_root": request.cluster_exchange_root,
            "training.execution.ray.storage_path": request.ray_storage_path,
            "training.execution.ray.num_workers": request.ray_num_workers,
            "training.execution.ray.use_gpu": request.ray_use_gpu,
        }
        for key, value in values.items():
            if not self.settings_manager.set_setting(key, value):
                raise RuntimeError(QCoreApplication.translate(
                    "ApplicationMessages",
                    "Не удалось сохранить настройку {key}",
                ).format(key=key))
        self.settings_manager.save_settings()
        self.settings_changed.emit()
        self.test_status.setText(self.tr("Настройки сохранены."))
        return values

    def execution_request(self) -> TrainingExecutionRequest:
        return TrainingExecutionRequest(
            executor=str(self.executor_combo.currentData()),
            local_lifecycle=str(self.lifecycle_combo.currentData()),
            ray_dashboard_url=self.dashboard_edit.text().strip(),
            ray_auth_token_path=self.auth_token_edit.text().strip(),
            local_exchange_root=self.local_exchange_edit.text().strip(),
            cluster_exchange_root=self.cluster_exchange_edit.text().strip(),
            ray_storage_path=self.storage_edit.text().strip(),
            ray_num_workers=self.workers_spin.value(),
            ray_use_gpu=self.gpu_checkbox.isChecked(),
        )

    def _ray_execution_request(self) -> TrainingExecutionRequest:
        return TrainingExecutionRequest(
            executor=RAY_EXECUTOR,
            local_lifecycle=str(self.lifecycle_combo.currentData()),
            ray_dashboard_url=self.dashboard_edit.text().strip(),
            ray_auth_token_path=self.auth_token_edit.text().strip(),
            local_exchange_root=self.local_exchange_edit.text().strip(),
            cluster_exchange_root=self.cluster_exchange_edit.text().strip(),
            ray_storage_path=self.storage_edit.text().strip(),
            ray_num_workers=self.workers_spin.value(),
            ray_use_gpu=self.gpu_checkbox.isChecked(),
        )

    def _sync_enabled(self) -> None:
        local = self.executor_combo.currentData() == "local"
        self.lifecycle_combo.setEnabled(local)

    def _browse_exchange_root(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            self.tr("Общая папка TrainingJobBundle / TrainingResultManifest"),
            self.local_exchange_edit.text() or str(Path.home()),
        )
        if selected:
            self.local_exchange_edit.setText(selected)

    def _browse_auth_token(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите файл bearer token для Ray Jobs"),
            self.auth_token_edit.text() or str(Path.home()),
            self.tr("Текстовые файлы (*.txt *.token);;Все файлы (*)"),
        )
        if selected:
            self.auth_token_edit.setText(selected)

    def _test_connection(self) -> None:
        if self._ray_probe.is_running:
            self.test_button.setEnabled(False)
            self.test_status.setText(self.tr("Отменяем проверку Ray-кластера…"))
            self._ray_probe.cancel("Ray cluster check cancelled by the user")
            return
        try:
            execution = self._ray_execution_request()
            python_command = tuple(
                self._runtime_dependency_service.python_command_for_component(
                    "ml.runtime"
                )
            )
            if not python_command:
                raise RuntimeError(QCoreApplication.translate(
                    "ApplicationMessages",
                    "ML runtime не предоставил Python для проверки.",
                ))
        except (TypeError, ValueError) as error:
            self.test_status.setText(
                self.tr("Проверьте параметры Ray: {}").format(error)
            )
            return
        except RuntimeError as error:
            self.test_status.setText(str(error))
            return
        revision = self._ray_probe_context_revision()
        self._set_probe_details("")
        self.test_button.setText(self.tr("Отменить проверку"))
        self.test_status.setText(
            self.tr(
                "Проверяем Ray Jobs, worker wheel, версии, ресурсы, общую "
                "папку и storage…"
            )
        )
        self._ray_probe.start(
            "training.settings.ray_probe",
            lambda _request, token: run_managed_ray_cluster_preflight(
                execution,
                python_command=python_command,
                expected_worker_version=SCREPH_VERSION,
                checkpoint=token.checkpoint,
                timeout_seconds=120.0,
            ),
            context_revision=revision,
            timeout_seconds=135.0,
        )

    def _on_ray_probe_finished(self, result: JobResult) -> None:
        self.test_button.setEnabled(True)
        self.test_button.setText(self.tr("Проверить Ray"))
        if result.status is not JobStatus.SUCCEEDED:
            if result.status is JobStatus.STALE:
                self.test_status.setText(
                    self.tr("Параметры изменились — выполните проверку ещё раз.")
                )
                return
            if result.status is JobStatus.CANCELLED:
                self.test_status.setText(self.tr("Проверка Ray отменена."))
                return
            message = (
                result.error.message if result.error is not None else "Unknown error"
            )
            self.test_status.setText(
                self.tr(
                    "Проверка Ray не завершена. Откройте технические сведения."
                )
            )
            self._set_probe_details(message)
            return
        if not isinstance(result.value, RayClusterPreflightResult):
            self.test_status.setText(
                self.tr("Ray вернул некорректный результат проверки.")
            )
            return
        receipt = result.value.receipt
        if not receipt.ready:
            self.test_status.setText(
                self.tr("Ray-кластер пока не готов. {}").format(
                    _preflight_user_action(receipt)
                )
            )
            self._set_probe_details(
                "\n".join(
                    f"{issue.code}: {issue.detail}" for issue in receipt.issues
                )
                + f"\nreceipt: {result.value.receipt_path}"
            )
            return
        device = self.tr("GPU") if receipt.workers[0].accelerator_ids else self.tr("CPU")
        self.test_status.setText(
            self.tr(
                "Ray-кластер готов · процессов: {} · узлов: {} · {}"
            ).format(
                len(receipt.workers),
                receipt.node_count,
                device,
            )
        )
        self._set_probe_details(f"receipt: {result.value.receipt_path}")

    def _connect_ray_probe_invalidation(self) -> None:
        for field in (
            self.dashboard_edit,
            self.auth_token_edit,
            self.local_exchange_edit,
            self.cluster_exchange_edit,
            self.storage_edit,
        ):
            field.textChanged.connect(self._invalidate_ray_probe)
        self.workers_spin.valueChanged.connect(self._invalidate_ray_probe)
        self.gpu_checkbox.toggled.connect(self._invalidate_ray_probe)

    def _invalidate_ray_probe(self, *_args) -> None:
        if self._ray_probe.is_running:
            self._ray_probe.cancel("Ray execution settings changed")
        else:
            self.test_status.setText(
                self.tr("Параметры изменены — проверка Ray требуется заново.")
            )
        self._set_probe_details("")

    def _set_probe_details(self, text: str) -> None:
        self.test_details.setText(text)
        available = bool(text)
        self.test_details_button.setVisible(available)
        self.test_details_button.setChecked(False)

    def _ray_probe_context_revision(self) -> str:
        return canonical_json_digest(
            {
                "dashboard_url": self.dashboard_edit.text().strip(),
                "auth_token_path": self.auth_token_edit.text().strip(),
                "local_exchange_root": self.local_exchange_edit.text().strip(),
                "cluster_exchange_root": self.cluster_exchange_edit.text().strip(),
                "storage_path": self.storage_edit.text().strip(),
                "num_workers": self.workers_spin.value(),
                "use_gpu": self.gpu_checkbox.isChecked(),
            }
        )

    @user_settings_action
    def _save_clicked(self) -> None:
        try:
            self.get_config()
        except (TypeError, ValueError, RuntimeError) as error:
            self.test_status.setText(
                self.tr("Настройки не сохранены: {}").format(error)
            )

    @staticmethod
    def _select(combo: QComboBox, value: object) -> None:
        index = combo.findData(value)
        if index < 0:
            raise ValueError(f"Unsupported saved training setting: {value}")
        combo.setCurrentIndex(index)


def _preflight_user_action(receipt) -> str:
    actions: list[str] = []
    for issue in receipt.issues:
        code = issue.code
        if "worker" in code and (
            "version" in code or "record" in code or "distribution" in code
        ):
            action = (
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Установите на driver и workers тот же Screph-ML-Workers, что "
                    "установлен в ML runtime Screph.",
                )
            )
        elif "version" in code or "python_abi" in code:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Согласуйте версии Python, Ray, PyTorch и TorchVision на кластере.",
            )
        elif "gpu" in code or "device" in code:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Выделите по одной доступной GPU на процесс либо выберите CPU.",
            )
        elif "shared" in code or "request" in code:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Проверьте, что оба пути указывают на одну общую папку.",
            )
        elif "storage" in code or "checkpoint" in code:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Дайте Ray Train доступ на запись и чтение выбранного storage.",
            )
        elif "trainer" in code or "ray_train" in code:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Проверьте установку Ray Train и запуск TorchTrainer на кластере.",
            )
        else:
            action = QCoreApplication.translate(
                "ApplicationMessages",
                "Откройте журнал Ray Job и найдите ошибку {code}.",
            ).format(code=code)
        if action not in actions:
            actions.append(action)
        if len(actions) == 3:
            break
    return " ".join(actions) or QCoreApplication.translate(
        "ApplicationMessages",
        "Повторите проверку и откройте журнал Ray Job.",
    )


__all__ = ["TrainingExecutionSettingsTab"]
