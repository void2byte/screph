"""Read-only promoted-model predictions on Screph's existing Canvas."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from screen_selector.selector.application.canvas.projection.overlay_registry import (CanvasOverlayDefinition)
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (CanvasViewAidDefinition, CanvasViewAidDrawContext)

INFERENCE_OVERLAY_ID = "learning_model_inference_preview"
SEGMENTATION_PROPOSAL_OVERLAY_ID = "learning_segmentation_proposals"
TRAINING_INPUT_OVERLAY_ID = "learning_training_input_preview"


def _validate_payload(payload: object) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("Inference preview overlay must be a mapping")
    detections = payload.get("detections", ())
    if not isinstance(detections, (tuple, list)) or not all(
        isinstance(item, Mapping) for item in detections
    ):
        raise TypeError("Inference preview detections must be mappings")
    classification = payload.get("classification")
    if classification is not None and not isinstance(classification, Mapping):
        raise TypeError("Inference preview classification must be a mapping")
    masks = payload.get("masks", ())
    if not isinstance(masks, (tuple, list)) or not all(
        isinstance(item, Mapping) and isinstance(item.get("path"), QPainterPath)
        for item in masks
    ):
        raise TypeError("Inference preview masks must contain paths")


def _normalize_payload(payload: object) -> dict:
    _validate_payload(payload)
    return dict(payload)


def _draw_label(
    painter: QPainter,
    text: str,
    *,
    x: float,
    y: float,
    color: QColor,
    scale: float,
) -> None:
    font = QFont(painter.font())
    font.setPixelSize(max(1, round(13 / scale)))
    painter.setFont(font)
    metrics = painter.fontMetrics()
    padding = 4.0 / scale
    width = metrics.horizontalAdvance(text) + padding * 2
    height = metrics.height() + padding
    rect = QRectF(x, y, width, height)
    fill = QColor(color)
    fill.setAlpha(225)
    painter.fillRect(rect, fill)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(
        rect.adjusted(padding, 0.0, -padding, 0.0),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        text,
    )


def _draw_inference_overlay(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if not payload:
        return
    scale = max(0.05, float(context.scale_factor))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    classification = payload.get("classification")
    if classification:
        color = QColor(
            "#16a34a" if bool(classification.get("above_threshold")) else "#6b7280"
        )
        _draw_label(
            painter,
            str(classification.get("text") or ""),
            x=8.0 / scale,
            y=8.0 / scale,
            color=color,
            scale=scale,
        )
    for item in payload.get("masks", ()):
        path = item["path"]
        color = QColor(str(item.get("color") or "#22c55e"))
        if not color.isValid():
            color = QColor("#22c55e")
        fill = QColor(color)
        fill.setAlpha(72)
        painter.fillPath(path, fill)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(color, 1.8 / scale)
        if bool(item.get("proposal")):
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawPath(path)
        bounds = path.boundingRect()
        _draw_label(
            painter,
            str(item.get("label") or ""),
            x=bounds.left(),
            y=max(0.0, bounds.top() - 20.0 / scale),
            color=color,
            scale=scale,
        )
    for item in payload.get("detections", ()):
        bbox = item["bbox"]
        rect = QRectF(
            float(bbox["x"]),
            float(bbox["y"]),
            float(bbox["w"]),
            float(bbox["h"]),
        )
        color = QColor(str(item.get("color") or "#22c55e"))
        if not color.isValid():
            color = QColor("#22c55e")
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 2.2 / scale))
        painter.drawRect(rect)
        _draw_label(
            painter,
            str(item.get("label") or ""),
            x=rect.left(),
            y=max(0.0, rect.top() - 20.0 / scale),
            color=color,
            scale=scale,
        )


_OVERLAY_DEFINITION = CanvasOverlayDefinition(
    INFERENCE_OVERLAY_ID,
    1,
    lambda _payload: {},
    _validate_payload,
    z_order=155,
)
_VIEW_AID_DEFINITION = CanvasViewAidDefinition(
    INFERENCE_OVERLAY_ID,
    "view_aids",
    _normalize_payload,
    _draw_inference_overlay,
    lambda _payload, _point: None,
    155,
)
_PROPOSAL_OVERLAY_DEFINITION = CanvasOverlayDefinition(
    SEGMENTATION_PROPOSAL_OVERLAY_ID,
    1,
    lambda _payload: {},
    _validate_payload,
    z_order=151,
)
_PROPOSAL_VIEW_AID_DEFINITION = CanvasViewAidDefinition(
    SEGMENTATION_PROPOSAL_OVERLAY_ID,
    "view_aids",
    _normalize_payload,
    _draw_inference_overlay,
    lambda _payload, _point: None,
    151,
)
_TRAINING_INPUT_OVERLAY_DEFINITION = CanvasOverlayDefinition(
    TRAINING_INPUT_OVERLAY_ID,
    1,
    lambda _payload: {},
    _validate_payload,
    z_order=154,
)
_TRAINING_INPUT_VIEW_AID_DEFINITION = CanvasViewAidDefinition(
    TRAINING_INPUT_OVERLAY_ID,
    "view_aids",
    _normalize_payload,
    _draw_inference_overlay,
    lambda _payload, _point: None,
    154,
)


class InferenceCanvasController(QObject):
    """Publish ephemeral predictions without claiming annotation interaction."""

    def __init__(self, canvas_controller, workspace, *, parent=None) -> None:
        super().__init__(parent)
        self._projection_hub = canvas_controller.projection_hub
        self._active = False
        self._payload: dict = {}
        self._projection_hub.register_overlay_definition(_OVERLAY_DEFINITION)
        workspace.register_pane_initializer(self, self._register_pane)

    def show(self, payload: Mapping) -> None:
        _validate_payload(payload)
        self._active = True
        self._payload = dict(payload)
        self._publish()

    def clear(self) -> None:
        self._active = False
        self._payload = {}
        self._publish()

    def _register_pane(self, pane) -> None:
        pane.canvas_view.register_view_aid(
            _VIEW_AID_DEFINITION,
            initial_payload={},
        )

    def _publish(self) -> None:
        self._projection_hub.publish_named_overlay(
            INFERENCE_OVERLAY_ID,
            self._payload if self._active else {},
            scope="canonical",
            source_revision=self._projection_hub.source_revision,
            context_revision=self._projection_hub.context_revision,
        )


class SegmentationProposalCanvasController(QObject):
    """Publish selectable model proposals above editable ground truth."""

    def __init__(self, canvas_controller, workspace, *, parent=None) -> None:
        super().__init__(parent)
        self._projection_hub = canvas_controller.projection_hub
        self._payload: dict = {}
        self._projection_hub.register_overlay_definition(
            _PROPOSAL_OVERLAY_DEFINITION
        )
        workspace.register_pane_initializer(self, self._register_pane)

    def show(self, payload: Mapping) -> None:
        _validate_payload(payload)
        self._payload = dict(payload)
        self._publish()

    def clear(self) -> None:
        self._payload = {}
        self._publish()

    @staticmethod
    def _register_pane(pane) -> None:
        pane.canvas_view.register_view_aid(
            _PROPOSAL_VIEW_AID_DEFINITION,
            initial_payload={},
        )

    def _publish(self) -> None:
        self._projection_hub.publish_named_overlay(
            SEGMENTATION_PROPOSAL_OVERLAY_ID,
            self._payload,
            scope="canonical",
            source_revision=self._projection_hub.source_revision,
            context_revision=self._projection_hub.context_revision,
        )


class TrainingInputOverlayController(QObject):
    """Project different read-only ground-truth overlays onto comparison panes."""

    def __init__(self, canvas_controller, workspace, *, parent=None) -> None:
        super().__init__(parent)
        self._projection_hub = canvas_controller.projection_hub
        self._scopes: tuple[dict[str, object], ...] = ()
        self._projection_hub.register_overlay_definition(
            _TRAINING_INPUT_OVERLAY_DEFINITION
        )
        workspace.register_pane_initializer(self, self._register_pane)

    def show(
        self,
        presentations: tuple[tuple[str, int, Mapping], ...],
    ) -> None:
        self.clear()
        scopes: list[dict[str, object]] = []
        for presentation_id, material_revision, payload in presentations:
            _validate_payload(payload)
            scope = {
                "scope": "presentation",
                "source_revision": self._projection_hub.source_revision,
                "context_revision": self._projection_hub.context_revision,
                "presentation_id": str(presentation_id),
                "material_revision": int(material_revision),
            }
            if not self._projection_hub.publish_named_overlay(
                TRAINING_INPUT_OVERLAY_ID,
                dict(payload),
                **scope,
            ):
                raise RuntimeError("Canvas rejected the training-input preview overlay")
            scopes.append(scope)
        self._scopes = tuple(scopes)

    def clear(self) -> None:
        for scope in self._scopes:
            self._projection_hub.clear_named_overlay(
                TRAINING_INPUT_OVERLAY_ID,
                **scope,
            )
        self._scopes = ()

    @staticmethod
    def _register_pane(pane) -> None:
        pane.canvas_view.register_view_aid(
            _TRAINING_INPUT_VIEW_AID_DEFINITION,
            initial_payload={},
        )


__all__ = [
    "INFERENCE_OVERLAY_ID",
    "SEGMENTATION_PROPOSAL_OVERLAY_ID",
    "SegmentationProposalCanvasController",
    "TRAINING_INPUT_OVERLAY_ID",
    "InferenceCanvasController",
    "TrainingInputOverlayController",
]
