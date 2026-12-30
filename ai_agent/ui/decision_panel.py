"""What the agent waits for, inside its chat: the proposal, its place in the picture and the answer to it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from ai_agent.chat.frame_read import AgentPlace
from screen_selector.selector.ui.canvas.embedded.place import CanvasPlace, frame_address

from .action_card import AgentActionRecordList

_PICTURE = QSize(280, 130)
_NEW, _OLD = QColor("#ffbf69"), QColor("#d8d8d8")


class _FittingScroll(QScrollArea):
    """As high as its cards, but never more than half of the chat."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def _content_height(self) -> int:
        content = self.widget()
        width = max(self.viewport().width(), content.minimumSizeHint().width())
        layout = content.layout()
        return layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()

    def sizeHint(self) -> QSize:
        page = self.parentWidget().parentWidget()
        most = max(160, page.height() // 2) if page is not None else 320
        return QSize(self.widget().sizeHint().width(), min(self._content_height(), most))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, min(self._content_height(), 120))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and watched is self.widget():
            self.updateGeometry()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()


class DecisionPanel(QFrame):
    """Stands over the field while an answer is awaited. The window of the task carries the answer out."""

    explanation_cancelled = Signal()
    offered_changed = Signal()

    def __init__(self, continue_button: QPushButton, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentDecisions")
        self._pictures: dict[str, QPixmap | None] = {}
        self._waiting: tuple[Any, tuple[Mapping[str, Any], ...]] = (None, ())  # the task and its proposals
        self._offered: dict[str, tuple[Any, CanvasPlace]] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.scroll = _FittingScroll(self)
        self.cards = AgentActionRecordList(self.scroll, in_chat=True)
        self.scroll.setWidget(self.cards)
        self.cards.installEventFilter(self.scroll)
        layout.addWidget(self.scroll)
        self.explain_row = QWidget(self)
        row = QHBoxLayout(self.explain_row)
        row.setContentsMargins(8, 0, 0, 0)
        self.explain_label = QLabel(self.explain_row)
        self.explain_label.setWordWrap(True)
        self.cancel_button = QPushButton(self.explain_row)
        self.cancel_button.setObjectName("agentExplanationCancel")
        self.cancel_button.clicked.connect(self.explanation_cancelled)
        row.addWidget(self.explain_label, 1)
        row.addWidget(self.cancel_button)
        self.explain_row.hide()
        layout.addWidget(self.explain_row)
        self.continue_button = continue_button
        continue_button.setFlat(True)
        layout.addWidget(continue_button, 0, Qt.AlignmentFlag.AlignRight)
        self.retranslate_ui()
        self.hide()

    def retranslate_ui(self) -> None:
        self.explain_label.setText(self.tr("Напишите, что не так, и отправьте. Предложение будет отклонено "
                                           "вместе с этим сообщением."))
        self.cancel_button.setText(self.tr("Отмена"))
        self.cards.retranslate_ui()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    @property
    def empty(self) -> bool:
        return not self.cards.card_count()

    def show_records(self, records: Sequence[Mapping[str, Any]], task: Any) -> None:
        """``task``: the window of the task, which holds the pictures the agent has worked with."""
        self.cards.set_records(list(records))
        waiting = {str(record.get("id")): record for record in records}
        self._pictures = {key: picture for key, picture in self._pictures.items() if key in waiting}
        self._waiting = task, tuple(records)
        offered = self.offered()
        for index in range(self.cards.card_count()):
            card = self.cards.card_at(index)
            key = str(card.record().get("id"))
            if str(waiting[key].get("message_id")) in offered:
                card.details_toggle.setChecked(False)  # the small Canvas of the message says it
                continue
            if key not in self._pictures:
                self._pictures[key] = proposal_picture(task, waiting[key], self.devicePixelRatioF())
            card.show_picture(self._pictures[key])
        self.setVisible(bool(records))
        self.scroll.updateGeometry()
        if offered != self._offered:
            self._offered = offered
            self.offered_changed.emit()

    def offered(self) -> dict[str, tuple[Any, CanvasPlace]]:
        """By the message of the agent: the Selector and the place of what it offers, for a small Canvas there."""
        task, records = self._waiting
        found = ((str(record.get("message_id")), _proposal_place(task, record)) for record in records)
        return {message: (task.runtime.selector_window, place) for message, place in found if place is not None}

    def offer_explanation(self, offered: bool) -> None:
        """«Не так…» needs a field to write in."""
        self.cards.set_explains(offered)

    def explain(self, shown: bool) -> None:
        self.explain_row.setVisible(shown)


def _proposed_place(task: Any, action_id: str) -> AgentPlace | None:
    places = getattr(getattr(task.runtime, "selector_window", None), "agent_places", None)
    return next((place for place in places.places() if place.operation_id == action_id and place.phase == "proposed"
                 and place.regions and place.source_size), None) if places is not None else None


def _proposal_place(task: Any, record: Mapping[str, Any]) -> CanvasPlace | None:
    """The proposed outlines over the present ones on the live frame; None for a picture outside the timeline."""
    from .agent_place_view import region_outline

    request = (record.get("metadata") or {}).get("action_request") or {}
    place = _proposed_place(task, str(request.get("request_id") or ""))
    if place is None or place.target is None:
        return None
    before, after = (tuple(
        tuple((point.x(), point.y()) for point in polygon)
        for region in regions for polygon in region_outline(region, (1.0, 1.0)).toSubpathPolygons()
    ) for regions in (place.before_regions, place.regions))
    return CanvasPlace(frame_address(place.target.source_frame_ref), before=before, after=after)


def _source_image(task: Any, place: AgentPlace, image_id: str) -> QImage | None:
    """The frame the agent was given, otherwise the one on Canvas when it has the same size."""
    request = task._task_state.request
    for frame in request.transient_images if request is not None else ():
        if image_id and frame.image_id == image_id and (frame.width, frame.height) == tuple(place.source_size):
            return QImage(frame.rgba, frame.width, frame.height, frame.width * 4, QImage.Format.Format_RGBA8888)
    canvas = getattr(task.runtime.selector_window, "canvas_controller", None)
    image = getattr(getattr(canvas, "image_source", None), "image", None)
    if image is None or image.isNull() or (image.width(), image.height()) != tuple(place.source_size):
        return None
    return image


def proposal_picture(task: Any, record: Mapping[str, Any], ratio: float = 1.0) -> QPixmap | None:
    """The part of the picture with the proposed outlines over the present ones; None when there is none."""
    from .agent_place_view import region_outline

    metadata = record.get("metadata") or {}
    place = _proposed_place(task, str((metadata.get("action_request") or {}).get("request_id") or ""))
    if place is None:
        return None
    image = _source_image(task, place, str((metadata.get("preview_payload") or {}).get("image_id") or ""))
    if image is None:
        return None
    outlines = [(region_outline(region, (1.0, 1.0)), _OLD, Qt.PenStyle.SolidLine) for region in place.before_regions]
    outlines += [(region_outline(region, (1.0, 1.0)), _NEW, Qt.PenStyle.DashLine) for region in place.regions]
    area = QRectF()
    for path, _color, _style in outlines:
        area = area.united(path.boundingRect())
    margin = max(12.0, 0.35 * max(area.width(), area.height()))
    area = area.adjusted(-margin, -margin, margin, margin).intersected(QRectF(image.rect()))
    if area.isEmpty():
        return None
    scale = min(_PICTURE.width() / area.width(), _PICTURE.height() / area.height(), 4.0) * ratio
    picture = QPixmap(max(1, round(area.width() * scale)), max(1, round(area.height() * scale)))
    painter = QPainter(picture)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QRectF(picture.rect()), image, area)
        painter.scale(scale, scale)
        painter.translate(-area.topLeft())
        for path, color, style in outlines:
            for line, width in ((QColor(0, 0, 0, 170), 4), (color, 2)):  # legible over any picture
                pen = QPen(line, width * ratio, style)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawPath(path)
    finally:
        painter.end()
    picture.setDevicePixelRatio(ratio)
    return picture


__all__ = ["DecisionPanel", "proposal_picture"]
