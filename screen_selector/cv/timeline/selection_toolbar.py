from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class TimelineSelectionToolbar(QWidget):
    clear_requested = Signal()
    focus_requested = Signal()
    export_requested = Signal()
    import_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.summary_label = QLabel("Selection: none", self)
        self.hint_label = QLabel("Shift+Drag to select, Ctrl+Shift+Drag to add", self)
        self.focus_button = QPushButton("Focus Selection", self)
        self.export_button = QPushButton("Export Selection", self)
        self.import_button = QPushButton("Import Selection", self)
        self.clear_button = QPushButton("Clear Selection", self)

        self.focus_button.clicked.connect(self.focus_requested.emit)
        self.export_button.clicked.connect(self.export_requested.emit)
        self.import_button.clicked.connect(self.import_requested.emit)
        self.clear_button.clicked.connect(self.clear_requested.emit)

        layout.addWidget(self.summary_label)
        layout.addWidget(self.hint_label, 1)
        layout.addWidget(self.focus_button)
        layout.addWidget(self.export_button)
        layout.addWidget(self.import_button)
        layout.addWidget(self.clear_button)
        self.set_snapshot(None)

    def set_snapshot(self, snapshot: object | None) -> None:
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        count = len(selections)
        if active is not None and getattr(active, "is_draft", False):
            count += 1

        if active is not None and getattr(active, "interval", None) is not None:
            interval = active.interval
            self.summary_label.setText(
                f"Selection: {count} | Active {interval.normalized_start_frame + 1}-{interval.normalized_end_frame + 1}"
            )
        else:
            self.summary_label.setText(f"Selection: {count}" if count else "Selection: none")

        has_active_interval = active is not None and getattr(active, "interval", None) is not None
        self.focus_button.setEnabled(has_active_interval)
        self.export_button.setEnabled(count > 0)
        self.import_button.setEnabled(True)
        self.clear_button.setEnabled(count > 0)
