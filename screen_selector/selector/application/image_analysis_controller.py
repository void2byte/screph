"""Coordinate non-destructive image analysis with the selector canvas."""

from __future__ import annotations

import logging
import uuid

from PySide6.QtCore import QObject, QPointF, QTimer, Signal, Slot
from PySide6.QtGui import QUndoStack

from ui_common.undo_stack import destroy_undo_owner_before_collection

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.application.display_transform_processor import (
    DisplayTransformProcessor,
)
from screen_selector.selector.application.line_profile_export import (
    copy_profile,
    write_profile_csv,
)
from screen_selector.selector.application.line_profile_sampler import (
    LineProfileSampler,
)
from screen_selector.selector.application.legacy_canvas_display_adapter import (
    LegacyCanvasDisplayAdapter,
)
from screen_selector.selector.application.measurement_commands import (
    AddMeasurementCommand,
    DeleteMeasurementCommand,
)
from screen_selector.selector.application.measurement_store import (
    MeasurementStore,
)
from screen_selector.selector.domain.display_transform import (
    DisplayTransform,
    RAW_DISPLAY_TRANSFORM,
)
from screen_selector.selector.domain.line_profile import LineProfile
from screen_selector.selector.domain.measurement import LineMeasurement
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

logger = logging.getLogger(__name__)


class ImageAnalysisController(QObject):
    analysis_source_changed = Signal(object)
    display_state_changed = Signal(object)
    profile_changed = Signal(object)
    measurements_changed = Signal(object, str)
    measurement_selection_changed = Signal(str)
    profile_mode_changed = Signal(bool)
    undo_state_changed = Signal(bool, bool)
    history_context_changed = Signal(object)
    error_occurred = Signal(str)
    profile_copied = Signal()
    profile_exported = Signal(str)

    # Reclaimed by the cyclic collector, the owner is destroyed on the C++ side
    # before any wrapper of its undo stacks is cleared; see ui_common.undo_stack.
    _destroy_before_collection = staticmethod(destroy_undo_owner_before_collection)

    def __del__(self) -> None:
        self._destroy_before_collection(self)

    def __init__(
        self,
        *,
        canvas_view,
        projection_hub=None,
        presentation_controller=None,
        pixel_source_resolver=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._canvas_view = canvas_view
        self._projection_hub = projection_hub
        self._presentation_controller = presentation_controller
        self._legacy_display_adapter = (
            None
            if presentation_controller is not None
            else LegacyCanvasDisplayAdapter(
                projection_hub=projection_hub,
                canvas_view=canvas_view,
            )
        )
        self._active_pane_id = str(getattr(canvas_view, "pane_id", "primary") or "primary")
        self._canonical_source = None
        self._source = None
        self._analysis_resolution = None
        self._pixel_sources = pixel_source_resolver or CanvasPixelSourceResolver(
            source_provider=lambda: self._canonical_source,
            frame_provider=getattr(presentation_controller, "frame", None),
        )
        self._display_processor = DisplayTransformProcessor()
        self._profile_sampler = LineProfileSampler()
        self.measurement_store = MeasurementStore(self)
        self.undo_stack = QUndoStack(self)
        self._measurement_ordinal = 0
        self._display_state = RAW_DISPLAY_TRANSFORM
        self._profile_mode_enabled = False
        self._profile: LineProfile | None = None
        self._profile_start: QPointF | None = None
        self._pending_profile_end: QPointF | None = None
        self._profile_timer = QTimer(self)
        self._profile_timer.setSingleShot(True)
        self._profile_timer.setInterval(30)
        self._profile_timer.timeout.connect(self._flush_pending_profile)
        self._pending_display_state: DisplayTransform | None = None
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(40)
        self._display_timer.timeout.connect(self._flush_display_transform)
        self.measurement_store.measurements_changed.connect(
            self._handle_measurements_changed
        )
        self.measurement_store.selection_changed.connect(
            self._handle_measurement_selection
        )
        self.undo_stack.canUndoChanged.connect(self._emit_undo_state)
        self.undo_stack.canRedoChanged.connect(self._emit_undo_state)
        frame_changed = getattr(presentation_controller, "frame_changed", None)
        if frame_changed is not None:
            frame_changed.connect(self._handle_presentation_frame_changed)
        assignment_changed = getattr(
            presentation_controller,
            "assignment_changed",
            None,
        )
        if assignment_changed is not None:
            assignment_changed.connect(self._handle_presentation_assignment_changed)

    @property
    def display_state(self) -> DisplayTransform:
        return self._display_state

    @property
    def profile(self) -> LineProfile | None:
        return self._profile

    @property
    def measurements(self) -> tuple[LineMeasurement, ...]:
        return self.measurement_store.measurements

    @property
    def profile_gesture_active(self) -> bool:
        return self._profile_start is not None

    def bind_canvas_view(self, canvas_view, pane_id: str | None = None) -> None:
        if canvas_view is None:
            raise ValueError("canvas_view is required")
        if canvas_view is not self._canvas_view:
            self._canvas_view.set_profile_line_mode(False)
            self._canvas_view = canvas_view
            self._canvas_view.set_profile_line_mode(self._profile_mode_enabled)
        self._active_pane_id = str(pane_id or getattr(canvas_view, "pane_id", "primary") or "primary")
        if self._presentation_controller is not None:
            self._display_state = self._presentation_controller.display_transform_for_pane(
                self._active_pane_id
            )
            self.display_state_changed.emit(self._display_state)
        self._refresh_analysis_source()
        self.history_context_changed.emit(self.history_context())

    def history_context(self) -> dict[str, str]:
        source = self._source
        return {
            "pane_id": self._active_pane_id,
            "source_ref": str(getattr(source, "source_ref", "") or ""),
            "frame_ref": str(getattr(source, "frame_ref", "") or ""),
            "sampled_layer": str(
                getattr(self._analysis_resolution, "sampled_layer", "") or ""
            ),
            "material_revision": str(
                getattr(self._analysis_resolution, "material_revision", 0)
            ),
        }

    def set_source(self, source) -> None:
        self._canonical_source = source
        self._pixel_sources.invalidate()
        self._refresh_analysis_source()
        self._profile = None
        self._profile_start = None
        self._pending_profile_end = None
        self._profile_timer.stop()
        self._display_timer.stop()
        self._pending_display_state = None
        self.undo_stack.clear()
        self.measurement_store.clear()
        self._measurement_ordinal = 0
        self._publish_profile_line(None)
        self.history_context_changed.emit(self.history_context())
        if source is None:
            if self._legacy_display_adapter is not None:
                self._publish_display_image(None, active=False)
            self._profile_mode_enabled = False
            self._canvas_view.set_profile_line_mode(False)
            self.profile_mode_changed.emit(False)
            self.profile_changed.emit(None)
            return
        self.apply_display_transform(self._display_state)
        self.profile_changed.emit(None)

    def request_display_transform(self, transform: DisplayTransform) -> None:
        try:
            self._pending_display_state = transform.normalized()
        except Exception as exc:
            logger.exception("Invalid selector display transform")
            self.error_occurred.emit(str(exc))
            return
        self._display_timer.start()

    def apply_display_transform(self, transform: DisplayTransform) -> None:
        try:
            state = transform.normalized()
            if self._presentation_controller is not None and self._source is not None:
                apply_to_pane = getattr(
                    self._presentation_controller,
                    "set_display_transform_for_pane",
                    None,
                )
                if not callable(apply_to_pane):
                    raise RuntimeError(
                        "Canvas presentation display command is unavailable."
                    )
                result = apply_to_pane(self._active_pane_id, state)
                if not result.ok:
                    issue = result.primary_issue
                    logger.warning(
                        "Selector display transform rejected: code=%s "
                        "context=%s",
                        issue.code,
                        dict(issue.context),
                    )
                    self.error_occurred.emit(issue.message)
                    return
                self._display_state = state
                self.display_state_changed.emit(state)
                return
            if self._source is None:
                self._display_state = state
                self.display_state_changed.emit(state)
                return
            display_image = self._display_processor.apply(self._source, state)
            self._publish_display_image(
                display_image if state.active else None,
                active=state.active,
            )
        except Exception as exc:
            logger.exception("Failed to apply selector display transform")
            self.error_occurred.emit(str(exc))
            return
        self._display_state = state
        self.display_state_changed.emit(state)

    def set_profile_mode(self, enabled: bool) -> None:
        requested = bool(enabled)
        if requested and self._source is None:
            self.error_occurred.emit(
                "Line profile source image is unavailable."
            )
            requested = False
        self._profile_mode_enabled = requested
        self._canvas_view.set_profile_line_mode(requested)
        self.profile_mode_changed.emit(requested)

    def cancel_profile_gesture(self) -> None:
        self._profile_timer.stop()
        self._profile_start = None
        self._pending_profile_end = None
        self._canvas_view.set_profile_line_mode(False)
        self._canvas_view.set_profile_line_mode(self._profile_mode_enabled)
        self._publish_profile_line(None)

    def handle_profile_line_started(self, position: QPointF) -> None:
        if self._source is None:
            self.error_occurred.emit(
                "Line profile source image is unavailable."
            )
            return
        self._profile_start = QPointF(position)
        self._pending_profile_end = QPointF(position)
        self._publish_profile_line(
            (self._profile_start, self._pending_profile_end)
        )

    def handle_profile_line_changed(self, position: QPointF) -> None:
        if self._profile_start is None:
            return
        self._pending_profile_end = QPointF(position)
        self._publish_profile_line(
            (self._profile_start, self._pending_profile_end)
        )
        if not self._profile_timer.isActive():
            self._profile_timer.start()

    def handle_profile_line_finished(self, position: QPointF) -> None:
        if self._profile_start is None:
            return
        self._pending_profile_end = QPointF(position)
        self._profile_timer.stop()
        profile = self._sample_pending_profile()
        if profile is None:
            return
        self._measurement_ordinal += 1
        measurement = LineMeasurement(
            measurement_id=uuid.uuid4().hex,
            ordinal=self._measurement_ordinal,
            profile=profile,
            frame_ref=str(getattr(self._source, "frame_ref", "") or ""),
        )
        self.undo_stack.push(
            AddMeasurementCommand(self.measurement_store, measurement)
        )
        self._profile_start = None
        self._pending_profile_end = None
        self._publish_profile_line(None)

    def select_measurement(self, measurement_id: str) -> None:
        try:
            self.measurement_store.select(measurement_id)
        except Exception as exc:
            logger.exception("Failed to select image measurement")
            self.error_occurred.emit(str(exc))

    def handle_selection_subject_changed(self, subject: object) -> None:
        if not isinstance(subject, SelectionSubject):
            return
        if subject.kind == SelectionSubjectKind.MEASUREMENT:
            self.select_measurement(subject.id)
            return
        if self.measurement_store.selected_id:
            try:
                self.measurement_store.select("")
            except Exception as exc:
                logger.exception("Failed to clear image measurement selection")
                self.error_occurred.emit(str(exc))

    def delete_selected_measurement(self) -> None:
        selected_id = self.measurement_store.selected_id
        if not selected_id:
            self.error_occurred.emit(
                "No line measurement is selected for deletion."
            )
            return
        try:
            self.undo_stack.push(
                DeleteMeasurementCommand(
                    self.measurement_store,
                    selected_id,
                )
            )
        except Exception as exc:
            logger.exception("Failed to delete image measurement")
            self.error_occurred.emit(str(exc))

    def undo_measurement_change(self) -> None:
        if self.undo_stack.canUndo():
            self.undo_stack.undo()

    def redo_measurement_change(self) -> None:
        if self.undo_stack.canRedo():
            self.undo_stack.redo()

    def copy_current_profile(self) -> None:
        try:
            if self._profile is None:
                raise ValueError("No line profile is available for copying.")
            copy_profile(self._profile)
        except Exception as exc:
            logger.exception("Failed to copy selector line profile")
            self.error_occurred.emit(str(exc))
            return
        self.profile_copied.emit()

    def export_current_profile(self, path: str) -> None:
        try:
            if self._profile is None:
                raise ValueError("No line profile is available for export.")
            write_profile_csv(self._profile, path)
        except Exception as exc:
            logger.exception("Failed to export selector line profile")
            self.error_occurred.emit(str(exc))
            return
        self.profile_exported.emit(str(path))

    def _flush_pending_profile(self) -> None:
        self._sample_pending_profile()

    def _sample_pending_profile(self) -> LineProfile | None:
        if (
            self._source is None
            or self._profile_start is None
            or self._pending_profile_end is None
        ):
            return None
        try:
            profile = self._profile_sampler.sample(
                self._source,
                self._profile_start,
                self._pending_profile_end,
                sampled_layer=str(
                    getattr(
                        self._analysis_resolution,
                        "sampled_layer",
                        "material:source",
                    )
                ),
            )
        except Exception as exc:
            logger.exception("Failed to sample selector line profile")
            self.error_occurred.emit(str(exc))
            return None
        self._profile = profile
        self._publish_profile_line((profile.start, profile.end))
        self.profile_changed.emit(profile)
        return profile

    def _flush_display_transform(self) -> None:
        if self._pending_display_state is None:
            return
        state = self._pending_display_state
        self._pending_display_state = None
        self.apply_display_transform(state)

    def _handle_presentation_frame_changed(
        self,
        presentation_id: str,
        _frame,
    ) -> None:
        if self._presentation_controller is None:
            return
        if (
            self._presentation_controller.assignment(self._active_pane_id)
            == str(presentation_id or "")
        ):
            self._pixel_sources.invalidate()
            self._refresh_analysis_source()

    def _handle_presentation_assignment_changed(
        self,
        pane_id: str,
        _presentation_id: str,
    ) -> None:
        if str(pane_id or "") != self._active_pane_id:
            return
        self._refresh_analysis_source()
        self.history_context_changed.emit(self.history_context())

    def _refresh_analysis_source(self) -> None:
        resolution = self._pixel_sources.resolve(
            CanvasPixelLayer.MATERIAL,
            canvas_view=self._canvas_view,
        )
        previous = self._analysis_resolution
        self._analysis_resolution = resolution
        self._source = resolution.source
        previous_identity = (
            getattr(previous, "sampled_layer", ""),
            getattr(previous, "source_revision", -1),
            getattr(previous, "context_revision", -1),
            getattr(previous, "material_revision", -1),
            id(getattr(previous, "source", None)),
            getattr(previous, "error_code", ""),
        )
        current_identity = (
            resolution.sampled_layer,
            resolution.source_revision,
            resolution.context_revision,
            resolution.material_revision,
            id(resolution.source),
            resolution.error_code,
        )
        if current_identity != previous_identity:
            self._profile = None
            self._profile_start = None
            self._pending_profile_end = None
            self._profile_timer.stop()
            self.profile_changed.emit(None)
            if resolution.source is None and self._profile_mode_enabled:
                self._profile_mode_enabled = False
                self._canvas_view.set_profile_line_mode(False)
                self.profile_mode_changed.emit(False)
            self.analysis_source_changed.emit(resolution)

    def _handle_measurements_changed(
        self,
        measurements: tuple[LineMeasurement, ...],
    ) -> None:
        selected_id = self.measurement_store.selected_id
        self._publish_measurements(measurements, selected_id)
        self.measurements_changed.emit(measurements, selected_id)

    def _handle_measurement_selection(self, selected_id: str) -> None:
        measurements = self.measurement_store.measurements
        self._publish_measurements(measurements, selected_id)
        self.measurements_changed.emit(measurements, selected_id)
        self.measurement_selection_changed.emit(selected_id)
        selected = self.measurement_store.selected
        self._profile = selected.profile if selected is not None else None
        self.profile_changed.emit(self._profile)

    @Slot(bool)
    def _emit_undo_state(self, _available: bool = False) -> None:
        stack = getattr(self, "undo_stack", None)
        if stack is None:
            return
        self.undo_state_changed.emit(
            stack.canUndo(),
            stack.canRedo(),
        )

    def _publish_display_image(self, image, *, active: bool) -> None:
        if self._legacy_display_adapter is None:
            raise RuntimeError(
                "Legacy display publication is disabled when presentations own the canvas"
            )
        self._legacy_display_adapter.publish(image, active=active)

    def _publish_profile_line(self, line) -> None:
        publisher = getattr(self._projection_hub, "publish_profile_line", None)
        if callable(publisher):
            publisher(line)
            return
        self._canvas_view.set_profile_line(line)

    def _publish_measurements(self, measurements, selected_id: str) -> None:
        publisher = getattr(self._projection_hub, "publish_measurements", None)
        if callable(publisher):
            publisher(tuple(measurements), selected_id)
            return
        self._canvas_view.set_measurements(tuple(measurements), selected_id)
