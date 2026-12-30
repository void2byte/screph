"""Prepare immutable data and supervise isolated image-training workers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QTemporaryDir,
    QTimer,
    Signal,
)

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    ClassificationVersionRequest,
    DetectionDraftStore,
    DetectionVersionRequest,
    FrozenClassificationVersion,
    FrozenDetectionVersion,
    FrozenSegmentationVersion,
    SegmentationDraftStore,
    SegmentationVersionRequest,
    freeze_classification_version,
    freeze_detection_version,
    freeze_segmentation_version,
)
from project_core import (
    ArtifactStore,
    canonical_json_bytes,
    parse_canonical_json_bytes,
)
from runtime.dependencies import RuntimeDependencyService
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from utils.screph_version import __version__ as SCREPH_VERSION
from utils.runtime_detection import is_packaged_runtime
from training_experiments import (
    FrozenVisionExperiment,
    TrainingRunComparison,
    TrainingRunEvidence,
    VisionExperimentRequest,
    compare_training_run_evidence,
    publish_vision_experiment,
    require_valid_experiment_spec,
)
from training_experiments.classification_worker import (
    BASE_PREPARATION_SPEC_FORMAT as CLASSIFICATION_BASE_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT as CLASSIFICATION_PREVIEW_SPEC_FORMAT,
    RUNTIME_PROBE_SPEC_FORMAT as CLASSIFICATION_RUNTIME_PROBE_SPEC_FORMAT,
    WORKER_SPEC_FORMAT as CLASSIFICATION_WORKER_SPEC_FORMAT,
)
from training_experiments.torchvision_weights import RUNTIME_PROBE_RESULT_FORMAT
from training_experiments.detection_worker import (
    BASE_PREPARATION_SPEC_FORMAT as DETECTION_BASE_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT as DETECTION_PREVIEW_SPEC_FORMAT,
    RUNTIME_PROBE_SPEC_FORMAT as DETECTION_RUNTIME_PROBE_SPEC_FORMAT,
    WORKER_SPEC_FORMAT as DETECTION_WORKER_SPEC_FORMAT,
)
from training_experiments.segmentation_worker import (
    BASE_PREPARATION_SPEC_FORMAT as SEGMENTATION_BASE_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT as SEGMENTATION_PREVIEW_SPEC_FORMAT,
    RUNTIME_PROBE_SPEC_FORMAT as SEGMENTATION_RUNTIME_PROBE_SPEC_FORMAT,
    WORKER_SPEC_FORMAT as SEGMENTATION_WORKER_SPEC_FORMAT,
)
from training_experiments.model_catalog import (
    ULTRALYTICS_BACKEND_REF,
    training_model_definition,
)
from training_experiments.ultralytics_detection_worker import (
    BASE_PREPARATION_SPEC_FORMAT as ULTRALYTICS_DETECTION_BASE_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT as ULTRALYTICS_DETECTION_PREVIEW_SPEC_FORMAT,
    RUNTIME_PROBE_SPEC_FORMAT as ULTRALYTICS_DETECTION_RUNTIME_PROBE_SPEC_FORMAT,
    WORKER_SPEC_FORMAT as ULTRALYTICS_DETECTION_WORKER_SPEC_FORMAT,
)
from training_experiments.ultralytics_segmentation_worker import (
    BASE_PREPARATION_SPEC_FORMAT as ULTRALYTICS_SEGMENTATION_BASE_SPEC_FORMAT,
    PREPROCESSING_PREVIEW_SPEC_FORMAT as ULTRALYTICS_SEGMENTATION_PREVIEW_SPEC_FORMAT,
    RUNTIME_PROBE_SPEC_FORMAT as ULTRALYTICS_SEGMENTATION_RUNTIME_PROBE_SPEC_FORMAT,
    WORKER_SPEC_FORMAT as ULTRALYTICS_SEGMENTATION_WORKER_SPEC_FORMAT,
)
from training_experiments.vision_preprocessing import (
    MAX_PREPROCESSING_PREVIEW_SAMPLES,
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    TrainingRunResult,
    load_training_run_result,
)
from training_experiments.execution import (
    LOCAL_ATTACHED,
    RAY_EXECUTOR,
    TrainingExecutionEvidence,
    ray_cluster_path,
)
from training_experiments.candidate_runtime import CANDIDATE_FORMAT
from training_experiments.external_run_record import (
    ExternalTrainingRunRecord,
    new_external_run_record,
    read_external_run_record,
    write_external_run_record,
)
from training_experiments.portable_training import (
    TRAINING_RESULT_MANIFEST_NAME,
    export_training_job_bundle,
    import_training_result,
    read_training_job_bundle,
    read_training_result_manifest,
)
from training_experiments.ray_executor import RayJobInfo, RayJobsClient
from training_experiments.ray_preflight import (
    RayClusterPreflightResult,
    ray_preflight_execution_digest,
    run_managed_ray_cluster_preflight,
)
from training_experiments.ray_runner_protocol import (
    RayClassificationRunnerRequest,
    encode_ray_runner_request,
    ray_submission_id,
)
from training_experiments.metric_refs import (
    metric_name_for_ref,
    metric_ref_for_name,
)
from training_experiments.run_control import (
    AttemptState,
    RunControlConflictError,
    RunControlSnapshot,
    RunControlStore,
    RunState,
    TrainingRunSnapshotBundle,
    export_training_run_snapshot,
)
from training_experiments.run_control.recovery import (
    ResumeCheckpointEvidence,
    interrupted_checkpoint_evidence,
    reconcile_expired_supervisor,
)
from training_experiments.run_control.supervisor import (
    TrainingSupervisorSpec,
    attempt_spec_paths,
    read_supervisor_spec,
    write_supervisor_spec,
)
from .training_panel import TrainingLaunchRequest
from training_experiments.training_mode_policy import (
    require_current_profile_action_allowed,
    require_training_model_allowed,
    training_mode_policy,
)
from .training_process_lane import TrainingProcessLane, TrainingProcessRequest, TrainingProcessResult
from .training_supervisor_guard import AttachedSupervisorGuard

logger = logging.getLogger(__name__)
DEFAULT_PREPROCESSING_PREVIEW_SAMPLES = 8
RAY_PREFLIGHT_TTL_SECONDS = 600.0

_FrozenDatasetVersion = (
    FrozenClassificationVersion | FrozenDetectionVersion | FrozenSegmentationVersion
)


def _ray_preflight_user_action(receipt) -> str:
    if not receipt.issues:
        return QCoreApplication.translate(
            "LearningMessages",
            "Повторите проверку Ray в настройках обучения.",
        )
    code = receipt.issues[0].code
    if "worker" in code:
        action = (
            QCoreApplication.translate(
                "LearningMessages",
                "установите на driver и workers тот же Screph-ML-Workers, что установлен в "
                "ML runtime Screph",
            )
        )
    elif "version" in code or "python_abi" in code:
        action = QCoreApplication.translate(
            "LearningMessages",
            "согласуйте версии Python, Ray, PyTorch и TorchVision",
        )
    elif "gpu" in code or "device" in code:
        action = QCoreApplication.translate(
            "LearningMessages",
            "выделите по одной GPU на процесс либо выберите CPU",
        )
    elif "shared" in code or "request" in code:
        action = QCoreApplication.translate(
            "LearningMessages",
            "проверьте, что локальный и кластерный пути ведут в одну папку",
        )
    elif "storage" in code or "checkpoint" in code:
        action = QCoreApplication.translate(
            "LearningMessages",
            "дайте Ray Train доступ на запись и чтение выбранного storage",
        )
    else:
        action = QCoreApplication.translate(
            "LearningMessages",
            "откройте журнал Ray Job и устраните указанную ошибку",
        )
    return QCoreApplication.translate(
        "LearningMessages",
        "{action}. Код: {code}.",
    ).format(action=action, code=code)


@dataclass(frozen=True, slots=True)
class _TrainingTaskAdapter:
    token: str
    draft_store_type: type
    version_request_type: type
    freeze_version: Callable[..., _FrozenDatasetVersion]
    runtime_probe_spec_format: str
    base_spec_format: str
    preview_spec_format: str
    worker_spec_format: str
    worker_module: str


_TASK_ADAPTERS = {
    CLASSIFICATION_TASK_REF: _TrainingTaskAdapter(
        token="classification",
        draft_store_type=ClassificationDraftStore,
        version_request_type=ClassificationVersionRequest,
        freeze_version=freeze_classification_version,
        runtime_probe_spec_format=CLASSIFICATION_RUNTIME_PROBE_SPEC_FORMAT,
        base_spec_format=CLASSIFICATION_BASE_SPEC_FORMAT,
        preview_spec_format=CLASSIFICATION_PREVIEW_SPEC_FORMAT,
        worker_spec_format=CLASSIFICATION_WORKER_SPEC_FORMAT,
        worker_module="training_experiments.classification_worker",
    ),
    DETECTION_TASK_REF: _TrainingTaskAdapter(
        token="detection",
        draft_store_type=DetectionDraftStore,
        version_request_type=DetectionVersionRequest,
        freeze_version=freeze_detection_version,
        runtime_probe_spec_format=DETECTION_RUNTIME_PROBE_SPEC_FORMAT,
        base_spec_format=DETECTION_BASE_SPEC_FORMAT,
        preview_spec_format=DETECTION_PREVIEW_SPEC_FORMAT,
        worker_spec_format=DETECTION_WORKER_SPEC_FORMAT,
        worker_module="training_experiments.detection_worker",
    ),
    INSTANCE_SEGMENTATION_TASK_REF: _TrainingTaskAdapter(
        token="segmentation",
        draft_store_type=SegmentationDraftStore,
        version_request_type=SegmentationVersionRequest,
        freeze_version=freeze_segmentation_version,
        runtime_probe_spec_format=SEGMENTATION_RUNTIME_PROBE_SPEC_FORMAT,
        base_spec_format=SEGMENTATION_BASE_SPEC_FORMAT,
        preview_spec_format=SEGMENTATION_PREVIEW_SPEC_FORMAT,
        worker_spec_format=SEGMENTATION_WORKER_SPEC_FORMAT,
        worker_module="training_experiments.segmentation_worker",
    ),
}

_ULTRALYTICS_DETECTION_ADAPTER = _TrainingTaskAdapter(
    token="detection",
    draft_store_type=DetectionDraftStore,
    version_request_type=DetectionVersionRequest,
    freeze_version=freeze_detection_version,
    runtime_probe_spec_format=ULTRALYTICS_DETECTION_RUNTIME_PROBE_SPEC_FORMAT,
    base_spec_format=ULTRALYTICS_DETECTION_BASE_SPEC_FORMAT,
    preview_spec_format=ULTRALYTICS_DETECTION_PREVIEW_SPEC_FORMAT,
    worker_spec_format=ULTRALYTICS_DETECTION_WORKER_SPEC_FORMAT,
    worker_module="training_experiments.ultralytics_detection_worker",
)

_ULTRALYTICS_SEGMENTATION_ADAPTER = _TrainingTaskAdapter(
    token="segmentation",
    draft_store_type=SegmentationDraftStore,
    version_request_type=SegmentationVersionRequest,
    freeze_version=freeze_segmentation_version,
    runtime_probe_spec_format=ULTRALYTICS_SEGMENTATION_RUNTIME_PROBE_SPEC_FORMAT,
    base_spec_format=ULTRALYTICS_SEGMENTATION_BASE_SPEC_FORMAT,
    preview_spec_format=ULTRALYTICS_SEGMENTATION_PREVIEW_SPEC_FORMAT,
    worker_spec_format=ULTRALYTICS_SEGMENTATION_WORKER_SPEC_FORMAT,
    worker_module="training_experiments.ultralytics_segmentation_worker",
)


def _task_adapter(task_ref: str) -> _TrainingTaskAdapter:
    try:
        return _TASK_ADAPTERS[str(task_ref)]
    except KeyError as error:
        raise ValueError(f"Unsupported training task: {task_ref}") from error


def _training_adapter(task_ref: str, architecture: str) -> _TrainingTaskAdapter:
    model = training_model_definition(task_ref, architecture)
    if model.backend_ref == ULTRALYTICS_BACKEND_REF:
        if task_ref == DETECTION_TASK_REF:
            return _ULTRALYTICS_DETECTION_ADAPTER
        if task_ref == INSTANCE_SEGMENTATION_TASK_REF:
            return _ULTRALYTICS_SEGMENTATION_ADAPTER
        raise ValueError(f"Unsupported Ultralytics training task: {task_ref}")
    return _task_adapter(task_ref)


@dataclass(frozen=True, slots=True)
class TrainingEnvironmentProbeResult:
    request_id: str
    task_ref: str
    architecture: str
    python_version: str
    torch_version: str
    torchvision_version: str
    backend_ref: str
    backend_version: str
    cuda_available: bool
    cuda_device_name: str | None
    pretrained_weights_status: str
    pretrained_weights_filename: str
    pretrained_weights_digest: str | None


@dataclass(frozen=True, slots=True)
class InterruptedTrainingRun:
    run_id: str
    task_ref: str
    reason: str
    completed_epoch: int
    total_epochs: int
    can_resume: bool


@dataclass(frozen=True, slots=True)
class TrainingRunSummary:
    run_id: str
    task_ref: str
    architecture: str
    executor: str
    state: str
    attempt_number: int
    completed_epoch: int
    total_epochs: int
    updated_at: str
    can_resume: bool
    snapshot_available: bool
    run_revision: int | None = None
    attempt_id: str = ""
    attempt_revision: int | None = None


class ImageTrainingController(QObject):
    running_changed = Signal(bool)
    phase_changed = Signal(str, str)
    progress_changed = Signal(float, object)
    completed = Signal(object)
    preprocessing_preview_ready = Signal(object)
    environment_probe_started = Signal(str, str, str)
    environment_probe_ready = Signal(object)
    environment_probe_failed = Signal(str, str, str, str)
    resume_available = Signal(object)
    resume_cleared = Signal()
    run_history_changed = Signal(object)
    displayed_run_changed = Signal(object)
    dataset_version_published = Signal()
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        *,
        workspace_root: str | Path,
        settings_manager=None,
        runtime_dependency_service: RuntimeDependencyService | None = None,
        program_mode_provider: Callable[[], str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._program_mode_provider = program_mode_provider
        self._workspace_root = Path(workspace_root).resolve(strict=True)
        self._runtime_dependency_service = (
            runtime_dependency_service
            if runtime_dependency_service is not None
            else RuntimeDependencyService(settings_manager=settings_manager)
        )
        self._preparation = QtJobController(
            self,
            current_context_revision=self._current_draft_revision,
        )
        self._preparation.finished.connect(self._on_preparation_finished)
        self._external_io = QtJobController(self)
        self._external_io.finished.connect(self._on_external_io_finished)
        self._run_io = QtJobController(self)
        self._run_io.finished.connect(self._on_durable_poll_finished)
        self._run_io_context = None
        self._process_lane: TrainingProcessLane | None = None
        self._active_process_request = None
        self._process_generation = 0
        self._probe_cancel_requested = False
        self._probe_cleanup_blocked = False
        self._shutdown_requested = False
        self._pending_terminal = None
        self._pending_run_terminal = None
        self._pending_interrupted = None
        self._request: TrainingLaunchRequest | None = None
        self._frozen: _FrozenDatasetVersion | None = None
        self._experiment: FrozenVisionExperiment | None = None
        self._python_command: tuple[str, ...] = ()
        self._run_id = ""
        self._run_token = ""
        self._work_dir: Path | None = None
        self._stderr_buffer = bytearray()
        self._worker_error = ""
        self._completed_event: dict[str, object] | None = None
        self._process_stage = ""
        self._worker_task_ref = ""
        self._probe_task_ref = ""
        self._probe_request_id = ""
        self._probe_architecture = ""
        self._probe_temp_dir: QTemporaryDir | None = None
        self._probe_lease_transferred = False
        self._preprocessing_preview_ready = False
        self._preview_seed = 0
        self._terminal_reported = False
        self._cancel_requested = False
        self._run_control: RunControlStore | None = None
        self._supervisor_spec: TrainingSupervisorSpec | None = None
        self._last_run_event_sequence = 0
        self._live_metrics: dict[str, float] = {}
        self._reconciliation_status = ""
        self._durable_observation_failed = False
        self._last_durable_phase = "queued"
        self._external_record: ExternalTrainingRunRecord | None = None
        self._external_record_path: Path | None = None
        self._ray_preflight_result: RayClusterPreflightResult | None = None
        self._supervisor_lane: TrainingProcessLane | None = None
        self._supervisor_request = None
        self._resume_context: (
            tuple[
                RunControlStore,
                TrainingSupervisorSpec,
                ResumeCheckpointEvidence | None,
            ]
            | None
        ) = None
        self._run_poll_timer = QTimer(self)
        self._run_poll_timer.setInterval(250)
        self._run_poll_timer.timeout.connect(self._poll_durable_run)
        application = QCoreApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.shutdown)

    @property
    def is_running(self) -> bool:
        return (
            self._request is not None
            or self._preparation.is_running
            or (self._process_lane is not None and (self._process_stage != "runtime-probe" or self._probe_cleanup_blocked))
            or self._supervisor_lane is not None
            or self._run_control is not None
            or (
                self._external_record is not None
                and not self._external_record.is_terminal
            )
        )

    @property
    def is_awaiting_preview_confirmation(self) -> bool:
        return self._preprocessing_preview_ready

    def describe_shutdown_tasks(self) -> list[str]:
        """Describe the existing owner policy without changing run authority."""
        if not self.is_running or self._shutdown_requested:
            return []
        if self._external_record is not None and not self._external_record.is_terminal:
            return [self.tr("Обучение в Ray продолжится после закрытия приложения.")]
        if self._run_control is not None and self._supervisor_lane is None:
            return [self.tr("Обучение в отдельном процессе продолжится после закрытия приложения.")]
        return [self.tr("Подготовка или подключённое обучение будет остановлено при закрытии окна.")]

    @property
    def is_probing_environment(self) -> bool:
        return self._process_stage == "runtime-probe" and self._process_lane is not None

    @property
    def can_resume(self) -> bool:
        return self._resume_context is not None and self._resume_context[2] is not None

    def probe_environment(self, *, task_ref: str, architecture: str) -> bool:
        mode = self._program_mode_provider() if self._program_mode_provider is not None else ""
        require_training_model_allowed(mode, task_ref, architecture)
        if not architecture:
            raise ValueError("architecture is required")
        adapter = _training_adapter(task_ref, architecture)
        if self._shutdown_requested or self.is_running or self._process_lane is not None:
            return False
        request_id = uuid4().hex
        self._probe_request_id = request_id
        self._probe_task_ref = task_ref
        self._probe_architecture = architecture
        self._probe_cancel_requested = False
        self.environment_probe_started.emit(request_id, task_ref, architecture)
        try:
            command = tuple(
                self._runtime_dependency_service.python_command_for_component("ml.runtime")
            )
            if not command:
                raise RuntimeError("ML runtime did not provide a Python command")
            probe_root = self._workspace_root / "runtime_probe"
            probe_root.mkdir(parents=True, exist_ok=True)
            temporary = QTemporaryDir(str(probe_root / "probe-XXXXXX"))
            if not temporary.isValid():
                raise RuntimeError("Cannot create a temporary ML runtime probe directory")
            self._probe_temp_dir = temporary
            spec = {
                "format": adapter.runtime_probe_spec_format,
                "architecture": architecture,
            }
            spec_path = Path(temporary.path()) / "runtime-probe-spec.json"
            spec_path.write_bytes(canonical_json_bytes(spec))
            self._python_command = command
            self._worker_task_ref = task_ref
            self._start_worker_process(
                spec_path,
                stage="runtime-probe",
                phase="",
                announce_phase=False,
            )
        except Exception as error:
            if self._process_lane is None or self._process_lane.cleanup_complete is True:
                self._reset_environment_probe()
            self.environment_probe_failed.emit(request_id, task_ref, architecture, str(error))
            raise
        return True

    def start(self, request: TrainingLaunchRequest) -> None:
        if not isinstance(request, TrainingLaunchRequest):
            raise TypeError("request must be TrainingLaunchRequest")
        mode = self._program_mode_provider() if self._program_mode_provider is not None else ""
        require_current_profile_action_allowed(mode, "training.start", task_ref=request.task_ref)
        require_training_model_allowed(mode, request.task_ref, request.architecture)
        if request.execution.executor not in training_mode_policy(mode).task_policy(request.task_ref).allowed_executor_ids:
            raise ValueError("executor_outside_mode_profile")
        if self._shutdown_requested or self.is_running or self._process_lane is not None:
            raise RuntimeError("A Learning ML operation is already active")
        if request.execution.executor == RAY_EXECUTOR and request.task_ref != (
            CLASSIFICATION_TASK_REF
        ):
            raise ValueError(
                "Distributed Ray training currently supports classification only"
            )
        command = tuple(
            self._runtime_dependency_service.python_command_for_component("ml.runtime")
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        self._resume_context = None
        self.resume_cleared.emit()
        self._request = request
        self._python_command = command
        self._run_token = uuid4().hex
        self._run_id = f"run:{self._run_token}"
        self._cancel_requested = False
        self._terminal_reported = False
        self._preprocessing_preview_ready = False
        self._worker_task_ref = request.task_ref
        self._preview_seed = request.seed
        self._ray_preflight_result = None
        self.running_changed.emit(True)
        try:
            if request.execution.executor == RAY_EXECUTOR:
                self._start_ray_preflight("learning.ray.preflight.before-freeze")
            else:
                self._start_dataset_freeze()
        except Exception:
            self._reset_after_terminal()
            raise

    def cancel(self) -> bool:
        if self.cleanup_error_code is not None:
            if self.is_probing_environment:
                self._probe_cancel_requested = True
            else:
                self._cancel_requested = True
            for lane in (self._process_lane, self._supervisor_lane):
                if lane is not None:
                    lane.request_stop()
            return self.retry_cleanup()
        if not self.is_running:
            return False
        self._cancel_requested = True
        if self._external_record is not None:
            self._request_external_cancel()
            return True
        if self._run_control is not None:
            self._request_durable_cancel()
            return True
        if self._preparation.is_running:
            return self._preparation.cancel("Training cancelled by the user")
        lane = self._process_lane
        if lane is None:
            self._report_cancelled()
            return True
        lane.request_stop()
        return True

    def cancel_environment_probe(self) -> bool:
        if not self.is_probing_environment or self._process_lane is None:
            return False
        self._probe_cancel_requested = True
        self._process_lane.request_stop()
        return True

    def continue_training(self) -> None:
        if not self._preprocessing_preview_ready or self._process_lane is not None:
            raise RuntimeError("Training input preview is not awaiting confirmation")
        request = self._request
        if request is None:
            raise RuntimeError("Training request is unavailable")
        self._preprocessing_preview_ready = False
        try:
            if request.execution.executor == RAY_EXECUTOR and not (
                self._ray_preflight_is_fresh(request.execution)
            ):
                self._start_ray_preflight("learning.ray.preflight.before-submit")
                return
            self._launch_training_supervisor()
        except Exception as error:
            self._report_failure(str(error))

    def resume_interrupted(self) -> None:
        context = self._resume_context
        if context is None or context[2] is None:
            raise RuntimeError("Interrupted training has no resumable checkpoint")
        if self.is_running or self._process_lane is not None:
            raise RuntimeError("A Learning ML operation is already active")
        store, previous_spec, checkpoint = context
        artifacts = ArtifactStore(
            Path(previous_spec.publication.artifact_root).resolve(strict=True)
        )
        if artifacts.current_digest(checkpoint.artifact_ref) != (
            checkpoint.content_sha256
        ):
            raise RuntimeError("Resume checkpoint is no longer available")
        command = tuple(
            self._runtime_dependency_service.python_command_for_component("ml.runtime")
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        worker_document = parse_canonical_json_bytes(
            Path(previous_spec.worker_spec_path).resolve(strict=True).read_bytes()
        )
        if not isinstance(worker_document, dict):
            raise RuntimeError("Training worker spec is not an object")
        attempt_id = f"attempt:{uuid4().hex}"
        work_dir = Path(previous_spec.publication.work_dir).resolve(strict=True)
        worker_spec_path, supervisor_spec_path = attempt_spec_paths(
            work_dir,
            attempt_id,
        )
        worker_document["attempt_id"] = attempt_id
        worker_document["resume_checkpoint_ref"] = checkpoint.artifact_ref
        worker_document["resume_checkpoint_digest"] = checkpoint.content_sha256
        worker_spec_path.write_bytes(canonical_json_bytes(worker_document))
        supervisor_spec = TrainingSupervisorSpec(
            control_database_path=str(store.path),
            worker_spec_path=str(worker_spec_path),
            attempt_id=attempt_id,
            launch_nonce=f"launch:{uuid4().hex}",
            lease_nonce=f"lease:{uuid4().hex}",
            max_wall_seconds=previous_spec.max_wall_seconds,
            publication=previous_spec.publication,
            launch_mode=previous_spec.launch_mode,
        )
        write_supervisor_spec(supervisor_spec_path, supervisor_spec)
        supervisor_spec = read_supervisor_spec(supervisor_spec_path)
        prepared_snapshot: RunControlSnapshot | None = None
        try:
            prepared_snapshot = store.prepare_resume_attempt(
                attempt_id=attempt_id,
                checkpoint_ref=checkpoint.artifact_ref,
                checkpoint_digest=checkpoint.content_sha256,
            )
            self._python_command = command
            self._run_control = store
            self._supervisor_spec = supervisor_spec
            self._run_id = previous_spec.publication.run_id
            self._run_token = previous_spec.publication.run_token
            self._work_dir = work_dir
            self._worker_task_ref = previous_spec.publication.task_ref
            self._last_run_event_sequence = store.snapshot().last_event_sequence
            self._live_metrics.clear()
            self._reconciliation_status = ""
            self._durable_observation_failed = False
            self._last_durable_phase = "queued"
            self._terminal_reported = False
            self._cancel_requested = False
            self._resume_context = None
            self.resume_cleared.emit()
            self.running_changed.emit(True)
            self.progress_changed.emit(
                checkpoint.completed_epoch / checkpoint.total_epochs,
                {
                    "epoch": checkpoint.completed_epoch,
                    "epochs": checkpoint.total_epochs,
                },
            )
            self.phase_changed.emit(
                "starting",
                QCoreApplication.translate(
                    "LearningMessages",
                    "Продолжаем обучение после эпохи {completed_epoch}…",
                ).format(completed_epoch=checkpoint.completed_epoch),
            )
            if supervisor_spec.launch_mode == LOCAL_ATTACHED:
                self._start_attached_supervisor(
                    supervisor_spec_path,
                    activation_token=supervisor_spec.launch_nonce,
                )
            else:
                self._start_detached_supervisor(supervisor_spec_path)
        except Exception as error:
            if prepared_snapshot is not None:
                try:
                    store.abort_resume_before_activation(
                        expected_snapshot=prepared_snapshot,
                        reconciler_lease_nonce=f"lease:reconcile:{uuid4().hex}",
                        owner_id="reconciler:desktop",
                    )
                except RunControlConflictError:
                    logger.info("Resume launch observation changed before failure publication")
            self._run_control = None
            self._supervisor_spec = None
            self.running_changed.emit(False)
            self.failed.emit(str(error))
            if store.snapshot().run_state is RunState.INTERRUPTED:
                self._attach_interrupted_run(store, supervisor_spec)
            else:
                self.refresh_run_history()
            return
        self._run_poll_timer.start()
        self.refresh_run_history()

    def refresh_preprocessing_preview(self) -> None:
        if not self._preprocessing_preview_ready or self._process_lane is not None:
            raise RuntimeError("Training input preview is not ready to refresh")
        self._preview_seed = (self._preview_seed + 1) % 2_147_483_648
        self._preprocessing_preview_ready = False
        try:
            self._launch_preprocessing_preview()
        except Exception as error:
            self._report_failure(str(error))

    def reattach_existing_run(self) -> bool:
        if self.is_running or self._process_lane is not None:
            return False
        run_root = self._workspace_root / "run_work"
        if not run_root.is_dir():
            return False
        external_paths = sorted(
            run_root.glob("*/external-run.json"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        latest_external_terminal: ExternalTrainingRunRecord | None = None
        for record_path in external_paths:
            try:
                record = read_external_run_record(record_path)
                read_training_job_bundle(record.local_bundle_path)
            except Exception:
                logger.exception("External Learning run record could not be read")
                continue
            if record.is_terminal:
                if latest_external_terminal is None:
                    latest_external_terminal = record
                continue
            self._external_record = record
            self._external_record_path = record_path.resolve(strict=True)
            self._run_id = record.run_id
            self._run_token = record.run_token
            self._work_dir = record_path.parent.resolve(strict=True)
            self._worker_task_ref = record.task_ref
            self._terminal_reported = False
            self._cancel_requested = record.state == "cancelling"
            self.running_changed.emit(True)
            self.phase_changed.emit(
                "reattached",
                QCoreApplication.translate(
                    "LearningMessages",
                    "Screph снова подключён к Ray job по cluster-side submission ID…",
                ),
            )
            self._run_poll_timer.setInterval(1500)
            self._run_poll_timer.start()
            self.refresh_run_history()
            self._poll_external_run()
            return True
        controls = sorted(
            run_root.glob("*/control.sqlite3"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        latest_terminal: tuple[RunControlStore, TrainingSupervisorSpec] | None = None
        for control_path in controls:
            try:
                store = RunControlStore.open(control_path)
                snapshot = store.snapshot()
                _worker_path, supervisor_path = attempt_spec_paths(
                    control_path.parent,
                    snapshot.attempt_id,
                )
                spec = read_supervisor_spec(supervisor_path)
                if snapshot.is_terminal:
                    if latest_terminal is None:
                        latest_terminal = (store, spec)
                    continue
                if snapshot.run_state is RunState.INTERRUPTED:
                    self._attach_interrupted_run(store, spec)
                    return False
                if (
                    spec.publication.run_id != snapshot.run_id
                    or spec.attempt_id != snapshot.attempt_id
                ):
                    continue
            except Exception:
                logger.exception("Durable Learning run could not be reattached")
                continue
            self._run_control = store
            self._supervisor_spec = spec
            self._run_id = snapshot.run_id
            self._run_token = spec.publication.run_token
            self._work_dir = control_path.parent.resolve(strict=True)
            self._worker_task_ref = spec.publication.task_ref
            self._last_run_event_sequence = 0
            self._live_metrics.clear()
            self._reconciliation_status = ""
            self._durable_observation_failed = False
            self._last_durable_phase = "queued"
            self._terminal_reported = False
            self._cancel_requested = False
            self.running_changed.emit(True)
            self.phase_changed.emit("reattached", self.tr("Screph снова подключён к наблюдению обучения…"))
            self._run_poll_timer.start()
            self.refresh_run_history()
            self._poll_durable_run()
            return True
        if latest_terminal is not None:
            self._recover_terminal_run(*latest_terminal)
        elif latest_external_terminal is not None and (
            latest_external_terminal.state == "completed"
        ):
            try:
                job = read_training_job_bundle(
                    latest_external_terminal.local_bundle_path
                )
                self.completed.emit(
                    import_training_result(
                        latest_external_terminal.local_result_path,
                        expected_job=job,
                        artifact_root=latest_external_terminal.artifact_root,
                    )
                )
            except Exception:
                logger.exception(
                    "Completed external Learning run could not be recovered"
                )
        return False

    def refresh_run_history(self) -> tuple[TrainingRunSummary, ...]:
        run_root = self._workspace_root / "run_work"
        summaries: list[TrainingRunSummary] = []
        if run_root.is_dir():
            for record_path in run_root.glob("*/external-run.json"):
                try:
                    record = read_external_run_record(record_path)
                    completed_epoch = 0
                    if record.state == "completed":
                        portable = read_training_result_manifest(
                            record.local_result_path,
                            expected_job=read_training_job_bundle(
                                record.local_bundle_path
                            ),
                        )
                        if portable.output_manifest_ref is not None:
                            result = load_training_run_result(
                                artifact_root=record.artifact_root,
                                output_manifest_ref=portable.output_manifest_ref,
                                output_manifest_digest=str(
                                    portable.output_manifest_digest or ""
                                ),
                            )
                            completed_epoch = int(
                                dict(result.metrics).get("epoch") or 0
                            )
                    summaries.append(
                        TrainingRunSummary(
                            run_id=record.run_id,
                            task_ref=record.task_ref,
                            architecture=record.architecture,
                            executor=record.execution.executor,
                            state=record.state,
                            attempt_number=1,
                            completed_epoch=completed_epoch,
                            total_epochs=record.epochs,
                            updated_at=record.updated_at,
                            can_resume=False,
                            snapshot_available=False,
                        )
                    )
                except Exception:
                    logger.exception("External Learning history item could not be read")
            for control_path in run_root.glob("*/control.sqlite3"):
                try:
                    store = RunControlStore.open(control_path)
                    snapshot = store.snapshot()
                    _worker_path, supervisor_path = attempt_spec_paths(
                        control_path.parent,
                        snapshot.attempt_id,
                    )
                    spec = read_supervisor_spec(supervisor_path)
                    completed_epoch = 0
                    for event in reversed(store.events_since()):
                        if (
                            event.get("attempt_id") != snapshot.attempt_id
                            or event.get("event_type") != "progress_reported"
                        ):
                            continue
                        payload = event.get("payload")
                        if isinstance(payload, dict):
                            completed_epoch = int(payload.get("completed_units") or 0)
                        break
                    checkpoint = None
                    if (
                        snapshot.run_state is RunState.INTERRUPTED
                        or snapshot.resume_checkpoint_ref is not None
                    ):
                        checkpoint = interrupted_checkpoint_evidence(store, spec)
                        if checkpoint is not None:
                            completed_epoch = max(
                                completed_epoch,
                                checkpoint.completed_epoch,
                            )
                    summaries.append(
                        TrainingRunSummary(
                            run_id=snapshot.run_id,
                            task_ref=spec.publication.task_ref,
                            architecture=spec.publication.architecture,
                            executor=spec.publication.execution.executor,
                            state=snapshot.run_state.value,
                            attempt_number=snapshot.attempt_number,
                            completed_epoch=completed_epoch,
                            total_epochs=spec.publication.epochs,
                            updated_at=snapshot.run_updated_at,
                            can_resume=(
                                snapshot.run_state is RunState.INTERRUPTED
                                and checkpoint is not None
                            ),
                            snapshot_available=True,
                            run_revision=snapshot.run_revision,
                            attempt_id=snapshot.attempt_id,
                            attempt_revision=snapshot.attempt_revision,
                        )
                    )
                except Exception:
                    logger.exception("Learning run history item could not be read")
        result = tuple(
            sorted(
                summaries,
                key=lambda item: (item.updated_at, item.run_id),
                reverse=True,
            )
        )
        self.run_history_changed.emit(result)
        return result

    def export_run_snapshot(
        self,
        run_id: str,
        destination_parent: str | Path,
    ) -> TrainingRunSnapshotBundle:
        """Export a consistent control-plane snapshot for one visible run."""

        run_token, control_path, _store, snapshot = self._run_control_context(run_id)
        parent = Path(destination_parent).expanduser().resolve(strict=True)
        if not parent.is_dir():
            raise NotADirectoryError(str(parent))
        destination = parent / (
            f"screph-training-run-{run_token}-r{snapshot.run_revision}-"
            f"e{snapshot.last_event_sequence}"
        )
        return export_training_run_snapshot(
            control_path,
            destination,
            artifact_root=self._workspace_root / "artifacts",
        )

    def training_run_observer_ref(
        self,
        run_id: str,
        *,
        project_id: str,
        project_revision: str,
    ):
        """Capture the exact durable run identity for Run and inspect."""

        from runtime.ml.training_observer_target import (
            build_training_run_observer_ref,
        )

        _run_token, control_path, _store, _snapshot = self._run_control_context(run_id)
        return build_training_run_observer_ref(
            control_database_path=control_path,
            artifact_root=self._workspace_root / "artifacts",
            project_id=project_id,
            project_revision=project_revision,
        )

    def compare_runs(
        self,
        left_run_id: str,
        right_run_id: str,
    ) -> TrainingRunComparison:
        """Compare two completed runs using their exact immutable evidence."""

        left = self._completed_run_evidence(left_run_id)
        right = self._completed_run_evidence(right_run_id)
        return compare_training_run_evidence(left, right)

    def _completed_run_evidence(self, run_id: str) -> TrainingRunEvidence:
        external = self._external_record_for_run(run_id)
        if external is not None:
            if external.state != "completed":
                raise ValueError("Only completed training runs can be compared")
            portable = read_training_result_manifest(
                external.local_result_path,
                expected_job=read_training_job_bundle(external.local_bundle_path),
            )
            result = load_training_run_result(
                artifact_root=external.artifact_root,
                output_manifest_ref=str(portable.output_manifest_ref or ""),
                output_manifest_digest=str(portable.output_manifest_digest or ""),
            )
            return self._run_evidence_from_result(
                run_id=external.run_id,
                artifact_root=Path(external.artifact_root),
                expected_spec_ref=result.experiment_spec_ref,
                expected_spec_digest=result.experiment_spec_digest,
                expected_task_ref=external.task_ref,
                result=result,
            )
        _token, _control_path, store, snapshot = self._run_control_context(run_id)
        if snapshot.run_state is not RunState.COMPLETED:
            raise ValueError("Only completed training runs can be compared")
        completed_event = next(
            (
                event
                for event in reversed(store.events_since())
                if event.get("attempt_id") == snapshot.attempt_id
                and event.get("event_type") == "run_completed"
            ),
            None,
        )
        if completed_event is None:
            raise RuntimeError("Completed run has no completion evidence")
        completed_payload = completed_event.get("payload")
        if not isinstance(completed_payload, Mapping):
            raise RuntimeError("Completed run evidence is invalid")

        artifact_root = self._workspace_root / "artifacts"
        result = load_training_run_result(
            artifact_root=artifact_root,
            output_manifest_ref=str(completed_payload.get("output_manifest_ref") or ""),
            output_manifest_digest=str(
                completed_payload.get("output_manifest_digest") or ""
            ),
        )
        return self._run_evidence_from_result(
            run_id=snapshot.run_id,
            artifact_root=artifact_root,
            expected_spec_ref=snapshot.spec_ref,
            expected_spec_digest=snapshot.spec_digest,
            expected_task_ref=None,
            result=result,
        )

    def _run_evidence_from_result(
        self,
        *,
        run_id: str,
        artifact_root: Path,
        expected_spec_ref: str,
        expected_spec_digest: str,
        expected_task_ref: str | None,
        result: TrainingRunResult,
    ) -> TrainingRunEvidence:
        artifacts = ArtifactStore(artifact_root.resolve(strict=True))
        if (
            result.run_id != run_id
            or result.experiment_spec_ref != expected_spec_ref
            or result.experiment_spec_digest != expected_spec_digest
        ):
            raise RuntimeError("Training result does not match run-control evidence")
        if artifacts.current_digest(expected_spec_ref) != expected_spec_digest:
            raise RuntimeError("ExperimentSpec digest changed")
        experiment = artifacts.load_json(expected_spec_ref)
        if not isinstance(experiment, Mapping):
            raise RuntimeError("ExperimentSpec must be an object")
        require_valid_experiment_spec(experiment)
        if (
            experiment.get("run_id") != run_id
            or experiment.get("dataset_version_ref") != result.dataset_version_ref
            or experiment.get("dataset_version_digest") != result.dataset_version_digest
        ):
            raise RuntimeError("ExperimentSpec does not match the completed result")
        if expected_task_ref is not None and experiment.get("task_ref") != (
            expected_task_ref
        ):
            raise RuntimeError("External run task differs from ExperimentSpec")

        training_data_view = experiment["training_data_view"]
        evaluator = experiment["evaluator"]
        split_ref = str(training_data_view["split_assignment_ref"])
        split_digest = str(training_data_view["split_assignment_digest"])
        for artifact_ref, digest, label in (
            (
                result.dataset_version_ref,
                result.dataset_version_digest,
                "DatasetVersion",
            ),
            (split_ref, split_digest, "split assignment"),
        ):
            if artifacts.current_digest(artifact_ref) != digest:
                raise RuntimeError(f"{label} digest changed")

        candidate = artifacts.load_json(result.candidate_manifest_ref)
        if not isinstance(candidate, Mapping) or candidate.get("format") != (
            CANDIDATE_FORMAT
        ):
            raise RuntimeError("Candidate manifest is invalid")
        if (
            candidate.get("run_id") != run_id
            or candidate.get("task_ref") != experiment.get("task_ref")
            or candidate.get("experiment_spec_ref") != expected_spec_ref
            or candidate.get("experiment_spec_digest") != expected_spec_digest
            or candidate.get("dataset_version_ref") != result.dataset_version_ref
            or candidate.get("dataset_version_digest") != result.dataset_version_digest
        ):
            raise RuntimeError("Candidate manifest does not match run evidence")
        class_ids = candidate.get("class_ids")
        class_names = candidate.get("class_names")
        architecture = candidate.get("architecture")
        if (
            not isinstance(class_ids, list)
            or not isinstance(class_names, list)
            or not class_ids
            or len(class_ids) != len(class_names)
            or any(type(value) is not str or not value for value in class_ids)
            or any(type(value) is not str or not value for value in class_names)
            or type(architecture) is not str
            or not architecture
        ):
            raise RuntimeError("Candidate class mapping or architecture is invalid")

        metrics: dict[str, float] = {}
        for name, value in result.metrics:
            if (
                name == "epoch"
                or isinstance(value, bool)
                or not isinstance(value, (int, float))
            ):
                continue
            number = float(value)
            if not math.isfinite(number):
                raise RuntimeError(f"Training metric {name} is not finite")
            metric_ref = metric_ref_for_name(name)
            if metric_ref in metrics:
                raise RuntimeError(f"Training metric {metric_ref} is duplicated")
            metrics[metric_ref] = number

        return TrainingRunEvidence(
            run_id=run_id,
            task_ref=str(experiment["task_ref"]),
            architecture=architecture,
            dataset_version_ref=result.dataset_version_ref,
            dataset_version_digest=result.dataset_version_digest,
            split_assignment_ref=split_ref,
            split_assignment_digest=split_digest,
            class_map=tuple(zip(class_ids, class_names, strict=True)),
            metric_protocol_ref=str(evaluator["metric_protocol_ref"]),
            metric_protocol_version=str(evaluator["metric_protocol_version"]),
            primary_metric_ref=str(evaluator["primary_metric_ref"]),
            primary_metric_direction=str(evaluator["primary_metric_direction"]),
            metrics=tuple(sorted(metrics.items())),
            execution=result.execution,
        )

    def _external_record_for_run(self, run_id: str) -> ExternalTrainingRunRecord | None:
        requested = str(run_id).strip()
        if not requested:
            raise ValueError("run_id is required")
        run_root = self._workspace_root / "run_work"
        if not run_root.is_dir():
            return None
        matches: list[ExternalTrainingRunRecord] = []
        for path in run_root.glob("*/external-run.json"):
            record = read_external_run_record(path)
            if record.run_id == requested:
                matches.append(record)
        if len(matches) > 1:
            raise RuntimeError("External training run identity is duplicated")
        return matches[0] if matches else None

    def _run_control_context(
        self,
        run_id: str,
    ) -> tuple[str, Path, RunControlStore, RunControlSnapshot]:
        requested_run_id = str(run_id).strip()
        if not requested_run_id:
            raise ValueError("run_id is required")
        run_token = requested_run_id.removeprefix("run:")
        if len(run_token) != 32 or any(
            character not in "0123456789abcdef" for character in run_token
        ):
            raise ValueError("run_id is not a Screph image-training run")
        control_path = self._workspace_root / "run_work" / run_token / "control.sqlite3"
        store = RunControlStore.open(control_path)
        snapshot = store.snapshot()
        if snapshot.run_id != requested_run_id:
            raise RuntimeError("Training run identity does not match its workspace")
        return run_token, control_path, store, snapshot

    @property
    def cleanup_complete(self) -> bool:
        return (self._preparation.cleanup_complete is True
                and self._external_io.cleanup_complete is True
                and self._run_io.cleanup_complete is True
                and (self._process_lane is None or self._process_lane.cleanup_complete is True)
                and (self._supervisor_lane is None or self._supervisor_lane.cleanup_complete is True))

    @property
    def cleanup_error_code(self) -> str | None:
        for lane in (self._process_lane, self._supervisor_lane):
            if lane is not None and lane.cleanup_error_code is not None:
                return lane.cleanup_error_code
        return None

    def request_shutdown(self) -> None:
        self._shutdown_requested = True
        self._run_poll_timer.stop()
        self._preparation.request_shutdown()
        self._external_io.request_shutdown()
        self._run_io.request_shutdown()
        # Established detached supervisors and Ray jobs have independent lives.
        # App-owned attached/transient lanes keep their own immutable context.
        for lane in (self._process_lane, self._supervisor_lane):
            if lane is not None:
                lane.close()

    def shutdown(self) -> None:
        self.request_shutdown()

    def retry_cleanup(self) -> bool:
        retried = False
        for lane in (self._process_lane, self._supervisor_lane):
            if lane is not None:
                retried = lane.retry_cleanup() or retried
        return retried

    def _current_draft_revision(self) -> str:
        request = self._request
        if request is None:
            return ""
        try:
            with _task_adapter(request.task_ref).draft_store_type.open(
                request.database_path
            ) as store:
                return str(store.revision)
        except Exception:
            return "unavailable"

    def _start_dataset_freeze(self) -> None:
        request = self._request
        if request is None:
            raise RuntimeError("Training request is unavailable")
        adapter = _training_adapter(request.task_ref, request.architecture)
        version_request = adapter.version_request_type(
            database_path=request.database_path,
            artifact_root=request.artifact_root,
            dataset_token=request.draft_id.split(":", 1)[-1],
            expected_revision=request.expected_revision,
            validation_fraction=request.validation_fraction,
            test_fraction=request.test_fraction,
            seed=request.seed,
        )
        self.phase_changed.emit(
            "preparing",
            QCoreApplication.translate(
                "LearningMessages",
                "Проверяем изображения и создаём неизменяемую версию датасета…",
            ),
        )
        self._preparation.start(
            f"learning.{self._task_token()}.freeze",
            lambda _job_request, token: adapter.freeze_version(
                version_request,
                checkpoint=token.checkpoint,
            ),
            context_revision=str(request.expected_revision),
        )

    def _start_ray_preflight(self, operation: str) -> None:
        request = self._request
        if request is None or request.execution.executor != RAY_EXECUTOR:
            raise RuntimeError("Ray training request is unavailable")
        if operation not in {
            "learning.ray.preflight.before-freeze",
            "learning.ray.preflight.before-submit",
        }:
            raise ValueError("Unsupported Ray preflight operation")
        self.phase_changed.emit(
            "cluster-preflight",
            QCoreApplication.translate(
                "LearningMessages",
                "Проверяем TorchTrainer, workers и общие хранилища Ray-кластера…",
            ),
        )
        self._preparation.start(
            operation,
            lambda _job_request, token: run_managed_ray_cluster_preflight(
                request.execution,
                python_command=self._python_command,
                expected_worker_version=SCREPH_VERSION,
                checkpoint=token.checkpoint,
                timeout_seconds=120.0,
            ),
            context_revision=str(request.expected_revision),
            timeout_seconds=135.0,
        )

    def _ray_preflight_is_fresh(self, execution) -> bool:
        result = self._ray_preflight_result
        return bool(
            result is not None
            and result.receipt.ready
            and result.request.execution_digest
            == ray_preflight_execution_digest(execution)
            and time.monotonic() - result.qualified_monotonic
            <= RAY_PREFLIGHT_TTL_SECONDS
        )

    def _on_preparation_finished(self, result: JobResult) -> None:
        if result.status is not JobStatus.SUCCEEDED:
            if result.status is JobStatus.CANCELLED or self._cancel_requested:
                self._report_cancelled()
            else:
                message = (
                    result.error.message
                    if result.error is not None
                    else "Unknown error"
                )
                self._report_failure(message)
            return
        if result.request.operation in {
            "learning.ray.preflight.before-freeze",
            "learning.ray.preflight.before-submit",
        }:
            if not isinstance(result.value, RayClusterPreflightResult):
                self._report_failure("Ray preflight returned an invalid result")
                return
            if not result.value.receipt.ready:
                self._report_failure(
                    QCoreApplication.translate(
                        "LearningMessages",
                        "Ray-кластер не готов к выбранному запуску: "
                        "{ray_preflight_user_action}",
                    ).format(
                        ray_preflight_user_action=_ray_preflight_user_action(result.value.receipt),
                    )
                )
                return
            self._ray_preflight_result = result.value
            try:
                if result.request.operation.endswith("before-freeze"):
                    self._start_dataset_freeze()
                else:
                    self._launch_training_supervisor()
            except Exception as error:
                logger.exception("Ray preflight continuation failed")
                self._report_failure(str(error))
            return
        if not isinstance(
            result.value,
            (
                FrozenClassificationVersion,
                FrozenDetectionVersion,
                FrozenSegmentationVersion,
            ),
        ):
            self._report_failure("Dataset freeze returned an invalid result")
            return
        self._frozen = result.value
        self.dataset_version_published.emit()
        try:
            self._launch_base_preparation()
        except Exception as error:
            logger.exception("Classification worker launch failed")
            self._report_failure(str(error))

    def _launch_base_preparation(self) -> None:
        request = self._request
        frozen = self._frozen
        if request is None or frozen is None:
            raise RuntimeError("Training preparation context is incomplete")
        work_dir = self._workspace_root / "run_work" / self._run_token
        work_dir.mkdir(parents=True, exist_ok=False)
        self._work_dir = work_dir.resolve(strict=True)
        adapter = _training_adapter(request.task_ref, request.architecture)
        spec = {
            "format": adapter.base_spec_format,
            "output_dir": str(self._work_dir),
            "architecture": request.architecture,
            "pretrained": request.pretrained,
            "class_count": len(frozen.class_ids),
            "image_size": request.image_size,
            "seed": request.seed,
            # Base-model initialization is CPU-safe and its output is portable.
            # The Ray device policy is frozen separately for the cluster workers.
            "requested_device": (
                "cpu" if request.execution.executor == RAY_EXECUTOR else request.device
            ),
        }
        spec_path = self._work_dir / "base-preparation-spec.json"
        spec_path.write_bytes(canonical_json_bytes(spec))
        self._start_worker_process(
            spec_path,
            stage="base-preparation",
            phase=QCoreApplication.translate(
                "LearningMessages",
                "Готовим воспроизводимое начальное состояние модели…",
            ),
        )

    def _publish_experiment_from_base(self, event: dict[str, object]) -> None:
        request = self._request
        frozen = self._frozen
        work_dir = self._work_dir
        if request is None or frozen is None or work_dir is None:
            raise RuntimeError("Base-model preparation context is incomplete")
        checkpoint = Path(str(event.get("checkpoint_path") or "")).resolve(strict=True)
        if checkpoint.parent != work_dir or checkpoint.name != "base-model.pt":
            raise RuntimeError("Base-model worker returned an unexpected output path")
        experiment_request = VisionExperimentRequest(
            task_ref=request.task_ref,
            artifact_root=request.artifact_root,
            run_token=self._run_token,
            run_id=self._run_id,
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            training_view_ref=frozen.training_view_ref,
            training_view_digest=frozen.training_view_digest,
            split_ref=frozen.split_ref,
            split_digest=frozen.split_digest,
            architecture=request.architecture,
            pretrained=request.pretrained,
            base_checkpoint_path=str(checkpoint),
            torch_version=str(event.get("torch_version") or ""),
            backend_ref=str(event.get("backend_ref") or ""),
            backend_version=str(event.get("backend_version") or ""),
            python_version=str(event.get("python_version") or ""),
            resolved_device=(
                ("cuda" if request.execution.ray_use_gpu else "cpu")
                if request.execution.executor == RAY_EXECUTOR
                else str(event.get("resolved_device") or "")
            ),
            upstream_weights_digest=(
                str(event["upstream_weights_digest"])
                if event.get("upstream_weights_digest") is not None
                else None
            ),
            upstream_weights_filename=(
                str(event["upstream_weights_filename"])
                if event.get("upstream_weights_filename") is not None
                else None
            ),
            epochs=request.epochs,
            batch_size=request.batch_size,
            learning_rate=request.learning_rate,
            image_size=request.image_size,
            seed=request.seed,
            augmentation=request.augmentation,
            runtime_distribution_scope=(
                "externally-managed Ray worker runtime"
                if request.execution.executor == RAY_EXECUTOR
                else "project-local managed runtime"
            ),
        )
        self._experiment = publish_vision_experiment(experiment_request)

    def _launch_training_supervisor(self) -> None:
        request = self._request
        frozen = self._frozen
        experiment = self._experiment
        if (
            request is None
            or frozen is None
            or experiment is None
            or self._work_dir is None
        ):
            raise RuntimeError("Immutable experiment context is incomplete")
        attempt_id = f"attempt:{uuid4().hex}"
        adapter = _training_adapter(request.task_ref, request.architecture)
        spec = {
            "format": adapter.worker_spec_format,
            "run_id": self._run_id,
            "attempt_id": attempt_id,
            "artifact_root": request.artifact_root,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "dataset_version_ref": frozen.version_ref,
            "dataset_version_digest": frozen.version_digest,
            "training_view_ref": frozen.training_view_ref,
            "training_view_digest": frozen.training_view_digest,
            "base_model_ref": experiment.base_model_ref,
            "base_model_digest": experiment.base_model_digest,
            "output_dir": str(self._work_dir),
            "architecture": request.architecture,
            "epochs": request.epochs,
            "batch_size": request.batch_size,
            "learning_rate": request.learning_rate,
            "image_size": request.image_size,
            "seed": request.seed,
            "device": experiment.resolved_device,
            "augmentation": request.augmentation,
            "max_output_bytes": experiment.max_output_bytes,
            "class_ids": list(frozen.class_ids),
            "class_names": list(frozen.class_names),
            "resume_checkpoint_ref": None,
            "resume_checkpoint_digest": None,
        }
        store: RunControlStore | None = None
        launch_snapshot: RunControlSnapshot | None = None
        try:
            spec_path, supervisor_spec_path = attempt_spec_paths(
                self._work_dir,
                attempt_id,
            )
            spec_path.write_bytes(canonical_json_bytes(spec))
            publication = self._training_result_publication_request()
            if request.execution.executor == RAY_EXECUTOR:
                self._launch_ray_executor(
                    spec_path=spec_path,
                    attempt_id=attempt_id,
                    publication=publication,
                )
                return
            control_path = self._work_dir / "control.sqlite3"
            store = RunControlStore.create(
                control_path,
                run_id=self._run_id,
                experiment_id=experiment.experiment_id,
                spec_ref=experiment.experiment_ref,
                spec_digest=experiment.experiment_digest,
                attempt_id=attempt_id,
            )
            launch_snapshot = store.snapshot()
            supervisor_spec = TrainingSupervisorSpec(
                control_database_path=str(control_path),
                worker_spec_path=str(spec_path),
                attempt_id=attempt_id,
                launch_nonce=f"launch:{uuid4().hex}",
                lease_nonce=f"lease:{uuid4().hex}",
                max_wall_seconds=experiment.max_wall_seconds,
                publication=publication,
                launch_mode=request.execution.local_lifecycle,
            )
            supervisor_spec_path = write_supervisor_spec(
                supervisor_spec_path,
                supervisor_spec,
            )
            supervisor_spec = read_supervisor_spec(supervisor_spec_path)
            self._run_control = store
            self._supervisor_spec = supervisor_spec
            self._last_run_event_sequence = 0
            self._live_metrics.clear()
            self._reconciliation_status = ""
            self._durable_observation_failed = False
            self._last_durable_phase = "queued"
            if request.execution.local_lifecycle == LOCAL_ATTACHED:
                self._start_attached_supervisor(
                    supervisor_spec_path,
                    activation_token=supervisor_spec.launch_nonce,
                )
            else:
                self._start_detached_supervisor(supervisor_spec_path)
        except Exception as error:
            if store is not None and launch_snapshot is not None:
                try:
                    store.fail_before_activation(
                        expected_snapshot=launch_snapshot,
                        failure_code="training.worker_failed",
                        reconciler_lease_nonce=f"lease:reconcile:{uuid4().hex}",
                        owner_id="reconciler:desktop",
                    )
                except RunControlConflictError:
                    logger.info("Initial launch observation changed before failure publication")
            self._report_failure(str(error))
            return
        self.phase_changed.emit(
            "starting",
            (
                QCoreApplication.translate("LearningMessages", "Обучение связано с окном Screph…")
                if request.execution.local_lifecycle == LOCAL_ATTACHED
                else QCoreApplication.translate(
                    "LearningMessages",
                    "Обучение запущено отдельно от окна Screph…",
                )
            ),
        )
        self._run_poll_timer.start()
        self.refresh_run_history()

    def _training_result_publication_request(
        self,
    ) -> TrainingResultPublicationRequest:
        request = self._request
        frozen = self._frozen
        experiment = self._experiment
        work_dir = self._work_dir
        if request is None or frozen is None or experiment is None or work_dir is None:
            raise RuntimeError("Training result context is incomplete")
        world_size = (
            request.execution.ray_num_workers
            if request.execution.executor == RAY_EXECUTOR
            else 1
        )
        return TrainingResultPublicationRequest(
            artifact_root=request.artifact_root,
            work_dir=str(work_dir),
            run_token=self._run_token,
            run_id=self._run_id,
            task_ref=request.task_ref,
            draft_id=request.draft_id,
            draft_revision=request.expected_revision,
            experiment_spec_ref=experiment.experiment_ref,
            experiment_spec_digest=experiment.experiment_digest,
            base_model_ref=experiment.base_model_ref,
            base_model_digest=experiment.base_model_digest,
            architecture=request.architecture,
            backend_ref=experiment.backend_ref,
            pretrained=request.pretrained,
            epochs=request.epochs,
            batch_size=request.batch_size,
            learning_rate=request.learning_rate,
            image_size=request.image_size,
            validation_fraction=request.validation_fraction,
            test_fraction=request.test_fraction,
            seed=request.seed,
            augmentation=request.augmentation,
            requested_device=(
                experiment.resolved_device
                if request.execution.executor == RAY_EXECUTOR
                else request.device
            ),
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            parent_dataset_version_ref=frozen.parent_version_ref,
            dataset_version_diff_ref=frozen.version_diff_ref,
            dataset_version_diff_digest=frozen.version_diff_digest,
            version_diff_summary=frozen.version_diff_summary,
            class_ids=frozen.class_ids,
            class_names=frozen.class_names,
            execution=TrainingExecutionEvidence(
                executor=request.execution.executor,
                world_size=world_size,
                batch_size_semantics="per_worker",
                per_worker_batch_size=request.batch_size,
                effective_global_batch_size=request.batch_size * world_size,
            ),
        )

    def _start_detached_supervisor(self, spec_path: Path) -> None:
        if not self._python_command:
            raise RuntimeError("ML runtime command is unavailable")
        environment = os.environ.copy()
        environment["PYTHONUNBUFFERED"] = "1"
        repository_root = Path(__file__).resolve().parents[1]
        if is_packaged_runtime():
            environment.pop("PYTHONPATH", None)
        else:
            environment["PYTHONPATH"] = str(repository_root)
        creationflags = 0
        start_new_session = False
        if os.name == "nt":
            creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) | int(
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            start_new_session = True
        work_dir = Path(spec_path).resolve(strict=True).parent
        with (work_dir / "supervisor.log").open("ab") as log_stream:
            subprocess.Popen(
                [
                    *self._python_command,
                    "-m",
                    "training_experiments.run_control.supervisor",
                    "--spec",
                    str(spec_path),
                ],
                cwd=str(repository_root),
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                shell=False,
                close_fds=True,
                creationflags=creationflags,
                start_new_session=start_new_session,
            )

    def _worker_environment(self) -> tuple[tuple[str, str], ...]:
        environment = os.environ.copy()
        environment["PYTHONUNBUFFERED"] = "1"
        if is_packaged_runtime():
            environment.pop("PYTHONPATH", None)
        else:
            environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        return tuple(sorted(environment.items()))

    def _start_attached_supervisor(self, spec_path: Path, *, activation_token: str) -> None:
        if not self._python_command or self._run_control is None or self._supervisor_spec is None:
            raise RuntimeError("Attached training context is incomplete")
        if self._supervisor_lane is not None:
            raise RuntimeError("An attached training supervisor is still owned")
        self._process_generation += 1
        request = TrainingProcessRequest(
            self._process_generation, "attached-supervisor",
            (*self._python_command, "-m", "training_experiments.run_control.supervisor",
             "--spec", str(spec_path), "--owner-activation-token", activation_token),
            str(Path(__file__).resolve().parents[1]), self._worker_environment(),
            log_directory=str(spec_path.parent), activation_token=activation_token,
            timeout_seconds=self._supervisor_spec.max_wall_seconds + 30.0,
        )
        guard = AttachedSupervisorGuard(self._run_control, self._supervisor_spec)
        lane = TrainingProcessLane(self)
        lane.finished.connect(self._on_supervisor_result)
        lane.cleanup_blocked.connect(self._on_lane_cleanup_blocked)
        self._supervisor_lane, self._supervisor_request = lane, request
        lane.start(request, inner_guard=guard, cancel_inner=guard.cancel)

    def _on_supervisor_result(self, result: TrainingProcessResult) -> None:
        if self._shutdown_requested or result.request != self._supervisor_request:
            return
        self._release_attached_supervisor()
        if self._pending_terminal is not None:
            self._deliver_pending_terminal()
        elif result.error_code is not None:
            self._report_failure(result.message or result.error_code)
        elif self._pending_run_terminal is not None:
            event, self._pending_run_terminal = self._pending_run_terminal, None
            self._handle_run_control_event(event)
        elif self._pending_interrupted is not None:
            context, self._pending_interrupted = self._pending_interrupted, None
            self._attach_interrupted_run(*context)
        else:
            self._poll_durable_run()

    def _release_attached_supervisor(self) -> None:
        lane = self._supervisor_lane
        if lane is not None:
            if lane.cleanup_complete is not True:
                raise RuntimeError("Attached supervisor cleanup is incomplete")
            lane.close()
        self._supervisor_lane = self._supervisor_request = None

    def _launch_ray_executor(
        self,
        *,
        spec_path: Path,
        attempt_id: str,
        publication: TrainingResultPublicationRequest,
    ) -> None:
        request = self._request
        work_dir = self._work_dir
        if request is None or work_dir is None:
            raise RuntimeError("Ray training context is incomplete")
        execution = request.execution
        if execution.executor != RAY_EXECUTOR:
            raise RuntimeError("Ray executor was not selected")
        preflight = self._ray_preflight_result
        if preflight is None or not self._ray_preflight_is_fresh(execution):
            raise RuntimeError("Exact Ray cluster preflight is missing for this run")
        exchange_root = (
            Path(execution.local_exchange_root).expanduser().resolve(strict=False)
        )
        exchange_root.mkdir(parents=True, exist_ok=True)
        if not exchange_root.is_dir():
            raise NotADirectoryError(str(exchange_root))
        jobs_root = exchange_root / "jobs"
        results_root = exchange_root / "results"
        executions_root = exchange_root / "executions"
        for directory in (jobs_root, results_root, executions_root):
            directory.mkdir(exist_ok=True)
        portable_token = attempt_id.split(":", 1)[-1]
        name = f"{self._run_token}-{portable_token}"
        local_bundle_path = jobs_root / name
        local_result_path = results_root / name
        local_execution_root = executions_root / name
        bundle = export_training_job_bundle(
            worker_spec_path=spec_path,
            publication=publication,
            destination=local_bundle_path,
        )
        submission_id = ray_submission_id(bundle.bundle_id)
        runner_request = RayClassificationRunnerRequest(
            bundle_id=bundle.bundle_id,
            bundle_path=ray_cluster_path(execution, local_bundle_path),
            result_path=ray_cluster_path(execution, local_result_path),
            execution_root=ray_cluster_path(execution, local_execution_root),
            storage_path=execution.ray_storage_path,
            submission_id=submission_id,
            num_workers=execution.ray_num_workers,
            use_gpu=execution.ray_use_gpu,
        )
        runner_token = encode_ray_runner_request(runner_request)
        record = new_external_run_record(
            run_id=self._run_id,
            run_token=self._run_token,
            attempt_id=attempt_id,
            bundle_id=bundle.bundle_id,
            task_ref=request.task_ref,
            architecture=request.architecture,
            epochs=request.epochs,
            artifact_root=request.artifact_root,
            local_bundle_path=str(local_bundle_path),
            local_result_path=str(local_result_path),
            submission_id=submission_id,
            execution=execution,
        )
        record_path = work_dir / "external-run.json"
        write_external_run_record(record_path, record)
        self._external_record = record
        self._external_record_path = record_path.resolve(strict=True)
        self._run_poll_timer.setInterval(1500)
        self.phase_changed.emit(
            "submitting",
            QCoreApplication.translate(
                "LearningMessages",
                "Передаём неизменяемый classification job в Ray-кластер…",
            ),
        )
        self._start_ray_io(
            "learning.ray.submit",
            lambda: RayJobsClient(
                execution.ray_dashboard_url,
                timeout_seconds=10.0,
                auth_token_path=execution.ray_auth_token_path,
            ).submit_job(
                submission_id=submission_id,
                entrypoint=(
                    "python -m training_experiments.ray_classification_runner "
                    f"--request {runner_token}"
                ),
                metadata={
                    "screph_bundle_id": bundle.bundle_id,
                    "screph_run_id": self._run_id,
                    "screph_attempt_id": attempt_id,
                },
                runtime_env={
                    "env_vars": {"RAY_TRAIN_V2_ENABLED": "1"},
                },
            ),
        )
        self.refresh_run_history()

    def _start_ray_io(self, operation: str, function: Callable[[], object]) -> None:
        if self._external_io.is_running:
            return
        self._external_io.start(
            operation,
            lambda _job_request, token: _run_checked_external_call(
                function,
                token.checkpoint,
            ),
            timeout_seconds=20.0,
        )

    def _on_external_io_finished(self, result: JobResult) -> None:
        record = self._external_record
        if record is None:
            return
        operation = result.request.operation
        if result.status is not JobStatus.SUCCEEDED:
            message = (
                result.error.message
                if result.error is not None
                else "Ray Jobs API request failed"
            )
            self.phase_changed.emit(
                "unreachable",
                QCoreApplication.translate(
                    "LearningMessages",
                    "Ray-кластер временно недоступен: {message}",
                ).format(message=message),
            )
            self._run_poll_timer.start()
            return
        if operation == "learning.ray.submit":
            self._set_external_record(
                record.with_status(state="active", ray_status="PENDING")
            )
            if self._cancel_requested:
                self._request_external_cancel()
            else:
                self.phase_changed.emit(
                    "queued",
                    QCoreApplication.translate(
                        "LearningMessages",
                        "Ray принял job; ожидаем выделения ресурсов кластера…",
                    ),
                )
                self._run_poll_timer.start()
            return
        if operation == "learning.ray.poll":
            info = result.value
            if not isinstance(info, RayJobInfo):
                self._finish_external_failure(QCoreApplication.translate(
                    "LearningMessages",
                    "Ray вернул некорректный статус job",
                ))
                return
            self._handle_ray_job_info(info)
            return
        if operation == "learning.ray.stop":
            self.phase_changed.emit(
                "cancelling",
                QCoreApplication.translate(
                    "LearningMessages",
                    "Ray принял запрос остановки; ждём terminal status кластера…",
                ),
            )
            self._run_poll_timer.start()

    def _poll_external_run(self) -> None:
        record = self._external_record
        if record is None or record.is_terminal or self._external_io.is_running:
            return
        if not record.ray_status:
            bundle = read_training_job_bundle(record.local_bundle_path)
            runner_request = self._ray_runner_request_for_record(
                record, bundle.bundle_id
            )
            token = encode_ray_runner_request(runner_request)
            self._start_ray_io(
                "learning.ray.submit",
                lambda: RayJobsClient(
                    record.execution.ray_dashboard_url,
                    timeout_seconds=10.0,
                    auth_token_path=record.execution.ray_auth_token_path,
                ).submit_job(
                    submission_id=record.submission_id,
                    entrypoint=(
                        "python -m training_experiments.ray_classification_runner "
                        f"--request {token}"
                    ),
                    metadata={
                        "screph_bundle_id": record.bundle_id,
                        "screph_run_id": record.run_id,
                        "screph_attempt_id": record.attempt_id,
                    },
                    runtime_env={"env_vars": {"RAY_TRAIN_V2_ENABLED": "1"}},
                ),
            )
            return
        self._start_ray_io(
            "learning.ray.poll",
            lambda: RayJobsClient(
                record.execution.ray_dashboard_url,
                timeout_seconds=10.0,
                auth_token_path=record.execution.ray_auth_token_path,
            ).get_job_info(record.submission_id),
        )

    def _ray_runner_request_for_record(
        self,
        record: ExternalTrainingRunRecord,
        bundle_id: str,
    ) -> RayClassificationRunnerRequest:
        exchange_root = Path(record.execution.local_exchange_root).resolve(strict=True)
        bundle_path = Path(record.local_bundle_path).resolve(strict=True)
        result_path = Path(record.local_result_path).resolve(strict=False)
        execution_path = exchange_root / "executions" / bundle_path.name

        return RayClassificationRunnerRequest(
            bundle_id=bundle_id,
            bundle_path=ray_cluster_path(record.execution, bundle_path),
            result_path=ray_cluster_path(record.execution, result_path),
            execution_root=ray_cluster_path(record.execution, execution_path),
            storage_path=record.execution.ray_storage_path,
            submission_id=record.submission_id,
            num_workers=record.execution.ray_num_workers,
            use_gpu=record.execution.ray_use_gpu,
        )

    def _handle_ray_job_info(self, info: RayJobInfo) -> None:
        record = self._external_record
        if record is None:
            return
        metadata = dict(info.metadata)
        if (
            info.submission_id != record.submission_id
            or metadata.get("screph_bundle_id") != record.bundle_id
            or metadata.get("screph_run_id") != record.run_id
            or metadata.get("screph_attempt_id") != record.attempt_id
        ):
            self._finish_external_failure("Ray job identity differs from Screph record")
            return
        if info.status in {"PENDING", "RUNNING"}:
            state = "cancelling" if self._cancel_requested else "active"
            self._set_external_record(
                record.with_status(
                    state=state,
                    ray_status=info.status,
                    message=info.message,
                )
            )
            self.phase_changed.emit(
                "cancelling" if self._cancel_requested else info.status.lower(),
                (
                    QCoreApplication.translate(
                        "LearningMessages",
                        "Останавливаем distributed job на Ray-кластере…",
                    )
                    if self._cancel_requested
                    else (
                        QCoreApplication.translate(
                            "LearningMessages",
                            "Classification обучается на Ray-кластере…",
                        )
                        if info.status == "RUNNING"
                        else QCoreApplication.translate(
                            "LearningMessages",
                            "Ray ожидает ресурсы для distributed classification…",
                        )
                    )
                ),
            )
            if self._cancel_requested:
                self._request_external_cancel()
            return
        if info.status == "SUCCEEDED":
            self._finish_external_completed()
            return
        if info.status == "STOPPED":
            self._set_external_record(
                record.with_status(
                    state="cancelled", ray_status=info.status, message=info.message
                )
            )
            self._report_cancelled()
            return
        diagnostic = info.message or "Ray distributed training failed"
        result_path = Path(record.local_result_path)
        if (result_path / TRAINING_RESULT_MANIFEST_NAME).is_file():
            try:
                portable = read_training_result_manifest(
                    result_path,
                    expected_job=read_training_job_bundle(record.local_bundle_path),
                )
                diagnostic = portable.diagnostic or diagnostic
            except Exception:
                logger.exception("Ray failure manifest could not be read")
        self._finish_external_failure(diagnostic, ray_status=info.status)

    def _finish_external_completed(self) -> None:
        record = self._external_record
        if record is None:
            return
        try:
            job = read_training_job_bundle(record.local_bundle_path)
            portable = read_training_result_manifest(
                record.local_result_path,
                expected_job=job,
            )
            if portable.status != "completed":
                raise RuntimeError(portable.diagnostic or "Ray result is not completed")
            result = import_training_result(
                record.local_result_path,
                expected_job=job,
                artifact_root=record.artifact_root,
            )
        except Exception as error:
            self._finish_external_failure(str(error), ray_status="SUCCEEDED")
            return
        self._set_external_record(
            record.with_status(state="completed", ray_status="SUCCEEDED")
        )
        self._terminal_reported = True
        self.completed.emit(result)
        self._reset_after_terminal()

    def _finish_external_failure(
        self,
        message: str,
        *,
        ray_status: str = "FAILED",
    ) -> None:
        record = self._external_record
        if record is not None:
            self._set_external_record(
                record.with_status(
                    state="failed",
                    ray_status=ray_status,
                    message=str(message),
                )
            )
        self._report_failure(str(message))

    def _request_external_cancel(self) -> None:
        record = self._external_record
        if record is None or record.is_terminal:
            return
        self._set_external_record(record.with_status(state="cancelling"))
        self.phase_changed.emit(
            "cancelling",
            QCoreApplication.translate(
                "LearningMessages",
                "Передаём Ray запрос остановки distributed job…",
            ),
        )
        if self._external_io.is_running:
            return
        self._start_ray_io(
            "learning.ray.stop",
            lambda: RayJobsClient(
                record.execution.ray_dashboard_url,
                timeout_seconds=10.0,
                auth_token_path=record.execution.ray_auth_token_path,
            ).stop_job(record.submission_id),
        )

    def _set_external_record(self, record: ExternalTrainingRunRecord) -> None:
        path = self._external_record_path
        if path is None:
            raise RuntimeError("External run record path is unavailable")
        write_external_run_record(path, record)
        self._external_record = record
        self.refresh_run_history()

    def _request_durable_cancel(self) -> None:
        # Attached owns its durable stop sequence on the retained worker.
        # Detached only receives the domain command; it remains independent.
        if self._supervisor_lane is not None:
            self._supervisor_lane.request_stop()
        self.phase_changed.emit("cancelling", self.tr("Передаём запрос отмены процессу обучения…"))
        self._poll_durable_run()

    def _recover_terminal_run(
        self,
        store: RunControlStore,
        spec: TrainingSupervisorSpec,
    ) -> None:
        terminal_event = next(
            (
                event
                for event in reversed(store.events_since())
                if event.get("event_type")
                in {"run_completed", "run_failed", "run_cancelled"}
            ),
            None,
        )
        if terminal_event is None:
            return
        payload = terminal_event.get("payload")
        if not isinstance(payload, dict):
            raise RuntimeError("Terminal run-control event payload is invalid")
        event_type = terminal_event["event_type"]
        if event_type == "run_completed":
            result = load_training_run_result(
                artifact_root=spec.publication.artifact_root,
                output_manifest_ref=str(payload.get("output_manifest_ref") or ""),
                output_manifest_digest=str(payload.get("output_manifest_digest") or ""),
            )
            self.completed.emit(result)
            return
        if event_type == "run_failed":
            self._supervisor_spec = spec
            try:
                self.failed.emit(self._durable_failure_message(payload))
            finally:
                self._supervisor_spec = None
            return
        self.cancelled.emit()

    def _attach_interrupted_run(
        self,
        store: RunControlStore,
        spec: TrainingSupervisorSpec,
        checkpoint: ResumeCheckpointEvidence | None = None,
    ) -> None:
        if self._supervisor_lane is not None and self._supervisor_lane.cleanup_complete is not True:
            self._pending_interrupted = (store, spec, checkpoint)
            self._supervisor_lane.request_stop()
            return
        snapshot = store.snapshot()
        if snapshot.run_state is not RunState.INTERRUPTED:
            raise RuntimeError("Run is not interrupted")
        if checkpoint is None:
            checkpoint = interrupted_checkpoint_evidence(store, spec)
        reason = "process_missing"
        for event in reversed(store.events_since()):
            if event.get("event_type") != "run_interrupted":
                continue
            payload = event.get("payload")
            if isinstance(payload, dict):
                reason = str(payload.get("reason") or reason)
            break
        was_running = self._run_control is not None or self._request is not None
        self._run_poll_timer.stop()
        self._request = None
        self._frozen = None
        self._experiment = None
        self._python_command = ()
        self._work_dir = None
        self._run_control = None
        self._supervisor_spec = None
        self._resume_context = None
        self._last_run_event_sequence = 0
        self._live_metrics.clear()
        self._reconciliation_status = ""
        self._durable_observation_failed = False
        self._last_durable_phase = "queued"
        self._cancel_requested = False
        self._resume_context = (store, spec, checkpoint)
        if was_running:
            self.running_changed.emit(False)
        info = InterruptedTrainingRun(
            run_id=snapshot.run_id,
            task_ref=spec.publication.task_ref,
            reason=reason,
            completed_epoch=(checkpoint.completed_epoch if checkpoint else 0),
            total_epochs=spec.publication.epochs,
            can_resume=checkpoint is not None,
        )
        if checkpoint is not None:
            self.progress_changed.emit(
                checkpoint.completed_epoch / checkpoint.total_epochs,
                {
                    "epoch": checkpoint.completed_epoch,
                    "epochs": checkpoint.total_epochs,
                },
            )
            message = (
                QCoreApplication.translate(
                    "LearningMessages",
                    "Обучение прервалось после эпохи {completed_epoch}. Сохранённое "
                    "состояние можно продолжить.",
                ).format(completed_epoch=checkpoint.completed_epoch)
            )
        else:
            message = (
                QCoreApplication.translate(
                    "LearningMessages",
                    "Процесс обучения завершился без сохранённой границы эпохи. Этот "
                    "запуск продолжить нельзя.",
                )
            )
        self.phase_changed.emit("interrupted", message)
        self.resume_available.emit(info)
        self.refresh_run_history()

    def _poll_durable_run(self) -> None:
        if self._shutdown_requested:
            return
        if self._external_record is not None:
            self._poll_external_run()
            return
        store = self._run_control
        if store is None:
            self._run_poll_timer.stop()
            return
        if self._run_io.is_running:
            return
        spec = self._supervisor_spec
        if spec is None:
            self._report_failure("Active run has no supervisor spec")
            return
        context = (str(store.path), spec.attempt_id, spec.launch_nonce)
        sequence, cancel = self._last_run_event_sequence, self._cancel_requested
        self._run_io_context = context

        def observe(_request, token):
            token.checkpoint()
            reconciliation = reconcile_expired_supervisor(store, spec)
            token.checkpoint()
            snapshot = reconciliation.snapshot
            if snapshot.attempt_id != spec.attempt_id:
                raise RuntimeError("Active training attempt changed")
            if cancel and snapshot.run_state is RunState.RUNNING:
                try:
                    store.request_cancel()
                except RunControlConflictError:
                    if not store.snapshot().is_terminal:
                        raise
            token.checkpoint()
            return reconciliation, store.events_page(after_sequence=sequence, limit=64)

        self._run_io.start("learning.run.observe", observe, context_revision=repr(context))

    def _on_durable_poll_finished(self, result: JobResult) -> None:
        store, spec = self._run_control, self._supervisor_spec
        if (self._shutdown_requested or store is None or spec is None
                or result.request.context_revision != repr((str(store.path), spec.attempt_id, spec.launch_nonce))):
            return
        if result.status is not JobStatus.SUCCEEDED:
            if result.status is not JobStatus.CANCELLED:
                self._report_durable_observation_error()
            return

        def current_context():
            return (not self._shutdown_requested and self._run_control is store
                    and self._supervisor_spec is spec)

        try:
            reconciliation, events = result.value
            from .context_feedback.cache import current_run_data
            self.displayed_run_changed.emit(current_run_data(reconciliation.snapshot, spec.publication.task_ref))
            if not current_context():
                return
            if self._durable_observation_failed:
                self._durable_observation_failed = False
                snapshot = reconciliation.snapshot
                phase = {
                    RunState.CREATED: "queued", RunState.PREFLIGHT: "queued",
                    RunState.QUEUED: "queued", RunState.RUNNING: "training",
                    RunState.EVALUATING: "evaluating", RunState.EXPORTING: "exporting",
                }.get(snapshot.run_state, self._last_durable_phase)
                if snapshot.attempt_state is AttemptState.CANCELLING:
                    phase = "cancelling"
                if self._last_durable_phase == "cleanup_pending" and snapshot.execution.cleanup is None:
                    phase = "cleanup_pending"
                if reconciliation.status == "supervisor_unreachable":
                    self.phase_changed.emit(
                        "unreachable",
                        self.tr("Процесс обучения не отвечает; ждём безопасного подтверждения его остановки…"),
                    )
                else:
                    self._project_durable_phase(phase)
                if not current_context():
                    return
            if reconciliation.status != self._reconciliation_status:
                self._reconciliation_status = reconciliation.status
                if reconciliation.status == "supervisor_unreachable":
                    self.phase_changed.emit(
                        "unreachable",
                        self.tr("Процесс обучения не отвечает; ждём безопасного подтверждения его остановки…"),
                    )
                    if not current_context():
                        return
            if reconciliation.status == "interrupted":
                self._attach_interrupted_run(store, spec, reconciliation.checkpoint)
                return
            for event in events:
                if not current_context():
                    return
                if event.get("attempt_id") != spec.attempt_id:
                    self._last_run_event_sequence = int(event["sequence"])
                    continue
                self._handle_run_control_event(event)
                if not current_context():
                    return
                self._last_run_event_sequence = int(event["sequence"])
        except Exception as error:
            logger.exception("Durable Learning run polling failed")
            if current_context():
                self._report_durable_observation_error()

    def _report_durable_observation_error(self) -> None:
        self._durable_observation_failed = True
        self.phase_changed.emit(
            "unreachable",
            self.tr("Не удалось обновить состояние обучения. Наблюдение будет повторено; "
                    "исходный процесс остаётся под управлением своего владельца."),
        )

    def _project_durable_phase(self, phase: str) -> None:
        self._last_durable_phase = phase
        training_message = (
            self.tr("Модель обучается под управлением открытого окна Screph…")
            if self._supervisor_spec is not None
            and self._supervisor_spec.launch_mode == LOCAL_ATTACHED
            else self.tr("Модель обучается независимо от окна Screph…")
        )
        messages = {
            "starting": self.tr("Изолированный процесс обучения запущен…"),
            "queued": self.tr("Обучение поставлено в очередь…"),
            "training": training_message,
            "evaluating": self.tr("Проверяем результат обучения…"),
            "exporting": self.tr("Сохраняем кандидат модели…"),
            "cancelling": self.tr("Останавливаем обучение…"),
            "cleanup_pending": self.tr(
                "Ждём подтверждения остановки процесса обучения и освобождения его ресурсов…"),
        }
        self.phase_changed.emit(phase, messages.get(phase, self.tr("Выполняется обучение модели…")))

    def _handle_run_control_event(self, event: dict[str, object]) -> None:
        event_type = str(event.get("event_type") or "")
        if (event_type in {"run_completed", "run_failed", "run_cancelled"}
                and self._supervisor_lane is not None
                and self._supervisor_lane.cleanup_complete is not True):
            self._pending_run_terminal = event
            self._supervisor_lane.request_stop()
            return
        payload = event.get("payload")
        if not isinstance(payload, dict):
            raise RuntimeError("Run-control event payload is invalid")
        if event_type == "attempt_started":
            self._project_durable_phase("starting")
            return
        if event_type == "phase_changed":
            self._project_durable_phase(str(payload.get("current_phase") or "training"))
            return
        if event_type == "execution_cleanup_pending":
            self._project_durable_phase("cleanup_pending")
            return
        if event_type == "metric_reported":
            metric_ref = str(payload.get("metric_ref") or "")
            value = payload.get("value")
            if (
                metric_ref.startswith("metric:")
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                self._live_metrics[metric_name_for_ref(metric_ref)] = float(value)
            return
        if event_type == "progress_reported":
            completed = int(payload.get("completed_units") or 0)
            total = int(payload.get("total_units") or 0)
            fraction = completed / total if total else 0.0
            self.progress_changed.emit(
                fraction,
                {
                    "epoch": completed,
                    "epochs": total,
                    **self._live_metrics,
                },
            )
            return
        if event_type == "checkpoint_published":
            return
        if event_type == "command_acknowledged":
            if payload.get("command_state") == "accepted":
                self._project_durable_phase("cancelling")
            return
        if event_type == "run_completed":
            spec = self._supervisor_spec
            if spec is None:
                raise RuntimeError("Completed run has no attached supervisor spec")
            result = load_training_run_result(
                artifact_root=spec.publication.artifact_root,
                output_manifest_ref=str(payload.get("output_manifest_ref") or ""),
                output_manifest_digest=str(payload.get("output_manifest_digest") or ""),
            )
            self._terminal_reported = True
            self.completed.emit(result)
            self._reset_after_terminal()
            return
        if event_type == "run_failed":
            self._report_failure(self._durable_failure_message(payload))
            return
        if event_type == "run_cancelled":
            self._report_cancelled()
            return
        if event_type == "run_interrupted":
            store = self._run_control
            spec = self._supervisor_spec
            if store is None or spec is None:
                raise RuntimeError("Interrupted run has no attached control context")
            self._attach_interrupted_run(store, spec)

    def _durable_failure_message(self, payload: dict[str, object]) -> str:
        failure_code = str(payload.get("failure_code") or "training.worker_failed")
        diagnostic_ref = payload.get("diagnostic_ref")
        spec = self._supervisor_spec
        if type(diagnostic_ref) is str and diagnostic_ref and spec is not None:
            try:
                diagnostic = ArtifactStore(
                    Path(spec.publication.artifact_root).resolve(strict=True)
                ).load_json(diagnostic_ref)
                if (
                    isinstance(diagnostic, dict)
                    and type(diagnostic.get("message")) is str
                ):
                    return str(diagnostic["message"])
            except Exception:
                logger.exception("Training diagnostic artifact could not be read")
        return QCoreApplication.translate(
            "LearningMessages",
            "Обучение завершилось с ошибкой ({failure_code})",
        ).format(failure_code=failure_code)

    def _launch_preprocessing_preview(self) -> None:
        request = self._request
        experiment = self._experiment
        if request is None or experiment is None or self._work_dir is None:
            raise RuntimeError("Training input preview context is incomplete")
        adapter = _training_adapter(request.task_ref, request.architecture)
        spec = {
            "format": adapter.preview_spec_format,
            "artifact_root": request.artifact_root,
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "architecture": request.architecture,
            "output_dir": str(self._work_dir),
            "preview_seed": self._preview_seed,
            "max_samples": DEFAULT_PREPROCESSING_PREVIEW_SAMPLES,
        }
        spec_path = self._work_dir / "preprocessing-preview-spec.json"
        spec_path.write_bytes(canonical_json_bytes(spec))
        self._start_worker_process(
            spec_path,
            stage="preprocessing-preview",
            phase=QCoreApplication.translate(
                "LearningMessages",
                "Строим примеры из фактического pipeline обучения…",
            ),
        )

    def _start_worker_process(self, spec_path: Path, *, stage: str, phase: str,
                              announce_phase: bool = True) -> None:
        if self._process_lane is not None:
            raise RuntimeError("A Learning worker is still owned")
        task_ref = self._worker_task_ref or (self._request.task_ref if self._request else "")
        architecture = self._probe_architecture or (self._request.architecture if self._request else "")
        adapter = _training_adapter(task_ref, architecture)
        self._process_generation += 1
        request = TrainingProcessRequest(
            self._process_generation, stage,
            (*self._python_command, "-m", adapter.worker_module, "--spec", str(spec_path)),
            str(Path(__file__).resolve().parents[1]), self._worker_environment(),
            log_directory=str(self._work_dir) if self._work_dir is not None else "",
            timeout_seconds=180.0 if stage == "runtime-probe" else 3600.0,
        )
        lane = TrainingProcessLane(self)
        lane.event.connect(self._on_worker_event)
        lane.finished.connect(self._on_process_result)
        lane.cleanup_blocked.connect(self._on_lane_cleanup_blocked)
        self._process_lane, self._active_process_request = lane, request
        self._stderr_buffer.clear()
        self._worker_error = ""
        self._completed_event = None
        self._process_stage = stage
        options = {}
        if stage == "runtime-probe" and self._probe_temp_dir is not None:
            temporary = self._probe_temp_dir
            temporary.setAutoRemove(False)
            options["lease_cleanup"] = temporary.remove
        if announce_phase:
            self.phase_changed.emit("starting", phase)
        try:
            lane.start(request, **options)
        except BaseException:
            if lane.cleanup_complete is True:
                self._release_process()
            raise
        finally:
            self._probe_lease_transferred = bool(
                stage == "runtime-probe" and lane.cleanup_complete is not True
            )

    def _on_worker_event(self, request: TrainingProcessRequest, event: dict) -> None:
        if (self._shutdown_requested or request != self._active_process_request
                or self._cancel_requested or self._probe_cancel_requested):
            return
        if event.get("event") == "phase":
            self.phase_changed.emit(str(event.get("phase") or "training"),
                                    str(event.get("message") or QCoreApplication.translate(
                                        "LearningMessages",
                                        "Обучение модели…",
                                    )))
        elif event.get("event") == "epoch":
            progress = event.get("progress", 0.0)
            if type(progress) not in {int, float} or not math.isfinite(progress):
                self._worker_error = "ML worker returned invalid progress"
                self._process_lane.request_stop()
                return
            self.progress_changed.emit(float(progress), event)

    def _on_lane_cleanup_blocked(self, request: TrainingProcessRequest, code: str) -> None:
        if self._shutdown_requested:
            return
        if request not in (self._active_process_request, self._supervisor_request):
            return
        if request.stage == "runtime-probe" and not self._probe_cleanup_blocked:
            self._probe_cleanup_blocked = True
            self.running_changed.emit(True)
        self.phase_changed.emit(
            "cleanup_pending",
            self.tr("Остановка ML-процесса не подтверждена. Нажмите «Остановить», "
                    "чтобы повторить освобождение исходного владельца. Код: {code}").format(code=code),
        )

    def _validated_environment_probe(
        self,
        completed_event: dict[str, object],
    ) -> TrainingEnvironmentProbeResult:
        payload = completed_event.get("result")
        if (
            completed_event.get("kind") != "runtime_probe"
            or not isinstance(payload, dict)
            or payload.get("format") != RUNTIME_PROBE_RESULT_FORMAT
            or payload.get("task_ref") != self._probe_task_ref
            or payload.get("architecture") != self._probe_architecture
        ):
            raise RuntimeError("ML worker returned a mismatched runtime probe")
        cuda_available = payload.get("cuda_available")
        weights = payload.get("pretrained_weights")
        if type(cuda_available) is not bool or not isinstance(weights, dict):
            raise RuntimeError("ML worker returned an incomplete runtime probe")
        weights_status = str(weights.get("status") or "")
        weights_filename = str(weights.get("filename") or "")
        weights_digest_value = weights.get("content_sha256")
        weights_digest = (
            str(weights_digest_value) if weights_digest_value is not None else None
        )
        if (
            weights_status not in {"valid", "missing", "broken"}
            or not weights_filename
            or (weights_status == "valid" and weights_digest is None)
            or (weights_status == "missing" and weights_digest is not None)
        ):
            raise RuntimeError("ML worker returned an invalid weights probe")
        model_definition = training_model_definition(
            self._probe_task_ref,
            self._probe_architecture,
        )
        backend_ref = str(payload.get("backend_ref") or "")
        backend_version = str(payload.get("backend_version") or "")
        if backend_ref != model_definition.backend_ref or not backend_version:
            raise RuntimeError("ML worker returned a mismatched training backend")
        return TrainingEnvironmentProbeResult(
            request_id=self._probe_request_id,
            task_ref=self._probe_task_ref,
            architecture=self._probe_architecture,
            python_version=str(payload.get("python_version") or ""),
            torch_version=str(payload.get("torch_version") or ""),
            torchvision_version=str(payload.get("torchvision_version") or ""),
            backend_ref=backend_ref,
            backend_version=backend_version,
            cuda_available=cuda_available,
            cuda_device_name=(
                str(payload["cuda_device_name"])
                if payload.get("cuda_device_name") is not None
                else None
            ),
            pretrained_weights_status=weights_status,
            pretrained_weights_filename=weights_filename,
            pretrained_weights_digest=weights_digest,
        )

    def _reset_environment_probe(self) -> None:
        was_blocked = self._probe_cleanup_blocked
        temporary = self._probe_temp_dir
        self._probe_temp_dir = None
        if temporary is not None and not self._probe_lease_transferred:
            temporary.remove()
        self._probe_lease_transferred = False
        self._probe_cancel_requested = False
        self._probe_cleanup_blocked = False
        self._probe_task_ref = ""
        self._probe_request_id = ""
        self._probe_architecture = ""
        self._worker_task_ref = ""
        self._process_stage = ""
        self._python_command = ()
        self._stderr_buffer.clear()
        self._worker_error = ""
        self._completed_event = None
        if was_blocked:
            self.running_changed.emit(False)

    def _finish_environment_probe_failure(self, message: str) -> None:
        if self._process_stage != "runtime-probe":
            return
        task_ref = self._probe_task_ref
        architecture = self._probe_architecture
        request_id = self._probe_request_id
        self._release_process()
        self._reset_environment_probe()
        self.environment_probe_failed.emit(request_id, task_ref, architecture, str(message))

    def _on_process_result(self, result: TrainingProcessResult) -> None:
        if self._shutdown_requested or result.request != self._active_process_request:
            return
        self._stderr_buffer = bytearray(result.stderr_text.encode("utf-8"))
        self._completed_event = result.completed_event
        if result.error_code is not None:
            self._worker_error = result.message or result.error_code
        stage = self._process_stage
        self._release_process()
        if self._pending_terminal is not None:
            self._deliver_pending_terminal()
            return
        if stage == "runtime-probe":
            if self._worker_error or self._probe_cancel_requested or result.cancelled:
                self._finish_environment_probe_failure(
                    self._worker_error or self.tr("Проверка ML-окружения отменена."))
                return
            if result.exit_code != 0 or result.completed_event is None:
                self._finish_environment_probe_failure(
                    result.stderr_text[-4000:] or f"ML runtime probe exited with code {result.exit_code}")
                return
            try:
                probe = self._validated_environment_probe(result.completed_event)
            except Exception as error:
                self._finish_environment_probe_failure(str(error))
                return
            self._reset_environment_probe()
            self.environment_probe_ready.emit(probe)
            return
        if self._worker_error:
            self._report_failure(self._worker_error)
            return
        if self._cancel_requested or result.cancelled:
            self._report_cancelled()
            return
        if result.exit_code != 0 or result.completed_event is None:
            self._report_failure(result.stderr_text[-4000:] or f"ML worker exited with code {result.exit_code}")
            return
        if stage == "base-preparation":
            try:
                self._publish_experiment_from_base(result.completed_event)
                self._launch_preprocessing_preview()
            except Exception as error:
                logger.exception("Immutable experiment preparation failed")
                self._report_failure(str(error))
            return
        if stage == "preprocessing-preview":
            try:
                preview = self._validated_preprocessing_preview(result.completed_event)
            except Exception as error:
                logger.exception("Training input preview validation failed")
                self._report_failure(str(error))
                return
            self._preprocessing_preview_ready = True
            self.phase_changed.emit("awaiting_preview_confirmation",
                                    QCoreApplication.translate(
                                        "LearningMessages",
                                        "Проверьте вход модели на Canvas и подтвердите "
                                        "запуск обучения.",
                                    ))
            self.preprocessing_preview_ready.emit(preview)
            return
        self._report_failure(f"Unknown GUI-owned ML worker stage: {stage}")

    def _validated_preprocessing_preview(
        self,
        completed_event: dict[str, object],
    ) -> dict[str, object]:
        request = self._request
        experiment = self._experiment
        work_dir = self._work_dir
        if request is None or experiment is None or work_dir is None:
            raise RuntimeError("Training input preview context is incomplete")
        payload = completed_event.get("result")
        if (
            completed_event.get("kind") != "preprocessing_preview"
            or not isinstance(payload, dict)
            or payload.get("format") != PREPROCESSING_PREVIEW_RESULT_FORMAT
            or payload.get("purpose") != "reproducible_training_input_example"
            or payload.get("task_ref") != request.task_ref
            or payload.get("experiment_spec_ref") != experiment.experiment_ref
            or payload.get("experiment_spec_digest") != experiment.experiment_digest
            or int(payload.get("preview_seed", -1)) != self._preview_seed
        ):
            raise RuntimeError("Training worker returned a mismatched input preview")
        items = payload.get("items")
        if (
            not isinstance(items, list)
            or not 1 <= len(items) <= MAX_PREPROCESSING_PREVIEW_SAMPLES
            or not all(isinstance(item, dict) for item in items)
        ):
            raise RuntimeError(
                "Training worker returned an invalid preview sample list"
            )
        for item in items:
            for field in ("source_image_path", "transformed_image_path"):
                path = Path(str(item.get(field) or "")).resolve(strict=True)
                if path.parent != work_dir:
                    raise RuntimeError(
                        "Training worker returned a preview outside its run directory"
                    )
        return payload

    def _report_failure(self, message: str) -> None:
        if self._terminal_reported:
            return
        if self._defer_terminal("failed", str(message)):
            return
        self._terminal_reported = True
        self.failed.emit(str(message or "Training failed"))
        self._reset_after_terminal()

    def _report_cancelled(self) -> None:
        if self._terminal_reported:
            return
        if self._defer_terminal("cancelled", ""):
            return
        self._terminal_reported = True
        self.cancelled.emit()
        self._reset_after_terminal()

    def _defer_terminal(self, kind: str, message: str) -> bool:
        pending = [lane for lane in (self._process_lane, self._supervisor_lane)
                   if lane is not None and lane.cleanup_complete is not True]
        if not pending:
            return False
        if self._pending_terminal is None:
            self._pending_terminal = (kind, message)
        for lane in pending:
            lane.request_stop()
        return True

    def _deliver_pending_terminal(self) -> None:
        if self._pending_terminal is None:
            return
        kind, message = self._pending_terminal
        self._pending_terminal = None
        if kind == "failed":
            self._report_failure(message)
        else:
            self._report_cancelled()

    def _reset_after_terminal(self) -> None:
        self.refresh_run_history()
        self._run_poll_timer.stop()
        self._run_poll_timer.setInterval(250)
        self._release_process()
        self._release_attached_supervisor()
        self._request = None
        self._frozen = None
        self._experiment = None
        self._python_command = ()
        self._work_dir = None
        self._stderr_buffer.clear()
        self._worker_error = ""
        self._completed_event = None
        self._process_stage = ""
        self._worker_task_ref = ""
        self._preprocessing_preview_ready = False
        self._preview_seed = 0
        self._cancel_requested = False
        self._run_control = None
        self._supervisor_spec = None
        self._pending_terminal = self._pending_run_terminal = None
        self._pending_interrupted = None
        self._resume_context = None
        self._last_run_event_sequence = 0
        self._live_metrics.clear()
        self._reconciliation_status = ""
        self._durable_observation_failed = False
        self._last_durable_phase = "queued"
        self._external_record = None
        self._external_record_path = None
        self._ray_preflight_result = None
        self.running_changed.emit(False)

    def _release_process(self) -> None:
        lane = self._process_lane
        if lane is not None:
            if lane.cleanup_complete is not True:
                raise RuntimeError("Learning worker cleanup is incomplete")
            lane.close()
        self._process_lane = self._active_process_request = None

    def _task_token(self) -> str:
        request = self._request
        if request is None:
            raise RuntimeError("Training request is unavailable")
        return _task_adapter(request.task_ref).token


def _run_checked_external_call(
    function: Callable[[], object],
    checkpoint: Callable[[], None],
) -> object:
    checkpoint()
    result = function()
    checkpoint()
    return result


__all__ = [
    "DEFAULT_PREPROCESSING_PREVIEW_SAMPLES",
    "ImageTrainingController",
    "InterruptedTrainingRun",
    "TrainingEnvironmentProbeResult",
    "TrainingRunSummary",
]
