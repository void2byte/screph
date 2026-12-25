"""Borrowed geometry for logical dataset endpoints, never project elements."""

from dataclasses import dataclass, replace

from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtGui import QBrush, QPen

from screen_selector.selector.domain.dataset_relations import (
    logical_binding,
    visual_endpoint,
)
from screen_selector.selector.ui.canvas.rendering.screen_space import screen_space
from ui_common.dataset_colors import dataset_color


def dataset_node_key(dataset_id):
    return "dataset:" + str(dataset_id)


@dataclass(frozen=True)
class DatasetCanvasNode:
    """Pane-local float geometry; the optional origin remains in image space."""

    x1: float
    y1: float
    x2: float
    y2: float
    id: str
    name: str
    properties: dict
    origin: tuple[float, float] | None = None
    row_offset: float = 0.0
    scale: float = 1.0

    @property
    def width(self):
        return self.x2 - self.x1

    @property
    def height(self):
        return self.y2 - self.y1

    def at_scale(self, scale):
        if self.origin is None or self.scale == scale:
            return self
        x = self.origin[0] + 24.0 / scale
        y = self.origin[1] + self.row_offset / scale
        return replace(
            self, x1=x, y1=y, x2=x + 168.0 / scale, y2=y + 34.0 / scale,
            scale=scale,
        )


def dataset_nodes_for_scale(elements, *, scale):
    """Resize only logical cards for this pane, preserving the shared snapshot."""
    replacements = {
        key: element.at_scale(scale)
        for key, element in elements.items()
        if isinstance(element, DatasetCanvasNode)
        and element.origin is not None
        and element.scale != scale
    }
    return {**elements, **replacements} if replacements else elements


def project_dataset_nodes(edges, elements, features, *, scale=1.0):
    result = dict(elements)
    count = 0
    for edge in edges:
        for role in ("source", "target"):
            endpoint = getattr(edge, role)
            if endpoint.kind != "dataset_model":
                continue
            key = dataset_node_key(endpoint.id)
            if key in result:
                result[key].properties["canvas_dataset_edges"].append(edge.id)
                continue
            binding = logical_binding(edge, role)
            if binding is None:
                continue
            anchor = visual_endpoint(edge, role, elements, features)
            anchored = anchor is not None
            if anchored:
                item = elements.get(anchor.id)
                x, y, w, h = item.x1, item.y1, item.width, item.height
                origin, row_offset = None, 0.0
            else:
                other = getattr(edge, "target" if role == "source" else "source")
                item = elements.get(other.id)
                origin = (item.x2, item.y1) if item is not None else (0.0, 0.0)
                row_offset = count * 42 + 12
                x = origin[0] + 24 / scale
                y = origin[1] + row_offset / scale
                w, h = 168 / scale, 34 / scale
                count += 1
            result[key] = DatasetCanvasNode(
                float(x),
                float(y),
                float(x + w),
                float(y + h),
                id=key,
                name=binding["name"],
                properties={
                    "canvas_dataset_node": endpoint.id,
                    "canvas_dataset_anchor": anchored,
                    "canvas_dataset_edges": [edge.id],
                },
                origin=origin,
                row_offset=row_offset,
                scale=scale,
            )
    return result


def draw_dataset_node(painter, element, *, scale):
    properties = element.properties
    if properties.get("canvas_dataset_anchor"):
        return
    color = dataset_color(properties["canvas_dataset_node"])
    element = element.at_scale(scale)
    with screen_space(painter) as transform:
        rect = transform.mapRect(
            QRectF(element.x1, element.y1, element.width, element.height)
        )
        painter.setPen(QPen(color, 1.8))
        fill = painter.background().color()
        fill.setAlpha(235)
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 5, 5)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        caption = QCoreApplication.translate("CanvasAuthoring", "Датасет · будущая модель")
        width = max(1, int(rect.width() - 10))
        lines = [
            painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width)
            for text in (element.name, caption)
        ]
        painter.drawText(
            rect.adjusted(5, 2, -5, -2),
            Qt.AlignmentFlag.AlignCenter,
            "\n".join(lines),
        )
