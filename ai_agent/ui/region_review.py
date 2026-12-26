"""Local, non-modal inspection of proposed regions over the exact attached pixels."""

from PySide6.QtCore import QEvent, Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QImage, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QGraphicsItem, QGraphicsScene, QGraphicsView, QLabel, QListWidget, QSplitter, QVBoxLayout

from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1


class _RegionView(QGraphicsView):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class AgentRegionReviewDialog(QDialog):
    def __init__(self, frame, preview, parent=None):
        super().__init__(parent)
        if (preview.get("source", {}).get("revision") != frame.source["revision"]
            or preview.get("source_size") != [frame.width, frame.height]):
            raise ValueError("canvas.frame_changed")
        rows = preview.get("regions") or []
        if not 0 < len(rows) <= 100:
            raise ValueError("agent.canvas.invalid_arguments")
        self.setObjectName("agentRegionReview")
        self.setModal(False)
        self.resize(820, 560)
        self._rows = rows
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        splitter = QSplitter(self)
        self.scene = QGraphicsScene(self)
        image = QImage(frame.rgba, frame.width, frame.height, frame.width * 4, QImage.Format.Format_RGBA8888)
        self.scene.addPixmap(QPixmap.fromImage(image))
        self.scene.setSceneRect(0, 0, frame.width, frame.height)
        self.view = _RegionView(self.scene, splitter)
        self.view.setObjectName("agentRegionReviewImage")
        self.names = QListWidget(splitter)
        self.names.setObjectName("agentRegionReviewList")
        self.names.setWordWrap(True)
        self.names.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.names.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        splitter.addWidget(self.view)
        splitter.addWidget(self.names)
        splitter.setSizes([550, 250])
        layout.addWidget(splitter, 1)
        colors = ("#ffbf69", "#00b6a0", "#5cabff", "#ee85b5", "#b9db6b")
        for index, row in enumerate(rows):
            geometry = GeometryV1.from_payload(row["geometry"])
            bounds = geometry.bounds
            if bounds.left < 0 or bounds.top < 0 or bounds.right > frame.width or bounds.bottom > frame.height:
                raise ValueError("agent.canvas.invalid_geometry")
            color = QColor(colors[index % len(colors)])
            pen = QPen(color, 2)
            pen.setCosmetic(True)
            path = QPainterPath()
            rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
            if geometry.kind == GeometryKind.RECT:
                path.addRect(rect)
            elif geometry.kind == GeometryKind.ELLIPSE:
                path.addEllipse(rect)
            elif geometry.kind == GeometryKind.POLYGON:
                path.moveTo(QPointF(*geometry.points[0]))
                for point in geometry.points[1:]:
                    path.lineTo(QPointF(*point))
                path.closeSubpath()
            else:
                raise ValueError("agent.canvas.invalid_geometry")
            self.scene.addPath(path, pen)
            number = self.scene.addSimpleText(str(index + 1))
            number.setBrush(color)
            number.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            number.setPos(bounds.left, bounds.top)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Найденные объекты"))
        self.summary.setText(self.tr("Проверьте рамки и классы на исходном кадре. Подтверждение выполняется в карточке действия."))
        self.names.clear()
        purposes = {"element": self.tr("Элемент"), "selection_area": self.tr("Область выделения"), "dataset_area": self.tr("Область датасета")}
        shapes = {"rect": self.tr("Прямоугольник"), "ellipse": self.tr("Эллипс"), "polygon": self.tr("Полигон")}
        for index, row in enumerate(self._rows):
            props = row["properties"]["agent_region"]
            label = props["class_label"] or row["name"]
            bounds = GeometryV1.from_payload(row["geometry"]).bounds
            box = f"({bounds.left:g}, {bounds.top:g}) · {bounds.width:g} × {bounds.height:g} px"
            text = (f"{index + 1}. {label}\n{purposes[props['purpose']]} · {shapes[row['geometry']['type']]}\n"
                    f"{row['properties'].get('type_id', '')}\n{box}")
            self.names.addItem(text)
            self.names.item(index).setToolTip(text)

    def showEvent(self, event):
        super().showEvent(event)
        self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def closeEvent(self, event):
        self.scene.clear()
        super().closeEvent(event)
