"""Axis-aligned detection authoring on Screph's one existing Canvas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QUndoCommand, QUndoStack

from ui_common.undo_stack import destroy_undo_owner_before_collection
from .mutation_guard import MutationUndoStack

from learning_data import (
    DetectionDraftStore,
    DetectionObject,
    DetectionObjectChange,
    DetectionReviewState,
    DetectionSampleStateChange,
    NewDetectionObject,
    SceneDisposition,
)
from screen_selector.selector.application.canvas.interaction.document_interaction import (CanvasDocumentPointerEvent, CanvasPointerPhase)
from screen_selector.selector.application.canvas.projection.overlay_registry import (CanvasOverlayDefinition)
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (CanvasViewAidDefinition, CanvasViewAidDrawContext)
from visual_authoring import GeometryBounds


DETECTION_OVERLAY_ID = "learning_detection"
SELECT_TOOL = "select"
RECTANGLE_TOOL = "rectangle"
_LEFT_BUTTON = int(Qt.MouseButton.LeftButton.value)


def _validate_detection_overlay(payload: object) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("Learning detection overlay must be a mapping")
    objects = payload.get("objects", ())
    if not isinstance(objects, (tuple, list)) or not all(
        isinstance(item, Mapping) for item in objects
    ):
        raise TypeError("Learning detection overlay objects must be mappings")
    draft = payload.get("draft")
    if draft is not None and not isinstance(draft, Mapping):
        raise TypeError("Learning detection draft must be a mapping or None")


def _normalize_detection_overlay(payload: object) -> dict:
    _validate_detection_overlay(payload)
    return dict(payload)


def _overlay_rect(item: Mapping) -> QRectF:
    bbox = item["bbox"]
    return QRectF(
        float(bbox["x"]),
        float(bbox["y"]),
        float(bbox["w"]),
        float(bbox["h"]),
    )


def _draw_detection_overlay(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if not payload:
        return
    scale = max(0.05, float(context.scale_factor))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for item in payload.get("objects", ()):
        color = QColor(str(item.get("color") or "#22c55e"))
        if not color.isValid():
            color = QColor("#22c55e")
        selected = bool(item.get("selected"))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, (3.0 if selected else 1.7) / scale))
        rect = _overlay_rect(item)
        painter.drawRect(rect)
        if selected:
            handle_size = 7.0 / scale
            half = handle_size / 2.0
            painter.setBrush(color)
            for point in (
                rect.topLeft(),
                QPointF(rect.center().x(), rect.top()),
                rect.topRight(),
                QPointF(rect.right(), rect.center().y()),
                rect.bottomRight(),
                QPointF(rect.center().x(), rect.bottom()),
                rect.bottomLeft(),
                QPointF(rect.left(), rect.center().y()),
            ):
                painter.drawRect(
                    QRectF(
                        point.x() - half,
                        point.y() - half,
                        handle_size,
                        handle_size,
                    )
                )

        label = str(item.get("class_name") or item.get("class_id") or "")
        if label:
            font = QFont(painter.font())
            font.setPixelSize(max(1, round(12 / scale)))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            padding = 3.0 / scale
            label_width = metrics.horizontalAdvance(label) + padding * 2
            label_height = metrics.height() + padding
            label_rect = QRectF(
                rect.left(),
                max(0.0, rect.top() - label_height),
                label_width,
                label_height,
            )
            fill = QColor(color)
            fill.setAlpha(220)
            painter.fillRect(label_rect, fill)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                label_rect.adjusted(padding, 0.0, -padding, 0.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )

    draft = payload.get("draft")
    if draft:
        color = QColor(str(draft.get("color") or "#22d3ee"))
        fill = QColor(color)
        fill.setAlpha(28)
        painter.setBrush(fill)
        painter.setPen(QPen(color, 2.0 / scale, Qt.PenStyle.DashLine))
        painter.drawRect(_overlay_rect(draft))


def _hit_test_detection_overlay(payload: object, point: QPointF) -> dict | None:
    if not payload:
        return None
    containing = []
    for item in payload.get("objects", ()):
        rect = _overlay_rect(item)
        if rect.contains(point):
            containing.append((rect.width() * rect.height(), item))
    if not containing:
        return None
    _area, item = min(containing, key=lambda pair: pair[0])
    return {
        "object_id": str(item.get("object_id") or ""),
        "class_id": str(item.get("class_id") or ""),
    }


_OVERLAY_DEFINITION = CanvasOverlayDefinition(
    DETECTION_OVERLAY_ID,
    1,
    lambda _payload: {},
    _validate_detection_overlay,
    z_order=145,
)
_VIEW_AID_DEFINITION = CanvasViewAidDefinition(
    DETECTION_OVERLAY_ID,
    "view_aids",
    _normalize_detection_overlay,
    _draw_detection_overlay,
    _hit_test_detection_overlay,
    145,
)


@dataclass(slots=True)
class _RectangleDraft:
    sample_id: str
    class_id: str
    start: tuple[float, float]
    current: tuple[float, float]

    @property
    def bounds(self) -> GeometryBounds:
        x1, y1 = self.start
        x2, y2 = self.current
        return GeometryBounds(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


@dataclass(slots=True)
class _ObjectTransformDraft:
    object_id: str
    original: GeometryBounds
    start: tuple[float, float]
    current: tuple[float, float]
    left: bool = False
    top: bool = False
    right: bool = False
    bottom: bool = False

    @property
    def moving(self) -> bool:
        return not (self.left or self.top or self.right or self.bottom)


class _CreateObjectCommand(QUndoCommand):
    def __init__(
        self,
        owner: "DetectionCanvasController",
        created: DetectionObject,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Добавить рамку объекта"))
        self._owner = owner
        self._created = created
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.add_object(
                self._created.as_new(),
                expected_revision=store.revision,
            )
        self._owner._after_object_change(
            selected_object_id=self._created.object_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.delete_object(
            self._created.object_id,
            expected_revision=store.revision,
        )
        self._owner._after_object_change(selected_object_id="")


class _DeleteObjectCommand(QUndoCommand):
    def __init__(
        self,
        owner: "DetectionCanvasController",
        existing: DetectionObject,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Удалить рамку объекта"))
        self._owner = owner
        self._existing = existing
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.delete_object(
                self._existing.object_id,
                expected_revision=store.revision,
            )
        self._owner._after_object_change(selected_object_id="")

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        restored = store.add_object(
            self._existing.as_new(),
            expected_revision=store.revision,
        )
        self._owner._after_object_change(selected_object_id=restored.object_id)


class _EmptySceneCommand(QUndoCommand):
    def __init__(self, owner: "DetectionCanvasController") -> None:
        super().__init__(QCoreApplication.translate(
            "LearningMessages",
            "Отметить изображение без объектов",
        ))
        self._owner = owner
        self._sample_id = owner.current_sample_id
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.set_scene_disposition(
                self._sample_id,
                SceneDisposition.EMPTY,
                expected_revision=store.revision,
            )
        self._owner._after_object_change(selected_object_id="")

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.set_scene_disposition(
            self._sample_id,
            SceneDisposition.UNANNOTATED,
            expected_revision=store.revision,
        )
        self._owner._after_object_change(selected_object_id="")


class _UpdateObjectCommand(QUndoCommand):
    def __init__(
        self,
        owner: "DetectionCanvasController",
        change: DetectionObjectChange,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Изменить рамку объекта"))
        self._owner = owner
        self._change = change
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.update_object(
                self._change.after.object_id,
                class_id=self._change.after.class_id,
                bounds=self._change.after.bounds,
                expected_revision=store.revision,
            )
        self._owner._after_object_change(
            selected_object_id=self._change.after.object_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.update_object(
            self._change.before.object_id,
            class_id=self._change.before.class_id,
            bounds=self._change.before.bounds,
            expected_revision=store.revision,
        )
        self._owner._after_object_change(
            selected_object_id=self._change.before.object_id
        )


class _UpdateSampleWorkflowCommand(QUndoCommand):
    def __init__(
        self,
        owner: "DetectionCanvasController",
        change: DetectionSampleStateChange,
        text: str,
    ) -> None:
        super().__init__(text)
        self._owner = owner
        self._change = change
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.update_sample_workflow(
                self._change.sample_id,
                excluded=self._change.after.excluded,
                review_state=self._change.after.review_state,
                expected_revision=store.revision,
            )
        self._owner._after_object_change(
            selected_object_id=self._owner.selected_object_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.update_sample_workflow(
            self._change.sample_id,
            excluded=self._change.before.excluded,
            review_state=self._change.before.review_state,
            expected_revision=store.revision,
        )
        self._owner._after_object_change(
            selected_object_id=self._owner.selected_object_id
        )


class DetectionCanvasController(QObject):
    """Own detection commands and overlays without creating Selector objects."""

    objects_changed = Signal(str, object)
    selection_changed = Signal(str)
    tool_changed = Signal(str)
    undo_stack_changed = Signal(object)
    operation_failed = Signal(str)

    # Reclaimed by the cyclic collector, the owner is destroyed on the C++ side
    # before any wrapper of its undo stacks is cleared; see ui_common.undo_stack.
    _destroy_before_collection = staticmethod(destroy_undo_owner_before_collection)

    def __del__(self) -> None:
        self._destroy_before_collection(self)

    def __init__(self, canvas_controller, workspace, *, parent=None) -> None:
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._workspace = workspace
        self._projection_hub = canvas_controller.projection_hub
        self._mutation_guard = None
        self._store: DetectionDraftStore | None = None
        self._current_sample_id = ""
        self._current_class_id = ""
        self._selected_object_id = ""
        self._tool = SELECT_TOOL
        self._draft: _RectangleDraft | None = None
        self._transform: _ObjectTransformDraft | None = None
        self._active = False
        self._undo_stacks: dict[str, QUndoStack] = {}

        self._projection_hub.register_overlay_definition(_OVERLAY_DEFINITION)
        workspace.register_pane_initializer(self, self._register_pane)

    @property
    def tool(self) -> str:
        return self._tool

    @property
    def current_class_id(self) -> str:
        return self._current_class_id

    @property
    def selected_object_id(self) -> str:
        return self._selected_object_id

    @property
    def current_sample_id(self) -> str:
        return self._current_sample_id

    @property
    def has_pending_annotation(self) -> bool:
        return self._draft is not None or self._transform is not None

    @property
    def undo_stack(self) -> QUndoStack | None:
        return self._undo_stacks.get(self._current_sample_id)

    def bind(self, store: DetectionDraftStore | None) -> None:
        if self._active and store is not self._store:
            self.cancel_canvas_interaction("dataset_changed")
        self._store = store
        self._current_sample_id = ""
        self._selected_object_id = ""
        for stack in self._undo_stacks.values():
            stack.deleteLater()
        self._undo_stacks.clear()
        classes = store.list_classes() if store is not None else ()
        self._current_class_id = classes[0].class_id if classes else ""
        self._publish_overlay()

    def reload_current_sample(self) -> None:
        """Reload an external annotation import and reset incompatible undo history."""

        sample_id = self._current_sample_id
        self.cancel_canvas_interaction("annotations_imported")
        for stack in self._undo_stacks.values():
            stack.deleteLater()
        self._undo_stacks.clear()
        self._selected_object_id = ""
        classes = self.require_store().list_classes()
        if self._current_class_id not in {item.class_id for item in classes}:
            self._current_class_id = classes[0].class_id if classes else ""
        if sample_id:
            self.open_sample(sample_id)
            self.objects_changed.emit(
                sample_id,
                self.require_store().list_objects(sample_id),
            )
        else:
            self._publish_overlay()

    def activate(self) -> None:
        if self._active:
            return
        self._active = True
        self._publish_overlay()

    def deactivate(self) -> None:
        if not self._active:
            return
        if self._canvas_controller.document_tool_handler is self:
            self._canvas_controller.set_document_tool_handler(None)
        else:
            self.cancel_canvas_interaction("learning_deactivated")
        self._active = False
        self._current_sample_id = ""
        self._selected_object_id = ""
        self._publish_overlay()

    def open_sample(self, sample_id: str) -> None:
        store = self.require_store()
        store.get_sample(sample_id)
        self.cancel_canvas_interaction("sample_changed")
        self._current_sample_id = str(sample_id)
        objects = store.list_objects(sample_id)
        if self._selected_object_id not in {item.object_id for item in objects}:
            self._selected_object_id = ""
        stack = self._undo_stacks.get(sample_id)
        if stack is None:
            stack = MutationUndoStack(self, can_mutate=self.mutation_available)
            self._undo_stacks[sample_id] = stack
        self.undo_stack_changed.emit(stack)
        self._publish_overlay()

    def set_tool(self, tool: str) -> None:
        normalized = str(tool or "").strip()
        if normalized not in {SELECT_TOOL, RECTANGLE_TOOL}:
            raise ValueError(f"Unsupported detection Canvas tool: {tool}")
        if normalized != SELECT_TOOL and not self.mutation_available():
            return
        if normalized != self._tool:
            self.cancel_canvas_interaction("tool_changed")
            self._tool = normalized
            self.tool_changed.emit(normalized)
        if self._active:
            self._canvas_controller.set_document_tool_handler(self)

    def set_current_class(self, class_id: str) -> None:
        store = self.require_store()
        classes = {item.class_id for item in store.list_classes()}
        if class_id not in classes:
            raise KeyError(class_id)
        self._current_class_id = class_id

    def select_object(self, object_id: str) -> None:
        normalized = str(object_id or "")
        if normalized:
            existing = self.require_store().get_object(normalized)
            if existing.sample_id != self._current_sample_id:
                raise ValueError("object belongs to another sample")
        if normalized == self._selected_object_id:
            return
        self._selected_object_id = normalized
        self.selection_changed.emit(normalized)
        self._publish_overlay()

    def delete_selected(self) -> bool:
        if not self._selected_object_id:
            return False
        store = self.require_mutable_store()
        existing = store.delete_object(
            self._selected_object_id,
            expected_revision=store.revision,
        )
        stack = self._require_undo_stack()
        stack.push(_DeleteObjectCommand(self, existing))
        return True

    def mark_current_empty(self) -> None:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a detection sample before marking it empty")
        store.set_scene_disposition(
            self._current_sample_id,
            SceneDisposition.EMPTY,
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(_EmptySceneCommand(self))

    def set_current_excluded(self, excluded: bool) -> None:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a detection sample before changing inclusion")
        change = store.update_sample_workflow(
            self._current_sample_id,
            excluded=excluded,
            expected_revision=store.revision,
        )
        if change.changed:
            self._require_undo_stack().push(
                _UpdateSampleWorkflowCommand(
                    self,
                    change,
                    QCoreApplication.translate("LearningMessages", "Исключить изображение") if excluded else QCoreApplication.translate(
                        "LearningMessages",
                        "Вернуть изображение",
                    ),
                )
            )

    def set_current_review_state(self, state: DetectionReviewState) -> None:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a detection sample before review")
        resolved = DetectionReviewState(state)
        change = store.update_sample_workflow(
            self._current_sample_id,
            review_state=resolved,
            expected_revision=store.revision,
        )
        if change.changed:
            labels = {
                DetectionReviewState.UNREVIEWED: QCoreApplication.translate(
                    "LearningMessages",
                    "Снять отметку проверки",
                ),
                DetectionReviewState.NEEDS_REVIEW: QCoreApplication.translate(
                    "LearningMessages",
                    "Отметить для проверки",
                ),
                DetectionReviewState.APPROVED: QCoreApplication.translate(
                    "LearningMessages",
                    "Подтвердить разметку",
                ),
            }
            self._require_undo_stack().push(
                _UpdateSampleWorkflowCommand(self, change, labels[resolved])
            )

    def update_selected(
        self,
        *,
        class_id: str | None = None,
        bounds: GeometryBounds | None = None,
    ) -> bool:
        if not self._selected_object_id:
            return False
        store = self.require_mutable_store()
        change = store.update_object(
            self._selected_object_id,
            class_id=class_id,
            bounds=bounds,
            expected_revision=store.revision,
        )
        if not change.changed:
            return False
        self._require_undo_stack().push(_UpdateObjectCommand(self, change))
        return True

    def handle_canvas_pointer_event(self, event: CanvasDocumentPointerEvent) -> None:
        if not self._matches_current_source(event):
            return
        if (
            event.source_revision != self._projection_hub.source_revision
            or event.context_revision != self._projection_hub.context_revision
        ):
            self.cancel_canvas_interaction("stale_canvas_projection")
            return
        if event.phase is CanvasPointerPhase.PRESS:
            self._handle_press(event)
        elif event.phase is CanvasPointerPhase.MOVE:
            self._handle_move(event)
        elif event.phase is CanvasPointerPhase.RELEASE:
            self._handle_release(event)

    def try_begin_canvas_pointer(self, event: CanvasDocumentPointerEvent) -> bool:
        if not self._matches_current_source(event):
            return False
        if event.phase is CanvasPointerPhase.MOVE:
            return True
        if event.phase is not CanvasPointerPhase.PRESS or event.button != _LEFT_BUTTON:
            return False
        point = self._point_inside_sample(event)
        if point is None:
            return False
        if self._tool == RECTANGLE_TOOL:
            return bool(self._current_class_id)
        return bool(self._object_at(point))

    def handle_canvas_key_event(self, event) -> bool:
        if not self._active:
            return False
        if event.key() == Qt.Key.Key_Delete:
            handled = self.delete_selected()
            if handled:
                event.accept()
            return handled
        if event.key() == Qt.Key.Key_Escape:
            had_state = self._draft is not None or bool(self._selected_object_id)
            self.cancel_canvas_interaction("escape")
            self.select_object("")
            if had_state:
                event.accept()
            return had_state
        if event.key() == Qt.Key.Key_R:
            self.set_tool(RECTANGLE_TOOL)
            event.accept()
            return True
        if event.key() == Qt.Key.Key_V:
            self.set_tool(SELECT_TOOL)
            event.accept()
            return True
        return False

    def cancel_canvas_interaction(self, _reason: str) -> bool:
        if self._draft is not None or self._transform is not None:
            self._draft = None
            self._transform = None
            self._publish_overlay()
        return True

    def set_mutation_guard(self, guard) -> None:
        self._mutation_guard = guard

    def mutation_available(self) -> bool:
        return self._mutation_guard is None or bool(self._mutation_guard())

    def require_mutable_store(self):
        if not self.mutation_available():
            raise ValueError(self.tr("Learning dataset editing is unavailable in the current program mode"))
        return self.require_store()

    def require_store(self) -> DetectionDraftStore:
        if self._store is None:
            raise RuntimeError("Detection dataset is not bound")
        return self._store

    def _matches_current_source(self, event: CanvasDocumentPointerEvent) -> bool:
        if (
            event.source_revision != self._projection_hub.source_revision
            or event.context_revision != self._projection_hub.context_revision
        ):
            return False
        return self._current_source_matches_sample()

    def _current_source_matches_sample(self) -> bool:
        if not self._active or self._store is None or not self._current_sample_id:
            return False
        source = getattr(self._canvas_controller, "image_source", None)
        context = getattr(source, "context", None)
        if context is None:
            return False
        sample = self._store.get_sample(self._current_sample_id)
        metadata = dict(getattr(context, "metadata", {}) or {})
        size = dict(getattr(context, "raw_size_px", {}) or {})
        return (
            metadata.get("source_mode") == "learning"
            and str(metadata.get("dataset_id") or "") == self._store.draft_id
            and str(metadata.get("sample_id") or "") == sample.sample_id
            and str(getattr(context, "source_image_ref", "") or "")
            == sample.artifact_ref
            and str(getattr(context, "source_image_sha256", "") or "")
            == sample.content_sha256
            and int(size.get("w", 0) or 0) == sample.width
            and int(size.get("h", 0) or 0) == sample.height
        )

    def _handle_press(self, event: CanvasDocumentPointerEvent) -> None:
        if not self.mutation_available():
            self.cancel_canvas_interaction("learning_mutation_blocked")
            point = self._point_inside_sample(event)
            if point is not None:
                self.select_object(self._object_at(point))
            return
        if event.button != _LEFT_BUTTON:
            return
        point = self._point_inside_sample(event)
        if point is None:
            return
        if self._tool == RECTANGLE_TOOL and self._current_class_id:
            self._draft = _RectangleDraft(
                self._current_sample_id,
                self._current_class_id,
                point,
                point,
            )
            self._publish_overlay()
            return
        object_id = self._object_at(point)
        self.select_object(object_id)
        if object_id:
            existing = self.require_store().get_object(object_id)
            tolerance = self._handle_tolerance(event.pane_id)
            left = abs(point[0] - existing.bounds.left) <= tolerance
            right = abs(point[0] - existing.bounds.right) <= tolerance
            top = abs(point[1] - existing.bounds.top) <= tolerance
            bottom = abs(point[1] - existing.bounds.bottom) <= tolerance
            self._transform = _ObjectTransformDraft(
                object_id=object_id,
                original=existing.bounds,
                start=point,
                current=point,
                left=left,
                top=top,
                right=right,
                bottom=bottom,
            )

    def _handle_move(self, event: CanvasDocumentPointerEvent) -> None:
        if self._draft is not None:
            self._draft.current = self._clamped_point(event)
            self._publish_overlay()
        elif self._transform is not None:
            self._transform.current = self._clamped_point(event)
            self._publish_overlay()

    def _handle_release(self, event: CanvasDocumentPointerEvent) -> None:
        if self._transform is not None:
            transform = self._transform
            transform.current = self._clamped_point(event)
            bounds = self._transformed_bounds(transform)
            self._transform = None
            if bounds != transform.original:
                try:
                    self.update_selected(bounds=bounds)
                except Exception as error:
                    self._publish_overlay()
                    self.operation_failed.emit(str(error))
                    raise
            else:
                self._publish_overlay()
            return
        draft = self._draft
        if draft is None:
            return
        draft.current = self._clamped_point(event)
        self._draft = None
        bounds = draft.bounds
        if bounds.width < 2.0 or bounds.height < 2.0:
            self.select_object(self._object_at(draft.current))
            self._publish_overlay()
            return
        definition = NewDetectionObject(
            object_id=f"object:{uuid4().hex}",
            sample_id=draft.sample_id,
            class_id=draft.class_id,
            bounds=bounds,
        )
        try:
            store = self.require_mutable_store()
            created = store.add_object(
                definition,
                expected_revision=store.revision,
            )
            self._require_undo_stack().push(_CreateObjectCommand(self, created))
        except Exception as error:
            self._publish_overlay()
            self.operation_failed.emit(str(error))
            raise

    def _point_inside_sample(
        self,
        event: CanvasDocumentPointerEvent,
    ) -> tuple[float, float] | None:
        sample = self.require_store().get_sample(self._current_sample_id)
        if not (0.0 <= event.canvas_x <= sample.width and 0.0 <= event.canvas_y <= sample.height):
            return None
        return (event.canvas_x, event.canvas_y)

    def _clamped_point(
        self,
        event: CanvasDocumentPointerEvent,
    ) -> tuple[float, float]:
        sample = self.require_store().get_sample(self._current_sample_id)
        return (
            min(float(sample.width), max(0.0, event.canvas_x)),
            min(float(sample.height), max(0.0, event.canvas_y)),
        )

    def _object_at(self, point: tuple[float, float]) -> str:
        containing = tuple(
            item
            for item in self.require_store().list_objects(self._current_sample_id)
            if item.bounds.contains_point(point)
        )
        if not containing:
            return ""
        return min(
            containing,
            key=lambda item: item.bounds.width * item.bounds.height,
        ).object_id

    def _handle_tolerance(self, pane_id: str) -> float:
        pane = self._workspace.pane(pane_id)
        scale = float(getattr(getattr(pane, "canvas_view", None), "scale_factor", 1.0))
        return 7.0 / max(0.05, scale)

    def _transformed_bounds(
        self,
        draft: _ObjectTransformDraft,
    ) -> GeometryBounds:
        sample = self.require_store().get_sample(self._current_sample_id)
        current_x, current_y = draft.current
        original = draft.original
        if draft.moving:
            dx = current_x - draft.start[0]
            dy = current_y - draft.start[1]
            left = min(max(0.0, original.left + dx), sample.width - original.width)
            top = min(max(0.0, original.top + dy), sample.height - original.height)
            return GeometryBounds(
                left,
                top,
                left + original.width,
                top + original.height,
            )
        left, top, right, bottom = original.as_tuple()
        if draft.left:
            left = min(max(0.0, current_x), right - 2.0)
        if draft.right:
            right = max(min(float(sample.width), current_x), left + 2.0)
        if draft.top:
            top = min(max(0.0, current_y), bottom - 2.0)
        if draft.bottom:
            bottom = max(min(float(sample.height), current_y), top + 2.0)
        return GeometryBounds(left, top, right, bottom)

    def _require_undo_stack(self) -> QUndoStack:
        stack = self.undo_stack
        if stack is None:
            raise RuntimeError("Open a detection sample before editing")
        return stack

    def _after_object_change(self, *, selected_object_id: str) -> None:
        self._selected_object_id = selected_object_id
        self.selection_changed.emit(selected_object_id)
        self._publish_overlay()
        if self._store is not None and self._current_sample_id:
            self.objects_changed.emit(
                self._current_sample_id,
                self._store.list_objects(self._current_sample_id),
            )

    def _register_pane(self, pane) -> None:
        pane.canvas_view.register_view_aid(
            _VIEW_AID_DEFINITION,
            initial_payload={},
        )

    def _publish_overlay(self) -> None:
        payload = self._overlay_payload()
        self._projection_hub.publish_named_overlay(
            DETECTION_OVERLAY_ID,
            payload,
            scope="canonical",
            source_revision=self._projection_hub.source_revision,
            context_revision=self._projection_hub.context_revision,
        )

    def _overlay_payload(self) -> dict:
        if not self._current_source_matches_sample():
            return {}
        classes = {item.class_id: item for item in self._store.list_classes()}
        objects = tuple(
            {
                "object_id": item.object_id,
                "class_id": item.class_id,
                "class_name": classes[item.class_id].name,
                "color": classes[item.class_id].color,
                "bbox": item.bounds.to_bbox_payload(),
                "selected": item.object_id == self._selected_object_id,
            }
            for item in self._store.list_objects(self._current_sample_id)
        )
        draft = self._draft
        draft_payload = None
        if draft is not None:
            class_definition = classes.get(draft.class_id)
            draft_payload = {
                "bbox": draft.bounds.to_bbox_payload(),
                "color": (
                    class_definition.color if class_definition is not None else "#22d3ee"
                ),
            }
        transform = self._transform
        if transform is not None:
            selected = self._store.get_object(transform.object_id)
            class_definition = classes.get(selected.class_id)
            draft_payload = {
                "bbox": self._transformed_bounds(transform).to_bbox_payload(),
                "color": (
                    class_definition.color if class_definition is not None else "#22d3ee"
                ),
            }
        return {
            "sample_id": self._current_sample_id,
            "objects": objects,
            "draft": draft_payload,
        }


__all__ = [
    "DETECTION_OVERLAY_ID",
    "RECTANGLE_TOOL",
    "SELECT_TOOL",
    "DetectionCanvasController",
]
