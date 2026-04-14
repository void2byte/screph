from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


class TimelineStatusBar(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.implementation_label = QLabel("Timeline: advanced", self)
        self.backend_label = QLabel("Selection backend: pyqtgraph", self)
        self.ready_label = QLabel("Ready: no", self)
        self.message_label = QLabel("", self)

        layout.addWidget(self.implementation_label)
        layout.addWidget(self.backend_label)
        layout.addWidget(self.ready_label)
        layout.addWidget(self.message_label, 1)

    @Slot(str)
    def set_implementation(self, implementation: str) -> None:
        normalized = str(implementation or "legacy")
        self.implementation_label.setText(f"Timeline: {normalized}")

    @Slot(str)
    def set_selection_backend(self, backend_name: str) -> None:
        normalized = str(backend_name or "pyqtgraph")
        self.backend_label.setText(f"Selection backend: {normalized}")

    @Slot(bool)
    def set_ready(self, ready: bool) -> None:
        self.ready_label.setText("Ready: yes" if ready else "Ready: no")

    @Slot(str)
    def set_status_message(self, message: str) -> None:
        self.message_label.setText(str(message or ""))
