from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


class TimelineSelectionSummary(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.total_label = QLabel("Intervals: 0", self)
        self.active_label = QLabel("Active: none", self)
        self.mode_label = QLabel("Mode: replace", self)

        layout.addWidget(self.total_label)
        layout.addWidget(self.active_label)
        layout.addWidget(self.mode_label)
        layout.addStretch(1)

    def set_snapshot(self, snapshot: object | None) -> None:
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        self.total_label.setText(f"Intervals: {len(selections)}")

        if active is not None and getattr(active, "interval", None) is not None:
            interval = active.interval
            self.active_label.setText(
                f"Active: {interval.normalized_start_frame + 1}-{interval.normalized_end_frame + 1}"
            )
            mode = "draft" if getattr(active, "is_draft", False) else "committed"
            if "add" in str(getattr(active, "source", "")):
                mode = f"{mode}+add"
            self.mode_label.setText(f"Mode: {mode}")
            return

        self.active_label.setText("Active: none")
        self.mode_label.setText("Mode: replace")
