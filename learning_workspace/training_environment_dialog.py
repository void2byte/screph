"""Focused preparation window for the managed model-training runtime."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.external_pack_download import (
    RuntimeExternalPackDownloadError,
    download_external_pack_archive,
    inspect_external_pack_download_cache,
    latest_external_pack_archive_path,
)
from runtime.dependencies.installer import (
    RuntimeDependencyInstallResult,
    RuntimeDependencyInstallTarget,
    RuntimeDependencyInstaller,
)
from runtime.dependencies.manifest import SOURCE_LOCAL
from runtime.dependencies.service import RuntimeDependencyServiceError
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
)
from utils.runtime_detection import is_packaged_runtime

from .ui_sizing import make_push_button_compact
from .training_environment_jobs import TrainingRuntimeJobs


logger = logging.getLogger(__name__)
_ML_RUNTIME_COMPONENT_ID = "ml.runtime"
_SOURCE_ML_RUNTIME_PACK_RELATIVE_PATH = (
    Path(".build")
    / "runtime-dependency-packs"
    / "Screph-ML-Runtime-Pack-ml.runtime.zip"
)


def source_tree_ml_runtime_pack_path(
    *,
    project_root: Path | None = None,
    packaged_runtime: bool | None = None,
) -> Path | None:
    """Return the exact developer ML pack artifact, never a guessed archive."""

    packaged = (
        is_packaged_runtime(module_globals=globals())
        if packaged_runtime is None
        else bool(packaged_runtime)
    )
    if packaged:
        return None
    root = (
        Path(project_root).resolve(strict=False)
        if project_root is not None
        else Path(__file__).resolve().parents[1]
    )
    lock_path = (
        root
        / "requirements"
        / "runtime"
        / "dependencies"
        / "ml.runtime.lock.txt"
    )
    if not lock_path.is_file():
        return None
    archive = root / _SOURCE_ML_RUNTIME_PACK_RELATIVE_PATH
    return archive if archive.is_file() else None


class _TrainingRuntimeDownloadWorker(QObject):
    progress = Signal(str, int, int)
    completed = Signal(object)
    failed = Signal(str)
    canceled = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        archive_url: str,
        expected_signer_thumbprint: str,
        require_trusted_chain: bool,
    ) -> None:
        super().__init__()
        self._archive_url = archive_url
        self._expected_signer_thumbprint = expected_signer_thumbprint
        self._require_trusted_chain = require_trusted_chain
        self._cancel_requested = False

    def cancel(self) -> None:
        self._cancel_requested = True

    def run(self) -> None:
        try:
            result = download_external_pack_archive(
                archive_url=self._archive_url,
                component_id=_ML_RUNTIME_COMPONENT_ID,
                expected_signer_thumbprint=self._expected_signer_thumbprint,
                require_trusted_chain=self._require_trusted_chain,
                progress_callback=self._on_progress,
                cancellation_callback=lambda: self._cancel_requested,
            )
            self.completed.emit(result)
        except RuntimeExternalPackDownloadError as exc:
            if self._cancel_requested or "canceled" in str(exc).lower():
                self.canceled.emit(str(exc))
            else:
                logger.exception("Model-training runtime pack download failed")
                self.failed.emit(str(exc))
        except Exception as exc:
            logger.exception("Model-training runtime pack download failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finished.emit()

    def _on_progress(self, label: str, received: int, total: int) -> None:
        if self._cancel_requested:
            raise RuntimeExternalPackDownloadError(
                "ML runtime pack download was canceled."
            )
        self.progress.emit(str(label), int(received), int(total))


class _TrainingRuntimeStatusWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, service: RuntimeDependencyService) -> None:
        super().__init__()
        self._service = service

    def run(self) -> None:
        try:
            snapshot = self._service.refresh_status(
                component_ids=(_ML_RUNTIME_COMPONENT_ID,),
                notify=False,
            )
            self.completed.emit(snapshot)
        except Exception as exc:
            logger.exception("Model-training runtime status refresh failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finished.emit()


class _TrainingRuntimeInstallWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        targets: tuple[RuntimeDependencyInstallTarget, ...],
        component_states: dict[str, RuntimeDependencyComponentState],
    ) -> None:
        super().__init__()
        self._targets = targets
        self._component_states = component_states

    def run(self) -> None:
        try:
            result = RuntimeDependencyInstaller().install_targets(
                self._targets,
                component_states=self._component_states,
            )
            self.completed.emit(result)
        except Exception as exc:
            logger.exception("Model-training runtime installation failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finished.emit()


class TrainingEnvironmentDialog(QDialog):
    """Prepare only the runtime needed by the model-training workflow."""

    environment_ready = Signal()
    status_changed = Signal()

    def __init__(
        self,
        *,
        settings_manager=None,
        advanced_settings_opener: Callable[[str], object] | None = None,
        service: RuntimeDependencyService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("learningTrainingEnvironmentDialog")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setModal(False)
        self.setMinimumWidth(560)
        self.setMinimumHeight(260)
        self.resize(650, 300)

        self._service = service or RuntimeDependencyService(
            settings_manager=settings_manager
        )
        self._advanced_settings_opener = advanced_settings_opener
        self._component: RuntimeDependencyComponentState | None = None
        self._manual_pack_path_text: str | None = None
        self._busy = False
        self._busy_stage = ""
        self._status_followup = ""
        self._status_thread: QThread | None = None
        self._status_worker: _TrainingRuntimeStatusWorker | None = None
        self._download_thread: QThread | None = None
        self._download_worker: _TrainingRuntimeDownloadWorker | None = None
        self._install_thread: QThread | None = None
        self._install_worker: _TrainingRuntimeInstallWorker | None = None
        self._failure_message_box: QMessageBox | None = None
        self._shutdown_requested = False
        self._jobs = TrainingRuntimeJobs(self)
        self._jobs.barrier.watch_tasks(
            self, self.describe_shutdown_tasks,
            window=parent if parent is not None else self,
        )

        self._setup_ui()
        self.retranslate_ui()
        self.environment_ready.connect(self.close)
        self._load_status()

    @property
    def component_status(self) -> str:
        if self._component is None:
            return "unknown"
        return str(self._component.status or "unknown")

    @property
    def is_busy(self) -> bool:
        return self._busy

    def describe_shutdown_tasks(self) -> list[str]:
        if self._shutdown_requested:
            return []
        workers = tuple(self._jobs.jobs.values())
        messages = []
        if any(isinstance(worker, _TrainingRuntimeInstallWorker) for worker in workers):
            messages.append(self.tr(
                "Установка среды обучения ещё выполняется. "
                "Приложение завершится после окончания установки."
            ))
        if any(isinstance(worker, _TrainingRuntimeDownloadWorker) for worker in workers):
            messages.append(self.tr("Загрузка среды обучения будет отменена."))
        return messages

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        self.title_label = QLabel(self)
        self.title_label.setObjectName("learningTrainingEnvironmentTitle")
        title_font = self.title_label.font()
        title_font.setBold(True)
        title_font.setPointSize(title_font.pointSize() + 2)
        self.title_label.setFont(title_font)
        root.addWidget(self.title_label)

        self.intro_label = QLabel(self)
        self.intro_label.setObjectName("learningTrainingEnvironmentIntro")
        self.intro_label.setWordWrap(True)
        root.addWidget(self.intro_label)

        self.readiness_state_label = QLabel(self)
        self.readiness_state_label.setObjectName(
            "learningTrainingEnvironmentReadinessState"
        )
        readiness_font = self.readiness_state_label.font()
        readiness_font.setBold(True)
        self.readiness_state_label.setFont(readiness_font)
        root.addWidget(self.readiness_state_label)

        self.status_title_label = QLabel(self)
        self.status_title_label.setObjectName(
            "learningTrainingEnvironmentStatusTitle"
        )
        status_font = self.status_title_label.font()
        status_font.setBold(True)
        self.status_title_label.setFont(status_font)
        root.addWidget(self.status_title_label)

        self.status_details_label = QLabel(self)
        self.status_details_label.setObjectName(
            "learningTrainingEnvironmentStatusDetails"
        )
        self.status_details_label.setWordWrap(True)
        self.status_details_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        root.addWidget(self.status_details_label)

        self.contents_label = QLabel(self)
        self.contents_label.setObjectName("learningTrainingEnvironmentContents")
        self.contents_label.setWordWrap(True)
        root.addWidget(self.contents_label)

        self.pack_source_label = QLabel(self)
        self.pack_source_label.setObjectName(
            "learningTrainingEnvironmentPackSource"
        )
        self.pack_source_label.setWordWrap(True)
        self.pack_source_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        root.addWidget(self.pack_source_label)

        pack_path_row = QHBoxLayout()
        pack_path_row.setSpacing(8)
        self.pack_path_edit = QLineEdit(self)
        self.pack_path_edit.setObjectName("learningTrainingEnvironmentPackPath")
        self.pack_path_edit.textEdited.connect(self._on_pack_path_edited)
        pack_path_row.addWidget(self.pack_path_edit, 1)

        self.choose_pack_file_button = QPushButton(self)
        self.choose_pack_file_button.setObjectName(
            "learningTrainingEnvironmentChoosePackFileButton"
        )
        self.choose_pack_file_button.clicked.connect(self._choose_pack_file)
        pack_path_row.addWidget(self.choose_pack_file_button)

        self.choose_pack_folder_button = QPushButton(self)
        self.choose_pack_folder_button.setObjectName(
            "learningTrainingEnvironmentChoosePackFolderButton"
        )
        self.choose_pack_folder_button.clicked.connect(self._choose_pack_folder)
        pack_path_row.addWidget(self.choose_pack_folder_button)

        self.reset_pack_path_button = QPushButton(self)
        self.reset_pack_path_button.setObjectName(
            "learningTrainingEnvironmentResetPackPathButton"
        )
        self.reset_pack_path_button.clicked.connect(self._reset_pack_path)
        pack_path_row.addWidget(self.reset_pack_path_button)
        root.addLayout(pack_path_row)

        self.progress_label = QLabel(self)
        self.progress_label.setObjectName("learningTrainingEnvironmentProgressLabel")
        self.progress_label.setWordWrap(True)
        self.progress_label.hide()
        root.addWidget(self.progress_label)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setObjectName("learningTrainingEnvironmentProgress")
        self.progress_bar.hide()
        root.addWidget(self.progress_bar)

        root.addStretch(1)

        preparation_row = QHBoxLayout()
        preparation_row.setSpacing(8)
        self.prepare_button = QPushButton(self)
        self.prepare_button.setObjectName("learningTrainingEnvironmentPrepareButton")
        self.prepare_button.setDefault(True)
        self.prepare_button.clicked.connect(self._prepare_environment)
        preparation_row.addWidget(self.prepare_button)

        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("learningTrainingEnvironmentRefreshButton")
        self.refresh_button.clicked.connect(self.refresh_status)
        preparation_row.addWidget(self.refresh_button)

        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("learningTrainingEnvironmentCancelButton")
        self.cancel_button.clicked.connect(self._cancel_download)
        self.cancel_button.hide()
        preparation_row.addWidget(self.cancel_button)
        preparation_row.addStretch(1)
        root.addLayout(preparation_row)

        footer_row = QHBoxLayout()
        footer_row.setSpacing(8)
        self.advanced_button = QPushButton(self)
        self.advanced_button.setObjectName(
            "learningTrainingEnvironmentAdvancedButton"
        )
        self.advanced_button.clicked.connect(self._open_advanced_settings)
        self.advanced_button.setVisible(callable(self._advanced_settings_opener))
        footer_row.addWidget(self.advanced_button)
        footer_row.addStretch(1)

        self.close_button = QPushButton(self)
        self.close_button.setObjectName("learningTrainingEnvironmentCloseButton")
        self.close_button.clicked.connect(self.close)
        footer_row.addWidget(self.close_button)
        root.addLayout(footer_row)

        for button in (
            self.prepare_button,
            self.refresh_button,
            self.cancel_button,
            self.choose_pack_file_button,
            self.choose_pack_folder_button,
            self.reset_pack_path_button,
            self.advanced_button,
            self.close_button,
        ):
            make_push_button_compact(button)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Среда обучения модели"))
        self.title_label.setText(self.tr("Подготовьте среду обучения модели"))
        self.intro_label.setText(
            self.tr(
                "Эта отдельная среда запускает обучение и проверку моделей. "
                "Текущий датасет уже сохранён: установка среды не изменит изображения "
                "или разметку."
            )
        )
        self.contents_label.setText(
            self.tr(
                "Будут подготовлены управляемый Python, PyTorch, TorchVision и "
                "ML-компоненты Screph. Остальные компоненты приложения "
                "настраиваются отдельно."
            )
        )
        self.pack_path_edit.setPlaceholderText(
            self.tr("Путь к ZIP-файлу или распакованной папке ML Runtime Pack")
        )
        self.pack_path_edit.setToolTip(
            self.tr(
                "Можно вставить путь вручную. При запуске из репозитория Screph "
                "автоматически находит pack в папке .build."
            )
        )
        self.pack_path_edit.setAccessibleDescription(self.pack_path_edit.toolTip())
        self.choose_pack_file_button.setText(self.tr("ZIP…"))
        self.choose_pack_file_button.setToolTip(
            self.tr("Выбрать ZIP-файл Screph ML Runtime Pack.")
        )
        self.choose_pack_file_button.setAccessibleDescription(
            self.choose_pack_file_button.toolTip()
        )
        self.choose_pack_folder_button.setText(self.tr("Папка…"))
        self.choose_pack_folder_button.setToolTip(
            self.tr("Выбрать распакованную папку Screph ML Runtime Pack.")
        )
        self.choose_pack_folder_button.setAccessibleDescription(
            self.choose_pack_folder_button.toolTip()
        )
        self.reset_pack_path_button.setText(self.tr("Авто"))
        self.reset_pack_path_button.setToolTip(
            self.tr("Сбросить ручной путь и снова выбрать pack автоматически.")
        )
        self.reset_pack_path_button.setAccessibleDescription(
            self.reset_pack_path_button.toolTip()
        )
        self.refresh_button.setText(self.tr("Проверить снова"))
        self.refresh_button.setToolTip(
            self.tr("Повторно проверить только среду обучения модели.")
        )
        self.refresh_button.setAccessibleDescription(self.refresh_button.toolTip())
        self.cancel_button.setText(self.tr("Отменить скачивание"))
        self.cancel_button.setToolTip(
            self.tr("Остановить загрузку ML Runtime Pack и удалить временные файлы.")
        )
        self.cancel_button.setAccessibleDescription(self.cancel_button.toolTip())
        self.advanced_button.setText(self.tr("Расширенные параметры ML-среды…"))
        self.advanced_button.setToolTip(
            self.tr(
                "Открыть выбор источника, offline pack, пакетов и диагностику "
                "компонента ml.runtime."
            )
        )
        self.advanced_button.setAccessibleDescription(
            self.advanced_button.toolTip()
        )
        self.close_button.setText(self.tr("Вернуться к обучению"))
        self.close_button.setToolTip(
            self.tr("Закрыть это окно и вернуться к текущему датасету.")
        )
        self.close_button.setAccessibleDescription(self.close_button.toolTip())
        self._update_presentation()

    def refresh_status(self) -> None:
        self._start_status_refresh(followup="")

    def _load_status(self) -> None:
        if self._busy:
            return
        try:
            snapshot = self._service.load_snapshot()
            self._component = self._component_from_snapshot(snapshot)
            self._update_presentation()
            self.status_changed.emit()
            if self.component_status == "valid":
                self.environment_ready.emit()
        except (RuntimeDependencyServiceError, RuntimeDependencyStateError) as exc:
            logger.exception("Failed to inspect model-training runtime")
            self._component = None
            self.status_title_label.setText(
                self.tr("Не удалось проверить среду обучения")
            )
            self.status_details_label.setText(str(exc))
            self.prepare_button.setEnabled(False)

    @staticmethod
    def _component_from_snapshot(
        snapshot: RuntimeDependencySnapshot,
    ) -> RuntimeDependencyComponentState:
        for component in snapshot.components:
            if component.id == _ML_RUNTIME_COMPONENT_ID:
                return component
        raise RuntimeDependencyServiceError(
            "ml.runtime is absent from the runtime dependency manifest"
        )

    def _update_presentation(self) -> None:
        component = self._component
        status = self.component_status
        pack_path, pack_source = self._available_pack(component)
        if self._busy:
            state_by_stage = {
                "checking": self.tr("Состояние: проверка…"),
                "downloading": self.tr("Состояние: скачивание…"),
                "installing": self.tr("Состояние: установка…"),
            }
            self.readiness_state_label.setText(
                state_by_stage.get(
                    self._busy_stage,
                    self.tr("Состояние: подготовка…"),
                )
            )
            self.status_title_label.setText(
                self.tr("Среда обучения подготавливается")
            )
            details = self.tr(
                "Текущий этап показан ниже. Окно продолжает отвечать; дождитесь "
                "завершения операции."
            )
            prepare_text = self.tr("Подготовка выполняется…")
            prepare_enabled = False
        elif status == "valid":
            self.readiness_state_label.setText(self.tr("Состояние: готова"))
            self.status_title_label.setText(self.tr("Среда обучения готова"))
            details = self.tr(
                "Screph нашёл рабочую ML-среду{version}. Закройте это окно — "
                "панель обучения автоматически повторит проверку и предложит запуск."
            ).format(version=f" · {component.version}" if component else "")
            prepare_text = self.tr("Среда готова")
            prepare_enabled = False
        elif status == "broken":
            self.readiness_state_label.setText(self.tr("Состояние: ошибка"))
            self.status_title_label.setText(
                self.tr("Среду обучения нужно восстановить")
            )
            details = (
                str(component.last_error or "").strip()
                if component is not None
                else ""
            ) or self.tr(
                "Установленная ML-среда повреждена или не прошла проверку."
            )
            prepare_text = self.tr("Восстановить среду обучения")
            prepare_enabled = True
        elif status in {"missing", "skipped"}:
            self.readiness_state_label.setText(self.tr("Состояние: не готова"))
            self.status_title_label.setText(self.tr("Среда обучения не установлена"))
            details = self.tr(
                "Датасет готов, но без ML-среды Screph не может запустить обучение."
            )
            prepare_text = (
                self.tr("Установить среду обучения")
                if pack_path is not None
                else self.tr("Скачать и установить среду обучения")
            )
            prepare_enabled = True
        else:
            self.readiness_state_label.setText(
                self.tr("Состояние: не проверена")
            )
            self.status_title_label.setText(
                self.tr("Состояние среды обучения не проверено")
            )
            details = self.tr(
                "Нажмите «Проверить снова» или сразу подготовьте управляемую ML-среду."
            )
            prepare_text = self.tr("Подготовить среду обучения")
            prepare_enabled = True

        self.status_details_label.setText(details)
        self._update_pack_source_presentation(pack_path, pack_source)
        self.prepare_button.setText(prepare_text)
        self.prepare_button.setEnabled(prepare_enabled and not self._busy)
        self.prepare_button.setToolTip(
            self.tr(
                "Подготовить только компонент ml.runtime, необходимый текущему "
                "процессу обучения модели."
            )
        )
        self.prepare_button.setAccessibleDescription(
            self.prepare_button.toolTip()
        )
        self.refresh_button.setEnabled(not self._busy)
        self.pack_path_edit.setEnabled(not self._busy)
        self.choose_pack_file_button.setEnabled(not self._busy)
        self.choose_pack_folder_button.setEnabled(not self._busy)
        self.reset_pack_path_button.setEnabled(
            not self._busy and self._manual_pack_path_text is not None
        )
        self.advanced_button.setEnabled(not self._busy)
        self.close_button.setEnabled(not self._busy)

    def _available_pack_path(
        self,
        component: RuntimeDependencyComponentState | None,
    ) -> Path | None:
        return self._available_pack(component)[0]

    def _available_pack(
        self,
        component: RuntimeDependencyComponentState | None,
    ) -> tuple[Path | None, str]:
        if self._manual_pack_path_text is not None:
            value = self._manual_pack_path_text.strip()
            if not value:
                return None, "manual-missing"
            path = Path(value).expanduser()
            return (path, "manual") if path.exists() else (None, "manual-missing")

        source_pack = source_tree_ml_runtime_pack_path()
        if source_pack is not None:
            return source_pack, "source-tree"

        candidates: list[tuple[str, str]] = []
        if component is not None:
            candidates.extend(
                (
                    (component.external_payload_path, "configured"),
                    (component.downloaded_external_payload_path, "downloaded"),
                )
            )
        for value, source in candidates:
            if not str(value or "").strip():
                continue
            path = Path(str(value)).expanduser()
            if path.exists():
                return path, source

        try:
            cache = inspect_external_pack_download_cache(
                component_id=_ML_RUNTIME_COMPONENT_ID
            )
            cached_pack = latest_external_pack_archive_path(cache)
            return (
                (cached_pack, "download-cache")
                if cached_pack is not None
                else (None, "download")
            )
        except RuntimeExternalPackDownloadError:
            logger.exception("Failed to inspect model-training runtime pack cache")
            return None, "download"

    def _update_pack_source_presentation(
        self,
        pack_path: Path | None,
        pack_source: str,
    ) -> None:
        if self._manual_pack_path_text is None:
            self.pack_path_edit.setText(str(pack_path or ""))
        if pack_source == "source-tree" and pack_path is not None:
            text = self.tr(
                "Найден локальный ML Runtime Pack проекта — скачивание не требуется."
            )
        elif pack_source == "manual" and pack_path is not None:
            text = self.tr("Будет использован указанный ML Runtime Pack.")
        elif pack_source == "manual-missing":
            text = self.tr(
                "Указанный путь не существует. Выберите ZIP-файл или папку pack."
            )
        elif pack_path is not None:
            text = self.tr(
                "Найден ранее выбранный ML Runtime Pack — скачивание не требуется."
            )
        else:
            text = self.tr(
                "Локальный ML Runtime Pack не найден; Screph предложит безопасное "
                "скачивание."
            )
        self.pack_source_label.setText(text)

    def _on_pack_path_edited(self, value: str) -> None:
        self._manual_pack_path_text = str(value)
        self._update_presentation()

    def _set_manual_pack_path(self, value: str) -> None:
        self._manual_pack_path_text = str(value)
        self.pack_path_edit.setText(self._manual_pack_path_text)
        self._update_presentation()

    def _choose_pack_file(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите ML Runtime Pack"),
            self.pack_path_edit.text(),
            self.tr("Screph ML Runtime Pack (*.zip);;Все файлы (*)"),
        )
        if selected:
            self._set_manual_pack_path(selected)

    def _choose_pack_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            self.tr("Выберите распакованный ML Runtime Pack"),
            self.pack_path_edit.text(),
        )
        if selected:
            self._set_manual_pack_path(selected)

    def _reset_pack_path(self) -> None:
        self._manual_pack_path_text = None
        self._update_presentation()

    def _prepare_environment(self) -> None:
        if self._busy or self.component_status == "valid":
            return
        try:
            self._service.set_component_enabled(_ML_RUNTIME_COMPONENT_ID, True)
            self._service.set_component_source(
                _ML_RUNTIME_COMPONENT_ID,
                SOURCE_LOCAL,
            )
            pack_path = self._available_pack_path(self._component)
            if pack_path is not None:
                self._service.set_component_external_payload_path(
                    _ML_RUNTIME_COMPONENT_ID,
                    str(pack_path),
                )
                self._start_status_refresh(followup="install")
                return
            if self._manual_pack_path_text is not None:
                raise RuntimeDependencyServiceError(
                    self.tr(
                        "Указанный путь к ML Runtime Pack не существует. "
                        "Выберите ZIP-файл или распакованную папку."
                    )
                )
            self._start_download()
        except Exception as exc:
            logger.exception("Failed to start model-training runtime preparation")
            self._show_inline_failure(str(exc))

    def _start_download(self) -> None:
        archive_url = self._service.load_ml_runtime_pack_download_url()
        expected_signer = (
            self._service.load_ml_runtime_pack_expected_signer_thumbprint()
        )
        require_trusted_chain = (
            self._service.load_ml_runtime_pack_require_trusted_chain()
        )
        if not archive_url:
            raise RuntimeDependencyServiceError(
                self.tr(
                    "Адрес ML Runtime Pack не настроен. Откройте расширенные "
                    "параметры ML-среды и укажите источник."
                )
            )
        if not expected_signer and not require_trusted_chain:
            raise RuntimeDependencyServiceError(
                self.tr(
                    "Не настроена проверка подписи ML Runtime Pack. Откройте "
                    "расширенные параметры ML-среды."
                )
            )

        self._set_busy(
            True,
            self.tr("Скачиваем и проверяем ML Runtime Pack…"),
            determinate=True,
            stage="downloading",
        )
        worker = _TrainingRuntimeDownloadWorker(
            archive_url=archive_url,
            expected_signer_thumbprint=expected_signer,
            require_trusted_chain=require_trusted_chain,
        )
        thread = self._jobs.create_thread(worker, request_stop=worker.cancel)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_download_progress)
        worker.completed.connect(self._on_download_completed)
        worker.failed.connect(self._on_background_failure)
        worker.canceled.connect(self._on_download_canceled)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clear_download_job)
        self._download_thread = thread
        self._download_worker = worker
        self.cancel_button.show()
        thread.start()

    def _on_download_progress(self, label: str, received: int, total: int) -> None:
        if self._shutdown_requested:
            return
        self.progress_label.setText(
            self.tr("Скачиваем {label}: {received} из {total}").format(
                label=label,
                received=self._format_bytes(received),
                total=self._format_bytes(total) if total else self.tr("неизвестно"),
            )
        )
        if total > 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(min(100, int(received * 100 / total)))
        else:
            self.progress_bar.setRange(0, 0)

    def _on_download_completed(self, result: object) -> None:
        if self._shutdown_requested:
            return
        try:
            archive_path = Path(str(result.archive_path))
            self._service.set_component_external_payload_path(
                _ML_RUNTIME_COMPONENT_ID,
                str(archive_path),
            )
            self._set_busy(False)
            self._start_status_refresh(followup="install")
        except Exception as exc:
            logger.exception("Failed to continue after ML runtime pack download")
            self._show_inline_failure(str(exc))

    def _start_install(self, snapshot: RuntimeDependencySnapshot) -> None:
        installer = RuntimeDependencyInstaller()
        targets = tuple(
            target
            for target in installer.build_targets(snapshot, include_valid=True)
            if target.component_id == _ML_RUNTIME_COMPONENT_ID
        )
        component = self._component_from_snapshot(snapshot)
        if not targets:
            if component.status == "valid":
                self._component = component
                self._set_busy(False)
                self._update_presentation()
                self.environment_ready.emit()
                self.status_changed.emit()
                return
            raise RuntimeDependencyServiceError(
                self.tr("Не удалось построить план установки среды обучения.")
            )

        self._set_busy(
            True,
            self.tr("Устанавливаем и проверяем среду обучения…"),
            determinate=False,
            stage="installing",
        )
        self.cancel_button.hide()
        worker = _TrainingRuntimeInstallWorker(
            targets=targets,
            component_states={item.id: item for item in snapshot.components},
        )
        thread = self._jobs.create_thread(worker)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self._on_install_completed)
        worker.failed.connect(self._on_background_failure)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clear_install_job)
        self._install_thread = thread
        self._install_worker = worker
        thread.start()

    def _on_install_completed(self, result: RuntimeDependencyInstallResult) -> None:
        if self._shutdown_requested:
            return
        if not result.ok:
            errors = "\n".join(
                str(item.get("message") or item.get("code") or "")
                for item in result.errors
            ).strip()
            self._show_inline_failure(
                errors
                or self.tr("Установка среды обучения завершилась с ошибкой."),
                log_path=result.log_path,
            )
            return
        self._set_busy(False)
        self._start_status_refresh(followup="")

    def _on_background_failure(self, message: str) -> None:
        if self._shutdown_requested:
            return
        self._show_inline_failure(str(message))

    def _on_download_canceled(self, message: str) -> None:
        if self._shutdown_requested:
            return
        try:
            self._service.mark_component_external_payload_download_canceled(
                _ML_RUNTIME_COMPONENT_ID,
                str(message),
            )
        except Exception:
            logger.exception("Failed to persist canceled ML runtime download")
        self._set_busy(False)
        self.progress_label.setText(self.tr("Загрузка среды обучения отменена."))
        self.progress_label.show()

    def _cancel_download(self) -> None:
        worker = self._download_worker
        if worker is None:
            return
        self.cancel_button.setEnabled(False)
        self.progress_label.setText(self.tr("Отменяем скачивание среды обучения…"))
        worker.cancel()

    def _show_inline_failure(self, message: str, *, log_path: str = "") -> None:
        self._set_busy(False)
        details = str(message or self.tr("Неизвестная ошибка подготовки среды."))
        if log_path:
            details = self.tr("{message}\nЛог установки: {log}").format(
                message=details,
                log=log_path,
            )
        self.status_title_label.setText(
            self.tr("Не удалось подготовить среду обучения")
        )
        self.readiness_state_label.setText(self.tr("Состояние: ошибка"))
        self.status_details_label.setText(details)
        self.prepare_button.setEnabled(True)
        self._show_failure_notification(details)

    def _show_failure_notification(self, details: str) -> None:
        box = self._failure_message_box
        if box is None:
            box = QMessageBox(self.parentWidget() or self)
            box.setObjectName("learningTrainingEnvironmentFailureMessage")
            box.setWindowModality(Qt.WindowModality.NonModal)
            box.setModal(False)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setStandardButtons(QMessageBox.StandardButton.Close)
            box.finished.connect(
                lambda _result, current=box: self._clear_failure_notification(
                    current
                )
            )
            self._failure_message_box = box
        box.setWindowTitle(self.tr("Ошибка подготовки ML-среды"))
        box.setText(
            self.tr("Не удалось установить или проверить пакеты среды обучения.")
        )
        box.setInformativeText(str(details))
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.show()

    def _clear_failure_notification(self, box: QMessageBox) -> None:
        if self._failure_message_box is box:
            self._failure_message_box = None
        box.deleteLater()

    def _set_busy(
        self,
        busy: bool,
        message: str = "",
        *,
        determinate: bool = False,
        stage: str = "",
    ) -> None:
        self._busy = bool(busy)
        self._busy_stage = str(stage) if busy else ""
        if busy:
            self.progress_label.setText(message)
            self.progress_label.show()
            self.progress_bar.setRange(0, 100 if determinate else 0)
            if determinate:
                self.progress_bar.setValue(0)
            self.progress_bar.show()
        else:
            self.progress_bar.hide()
            self.progress_label.hide()
            self.cancel_button.hide()
            self.cancel_button.setEnabled(True)
        self._update_presentation()

    def _start_status_refresh(self, *, followup: str) -> None:
        if self._busy or self._shutdown_requested:
            return
        self._status_followup = str(followup)
        self._set_busy(
            True,
            self.tr("Проверяем состояние среды обучения…"),
            determinate=False,
            stage="checking",
        )
        worker = _TrainingRuntimeStatusWorker(self._service)
        thread = self._jobs.create_thread(worker)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self._on_status_refresh_completed)
        worker.failed.connect(self._on_background_failure)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._clear_status_job)
        self._status_thread = thread
        self._status_worker = worker
        thread.start()

    def _on_status_refresh_completed(self, snapshot: object) -> None:
        if self._shutdown_requested:
            return
        try:
            if not isinstance(snapshot, RuntimeDependencySnapshot):
                raise RuntimeDependencyServiceError(
                    "Runtime status worker returned an invalid snapshot"
                )
            self._component = self._component_from_snapshot(snapshot)
            followup = self._status_followup
            self._status_followup = ""
            self._set_busy(False)
            self.status_changed.emit()
            if followup == "install" and self.component_status != "valid":
                self._start_install(snapshot)
                return
            if self.component_status == "valid":
                self.environment_ready.emit()
        except Exception as exc:
            logger.exception("Failed to apply model-training runtime status")
            self._show_inline_failure(str(exc))

    def _clear_download_job(self) -> None:
        if self.sender() is self._download_thread:
            self._download_thread = None
            self._download_worker = None

    def _clear_status_job(self) -> None:
        if self.sender() is self._status_thread:
            self._status_thread = None
            self._status_worker = None

    def _clear_install_job(self) -> None:
        if self.sender() is self._install_thread:
            self._install_thread = None
            self._install_worker = None

    def _open_advanced_settings(self) -> None:
        opener = self._advanced_settings_opener
        if not callable(opener) or self._busy:
            return
        opener(_ML_RUNTIME_COMPONENT_ID)

    def shutdown(self) -> None:
        """Hide immediately, then preserve worker lifetime during app shutdown."""
        self._jobs.shutdown()

    def _retire_for_shutdown(self) -> None:
        self._shutdown_requested = True
        self._status_followup = ""
        self._jobs.barrier.forget_tasks(self)
        self.hide()
        # Prevent the closing Selector from deleting running native jobs or
        # their signal receiver. The app-owned registry releases this widget.
        self.setParent(None)
        failure_message_box = self._failure_message_box
        if failure_message_box is not None:
            self._failure_message_box = None
            failure_message_box.close()
            failure_message_box.deleteLater()

    @staticmethod
    def _format_bytes(value: int) -> str:
        value = max(0, int(value or 0))
        if value >= 1024 * 1024 * 1024:
            return f"{value / (1024 * 1024 * 1024):.1f} GB"
        if value >= 1024 * 1024:
            return f"{value / (1024 * 1024):.1f} MB"
        if value >= 1024:
            return f"{value / 1024:.1f} KB"
        return f"{value} B"


__all__ = ["TrainingEnvironmentDialog", "source_tree_ml_runtime_pack_path"]
