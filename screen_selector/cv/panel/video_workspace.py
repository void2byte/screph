"""Shared Video CV workspace; domain modes only filter its catalog later."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QInputDialog,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.shutdown_thread import ShutdownThread
from shiboken6 import isValid
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled
from screen_selector.capture.application.live_temporal_reader import (
    LiveBackpressureError,
    LiveTemporalFrameReader,
)
from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef

from screen_selector.cv.temporal.contracts import (
    TemporalProjectBinding,
    TemporalRunSpec,
)
from screen_selector.cv.temporal.graph import (
    temporal_graph_from_method_flow,
)
from screen_selector.cv.temporal.runner import TemporalCancellationToken
from screen_selector.cv.temporal.overlay_projection import (
    TemporalOverlayProjectionService,
)
from screen_selector.cv.temporal.candidate_apply import (
    apply_temporal_track_plan,
    prepare_temporal_track_apply,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.widgets import CollapsibleGroup
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    PreparedSequenceCVAuthoring,
)
from screen_selector.cv.sequences.authoring_recipe import (
    build_sequence_authoring_state,
)
from screen_selector.cv.sequences.contracts import (
    SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS,
    SEQUENCE_EXECUTABLE_GAP_POLICIES,
    SEQUENCE_EXECUTABLE_SCOPES,
    SEQUENCE_EXECUTABLE_TARGETS,
    SEQUENCE_UNAVAILABLE_INPUT_PATTERN_ISSUES,
    SequenceAuthoringStateSnapshot,
    SequenceExecutionRequest,
    SequenceInputPattern,
)
from screen_selector.cv.sequences.adapters.execution import (
    SequenceExecutionAdapter,
    SequenceExecutionPreflightError,
    preflight_sequence_execution_request,
)
from screen_selector.cv.temporal.export import TemporalArtifactExportService
from screen_selector.selector.application.temporal_markup_service import (
    TemporalMarkupService,
)
from screen_selector.selector.domain.temporal_markup import TemporalTrackObservation
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from .sequence_parameters import SequenceChoiceControl
from .sequence_model_setup import SequenceModelSetupCard
from .sequence_run_range import (
    ORIGIN_ACTIVE_INTERVAL,
    ORIGIN_CLIP,
    ORIGIN_LIVE,
    ORIGIN_MANUAL,
    ORIGIN_TIMELINE,
    ORIGIN_WINDOW,
    SequenceRunRange,
    hidden_frame_count,
    resolve_sequence_run_range,
)


logger = logging.getLogger(__name__)
# Timeline-owned changes that alter which frames the next run would freeze.
_RUN_RANGE_TIMELINE_SIGNALS = (
    "interval_selection_changed",
    "interval_selection_cleared",
    "playback_frame_filter_changed",
)
sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


def _publish_temporal_canvas_overlay(panel, payload: dict) -> bool:
    main_window = getattr(panel, "mw", None)
    controller = getattr(main_window, "canvas_controller", None)
    hub = getattr(controller, "projection_hub", None)
    publisher = getattr(hub, "publish_named_overlay", None)
    if callable(publisher):
        return bool(
            publisher(
                "temporal_cv",
                payload,
                scope="canonical",
                source_revision=int(getattr(controller, "source_revision", 0)),
                context_revision=int(getattr(controller, "context_revision", 0)),
            )
        )
    view = getattr(main_window, "canvas_view", None)
    setter = getattr(view, "set_temporal_cv_overlay", None)
    clearer = getattr(view, "clear_temporal_cv_overlay", None)
    if payload and callable(setter):
        setter(payload)
        return True
    if not payload and callable(clearer):
        clearer()
        return True
    return False
TEMPORAL_GRAPH_PROVIDER_ID = "__configured_temporal_graph__"
VIDEO_CV_ACTION_BUTTON_MAX_WIDTH = 360
VIDEO_CV_INSPECTOR_MIN_WIDTH = 260
VIDEO_CV_INSPECTOR_STACKED_MIN_HEIGHT = 180


@dataclass(frozen=True)
class _EditorRunBinding:
    """Transient editor admission, never a property of a stored result."""

    run_id: str
    generation: int
    parameter_revision: int
    context_key: str
    controls_key: str


def _configure_action_button(button: QPushButton) -> None:
    """Keep workspace actions readable without turning them into full-width bars."""
    button.setMaximumWidth(VIDEO_CV_ACTION_BUTTON_MAX_WIDTH)
    button.setSizePolicy(
        QSizePolicy.Policy.Maximum,
        QSizePolicy.Policy.Fixed,
    )


class _ExportWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, operation) -> None:
        super().__init__()
        self._operation = operation

    @Slot()
    def run(self) -> None:
        try:
            path = self._operation()
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.finished.emit(str(path))


class VideoCvWorkspaceController(QObject):
    run_started = Signal(str)
    run_finished = Signal(object)
    run_failed = Signal(str)
    run_progress = Signal(int, int)

    def __init__(
        self,
        source_service,
        run_service,
        provider_registry,
        parent=None,
        *,
        project_context_provider=None,
    ) -> None:
        super().__init__(parent)
        self.source_service = source_service
        self.run_service = run_service
        self.provider_registry = provider_registry
        self.project_context_provider = project_context_provider
        self._token: TemporalCancellationToken | None = None
        self._live_reader: LiveTemporalFrameReader | None = None
        self._live_sequence = 0
        self._active_project_binding: TemporalProjectBinding | None = None
        self._active_timeline_identity: tuple[str, int] | None = None
        self._active_source_generation: int | None = None
        self._active_owner_id = ""
        self._active_cancellation_group = ""
        self._active_run_id = ""
        # Latest (visited, requested) frames of the active run, for readers
        # that poll instead of connecting run_progress (Sequence workspace).
        self._active_progress: tuple[int, int] | None = None
        self._shutting_down = False
        self._shutdown_draining = False
        self._shutdown_drain_timer = QTimer(self)
        self._shutdown_drain_timer.setInterval(20)
        self._shutdown_drain_timer.timeout.connect(self._drain_shutdown)
        application = QCoreApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.shutdown)
        self._jobs = QtJobController(
            self,
            current_context_revision=self._current_execution_context_revision,
        )
        self._jobs.finished.connect(self._on_job_finished)
        self._jobs.idle.connect(self._clear_worker)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        if self.is_running:
            return [self.tr("Обработка последовательности CV будет отменена; незавершённый запуск сохранится как прерванный.")]
        return []

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running or self._shutdown_draining

    @property
    def active_run_id(self) -> str:
        return self._active_run_id

    @property
    def active_progress(self) -> tuple[int, int] | None:
        """(visited, requested) frames last reported by the active run."""
        return self._active_progress if self.is_running else None

    @property
    def active_project_binding(self) -> TemporalProjectBinding | None:
        return self._active_project_binding

    @property
    def active_owner_id(self) -> str:
        return self._active_owner_id

    @property
    def active_cancellation_group(self) -> str:
        return self._active_cancellation_group

    def active_execution_context_is_current(self) -> bool:
        if (
            self._active_project_binding is None
            and self._active_timeline_identity is None
            and self._active_source_generation is None
        ):
            return True
        expected = self._execution_context_key(
            self._active_project_binding,
            self._active_timeline_identity,
            self._active_source_generation,
        )
        return self._current_execution_context_revision() == expected

    def start(
        self,
        *,
        start_frame: int,
        end_frame: int,
        provider_id: str,
        params: dict | None = None,
        scope: str = "offline_range",
        gap_policy: str = "",
        parameter_revision: int = 0,
        direction: str = "forward",
        live_drop_policy: str = "reject",
        stride: int = 1,
        processing_scale: float = 1.0,
        pre_roll_frames: int = 0,
        post_roll_frames: int = 0,
        graph_spec=None,
        input_snapshot: TemporalInputSnapshot | None = None,
        source_generation: int | None = None,
        project_binding: TemporalProjectBinding | None = None,
        authored_recipe_digest: str = "",
        compiled_plan_digest: str = "",
        capability_plan: dict | None = None,
        execution_definition: dict | None = None,
        owner_id: str = "video_cv_workspace",
        cancellation_group: str = "",
    ) -> str:
        if self._shutting_down:
            raise RuntimeError("Video CV workspace is shutting down.")
        if self.is_running:
            raise RuntimeError("A Video CV run is already active.")
        run_id = f"run_{uuid4().hex}"
        if project_binding is None:
            project_binding = (
                self.project_context_provider()
                if callable(self.project_context_provider)
                else None
            )
        if project_binding is not None and not isinstance(
            project_binding,
            TemporalProjectBinding,
        ):
            raise TypeError(
                "project_context_provider must return TemporalProjectBinding or None."
            )
        timeline_identity = (
            self._timeline_identity_from_snapshot(
                input_snapshot,
                issue_code="sequence_timeline_context_invalid",
            )
            if input_snapshot is not None
            else None
        )
        current_timeline, current_generation = self._read_current_capture_identity()
        if source_generation is not None and source_generation != current_generation:
            raise RuntimeError("sequence_source_context_stale: Capture source changed.")
        if timeline_identity is not None and timeline_identity != current_timeline:
            raise RuntimeError("sequence_timeline_context_stale: Capture Timeline changed.")
        self._token = TemporalCancellationToken()
        request = {
            "run_id": run_id,
            "start_frame": int(start_frame),
            "end_frame": int(end_frame),
            "provider_id": str(provider_id),
            "params": dict(params or {}),
            "scope": str(scope),
            "gap_policy": str(gap_policy or "").strip(),
            "parameter_revision": int(parameter_revision),
            "direction": str(direction),
            "live_drop_policy": str(live_drop_policy),
            "stride": int(stride),
            "processing_scale": float(processing_scale),
            "pre_roll_frames": int(pre_roll_frames),
            "post_roll_frames": int(post_roll_frames),
            "graph_spec": graph_spec,
            "project_binding": project_binding,
            "input_snapshot": input_snapshot,
            "source_generation": current_generation,
            "authored_recipe_digest": str(
                authored_recipe_digest or ""
            ),
            "compiled_plan_digest": str(
                compiled_plan_digest or ""
            ),
            "capability_plan": dict(capability_plan or {}),
            "execution_definition": dict(execution_definition or {}),
        }
        if scope == "live":
            self._live_reader = LiveTemporalFrameReader(
                capacity=4, backpressure_policy=str(live_drop_policy)
            )
            request["live_reader"] = self._live_reader
            self._live_sequence = 0
            self._live_seen = 0
            self._live_stride = max(1, int(stride))
        self._active_project_binding = project_binding
        self._active_timeline_identity = timeline_identity
        self._active_source_generation = current_generation
        self._active_owner_id = str(owner_id or "video_cv_workspace")
        self._active_cancellation_group = str(
            cancellation_group or ""
        )
        self._active_run_id = run_id
        sequence_logger.info(
            "Temporal run scheduling: run_id=%s owner=%s provider=%s "
            "scope=%s range=%s-%s input_frames=%s timeline=%s@%s",
            run_id,
            self._active_owner_id,
            provider_id,
            scope,
            start_frame,
            end_frame,
            len(input_snapshot.entries)
            if input_snapshot is not None
            else "unfrozen",
            timeline_identity[0]
            if timeline_identity is not None
            else "unavailable",
            timeline_identity[1]
            if timeline_identity is not None
            else "unavailable",
        )
        try:
            self._jobs.start(
                f"temporal_run:{self._active_owner_id}:{run_id}",
                lambda _job_request, _job_token: self.execute_request(
                    request
                ),
                context_revision=self._execution_context_key(
                    project_binding,
                    timeline_identity,
                    current_generation,
                ),
            )
        except Exception as exc:
            sequence_logger.error(
                "Temporal run scheduling failed: run_id=%s "
                "owner=%s provider=%s error_type=%s error=%s",
                run_id,
                self._active_owner_id,
                provider_id,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:1024],
            )
            self._clear_worker()
            raise
        self.run_started.emit(run_id)
        return run_id

    def start_sequence_request(
        self,
        request: SequenceExecutionRequest,
    ) -> str:
        """Submit a typed sequence request through this controller's one path."""

        if not isinstance(request, SequenceExecutionRequest):
            raise TypeError(
                "start_sequence_request expects a SequenceExecutionRequest."
            )
        sequence_logger.info(
            "Sequence request received by Video CV: request_id=%s provider=%s "
            "method=%s project_revision=%s timeline=%s@%s range=%s-%s "
            "input_frames=%s",
            request.request_id,
            request.provider_id,
            request.method_id,
            request.project_revision,
            request.timeline_id,
            request.timeline_revision,
            request.scope.start_frame,
            request.scope.end_frame,
            len(request.input_snapshot.entries),
        )
        preflight = preflight_sequence_execution_request(request)
        if not preflight.ready:
            raise SequenceExecutionPreflightError(preflight)
        binding = TemporalProjectBinding(
            request.project_ref,
            request.project_revision,
        )
        current_provider = self.project_context_provider
        if callable(current_provider):
            current = current_provider()
            if current is not None and current != binding:
                sequence_logger.warning(
                    "Sequence request rejected by Video CV: request_id=%s "
                    "blocker=project_revision_mismatch requested=%s current=%s",
                    request.request_id,
                    request.project_revision,
                    current.project_generation,
                )
                raise RuntimeError(
                    "Sequence execution request belongs to another project "
                    "revision."
                )
        expected_timeline = (
            str(request.timeline_id or "").strip(),
            int(request.timeline_revision),
        )
        frozen_timeline = self._timeline_identity_from_snapshot(
            request.input_snapshot,
            issue_code="sequence_timeline_context_invalid",
        )
        if not expected_timeline[0] or frozen_timeline != expected_timeline:
            sequence_logger.warning(
                "Sequence request rejected by Video CV: request_id=%s "
                "blocker=frozen_timeline_mismatch requested=%s@%s frozen=%s@%s",
                request.request_id,
                expected_timeline[0],
                expected_timeline[1],
                frozen_timeline[0],
                frozen_timeline[1],
            )
            raise RuntimeError(
                "sequence_timeline_context_invalid: the frozen input does "
                "not carry the request's exact Timeline identity."
            )
        current_timeline, current_generation = self._read_current_capture_identity()
        if current_timeline != expected_timeline:
            sequence_logger.warning(
                "Sequence request rejected by Video CV: request_id=%s "
                "blocker=current_timeline_stale requested=%s@%s current=%s@%s",
                request.request_id,
                expected_timeline[0],
                expected_timeline[1],
                current_timeline[0],
                current_timeline[1],
            )
            raise RuntimeError(
                "sequence_timeline_context_stale: the request belongs to "
                "another Timeline revision."
            )
        if request.source_generation is None:
            raise RuntimeError("sequence_source_context_unbound: Capture generation is required.")
        if request.source_generation != current_generation:
            raise RuntimeError("sequence_source_context_stale: Capture source changed.")
        graph_spec = request.execution_definition.get("graph_spec")
        sequence_logger.info(
            "Sequence request validated by Video CV: request_id=%s "
            "provider=%s configuration_source=%s",
            request.request_id,
            request.provider_id,
            str(
                request.capability_plan.get(
                    "configuration_source",
                    "authored",
                )
            )[:64],
        )
        return self.start(
            start_frame=request.scope.start_frame,
            end_frame=request.scope.end_frame,
            provider_id=request.provider_id,
            params=dict(request.params),
            scope=request.execution_scope,
            gap_policy=request.gap_policy,
            parameter_revision=request.parameter_revision,
            direction=request.direction,
            live_drop_policy=request.live_drop_policy,
            stride=request.stride,
            processing_scale=request.processing_scale,
            pre_roll_frames=request.pre_roll_frames,
            post_roll_frames=request.post_roll_frames,
            graph_spec=graph_spec,
            input_snapshot=request.input_snapshot,
            source_generation=request.source_generation,
            project_binding=binding,
            authored_recipe_digest=request.recipe_digest,
            compiled_plan_digest=request.compiled_plan_digest,
            capability_plan=dict(request.capability_plan),
            execution_definition=dict(request.execution_definition),
            owner_id=request.owner_id,
            cancellation_group=request.cancellation_group,
        )

    def cancel(self) -> None:
        if self._token is None:
            raise RuntimeError("No active Video CV run to cancel.")
        sequence_logger.info(
            "Temporal run cancellation requested: run_id=%s owner=%s "
            "cancellation_group=%s",
            self._active_run_id or "unavailable",
            self._active_owner_id or "unavailable",
            self._active_cancellation_group or "unavailable",
        )
        self._token.cancel()

    def cancel_owned(self, owner_id: str) -> None:
        expected_owner = str(owner_id or "").strip()
        if not expected_owner or self._active_owner_id != expected_owner:
            raise RuntimeError(
                "The active Video CV run belongs to another command owner."
            )
        self.cancel()

    @Slot()
    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        if self._token is not None:
            sequence_logger.info(
                "Temporal run cancelled during Video CV shutdown: "
                "run_id=%s owner=%s",
                self._active_run_id or "unavailable",
                self._active_owner_id or "unavailable",
            )
            self._token.cancel()
        self._jobs.shutdown()
        # QtJobController suppresses result/idle publication during shutdown.
        # Keep this owner's operation active until its retained worker has
        # actually drained, then release our domain token and owner identity.
        self._shutdown_draining = self._jobs.is_running
        if self._shutdown_draining:
            self._shutdown_drain_timer.start()
        else:
            self._clear_worker()

    @Slot()
    def _drain_shutdown(self) -> None:
        if self._jobs.is_running:
            return
        self._shutdown_drain_timer.stop()
        self._clear_worker()
        self._shutdown_draining = False

    def push_live_frame(self, timeline_frame_index: int) -> None:
        reader = self._live_reader
        if reader is None:
            return
        seen = getattr(self, "_live_seen", 0)
        self._live_seen = seen + 1
        if seen % max(1, getattr(self, "_live_stride", 1)):
            return
        packet = self.source_service.build_live_packet(
            int(timeline_frame_index), self._live_sequence
        )
        try:
            reader.push(packet)
        except (LiveBackpressureError, RuntimeError) as exc:
            sequence_logger.warning(
                "Temporal live input rejected: run_id=%s "
                "timeline_frame=%s sequence=%s error_type=%s error=%s",
                self._active_run_id or "unavailable",
                int(timeline_frame_index),
                self._live_sequence,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            self.run_failed.emit(f"{type(exc).__name__}: {exc}")
            if self._token is not None:
                self._token.cancel()
            return
        self._live_sequence += 1

    def execute_request(self, request: dict):
        self._validate_request_source_generation(request)
        self._active_progress = None
        scope = str(request.get("scope") or "offline_range")
        input_origin = "live"
        source_catalog = {}
        input_transformations = []
        sequence_logger.info(
            "Temporal run worker started: run_id=%s owner=%s "
            "provider=%s scope=%s",
            request.get("run_id", "unavailable"),
            self._active_owner_id or "unavailable",
            request.get("provider_id", "unavailable"),
            scope,
        )
        if scope == "live":
            snapshot = TemporalInputSnapshot(f"live_{request['run_id']}", ())
            reader = request["live_reader"]
            source_verification = {"scope": "live", "verification_level": "per_packet_identity"}
        else:
            snapshot = request.get("input_snapshot")
            input_origin = "request" if snapshot is not None else "capture"
            if snapshot is not None and not isinstance(
                snapshot,
                TemporalInputSnapshot,
            ):
                raise TypeError(
                    "Video CV input_snapshot must be a TemporalInputSnapshot."
                )
            if snapshot is None:
                snapshot = self.source_service.freeze_range(
                    request["start_frame"], request["end_frame"]
                )
            stride = max(1, int(request.get("stride", 1)))
            if stride > 1:
                input_transformations.append(f"stride:{stride}")
                snapshot = TemporalInputSnapshot(
                    f"{snapshot.snapshot_id}_stride_{stride}",
                    tuple(
                        TemporalInputEntry(sequence, entry.source_frame_ref, entry.timeline_placement)
                        for sequence, entry in enumerate(snapshot.entries[::stride])
                    ),
                    snapshot.timeline_id,
                    snapshot.timeline_revision,
                )
            if str(request.get("direction") or "forward") == "backward":
                input_transformations.append("direction:backward")
                snapshot = TemporalInputSnapshot(
                    f"{snapshot.snapshot_id}_backward",
                    tuple(
                        TemporalInputEntry(
                            sequence,
                            entry.source_frame_ref,
                            entry.timeline_placement,
                        )
                        for sequence, entry in enumerate(reversed(snapshot.entries))
                    ),
                    snapshot.timeline_id,
                    snapshot.timeline_revision,
                )
            from project_core.storage import ArtifactStore
            from screen_selector.capture.application.frozen_source_catalog import (
                ReplaySourceUnsupported, create_frozen_reader,
            )
            source_verification = self.source_service.verification_snapshot(snapshot)
            try:
                source_catalog = self.source_service.freeze_replay_sources(
                    snapshot, ArtifactStore(self.run_service.store_root),
                    cancellation=self._token,
                )
            except ReplaySourceUnsupported as exc:
                source_verification = {**source_verification, "replay_unavailable": str(exc)}
                reader = self.source_service.create_reader(snapshot)
            else:
                reader = create_frozen_reader(source_catalog, ArtifactStore(self.run_service.store_root))
        sequence_logger.info(
            "Temporal input prepared: run_id=%s origin=%s snapshot=%s "
            "timeline=%s@%s input_frames=%s transformations=%s "
            "verification_fields=%s",
            request["run_id"],
            input_origin,
            str(snapshot.snapshot_id)[:128],
            str(snapshot.timeline_id or "unavailable")[:128],
            snapshot.timeline_revision
            if snapshot.timeline_revision is not None
            else "unavailable",
            len(snapshot.entries),
            tuple(input_transformations) or ("none",),
            len(source_verification),
        )
        self._validate_request_source_generation(request)
        authored_definition = dict(
            request.get("execution_definition") or {}
        )
        from screen_selector.cv.temporal.processor_resolver import resolve_temporal_processor
        resolved = resolve_temporal_processor(
            provider_id=request["provider_id"],
            execution_definition=authored_definition,
            compiled_plan_digest=str(request.get("compiled_plan_digest") or ""),
            provider_registry=self.provider_registry, scope=scope,
            params=request["params"], gap_policy=request.get("gap_policy"),
            direction=str(request.get("direction") or "forward"),
            graph_spec=request.get("graph_spec"),
            capability_plan=request.get("capability_plan"),
        )
        processor = resolved.processor
        execution_definition = resolved.execution_definition
        request["gap_policy"] = resolved.gap_policy
        request["capability_plan"] = resolved.capability_plan

        sequence_logger.info(
            "Temporal processor resolved: run_id=%s provider=%s processor=%s "
            "input_frames=%s reader=%s definition_kind=%s",
            request["run_id"],
            request["provider_id"],
            processor.processor_id,
            len(snapshot.entries),
            reader.implementation_id,
            execution_definition.get("kind", "provider"),
        )

        read_spec = TemporalReadSpec(snapshot, reader.implementation_id)
        resolved_gap_policy = str(
            request.get("gap_policy") or ""
        ).strip()
        if not resolved_gap_policy:
            raise ValueError(
                "Temporal execution requires an explicit provider-owned "
                "gap policy."
            )
        run_spec = TemporalRunSpec(
            run_id=request["run_id"], processor_id=processor.processor_id,
            input_snapshot=snapshot,
            params=request["params"],
            gap_policy=resolved_gap_policy,
            scope=scope,
            parameter_revision=int(request.get("parameter_revision", 0)),
            direction=str(request.get("direction") or "forward"),
            source_verification=source_verification,
            source_catalog=source_catalog,
            stride=max(1, int(request.get("stride", 1))),
            processing_scale=float(request.get("processing_scale", 1.0)),
            pre_roll_frames=max(0, int(request.get("pre_roll_frames", 0))),
            post_roll_frames=max(0, int(request.get("post_roll_frames", 0))),
            execution_definition=execution_definition,
            project_binding=request.get("project_binding"),
            authored_recipe_digest=str(
                request.get("authored_recipe_digest") or ""
            ),
            compiled_plan_digest=str(
                request.get("compiled_plan_digest") or ""
            ),
            capability_plan=dict(
                request.get("capability_plan") or {}
            ),
        )
        sequence_logger.info(
            "Temporal run dispatching: run_id=%s processor=%s "
            "parameter_revision=%s param_count=%s gap_policy=%s "
            "direction=%s stride=%s processing_scale=%s pre_roll=%s "
            "post_roll=%s project_bound=%s",
            run_spec.run_id,
            run_spec.processor_id,
            run_spec.parameter_revision,
            len(run_spec.params),
            run_spec.gap_policy,
            run_spec.direction,
            run_spec.stride,
            run_spec.processing_scale,
            run_spec.pre_roll_frames,
            run_spec.post_roll_frames,
            run_spec.project_binding is not None,
        )
        return self.run_service.execute(
            run_spec=run_spec,
            reader=reader,
            read_spec=read_spec,
            processor=processor,
            cancellation=self._token,
            progress_callback=self._emit_progress,
        )

    def _emit_progress(self, visited: int, requested: int) -> None:
        if not self._shutting_down:
            self._active_progress = (int(visited), int(requested))
            self.run_progress.emit(int(visited), int(requested))

    @Slot(object)
    def _on_job_finished(self, result: JobResult) -> None:
        if self._shutting_down:
            return
        if result.status is JobStatus.SUCCEEDED:
            outcome = result.value
            sequence_logger.info(
                "Temporal run job completed: run_id=%s status=%s visited=%s "
                "requested=%s issues=%s duration_ms=%s",
                getattr(outcome, "run_id", "unavailable"),
                getattr(
                    getattr(outcome, "status", None),
                    "value",
                    "unavailable",
                ),
                getattr(outcome, "visited_count", "unavailable"),
                getattr(outcome, "requested_count", "unavailable"),
                len(getattr(outcome, "issues", ()) or ()),
                getattr(outcome, "duration_ms", "unavailable"),
            )
            self.run_finished.emit(result.value)
            return
        error = result.error
        message = (
            error.message
            if error is not None
            else f"Temporal execution ended with {result.status.value}."
        )
        if error is not None and error.exception_type:
            message = f"{error.exception_type}: {message}"
        sequence_logger.error(
            "Temporal run job did not complete: operation=%s status=%s "
            "error_code=%s error_type=%s error=%s",
            result.request.operation,
            result.status.value,
            getattr(
                getattr(error, "code", None),
                "value",
                "unavailable",
            ),
            getattr(error, "exception_type", "") or "unavailable",
            message.replace("\n", " ")[:1024],
        )
        self.run_failed.emit(message)

    @Slot(object)
    def _clear_worker(self, _request=None) -> None:
        self._active_progress = None
        self._token = None
        self._live_reader = None
        self._active_project_binding = None
        self._active_timeline_identity = None
        self._active_source_generation = None
        self._active_owner_id = ""
        self._active_cancellation_group = ""
        self._active_run_id = ""

    @staticmethod
    def _project_binding_key(
        binding: TemporalProjectBinding | None,
    ) -> str:
        if binding is None:
            return ""
        return (
            f"{binding.project_ref}\n"
            f"{binding.project_generation}"
        )

    @staticmethod
    def _timeline_identity_from_snapshot(
        snapshot: TemporalInputSnapshot,
        *,
        issue_code: str,
    ) -> tuple[str, int]:
        if not isinstance(snapshot, TemporalInputSnapshot):
            raise RuntimeError(
                f"{issue_code}: Capture returned an invalid frozen input."
            )
        timeline_id = str(snapshot.timeline_id or "").strip()
        revision = snapshot.timeline_revision
        if not timeline_id or revision is None:
            raise RuntimeError(
                f"{issue_code}: exact Timeline identity is unavailable."
            )
        try:
            normalized_revision = int(revision)
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(
                f"{issue_code}: Timeline revision is invalid."
            ) from exc
        if normalized_revision < 0:
            raise RuntimeError(
                f"{issue_code}: Timeline revision is invalid."
            )
        return timeline_id, normalized_revision

    def _read_current_capture_identity(self) -> tuple[tuple[str, int], int]:
        revision_snapshot = getattr(self.source_service, "revision_snapshot", None)
        if not callable(revision_snapshot):
            raise RuntimeError(
                "sequence_timeline_context_unavailable: Capture does not "
                "expose its revision metadata."
            )
        try:
            before = dict(revision_snapshot())
            after = dict(revision_snapshot())
            keys = ("timeline_id", "timeline_revision", "source_generation")
            if any(before.get(key) != after.get(key) for key in keys):
                raise ValueError("Capture metadata changed during read.")
            timeline_id = str(after["timeline_id"] or "").strip()
            revision = after["timeline_revision"]
            generation = after["source_generation"]
            if (
                not timeline_id or type(revision) is not int or revision < 0
                or type(generation) is not int or generation < 0
            ):
                raise ValueError("Invalid Capture revision metadata.")
        except Exception as exc:
            raise RuntimeError(
                "sequence_timeline_context_unavailable: Capture could not "
                "resolve consistent current source identity."
            ) from exc
        return (timeline_id, revision), generation

    def _validate_request_source_generation(self, request: dict) -> None:
        generation = request.get("source_generation")
        if generation is not None:
            _timeline, current_generation = self._read_current_capture_identity()
            if generation != current_generation:
                raise RuntimeError("sequence_source_context_stale: Capture source changed.")

    @classmethod
    def _execution_context_key(
        cls,
        binding: TemporalProjectBinding | None,
        timeline_identity: tuple[str, int] | None,
        source_generation: int | None = None,
    ) -> str:
        project_key = cls._project_binding_key(binding)
        if timeline_identity is None and source_generation is None:
            return project_key
        return json.dumps(
            (
                project_key,
                timeline_identity,
                source_generation,
            ),
            ensure_ascii=True,
            separators=(",", ":"),
        )

    def _current_execution_context_revision(self) -> str:
        current_binding = self._active_project_binding
        provider = self.project_context_provider
        if callable(provider):
            try:
                current_binding = provider()
            except Exception:
                return "<project-context-unavailable>"
            if current_binding is not None and not isinstance(
                current_binding,
                TemporalProjectBinding,
            ):
                return "<project-context-invalid>"
        timeline_identity = self._active_timeline_identity
        if timeline_identity is None and self._active_source_generation is None:
            return self._execution_context_key(
                current_binding,
                None,
            )
        try:
            current_timeline, current_generation = self._read_current_capture_identity()
        except RuntimeError:
            return "<timeline-context-unavailable>"
        return self._execution_context_key(
            current_binding,
            current_timeline if timeline_identity is not None else None,
            current_generation,
        )


class VideoCvWorkspace(QWidget):
    sequence_authoring_state_changed = Signal(object)
    shutdown_requested = Signal()

    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        mw = getattr(panel, "mw", None)
        self._provider_registry_builder = getattr(
            mw, "temporal_provider_registry_builder", None
        )
        self._provider_registry_mode = cv_app_mode_for_panel(
            panel,
            context="VideoCvWorkspace",
        )
        provider_registry = getattr(mw, "temporal_provider_registry", None)
        if callable(self._provider_registry_builder) and self._provider_registry_mode is not None:
            provider_registry = self._provider_registry_builder(
                self._provider_registry_mode
            )
            setattr(mw, "temporal_provider_registry", provider_registry)
        self.controller = VideoCvWorkspaceController(
            getattr(mw, "capture_temporal_source_service", None),
            getattr(mw, "temporal_run_service", None),
            provider_registry,
            self,
            project_context_provider=getattr(
                mw,
                "temporal_project_context_provider",
                None,
            ),
        )
        self._sequence_authoring_handoff: (
            PreparedSequenceCVAuthoring | None
        ) = None
        self._sequence_authoring_revision = 0
        self._sequence_authoring_state_revision = 0
        self._sequence_authoring_state: (
            SequenceAuthoringStateSnapshot | None
        ) = None
        self._sequence_settings_host: QWidget | None = None
        self._sequence_settings_splitter_sizes: list[int] = []
        self._sequence_execution_adapter = SequenceExecutionAdapter(
            lambda request: self.controller.start_sequence_request(request),
            cancel=lambda: self.controller.cancel_owned(
                "sequence_workspace"
            ),
            is_running=lambda: self.controller.is_running,
            can_cancel_active=lambda: (
                self.controller.is_running
                and self.controller.active_owner_id
                == "sequence_workspace"
            ),
            progress=lambda: self.controller.active_progress,
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.group = CollapsibleGroup(
            QCoreApplication.translate("VideoCvWorkspace", "Видео CV"),
            None,
            self,
        )
        workspace_layout = QVBoxLayout()
        workspace_layout.setContentsMargins(8, 8, 8, 8)
        workspace_layout.setSpacing(6)
        self.provider_box = QComboBox(self.group)
        self.provider_details_label = QLabel(self.group)
        self.provider_details_label.setWordWrap(True)
        self.scope_box = QComboBox(self.group)
        self.scope_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Выбранный диапазон"),
            "offline_range",
        )
        self.scope_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Текущий клип"),
            "offline_clip",
        )
        self.scope_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Весь таймлайн"),
            "offline_timeline",
        )
        self.scope_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Окно вокруг playhead"),
            "window_preview",
        )
        self.scope_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Live поток"),
            "live",
        )
        self.direction_box = QComboBox(self.group)
        self.source_label = QLabel(self.group)
        self.source_label.setWordWrap(True)
        self.direction_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Вперёд"), "forward"
        )
        self.direction_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Назад"), "backward"
        )
        self.live_drop_policy_box = QComboBox(self.group)
        self.live_drop_policy_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Ошибка при переполнении"), "reject"
        )
        self.live_drop_policy_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Отбрасывать старый кадр"), "drop_oldest"
        )
        self.live_drop_policy_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Отбрасывать новый кадр"), "drop_newest"
        )
        self.advanced_group = QGroupBox(
            QCoreApplication.translate("VideoCvWorkspace", "Расширенные настройки запуска"), self.group
        )
        advanced_form = QFormLayout(self.advanced_group)
        self._advanced_form = advanced_form
        self.pre_roll_spin = QSpinBox(self.advanced_group)
        self.pre_roll_spin.setRange(0, 10000)
        self.post_roll_spin = QSpinBox(self.advanced_group)
        self.post_roll_spin.setRange(0, 10000)
        self.stride_spin = QSpinBox(self.advanced_group)
        self.stride_spin.setRange(1, 1000)
        self.processing_scale_box = QComboBox(self.advanced_group)
        for label, value in (("100%", 1.0), ("75%", 0.75), ("50%", 0.5), ("25%", 0.25)):
            self.processing_scale_box.addItem(label, value)
        advanced_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Pre-roll, кадров"), self.pre_roll_spin)
        advanced_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Post-roll, кадров"), self.post_roll_spin)
        advanced_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Шаг кадров"), self.stride_spin)
        advanced_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Разрешение обработки"), self.processing_scale_box)
        self.advanced_group.setCheckable(True)
        self.advanced_group.setChecked(False)
        self._advanced_fields = (
            self.pre_roll_spin,
            self.post_roll_spin,
            self.stride_spin,
            self.processing_scale_box,
        )
        self.advanced_group.toggled.connect(self._set_advanced_expanded)
        self._set_advanced_expanded(False)
        self.params_group = QGroupBox(
            QCoreApplication.translate("VideoCvWorkspace", "Параметры провайдера"),
            self.group,
        )
        self.params_form = QFormLayout(self.params_group)
        self.analysis_roi_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "ROI анализа из текущей области"),
            self.params_group,
        )
        self.exclusion_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Добавить исключающую область"),
            self.params_group,
        )
        self.clear_exclusions_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Очистить исключения"),
            self.params_group,
        )
        self.clear_analysis_roi_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Очистить ROI анализа"),
            self.params_group,
        )
        self.clear_analysis_roi_btn.setObjectName("sequence_clear_analysis_roi")
        self.roi_controls_widget = QWidget(self.params_group)
        roi_controls_layout = QGridLayout(self.roi_controls_widget)
        roi_controls_layout.setContentsMargins(0, 0, 0, 0)
        roi_controls_layout.addWidget(self.analysis_roi_btn, 0, 0)
        roi_controls_layout.addWidget(self.exclusion_btn, 0, 1)
        roi_controls_layout.addWidget(self.clear_analysis_roi_btn, 1, 0)
        roi_controls_layout.addWidget(self.clear_exclusions_btn, 1, 1)
        roi_controls_layout.setColumnStretch(2, 1)
        self.params_form.addRow(self.roi_controls_widget)
        self.compare_group = QGroupBox(
            QCoreApplication.translate("VideoCvWorkspace", "Сравнение и слои"), self.group
        )
        compare_form = QFormLayout(self.compare_group)
        self._compare_form = compare_form
        self.motion_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Движение"), self.compare_group
        )
        self.motion_layer_check.setChecked(True)
        self.track_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Треки"), self.compare_group
        )
        self.track_layer_check.setChecked(True)
        self.accepted_markup_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Принятая разметка"), self.compare_group
        )
        self.accepted_markup_layer_check.setChecked(True)
        self.detection_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Детекции"), self.compare_group
        )
        self.detection_layer_check.setChecked(True)
        self.optical_flow_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Оптический поток"), self.compare_group
        )
        self.optical_flow_layer_check.setChecked(True)
        self.event_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "События"), self.compare_group
        )
        self.event_layer_check.setChecked(True)
        self.candidate_layer_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Кандидаты"), self.compare_group
        )
        self.candidate_layer_check.setChecked(True)
        self.lock_selection_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Показывать только выбранный трек"),
            self.compare_group,
        )
        layer_grid = QGridLayout()
        for index, widget in enumerate(
            (
                self.motion_layer_check, self.detection_layer_check,
                self.track_layer_check, self.optical_flow_layer_check,
                self.event_layer_check, self.candidate_layer_check,
                self.accepted_markup_layer_check, self.lock_selection_check,
            )
        ):
            layer_grid.addWidget(widget, index // 2, index % 2)
        compare_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Слои"), layer_grid)
        self.overlay_opacity_spin = QSpinBox(self.compare_group)
        self.overlay_opacity_spin.setRange(0, 100)
        self.overlay_opacity_spin.setValue(100)
        compare_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Прозрачность результата"), self.overlay_opacity_spin)
        self.wipe_spin = QSpinBox(self.compare_group)
        self.wipe_spin.setRange(0, 100)
        self.wipe_spin.setValue(100)
        compare_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Граница wipe"), self.wipe_spin)
        self.outline_only_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Только контуры"), self.compare_group
        )
        compare_form.addRow(self.outline_only_check)
        self.trail_length_spin = QSpinBox(self.compare_group)
        self.trail_length_spin.setRange(0, 1000)
        self.trail_length_spin.setValue(20)
        compare_form.addRow(QCoreApplication.translate("VideoCvWorkspace", "Длина траектории"), self.trail_length_spin)
        self.stabilized_view_box = QComboBox(self.compare_group)
        self.stabilized_view_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Original"), "original"
        )
        self.stabilized_view_box.addItem(
            QCoreApplication.translate("VideoCvWorkspace", "Stabilized"), "stabilized"
        )
        self.stabilized_view_box.setEnabled(False)
        compare_form.addRow(
            QCoreApplication.translate("VideoCvWorkspace", "UAV monitor"),
            self.stabilized_view_box,
        )
        self.show_stabilization_crop_check = QCheckBox(
            QCoreApplication.translate("VideoCvWorkspace", "Показывать valid crop и треки"),
            self.compare_group,
        )
        self.show_stabilization_crop_check.setEnabled(False)
        compare_form.addRow(self.show_stabilization_crop_check)
        self.inspector_tabs = QTabWidget(self.group)
        self.inspector_page = QWidget(self.inspector_tabs)
        inspector_layout = QVBoxLayout(self.inspector_page)
        inspector_layout.setContentsMargins(6, 6, 6, 6)
        self.inspector_label = QLabel(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Выберите запуск, трек или элемент таймлайна для проверки."
            ),
            self.inspector_page,
        )
        self.inspector_label.setWordWrap(True)
        inspector_layout.addWidget(self.inspector_label)
        self.node_preview_page = QWidget(self.inspector_tabs)
        node_preview_layout = QVBoxLayout(self.node_preview_page)
        node_preview_layout.setContentsMargins(6, 6, 6, 6)
        self.node_preview_label = QLabel(
            QCoreApplication.translate(
                "VideoCvWorkspace",
                "Основной canvas остаётся video monitor. Здесь показывается компактный output выбранного узла на playhead.",
            ),
            self.node_preview_page,
        )
        self.node_preview_label.setWordWrap(True)
        self.pin_node_preview_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Закрепить предпросмотр узла"),
            self.node_preview_page,
        )
        self.pin_node_preview_btn.setCheckable(True)
        node_preview_layout.addWidget(self.node_preview_label)
        node_preview_layout.addWidget(self.pin_node_preview_btn)
        self.diagnostics_page = QWidget(self.inspector_tabs)
        diagnostics_layout = QVBoxLayout(self.diagnostics_page)
        diagnostics_layout.setContentsMargins(6, 6, 6, 6)
        self.diagnostics_label = QLabel(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Диагностика появится после запуска анализа."
            ),
            self.diagnostics_page,
        )
        self.diagnostics_label.setWordWrap(True)
        diagnostics_layout.addWidget(self.diagnostics_label)
        self.compare_page = QWidget(self.inspector_tabs)
        compare_page_layout = QVBoxLayout(self.compare_page)
        compare_page_layout.setContentsMargins(6, 6, 6, 6)
        compare_page_layout.addWidget(self.compare_group)
        self.inspector_tabs.addTab(
            self.inspector_page,
            QCoreApplication.translate("VideoCvWorkspace", "Инспектор"),
        )
        self.inspector_tabs.addTab(
            self.node_preview_page,
            QCoreApplication.translate("VideoCvWorkspace", "Предпросмотр узла"),
        )
        self.inspector_tabs.addTab(
            self.diagnostics_page,
            QCoreApplication.translate("VideoCvWorkspace", "Диагностика"),
        )
        self.inspector_tabs.addTab(
            self.compare_page,
            QCoreApplication.translate("VideoCvWorkspace", "Сравнение"),
        )
        # Tab pages contain rich controls whose combined size hint must not dictate
        # the width of the surrounding CV side panel. Their layouts remain usable
        # at narrow widths and labels wrap inside the available viewport.
        self.inspector_tabs.setMinimumWidth(0)
        self.inspector_tabs.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._latest_node_preview_text = ""
        self._param_widgets: dict[str, QWidget] = {}
        self._seed_bbox: list[float] | None = None
        self._sequence_seed_frame_ref: dict = {}
        self._sequence_seed_source_size: list[int] = []
        self._analysis_roi: list[float] | None = None
        self._exclusion_masks: list[list[float]] = []
        self._seed_context_key = ""
        self._analysis_roi_context_key = ""
        self._exclusion_context_keys: list[str] = []
        self._selection_context_stale = False
        self._parameter_revision = 0
        self._sequence_camera_profile = None
        self._sequence_calibration_sources = []
        self._editor_generation = 0
        self._pending_editor_run: _EditorRunBinding | None = None
        self._current_editor_run: _EditorRunBinding | None = None
        self._track_apply_editor_binding: _EditorRunBinding | None = None
        self._run_capture_contexts: dict[str, str] = {}
        self._restoring_parameters = False
        self._pending_window_preview = False
        self._selected_track_id = ""
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(300)
        self._preview_timer.timeout.connect(self._run_debounced_window_preview)
        self.seed_btn: QPushButton | None = None
        self.seed_label: QLabel | None = None
        self.start_spin = QSpinBox(self.group)
        self.end_spin = QSpinBox(self.group)
        self.start_spin.setRange(0, 0)
        self.end_spin.setRange(0, 0)
        self.range_summary_label = QLabel(self.group)
        self.range_summary_label.setObjectName("sequenceRunRangeSummary")
        self.range_summary_label.setWordWrap(True)
        self.range_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.analyze_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Анализировать диапазон"),
            self.group,
        )
        self.cancel_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Отмена"), self.group
        )
        self.cancel_btn.setEnabled(False)
        self.restore_params_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Восстановить параметры запуска"),
            self.group,
        )
        self.restore_params_btn.setEnabled(False)
        self.run_history_box = QComboBox(self.group)
        self.rerun_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Повторить выбранный запуск"), self.group
        )
        self.previous_problem_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Предыдущая проблема"), self.group
        )
        self.next_problem_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Следующая проблема"), self.group
        )
        self.track_filter_input = QLineEdit(self.group)
        self.track_filter_input.setPlaceholderText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Поиск трека по ID, метке или состоянию"
            )
        )
        self.retrack_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Перезапустить трек от keyframe"),
            self.group,
        )
        self.retrack_btn.setEnabled(False)
        self.remove_keyframe_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Удалить keyframe"), self.group)
        self.terminate_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Завершить трек здесь"), self.group)
        self.split_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Разделить трек здесь"), self.group)
        self.occluded_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Отметить перекрытие"), self.group)
        self.outside_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Отметить вне кадра"), self.group)
        self.undo_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Отменить правку трека"), self.group)
        self.redo_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Повторить правку трека"), self.group)
        self.merge_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Объединить идентичности"), self.group)
        self.reassign_track_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Изменить ID трека"), self.group)
        self.clear_active_run_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Скрыть активный запуск"), self.group)
        self.open_stabilization_evidence_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Открыть T7 Stabilization evidence"),
            self.group,
        )
        self.open_stabilization_evidence_btn.setEnabled(False)
        self.export_json_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Экспорт JSON"), self.group)
        self.export_preview_btn = QPushButton(QCoreApplication.translate("VideoCvWorkspace", "Экспорт видео с разметкой"), self.group)
        self.progress = QProgressBar(self.group)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.status_label = QLabel(
            QCoreApplication.translate("VideoCvWorkspace", "Готово к анализу"),
            self.group,
        )
        self.status_label.setWordWrap(True)
        self.prepare_track_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Подготовить применение трека"),
            self.group,
        )
        self.apply_track_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Применить трек в разметку"),
            self.group,
        )
        self.prepare_track_btn.setEnabled(False)
        self.apply_track_btn.setEnabled(False)
        self.set_keyframe_btn = QPushButton(
            QCoreApplication.translate("VideoCvWorkspace", "Задать keyframe из ROI"),
            self.group,
        )
        self.set_keyframe_btn.setEnabled(False)
        for action_button in (
            self.analysis_roi_btn,
            self.exclusion_btn,
            self.clear_exclusions_btn,
            self.clear_analysis_roi_btn,
            self.pin_node_preview_btn,
            self.analyze_btn,
            self.cancel_btn,
            self.restore_params_btn,
            self.rerun_btn,
            self.previous_problem_btn,
            self.next_problem_btn,
            self.retrack_btn,
            self.remove_keyframe_btn,
            self.terminate_track_btn,
            self.split_track_btn,
            self.occluded_btn,
            self.outside_btn,
            self.undo_track_btn,
            self.redo_track_btn,
            self.merge_track_btn,
            self.reassign_track_btn,
            self.clear_active_run_btn,
            self.open_stabilization_evidence_btn,
            self.export_json_btn,
            self.export_preview_btn,
            self.prepare_track_btn,
            self.apply_track_btn,
            self.set_keyframe_btn,
        ):
            _configure_action_button(action_button)
        self._track_apply_plan = None
        self._stabilization_trajectory_cache: dict[str, list[dict]] = {}
        self._export_thread: QThread | None = None
        self._export_worker: _ExportWorker | None = None
        for wrapping_label in (
            self.provider_details_label,
            self.source_label,
            self.status_label,
            self.inspector_label,
            self.node_preview_label,
            self.diagnostics_label,
        ):
            wrapping_label.setMinimumWidth(0)
            wrapping_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
        def header_label(text: str) -> QLabel:
            label = QLabel(text, self.group)
            label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            return label

        header_grid = QGridLayout()
        header_grid.setHorizontalSpacing(8)
        header_grid.setVerticalSpacing(4)
        self._provider_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Провайдер")
        )
        header_grid.addWidget(self._provider_header_label, 0, 0)
        header_grid.addWidget(self.provider_box, 0, 1, 1, 5)
        self._provider_details_header_label = header_label(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Конфигурация выполнения"
            )
        )
        header_grid.addWidget(self._provider_details_header_label, 1, 0)
        header_grid.addWidget(self.provider_details_label, 1, 1, 1, 5)
        self._source_header_label = header_label(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Источник / клип / позиция"
            )
        )
        header_grid.addWidget(self._source_header_label, 2, 0)
        header_grid.addWidget(self.source_label, 2, 1, 1, 5)
        self._scope_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Область запуска")
        )
        header_grid.addWidget(self._scope_header_label, 3, 0)
        header_grid.addWidget(self.scope_box, 3, 1)
        self._direction_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Направление")
        )
        header_grid.addWidget(self._direction_header_label, 3, 2)
        header_grid.addWidget(self.direction_box, 3, 3)
        self._live_backpressure_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Переполнение потока")
        )
        header_grid.addWidget(self._live_backpressure_header_label, 3, 4)
        header_grid.addWidget(self.live_drop_policy_box, 3, 5)
        header_grid.setColumnStretch(1, 3)
        header_grid.setColumnStretch(3, 2)
        header_grid.setColumnStretch(5, 3)
        self._header_grid = header_grid
        workspace_layout.addLayout(header_grid)

        self.workspace_splitter = QSplitter(
            Qt.Orientation.Horizontal, self.group
        )
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setHandleWidth(6)

        self.parameters_column_widget = QWidget(self.workspace_splitter)
        parameters_column = QVBoxLayout(self.parameters_column_widget)
        parameters_column.setContentsMargins(0, 0, 0, 0)
        parameters_column.setSpacing(6)
        parameters_column.addWidget(self.params_group)
        self.sequence_model_setup = SequenceModelSetupCard(panel, self.parameters_column_widget)
        parameters_column.addWidget(self.sequence_model_setup)
        self.camera_calibration_button = QPushButton(self.parameters_column_widget)
        self.camera_calibration_button.setObjectName("sequenceCameraCalibration")
        self.camera_calibration_label = QLabel(self.parameters_column_widget)
        self.camera_calibration_label.setWordWrap(True)
        self.clear_camera_profile_button = QPushButton(self.parameters_column_widget)
        self.clear_camera_profile_button.setObjectName("sequenceClearCameraProfile")
        parameters_column.addWidget(self.camera_calibration_button)
        parameters_column.addWidget(self.camera_calibration_label)
        parameters_column.addWidget(self.clear_camera_profile_button)
        from .calibration_profiles import open_sequence_calibration
        self.camera_calibration_button.clicked.connect(lambda: open_sequence_calibration(self))
        self.clear_camera_profile_button.clicked.connect(lambda: self._clear_selected_camera_profile())
        parameters_column.addWidget(self.advanced_group)
        parameters_column.addStretch(1)

        self.operations_column_widget = QWidget(self.workspace_splitter)
        operations_column = QVBoxLayout(self.operations_column_widget)
        operations_column.setContentsMargins(6, 0, 0, 0)
        operations_column.setSpacing(4)

        range_row = QHBoxLayout()
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.addWidget(self.start_spin)
        range_row.addWidget(self.end_spin)
        range_row.addStretch(1)
        range_grid = QGridLayout()
        self._range_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Диапазон кадров")
        )
        range_grid.addWidget(self._range_header_label, 0, 0)
        range_grid.addLayout(range_row, 0, 1)
        range_grid.addWidget(self.range_summary_label, 1, 0, 1, 2)
        range_grid.setColumnStretch(1, 1)
        operations_column.addLayout(range_grid)

        buttons = QGridLayout()
        buttons.addWidget(self.analyze_btn, 0, 0)
        buttons.addWidget(self.cancel_btn, 0, 1)
        buttons.addWidget(self.restore_params_btn, 1, 0, 1, 2)
        buttons.setColumnStretch(2, 1)
        operations_column.addLayout(buttons)
        operations_column.addWidget(self.progress)
        operations_column.addWidget(self.status_label)

        history_row = QHBoxLayout()
        history_row.addWidget(self.run_history_box)
        history_row.addWidget(self.rerun_btn)
        history_grid = QGridLayout()
        self._history_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "История запусков")
        )
        history_grid.addWidget(self._history_header_label, 0, 0)
        history_grid.addLayout(history_row, 0, 1)
        history_grid.setColumnStretch(1, 1)
        operations_column.addLayout(history_grid)

        problem_row = QHBoxLayout()
        problem_row.addWidget(self.previous_problem_btn)
        problem_row.addWidget(self.next_problem_btn)
        problem_row.addStretch(1)
        operations_column.addLayout(problem_row)
        filter_grid = QGridLayout()
        self._track_filter_header_label = header_label(
            QCoreApplication.translate("VideoCvWorkspace", "Фильтр треков")
        )
        filter_grid.addWidget(self._track_filter_header_label, 0, 0)
        filter_grid.addWidget(self.track_filter_input, 0, 1)
        filter_grid.setColumnStretch(1, 1)
        operations_column.addLayout(filter_grid)

        apply_row = QGridLayout()
        apply_row.addWidget(self.prepare_track_btn, 0, 0)
        apply_row.addWidget(self.apply_track_btn, 0, 1)
        apply_row.addWidget(self.set_keyframe_btn, 1, 0)
        apply_row.addWidget(self.retrack_btn, 1, 1)
        apply_row.setColumnStretch(2, 1)
        operations_column.addLayout(apply_row)

        edit_row = QGridLayout()
        for index, button in enumerate((
            self.remove_keyframe_btn, self.terminate_track_btn, self.split_track_btn,
            self.occluded_btn, self.outside_btn, self.undo_track_btn, self.redo_track_btn,
        )):
            edit_row.addWidget(button, index // 2, index % 2)
        edit_row.setColumnStretch(2, 1)
        operations_column.addLayout(edit_row)

        identity_row = QGridLayout()
        identity_row.addWidget(self.merge_track_btn, 0, 0)
        identity_row.addWidget(self.reassign_track_btn, 0, 1)
        identity_row.addWidget(self.clear_active_run_btn, 1, 0, 1, 2)
        identity_row.addWidget(self.open_stabilization_evidence_btn, 2, 0, 1, 2)
        identity_row.setColumnStretch(2, 1)
        operations_column.addLayout(identity_row)

        export_row = QHBoxLayout()
        export_row.addWidget(self.export_json_btn)
        export_row.addWidget(self.export_preview_btn)
        export_row.addStretch(1)
        operations_column.addLayout(export_row)
        operations_column.addStretch(1)

        for column_widget in (
            self.parameters_column_widget,
            self.operations_column_widget,
        ):
            column_widget.setMinimumWidth(0)
            column_widget.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
        self.workspace_splitter.addWidget(self.parameters_column_widget)
        self.workspace_splitter.addWidget(self.inspector_tabs)
        self.workspace_splitter.addWidget(self.operations_column_widget)
        self.workspace_splitter.setStretchFactor(0, 4)
        self.workspace_splitter.setStretchFactor(1, 4)
        self.workspace_splitter.setStretchFactor(2, 6)
        self.workspace_splitter.setSizes([480, 480, 720])
        workspace_layout.addWidget(self.workspace_splitter, 1)
        self.group.setContentLayout(workspace_layout)
        self.group.setExpanded(True)
        root.addWidget(self.group)
        self._populate_providers()
        self._rebuild_params()
        self.refresh_scope()
        self.analyze_btn.clicked.connect(self._start)
        self.provider_box.currentIndexChanged.connect(self._rebuild_params)
        self.provider_box.currentIndexChanged.connect(self._parameters_changed)
        self.start_spin.editingFinished.connect(self._parameters_changed)
        self.end_spin.editingFinished.connect(self._parameters_changed)
        self.analysis_roi_btn.clicked.connect(self._capture_analysis_roi)
        self.exclusion_btn.clicked.connect(self._add_exclusion_mask)
        self.clear_exclusions_btn.clicked.connect(self._clear_exclusion_masks)
        self.clear_analysis_roi_btn.clicked.connect(self._clear_analysis_roi)
        self.scope_box.currentIndexChanged.connect(self._scope_changed)
        self.scope_box.currentIndexChanged.connect(self._parameters_changed)
        self.direction_box.currentIndexChanged.connect(self._parameters_changed)
        self.live_drop_policy_box.currentIndexChanged.connect(self._parameters_changed)
        self.pre_roll_spin.valueChanged.connect(self._parameters_changed)
        self.post_roll_spin.valueChanged.connect(self._parameters_changed)
        self.stride_spin.valueChanged.connect(self._parameters_changed)
        self.processing_scale_box.currentIndexChanged.connect(self._parameters_changed)
        self.cancel_btn.clicked.connect(self._cancel)
        self.restore_params_btn.clicked.connect(self._restore_active_run_params)
        self.rerun_btn.clicked.connect(self._rerun_selected_run)
        self.previous_problem_btn.clicked.connect(lambda: self._navigate_problem(-1))
        self.next_problem_btn.clicked.connect(lambda: self._navigate_problem(1))
        self.track_filter_input.textChanged.connect(self._filter_track_rows)
        self.controller.run_started.connect(self._on_started)
        self.controller.run_finished.connect(self._on_finished)
        self.controller.run_failed.connect(self._on_execution_failed)
        self.controller.run_progress.connect(self._on_progress)
        self.prepare_track_btn.clicked.connect(self._prepare_track_apply)
        self.apply_track_btn.clicked.connect(self._apply_track)
        self.set_keyframe_btn.clicked.connect(self._set_manual_keyframe)
        self.retrack_btn.clicked.connect(self._retrack_from_keyframe)
        self.remove_keyframe_btn.clicked.connect(self._remove_current_keyframe)
        self.terminate_track_btn.clicked.connect(self._terminate_track_here)
        self.split_track_btn.clicked.connect(self._split_track_here)
        self.occluded_btn.clicked.connect(lambda: self._mark_current_track_state("occluded"))
        self.outside_btn.clicked.connect(lambda: self._mark_current_track_state("outside"))
        self.undo_track_btn.clicked.connect(self._undo_track_edit)
        self.redo_track_btn.clicked.connect(self._redo_track_edit)
        self.merge_track_btn.clicked.connect(self._merge_selected_track)
        self.reassign_track_btn.clicked.connect(self._reassign_selected_track)
        self.clear_active_run_btn.clicked.connect(self._clear_active_run)
        self.open_stabilization_evidence_btn.clicked.connect(
            lambda: self._open_stabilization_evidence(pair=True)
        )
        self.stabilized_view_box.currentIndexChanged.connect(
            lambda _index: self._refresh_stabilized_monitor()
        )
        self.show_stabilization_crop_check.toggled.connect(
            lambda _checked: self._refresh_stabilized_monitor()
        )
        self.show_stabilization_crop_check.toggled.connect(
            self._refresh_current_overlay
        )
        self.export_json_btn.clicked.connect(self._export_neutral_json)
        self.export_preview_btn.clicked.connect(self._export_annotated_preview)
        self.motion_layer_check.toggled.connect(self._refresh_current_overlay)
        self.track_layer_check.toggled.connect(self._refresh_current_overlay)
        self.accepted_markup_layer_check.toggled.connect(self._refresh_current_overlay)
        self.detection_layer_check.toggled.connect(self._refresh_current_overlay)
        self.optical_flow_layer_check.toggled.connect(self._refresh_current_overlay)
        self.event_layer_check.toggled.connect(self._refresh_current_overlay)
        self.candidate_layer_check.toggled.connect(self._refresh_current_overlay)
        self.lock_selection_check.toggled.connect(self._refresh_current_overlay)
        self.outline_only_check.toggled.connect(self._refresh_current_overlay)
        self.overlay_opacity_spin.valueChanged.connect(self._refresh_current_overlay)
        self.wipe_spin.valueChanged.connect(self._refresh_current_overlay)
        self.trail_length_spin.valueChanged.connect(self._refresh_current_overlay)
        self.pin_node_preview_btn.toggled.connect(self._pin_node_preview_changed)
        setattr(
            panel,
            "temporal_run_query_service",
            getattr(mw, "temporal_project_run_query_service", None)
            or getattr(
                getattr(mw, "temporal_run_store_service", None),
                "query_service",
                lambda: None,
            )(),
        )
        self._refresh_run_history()
        query = getattr(panel, "temporal_run_query_service", None)
        frame_manager = getattr(getattr(panel, "_capture_model", None), "frame_manager", None)
        self.overlay_service = (
            TemporalOverlayProjectionService(query, frame_manager.timeline_mapping_service)
            if query is not None and frame_manager is not None
            else None
        )
        current_frame_signal = getattr(getattr(panel, "_capture_model", None), "current_frame_changed", None)
        if current_frame_signal is not None and hasattr(current_frame_signal, "connect"):
            current_frame_signal.connect(self.refresh_overlay)
            current_frame_signal.connect(self._on_stabilization_frame_changed)
        frame_added_signal = getattr(getattr(panel, "_capture_model", None), "frame_added", None)
        if frame_added_signal is not None and hasattr(frame_added_signal, "connect"):
            frame_added_signal.connect(self.controller.push_live_frame)
        self._timeline_host = None
        self.bind_timeline_host(getattr(panel, "capture_bar", None))
        interaction_router = getattr(mw, "canvas_interaction_router", None)
        overlay_clicked = getattr(interaction_router, "temporal_overlay_clicked", None)
        if overlay_clicked is not None and hasattr(overlay_clicked, "connect"):
            overlay_clicked.connect(
                lambda track_id, payload, _pane_id: self._canvas_track_clicked(
                    track_id, payload
                )
            )
        else:
            view = getattr(mw, "canvas_view", None)
            overlay_clicked = getattr(view, "temporal_overlay_clicked", None)
            if overlay_clicked is not None and hasattr(overlay_clicked, "connect"):
                overlay_clicked.connect(self._canvas_track_clicked)

    def bind_timeline_host(self, host: object | None) -> None:
        """Observe track clicks on the current Capture-owned timeline only."""

        if host is self._timeline_host:
            return
        old_signal = getattr(self._timeline_host, "track_item_clicked", None)
        if old_signal is not None:
            try:
                old_signal.disconnect(self._timeline_track_clicked)
            except (RuntimeError, TypeError):
                pass
        for name in _RUN_RANGE_TIMELINE_SIGNALS:
            signal = getattr(self._timeline_host, name, None)
            if signal is not None and hasattr(signal, "disconnect"):
                try:
                    signal.disconnect(self.refresh_run_range_summary)
                except (RuntimeError, TypeError):
                    pass
        self._timeline_host = host
        new_signal = getattr(host, "track_item_clicked", None)
        if new_signal is not None:
            new_signal.connect(self._timeline_track_clicked)
        # The active interval and the view filter belong to the timeline; the
        # launch summary only reflects them.
        for name in _RUN_RANGE_TIMELINE_SIGNALS:
            signal = getattr(host, name, None)
            if signal is not None and hasattr(signal, "connect"):
                signal.connect(self.refresh_run_range_summary)
        self.refresh_run_range_summary()

    def retranslate_ui(self) -> None:
        def translate(source: str) -> str:
            return QCoreApplication.translate("VideoCvWorkspace", source)

        self.group.setTitle(translate("Видео CV"))
        self.advanced_group.setTitle(translate("Расширенные настройки запуска"))
        self.params_group.setTitle(translate("Параметры провайдера"))
        self.compare_group.setTitle(translate("Сравнение и слои"))
        from .calibration_profiles import refresh_sequence_calibration_controls
        refresh_sequence_calibration_controls(self)

        for combo, items in (
            (
                self.scope_box,
                (
                    ("offline_range", "Выбранный диапазон"),
                    ("offline_clip", "Текущий клип"),
                    ("offline_timeline", "Весь таймлайн"),
                    ("window_preview", "Окно вокруг playhead"),
                    ("live", "Live поток"),
                ),
            ),
            (
                self.direction_box,
                (("forward", "Вперёд"), ("backward", "Назад")),
            ),
            (
                self.live_drop_policy_box,
                (
                    ("reject", "Ошибка при переполнении"),
                    ("drop_oldest", "Отбрасывать старый кадр"),
                    ("drop_newest", "Отбрасывать новый кадр"),
                ),
            ),
            (
                self.stabilized_view_box,
                (("original", "Original"), ("stabilized", "Stabilized")),
            ),
        ):
            for data, source in items:
                combo.setItemText(combo.findData(data), translate(source))

        for field, source in (
            (self.pre_roll_spin, "Pre-roll, кадров"),
            (self.post_roll_spin, "Post-roll, кадров"),
            (self.stride_spin, "Шаг кадров"),
            (self.processing_scale_box, "Разрешение обработки"),
        ):
            self._advanced_form.labelForField(field).setText(translate(source))
        for field, source in (
            (self.overlay_opacity_spin, "Прозрачность результата"),
            (self.wipe_spin, "Граница wipe"),
            (self.trail_length_spin, "Длина траектории"),
            (self.stabilized_view_box, "UAV monitor"),
        ):
            self._compare_form.labelForField(field).setText(translate(source))

        for checkbox, source in (
            (self.motion_layer_check, "Движение"),
            (self.track_layer_check, "Треки"),
            (self.accepted_markup_layer_check, "Принятая разметка"),
            (self.detection_layer_check, "Детекции"),
            (self.optical_flow_layer_check, "Оптический поток"),
            (self.event_layer_check, "События"),
            (self.candidate_layer_check, "Кандидаты"),
            (self.lock_selection_check, "Показывать только выбранный трек"),
            (self.outline_only_check, "Только контуры"),
            (
                self.show_stabilization_crop_check,
                "Показывать valid crop и треки",
            ),
        ):
            checkbox.setText(translate(source))

        for button, source in (
            (self.analysis_roi_btn, "ROI анализа из текущей области"),
            (self.exclusion_btn, "Добавить исключающую область"),
            (self.clear_exclusions_btn, "Очистить исключения"),
            (self.clear_analysis_roi_btn, "Очистить ROI анализа"),
            (self.cancel_btn, "Отмена"),
            (self.restore_params_btn, "Восстановить параметры запуска"),
            (self.rerun_btn, "Повторить выбранный запуск"),
            (self.previous_problem_btn, "Предыдущая проблема"),
            (self.next_problem_btn, "Следующая проблема"),
            (self.retrack_btn, "Перезапустить трек от keyframe"),
            (self.remove_keyframe_btn, "Удалить keyframe"),
            (self.terminate_track_btn, "Завершить трек здесь"),
            (self.split_track_btn, "Разделить трек здесь"),
            (self.occluded_btn, "Отметить перекрытие"),
            (self.outside_btn, "Отметить вне кадра"),
            (self.undo_track_btn, "Отменить правку трека"),
            (self.redo_track_btn, "Повторить правку трека"),
            (self.merge_track_btn, "Объединить идентичности"),
            (self.reassign_track_btn, "Изменить ID трека"),
            (self.clear_active_run_btn, "Скрыть активный запуск"),
            (
                self.open_stabilization_evidence_btn,
                "Открыть T7 Stabilization evidence",
            ),
            (self.export_json_btn, "Экспорт JSON"),
            (self.export_preview_btn, "Экспорт видео с разметкой"),
            (self.prepare_track_btn, "Подготовить применение трека"),
            (self.apply_track_btn, "Применить трек в разметку"),
            (self.set_keyframe_btn, "Задать keyframe из ROI"),
        ):
            button.setText(translate(source))
        self.pin_node_preview_btn.setText(
            translate(
                "Открепить предпросмотр узла"
                if self.pin_node_preview_btn.isChecked()
                else "Закрепить предпросмотр узла"
            )
        )

        for page, source in (
            (self.inspector_page, "Инспектор"),
            (self.node_preview_page, "Предпросмотр узла"),
            (self.diagnostics_page, "Диагностика"),
            (self.compare_page, "Сравнение"),
        ):
            self.inspector_tabs.setTabText(
                self.inspector_tabs.indexOf(page),
                translate(source),
            )
        for label, source in (
            (self._provider_header_label, "Провайдер"),
            (self._provider_details_header_label, "Конфигурация выполнения"),
            (self._source_header_label, "Источник / клип / позиция"),
            (self._scope_header_label, "Область запуска"),
            (self._direction_header_label, "Направление"),
            (self._live_backpressure_header_label, "Переполнение потока"),
            (self._range_header_label, "Диапазон кадров"),
            (self._history_header_label, "История запусков"),
            (self._track_filter_header_label, "Фильтр треков"),
        ):
            label.setText(translate(source))
        self.track_filter_input.setPlaceholderText(
            translate("Поиск трека по ID, метке или состоянию")
        )

        descriptor = self._current_descriptor()
        for param in tuple(getattr(descriptor, "params", ()) or ()):
            widget = self._param_widgets.get(param.name)
            if widget is not None:
                self.params_form.labelForField(widget).setText(
                    _translated_param_label(param.name, param.label)
                )
                if isinstance(widget, SequenceChoiceControl):
                    widget.retranslate_ui()
        self.sequence_model_setup.retranslate_ui()
        self._refresh_sequence_roi_controls()
        if self.seed_btn is not None:
            self.seed_btn.setText(translate("Использовать текущую ROI"))
        self._retranslate_provider_items()
        self._refresh_provider_details_text()
        self._update_analyze_action_text()
        self.refresh_run_range_summary()
        current_frame = int(
            getattr(
                getattr(self._panel, "_capture_model", None),
                "get_current_frame_number",
                lambda: 0,
            )()
        )
        self._update_source_header(current_frame)

    @property
    def sequence_execution_adapter(self) -> SequenceExecutionAdapter:
        """Shared command port used by the Sequence workspace host."""

        return self._sequence_execution_adapter

    @property
    def sequence_authoring_state(
        self,
    ) -> SequenceAuthoringStateSnapshot | None:
        """Last immutable publication for the active Sequence binding."""

        return self._sequence_authoring_state

    def set_workbench_embedded(self, embedded: bool) -> None:
        """Let an external command footer replace only duplicate transport."""

        visible = not bool(embedded)
        self.analyze_btn.setVisible(visible)
        self.cancel_btn.setVisible(visible)

    def mount_sequence_settings_editor(self, host: QWidget) -> QWidget:
        """Mount the owner-controlled parameter surface in a compact dialog."""

        if self._sequence_authoring_handoff is None:
            raise RuntimeError(
                "Sequence settings require an active typed authoring binding."
            )
        if not isinstance(host, QWidget) or host.layout() is None:
            raise TypeError(
                "Sequence settings host must be a QWidget with a layout."
            )
        current_host = self._sequence_settings_host
        if current_host is not None and current_host is not host:
            self.release_sequence_settings_editor(current_host)
        column = self.parameters_column_widget
        if column.parentWidget() is not host:
            self._sequence_settings_splitter_sizes = list(
                self.workspace_splitter.sizes()
            )
            column.hide()
            column.setParent(host)
            host.layout().addWidget(column)
        self._sequence_settings_host = host
        column.show()
        return column

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_workspace_columns()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_workspace_columns()

    def _fit_workspace_columns(self) -> None:
        """Stack the columns when they cannot stay readable side by side.

        Three columns in a narrow dock clipped button captions on both sides
        and pushed the header past the visible edge. The same widgets are
        re-flowed; no state or ownership changes.
        """
        splitter = self.workspace_splitter
        if not self.isVisible() or splitter.count() != 3:
            # The parameter column may be lent to the sequence settings host.
            return
        minimums = (
            self.parameters_column_widget.minimumSizeHint().width(),
            VIDEO_CV_INSPECTOR_MIN_WIDTH,
            self.operations_column_widget.minimumSizeHint().width(),
        )
        needed = sum(minimums) + 2 * splitter.handleWidth()
        orientation = (
            Qt.Orientation.Horizontal
            if splitter.width() >= needed
            else Qt.Orientation.Vertical
        )
        if splitter.orientation() != orientation:
            stacked = orientation == Qt.Orientation.Vertical
            splitter.setOrientation(orientation)
            self.inspector_tabs.setMinimumHeight(
                VIDEO_CV_INSPECTOR_STACKED_MIN_HEIGHT if stacked else 0
            )
            # The third header pair gets its own row in the stacked layout.
            grid = self._header_grid
            for widget in (
                self._live_backpressure_header_label,
                self.live_drop_policy_box,
            ):
                grid.removeWidget(widget)
            if stacked:
                grid.addWidget(self._live_backpressure_header_label, 4, 0)
                grid.addWidget(self.live_drop_policy_box, 4, 1, 1, 5)
            else:
                grid.addWidget(self._live_backpressure_header_label, 3, 4)
                grid.addWidget(self.live_drop_policy_box, 3, 5)
            self._apply_column_stretch()
            if stacked:
                # Start from content heights, not from the former widths.
                splitter.setSizes([
                    self.parameters_column_widget.sizeHint().height(),
                    VIDEO_CV_INSPECTOR_STACKED_MIN_HEIGHT,
                    self.operations_column_widget.sizeHint().height(),
                ])
            self.updateGeometry()
        if orientation == Qt.Orientation.Horizontal:
            sizes = splitter.sizes()
            if any(size < minimum for size, minimum in zip(sizes, minimums)):
                # Stretch factors alone may starve a column below its content.
                extra = max(0, sum(sizes) - sum(minimums))
                splitter.setSizes([
                    minimum + extra * weight // 14
                    for minimum, weight in zip(minimums, (4, 4, 6))
                ])

    def _apply_column_stretch(self) -> None:
        splitter = self.workspace_splitter
        if splitter.count() != 3:
            return
        if splitter.orientation() == Qt.Orientation.Vertical:
            # Spare height belongs to the inspector, not to blank space under
            # the parameter form.
            factors = (0, 1, 0)
        else:
            factors = (4, 4, 6)
        for index, factor in enumerate(factors):
            splitter.setStretchFactor(index, factor)

    def release_sequence_settings_editor(self, host: QWidget) -> None:
        """Return the parameter surface to the full Video CV workspace."""

        if self._sequence_settings_host is not host:
            return
        column = self.parameters_column_widget
        layout = host.layout() if isinstance(host, QWidget) else None
        if layout is not None:
            layout.removeWidget(column)
        column.hide()
        column.setParent(self.workspace_splitter)
        self.workspace_splitter.insertWidget(0, column)
        self.workspace_splitter.setStretchFactor(0, 4)
        self.workspace_splitter.setStretchFactor(1, 4)
        self.workspace_splitter.setStretchFactor(2, 6)
        if len(self._sequence_settings_splitter_sizes) == 3:
            self.workspace_splitter.setSizes(
                self._sequence_settings_splitter_sizes
            )
        self._sequence_settings_host = None
        self._sequence_settings_splitter_sizes = []
        column.show()
        self._apply_column_stretch()
        self._fit_workspace_columns()

    def sequence_settings_direction_options(
        self,
    ) -> tuple[tuple[str, str], ...]:
        """Expose bounded direction choices without exposing mutable widgets."""

        return tuple(
            (
                str(self.direction_box.itemText(index)),
                str(self.direction_box.itemData(index) or ""),
            )
            for index in range(self.direction_box.count())
        )

    def sequence_settings_direction(self) -> str:
        return str(self.direction_box.currentData() or "")

    def set_sequence_settings_direction(self, direction: str) -> None:
        normalized = str(direction or "").strip()
        index = self.direction_box.findData(normalized)
        if index < 0:
            raise ValueError(
                f"Unsupported Sequence processing direction: {normalized!r}."
            )
        self.direction_box.setCurrentIndex(index)

    def sequence_configuration(self) -> dict:
        """Exact owner-controlled values for preview, apply and Undo receipts."""
        from .sequence_parameters import configuration_snapshot
        return configuration_snapshot(self)

    def sequence_parameter_contract(self) -> dict:
        from .sequence_parameters import parameter_contract
        return parameter_contract(self)

    def sequence_parameter_widget(self, name):
        """Finite presentation port; parameter state remains owned by CV."""
        if name == "seed_bbox":
            descriptor = self._current_descriptor()
            return self.seed_label if descriptor is not None and descriptor.requires_seed_bbox else None
        return self._param_widgets.get(name)

    def configure_sequence(self, **changes) -> SequenceAuthoringStateSnapshot:
        from .sequence_parameters import configure_sequence
        return configure_sequence(self, **changes)

    def validate_sequence_configuration(self, **changes) -> dict:
        from .sequence_parameters import validate_sequence_configuration
        return validate_sequence_configuration(self, **changes)

    def _sequence_capability_plan(
        self,
        handoff: PreparedSequenceCVAuthoring,
        params: dict,
    ) -> dict:
        request = handoff.request
        registry = self.controller.provider_registry
        artifact = handoff.authored_artifact
        issues: list[str] = []
        parameter_validation_error = ""
        provider_contract: dict = {}
        current_provider_id = str(
            self.provider_box.currentData() or ""
        )
        if current_provider_id != request.provider_id:
            issues.append("sequence_provider_binding_changed")
        if self._sequence_seed_frame_ref and artifact is None and "seed_bbox" in params:
            entries = handoff.input_snapshot.entries
            first = entries[-1] if self.sequence_settings_direction() == "backward" else entries[0]
            if first.source_frame_ref.to_dict() != self._sequence_seed_frame_ref:
                issues.append("sequence_seed_source_frame_changed")
        if artifact is not None:
            if (
                artifact.artifact_ref != request.authored_artifact_ref
                or artifact.artifact_ref != request.provider_id
                or not artifact.compiled_plan_digest
            ):
                issues.append("sequence_named_artifact_identity_mismatch")
            if params:
                issues.append("sequence_named_artifact_params_mismatch")
            if (
                artifact.spec_kind == "method_graph"
                and artifact.execution_family != "temporal"
            ):
                issues.append(
                    "sequence_named_frame_graph_unsupported"
                )
            try:
                if artifact.spec_kind == "linear_pipeline":
                    from screen_selector.cv.pipeline.models import (
                        deserialize_pipeline_spec_strict,
                    )
                    from screen_selector.cv.temporal.contracts import (
                        TemporalExecutionContext,
                    )
                    from screen_selector.cv.temporal.processors.frame_pipeline import (
                        FramePipelineTemporalProcessor,
                    )

                    processor = FramePipelineTemporalProcessor(
                        deserialize_pipeline_spec_strict(artifact.spec)
                    )
                    processor.open(
                        TemporalExecutionContext(
                            "sequence_named_artifact_preflight",
                            {},
                        )
                    )
                    processor.close("preflight")
                elif artifact.execution_family == "temporal":
                    from screen_selector.cv.pipeline.method_graph_ui.models import (
                        deserialize_graph_spec_strict,
                    )
                    from screen_selector.cv.temporal.graph import (
                        validate_temporal_graph,
                    )

                    authored_graph = deserialize_graph_spec_strict(artifact.spec)
                    from .sequence_parameters import validate_graph_seed_bindings
                    validate_graph_seed_bindings(authored_graph, handoff.input_snapshot,
                                                 {"project_ref": request.project_ref, "project_revision": request.project_revision,
                                                  "timeline_id": request.timeline_id, "timeline_revision": request.timeline_revision},
                                                 self.sequence_settings_direction())
                    graph = temporal_graph_from_method_flow(authored_graph)
                    graph_issues = validate_temporal_graph(
                        graph,
                        registry,
                        scope="offline_range",
                    )
                    issues.extend(
                        str(item.code or "")
                        for item in graph_issues
                        if str(item.code or "")
                    )
            except Exception as exc:
                issues.append(
                    "sequence_named_artifact_preflight_failed"
                )
                parameter_validation_error = (
                    f"{type(exc).__name__}: {exc}"
                )
        else:
            descriptor = next(
                (
                    item
                    for item in (
                        registry.descriptors()
                        if registry is not None
                        else ()
                    )
                    if str(getattr(item, "provider_id", "") or "")
                    == request.provider_id
                ),
                None,
            )
            if descriptor is None:
                issues.append("sequence_provider_unavailable")
            else:
                provider_contract = descriptor.capability.to_dict()
                descriptor_method_id = str(
                    getattr(descriptor, "method_id", "") or ""
                )
                if (
                    descriptor_method_id
                    and descriptor_method_id != request.method_id
                ):
                    issues.append("sequence_method_binding_changed")
                try:
                    descriptor.capability.validate_request(
                        params=params,
                        gap_policy=(
                            descriptor.capability.default_gap_policy
                        ),
                        direction=str(
                            self.direction_box.currentData() or "forward"
                        ),
                        scope="offline_range",
                    )
                except Exception as exc:
                    issue_code = str(
                        getattr(
                            exc,
                            "issue_code",
                            "sequence_provider_capability_unavailable",
                        )
                    )
                    issues.append(issue_code)
                    if not parameter_validation_error:
                        parameter_validation_error = (
                            f"{type(exc).__name__}: {exc}"
                        )
                normalizer = getattr(registry, "normalize_params", None)
                if descriptor.available and callable(normalizer):
                    try:
                        normalizer(request.provider_id, params)
                    except (TypeError, ValueError) as exc:
                        issues.append(
                            "sequence_provider_params_invalid"
                        )
                        parameter_validation_error = (
                            f"{type(exc).__name__}: {exc}"
                        )
                    except Exception as exc:
                        issues.append(
                            "sequence_provider_param_validation_failed"
                        )
                        parameter_validation_error = (
                            f"{type(exc).__name__}: {exc}"
                        )

        current_scope = str(
            self.scope_box.currentData() or "offline_range"
        )
        if current_scope != "offline_range":
            issues.append("sequence_scope_binding_changed")
        if self.pre_roll_spin.value() or self.post_roll_spin.value():
            issues.append("sequence_pre_post_roll_contract_unavailable")
        if self._selection_context_stale:
            issues.append("sequence_selection_context_stale")
        if (
            request.input_pattern is SequenceInputPattern.FRAME_PAIR
            and len(handoff.input_snapshot.entries) < 2
        ):
            issues.append("sequence_frame_pair_requires_two_frames")
        unsupported_pattern_issue = (
            SEQUENCE_UNAVAILABLE_INPUT_PATTERN_ISSUES.get(
                request.input_pattern
            )
        )
        if unsupported_pattern_issue:
            issues.append(unsupported_pattern_issue)

        issues = list(dict.fromkeys(issues))
        stale_codes = {
            "sequence_provider_binding_changed",
            "sequence_method_binding_changed",
            "sequence_scope_binding_changed",
            "sequence_selection_context_stale",
            "sequence_seed_source_frame_changed",
        }
        return {
            "ready": not issues,
            "reason_code": issues[0] if issues else "",
            "issue_codes": tuple(issues),
            "parameter_validation_error": parameter_validation_error,
            "stale": any(item in stale_codes for item in issues),
            "supported_input_patterns": tuple(
                item.value
                for item in SEQUENCE_BOUNDED_EXECUTABLE_INPUT_PATTERNS
            ),
            "supported_scopes": SEQUENCE_EXECUTABLE_SCOPES,
            "supported_directions": tuple(
                provider_contract.get(
                    "supported_directions",
                    ("forward", "backward"),
                )
            ),
            "supported_gap_policies": tuple(
                provider_contract.get(
                    "supported_gap_policies",
                    SEQUENCE_EXECUTABLE_GAP_POLICIES,
                )
            ),
            "provider_contract": provider_contract,
            "supported_execution_targets": tuple(
                item.value for item in SEQUENCE_EXECUTABLE_TARGETS
            ),
            "preview_ready": False,
            "retry_ready": False,
        }

    def _publish_sequence_authoring_state(
        self,
    ) -> SequenceAuthoringStateSnapshot | None:
        handoff = self._sequence_authoring_handoff
        if handoff is None:
            return None
        params = self._authored_params_snapshot()
        capability_plan = self._sequence_capability_plan(
            handoff,
            params,
        )
        artifact = handoff.authored_artifact
        self._sequence_authoring_state_revision += 1
        provider_contract = dict(
            capability_plan.get("provider_contract") or {}
        )
        supported_gap_policies = tuple(
            provider_contract.get("supported_gap_policies") or ("reset",)
        )
        state = build_sequence_authoring_state(
            handoff.request,
            handoff.input_snapshot,
            authoring_revision=self._sequence_authoring_state_revision,
            parameter_revision=self._parameter_revision,
            params=params,
            capability_plan=capability_plan,
            input_snapshot_digest=handoff.input_snapshot_digest,
            execution_scope=str(
                self.scope_box.currentData() or "offline_range"
            ),
            gap_policy=str(supported_gap_policies[0]),
            direction=str(
                self.direction_box.currentData() or "forward"
            ),
            stride=self.stride_spin.value(),
            processing_scale=float(
                self.processing_scale_box.currentData() or 1.0
            ),
            pre_roll_frames=self.pre_roll_spin.value(),
            post_roll_frames=self.post_roll_spin.value(),
            live_drop_policy=str(
                self.live_drop_policy_box.currentData() or "reject"
            ),
            compiled_plan_digest=(
                artifact.compiled_plan_digest
                if artifact is not None
                else ""
            ),
            execution_definition=(
                artifact.to_execution_definition()
                if artifact is not None
                else {}
            ),
        )
        self._sequence_authoring_state = state
        self.sequence_authoring_state_changed.emit(state)
        return state

    @Slot(bool)
    def _set_advanced_expanded(self, expanded: bool) -> None:
        for field in getattr(self, "_advanced_fields", ()):
            field.setVisible(bool(expanded))
            label = self._advanced_form.labelForField(field)
            if label is not None:
                label.setVisible(bool(expanded))
        collapsed_height = self.advanced_group.fontMetrics().height() + 22
        self.advanced_group.setMaximumHeight(
            16_777_215 if expanded else collapsed_height
        )
        self.advanced_group.updateGeometry()

    def _populate_providers(self) -> None:
        registry = self.controller.provider_registry
        if registry is None:
            self.analyze_btn.setEnabled(False)
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Сервисы Video CV не подключены"
                )
            )
            return
        for descriptor in registry.descriptors():
            label = descriptor.display_name
            if not bool(getattr(descriptor, "available", True)):
                label = QCoreApplication.translate(
                    "VideoCvWorkspace", "{name} — недоступен"
                ).format(name=label)
            self.provider_box.addItem(label, descriptor.provider_id)
            index = self.provider_box.count() - 1
            if not bool(getattr(descriptor, "available", True)):
                set_combo_item_enabled(
                    self.provider_box, index, bool(getattr(descriptor, "model_adapter_id", ""))
                )
                reason = str(getattr(descriptor, "unavailable_reason", "") or "")
                repair = str(getattr(descriptor, "repair_action", "") or "")
                self.provider_box.setItemData(
                    index,
                    QCoreApplication.translate(
                        "VideoCvWorkspace", "Причина: {reason}\nИсправление: {repair}"
                    ).format(reason=reason, repair=repair or "—"),
                    Qt.ItemDataRole.ToolTipRole,
                )
        self.provider_box.addItem(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Настроенный граф обработки"
            ),
            TEMPORAL_GRAPH_PROVIDER_ID,
        )

    def refresh_from_panel(self) -> None:
        """Rebind mode-owned temporal providers after an application-mode change."""
        builder = self._provider_registry_builder
        if not callable(builder):
            return
        mode = cv_app_mode_for_panel(self._panel, context="VideoCvWorkspace")
        if mode is None or mode == self._provider_registry_mode:
            return
        if self.controller.is_running:
            raise RuntimeError("Cannot change temporal providers while a run is active.")
        registry = builder(mode)
        current_provider_id = str(self.provider_box.currentData() or "")
        self.controller.provider_registry = registry
        self._provider_registry_mode = mode
        mw = getattr(self._panel, "mw", None)
        if mw is not None:
            setattr(mw, "temporal_provider_registry", registry)
            artifact_adapter = getattr(mw, "sequence_named_artifact_adapter", None)
            if artifact_adapter is not None:
                artifact_adapter.bind_provider_registry(registry)
        self.provider_box.blockSignals(True)
        try:
            clear_standard_combo_items(self.provider_box)
            self._populate_providers()
            restored_index = self.provider_box.findData(current_provider_id)
            if current_provider_id and restored_index < 0:
                self.provider_box.addItem("", current_provider_id)
                restored_index = self.provider_box.count() - 1
                set_combo_item_enabled(self.provider_box, restored_index, False)
            self.provider_box.setCurrentIndex(restored_index)
            self._retranslate_provider_items()
        finally:
            self.provider_box.blockSignals(False)
        # Catalog projection does not author a new provider or parameter form.
        # Keeping the widgets also retains seed/ROI state during rollback.
        self._refresh_provider_details_text()
        self._refresh_sequence_model_setup()
        self._scope_changed()

    def _current_descriptor(self):
        registry = self.controller.provider_registry
        provider_id = str(self.provider_box.currentData() or "")
        if registry is None:
            return None
        return next(
            (item for item in registry.descriptors() if item.provider_id == provider_id),
            None,
        )

    def _retranslate_provider_items(self) -> None:
        registry = self.controller.provider_registry
        if registry is not None:
            for descriptor in registry.descriptors():
                index = self.provider_box.findData(descriptor.provider_id)
                if index < 0:
                    continue
                label = descriptor.display_name
                available = bool(getattr(descriptor, "available", True))
                if not available:
                    label = QCoreApplication.translate(
                        "VideoCvWorkspace", "{name} — недоступен"
                    ).format(name=label)
                self.provider_box.setItemText(index, label)
                set_combo_item_enabled(
                    self.provider_box, index,
                    available or bool(getattr(descriptor, "model_adapter_id", "")),
                )
                tooltip = ""
                if not available:
                    reason = str(
                        getattr(descriptor, "unavailable_reason", "") or ""
                    )
                    repair = str(getattr(descriptor, "repair_action", "") or "")
                    tooltip = QCoreApplication.translate(
                        "VideoCvWorkspace",
                        "Причина: {reason}\nИсправление: {repair}",
                    ).format(reason=reason, repair=repair or "—")
                self.provider_box.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)
        graph_index = self.provider_box.findData(TEMPORAL_GRAPH_PROVIDER_ID)
        if graph_index >= 0:
            self.provider_box.setItemText(
                graph_index,
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Настроенный граф обработки"
                ),
            )
        provider_id = str(self.provider_box.currentData() or "")
        if provider_id and provider_id != TEMPORAL_GRAPH_PROVIDER_ID and self._current_descriptor() is None:
            index = self.provider_box.currentIndex()
            self.provider_box.setItemText(index, QCoreApplication.translate(
                "VideoCvWorkspace", "{provider} — недоступен в текущем режиме"
            ).format(provider=provider_id))
            self.provider_box.setItemData(index, QCoreApplication.translate(
                "VideoCvWorkspace", "Выбранный провайдер и параметры сохранены. Вернитесь в совместимый режим или явно выберите другой провайдер."
            ), Qt.ItemDataRole.ToolTipRole)

    def _refresh_provider_details_text(self) -> None:
        descriptor = self._current_descriptor()
        provider_id = str(self.provider_box.currentData() or "")
        if provider_id == TEMPORAL_GRAPH_PROVIDER_ID:
            self.provider_details_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "Temporal-граф из редактора методов; scope и источник связываются при запуске.",
                )
            )
        elif descriptor is None:
            self.provider_details_label.setText(QCoreApplication.translate(
                "VideoCvWorkspace", "Выбранный провайдер недоступен в текущем режиме; параметры сохранены."
            ) if provider_id else "")
        else:
            self.provider_details_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "Method {method} → algorithm {algorithm} → implementation {implementation} {version} → {runtime}/{target}",
                ).format(
                    method=str(
                        getattr(descriptor, "method_id", "")
                        or descriptor.provider_id
                    ),
                    algorithm=str(
                        getattr(descriptor, "algorithm_id", "")
                        or descriptor.provider_id
                    ),
                    implementation=str(
                        getattr(descriptor, "implementation_id", "")
                        or descriptor.provider_id
                    ),
                    version=str(
                        getattr(descriptor, "implementation_version", "") or ""
                    ),
                    runtime=str(getattr(descriptor, "runtime_id", "") or "python"),
                    target=str(getattr(descriptor, "target", "") or "cpu"),
                )
            )

    @Slot()
    def _rebuild_params(self) -> None:
        for widget in tuple(self._param_widgets.values()):
            self.params_form.removeRow(widget)
        if self.seed_label is not None:
            self.params_form.removeRow(self.seed_label)
        self._param_widgets.clear()
        descriptor = self._current_descriptor()
        self._refresh_provider_details_text()
        for param in tuple(getattr(descriptor, "params", ()) or ()):
            if param.kind == "bool":
                widget = QCheckBox(self.params_group)
                widget.setChecked(bool(param.default))
                widget.toggled.connect(self._parameters_changed)
            elif param.kind == "choice":
                widget = SequenceChoiceControl(param, self.params_group)
                widget.currentIndexChanged.connect(self._parameters_changed)
            else:
                widget = NumericParamControl(param, param.default, self.params_group)
                widget.valueCommitted.connect(self._parameters_changed)
            widget.setObjectName(f"sequence_parameter_{param.name}")
            self._param_widgets[param.name] = widget
            self.params_form.addRow(_translated_param_label(param.name, param.label), widget)
        if bool(getattr(descriptor, "requires_seed_bbox", False)):
            self.seed_btn = QPushButton(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Использовать текущую ROI"
                ),
                self.params_group,
            )
            _configure_action_button(self.seed_btn)
            self.seed_label = QLabel(
                QCoreApplication.translate("VideoCvWorkspace", "ROI не выбрана"),
                self.params_group,
            )
            self.seed_btn.clicked.connect(self._capture_seed_bbox)
            self.params_form.addRow(self.seed_btn, self.seed_label)
        else:
            self.seed_btn = None
            self.seed_label = None
        self.params_group.setVisible(True)
        if bool(getattr(descriptor, "requires_seed_bbox", False)):
            self.params_group.setVisible(True)
        self._refresh_sequence_model_setup()

    def _refresh_sequence_model_setup(self) -> None:
        self._refresh_sequence_roi_controls()
        self.sequence_model_setup.bind_selection(
            self._current_descriptor(), self._authored_params_snapshot(),
            getattr(self.controller.provider_registry, "sequence_model_environment", None),
        )
        from .calibration_profiles import refresh_sequence_calibration_controls
        refresh_sequence_calibration_controls(self)

    def _clear_selected_camera_profile(self):
        from .calibration_profiles import set_sequence_camera_profile
        try:
            set_sequence_camera_profile(self, None)
        except (ValueError, RuntimeError) as exc:
            self.status_label.setText(str(exc))

    def _refresh_sequence_roi_controls(self) -> None:
        descriptor = self._current_descriptor()
        model_selected = bool(getattr(descriptor, "model_adapter_id", ""))
        self.analysis_roi_btn.setEnabled(not model_selected)
        self.exclusion_btn.setEnabled(not model_selected)
        if model_selected:
            explanation = QCoreApplication.translate("VideoCvWorkspace",
                "Модель обрабатывает полный кадр; ROI анализа и исключающие области не поддерживаются. "
                "Для SAM начальная ROI задаёт объект на первом кадре. Очистите ранее выбранные области перед запуском.")
        else:
            explanation = ""
        self.analysis_roi_btn.setToolTip(explanation)
        self.exclusion_btn.setToolTip(explanation)
        self.clear_analysis_roi_btn.setEnabled(self._analysis_roi is not None)
        self.clear_exclusions_btn.setEnabled(bool(self._exclusion_masks))

    @Slot()
    def _capture_seed_bbox(self) -> None:
        self._sequence_seed_frame_ref = {}
        self._sequence_seed_source_size = []
        rect = getattr(self._panel, "last_roi_rect", None)
        if rect is None:
            self._seed_bbox = None
            if self.seed_label is not None:
                self.seed_label.setText(
                    QCoreApplication.translate("VideoCvWorkspace", "ROI не выбрана")
                )
            self._parameters_changed()
            return
        bbox = [float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height())]
        if bbox[2] <= 1 or bbox[3] <= 1:
            raise ValueError("Selected ROI must have width and height > 1.")
        self._seed_bbox = bbox
        self._seed_context_key = self._current_selection_context_key()
        self._selection_context_stale = False
        if self.seed_label is not None:
            self.seed_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "ROI: {x:.0f}, {y:.0f}, {w:.0f}×{h:.0f}"
            ).format(x=bbox[0], y=bbox[1], w=bbox[2], h=bbox[3])
            )
        self._parameters_changed()

    def effective_params(self) -> dict:
        self._require_current_selection_context()
        params = self._authored_params_snapshot()
        descriptor = self._current_descriptor()
        if (
            bool(getattr(descriptor, "requires_seed_bbox", False))
            and "seed_bbox" not in params
        ):
            raise ValueError("The selected tracker requires a seed ROI.")
        return params

    def _authored_params_snapshot(self) -> dict:
        """Read owner-controlled parameter models for one typed publication."""

        params = {}
        for name, widget in self._param_widgets.items():
            if isinstance(widget, QCheckBox):
                params[name] = widget.isChecked()
            else:
                params[name] = widget.value()
        descriptor = self._current_descriptor()
        if (getattr(descriptor, "provider_id", "") == "uav_calibrated_monocular_visual_odometry_opencv"
                and getattr(self, "_sequence_camera_profile", None) is not None):
            from copy import deepcopy
            from .calibration_profiles import profile_optical_parameters
            params["camera_profile"] = deepcopy(self._sequence_camera_profile)
            params["calibration_sources"] = deepcopy(self._sequence_calibration_sources)
            params.update(profile_optical_parameters(self._sequence_camera_profile))
        if (
            bool(getattr(descriptor, "requires_seed_bbox", False))
            and self._seed_bbox is not None
        ):
            params["seed_bbox"] = list(self._seed_bbox)
            params["track_id"] = "track_1"
        if self._analysis_roi is not None:
            params["analysis_roi"] = list(self._analysis_roi)
        if self._exclusion_masks:
            params["exclusion_masks"] = [list(item) for item in self._exclusion_masks]
        return params

    def _current_roi_bbox(self) -> list[float]:
        rect = getattr(self._panel, "last_roi_rect", None)
        if rect is None or rect.width() <= 1 or rect.height() <= 1:
            raise ValueError("Select a valid ROI first.")
        return [float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height())]

    @Slot()
    def _capture_analysis_roi(self) -> None:
        try:
            self._analysis_roi = self._current_roi_bbox()
            self._analysis_roi_context_key = self._current_selection_context_key()
            self._selection_context_stale = False
            self._parameters_changed()
            self.status_label.setText(
                QCoreApplication.translate("VideoCvWorkspace", "ROI анализа сохранена")
            )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _clear_analysis_roi(self) -> None:
        self._analysis_roi = None
        self._analysis_roi_context_key = ""
        self._parameters_changed()

    @Slot()
    def _add_exclusion_mask(self) -> None:
        try:
            self._exclusion_masks.append(self._current_roi_bbox())
            self._exclusion_context_keys.append(
                self._current_selection_context_key()
            )
            self._selection_context_stale = False
            self._parameters_changed()
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Исключающих областей: {count}"
                ).format(count=len(self._exclusion_masks))
            )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _clear_exclusion_masks(self) -> None:
        self._exclusion_masks.clear()
        self._exclusion_context_keys.clear()
        self._parameters_changed()

    def _current_selection_context_key(self) -> str:
        getter = getattr(self._panel, "current_selection_context_token", None)
        if not callable(getter):
            raise RuntimeError("CV panel does not provide selection context identity.")
        return str(getter().stable_key)

    def _require_current_selection_context(self) -> None:
        current = self._current_selection_context_key()
        bound = [
            value
            for value in (
                self._seed_context_key,
                self._analysis_roi_context_key,
                *self._exclusion_context_keys,
            )
            if value
        ]
        if self._selection_context_stale or any(value != current for value in bound):
            raise RuntimeError(
                QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "ROI, seed или маски Video CV относятся к предыдущей рамке или кадру. Обновите их перед запуском.",
                )
            )

    def handle_selection_context_changed(
        self,
        *,
        refresh: bool,
        reason: str = "geometry_changed",
    ) -> None:
        if refresh or reason in {"project_changed", "timeline_changed"}:
            self._invalidate_editor_result()
        if reason == "timeline_changed":
            if (
                self.controller.is_running
                and self.controller.active_owner_id
                == "sequence_workspace"
            ):
                try:
                    self.controller.cancel_owned(
                        "sequence_workspace"
                    )
                except RuntimeError:
                    pass
            self._sequence_authoring_handoff = None
            self._sequence_authoring_state = None
            self._update_analyze_action_text()
        if refresh:
            if reason == "project_changed":
                if self.controller.is_running:
                    try:
                        self.controller.cancel()
                    except RuntimeError:
                        pass
                self._sequence_authoring_handoff = None
                self._sequence_authoring_state = None
                self._update_analyze_action_text()
            self._seed_bbox = None
            self._sequence_seed_frame_ref = None
            self._sequence_seed_source_size = None
            self._analysis_roi = None
            self._exclusion_masks.clear()
            self._seed_context_key = ""
            self._analysis_roi_context_key = ""
            self._exclusion_context_keys.clear()
            self._selection_context_stale = False
            if self.seed_label is not None:
                self.seed_label.setText(
                    QCoreApplication.translate("VideoCvWorkspace", "ROI не выбрана")
                )
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "Контекст изменён: ROI, seed и маски сброшены.",
                )
            )
            return
        if any(
            (
                self._seed_bbox is not None,
                self._analysis_roi is not None,
                bool(self._exclusion_masks),
            )
        ):
            self._selection_context_stale = True
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "Контекст Video CV устарел ({reason}). Обновите ROI, seed и маски.",
                ).format(reason=reason)
            )

    def _editor_context_key(self) -> str:
        binding_provider = self.controller.project_context_provider
        binding = binding_provider() if callable(binding_provider) else None
        if binding is not None and not isinstance(binding, TemporalProjectBinding):
            raise RuntimeError(self.tr("Привязка проекта Video CV некорректна."))
        timeline, source_generation = self.controller._read_current_capture_identity()
        return self.controller._execution_context_key(binding, timeline, source_generation)

    def _editor_controls_snapshot(self) -> dict:
        values = {
            "provider_id": str(self.provider_box.currentData() or ""),
            "params": self._authored_params_snapshot(),
            "scope": str(self.scope_box.currentData() or ""),
            "direction": str(self.direction_box.currentData() or ""),
            "stride": self.stride_spin.value(),
            "processing_scale": self.processing_scale_box.currentData(),
            "pre_roll_frames": self.pre_roll_spin.value(),
            "post_roll_frames": self.post_roll_spin.value(),
            "range": [self.start_spin.value(), self.end_spin.value()],
        }
        if values["provider_id"] == TEMPORAL_GRAPH_PROVIDER_ID:
            from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

            values["graph"] = serialize_graph_spec(self._panel.pipeline_editor.get_graph_spec())
        return values

    def _capture_editor_run_binding(self, run_id: str) -> _EditorRunBinding:
        return _EditorRunBinding(
            run_id, self._editor_generation, self._parameter_revision,
            self._editor_context_key(),
            json.dumps(self._editor_controls_snapshot(), sort_keys=True, allow_nan=False),
        )

    def _run_configuration_matches_editor(self, config: dict) -> bool:
        current = self._editor_controls_snapshot()
        processor_id = str(config.get("processor_id") or "")
        if current["provider_id"] == TEMPORAL_GRAPH_PROVIDER_ID:
            definition = dict(config.get("execution_definition") or {})
            if not processor_id.startswith("temporal_graph:") or current["graph"] != definition.get("graph"):
                return False
        elif processor_id != current["provider_id"]:
            return False
        return all(config.get(key) == current[key] for key in (
            "params", "scope", "direction", "stride", "processing_scale",
            "pre_roll_frames", "post_roll_frames",
        )) and config.get("parameter_revision") == self._parameter_revision

    def _stored_run_context_is_current(self, run_id: str) -> bool:
        known_context = self._run_capture_contexts.get(run_id)
        if known_context is not None and known_context != self._editor_context_key():
            return False
        if not self._temporal_run_matches_current_context(run_id):
            return False
        query = self._panel.temporal_run_query_service
        snapshot = query.get_run_input_snapshot(run_id)
        provider = self.controller.project_context_provider
        binding = provider() if callable(provider) else None
        return isinstance(binding, TemporalProjectBinding) and (
            snapshot.get("project_ref") == binding.project_ref
            and snapshot.get("project_generation") == binding.project_generation
            and query.get_run_config(run_id).get("project_binding") == binding.to_dict()
        )

    def _editor_result_is_current(self, run_id: str) -> bool:
        """Check the current UI projection without changing historical validity."""
        binding = self._current_editor_run
        if not run_id or binding is None or binding.run_id != run_id:
            return False
        if str(getattr(self._panel, "active_temporal_run_id", "") or "") != run_id:
            return False
        try:
            if binding != self._capture_editor_run_binding(run_id):
                return False
            query = self._panel.temporal_run_query_service
            record = query.get_run(run_id)
            return (
                record.status.value == "completed" and not record.stale
                and self._stored_run_context_is_current(run_id)
                and self._run_configuration_matches_editor(query.get_run_config(run_id))
            )
        except (AttributeError, LookupError, RuntimeError, ValueError, TypeError, OSError):
            return False

    def _require_current_editor_result(self, run_id: str) -> None:
        if not self._editor_result_is_current(run_id):
            raise RuntimeError(self.tr(
                "Результат не соответствует текущим параметрам или контексту. "
                "Восстановите параметры запуска либо выполните новый анализ."
            ))

    def _reset_current_result_actions(self) -> None:
        self._track_apply_plan = None
        self._track_apply_editor_binding = None
        for control in (self.prepare_track_btn, self.apply_track_btn,
                        self.open_stabilization_evidence_btn, self.stabilized_view_box,
                        self.show_stabilization_crop_check, self.pin_node_preview_btn):
            control.setEnabled(False)
        self._latest_node_preview_text = ""
        self.pin_node_preview_btn.setChecked(False)
        self.node_preview_label.clear()

    def _invalidate_editor_result(self) -> None:
        self._editor_generation += 1
        self._current_editor_run = None
        self._reset_current_result_actions()
        if hasattr(self, "overlay_service"):
            self._refresh_current_overlay()

    def _sync_current_result_actions(self) -> None:
        self._reset_current_result_actions()
        run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
        current = self._editor_result_is_current(run_id)
        self.prepare_track_btn.setEnabled(current and self._run_supports_track_apply(run_id))
        stabilization = current and self._run_supports_stabilization(run_id)
        self.open_stabilization_evidence_btn.setEnabled(stabilization)
        self.stabilized_view_box.setEnabled(stabilization)
        self.show_stabilization_crop_check.setEnabled(stabilization)
        self.pin_node_preview_btn.setEnabled(current)

    @Slot()
    def _parameters_changed(self, *_args) -> None:
        self.refresh_run_range_summary()
        self._refresh_sequence_model_setup()
        if self._restoring_parameters:
            return
        self._parameter_revision += 1
        self._invalidate_editor_result()
        try:
            self._publish_sequence_authoring_state()
        except Exception as exc:
            logger.exception(
                "Failed to publish Sequence authoring state",
            )
            self.status_label.setText(
                self.tr('Не удалось обновить Sequence recipe: {0}: {1}').format(type(exc).__name__, exc)
            )
        run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
        if run_id:
            self.restore_params_btn.setEnabled(True)
            self.status_label.setText(self.tr(
                "Параметры изменены; запуск {run_id} сохранён в истории. "
                "Для применения восстановите его параметры либо выполните новый анализ."
            ).format(run_id=run_id))
        if str(self.scope_box.currentData() or "") == "window_preview":
            self._pending_window_preview = True
            if self.controller.is_running:
                self.controller.cancel()
            self._preview_timer.start()

    @Slot()
    def _run_debounced_window_preview(self) -> None:
        if not self._pending_window_preview:
            return
        if self.controller.is_running:
            self._preview_timer.start()
            return
        self._pending_window_preview = False
        self._start()

    @Slot()
    def _restore_active_run_params(self) -> bool:
        run_id = str(
            self.run_history_box.currentData()
            or getattr(self._panel, "active_temporal_run_id", "")
            or ""
        )
        query = getattr(self._panel, "temporal_run_query_service", None)
        if not run_id or query is None:
            self._on_failed("No temporal run is selected for parameter restore.")
            return False
        self._invalidate_editor_result()
        context_key = None
        restoring_started = False
        try:
            context_key = self._editor_context_key()
            if not self._stored_run_context_is_current(run_id):
                raise RuntimeError(self.tr("Сохранённый запуск относится к другому проекту, источнику или таймлайну."))
            config = query.get_run_config(run_id)
            input_snapshot = query.get_run_input_snapshot(run_id)
            provider_id = str(config.get("processor_id") or "")
            if provider_id.startswith("temporal_graph:"):
                provider_id = TEMPORAL_GRAPH_PROVIDER_ID
            index = self.provider_box.findData(provider_id)
            if index < 0:
                raise LookupError(f"Stored temporal provider is unavailable: {provider_id}")
            restoring_started = True
            self._sequence_authoring_state = None
            self._restoring_parameters = True
            try:
                self.provider_box.setCurrentIndex(index)
                execution_definition = dict(config.get("execution_definition") or {})
                if provider_id == TEMPORAL_GRAPH_PROVIDER_ID:
                    raw_graph = execution_definition.get("graph")
                    if not isinstance(raw_graph, dict):
                        raise ValueError("Stored temporal graph definition is missing.")
                    from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec
                    graph = deserialize_graph_spec(raw_graph)
                    graph_host = getattr(
                        getattr(self._panel, "pipeline_editor", None), "graph_host", None
                    )
                    if graph_host is None:
                        raise RuntimeError("Method-flow graph editor is unavailable.")
                    graph_host.hydrate_graph_spec(
                        graph,
                        mutation_origin="runtime_history",
                        mutation_operation="restore_temporal_run_graph",
                    )
                params = dict(config.get("params") or {})
                from camera_calibration.persistence.codec import profile_from_dict, profile_to_dict
                self._sequence_camera_profile = (profile_to_dict(profile_from_dict(params["camera_profile"]))
                    if params.get("camera_profile") is not None else None)
                self._sequence_calibration_sources = list(params.get("calibration_sources") or [])
                for name, value in params.items():
                    widget = self._param_widgets.get(name)
                    if isinstance(widget, QCheckBox):
                        widget.setChecked(bool(value))
                    elif widget is not None:
                        widget.set_value(value)
                raw_roi = params.get("analysis_roi")
                self._analysis_roi = (
                    list(raw_roi)
                    if isinstance(raw_roi, (list, tuple)) and len(raw_roi) == 4
                    else None
                )
                self._exclusion_masks = [
                    list(item)
                    for item in params.get("exclusion_masks") or ()
                    if isinstance(item, (list, tuple)) and len(item) == 4
                ]
                raw_seed = params.get("seed_bbox")
                self._seed_bbox = (
                    list(raw_seed) if isinstance(raw_seed, (list, tuple)) and len(raw_seed) == 4 else None
                )
                selection_key = self._current_selection_context_key()
                self._seed_context_key = selection_key if self._seed_bbox is not None else ""
                self._analysis_roi_context_key = selection_key if self._analysis_roi is not None else ""
                self._exclusion_context_keys = [selection_key for _ in self._exclusion_masks]
                self._selection_context_stale = False
                if self.seed_label is not None:
                    self.seed_label.setText(self.tr("ROI: {0}").format(self._seed_bbox)
                        if self._seed_bbox is not None else self.tr("ROI не выбрана"))
                self._parameter_revision = int(config.get("parameter_revision", 0))
                for box, value in (
                    (self.scope_box, config.get("scope")),
                    (self.direction_box, config.get("direction")),
                ):
                    target = box.findData(value)
                    if target < 0:
                        raise ValueError(self.tr("Сохранённый вариант настройки запуска недоступен."))
                    box.setCurrentIndex(target)
                self.stride_spin.setValue(max(1, int(config.get("stride", 1))))
                scale_index = self.processing_scale_box.findData(float(config.get("processing_scale", 1.0)))
                if scale_index < 0:
                    raise ValueError(self.tr("Сохранённый масштаб обработки недоступен."))
                self.processing_scale_box.setCurrentIndex(scale_index)
                self.pre_roll_spin.setValue(max(0, int(config.get("pre_roll_frames", 0))))
                self.post_roll_spin.setValue(max(0, int(config.get("post_roll_frames", 0))))
                frames = [
                    int(entry["timeline_placement"]["timeline_frame_index"])
                    for entry in input_snapshot.get("entries") or ()
                    if isinstance(entry, dict) and isinstance(entry.get("timeline_placement"), dict)
                ]
                if frames:
                    self.start_spin.setValue(min(frames) + self.pre_roll_spin.value())
                    self.end_spin.setValue(max(frames) - self.post_roll_spin.value())
                    if (self.start_spin.value() - self.pre_roll_spin.value() != min(frames)
                            or self.end_spin.value() + self.post_roll_spin.value() != max(frames)
                            or self.start_spin.value() > self.end_spin.value()):
                        raise ValueError(self.tr("Сохранённый диапазон нельзя восстановить точно."))
                else:
                    raise ValueError(self.tr("Сохранённый запуск не содержит восстанавливаемого диапазона."))
            finally:
                self._restoring_parameters = False
            if not self._run_configuration_matches_editor(config):
                raise ValueError(self.tr("Не удалось точно восстановить конфигурацию запуска."))
            if context_key != self._editor_context_key() or not self._stored_run_context_is_current(run_id):
                raise RuntimeError(self.tr("Контекст изменился во время восстановления параметров."))
            self._publish_sequence_authoring_state()
            if not self.controller.is_running:
                setattr(self._panel, "active_temporal_run_id", run_id)
                self._current_editor_run = self._capture_editor_run_binding(run_id)
            self._sync_current_result_actions()
            self._refresh_current_overlay()
            self._refresh_sequence_model_setup()
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Параметры запуска {run_id} восстановлены"
                ).format(run_id=run_id)
            )
            return True
        except Exception as exc:
            if restoring_started:
                # A failed restore may have changed controls. Never retain an
                # executable authoring recipe for their previous values.
                self._parameter_revision += 1
                try:
                    if context_key == self._editor_context_key():
                        self._publish_sequence_authoring_state()
                except Exception:
                    logger.exception("Failed to publish controls after unsuccessful parameter restore")
            self._on_failed(f"{type(exc).__name__}: {exc}")
            return False

    @Slot()
    def _rerun_selected_run(self) -> None:
        if self._restore_active_run_params():
            self._start()

    def _refresh_run_history(self) -> None:
        query = getattr(self._panel, "temporal_run_query_service", None)
        selected = (
            self.run_history_box.currentData()
            or getattr(self._panel, "active_temporal_run_id", "")
        )
        self.run_history_box.clear()
        if query is None or not callable(getattr(query, "list_runs", None)):
            return
        for record in reversed(query.list_runs()):
            if not self._temporal_run_matches_current_context(
                record.run_id
            ):
                continue
            label = f"{record.run_id} — {record.status.value}"
            if record.stale:
                label += " — stale"
            self.run_history_box.addItem(label, record.run_id)
        if selected:
            index = self.run_history_box.findData(selected)
            if index >= 0:
                self.run_history_box.setCurrentIndex(index)
            else:
                setattr(self._panel, "active_temporal_run_id", "")

    def _temporal_run_matches_current_context(
        self,
        run_id: str,
    ) -> bool:
        query = getattr(self._panel, "temporal_run_query_service", None)
        current_timeline = self._current_temporal_timeline_identity()
        if query is None or current_timeline is None:
            return False
        try:
            snapshot = query.get_run_input_snapshot(run_id)
        except Exception:
            return False
        if not isinstance(snapshot, dict):
            return False
        try:
            stored_timeline_revision = int(
                snapshot.get("timeline_revision", -1)
            )
        except (TypeError, ValueError, OverflowError):
            return False
        if (
            str(snapshot.get("timeline_id") or "")
            != current_timeline[0]
            or stored_timeline_revision != current_timeline[1]
        ):
            return False
        try:
            current_revisions = self._current_temporal_asset_revisions(
                run_id
            )
        except Exception:
            return False
        entries = snapshot.get("entries")
        if not current_revisions or not isinstance(entries, list) or not entries:
            return False
        for entry in entries:
            if not isinstance(entry, dict):
                return False
            source_ref = entry.get("source_frame_ref")
            if not isinstance(source_ref, dict):
                return False
            asset_id = str(source_ref.get("asset_id") or "").strip()
            revision_id = str(
                source_ref.get("asset_revision_id") or ""
            ).strip()
            if (
                not asset_id
                or not revision_id
                or current_revisions.get(asset_id) != revision_id
            ):
                return False
        return True

    def refresh_scope(self) -> None:
        capture = getattr(getattr(self._panel, "mw", None), "screen_capture_widget", None)
        count = int(capture.get_frame_count()) if capture is not None else 0
        maximum = max(0, count - 1)
        end_was_maximum = self.end_spin.value() == self.end_spin.maximum()
        self.start_spin.setRange(0, maximum)
        self.end_spin.setRange(0, maximum)
        if end_was_maximum:
            self.end_spin.setValue(maximum)
        self.refresh_run_range_summary()
        self.analyze_btn.setEnabled(count > 0 and self._selected_provider_bound())
        current = int(
            getattr(getattr(self._panel, "_capture_model", None), "get_current_frame_number", lambda: 0)()
        )
        self._update_source_header(current)

    @Slot()
    def _scope_changed(self) -> None:
        scope = str(self.scope_box.currentData() or "offline_range")
        is_live = scope == "live"
        self.refresh_run_range_summary()
        self._update_analyze_action_text()
        capture = getattr(getattr(self._panel, "mw", None), "screen_capture_widget", None)
        count = int(capture.get_frame_count()) if capture is not None else 0
        self.analyze_btn.setEnabled(
            self._selected_provider_bound() and (is_live or count > 0)
        )

    def _selected_provider_bound(self) -> bool:
        return self.controller.provider_registry is not None and (
            self.provider_box.currentData() == TEMPORAL_GRAPH_PROVIDER_ID
            or self._current_descriptor() is not None
        )

    def _update_analyze_action_text(self) -> None:
        scope = str(self.scope_box.currentData() or "offline_range")
        if scope == "live":
            text = QCoreApplication.translate(
                "VideoCvWorkspace",
                "Начать Live анализ",
            )
        elif self._sequence_authoring_handoff is not None:
            text = QCoreApplication.translate(
                "VideoCvWorkspace",
                "Запустить обработку",
            )
        else:
            text = QCoreApplication.translate(
                "VideoCvWorkspace",
                "Анализировать диапазон",
            )
        self.analyze_btn.setText(text)

    def _active_timeline_interval(self) -> tuple[int, int] | None:
        timeline = getattr(self._panel, "capture_bar", None)
        active_getter = getattr(timeline, "get_active_interval_selection", None)
        active = active_getter() if callable(active_getter) else None
        interval = getattr(active, "interval", None)
        if interval is None:
            return None
        return int(interval.normalized_start_frame), int(interval.normalized_end_frame)

    def _playhead_clip_range(self, current_frame: int) -> tuple[int, int] | None:
        model = getattr(self._panel, "_capture_model", None)
        manager = getattr(model, "frame_manager", None)
        clips = manager.get_timeline_media_clips() if manager is not None else ()
        clip = next(
            (
                item for item in clips
                if int(item.get("start_frame", -1)) <= current_frame <= int(item.get("end_frame", -1))
            ),
            None,
        )
        if clip is None:
            return None
        return int(clip["start_frame"]), int(clip["end_frame"])

    def _resolve_run_range(self, scope: str) -> SequenceRunRange:
        """Resolve the launch range from the current owners; raises LookupError
        when the playhead is outside every clip in clip mode."""
        model = getattr(self._panel, "_capture_model", None)
        current = int(
            getattr(model, "get_current_frame_number", lambda: self.start_spin.value())()
        )
        return resolve_sequence_run_range(
            scope=scope,
            manual_range=(self.start_spin.value(), self.end_spin.value()),
            active_interval=(
                self._active_timeline_interval() if scope == "offline_range" else None
            ),
            clip_range=(
                self._playhead_clip_range(current) if scope == "offline_clip" else None
            ),
            current_frame=current,
            maximum_frame=self.end_spin.maximum(),
            pre_roll=self.pre_roll_spin.value(),
            post_roll=self.post_roll_spin.value(),
        )

    def _committed_interval_count(self) -> int:
        timeline = getattr(self._panel, "capture_bar", None)
        getter = getattr(timeline, "get_interval_selection_snapshot", None)
        snapshot = getter() if callable(getter) else None
        return sum(
            1 for selection in getattr(snapshot, "selections", ()) or ()
            if getattr(selection, "interval", None) is not None
            and not getattr(selection, "is_draft", False)
        )

    @Slot()
    def refresh_run_range_summary(self, *_args) -> None:
        """Say which frames the next run freezes and where the range comes from."""

        scope = str(self.scope_box.currentData() or "offline_range")
        try:
            run_range = self._resolve_run_range(scope)
        except LookupError:
            run_range = None
        except Exception:
            logger.debug("Video CV range summary is unavailable", exc_info=True)
            self.range_summary_label.setText("")
            return
        # The fields stay editable outside Live: the annotated preview export
        # reads them in every mode. The summary states when a launch ignores them.
        self.start_spin.setEnabled(scope != "live")
        self.end_spin.setEnabled(scope != "live")
        if run_range is None:
            self.range_summary_label.setText(QCoreApplication.translate(
                "VideoCvWorkspace",
                "Текущий кадр находится вне клипов таймлайна: для режима "
                "«Текущий клип» переместите его в клип."
            ))
            return
        if run_range.origin == ORIGIN_LIVE:
            self.range_summary_label.setText(QCoreApplication.translate(
                "VideoCvWorkspace",
                "Live поток: кадры обрабатываются по мере поступления, "
                "диапазон таймлайна не применяется."
            ))
            return
        origin_text = {
            ORIGIN_ACTIVE_INTERVAL: QCoreApplication.translate(
                "VideoCvWorkspace",
                "Активный интервал таймлайна. Поля диапазона для запуска не используются, "
                "пока на таймлайне есть активный интервал."
            ),
            ORIGIN_MANUAL: QCoreApplication.translate(
                "VideoCvWorkspace",
                "Диапазон из полей выше: на таймлайне нет активного интервала."
            ),
            ORIGIN_CLIP: QCoreApplication.translate(
                "VideoCvWorkspace",
                "Клип таймлайна под текущим кадром. Поля диапазона для запуска не используются."
            ),
            ORIGIN_TIMELINE: QCoreApplication.translate(
                "VideoCvWorkspace",
                "Все кадры таймлайна. Поля диапазона для запуска не используются."
            ),
            ORIGIN_WINDOW: QCoreApplication.translate(
                "VideoCvWorkspace",
                "Окно вокруг текущего кадра для быстрого просмотра. "
                "Поля диапазона для запуска не используются."
            ),
        }.get(run_range.origin, "")
        stride = self.stride_spin.value()
        parts = [
            QCoreApplication.translate(
                "VideoCvWorkspace",
                "Будут обработаны кадры с индексами {start}–{end}: {count} шт."
            ).format(
                start=run_range.request_start_frame,
                end=run_range.request_end_frame,
                count=run_range.sampled_frame_count(stride),
            )
        ]
        if stride > 1:
            parts.append(QCoreApplication.translate("VideoCvWorkspace", "Шаг {stride}: из {total} кадров диапазона.").format(
                stride=stride, total=run_range.frame_count,
            ))
        parts.append(origin_text)
        if run_range.has_roll:
            parts.append(QCoreApplication.translate(
                "VideoCvWorkspace",
                "Pre/post-roll расширяет исходный диапазон {start}–{end}."
            ).format(start=run_range.start_frame, end=run_range.end_frame))
        if run_range.origin == ORIGIN_ACTIVE_INTERVAL:
            others = self._committed_interval_count() - 1
            if others > 0:
                parts.append(QCoreApplication.translate(
                    "VideoCvWorkspace",
                    "Остальные выбранные интервалы ({count}) в запуск не входят: "
                    "обрабатывается только активный."
                ).format(count=others))
        timeline = getattr(self._panel, "capture_bar", None)
        hidden = hidden_frame_count(
            getattr(timeline, "frame_projection", None),
            run_range.request_start_frame,
            run_range.request_end_frame,
        )
        if hidden:
            parts.append(QCoreApplication.translate(
                "VideoCvWorkspace",
                "Фильтр кадров таймлайна меняет только показ и воспроизведение: "
                "скрытые кадры диапазона ({count}) тоже будут обработаны."
            ).format(count=hidden))
        self.range_summary_label.setText(" ".join(part for part in parts if part))

    @Slot()
    def _start(self) -> None:
        from screen_selector.program_mode_runtime import program_mode_projection_error
        projection_error = program_mode_projection_error(self._panel)
        if projection_error:
            self.status_label.setText(QCoreApplication.translate(
                "VideoCvWorkspace", "Запуск заблокирован: режим программы не восстановлен. {reason}"
            ).format(reason=projection_error))
            return
        try:
            scope = str(self.scope_box.currentData() or "offline_range")
            # The summary under the range fields is built by the same call, so
            # the frozen input matches what the user was shown.
            run_range = self._resolve_run_range(scope)
            start_frame = run_range.request_start_frame
            end_frame = run_range.request_end_frame
            pre_roll = self.pre_roll_spin.value()
            post_roll = self.post_roll_spin.value()
            input_snapshot = self._sequence_input_snapshot_for_run(
                scope=scope,
                start_frame=start_frame,
                end_frame=end_frame,
            )
            graph_spec = (
                getattr(self._panel, "pipeline_editor", None).get_graph_spec()
                if str(self.provider_box.currentData() or "")
                == TEMPORAL_GRAPH_PROVIDER_ID
                and callable(
                    getattr(
                        getattr(self._panel, "pipeline_editor", None),
                        "get_graph_spec",
                        None,
                    )
                )
                else None
            )
            handoff = self._sequence_authoring_handoff
            sequence_logger.info(
                "Temporal run requested by Video CV UI: provider=%s "
                "scope=%s range=%s-%s parameter_revision=%s "
                "input_origin=%s direction=%s stride=%s "
                "processing_scale=%s",
                str(self.provider_box.currentData() or "unavailable"),
                scope,
                start_frame,
                end_frame,
                self._parameter_revision,
                "sequence_handoff"
                if input_snapshot is not None
                else "capture",
                str(self.direction_box.currentData() or "forward"),
                self.stride_spin.value(),
                float(self.processing_scale_box.currentData() or 1.0),
            )
            if (
                input_snapshot is not None
                and handoff is not None
                and input_snapshot is handoff.input_snapshot
            ):
                authoring_state = self._sequence_authoring_state
                if (
                    authoring_state is None
                    or authoring_state.request_revision
                    != handoff.request.request_revision
                    or authoring_state.parameter_revision
                    != self._parameter_revision
                ):
                    authoring_state = (
                        self._publish_sequence_authoring_state()
                    )
                if authoring_state is None:
                    raise RuntimeError(
                        "Sequence authored recipe is unavailable."
                    )
                request = self._sequence_execution_adapter.prepare_from_authoring(
                    handoff,
                    authoring_state=authoring_state,
                )
                self._sequence_execution_adapter.submit(request)
            else:
                self.controller.start(
                    start_frame=start_frame,
                    end_frame=end_frame,
                    provider_id=str(self.provider_box.currentData() or ""),
                    params=self.effective_params(),
                    scope=scope,
                    gap_policy=(
                        "reset"
                        if graph_spec is not None
                        else self._current_descriptor().capability.default_gap_policy
                    ),
                    parameter_revision=self._parameter_revision,
                    direction=str(
                        self.direction_box.currentData() or "forward"
                    ),
                    live_drop_policy=str(
                        self.live_drop_policy_box.currentData() or "reject"
                    ),
                    stride=self.stride_spin.value(),
                    processing_scale=float(
                        self.processing_scale_box.currentData() or 1.0
                    ),
                    pre_roll_frames=pre_roll,
                    post_roll_frames=post_roll,
                    input_snapshot=input_snapshot,
                    graph_spec=graph_spec,
                )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    def accept_sequence_authoring_handoff(
        self,
        handoff: PreparedSequenceCVAuthoring,
    ) -> None:
        """Apply a typed Sequence request without exposing widget internals."""

        if not isinstance(handoff, PreparedSequenceCVAuthoring):
            raise TypeError(
                "Sequence authoring host requires PreparedSequenceCVAuthoring."
            )
        request = handoff.request
        if request.request_revision <= self._sequence_authoring_revision:
            raise RuntimeError("Stale sequence authoring request was rejected.")
        project_provider = self.controller.project_context_provider
        binding = project_provider() if callable(project_provider) else None
        if binding is not None and (
            binding.project_ref != request.project_ref
            or binding.project_generation != request.project_revision
        ):
            raise RuntimeError(
                "Sequence authoring request belongs to another project revision."
            )
        self._invalidate_editor_result()
        provider_index = self.provider_box.findData(request.provider_id)
        if handoff.authored_artifact is not None:
            provider_index = self._hydrate_named_sequence_artifact(
                handoff
            )
        if provider_index < 0:
            raise LookupError(
                f"Temporal provider is unavailable in the current CV profile: "
                f"{request.provider_id}"
            )
        scope_index = self.scope_box.findData("offline_range")
        self._restoring_parameters = True
        try:
            self.provider_box.setCurrentIndex(provider_index)
            if scope_index >= 0:
                self.scope_box.setCurrentIndex(scope_index)
            self.start_spin.setValue(request.scope.start_frame)
            self.end_spin.setValue(request.scope.end_frame)
            self.pre_roll_spin.setValue(0)
            self.post_roll_spin.setValue(0)
        finally:
            self._restoring_parameters = False
        self._sequence_authoring_revision = request.request_revision
        self._sequence_authoring_handoff = handoff
        self._sequence_authoring_state = None
        sequence_logger.info(
            "Sequence authoring handoff accepted by Video CV: "
            "context=%s provider=%s timeline=%s@%s range=%s-%s "
            "input_frames=%s request_revision=%s",
            str(request.context_digest or "unavailable")[:128],
            request.provider_id,
            request.timeline_id,
            request.timeline_revision,
            request.scope.start_frame,
            request.scope.end_frame,
            len(handoff.input_snapshot.entries),
            request.request_revision,
        )
        self._publish_sequence_authoring_state()
        self._update_analyze_action_text()
        capture = getattr(
            getattr(self._panel, "mw", None),
            "screen_capture_widget",
            None,
        )
        go_to_frame = getattr(capture, "go_to_frame", None)
        if callable(go_to_frame):
            go_to_frame(request.representative_frame)
        self.status_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace",
                "Диапазон {start}–{end} получен из «Последовательностей»; "
                "настройте параметры и нажмите «Запустить обработку» "
                "здесь либо вернитесь во вкладку «Последовательности».",
            ).format(
                start=request.scope.start_frame,
                end=request.scope.end_frame,
            )
        )

    def _hydrate_named_sequence_artifact(
        self,
        handoff: PreparedSequenceCVAuthoring,
    ) -> int:
        artifact = handoff.authored_artifact
        if artifact is None:
            raise ValueError("Named Sequence artifact is missing.")
        if (
            artifact.artifact_ref != handoff.request.provider_id
            or artifact.artifact_ref
            != handoff.request.authored_artifact_ref
        ):
            raise RuntimeError(
                "Named Sequence artifact binding changed before hydration."
            )
        editor = getattr(self._panel, "pipeline_editor", None)
        if editor is None:
            raise RuntimeError("Existing CV pipeline editor is unavailable.")
        if artifact.spec_kind == "linear_pipeline":
            from screen_selector.cv.panel.constants import (
                UI_MODE_PIPELINE_LINEAR,
            )
            from screen_selector.cv.pipeline.models import (
                deserialize_pipeline_spec_strict,
            )

            hydrate = getattr(editor, "hydrate_spec", None)
            if not callable(hydrate):
                raise RuntimeError(
                    "CV linear artifact hydration port is unavailable."
                )
            hydrate(
                deserialize_pipeline_spec_strict(artifact.spec),
                silent=True,
                mutation_origin="sequence_named_artifact",
                mutation_operation="hydrate_sequence_named_pipeline",
            )
            runtime_mode = UI_MODE_PIPELINE_LINEAR
        else:
            if artifact.execution_family != "temporal":
                raise RuntimeError(
                    "Named frame graph has no Sequence execution adapter."
                )
            from screen_selector.cv.panel.constants import (
                UI_MODE_PIPELINE_GRAPH,
            )
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec_strict,
            )

            graph_host = getattr(editor, "graph_host", None)
            hydrate = getattr(graph_host, "hydrate_graph_spec", None)
            if not callable(hydrate):
                raise RuntimeError(
                    "CV graph artifact hydration port is unavailable."
                )
            hydrate(
                deserialize_graph_spec_strict(artifact.spec),
                mutation_origin="sequence_named_artifact",
                mutation_operation="hydrate_sequence_named_graph",
            )
            runtime_mode = UI_MODE_PIPELINE_GRAPH
        select_runtime_mode = getattr(
            editor,
            "select_runtime_mode",
            None,
        )
        if callable(select_runtime_mode):
            select_runtime_mode(runtime_mode)
        provider_index = self.provider_box.findData(
            artifact.artifact_ref
        )
        if provider_index < 0:
            self.provider_box.addItem(
                artifact.artifact_name,
                artifact.artifact_ref,
            )
            provider_index = self.provider_box.count() - 1
        return provider_index

    def _sequence_input_snapshot_for_run(
        self,
        *,
        scope: str,
        start_frame: int,
        end_frame: int,
    ) -> TemporalInputSnapshot | None:
        handoff = self._sequence_authoring_handoff
        if handoff is None:
            return None
        request = handoff.request
        if (
            scope != "offline_range"
            or start_frame != request.scope.start_frame
            or end_frame != request.scope.end_frame
        ):
            raise RuntimeError(
                "Exact Sequence range changed in CV; prepare the method "
                "again before execution."
            )
        if (
            str(self.provider_box.currentData() or "")
            != request.provider_id
        ):
            raise RuntimeError(
                "Sequence provider binding changed in CV; prepare the "
                "method again before execution."
            )
        project_provider = self.controller.project_context_provider
        binding = project_provider() if callable(project_provider) else None
        if binding is not None and (
            binding.project_ref != request.project_ref
            or binding.project_generation != request.project_revision
        ):
            raise RuntimeError(
                "Project changed after Sequence authoring; prepare the method again."
            )
        timeline_state_getter = getattr(
            getattr(self._panel, "mw", None),
            "screen_capture_widget",
            None,
        )
        timeline_state_callback = getattr(
            timeline_state_getter,
            "get_project_timeline_state",
            None,
        )
        timeline_state = (
            timeline_state_callback()
            if callable(timeline_state_callback)
            else None
        )
        if timeline_state is None:
            freeze_identity = getattr(
                self.controller.source_service,
                "freeze_range",
                None,
            )
            if callable(freeze_identity):
                timeline_state = freeze_identity(
                    request.representative_frame,
                    request.representative_frame,
                )
        current_timeline_id = (
            str(timeline_state.get("timeline_id") or "")
            if isinstance(timeline_state, dict)
            else str(getattr(timeline_state, "timeline_id", "") or "")
        )
        current_timeline_revision = (
            int(timeline_state.get("timeline_revision") or 0)
            if isinstance(timeline_state, dict)
            else int(getattr(timeline_state, "timeline_revision", 0) or 0)
        )
        if timeline_state is not None and (
            current_timeline_id != request.timeline_id
            or current_timeline_revision != request.timeline_revision
        ):
            raise RuntimeError(
                "Timeline changed after Sequence authoring; prepare the method again."
            )
        return handoff.input_snapshot

    @Slot()
    def _cancel(self) -> None:
        try:
            self.controller.cancel()
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot(str)
    def _on_started(self, run_id: str) -> None:
        setattr(self._panel, "active_temporal_run_id", run_id)
        self._current_editor_run = None
        self._reset_current_result_actions()
        try:
            self._pending_editor_run = self._capture_editor_run_binding(run_id)
            self._run_capture_contexts[run_id] = self._pending_editor_run.context_key
        except (AttributeError, LookupError, RuntimeError, TypeError, ValueError):
            self._pending_editor_run = None
        self._refresh_current_overlay()
        self.analyze_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress.setRange(0, 0)
        self.status_label.setText(
            QCoreApplication.translate("VideoCvWorkspace", "Выполняется: {run_id}").format(
                run_id=run_id
            )
        )
        self.diagnostics_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Run {run_id}: выполняется"
            ).format(run_id=run_id)
        )

    @Slot(int, int)
    def _on_progress(self, visited: int, requested: int) -> None:
        if not self._active_execution_matches_current_context():
            return
        if requested > 0:
            self.progress.setRange(0, requested)
            self.progress.setValue(min(visited, requested))
        else:
            self.progress.setRange(0, 0)
        self.status_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Обработано кадров: {visited}/{requested}"
            ).format(visited=visited, requested=requested if requested > 0 else "live")
        )

    @Slot(object)
    def _on_finished(self, outcome) -> None:
        if not self._active_execution_matches_current_context():
            sequence_logger.warning(
                "Temporal run UI publication rejected: run_id=%s "
                "blocker=stale_project_or_timeline",
                getattr(outcome, "run_id", "unavailable"),
            )
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.cancel_btn.setEnabled(False)
            self.status_label.setText(
                self.tr("Завершившийся run предыдущего контекста не опубликован.")
            )
            self.diagnostics_label.setText(
                self.tr("Stale Video CV completion отклонён по project/Timeline revision.")
            )
            return
        sequence_logger.info(
            "Temporal run published to Video CV: run_id=%s status=%s "
            "visited=%s requested=%s issues=%s",
            outcome.run_id,
            outcome.status.value,
            outcome.visited_count,
            outcome.requested_count,
            len(outcome.issues),
        )
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.cancel_btn.setEnabled(False)
        setattr(self._panel, "active_temporal_run_id", outcome.run_id)
        self._refresh_run_history()
        self.restore_params_btn.setEnabled(True)
        self._current_editor_run = (
            self._pending_editor_run
            if self._pending_editor_run is not None and self._pending_editor_run.run_id == outcome.run_id
            else None
        )
        self._sync_current_result_actions()
        track_apply_available = self.prepare_track_btn.isEnabled()
        stabilization_available = self.stabilized_view_box.isEnabled()
        self._stabilization_trajectory_cache.pop(outcome.run_id, None)
        current_frame = int(
            getattr(getattr(self._panel, "_capture_model", None), "get_current_frame_number", lambda: 0)()
        )
        self.refresh_overlay(current_frame)
        timeline = getattr(self._panel, "capture_bar", None)
        refresher = getattr(timeline, "refresh_timeline_tracks", None)
        if callable(refresher):
            refresher()
        self.refresh_scope()
        self.status_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace",
                "Статус: {status}; обработано {visited}/{requested}; {fps:.1f} FPS; gaps {gaps}",
            ).format(
                status=outcome.status.value,
                visited=outcome.visited_count,
                requested=outcome.requested_count,
                fps=(outcome.visited_count * 1000.0 / outcome.duration_ms) if outcome.duration_ms > 0 else 0.0,
                gaps=sum(issue.code.endswith("failed") or "gap" in issue.code or "missing" in issue.code for issue in outcome.issues),
            )
        )
        if outcome.status.value == "completed" and not self._editor_result_is_current(outcome.run_id):
            self.status_label.setText(self.tr(
                "Запуск {run_id} завершён и сохранён в истории; "
                "текущие параметры отличаются. Для применения восстановите параметры запуска."
            ).format(run_id=outcome.run_id))
        self.diagnostics_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace",
                "Run {run_id}: {status}; visited {visited}/{requested}; issues {issues}; {fps:.1f} FPS",
            ).format(
                run_id=outcome.run_id,
                status=outcome.status.value,
                visited=outcome.visited_count,
                requested=outcome.requested_count,
                issues=len(outcome.issues),
                fps=(outcome.visited_count * 1000.0 / outcome.duration_ms)
                if outcome.duration_ms > 0
                else 0.0,
            )
        )
        sequence_logger.info(
            "Temporal result visibility updated in Video CV: run_id=%s "
            "active_run=%s history_present=%s frame=%s "
            "overlay_available=%s track_apply_available=%s "
            "stabilization_available=%s",
            outcome.run_id,
            str(
                getattr(self._panel, "active_temporal_run_id", "") or ""
            )
            == outcome.run_id,
            self.run_history_box.findData(outcome.run_id) >= 0,
            current_frame,
            self.overlay_service is not None,
            track_apply_available,
            stabilization_available,
        )
        if self._pending_window_preview:
            self._preview_timer.start(0)

    def _active_execution_matches_current_context(self) -> bool:
        return self.controller.active_execution_context_is_current()

    @Slot(str)
    def _on_execution_failed(self, message: str) -> None:
        if not self._active_execution_matches_current_context():
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.cancel_btn.setEnabled(False)
            self.status_label.setText(
                self.tr("Ошибка run предыдущего контекста не опубликована.")
            )
            self.diagnostics_label.setText(
                self.tr("Stale Video CV failure отклонён по project/Timeline revision.")
            )
            return
        self._on_failed(message)

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        if not isValid(self):
            return
        sequence_logger.warning(
            "Temporal error shown in Video CV: active_run=%s error=%s",
            str(
                getattr(self._panel, "active_temporal_run_id", "")
                or "unavailable"
            ),
            str(message).replace("\n", " ")[:1024],
        )
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.cancel_btn.setEnabled(False)
        self.refresh_scope()
        self.status_label.setText(
            QCoreApplication.translate("VideoCvWorkspace", "Ошибка: {message}").format(
                message=message
            )
        )
        self.diagnostics_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Ошибка Video CV: {message}"
            ).format(message=message)
        )
        if self._pending_window_preview:
            self._preview_timer.start(0)

    @Slot(int)
    def refresh_overlay(self, frame_index: int) -> None:
        source_ref = self._update_source_header(int(frame_index))
        run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
        overlay = {
            "run_id": run_id,
            "timeline_frame_index": int(frame_index),
            "regions": [],
            "trajectories": [],
            "ghosts": [],
            "color": "#f59e0b",
        }
        if self._editor_result_is_current(run_id) and self.overlay_service is not None:
            try:
                overlay = self.overlay_service.motion_overlay(
                    run_id, int(frame_index), trail_length=self.trail_length_spin.value()
                )
            except (LookupError, ValueError) as exc:
                logger.debug("Video CV overlay has no placement at frame %s", frame_index, exc_info=exc)
            except Exception as exc:
                logger.exception("Video CV overlay projection failed at frame %s", frame_index)
                self.status_label.setText(
                    QCoreApplication.translate(
                        "VideoCvWorkspace", "Ошибка overlay: {message}"
                    ).format(message=f"{type(exc).__name__}: {exc}")
                )
        try:
            # A project can publish its markup before the first frame is placed.
            tracks = self._temporal_markup_service().snapshot().tracks if source_ref is not None else ()
            for track in tracks:
                bbox = track.interpolated_bbox(source_ref)
                if bbox is not None:
                    overlay.setdefault("regions", []).append(
                        {
                            "x": bbox[0],
                            "y": bbox[1],
                            "width": bbox[2],
                            "height": bbox[3],
                            "confidence": 1.0,
                            "kind": "accepted_markup",
                            "track_id": track.track_id,
                            "label": track.label or track.track_id,
                            "state": "accepted",
                            "keyframe": any(
                                item.source_frame_ref == source_ref and item.keyframe
                                for item in track.observations
                            ),
                        }
                    )
        except (
            ValueError,
            LookupError,
            AttributeError,
            RuntimeError,
            TypeError,
        ) as exc:
            logger.debug("Video CV accepted-markup overlay is unavailable", exc_info=exc)
        if self._selected_track_id and self.lock_selection_check.isChecked():
            matching = [
                region for region in overlay.get("regions") or ()
                if str(region.get("track_id") or "") == self._selected_track_id
            ]
            overlay["regions"] = matching
            overlay["trajectories"] = [
                item for item in overlay.get("trajectories") or ()
                if str(item.get("track_id") or "") == self._selected_track_id
            ]
            overlay["ghosts"] = [
                item for item in overlay.get("ghosts") or ()
                if str(item.get("track_id") or "") == self._selected_track_id
            ]
        visible_kinds = set()
        if self.motion_layer_check.isChecked():
            visible_kinds.add("motion")
        if self.track_layer_check.isChecked():
            visible_kinds.add("track")
        if self.accepted_markup_layer_check.isChecked():
            visible_kinds.add("accepted_markup")
        if self.detection_layer_check.isChecked():
            visible_kinds.add("detection")
        if self.candidate_layer_check.isChecked():
            visible_kinds.add("candidate")
        if self.show_stabilization_crop_check.isChecked():
            visible_kinds.update({"stabilization_crop", "stabilization_track"})
        overlay["regions"] = [
            region for region in overlay.get("regions") or ()
            if str(region.get("kind") or "motion") in visible_kinds
        ]
        if not self.optical_flow_layer_check.isChecked():
            overlay["vectors"] = []
        if not self.event_layer_check.isChecked():
            overlay["badges"] = []
        overlay["opacity"] = self.overlay_opacity_spin.value() / 100.0
        overlay["wipe_fraction"] = self.wipe_spin.value() / 100.0
        overlay["outline_only"] = self.outline_only_check.isChecked()
        self._update_inspector_preview(overlay, int(frame_index))
        if any(
            overlay.get(key)
            for key in ("regions", "trajectories", "ghosts", "vectors", "badges")
        ):
            _publish_temporal_canvas_overlay(self._panel, overlay)
        else:
            _publish_temporal_canvas_overlay(self._panel, {})

    def _run_supports_stabilization(self, run_id: str) -> bool:
        query = getattr(self._panel, "temporal_run_query_service", None)
        if not run_id or query is None:
            return False
        try:
            record = query.get_run(run_id)
            if record.stale:
                return False
            if record.processor_id == "uav_sparse_stabilization_opencv":
                return True
            config = dict(query.get_run_config(run_id))
            recipe = dict(config.get("execution_recipe") or {})
            provenance = dict(recipe.get("implementation_provenance") or {})
            return any(
                str(item.get("provider_id") or "")
                == "uav_sparse_stabilization_opencv"
                for item in provenance.get("graph_nodes") or ()
                if isinstance(item, dict)
            )
        except (LookupError, ValueError, TypeError):
            return False

    def _run_supports_track_apply(self, run_id: str) -> bool:
        """Return whether the typed result catalog exposes track observations.

        Track preparation is an output-capability decision.  It must not infer
        support from a processor/provider name, and an unavailable catalog is
        explicitly treated as unsupported.
        """
        query = getattr(self._panel, "temporal_run_query_service", None)
        if not run_id or query is None:
            return False
        try:
            record = query.get_run(run_id)
            if bool(getattr(record, "stale", False)):
                return False
            status = getattr(getattr(record, "status", None), "value", "")
            if str(status).strip().lower() != "completed":
                return False
            getter = getattr(query, "query_output_channel_page", None)
            if not callable(getter):
                return False
            page = getter(run_id, cursor="", limit=100)
            return any(
                str(getattr(item, "output_kind", "") or "").strip().lower()
                == "track_observation"
                for item in getattr(page, "items", ())
            )
        except (LookupError, ValueError, TypeError, AttributeError):
            return False

    @Slot(int)
    def _on_stabilization_frame_changed(self, _frame_index: int) -> None:
        if (
            self.stabilized_view_box.isEnabled()
            and str(self.stabilized_view_box.currentData() or "original") == "stabilized"
        ):
            self._refresh_stabilized_monitor()

    @Slot()
    def _refresh_stabilized_monitor(self) -> None:
        if not self.stabilized_view_box.isEnabled():
            return
        self._open_stabilization_evidence(pair=False)

    def _open_stabilization_evidence(self, *, pair: bool) -> tuple[str, ...]:
        try:
            from screen_selector.selector.application.stabilization_evidence import (
                build_stabilization_evidence_session,
                open_stabilization_evidence_session,
                stabilization_trajectory_from_observations,
            )

            run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
            self._require_current_editor_result(run_id)
            query = getattr(self._panel, "temporal_run_query_service", None)
            model = getattr(self._panel, "_capture_model", None)
            main_window = getattr(self._panel, "mw", None)
            if not self._run_supports_stabilization(run_id):
                raise RuntimeError("Active run has no current UAV stabilization evidence.")
            if query is None or model is None or main_window is None:
                raise RuntimeError("Temporal evidence services are unavailable.")
            frame_index = int(model.get_current_frame_number())
            source_ref = model.frame_manager.timeline_mapping_service().resolve_placement(
                frame_index
            ).source_frame_ref
            source_image = model.get_frame_array(frame_index, "bgr")
            if source_image is None:
                raise RuntimeError("Selected source frame is unavailable.")
            observations = tuple(query.query_frame(run_id, source_ref))
            primary = tuple(
                item for item in observations
                if item.output_kind == "uav_stabilization_transform"
            )
            if len(primary) != 1:
                raise RuntimeError(
                    "Selected frame has no unambiguous stabilization observation."
                )
            config = dict(query.get_run_config(run_id))
            recipe = dict(config.get("execution_recipe") or {})
            recipe_hash = str(config.get("execution_recipe_hash") or "")
            trajectory = self._stabilization_trajectory_cache.get(run_id)
            if trajectory is None:
                trajectory = stabilization_trajectory_from_observations(
                    query.query_run_observations(run_id)
                )
                self._stabilization_trajectory_cache[run_id] = trajectory
            canvas = getattr(main_window, "canvas_controller", None)
            presentation_controller = getattr(
                main_window, "canvas_presentation_controller", None
            )
            launcher = getattr(main_window, "open_canvas_comparison", None)
            if canvas is None or presentation_controller is None or not callable(launcher):
                raise RuntimeError("Central canvas comparison service is unavailable.")
            source = getattr(canvas, "image_source", None)
            session = build_stabilization_evidence_session(
                run_id=run_id,
                observation=primary[0],
                source_image=source_image,
                execution_recipe=recipe,
                execution_recipe_hash=recipe_hash,
                trajectory=trajectory,
                canonical_source_ref=str(getattr(source, "source_ref", "") or ""),
                source_revision=int(getattr(canvas, "source_revision", 0)),
                context_revision=int(getattr(canvas, "context_revision", 0)),
            )
            selected_ids = None
            layout = "split_vertical"
            if not pair:
                role = str(self.stabilized_view_box.currentData() or "original")
                if role == "stabilized" and self.show_stabilization_crop_check.isChecked():
                    role = "tracks_and_valid_rect"
                selected = next(
                    (
                        spec.presentation_id for spec in session.specs
                        if str(spec.provenance.get("stabilization_role") or "") == role
                    ),
                    session.primary_presentation_ids[0],
                )
                selected_ids = (selected,)
                layout = "single"
            return open_stabilization_evidence_session(
                session,
                presentation_controller=presentation_controller,
                open_canvas_comparison=launcher,
                presentation_ids=selected_ids,
                layout=layout,
            )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")
            return ()

    def _update_source_header(self, frame_index: int) -> SourceFrameRef | None:
        if str(self.scope_box.currentData() or "") in {"offline_clip", "window_preview"}:
            # These ranges follow the playhead.
            self.refresh_run_range_summary()
        manager = getattr(getattr(self._panel, "_capture_model", None), "frame_manager", None)
        if manager is None:
            self.source_label.setText(
                QCoreApplication.translate("VideoCvWorkspace", "Источник не выбран")
            )
            return None
        try:
            placement = manager.timeline_mapping_service().resolve_placement(frame_index)
            seconds = 0.0
            if placement.source_frame_ref.pts_ns is not None:
                seconds = placement.source_frame_ref.pts_ns / 1_000_000_000.0
            self.source_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Asset {asset}; clip {clip}; кадр {frame}; {seconds:.3f} с"
                ).format(
                    asset=placement.source_frame_ref.asset_id,
                    clip=placement.clip_id,
                    frame=frame_index,
                    seconds=seconds,
                )
            )
            return placement.source_frame_ref
        except (LookupError, ValueError, AttributeError):
            self.source_label.setText(
                QCoreApplication.translate("VideoCvWorkspace", "Кадр {frame} не размещён").format(frame=frame_index)
            )
            return None

    @Slot()
    def _refresh_current_overlay(self, *_args) -> None:
        frame = int(
            getattr(getattr(self._panel, "_capture_model", None), "get_current_frame_number", lambda: 0)()
        )
        self.refresh_overlay(frame)

    @Slot(str, object)
    def _timeline_track_clicked(self, track_id: str, payload: object) -> None:
        normalized_track_id = str(track_id)
        if not (
            normalized_track_id == "builtin.temporal_accepted_markup"
            or normalized_track_id == "builtin.temporal_objects"
            or normalized_track_id.startswith("builtin.temporal_objects:")
        ):
            return
        metadata = dict(payload or {}) if isinstance(payload, dict) else {}
        selected = str(metadata.get("track_id") or "")
        if selected:
            self._select_temporal_track(selected)

    @Slot(str)
    def _filter_track_rows(self, text: str) -> None:
        setattr(self._panel, "temporal_track_filter_text", str(text or ""))
        timeline = getattr(self._panel, "capture_bar", None)
        refresher = getattr(timeline, "refresh_timeline_tracks", None)
        if callable(refresher):
            refresher()

    @Slot(str, object)
    def _canvas_track_clicked(self, track_id: str, _payload: object) -> None:
        if track_id:
            self._select_temporal_track(track_id)

    def _select_temporal_track(self, track_id: str) -> None:
        self._selected_track_id = str(track_id)
        setattr(self._panel, "selected_temporal_track_id", self._selected_track_id)
        timeline = getattr(self._panel, "capture_bar", None)
        refresher = getattr(timeline, "refresh_timeline_tracks", None)
        if callable(refresher):
            refresher()
        # Previous/next marker commands follow the timeline's selected lane.
        # This is presentation selection only; Canvas selection is untouched.
        lane_selector = getattr(timeline, "select_timeline_track", None)
        if callable(lane_selector) and self._selected_track_id:
            lane_selector(f"builtin.temporal_objects:{self._selected_track_id}")
        frame = int(getattr(getattr(self._panel, "_capture_model", None), "get_current_frame_number", lambda: 0)())
        self.refresh_overlay(frame)
        self.status_label.setText(
            QCoreApplication.translate("VideoCvWorkspace", "Выбран трек: {track_id}").format(
                track_id=self._selected_track_id
            )
        )
        self.inspector_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Track {track_id} выбран; canvas и timeline синхронизированы."
            ).format(track_id=self._selected_track_id)
        )

    def _update_inspector_preview(self, overlay: dict, frame_index: int) -> None:
        if not self._editor_result_is_current(str(overlay.get("run_id") or "")):
            self._latest_node_preview_text = ""
            self.node_preview_label.clear()
            self.inspector_label.setText(self.tr("Текущий результат не соответствует параметрам редактора."))
            return
        regions = tuple(overlay.get("regions") or ())
        trajectories = tuple(overlay.get("trajectories") or ())
        ghosts = tuple(overlay.get("ghosts") or ())
        vectors = tuple(overlay.get("vectors") or ())
        badges = tuple(overlay.get("badges") or ())
        node_ids = sorted(
            {
                str(region.get("temporal_node_id") or "")
                for region in regions
                if isinstance(region, dict) and region.get("temporal_node_id")
            }
        )
        text = QCoreApplication.translate(
            "VideoCvWorkspace",
            "Frame {frame}; regions {regions}; trajectories {trajectories}; ghosts {ghosts}; vectors {vectors}; events {events}; nodes {nodes}",
        ).format(
            frame=frame_index,
            regions=len(regions),
            trajectories=len(trajectories),
            ghosts=len(ghosts),
            vectors=len(vectors),
            events=len(badges),
            nodes=", ".join(node_ids) or "—",
        )
        self._latest_node_preview_text = text
        if not self.pin_node_preview_btn.isChecked():
            self.node_preview_label.setText(text)
        run_id = str(overlay.get("run_id") or "")
        selected = self._selected_track_id or "—"
        self.inspector_label.setText(
            QCoreApplication.translate(
                "VideoCvWorkspace", "Run {run_id}; frame {frame}; selected track {track_id}"
            ).format(run_id=run_id or "—", frame=frame_index, track_id=selected)
        )

    @Slot(bool)
    def _pin_node_preview_changed(self, pinned: bool) -> None:
        if pinned:
            button_text = QCoreApplication.translate(
                "VideoCvWorkspace", "Открепить предпросмотр узла"
            )
        else:
            button_text = QCoreApplication.translate(
                "VideoCvWorkspace", "Закрепить предпросмотр узла"
            )
        self.pin_node_preview_btn.setText(button_text)
        if not self._editor_result_is_current(str(getattr(self._panel, "active_temporal_run_id", "") or "")):
            self._latest_node_preview_text = ""
            self.node_preview_label.clear()
            return
        if pinned and self._latest_node_preview_text:
            self.node_preview_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Закреплено: {preview}"
                ).format(preview=self._latest_node_preview_text)
            )
        elif not pinned:
            self.node_preview_label.setText(self._latest_node_preview_text)

    @Slot()
    def _navigate_problem(self, direction: int) -> None:
        try:
            run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
            query = getattr(self._panel, "temporal_run_query_service", None)
            model = getattr(self._panel, "_capture_model", None)
            if not run_id or query is None or model is None:
                raise RuntimeError("No active temporal run is available for problem navigation.")
            manager = model.frame_manager
            manager.timeline_mapping_service()
            capture = getattr(getattr(self._panel, "mw", None), "screen_capture_widget", None)
            if capture is None:
                raise RuntimeError("Capture frame navigation is unavailable.")
            frame_count = int(capture.get_frame_count())
            projections = query.project_to_timeline(
                run_id, timeline_id=manager.timeline_id,
                timeline_revision=manager.timeline_revision,
                start_frame=0, end_frame=max(0, frame_count - 1),
            )
            problems = sorted({
                item.timeline_frame_index for item in projections
                if item.issue_codes or any(
                    observation.output_kind == "track_observation"
                    and (
                        str(observation.payload.get("state") or "") in {"lost", "occluded"}
                        or float(observation.payload.get("confidence", 1.0)) < 0.35
                    )
                    for observation in item.observations
                )
            })
            if not problems:
                raise LookupError("The active temporal run has no problem frames.")
            current = int(model.get_current_frame_number())
            candidates = [value for value in problems if value > current] if direction > 0 else [value for value in problems if value < current]
            target = (candidates[0] if direction > 0 else candidates[-1]) if candidates else (problems[0] if direction > 0 else problems[-1])
            if capture is None or not callable(getattr(capture, "go_to_frame", None)):
                raise RuntimeError("Capture frame navigation is unavailable.")
            capture.go_to_frame(target)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    def _temporal_markup_service(self) -> TemporalMarkupService:
        window = getattr(self._panel, "mw", None)
        provider = getattr(window, "temporal_markup_service_provider", None)
        if not callable(provider):
            raise RuntimeError(
                "Selector temporal markup project owner is unavailable."
            )
        service = provider()
        if not isinstance(service, TemporalMarkupService):
            raise TypeError(
                "Selector temporal markup provider returned an invalid service."
            )
        return service

    def _current_temporal_asset_revisions(
        self,
        run_id: str,
    ) -> dict[str, str] | None:
        """Resolve current Capture asset revisions through public seams."""

        frame_manager = getattr(
            getattr(self._panel, "_capture_model", None),
            "frame_manager",
            None,
        )
        if frame_manager is None:
            return None
        query = getattr(self._panel, "temporal_run_query_service", None)
        if query is None:
            return {}
        snapshot = query.get_run_input_snapshot(run_id)
        entries = snapshot.get("entries") if isinstance(snapshot, dict) else None
        if not isinstance(entries, list):
            return {}
        mapping_getter = getattr(frame_manager, "timeline_mapping_service", None)
        if not callable(mapping_getter):
            return {}
        mapping = mapping_getter()
        revisions: dict[str, str] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            placement = entry.get("timeline_placement")
            if not isinstance(placement, dict):
                continue
            timeline_frame = placement.get("timeline_frame_index")
            if timeline_frame is None:
                continue
            try:
                current = mapping.resolve_placement(int(timeline_frame))
            except Exception:
                continue
            ref = getattr(current, "source_frame_ref", None)
            asset_id = str(getattr(ref, "asset_id", "") or "").strip()
            revision = str(getattr(ref, "asset_revision_id", "") or "").strip()
            if asset_id and revision:
                revisions[asset_id] = revision
        return revisions

    def _current_temporal_timeline_identity(
        self,
    ) -> tuple[str, int] | None:
        frame_manager = getattr(
            getattr(self._panel, "_capture_model", None),
            "frame_manager",
            None,
        )
        if frame_manager is None:
            return None
        timeline_id = str(
            getattr(frame_manager, "timeline_id", "") or ""
        ).strip()
        revision = getattr(frame_manager, "timeline_revision", None)
        if (
            not timeline_id
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 0
        ):
            return None
        return timeline_id, revision

    @Slot()
    def _prepare_track_apply(self) -> None:
        try:
            run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
            self._track_apply_plan = None
            self._track_apply_editor_binding = None
            self.apply_track_btn.setEnabled(False)
            self._require_current_editor_result(run_id)
            service = self._temporal_markup_service()
            track_id = self._selected_track_id or "track_1"
            current_binding_provider = self.controller.project_context_provider
            current_binding = (
                current_binding_provider()
                if callable(current_binding_provider)
                else None
            )
            current_timeline = self._current_temporal_timeline_identity()
            self._track_apply_plan = prepare_temporal_track_apply(
                run_id=run_id,
                query_service=self._panel.temporal_run_query_service,
                markup_service=service,
                track_id=track_id,
                label=QCoreApplication.translate("VideoCvWorkspace", "Отслеживаемый объект"),
                current_project_binding=current_binding,
                current_timeline_id=(
                    current_timeline[0]
                    if current_timeline is not None
                    else None
                ),
                current_timeline_revision=(
                    current_timeline[1]
                    if current_timeline is not None
                    else None
                ),
                current_revisions=self._current_temporal_asset_revisions(run_id),
            )
            self._require_current_editor_result(run_id)
            self._track_apply_editor_binding = self._current_editor_run
            self.apply_track_btn.setEnabled(True)
            preview = self._track_apply_plan.preview
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Трек: {count} наблюдений, потеряно {lost}"
                ).format(
                    count=preview["observation_count"],
                    lost=preview["lost_count"],
                )
            )
        except Exception as exc:
            self._track_apply_plan = None
            self._track_apply_editor_binding = None
            self.apply_track_btn.setEnabled(False)
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _apply_track(self) -> None:
        if self._track_apply_plan is None:
            self._on_failed("Temporal track apply plan is missing.")
            return
        try:
            self._require_current_editor_result(self._track_apply_plan.run_id)
            if self._track_apply_editor_binding != self._current_editor_run:
                raise RuntimeError(self.tr("Подготовьте применение трека заново после изменения редактора."))
            current_binding_provider = self.controller.project_context_provider
            current_binding = (
                current_binding_provider()
                if callable(current_binding_provider)
                else None
            )
            current_revisions = self._current_temporal_asset_revisions(
                self._track_apply_plan.run_id
            )
            current_timeline = self._current_temporal_timeline_identity()
            snapshot = apply_temporal_track_plan(
                self._track_apply_plan,
                self._temporal_markup_service(),
                query_service=self._panel.temporal_run_query_service,
                current_project_binding=current_binding,
                current_timeline_id=(
                    current_timeline[0]
                    if current_timeline is not None
                    else None
                ),
                current_timeline_revision=(
                    current_timeline[1]
                    if current_timeline is not None
                    else None
                ),
                current_revisions=current_revisions,
            )
            self.apply_track_btn.setEnabled(False)
            self.set_keyframe_btn.setEnabled(True)
            self.retrack_btn.setEnabled(True)
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Трек применён. Ревизия разметки: {revision}"
                ).format(revision=snapshot.revision)
            )
            self._track_apply_plan = None
            self._track_apply_editor_binding = None
        except Exception as exc:
            self._track_apply_plan = None
            self._track_apply_editor_binding = None
            self.apply_track_btn.setEnabled(False)
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _set_manual_keyframe(self) -> None:
        try:
            rect = getattr(self._panel, "last_roi_rect", None)
            if rect is None or rect.width() <= 1 or rect.height() <= 1:
                raise ValueError("Select a valid ROI before setting a keyframe.")
            model = self._panel._capture_model
            frame_index = int(model.get_current_frame_number())
            ref = model.frame_manager.timeline_mapping_service().resolve_placement(
                frame_index
            ).source_frame_ref
            service = self._temporal_markup_service()
            snapshot = service.snapshot()
            service.upsert_keyframe(
                self._selected_track_id or "track_1",
                TemporalTrackObservation(
                    ref,
                    (float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height())),
                    "tracked",
                    1.0,
                    True,
                ),
                expected_revision=snapshot.revision,
            )
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Keyframe сохранён на кадре {frame}"
                ).format(frame=frame_index)
            )
            self.refresh_overlay(frame_index)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _retrack_from_keyframe(self) -> None:
        try:
            model = self._panel._capture_model
            frame_index = int(model.get_current_frame_number())
            source_ref = model.frame_manager.timeline_mapping_service().resolve_placement(
                frame_index
            ).source_frame_ref
            snapshot = self._temporal_markup_service().snapshot()
            track_id = self._selected_track_id or "track_1"
            track = next((item for item in snapshot.tracks if item.track_id == track_id), None)
            if track is None:
                raise LookupError(f"Temporal track not found: {track_id}")
            keyframe = next(
                (
                    item for item in track.observations
                    if item.source_frame_ref == source_ref and item.keyframe and item.bbox is not None
                ),
                None,
            )
            if keyframe is None:
                raise LookupError("The current frame has no geometry keyframe for re-track.")
            descriptor = next(
                (
                    item for item in self.controller.provider_registry.descriptors()
                    if str(getattr(item, "method_id", "")) == "track_single_bbox"
                ),
                None,
            )
            if descriptor is None or not descriptor.available:
                raise RuntimeError("No available single-object tracking provider is registered.")
            provider_index = self.provider_box.findData(descriptor.provider_id)
            if provider_index < 0:
                raise LookupError(f"Tracker provider is absent from the workspace: {descriptor.provider_id}")
            self._restoring_parameters = True
            try:
                self.provider_box.setCurrentIndex(provider_index)
                self._seed_bbox = list(keyframe.bbox)
            finally:
                self._restoring_parameters = False
            direction = str(self.direction_box.currentData() or "forward")
            start = frame_index if direction == "forward" else 0
            end = self.end_spin.maximum() if direction == "forward" else frame_index
            self._parameter_revision += 1
            self.controller.start(
                start_frame=start, end_frame=end,
                provider_id=descriptor.provider_id,
                params={**self.effective_params(), "track_id": track_id},
                scope="offline_range", parameter_revision=self._parameter_revision,
                gap_policy=descriptor.capability.default_gap_policy,
                direction=direction,
                stride=self.stride_spin.value(),
                processing_scale=float(self.processing_scale_box.currentData() or 1.0),
                pre_roll_frames=0,
                post_roll_frames=0,
            )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    def _current_track_edit_context(self):
        model = self._panel._capture_model
        frame_index = int(model.get_current_frame_number())
        source_ref = model.frame_manager.timeline_mapping_service().resolve_placement(frame_index).source_frame_ref
        service = self._temporal_markup_service()
        snapshot = service.snapshot()
        track_id = self._selected_track_id or "track_1"
        if not any(item.track_id == track_id for item in snapshot.tracks):
            raise LookupError(f"Temporal track not found: {track_id}")
        return service, snapshot, track_id, frame_index, source_ref

    @Slot()
    def _remove_current_keyframe(self) -> None:
        try:
            service, snapshot, track_id, frame, ref = self._current_track_edit_context()
            service.remove_keyframe(track_id, ref, expected_revision=snapshot.revision)
            self.status_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Keyframe удалён на кадре {frame}").format(frame=frame))
            self.refresh_overlay(frame)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _terminate_track_here(self) -> None:
        try:
            service, snapshot, track_id, frame, ref = self._current_track_edit_context()
            if ref.source_frame_ordinal is None:
                raise ValueError("Track termination requires a source ordinal.")
            service.trim_track(track_id, last_ordinal=ref.source_frame_ordinal, expected_revision=snapshot.revision)
            self.status_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Трек завершён на кадре {frame}").format(frame=frame))
            self.refresh_overlay(frame)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _split_track_here(self) -> None:
        try:
            service, snapshot, track_id, frame, ref = self._current_track_edit_context()
            if ref.source_frame_ordinal is None:
                raise ValueError("Track split requires a source ordinal.")
            new_track_id = f"{track_id}_split_{ref.source_frame_ordinal}"
            service.split_track(track_id, ref.source_frame_ordinal, new_track_id, expected_revision=snapshot.revision)
            self._select_temporal_track(new_track_id)
            self.status_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Создан трек: {track_id}").format(track_id=new_track_id))
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    def _mark_current_track_state(self, state: str) -> None:
        try:
            service, snapshot, track_id, frame, ref = self._current_track_edit_context()
            service.set_observation_state(track_id, ref, state, expected_revision=snapshot.revision)
            self.refresh_overlay(frame)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _undo_track_edit(self) -> None:
        try:
            router = getattr(getattr(self._panel, "mw", None), "undo_router", None)
            if router is not None:
                router.move_previous()
                self._refresh_current_overlay()
                return
            service = self._temporal_markup_service()
            updated = service.undo(expected_revision=service.snapshot().revision)
            self.status_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Правка трека отменена; ревизия {revision}").format(revision=updated.revision))
            self._refresh_current_overlay()
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _redo_track_edit(self) -> None:
        try:
            router = getattr(getattr(self._panel, "mw", None), "undo_router", None)
            if router is not None:
                router.move_next()
                self._refresh_current_overlay()
                return
            service = self._temporal_markup_service()
            updated = service.redo(expected_revision=service.snapshot().revision)
            self.status_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Правка трека повторена; ревизия {revision}").format(revision=updated.revision))
            self._refresh_current_overlay()
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _merge_selected_track(self) -> None:
        try:
            service, snapshot, track_id, frame, _ref = self._current_track_edit_context()
            candidates = [item.track_id for item in snapshot.tracks if item.track_id != track_id]
            if not candidates:
                raise LookupError("No second temporal track is available for identity merge.")
            secondary, accepted = QInputDialog.getItem(
                self,
                QCoreApplication.translate("VideoCvWorkspace", "Объединение идентичностей"),
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Добавить наблюдения выбранного трека в {track_id}:"
                ).format(track_id=track_id),
                candidates,
                0,
                False,
            )
            if not accepted:
                return
            updated = service.merge_tracks(
                track_id,
                str(secondary),
                expected_revision=snapshot.revision,
                overlap_policy="reject",
            )
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Идентичности объединены в {track_id}; ревизия {revision}"
                ).format(track_id=track_id, revision=updated.revision)
            )
            self.refresh_overlay(frame)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _reassign_selected_track(self) -> None:
        try:
            service, snapshot, track_id, frame, _ref = self._current_track_edit_context()
            new_track_id, accepted = QInputDialog.getText(
                self,
                QCoreApplication.translate("VideoCvWorkspace", "Изменение ID трека"),
                QCoreApplication.translate("VideoCvWorkspace", "Новый ID трека:"),
                text=track_id,
            )
            if not accepted or str(new_track_id).strip() == track_id:
                return
            updated = service.reassign_track_id(
                track_id,
                str(new_track_id),
                expected_revision=snapshot.revision,
            )
            self._select_temporal_track(str(new_track_id).strip())
            self.status_label.setText(
                QCoreApplication.translate(
                    "VideoCvWorkspace", "ID трека изменён; ревизия {revision}"
                ).format(revision=updated.revision)
            )
            self.refresh_overlay(frame)
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _clear_active_run(self) -> None:
        setattr(self._panel, "active_temporal_run_id", "")
        self._invalidate_editor_result()
        _publish_temporal_canvas_overlay(self._panel, {})
        timeline = getattr(self._panel, "capture_bar", None)
        refresher = getattr(timeline, "refresh_timeline_tracks", None)
        if callable(refresher):
            refresher()
        self.status_label.setText(
            QCoreApplication.translate("VideoCvWorkspace", "Активный запуск скрыт; данные сохранены")
        )

    def _active_export_service(self):
        run_id = str(getattr(self._panel, "active_temporal_run_id", "") or "")
        query = getattr(self._panel, "temporal_run_query_service", None)
        if not run_id or query is None:
            raise RuntimeError("No active temporal run is available for export.")
        return run_id, TemporalArtifactExportService(query)

    def _start_export(self, operation) -> None:
        if self._export_thread is not None:
            raise RuntimeError("A Video CV export is already active.")
        thread = QThread()
        worker = _ExportWorker(operation)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._export_finished)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        self._export_thread = thread
        self._export_worker = worker
        barrier = application_shutdown_barrier()
        retained = ShutdownThread(thread, worker, request_stop=lambda: None, owner=self)
        self._export_retained = retained
        retained.finished.connect(self._clear_export_worker)
        barrier.watch_tasks(thread, lambda: [QCoreApplication.translate(
            "VideoCvWorkspace", "Экспорт результата последовательности CV ещё выполняется; приложение дождётся завершения записи файлов.")]
            if isValid(thread) and thread.isRunning() else [], window=self.window())
        self.export_json_btn.setEnabled(False)
        self.export_preview_btn.setEnabled(False)
        thread.start()

    @Slot()
    def _export_neutral_json(self) -> None:
        try:
            run_id, service = self._active_export_service()
            path, _selected_filter = QFileDialog.getSaveFileName(
                self,
                QCoreApplication.translate("VideoCvWorkspace", "Экспорт результатов Video CV"),
                f"{run_id}.json",
                QCoreApplication.translate("VideoCvWorkspace", "JSON (*.json)"),
            )
            if path:
                self._start_export(lambda: service.export_neutral_json(run_id, path))
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot()
    def _export_annotated_preview(self) -> None:
        try:
            run_id, service = self._active_export_service()
            path, _selected_filter = QFileDialog.getSaveFileName(
                self,
                QCoreApplication.translate("VideoCvWorkspace", "Экспорт видео с разметкой"),
                f"{run_id}.avi",
                QCoreApplication.translate(
                    "VideoCvWorkspace", "Видео MJPG AVI (*.avi)"
                ),
            )
            if not path:
                return
            model = getattr(self._panel, "_capture_model", None)
            if model is None:
                raise RuntimeError("Capture model is unavailable for annotated export.")
            mapping = model.frame_manager.timeline_mapping_service()
            capture = getattr(getattr(self._panel, "mw", None), "screen_capture_widget", None)
            fps = float(capture.get_fps()) if capture is not None else 0.0
            start_frame, end_frame = self.start_spin.value(), self.end_spin.value()
            self._start_export(
                lambda: service.export_annotated_preview(
                    run_id,
                    path,
                    mapping_service=mapping,
                    frame_getter=model.get_frame_array,
                    start_frame=start_frame,
                    end_frame=end_frame,
                    fps=fps,
                )
            )
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")

    @Slot(str)
    def _export_finished(self, path: str) -> None:
        if not isValid(self):
            return
        self.status_label.setText(
            QCoreApplication.translate("VideoCvWorkspace", "Экспорт завершён: {path}").format(path=path)
        )

    @Slot()
    def _clear_export_worker(self) -> None:
        self._export_worker = None
        self._export_thread = None
        if not isValid(self):
            return
        self.export_json_btn.setEnabled(True)
        self.export_preview_btn.setEnabled(True)

    def shutdown(self) -> None:
        self.shutdown_requested.emit()
        self.bind_timeline_host(None)
        self._preview_timer.stop()
        if self._sequence_settings_host is not None:
            self.release_sequence_settings_editor(
                self._sequence_settings_host
            )
        self.controller.shutdown()
        self.sequence_model_setup.shutdown()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)


def install_video_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    workspace = VideoCvWorkspace(panel, getattr(panel, "cv_left_column_widget", None))
    setattr(panel, "video_cv_workspace", workspace)
    context_ports = getattr(panel, "context_ports", None)
    close_callbacks = getattr(context_ports, "close_callbacks", None)
    if isinstance(close_callbacks, list):
        close_callbacks.append(workspace.shutdown)
    layout.addWidget(workspace)


def refresh_video_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "video_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def _translated_param_label(name: str, fallback: str) -> str:
    labels = {
        "model_id": QCoreApplication.translate("VideoCvWorkspace", "Модель"),
        "device": QCoreApplication.translate("VideoCvWorkspace", "Устройство"),
        "history": QCoreApplication.translate("VideoCvWorkspace", "История фона"),
        "var_threshold": QCoreApplication.translate(
            "VideoCvWorkspace", "Порог вариации"
        ),
        "minimum_area": QCoreApplication.translate(
            "VideoCvWorkspace", "Минимальная площадь"
        ),
        "morphology_kernel": QCoreApplication.translate(
            "VideoCvWorkspace", "Ядро морфологии"
        ),
        "detect_shadows": QCoreApplication.translate(
            "VideoCvWorkspace", "Определять тени"
        ),
        "pyr_scale": QCoreApplication.translate("VideoCvWorkspace", "Масштаб пирамиды"),
        "levels": QCoreApplication.translate("VideoCvWorkspace", "Уровни пирамиды"),
        "window_size": QCoreApplication.translate("VideoCvWorkspace", "Размер окна"),
        "iterations": QCoreApplication.translate("VideoCvWorkspace", "Итерации"),
        "poly_n": QCoreApplication.translate("VideoCvWorkspace", "Размер полинома"),
        "poly_sigma": QCoreApplication.translate("VideoCvWorkspace", "Сигма полинома"),
        "magnitude_threshold": QCoreApplication.translate("VideoCvWorkspace", "Порог потока"),
        "grid_step": QCoreApplication.translate("VideoCvWorkspace", "Шаг сетки векторов"),
        "max_vectors": QCoreApplication.translate("VideoCvWorkspace", "Максимум векторов"),
        "pixel_threshold": QCoreApplication.translate("VideoCvWorkspace", "Порог пикселя"),
        "active_ratio": QCoreApplication.translate("VideoCvWorkspace", "Доля активности"),
        "minimum_frames": QCoreApplication.translate("VideoCvWorkspace", "Минимум кадров"),
        "threshold": QCoreApplication.translate("VideoCvWorkspace", "Порог смены сцены"),
        "minimum_gap": QCoreApplication.translate("VideoCvWorkspace", "Минимальный интервал сцен"),
        "fps": QCoreApplication.translate("VideoCvWorkspace", "FPS анализа"),
    }
    label = labels.get(str(name or ""))
    if label is None:
        label = QCoreApplication.translate("VideoCvWorkspace", str(fallback or name))
    return label


__all__ = [
    "VideoCvWorkspace",
    "VideoCvWorkspaceController",
    "install_video_cv_workspace",
    "refresh_video_cv_workspace",
]
