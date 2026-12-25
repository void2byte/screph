"""A temporary window for the inspector's existing graph widget."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget


class ElementGraphWindow(QWidget):
    return_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("elementGraphWindow")
        self.graph_layout = QVBoxLayout(self)
        self.graph_layout.setContentsMargins(0, 0, 0, 0)
        self.resize(1000, 700)

    def closeEvent(self, event):
        # The graph belongs to the inspector. Return it before hiding the
        # window; reopening must reuse the same WebEngine page and signals.
        self.return_requested.emit()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)
