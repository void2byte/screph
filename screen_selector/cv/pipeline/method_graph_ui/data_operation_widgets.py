"""Small explanatory widgets for graph data operations; no execution or IO."""
from PySide6.QtCore import QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QWidget


class MaskOperationExample(QWidget):
    """A fixed example explains operand order; never presented as source preview."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._operation = "union"
        self.setObjectName("cvMaskOperationExample")
        self.setAccessibleName(self.tr("Пример операции с масками A и B"))

    def sizeHint(self):
        return QSize(330, self.fontMetrics().height() * 2 + 70)

    def minimumSizeHint(self):
        return self.sizeHint()

    def set_operation(self, operation):
        self._operation = operation
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.setAccessibleName(self.tr("Пример операции с масками A и B"))
            self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            palette = self.palette()
            painter.setPen(palette.color(QPalette.ColorRole.Text))
            fm = self.fontMetrics()
            painter.drawText(0, fm.ascent(), self.tr("Пример: белые области включены"))
            a = {(r, c) for r in range(1, 4) for c in range(0, 3)}
            b = {(r, c) for r in range(0, 3) for c in range(2, 5)}
            result = {"union": a | b, "intersection": a & b, "subtract": a - b, "xor": a ^ b}.get(self._operation, a)
            for column, (caption, points) in enumerate((("A", a), ("B", b), (self.tr("Результат"), result))):
                left = column * self.width() / 3
                top = fm.height() + 5
                for row in range(4):
                    for cell in range(5):
                        rect = QRectF(left + cell * 12, top + row * 12, 11, 11)
                        painter.fillRect(rect, Qt.GlobalColor.white if (row, cell) in points else Qt.GlobalColor.black)
                painter.drawText(QRectF(left, top + 52, self.width() / 3, fm.height()), Qt.AlignmentFlag.AlignLeft, caption)


def value_fields_for_node(spec, node_id, snapshot):
    """Project only the connected Values producer's last inspection sample."""
    incoming = [edge for edge in spec.edges if edge.enabled and edge.target_node_id == node_id and edge.target_port_key == "values"]
    if len(incoming) != 1 or snapshot is None:
        return []
    edge = incoming[0]
    producer = next((node for node in spec.nodes if node.id == edge.source_node_id), None)
    if producer is None:
        return []
    for entry in reversed(snapshot.trace):
        if entry.get("id") != producer.id or entry.get("type") != producer.node_type or entry.get("runtime_state") == "error":
            continue
        for payload in entry.get("output_payloads", ()):
            if payload.get("port_key") == edge.source_port_key and payload.get("kind") == "values":
                return list(dict(payload.get("debug") or {}).get("value_fields") or [])[:100]
    return []
