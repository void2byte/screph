"""Exact source-pixel geometry editor with a reversible Canvas preview."""

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
)

from visual_authoring import GeometryBounds
from screen_selector.selector.ui.authoring.frames.geometry import (
    capture,
    geometries_for,
    resize_plan,
    union_bounds,
)


class FrameGeometryDialog(QDialog):
    def __init__(self, controller, subjects):
        super().__init__(controller.view)
        self.setObjectName("frameGeometryDialog")
        self.setWindowTitle(self.tr("Геометрия областей"))
        self.controller = controller
        self.subjects = subjects
        self.session = capture(controller, subjects)
        if self.session is None:
            return
        self.originals = geometries_for(controller, subjects)
        bounds = union_bounds(self.originals)
        self.ratio = bounds.width / max(1, bounds.height)
        self._changing = False
        layout = QVBoxLayout(self)
        self.summary = QLabel(
            self.tr(
                "Областей: {count}. Координаты в пикселях исходного изображения."
            ).format(count=len(subjects))
        )
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        form = QFormLayout()
        self.form = form
        layout.addLayout(form)
        self.fields = {}
        for key, title, value in (
            ("x", "X", bounds.left),
            ("y", "Y", bounds.top),
            ("width", self.tr("Ширина"), bounds.width),
            ("height", self.tr("Высота"), bounds.height),
        ):
            field = QSpinBox(self)
            field.setObjectName("frameGeometry_" + key)
            field.setRange(1 if key in {"width", "height"} else -10_000_000, 10_000_000)
            field.setValue(round(value))
            if key in {"width", "height"} and value == 0:
                field.setRange(0, 0)
            self.fields[key] = field
            form.addRow(title, field)
        self.proportions = QCheckBox(self.tr("Сохранять пропорции"), self)
        self.proportions.setChecked(controller.frame_action_state.keep_proportions)
        self.proportions.setEnabled(bounds.width > 0 and bounds.height > 0)
        layout.addWidget(self.proportions)
        for key, field in self.fields.items():
            field.valueChanged.connect(lambda _value, k=key: self.preview(k))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons = buttons
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.error = QLabel(self)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        self.retranslate_ui()

    def retranslate_ui(self):
        if self.session is None:
            return
        self.setWindowTitle(self.tr("Геометрия областей"))
        self.summary.setText(
            self.tr(
                "Областей: {count}. Координаты в пикселях исходного изображения."
            ).format(count=len(self.subjects))
        )
        self.form.labelForField(self.fields["width"]).setText(self.tr("Ширина"))
        self.form.labelForField(self.fields["height"]).setText(self.tr("Высота"))
        self.proportions.setText(self.tr("Сохранять пропорции"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def preview(self, changed):
        if self._changing or self.session is None:
            return
        if not self.session.current():
            self.reject()
            return
        self._changing = True
        try:
            if self.proportions.isEnabled() and self.proportions.isChecked():
                if changed == "width":
                    self.fields["height"].setValue(
                        round(self.fields["width"].value() / self.ratio)
                    )
                elif changed == "height":
                    self.fields["width"].setValue(
                        round(self.fields["height"].value() * self.ratio)
                    )
            f = {key: field.value() for key, field in self.fields.items()}
            self.session.apply_geometries(
                resize_plan(
                    self.originals,
                    GeometryBounds.from_xywh(f["x"], f["y"], f["width"], f["height"]),
                )
            )
            self.error.clear()
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        except ValueError:
            self.session.cancel()
            self.error.setText(
                self.tr("Эти размеры не образуют допустимую область. Увеличьте размер.")
            )
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        finally:
            self._changing = False
            self.controller.update_view()

    def done(self, result):
        if self.session is not None:
            if result == QDialog.DialogCode.Accepted:
                self.session.finish(label=self.tr("Изменить геометрию областей"))
                self.controller.frame_action_state.keep_proportions = (
                    self.proportions.isChecked()
                )
            else:
                self.session.cancel()
            self.controller.update_view()
        super().done(result)


def edit_geometry(controller, subjects):
    dialog = FrameGeometryDialog(controller, subjects)
    if dialog.session is not None:
        dialog.exec()
    dialog.deleteLater()
