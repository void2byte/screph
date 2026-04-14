from __future__ import annotations

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class ZoomControls(QWidget):
    zoom_in_requested = Signal()
    zoom_out_requested = Signal()
    zoom_reset_requested = Signal()
    fit_to_content_requested = Signal()
    fit_to_current_frame_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.zoom_out_button = QPushButton("-", self)
        self.zoom_in_button = QPushButton("+", self)
        self.reset_button = QPushButton("Reset", self)
        self.fit_content_button = QPushButton("Fit", self)
        self.fit_current_button = QPushButton("Focus", self)
        self.zoom_label = QLabel("1.00x", self)

        self.zoom_out_button.clicked.connect(self.zoom_out_requested.emit)
        self.zoom_in_button.clicked.connect(self.zoom_in_requested.emit)
        self.reset_button.clicked.connect(self.zoom_reset_requested.emit)
        self.fit_content_button.clicked.connect(self.fit_to_content_requested.emit)
        self.fit_current_button.clicked.connect(self.fit_to_current_frame_requested.emit)

        for widget in (
            self.zoom_out_button,
            self.zoom_in_button,
            self.reset_button,
            self.fit_content_button,
            self.fit_current_button,
            self.zoom_label,
        ):
            layout.addWidget(widget)
        layout.addStretch(1)

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        self.zoom_label.setText(f"{float(zoom_level):.2f}x")

    @Slot(bool)
    def set_zoom_enabled(self, enabled: bool) -> None:
        self.zoom_out_button.setEnabled(enabled)
        self.zoom_in_button.setEnabled(enabled)
        self.reset_button.setEnabled(enabled)
        self.fit_content_button.setEnabled(enabled)
        self.fit_current_button.setEnabled(enabled)
