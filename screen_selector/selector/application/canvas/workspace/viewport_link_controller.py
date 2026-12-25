"""Synchronize canvas-space viewport state across workspace panes."""

from __future__ import annotations

import logging
import math
import weakref
from collections.abc import Mapping, Sequence

from PySide6.QtCore import QEvent, QObject, QPointF, QTimer, Signal, Slot
from shiboken6 import isValid

from screen_selector.selector.domain.canvas_viewport_link import (
    CanvasViewportState,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update,
    place_canvas_point_at_viewport_position,
    zoom_at_pointer,
)

logger = logging.getLogger(__name__)


class CanvasViewportLinkController(QObject):
    """Link zoom, canvas center and cursor without copying scrollbar values."""

    state_propagated = Signal(object)

    def __init__(
        self,
        *,
        workspace,
        projection_hub=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._workspace = workspace
        self._projection_hub = projection_hub
        self._applying: set[str] = set()
        self._attached_panes: set[str] = set()
        self._connected_splitters: set[int] = set()
        self._update_revision = 0
        self._last_applied_revision: dict[tuple[str, str], int] = {}
        self._cursor_points: dict[str, tuple[float, float] | None] = {}
        self._shared_center: tuple[float, float] | None = None
        self._viewport_ids: dict[int, str] = {}
        self._viewport_refs: dict[int, weakref.ReferenceType[QObject]] = {}
        self._viewport_sizes: dict[str, tuple[int, int]] = {}
        self._resizing_panes: set[str] = set()
        self._resize_restore_pending = False
        self._resize_restore_timer = QTimer(self)
        self._resize_restore_timer.setSingleShot(True)
        self._resize_restore_timer.timeout.connect(self._finish_resize_restore)
        workspace.destroyed.connect(self._on_workspace_destroyed)
        self.propagation_count = 0

        pane_attached = getattr(workspace, "pane_attached", None)
        if pane_attached is None:
            pane_attached = workspace.pane_added
        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = workspace.pane_removed
        pane_attached.connect(self._attach_pane)
        pane_detached.connect(self._detach_pane)
        workspace.active_pane_changed.connect(self._on_active_pane_changed)
        workspace.pane_linked_changed.connect(self._on_linked_changed)
        workspace.layout_changed.connect(self._on_layout_changed)
        workspace_committed = getattr(workspace, "workspace_committed", None)
        if workspace_committed is not None:
            workspace_committed.connect(self._on_workspace_committed)
        source_signal = getattr(projection_hub, "source_published", None)
        if source_signal is not None:
            source_signal.connect(self._on_source_published)
        for pane in workspace.panes():
            self._attach_pane(pane)
        self._connect_splitters()

    def state_for(
        self,
        pane_id: str,
        *,
        origin: str | None = None,
    ) -> CanvasViewportState:
        pane = self._workspace.pane(pane_id)
        if pane is None:
            raise KeyError(pane_id)
        view = pane.canvas_view
        scroll = pane.scroll_area
        viewport = scroll.viewport()
        viewport_center = viewport.rect().center()
        point_in_view = view.mapFrom(viewport, viewport_center)
        center = view.map_widget_to_canvas(QPointF(point_in_view))
        self._update_revision += 1
        return CanvasViewportState(
            pane_id=pane.pane_id,
            source_revision=self._source_revision(),
            scale=CANVAS_ZOOM.clamp(view.scale_factor),
            center=(float(center.x()), float(center.y())),
            viewport_size=(int(viewport.width()), int(viewport.height())),
            cursor_canvas_point=self._cursor_points.get(pane.pane_id),
            update_origin=str(origin or pane.pane_id),
            update_revision=self._update_revision,
        )

    def apply_state(self, pane_id: str, state: CanvasViewportState) -> bool:
        pane = self._workspace.pane(pane_id)
        if pane is None or state.source_revision != self._source_revision():
            return False
        revision_key = (pane_id, state.update_origin)
        if state.update_revision <= self._last_applied_revision.get(revision_key, -1):
            return False
        view = pane.canvas_view
        scale_changed = not math.isclose(
            CANVAS_ZOOM.clamp(view.scale_factor),
            state.scale,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
        self._applying.add(pane_id)
        try:
            with canvas_viewport_update(view):
                if scale_changed:
                    view.set_scale_factor(state.scale)
                self._apply_center(pane, state.center)
                cursor_setter = getattr(view, "set_linked_cursor_canvas_point", None)
                if callable(cursor_setter):
                    cursor_setter(
                        self._cursor_for_target_pane(
                            source_pane_id=state.pane_id,
                            target_pane_id=pane_id,
                            point=state.cursor_canvas_point,
                        )
                    )
        finally:
            self._applying.discard(pane_id)
        self._last_applied_revision[revision_key] = state.update_revision
        return True

    def synchronize_from_active(self) -> CanvasViewportState | None:
        active = self._workspace.active_pane()
        if active is None:
            return None
        return self.synchronize_from(active.pane_id)

    def synchronize_from(self, pane_id: str) -> CanvasViewportState | None:
        """Propagate viewport state from any linked pane.

        A read-only presentation cannot own document interaction, but it can still
        be the source of a zoom or pan gesture.  Keeping this separate from the
        workspace active pane makes viewport linking bidirectional without making
        processed presentations editable.
        """
        source = self._workspace.pane(pane_id)
        if source is None or not source.linked:
            return None
        state = self.state_for(source.pane_id, origin=source.pane_id)
        self._viewport_sizes[source.pane_id] = state.viewport_size
        self._shared_center = state.center
        for pane in self._workspace.panes():
            if pane is source or not pane.linked:
                continue
            self.apply_state(pane.pane_id, state)
        for pane in self._workspace.panes():
            viewport = pane.scroll_area.viewport()
            self._viewport_sizes[pane.pane_id] = (viewport.width(), viewport.height())
        self.propagation_count += 1
        self.state_propagated.emit(state)
        return state

    def fit_all(self) -> None:
        centers: list[tuple[float, float]] = []
        self._update_revision += 1
        revision = self._update_revision
        for pane in self._workspace.panes():
            view = pane.canvas_view
            surface_state = view.raster_surface_state()
            if not surface_state.has_source:
                continue
            viewport = pane.scroll_area.viewport()
            # An image shown cropped to its markup is fitted by what is shown.
            crop = getattr(view, "image_crop_rect", lambda: None)()
            content_width = crop.width() if crop is not None else surface_state.width
            content_height = crop.height() if crop is not None else surface_state.height
            scale = CANVAS_ZOOM.fit_scale(
                content_width=max(1, content_width),
                content_height=max(1, content_height),
                viewport_width=max(1, viewport.width()),
                viewport_height=max(1, viewport.height()),
            )
            center = ((crop.center().x(), crop.center().y()) if crop is not None
                      else (surface_state.width / 2.0, surface_state.height / 2.0))
            state = CanvasViewportState(
                pane_id=pane.pane_id,
                source_revision=self._source_revision(),
                scale=scale,
                center=center,
                viewport_size=(viewport.width(), viewport.height()),
                cursor_canvas_point=self._cursor_points.get(pane.pane_id),
                update_origin="fit_all",
                update_revision=revision,
            )
            self.apply_state(pane.pane_id, state)
            centers.append(center)
        if centers:
            self._shared_center = centers[0]

    def _attach_pane(self, pane) -> None:
        pane_id = pane.pane_id
        if pane_id in self._attached_panes:
            return
        self._attached_panes.add(pane_id)
        scroll = pane.scroll_area
        view = pane.canvas_view
        viewport = scroll.viewport()
        self._viewport_ids[id(pane)] = pane_id
        self._viewport_ids[id(viewport)] = pane_id
        self._viewport_refs[id(pane)] = weakref.ref(pane)
        self._viewport_refs[id(viewport)] = weakref.ref(viewport)
        self._viewport_sizes[pane_id] = (viewport.width(), viewport.height())
        pane.installEventFilter(self)
        viewport.installEventFilter(self)
        scroll.horizontalScrollBar().valueChanged.connect(
            lambda _value, pid=pane_id: self._on_viewport_changed(
                pid,
                allow_inactive_viewport_only=True,
            )
        )
        scroll.verticalScrollBar().valueChanged.connect(
            lambda _value, pid=pane_id: self._on_viewport_changed(
                pid,
                allow_inactive_viewport_only=True,
            )
        )
        view.view_state_changed.connect(
            lambda _state, pid=pane_id: self._on_viewport_changed(
                pid, view_transaction=True
            )
        )
        pointer_signal = getattr(view, "viewport_pointer_moved", None)
        if pointer_signal is not None:
            pointer_signal.connect(
                lambda event, pid=pane_id: self._on_pointer_moved(pid, event)
            )
        view.mouse_leave_signal.connect(lambda pid=pane_id: self._on_pointer_left(pid))
        view.mouse_wheel_signal.connect(
            lambda event, pid=pane_id: self._zoom_viewport_only_pane(pid, event)
        )
        view.pan_delta_signal.connect(
            lambda delta, pid=pane_id: self._pan_viewport_only_pane(pid, delta)
        )

    def _detach_pane(self, pane_id: str) -> None:
        self._attached_panes.discard(str(pane_id))
        self._cursor_points.pop(str(pane_id), None)
        self._viewport_sizes.pop(str(pane_id), None)
        self._resizing_panes.discard(str(pane_id))
        for identity, owner in tuple(self._viewport_ids.items()):
            if owner != str(pane_id):
                continue
            watched_ref = self._viewport_refs.pop(identity, None)
            watched = watched_ref() if watched_ref is not None else None
            if watched is not None and isValid(watched):
                watched.removeEventFilter(self)
            self._viewport_ids.pop(identity, None)
        if not self._attached_panes:
            self._resize_restore_timer.stop()
            self._resize_restore_pending = False
            self._resizing_panes.clear()
        for key in tuple(self._last_applied_revision):
            if str(pane_id) in key:
                self._last_applied_revision.pop(key, None)

    def eventFilter(self, watched, event):
        if (
            not isinstance(watched, QObject)
            or not isinstance(event, QEvent)
            or not isValid(watched)
        ):
            return False
        pane_id = self._viewport_ids.get(id(watched))
        if (
            pane_id is not None
            and event.type() == QEvent.Type.Resize
            and self._shared_center is not None
        ):
            self._resizing_panes.add(pane_id)
            self._queue_resize_restore()
        return super().eventFilter(watched, event)

    def _queue_resize_restore(self) -> None:
        if self._resize_restore_pending:
            return
        self._resize_restore_pending = True
        self._resize_restore_timer.start(0)

    @Slot()
    def _on_workspace_destroyed(self) -> None:
        self._shared_center = None
        for pane_id in tuple(self._attached_panes):
            self._detach_pane(pane_id)

    @Slot()
    def _finish_resize_restore(self) -> None:
        try:
            if not self._attached_panes or self._shared_center is None:
                return
            panes = self._workspace.panes()
            self._restore_shared_center()
            for pane in panes:
                viewport = pane.scroll_area.viewport()
                self._viewport_sizes[pane.pane_id] = (
                    viewport.width(), viewport.height()
                )
        finally:
            self._resizing_panes.clear()
            self._resize_restore_pending = False

    def _on_viewport_changed(
        self,
        pane_id: str,
        *,
        allow_inactive_viewport_only: bool = False,
        view_transaction: bool = False,
    ) -> None:
        if pane_id in self._applying:
            return
        pane = self._workspace.pane(pane_id)
        if pane is None or not pane.linked:
            return
        viewport = pane.scroll_area.viewport()
        viewport_size = (viewport.width(), viewport.height())
        if view_transaction:
            # A zoom or pan was placed in the current viewport, also when it
            # made the scroll bars appear: its centre is the one to keep, not
            # the centre a pending resize restore saved before it.
            self._resizing_panes.discard(pane_id)
        elif (
            self._shared_center is not None
            and (pane_id in self._resizing_panes
                 or viewport_size != self._viewport_sizes.get(pane_id))
        ):
            self._resizing_panes.add(pane_id)
            self._queue_resize_restore()
            return
        self._viewport_sizes[pane_id] = viewport_size
        if pane.canvas_view.viewport_update_in_progress:
            return
        active = self._workspace.active_pane()
        if active is not None and active.pane_id == pane_id:
            self.synchronize_from(pane_id)
            return
        if allow_inactive_viewport_only and self._is_viewport_only(pane):
            self.synchronize_from(pane_id)

    def _on_pointer_moved(self, pane_id: str, event: object) -> None:
        pane = self._workspace.pane(pane_id)
        if pane is None:
            return
        position = event.position() if hasattr(event, "position") else event
        canvas_point = pane.canvas_view.map_widget_to_canvas(QPointF(position))
        self._cursor_points[pane_id] = (
            float(canvas_point.x()),
            float(canvas_point.y()),
        )
        if pane.linked and (
            self._workspace.active_pane() is pane or self._is_viewport_only(pane)
        ):
            self.synchronize_from(pane_id)

    def _on_pointer_left(self, pane_id: str) -> None:
        self._cursor_points[pane_id] = None
        pane = self._workspace.pane(pane_id)
        if (
            pane is not None
            and pane.linked
            and (self._workspace.active_pane() is pane or self._is_viewport_only(pane))
        ):
            self.synchronize_from(pane_id)

    def _on_active_pane_changed(self, pane) -> None:
        try:
            state = self.state_for(pane.pane_id, origin=pane.pane_id)
        except Exception:
            logger.exception("Failed to capture active canvas pane state")
            return
        self._shared_center = state.center
        if pane.linked:
            self.synchronize_from_active()

    def _on_linked_changed(self, pane_id: str, linked: bool) -> None:
        if not linked:
            return
        active = self._workspace.active_pane()
        if active is None or not active.linked:
            return
        state = self.state_for(active.pane_id, origin=active.pane_id)
        if pane_id == active.pane_id:
            self.synchronize_from_active()
        else:
            self.apply_state(pane_id, state)

    def _on_layout_changed(self, _layout: str) -> None:
        ensure_current = getattr(self._projection_hub, "ensure_current", None)
        for pane in self._workspace.panes():
            self._attach_pane(pane)
            if callable(ensure_current):
                ensure_current(pane.pane_id)
        self._connect_splitters()
        QTimer.singleShot(0, self._restore_shared_center)

    def _on_workspace_committed(self, envelope: object) -> None:
        after = getattr(envelope, "after", None)
        self._on_layout_changed(str(getattr(after, "layout", "")))
        active = self._workspace.active_pane()
        if active is not None:
            self._on_active_pane_changed(active)

    def _on_source_published(
        self,
        _source_revision: int,
        _context_revision: int,
    ) -> None:
        self._shared_center = None
        self._cursor_points.clear()
        self._last_applied_revision.clear()
        for pane in self._workspace.panes():
            setter = getattr(
                pane.canvas_view,
                "set_linked_cursor_canvas_point",
                None,
            )
            if callable(setter):
                setter(None)

    def _connect_splitters(self) -> None:
        for splitter in self._workspace.splitters():
            identity = id(splitter)
            if identity in self._connected_splitters:
                continue
            self._connected_splitters.add(identity)
            splitter.splitterMoved.connect(
                lambda _pos, _index: self._restore_shared_center()
            )
            splitter.destroyed.connect(
                lambda _object=None, key=identity: self._connected_splitters.discard(
                    key
                )
            )

    def _restore_shared_center(self) -> None:
        if self._shared_center is None:
            active = self._workspace.active_pane()
            if active is None:
                return
            self._shared_center = self.state_for(active.pane_id).center
        for pane in self._workspace.panes():
            if not pane.linked:
                continue
            self._applying.add(pane.pane_id)
            try:
                with canvas_viewport_update(pane.canvas_view):
                    self._apply_center(pane, self._shared_center)
            finally:
                self._applying.discard(pane.pane_id)

    def _zoom_viewport_only_pane(self, pane_id: str, event: object) -> None:
        pane = self._workspace.pane(pane_id)
        if pane is None or not self._is_viewport_only(pane):
            return
        view = pane.canvas_view
        position = event.position() if hasattr(event, "position") else QPointF()
        delta = event.angleDelta().y() if hasattr(event, "angleDelta") else 0
        new_scale = CANVAS_ZOOM.wheel_scale(view.scale_factor, delta)
        self._applying.add(pane_id)
        try:
            # The same zoom at the pointer as in the primary pane.
            zoom_at_pointer(view, pane.scroll_area, new_scale, QPointF(position))
        finally:
            self._applying.discard(pane_id)
        self.synchronize_from(pane_id)

    def _pan_viewport_only_pane(self, pane_id: str, delta: QPointF) -> None:
        pane = self._workspace.pane(pane_id)
        if pane is None or not self._is_viewport_only(pane):
            return
        scroll = pane.scroll_area
        self._applying.add(pane_id)
        try:
            with canvas_viewport_update(pane.canvas_view):
                scroll.horizontalScrollBar().setValue(
                    int(round(scroll.horizontalScrollBar().value() - float(delta.x())))
                )
                scroll.verticalScrollBar().setValue(
                    int(round(scroll.verticalScrollBar().value() - float(delta.y())))
                )
        finally:
            self._applying.discard(pane_id)
        self.synchronize_from(pane_id)

    def _is_viewport_only(self, pane) -> bool:
        if bool(getattr(pane, "read_only", False)):
            return True
        view = getattr(pane, "canvas_view", None)
        if view is None or bool(getattr(view, "projection_read_only", False)):
            return True
        status = getattr(pane, "presentation_status", None)
        if status is not None and any(
            bool(getattr(status, name, False))
            for name in ("stale", "canvas_read_only", "unmapped")
        ):
            return True
        checker = getattr(
            self._projection_hub,
            "pane_is_interaction_compatible",
            None,
        )
        return bool(callable(checker) and not checker(pane.pane_id))

    def _apply_center(self, pane, center: tuple[float, float]) -> None:
        viewport = pane.scroll_area.viewport()
        self._place_canvas_point_at_viewport_position(
            pane,
            center,
            QPointF(viewport.rect().center()),
        )

    @staticmethod
    def _place_canvas_point_at_viewport_position(
        pane,
        canvas_point: tuple[float, float],
        viewport_position: QPointF,
    ) -> None:
        place_canvas_point_at_viewport_position(
            pane.canvas_view,
            pane.scroll_area,
            QPointF(float(canvas_point[0]), float(canvas_point[1])),
            viewport_position,
        )

    def _source_revision(self) -> int:
        return int(getattr(self._projection_hub, "source_revision", 0))

    def _cursor_for_target_pane(
        self,
        *,
        source_pane_id: str,
        target_pane_id: str,
        point: tuple[float, float] | None,
    ) -> tuple[float, float] | None:
        if point is None:
            return None
        source = self._workspace.pane(source_pane_id)
        target = self._workspace.pane(target_pane_id)
        if source is None or target is None:
            return None
        source_mapping = _linked_cursor_mapping(source.canvas_view)
        target_mapping = _linked_cursor_mapping(target.canvas_view)
        if source_mapping is None and target_mapping is None:
            return point
        if source_mapping is None or target_mapping is None:
            return None
        if source_mapping["group_ref"] != target_mapping["group_ref"]:
            return None
        canonical = _inverse_map_point(
            source_mapping["canonical_to_presentation_matrix"], point
        )
        if canonical is None:
            return None
        overlap_point = _map_point(
            source_mapping["canonical_to_overlap_matrix"], canonical
        )
        if overlap_point is None or not _point_in_rect(
            overlap_point, source_mapping["valid_rect"]
        ):
            return None
        return _map_point(target_mapping["canonical_to_presentation_matrix"], canonical)


def _linked_cursor_mapping(view) -> dict[str, object] | None:
    getter = getattr(view, "current_presentation_frame", None)
    frame = getter() if callable(getter) else getattr(view, "presentation_frame", None)
    provenance = getattr(frame, "provenance", None)
    if not isinstance(provenance, Mapping):
        return None
    raw = provenance.get("linked_cursor_mapping")
    if not isinstance(raw, Mapping):
        return None
    if str(raw.get("schema_version") or "") != "screph.canvas_linked_cursor_mapping.v1":
        return None
    group_ref = str(raw.get("group_ref") or "").strip()
    canonical_to_presentation = _matrix3(raw.get("canonical_to_presentation_matrix"))
    canonical_to_overlap = _matrix3(raw.get("canonical_to_overlap_matrix"))
    rect = raw.get("valid_rect")
    if (
        not group_ref
        or canonical_to_presentation is None
        or canonical_to_overlap is None
        or not isinstance(rect, Mapping)
    ):
        return None
    try:
        normalized_rect = tuple(
            float(rect[key]) for key in ("x", "y", "width", "height")
        )
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in normalized_rect):
        return None
    if normalized_rect[2] <= 0.0 or normalized_rect[3] <= 0.0:
        return None
    return {
        "group_ref": group_ref,
        "canonical_to_presentation_matrix": canonical_to_presentation,
        "canonical_to_overlap_matrix": canonical_to_overlap,
        "valid_rect": normalized_rect,
    }


def _matrix3(value: object) -> tuple[tuple[float, float, float], ...] | None:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or len(value) != 3
    ):
        return None
    rows: list[tuple[float, float, float]] = []
    try:
        for raw_row in value:
            if (
                not isinstance(raw_row, Sequence)
                or isinstance(raw_row, (str, bytes))
                or len(raw_row) != 3
            ):
                return None
            row = tuple(float(item) for item in raw_row)
            if not all(math.isfinite(item) for item in row):
                return None
            rows.append(row)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return tuple(rows)


def _map_point(matrix, point) -> tuple[float, float] | None:
    x, y = float(point[0]), float(point[1])
    denominator = matrix[2][0] * x + matrix[2][1] * y + matrix[2][2]
    if not math.isfinite(denominator) or abs(denominator) <= 1e-12:
        return None
    mapped = (
        (matrix[0][0] * x + matrix[0][1] * y + matrix[0][2]) / denominator,
        (matrix[1][0] * x + matrix[1][1] * y + matrix[1][2]) / denominator,
    )
    return mapped if all(math.isfinite(item) for item in mapped) else None


def _inverse_map_point(matrix, point) -> tuple[float, float] | None:
    a, b, tx = matrix[0]
    c, d, ty = matrix[1]
    if not (
        math.isclose(matrix[2][0], 0.0, abs_tol=1e-9)
        and math.isclose(matrix[2][1], 0.0, abs_tol=1e-9)
        and math.isclose(matrix[2][2], 1.0, abs_tol=1e-9)
    ):
        return None
    determinant = a * d - b * c
    if not math.isfinite(determinant) or abs(determinant) <= 1e-12:
        return None
    x = float(point[0]) - tx
    y = float(point[1]) - ty
    mapped = ((d * x - b * y) / determinant, (-c * x + a * y) / determinant)
    return mapped if all(math.isfinite(item) for item in mapped) else None


def _point_in_rect(point, rect) -> bool:
    x, y, width, height = rect
    return x <= point[0] < x + width and y <= point[1] < y + height
