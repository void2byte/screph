"""Manual numeric ROI entry for one imported image, not a Canvas ROI editor."""

from uuid import uuid4

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QSpinBox,
)

from screen_selector.cv.uav.manual_object_task import make_manual_object_task


class UavObjectTaskDialog(QDialog):
    def __init__(self, frame, source, parent=None):
        super().__init__(parent)
        self.setObjectName("uav_object_task_dialog")
        self.frame, self.source = frame, source
        self.task_card = None
        self.fields = {}
        self.form = QFormLayout(self)
        self.source_label = QLabel(self)
        self.source_label.setWordWrap(True)
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.form.addRow(self.source_label)
        height, width = frame.image.shape[:2]
        # The existing detector treats threshold=0 as its default, not zero.
        for key, minimum, maximum, value in (
            ("x", 0, width - 1, 0), ("y", 0, height - 1, 0),
            ("width", 1, width, width), ("height", 1, height, height),
            ("threshold", 1, 255, 200),
            ("min_area", 1, min(width * height, 1_000_000_000), 10),
        ):
            field = QSpinBox(self)
            field.setObjectName(f"uav_object_{key}")
            field.setRange(minimum, min(maximum, 2_147_483_647))
            field.setValue(value)
            self.fields[key] = field
            self.form.addRow(QLabel(self), field)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.form.addRow(self.hint)
        self.error = QLabel(self)
        self.error.setWordWrap(True)
        self.form.addRow(self.error)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.form.addRow(self.buttons)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Object task (experimental)"))
        height, width = self.frame.image.shape[:2]
        self.source_label.setText(self.tr("Source: {source} ({width} x {height} px)").format(
            source=self.frame.source_ref, width=width, height=height,
        ))
        for key, label in (
            ("x", self.tr("ROI X (px)")), ("y", self.tr("ROI Y (px)")),
            ("width", self.tr("ROI width (px)")), ("height", self.tr("ROI height (px)")),
            ("threshold", self.tr("Brightness threshold")),
            ("min_area", self.tr("Minimum object area (pixels)")),
        ):
            self.form.labelForField(self.fields[key]).setText(label)
            self.fields[key].setAccessibleName(label)
        self.hint.setText(self.tr(
            "Find bright regions inside this image ROI, not semantic classes. "
            "This replaces the active plan and clears transient results. "
            "Then use Run plan and Explain markup links; no review or markup is applied."
        ))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Use object plan"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        if self.error.text():
            self._show_error()

    def _show_error(self):
        self.error.setText(self.tr("Use one 8-bit color image and a non-empty ROI entirely inside it."))

    def accept(self):
        self.task_card = None
        for field in self.fields.values():
            field.interpretText()
        try:
            self.task_card = make_manual_object_task(
                self.frame, self.source,
                {k: self.fields[k].value() for k in ("x", "y", "width", "height")},
                task_id=f"manual-object-{uuid4().hex}",
                goal=self.tr("Find bright object candidates in the selected ROI"),
            )
        except ValueError:
            self._show_error()
            return
        super().accept()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "buttons"):
            self.retranslate_ui()
