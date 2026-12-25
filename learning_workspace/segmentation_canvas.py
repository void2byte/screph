"""Instance-mask authoring on Screph's one existing Canvas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QUndoCommand,
    QUndoStack,
)

from ui_common.undo_stack import destroy_undo_owner_before_collection
from .mutation_guard import MutationUndoStack

from learning_data import (
    BinaryInstanceMask,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationInstance,
    SegmentationInstanceChange,
    SegmentationReviewState,
    SegmentationSampleStateChange,
    SegmentationSceneDisposition,
    SegmentationSourceKind,
    brush_disk_indices,
    edit_instance_mask,
    rasterize_simple_polygon,
)
from screen_selector.selector.application.canvas.interaction.document_interaction import (CanvasDocumentPointerEvent, CanvasPointerPhase)
from screen_selector.selector.application.canvas.projection.overlay_registry import (CanvasOverlayDefinition)
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (CanvasViewAidDefinition, CanvasViewAidDrawContext)

SEGMENTATION_OVERLAY_ID = "learning_segmentation"
SELECT_TOOL = "select"
POLYGON_TOOL = "polygon"
BRUSH_ADD_TOOL = "brush_add"
BRUSH_ERASE_TOOL = "brush_erase"
PROMPT_POSITIVE_TOOL = "prompt_positive"
PROMPT_NEGATIVE_TOOL = "prompt_negative"
PROMPT_BOX_TOOL = "prompt_box"
_LEFT_BUTTON = int(Qt.MouseButton.LeftButton.value)


def binary_mask_to_painter_path(
    mask: BinaryInstanceMask,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> QPainterPath:
    """Convert exact source pixels to a Canvas path without polygon approximation."""

    if not isinstance(mask, BinaryInstanceMask):
        raise TypeError("mask must be BinaryInstanceMask")
    path = QPainterPath()
    for y in range(mask.height):
        x = 0
        while x < mask.width:
            while x < mask.width and not mask.contains_pixel(x, y):
                x += 1
            start = x
            while x < mask.width and mask.contains_pixel(x, y):
                x += 1
            if x > start:
                path.addRect(
                    float(origin_x + start),
                    float(origin_y + y),
                    float(x - start),
                    1.0,
                )
    return path.simplified()


def _validate_segmentation_overlay(payload: object) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("Learning segmentation overlay must be a mapping")
    instances = payload.get("instances", ())
    if not isinstance(instances, (tuple, list)) or not all(
        isinstance(item, Mapping) and isinstance(item.get("path"), QPainterPath)
        for item in instances
    ):
        raise TypeError("Learning segmentation instances must contain paths")
    polygon = payload.get("polygon")
    if polygon is not None and not isinstance(polygon, Mapping):
        raise TypeError("Learning segmentation polygon must be a mapping or None")
    brush = payload.get("brush")
    if brush is not None and not isinstance(brush, Mapping):
        raise TypeError("Learning segmentation brush must be a mapping or None")
    prompt = payload.get("prompt")
    if prompt is not None and not isinstance(prompt, Mapping):
        raise TypeError("Learning segmentation prompt must be a mapping or None")


def _normalize_segmentation_overlay(payload: object) -> dict:
    _validate_segmentation_overlay(payload)
    return dict(payload)


def _valid_color(value: object, fallback: str = "#22c55e") -> QColor:
    color = QColor(str(value or fallback))
    return color if color.isValid() else QColor(fallback)


def _draw_segmentation_overlay(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if not payload:
        return
    scale = max(0.05, float(context.scale_factor))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for item in payload.get("instances", ()):
        path = item["path"]
        color = _valid_color(item.get("color"))
        selected = bool(item.get("selected"))
        fill = QColor(color)
        fill.setAlpha(88 if selected else 58)
        painter.fillPath(path, fill)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, (3.0 if selected else 1.4) / scale))
        painter.drawPath(path)

        label = str(item.get("class_name") or item.get("class_id") or "")
        bounds = path.boundingRect()
        if label and not bounds.isEmpty():
            font = QFont(painter.font())
            font.setPixelSize(max(1, round(12 / scale)))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            padding = 3.0 / scale
            label_height = metrics.height() + padding
            label_rect = QRectF(
                bounds.left(),
                max(0.0, bounds.top() - label_height),
                metrics.horizontalAdvance(label) + padding * 2,
                label_height,
            )
            label_fill = QColor(color)
            label_fill.setAlpha(220)
            painter.fillRect(label_rect, label_fill)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                label_rect.adjusted(padding, 0.0, -padding, 0.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )

    polygon = payload.get("polygon")
    if polygon:
        color = _valid_color(polygon.get("color"), "#22d3ee")
        points = [QPointF(float(x), float(y)) for x, y in polygon.get("points", ())]
        cursor = polygon.get("cursor")
        preview = list(points)
        if cursor is not None:
            preview.append(QPointF(float(cursor[0]), float(cursor[1])))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 2.0 / scale, Qt.PenStyle.DashLine))
        if len(preview) >= 2:
            painter.drawPolyline(QPolygonF(preview))
        painter.setBrush(color)
        radius = 3.5 / scale
        for point in points:
            painter.drawEllipse(point, radius, radius)

    brush = payload.get("brush")
    if brush:
        color = _valid_color(
            brush.get("color"),
            "#ef4444" if brush.get("erasing") else "#22d3ee",
        )
        radius = float(brush.get("radius") or 1.0)
        points = [QPointF(float(x), float(y)) for x, y in brush.get("points", ())]
        if points:
            stroke = QColor(color)
            stroke.setAlpha(125)
            pen = QPen(stroke, radius * 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            if len(points) == 1:
                painter.setBrush(stroke)
                painter.drawEllipse(points[0], radius, radius)
            else:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolyline(QPolygonF(points))
        cursor = brush.get("cursor")
        if cursor is not None:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 1.5 / scale))
            painter.drawEllipse(
                QPointF(float(cursor[0]), float(cursor[1])),
                radius,
                radius,
            )

    prompt = payload.get("prompt")
    if prompt:
        box = prompt.get("box")
        if box is not None:
            x1, y1, x2, y2 = (float(value) for value in box)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#22d3ee"), 2.0 / scale, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(x1, y1, x2 - x1, y2 - y1))
        radius = 7.0 / scale
        glyph = 3.5 / scale
        for x, y, label in prompt.get("points", ()):
            center = QPointF(float(x), float(y))
            color = QColor("#16a34a" if int(label) == 1 else "#dc2626")
            painter.setBrush(color)
            painter.setPen(QPen(QColor("#ffffff"), 1.5 / scale))
            painter.drawEllipse(center, radius, radius)
            painter.drawLine(
                QPointF(center.x() - glyph, center.y()),
                QPointF(center.x() + glyph, center.y()),
            )
            if int(label) == 1:
                painter.drawLine(
                    QPointF(center.x(), center.y() - glyph),
                    QPointF(center.x(), center.y() + glyph),
                )


def _hit_test_segmentation_overlay(payload: object, point: QPointF) -> dict | None:
    if not payload:
        return None
    for item in reversed(tuple(payload.get("instances", ()))):
        if item["path"].contains(point):
            return {
                "instance_id": str(item.get("instance_id") or ""),
                "class_id": str(item.get("class_id") or ""),
            }
    return None


_OVERLAY_DEFINITION = CanvasOverlayDefinition(
    SEGMENTATION_OVERLAY_ID,
    1,
    lambda _payload: {},
    _validate_segmentation_overlay,
    z_order=146,
)
_VIEW_AID_DEFINITION = CanvasViewAidDefinition(
    SEGMENTATION_OVERLAY_ID,
    "view_aids",
    _normalize_segmentation_overlay,
    _draw_segmentation_overlay,
    _hit_test_segmentation_overlay,
    146,
)


@dataclass(slots=True)
class _PolygonDraft:
    sample_id: str
    class_id: str
    points: list[tuple[float, float]] = field(default_factory=list)
    cursor: tuple[float, float] | None = None


@dataclass(slots=True)
class _BrushDraft:
    sample_id: str
    class_id: str
    existing: SegmentationInstance | None
    foreground: bool
    indices: set[int] = field(default_factory=set)
    points: list[tuple[float, float]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SegmentationPromptState:
    sample_id: str
    points: tuple[tuple[float, float, int], ...]
    box: tuple[float, float, float, float] | None

    @property
    def ready(self) -> bool:
        return bool(self.sample_id and (self.points or self.box is not None))


@dataclass(slots=True)
class _PromptBoxDraft:
    start: tuple[float, float]
    current: tuple[float, float]


class _CreateInstanceCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        created: SegmentationInstance,
        previous_disposition: SegmentationSceneDisposition,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Добавить маску объекта"))
        self._owner = owner
        self._created = created
        self._previous_disposition = previous_disposition
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.add_instance(
                self._created.as_new(),
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(
            selected_instance_id=self._created.instance_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.delete_instance(
            self._created.instance_id,
            expected_revision=store.revision,
        )
        if self._previous_disposition is not SegmentationSceneDisposition.UNANNOTATED:
            store.set_scene_disposition(
                self._created.sample_id,
                self._previous_disposition,
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(selected_instance_id="")


class _CreateInstancesCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        created: tuple[SegmentationInstance, ...],
        previous_disposition: SegmentationSceneDisposition,
    ) -> None:
        super().__init__(QCoreApplication.translate(
            "LearningMessages",
            "Принять предложения модели",
        ))
        self._owner = owner
        self._created = created
        self._previous_disposition = previous_disposition
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.add_instances(
                (item.as_new() for item in self._created),
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(
            selected_instance_id=self._created[-1].instance_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.delete_instances(
            (item.instance_id for item in self._created),
            expected_revision=store.revision,
        )
        if self._previous_disposition is not SegmentationSceneDisposition.UNANNOTATED:
            store.set_scene_disposition(
                self._created[0].sample_id,
                self._previous_disposition,
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(selected_instance_id="")


class _DeleteInstanceCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        existing: SegmentationInstance,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Удалить маску объекта"))
        self._owner = owner
        self._existing = existing
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.delete_instance(
                self._existing.instance_id,
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(selected_instance_id="")

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        restored = store.add_instance(
            self._existing.as_new(),
            expected_revision=store.revision,
        )
        self._owner._after_instance_change(selected_instance_id=restored.instance_id)


class _DeleteInstancesCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        existing: tuple[SegmentationInstance, ...],
    ) -> None:
        super().__init__(QCoreApplication.translate(
            "LearningMessages",
            "Исправить решение по предложениям модели",
        ))
        self._owner = owner
        self._existing = existing
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.delete_instances(
                (item.instance_id for item in self._existing),
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(selected_instance_id="")

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        restored = store.add_instances(
            (item.as_new() for item in self._existing),
            expected_revision=store.revision,
        )
        self._owner._after_instance_change(
            selected_instance_id=restored[-1].instance_id
        )


class _UpdateInstanceCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        change: SegmentationInstanceChange,
    ) -> None:
        super().__init__(QCoreApplication.translate("LearningMessages", "Изменить маску объекта"))
        self._owner = owner
        self._change = change
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.update_instance(
                self._change.after.instance_id,
                class_id=self._change.after.class_id,
                mask=self._change.after.mask,
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(
            selected_instance_id=self._change.after.instance_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.update_instance(
            self._change.before.instance_id,
            class_id=self._change.before.class_id,
            mask=self._change.before.mask,
            expected_revision=store.revision,
        )
        self._owner._after_instance_change(
            selected_instance_id=self._change.before.instance_id
        )


class _SetDispositionCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        before: SegmentationSceneDisposition,
        after: SegmentationSceneDisposition,
    ) -> None:
        super().__init__(QCoreApplication.translate(
            "LearningMessages",
            "Отметить изображение без объектов",
        ))
        self._owner = owner
        self._sample_id = owner.current_sample_id
        self._before = before
        self._after = after
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
        else:
            store = self._owner.require_mutable_store()
            store.set_scene_disposition(
                self._sample_id,
                self._after,
                expected_revision=store.revision,
            )
        self._owner._after_instance_change(selected_instance_id="")

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.set_scene_disposition(
            self._sample_id,
            self._before,
            expected_revision=store.revision,
        )
        self._owner._after_instance_change(selected_instance_id="")


class _UpdateSampleWorkflowCommand(QUndoCommand):
    def __init__(
        self,
        owner: "SegmentationCanvasController",
        change: SegmentationSampleStateChange,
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
        self._owner._after_instance_change(
            selected_instance_id=self._owner.selected_instance_id
        )

    def undo(self) -> None:
        store = self._owner.require_mutable_store()
        store.update_sample_workflow(
            self._change.sample_id,
            excluded=self._change.before.excluded,
            review_state=self._change.before.review_state,
            expected_revision=store.revision,
        )
        self._owner._after_instance_change(
            selected_instance_id=self._owner.selected_instance_id
        )


class SegmentationCanvasController(QObject):
    """Own instance-mask commands and overlays without a second Canvas."""

    instances_changed = Signal(str, object)
    selection_changed = Signal(str)
    tool_changed = Signal(str)
    brush_radius_changed = Signal(float)
    prompt_changed = Signal(object)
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
        self._store: SegmentationDraftStore | None = None
        self._current_sample_id = ""
        self._current_class_id = ""
        self._selected_instance_id = ""
        self._tool = SELECT_TOOL
        self._brush_radius = 8.0
        self._polygon: _PolygonDraft | None = None
        self._brush: _BrushDraft | None = None
        self._prompt_points: list[tuple[float, float, int]] = []
        self._prompt_box: tuple[float, float, float, float] | None = None
        self._prompt_box_draft: _PromptBoxDraft | None = None
        self._cursor: tuple[float, float] | None = None
        self._active = False
        self._undo_stacks: dict[str, QUndoStack] = {}
        self._mask_paths: dict[str, QPainterPath] = {}

        self._projection_hub.register_overlay_definition(_OVERLAY_DEFINITION)
        workspace.register_pane_initializer(self, self._register_pane)

    @property
    def tool(self) -> str:
        return self._tool

    @property
    def brush_radius(self) -> float:
        return self._brush_radius

    @property
    def current_class_id(self) -> str:
        return self._current_class_id

    @property
    def selected_instance_id(self) -> str:
        return self._selected_instance_id

    @property
    def current_sample_id(self) -> str:
        return self._current_sample_id

    @property
    def has_pending_annotation(self) -> bool:
        return bool(self._polygon is not None or self._brush is not None or self._prompt_box_draft is not None or self._prompt_points or self._prompt_box is not None)

    @property
    def undo_stack(self) -> QUndoStack | None:
        return self._undo_stacks.get(self._current_sample_id)

    @property
    def prompt_state(self) -> SegmentationPromptState:
        return SegmentationPromptState(
            sample_id=self._current_sample_id,
            points=tuple(self._prompt_points),
            box=self._prompt_box,
        )

    def bind(self, store: SegmentationDraftStore | None) -> None:
        if self._active and store is not self._store:
            self.cancel_canvas_interaction("dataset_changed")
        self._store = store
        self._current_sample_id = ""
        self._selected_instance_id = ""
        self._clear_prompt_state(emit=True)
        for stack in self._undo_stacks.values():
            stack.deleteLater()
        self._undo_stacks.clear()
        self._mask_paths.clear()
        classes = store.list_classes() if store is not None else ()
        self._current_class_id = classes[0].class_id if classes else ""
        self._publish_overlay()

    def reload_current_sample(self) -> None:
        sample_id = self._current_sample_id
        self.cancel_canvas_interaction("annotations_imported")
        for stack in self._undo_stacks.values():
            stack.deleteLater()
        self._undo_stacks.clear()
        self._mask_paths.clear()
        self._selected_instance_id = ""
        classes = self.require_store().list_classes()
        if self._current_class_id not in {item.class_id for item in classes}:
            self._current_class_id = classes[0].class_id if classes else ""
        if sample_id:
            self.open_sample(sample_id)
            self.instances_changed.emit(
                sample_id,
                self.require_store().list_instances(sample_id),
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
        self._selected_instance_id = ""
        self._clear_prompt_state(emit=True)
        self._publish_overlay()

    def open_sample(self, sample_id: str) -> None:
        store = self.require_store()
        store.get_sample(sample_id)
        self.cancel_canvas_interaction("sample_changed")
        self._current_sample_id = str(sample_id)
        self._clear_prompt_state(emit=True)
        instances = store.list_instances(sample_id)
        if self._selected_instance_id not in {item.instance_id for item in instances}:
            self._selected_instance_id = ""
        stack = self._undo_stacks.get(sample_id)
        if stack is None:
            stack = MutationUndoStack(self, can_mutate=self.mutation_available)
            self._undo_stacks[sample_id] = stack
        self._mask_paths.clear()
        self.undo_stack_changed.emit(stack)
        self._publish_overlay()

    def set_tool(self, tool: str) -> None:
        normalized = str(tool or "").strip()
        if normalized not in {
            SELECT_TOOL,
            POLYGON_TOOL,
            BRUSH_ADD_TOOL,
            BRUSH_ERASE_TOOL,
            PROMPT_POSITIVE_TOOL,
            PROMPT_NEGATIVE_TOOL,
            PROMPT_BOX_TOOL,
        }:
            raise ValueError(f"Unsupported segmentation Canvas tool: {tool}")
        if normalized != SELECT_TOOL and not self.mutation_available():
            return
        if normalized != self._tool:
            self.cancel_canvas_interaction("tool_changed")
            self._tool = normalized
            self.tool_changed.emit(normalized)
            self._publish_overlay()
        if self._active:
            self._canvas_controller.set_document_tool_handler(self)

    def set_brush_radius(self, radius: float) -> None:
        resolved = float(radius)
        if not math.isfinite(resolved) or not 0.5 <= resolved <= 512.0:
            raise ValueError("Brush radius must be between 0.5 and 512 pixels")
        if resolved == self._brush_radius:
            return
        self._brush_radius = resolved
        self.brush_radius_changed.emit(resolved)
        self._publish_overlay()

    def set_current_class(self, class_id: str) -> None:
        classes = {item.class_id for item in self.require_store().list_classes()}
        if class_id not in classes:
            raise KeyError(class_id)
        self._current_class_id = class_id

    def clear_prompt(self) -> bool:
        changed = bool(
            self._prompt_points
            or self._prompt_box is not None
            or self._prompt_box_draft is not None
        )
        self._clear_prompt_state(emit=True)
        self._publish_overlay()
        return changed

    def select_instance(self, instance_id: str) -> None:
        normalized = str(instance_id or "")
        if normalized:
            existing = self.require_store().get_instance(normalized)
            if existing.sample_id != self._current_sample_id:
                raise ValueError("instance belongs to another sample")
        if normalized == self._selected_instance_id:
            return
        self._selected_instance_id = normalized
        self.selection_changed.emit(normalized)
        self._publish_overlay()

    def delete_selected(self) -> bool:
        if not self._selected_instance_id:
            return False
        store = self.require_mutable_store()
        existing = store.delete_instance(
            self._selected_instance_id,
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(_DeleteInstanceCommand(self, existing))
        return True

    def mark_current_empty(self) -> bool:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a segmentation sample before marking it empty")
        before = store.get_sample(self._current_sample_id).state.disposition
        if before is SegmentationSceneDisposition.EMPTY:
            return False
        store.set_scene_disposition(
            self._current_sample_id,
            SegmentationSceneDisposition.EMPTY,
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(
            _SetDispositionCommand(
                self,
                before,
                SegmentationSceneDisposition.EMPTY,
            )
        )
        return True

    def accept_assistant_instances(
        self,
        definitions: tuple[NewSegmentationInstance, ...],
    ) -> tuple[SegmentationInstance, ...]:
        if not definitions:
            raise ValueError("Select at least one model proposal")
        if not self._current_sample_id:
            raise RuntimeError("Open a segmentation sample before accepting proposals")
        if any(
            item.sample_id != self._current_sample_id
            or item.source_kind is not SegmentationSourceKind.ASSISTANT
            for item in definitions
        ):
            raise ValueError(
                "Accepted proposals must be agent masks for the current sample"
            )
        store = self.require_mutable_store()
        previous = store.get_sample(self._current_sample_id).state.disposition
        created = store.add_instances(
            definitions,
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(
            _CreateInstancesCommand(self, created, previous)
        )
        return created

    def remove_assistant_instances(
        self,
        instances: tuple[SegmentationInstance, ...],
    ) -> tuple[SegmentationInstance, ...]:
        if not instances:
            return ()
        if not self._current_sample_id:
            raise RuntimeError("Open a segmentation sample before correcting proposals")
        if any(
            item.sample_id != self._current_sample_id
            or item.source_kind is not SegmentationSourceKind.ASSISTANT
            for item in instances
        ):
            raise ValueError(
                "Corrected proposal masks must be agent instances "
                "from the current sample"
            )
        store = self.require_mutable_store()
        removed = store.delete_instances(
            (item.instance_id for item in instances),
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(_DeleteInstancesCommand(self, removed))
        return removed

    def set_current_excluded(self, excluded: bool) -> None:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a segmentation sample before changing inclusion")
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

    def set_current_review_state(self, state: SegmentationReviewState) -> None:
        store = self.require_mutable_store()
        if not self._current_sample_id:
            raise RuntimeError("Open a segmentation sample before review")
        resolved = SegmentationReviewState(state)
        change = store.update_sample_workflow(
            self._current_sample_id,
            review_state=resolved,
            expected_revision=store.revision,
        )
        if change.changed:
            labels = {
                SegmentationReviewState.UNREVIEWED: QCoreApplication.translate(
                    "LearningMessages",
                    "Снять отметку проверки",
                ),
                SegmentationReviewState.NEEDS_REVIEW: QCoreApplication.translate(
                    "LearningMessages",
                    "Отметить для проверки",
                ),
                SegmentationReviewState.APPROVED: QCoreApplication.translate(
                    "LearningMessages",
                    "Подтвердить разметку",
                ),
            }
            self._require_undo_stack().push(
                _UpdateSampleWorkflowCommand(self, change, labels[resolved])
            )

    def update_selected(self, *, class_id: str | None = None) -> bool:
        if not self._selected_instance_id:
            return False
        store = self.require_mutable_store()
        change = store.update_instance(
            self._selected_instance_id,
            class_id=class_id,
            expected_revision=store.revision,
        )
        if not change.changed:
            return False
        self._require_undo_stack().push(_UpdateInstanceCommand(self, change))
        return True

    def finish_polygon(self) -> bool:
        draft = self._polygon
        if draft is None or len(draft.points) < 3:
            return False
        sample = self.require_store().get_sample(draft.sample_id)
        try:
            mask = rasterize_simple_polygon(
                width=sample.width,
                height=sample.height,
                points=draft.points,
            )
            self._create_instance(
                sample_id=draft.sample_id,
                class_id=draft.class_id,
                mask=mask,
            )
        except Exception as error:
            self.operation_failed.emit(str(error))
            return False
        self._polygon = None
        self._cursor = None
        self._publish_overlay()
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
        elif event.phase is CanvasPointerPhase.DOUBLE_CLICK:
            self._handle_double_click(event)

    def try_begin_canvas_pointer(self, event: CanvasDocumentPointerEvent) -> bool:
        if not self._matches_current_source(event):
            return False
        if event.phase is CanvasPointerPhase.MOVE:
            return True
        if event.button != _LEFT_BUTTON:
            return False
        point = self._point_inside_sample(event)
        if point is None:
            return False
        if event.phase is CanvasPointerPhase.DOUBLE_CLICK:
            return self._tool == POLYGON_TOOL and self._polygon is not None
        if event.phase is not CanvasPointerPhase.PRESS:
            return False
        if self._tool == SELECT_TOOL:
            return bool(self._instance_at(point))
        if self._tool in {POLYGON_TOOL, BRUSH_ADD_TOOL}:
            return bool(self._current_class_id or self._instance_at(point))
        if self._tool == BRUSH_ERASE_TOOL:
            return bool(self._selected_instance_id or self._instance_at(point))
        return self._tool in {
            PROMPT_POSITIVE_TOOL,
            PROMPT_NEGATIVE_TOOL,
            PROMPT_BOX_TOOL,
        }

    def handle_canvas_key_event(self, event) -> bool:
        if not self._active:
            return False
        if event.key() == Qt.Key.Key_Delete:
            handled = self.delete_selected()
            if handled:
                event.accept()
            return handled
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            handled = self.finish_polygon()
            if handled:
                event.accept()
            return handled
        if event.key() == Qt.Key.Key_Backspace and self._polygon is not None:
            if self._polygon.points:
                self._polygon.points.pop()
                self._publish_overlay()
            event.accept()
            return True
        if event.key() == Qt.Key.Key_Escape:
            had_state = (
                self._polygon is not None
                or self._brush is not None
                or self._prompt_box_draft is not None
                or bool(self._selected_instance_id)
            )
            self.cancel_canvas_interaction("escape")
            self.select_instance("")
            if had_state:
                event.accept()
            return had_state
        shortcuts = {
            Qt.Key.Key_V: SELECT_TOOL,
            Qt.Key.Key_P: POLYGON_TOOL,
            Qt.Key.Key_B: BRUSH_ADD_TOOL,
            Qt.Key.Key_E: BRUSH_ERASE_TOOL,
            Qt.Key.Key_F: PROMPT_POSITIVE_TOOL,
            Qt.Key.Key_N: PROMPT_NEGATIVE_TOOL,
            Qt.Key.Key_R: PROMPT_BOX_TOOL,
        }
        tool = shortcuts.get(event.key())
        if tool is not None:
            self.set_tool(tool)
            event.accept()
            return True
        return False

    def cancel_canvas_interaction(self, _reason: str) -> bool:
        changed = (
            self._polygon is not None
            or self._brush is not None
            or self._prompt_box_draft is not None
        )
        self._polygon = None
        self._brush = None
        self._prompt_box_draft = None
        self._cursor = None
        if changed:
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

    def require_store(self) -> SegmentationDraftStore:
        if self._store is None:
            raise RuntimeError("Segmentation dataset is not bound")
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
                self.select_instance(self._instance_at(point))
            return
        if event.button != _LEFT_BUTTON:
            return
        point = self._point_inside_sample(event)
        if point is None:
            return
        self._cursor = point
        if self._tool == SELECT_TOOL:
            self.select_instance(self._instance_at(point))
            return
        if self._tool == POLYGON_TOOL:
            if not self._current_class_id:
                return
            if self._polygon is None:
                self._polygon = _PolygonDraft(
                    self._current_sample_id,
                    self._current_class_id,
                )
            elif len(self._polygon.points) >= 3 and self._near_first_polygon_point(
                point, event.pane_id
            ):
                self.finish_polygon()
                return
            self._polygon.points.append(point)
            self._polygon.cursor = point
            self._publish_overlay()
            return
        if self._tool in {PROMPT_POSITIVE_TOOL, PROMPT_NEGATIVE_TOOL}:
            label = 1 if self._tool == PROMPT_POSITIVE_TOOL else 0
            self._prompt_points.append((point[0], point[1], label))
            self.prompt_changed.emit(self.prompt_state)
            self._publish_overlay()
            return
        if self._tool == PROMPT_BOX_TOOL:
            self._prompt_box_draft = _PromptBoxDraft(point, point)
            self._publish_overlay()
            return
        self._start_brush(point)

    def _handle_move(self, event: CanvasDocumentPointerEvent) -> None:
        point = self._clamped_point(event)
        self._cursor = point
        if self._polygon is not None:
            self._polygon.cursor = point
        if self._brush is not None:
            self._extend_brush(point)
        if self._prompt_box_draft is not None:
            self._prompt_box_draft.current = point
        self._publish_overlay()

    def _handle_release(self, event: CanvasDocumentPointerEvent) -> None:
        if self._prompt_box_draft is not None:
            draft = self._prompt_box_draft
            draft.current = self._clamped_point(event)
            self._prompt_box_draft = None
            x1, x2 = sorted((draft.start[0], draft.current[0]))
            y1, y2 = sorted((draft.start[1], draft.current[1]))
            if x2 - x1 >= 1.0 and y2 - y1 >= 1.0:
                self._prompt_box = (x1, y1, x2, y2)
                self.prompt_changed.emit(self.prompt_state)
            self._publish_overlay()
            return
        if self._brush is None:
            return
        self._extend_brush(self._clamped_point(event))
        draft = self._brush
        self._brush = None
        try:
            self._commit_brush(draft)
        except Exception as error:
            self._publish_overlay()
            self.operation_failed.emit(str(error))

    def _handle_double_click(self, event: CanvasDocumentPointerEvent) -> None:
        if event.button == _LEFT_BUTTON and self._tool == POLYGON_TOOL:
            self.finish_polygon()

    def _start_brush(self, point: tuple[float, float]) -> None:
        foreground = self._tool == BRUSH_ADD_TOOL
        existing = None
        if self._selected_instance_id:
            existing = self.require_store().get_instance(self._selected_instance_id)
        else:
            hit_id = self._instance_at(point)
            if hit_id:
                existing = self.require_store().get_instance(hit_id)
                self.select_instance(hit_id)
        if not foreground and existing is None:
            self.operation_failed.emit(QCoreApplication.translate(
                "LearningMessages",
                "Сначала выберите маску, которую нужно стереть.",
            ))
            return
        if existing is None and not self._current_class_id:
            self.operation_failed.emit(QCoreApplication.translate(
                "LearningMessages",
                "Добавьте и выберите класс новой маски.",
            ))
            return
        self._brush = _BrushDraft(
            sample_id=self._current_sample_id,
            class_id=(
                existing.class_id if existing is not None else self._current_class_id
            ),
            existing=existing,
            foreground=foreground,
        )
        self._extend_brush(point)
        self._publish_overlay()

    def _extend_brush(self, point: tuple[float, float]) -> None:
        draft = self._brush
        if draft is None:
            return
        start = draft.points[-1] if draft.points else point
        dx = point[0] - start[0]
        dy = point[1] - start[1]
        distance = math.hypot(dx, dy)
        spacing = max(0.75, self._brush_radius * 0.45)
        steps = max(1, math.ceil(distance / spacing))
        sample = self.require_store().get_sample(draft.sample_id)
        for step in range(1, steps + 1):
            ratio = step / steps
            center = (start[0] + dx * ratio, start[1] + dy * ratio)
            draft.indices.update(
                brush_disk_indices(
                    width=sample.width,
                    height=sample.height,
                    center=center,
                    radius=self._brush_radius,
                )
            )
        if not draft.points or draft.points[-1] != point:
            draft.points.append(point)

    def _commit_brush(self, draft: _BrushDraft) -> None:
        store = self.require_mutable_store()
        sample = store.get_sample(draft.sample_id)
        before_mask = draft.existing.mask if draft.existing is not None else None
        after_mask = edit_instance_mask(
            before_mask,
            width=sample.width,
            height=sample.height,
            pixel_indices=draft.indices,
            foreground=draft.foreground,
        )
        if draft.existing is None:
            if after_mask is not None:
                self._create_instance(
                    sample_id=draft.sample_id,
                    class_id=draft.class_id,
                    mask=after_mask,
                )
            return
        if after_mask is None:
            deleted = store.delete_instance(
                draft.existing.instance_id,
                expected_revision=store.revision,
            )
            self._require_undo_stack().push(_DeleteInstanceCommand(self, deleted))
            return
        change = store.update_instance(
            draft.existing.instance_id,
            mask=after_mask,
            expected_revision=store.revision,
        )
        if change.changed:
            self._require_undo_stack().push(_UpdateInstanceCommand(self, change))
        else:
            self._publish_overlay()

    def _create_instance(self, *, sample_id: str, class_id: str, mask) -> None:
        store = self.require_mutable_store()
        previous = store.get_sample(sample_id).state.disposition
        created = store.add_instance(
            NewSegmentationInstance(
                instance_id=f"instance:{uuid4().hex}",
                sample_id=sample_id,
                class_id=class_id,
                mask=mask,
            ),
            expected_revision=store.revision,
        )
        self._require_undo_stack().push(_CreateInstanceCommand(self, created, previous))

    def _point_inside_sample(
        self,
        event: CanvasDocumentPointerEvent,
    ) -> tuple[float, float] | None:
        sample = self.require_store().get_sample(self._current_sample_id)
        if not (
            0.0 <= event.canvas_x <= sample.width
            and 0.0 <= event.canvas_y <= sample.height
        ):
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

    def _instance_at(self, point: tuple[float, float]) -> str:
        x = math.floor(point[0])
        y = math.floor(point[1])
        for instance in reversed(
            self.require_store().list_instances(self._current_sample_id)
        ):
            if instance.mask.contains_pixel(x, y):
                return instance.instance_id
        return ""

    def _near_first_polygon_point(
        self,
        point: tuple[float, float],
        pane_id: str,
    ) -> bool:
        if self._polygon is None or not self._polygon.points:
            return False
        pane = self._workspace.pane(pane_id)
        scale = float(getattr(getattr(pane, "canvas_view", None), "scale_factor", 1.0))
        tolerance = 8.0 / max(0.05, scale)
        first = self._polygon.points[0]
        return math.hypot(point[0] - first[0], point[1] - first[1]) <= tolerance

    def _require_undo_stack(self) -> QUndoStack:
        stack = self.undo_stack
        if stack is None:
            raise RuntimeError("Open a segmentation sample before editing")
        return stack

    def _after_instance_change(self, *, selected_instance_id: str) -> None:
        self._selected_instance_id = selected_instance_id
        self.selection_changed.emit(selected_instance_id)
        self._publish_overlay()
        if self._store is not None and self._current_sample_id:
            self.instances_changed.emit(
                self._current_sample_id,
                self._store.list_instances(self._current_sample_id),
            )

    def _register_pane(self, pane) -> None:
        pane.canvas_view.register_view_aid(
            _VIEW_AID_DEFINITION,
            initial_payload={},
        )

    def _clear_prompt_state(self, *, emit: bool) -> None:
        self._prompt_points.clear()
        self._prompt_box = None
        self._prompt_box_draft = None
        if emit:
            self.prompt_changed.emit(self.prompt_state)

    def _publish_overlay(self) -> None:
        self._projection_hub.publish_named_overlay(
            SEGMENTATION_OVERLAY_ID,
            self._overlay_payload(),
            scope="canonical",
            source_revision=self._projection_hub.source_revision,
            context_revision=self._projection_hub.context_revision,
        )

    def _overlay_payload(self) -> dict:
        if not self._current_source_matches_sample():
            return {}
        classes = {item.class_id: item for item in self._store.list_classes()}
        instances = self._store.list_instances(self._current_sample_id)
        active_digests = {item.mask_sha256 for item in instances}
        self._mask_paths = {
            digest: path
            for digest, path in self._mask_paths.items()
            if digest in active_digests
        }
        instance_payload = tuple(
            {
                "instance_id": item.instance_id,
                "class_id": item.class_id,
                "class_name": classes[item.class_id].name,
                "color": classes[item.class_id].color,
                "path": self._path_for_instance(item),
                "selected": item.instance_id == self._selected_instance_id,
            }
            for item in instances
        )
        polygon_payload = None
        if self._polygon is not None:
            definition = classes.get(self._polygon.class_id)
            polygon_payload = {
                "points": tuple(self._polygon.points),
                "cursor": self._polygon.cursor,
                "color": definition.color if definition is not None else "#22d3ee",
            }
        brush_payload = None
        if self._tool in {BRUSH_ADD_TOOL, BRUSH_ERASE_TOOL}:
            draft = self._brush
            class_id = draft.class_id if draft is not None else self._current_class_id
            definition = classes.get(class_id)
            brush_payload = {
                "points": tuple(draft.points) if draft is not None else (),
                "cursor": self._cursor,
                "radius": self._brush_radius,
                "erasing": self._tool == BRUSH_ERASE_TOOL,
                "color": (
                    "#ef4444"
                    if self._tool == BRUSH_ERASE_TOOL
                    else definition.color if definition is not None else "#22d3ee"
                ),
            }
        prompt_payload = None
        if (
            self._prompt_points
            or self._prompt_box is not None
            or self._prompt_box_draft is not None
            or self._tool
            in {PROMPT_POSITIVE_TOOL, PROMPT_NEGATIVE_TOOL, PROMPT_BOX_TOOL}
        ):
            box = self._prompt_box
            if self._prompt_box_draft is not None:
                x1, x2 = sorted(
                    (
                        self._prompt_box_draft.start[0],
                        self._prompt_box_draft.current[0],
                    )
                )
                y1, y2 = sorted(
                    (
                        self._prompt_box_draft.start[1],
                        self._prompt_box_draft.current[1],
                    )
                )
                box = (x1, y1, x2, y2)
            prompt_payload = {
                "points": tuple(self._prompt_points),
                "box": box,
            }
        return {
            "sample_id": self._current_sample_id,
            "instances": instance_payload,
            "polygon": polygon_payload,
            "brush": brush_payload,
            "prompt": prompt_payload,
        }

    def _path_for_instance(self, instance: SegmentationInstance) -> QPainterPath:
        path = self._mask_paths.get(instance.mask_sha256)
        if path is not None:
            return path
        path = binary_mask_to_painter_path(instance.mask)
        self._mask_paths[instance.mask_sha256] = path
        return path


__all__ = [
    "BRUSH_ADD_TOOL",
    "BRUSH_ERASE_TOOL",
    "POLYGON_TOOL",
    "PROMPT_BOX_TOOL",
    "PROMPT_NEGATIVE_TOOL",
    "PROMPT_POSITIVE_TOOL",
    "SEGMENTATION_OVERLAY_ID",
    "SELECT_TOOL",
    "SegmentationCanvasController",
    "SegmentationPromptState",
    "binary_mask_to_painter_path",
]
