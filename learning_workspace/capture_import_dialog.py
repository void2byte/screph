"""Beginner-facing scope and sampling dialog for Capture dataset import."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True, slots=True)
class CaptureImportSelection:
    scope: str
    ranges: tuple[tuple[int, int], ...]
    stride: int


class CaptureImportDialog(QDialog):
    """Choose visible Timeline intervals without exposing commands or code."""

    def __init__(
        self,
        *,
        frame_count: int,
        current_frame: int,
        selected_ranges: tuple[tuple[int, int], ...],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if isinstance(frame_count, bool) or not isinstance(frame_count, int):
            raise TypeError("frame_count must be an integer")
        if frame_count < 1:
            raise ValueError("frame_count must be positive")
        self._frame_count = frame_count
        self._current_frame = min(max(0, int(current_frame)), frame_count - 1)
        self._selected_ranges = _bounded_ranges(selected_ranges, frame_count)

        self.setObjectName("learningCaptureImportDialog")
        self.setWindowTitle(self.tr("Добавить кадры Capture/Timeline"))
        self.setSizeGripEnabled(True)

        layout = QVBoxLayout(self)
        intro = QLabel(
            self.tr(
                "Screph скопирует выбранные кадры в текущий датасет. "
                "После импорта они не синхронизируются с Capture."
            ),
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.scope_combo = QComboBox(self)
        self.scope_combo.setObjectName("learningCaptureImportScope")
        if self._selected_ranges:
            self.scope_combo.addItem(
                self.tr("Выбранные интервалы Timeline"),
                "selection",
            )
        self.scope_combo.addItem(self.tr("Текущий кадр"), "current")
        self.scope_combo.addItem(self.tr("Весь Timeline"), "all")
        form.addRow(self.tr("Какие кадры:"), self.scope_combo)

        self.stride_spin = QSpinBox(self)
        self.stride_spin.setObjectName("learningCaptureImportStride")
        self.stride_spin.setRange(1, frame_count)
        self.stride_spin.setValue(1)
        self.stride_spin.setSuffix(self.tr(" кадр"))
        form.addRow(self.tr("Брать каждый:"), self.stride_spin)
        layout.addLayout(form)

        self.summary_label = QLabel(self)
        self.summary_label.setObjectName("learningCaptureImportSummary")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        provenance = QLabel(
            self.tr(
                "В датасете сохранятся Timeline revision, исходный asset/frame, "
                "timestamp и доступный fingerprint. Эти данные позволяют "
                "проверять происхождение; при создании версии кадры одного "
                "source asset не попадут одновременно в обучение и проверку."
            ),
            self,
        )
        provenance.setWordWrap(True)
        layout.addWidget(provenance)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.setObjectName("learningCaptureImportButtons")
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText(self.tr("Проверить кадры"))
        ok_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.scope_combo.currentIndexChanged.connect(self._update_summary)
        self.stride_spin.valueChanged.connect(self._update_summary)
        self._update_summary()

    def selection(self) -> CaptureImportSelection:
        scope = str(self.scope_combo.currentData() or "")
        return CaptureImportSelection(
            scope=scope,
            ranges=self._ranges_for_scope(scope),
            stride=self.stride_spin.value(),
        )

    def _ranges_for_scope(self, scope: str) -> tuple[tuple[int, int], ...]:
        if scope == "selection" and self._selected_ranges:
            return self._selected_ranges
        if scope == "current":
            return ((self._current_frame, self._current_frame),)
        if scope == "all":
            return ((0, self._frame_count - 1),)
        raise ValueError(f"Unsupported Capture import scope: {scope}")

    def _update_summary(self, *_args) -> None:
        scope = str(self.scope_combo.currentData() or "")
        ranges = self._ranges_for_scope(scope)
        stride = self.stride_spin.value()
        count = sum(((end - start) // stride) + 1 for start, end in ranges)
        intervals = ", ".join(
            f"{start + 1}–{end + 1}" if start != end else str(start + 1)
            for start, end in ranges
        )
        self.summary_label.setText(
            self.tr(
                "Интервалы: {intervals}. Будет проверено до {count} кадров; "
                "нечитаемые и точные дубликаты будут показаны до добавления."
            ).format(intervals=intervals, count=count)
        )


def _bounded_ranges(
    ranges: tuple[tuple[int, int], ...],
    frame_count: int,
) -> tuple[tuple[int, int], ...]:
    bounded = []
    for start, end in ranges:
        start = min(max(0, int(start)), frame_count - 1)
        end = min(max(start, int(end)), frame_count - 1)
        bounded.append((start, end))
    return tuple(bounded)


__all__ = ["CaptureImportDialog", "CaptureImportSelection"]
