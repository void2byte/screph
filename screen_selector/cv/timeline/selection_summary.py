from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


class TimelineSelectionSummary(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._snapshot: object | None = None
        self._frame_projection = None
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

        self.total_label = QLabel(self)
        self.active_label = QLabel(self)
        self.mode_label = QLabel(self)
        self.hidden_label = QLabel(self)

        self._layout.addWidget(self.total_label)
        self._layout.addWidget(self.active_label)
        self._layout.addWidget(self.mode_label)
        self._layout.addWidget(self.hidden_label)
        self._layout.addStretch(1)
        self.retranslate_ui()

    def set_snapshot(self, snapshot: object | None) -> None:
        self._snapshot = snapshot
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        self._update_hidden_count(selections)
        active = getattr(snapshot, "active", None)
        self.total_label.setText(
            self.tr("Интервалы: {count}").format(count=len(selections))
        )

        if active is not None and getattr(active, "interval", None) is not None:
            interval = active.interval
            self.active_label.setText(
                self.tr("Активный: {start}-{end}").format(
                    start=interval.normalized_start_frame + 1,
                    end=interval.normalized_end_frame + 1,
                )
            )
            if getattr(active, "is_draft", False):
                status = self.tr("Черновик")
            elif "add" in str(getattr(active, "source", "")):
                status = self.tr("Режим добавления")
            else:
                status = self.tr("Готово")
            self.mode_label.setText(status)
            return

        self.active_label.setText(self.tr("Активный: нет"))
        self.mode_label.setText(self.tr("Готово"))

    def set_compact_mode(self, enabled: bool = True) -> None:
        compact = bool(enabled)
        self._layout.setSpacing(6 if compact else 8)

    def set_frame_projection(self, projection) -> None:
        if projection is not self._frame_projection:
            self._frame_projection = projection
            self._update_hidden_count(tuple(getattr(self._snapshot, "selections", ()) or ()))

    def _update_hidden_count(self, selections) -> None:
        projection = self._frame_projection
        hidden = 0
        if projection is not None and projection.is_filtered:
            ranges = sorted((item.interval.normalized_start_frame, item.interval.normalized_end_frame)
                            for item in selections if item.interval is not None and not item.is_draft)
            merged = []
            for start, end in ranges:
                if merged and start <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            hidden = sum(end - start + 1 - projection.count_in_range(start, end)
                         for start, end in merged)
        self.hidden_label.setText(self.tr("Выбрано вне вида: {count}").format(count=hidden))
        self.hidden_label.setVisible(hidden > 0)

    def retranslate_ui(self) -> None:
        self.set_snapshot(self._snapshot)
