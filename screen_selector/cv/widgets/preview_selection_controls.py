"""Small shared output selector; authoring selection stays with the editors."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QToolButton, QWidget


class PreviewSelectionControls(QWidget):
    def __init__(self, selection, parent=None, *, include_open=True):
        super().__init__(parent)
        self.selection = selection
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.combo = QComboBox(self)
        self.combo.setObjectName("cvPreviewStep")
        self.combo.setMinimumContentsLength(14)
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.pin = QToolButton(self)
        self.pin.setObjectName("cvPreviewPin")
        self.pin.setCheckable(True)
        layout.addWidget(self.combo, 1)
        layout.addWidget(self.pin)
        self.open_button = None
        if include_open:
            self.open_button = selection.preview.create_popup_button(self)
            layout.addWidget(self.open_button)
        # The theme caps combo width; keep the step buttons beside the combo.
        layout.addStretch(0)
        self.combo.currentIndexChanged.connect(lambda: selection.select(self.combo.currentData()))
        self.pin.toggled.connect(selection.pin)
        selection.changed.connect(self.refresh)
        self.retranslate_ui()

    def refresh(self):
        self.selection.sync_controls(self.combo, self.pin)
        text = self.tr("Открепить и следовать за выбранным шагом") if self.pin.isChecked() else self.tr("Закрепить отображаемый шаг")
        self.pin.setToolTip(text)
        self.pin.setAccessibleName(text)
        if self.open_button is not None:
            self.open_button._refresh_enabled()

    def retranslate_ui(self):
        text = self.tr("Шаг предпросмотра")
        self.combo.setToolTip(text)
        self.combo.setAccessibleName(text)
        self._update_pin_icon()
        self.refresh()

    def _update_pin_icon(self):
        bitmap = QPixmap(18, 18)
        bitmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(bitmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().buttonText().color()
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(color)
        painter.translate(9, 8)
        painter.rotate(35)
        painter.drawPolygon(QPolygonF([QPointF(-3, -5), QPointF(3, -5), QPointF(2, 0), QPointF(4, 3), QPointF(-4, 3), QPointF(-2, 0)]))
        painter.drawLine(QPointF(0, 3), QPointF(0, 8))
        painter.end()
        self.pin.setIcon(QIcon(bitmap))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.PaletteChange:
            self._update_pin_icon()
