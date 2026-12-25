"""Transient inspection of the exact image currently displayed in a CV preview."""

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QStyle, QToolButton, QVBoxLayout, QWidget

from .result_image_view import ResultImageView


class PreviewPopupButton(QToolButton):
    def __init__(self, preview, parent=None):
        super().__init__(parent)
        self._preview = preview
        self.setObjectName("cvPreviewPopupButton")
        self.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarMaxButton))
        self.clicked.connect(lambda: preview.show_large_preview(origin=self))
        preview.preview_changed.connect(self._refresh_enabled)
        self._refresh_enabled()
        self.retranslate_ui()

    def _refresh_enabled(self):
        controller = self._preview.processing_preview
        self.setEnabled(controller.can_open() if controller is not None else self._preview.has_preview_image())

    def retranslate_ui(self):
        text = self.tr("Открыть крупный предпросмотр")
        self.setToolTip(text)
        self.setAccessibleName(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class PreviewPopup(QWidget):
    def __init__(self, image, anchor):
        super().__init__(anchor, Qt.WindowType.Popup)
        self.setObjectName("cvPreviewPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.title_label = QLabel(self)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("cvPreviewPopupClose")
        self.close_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton))
        self.close_button.clicked.connect(self.close)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.close_button)
        layout.addLayout(header)
        self.viewer = ResultImageView(self)
        self.viewer.setObjectName("cvPreviewPopupImage")
        self.viewer.set_image(image)
        layout.addWidget(self.viewer, 1)
        self.retranslate_ui()

        available = anchor.screen().availableGeometry()
        image_hint = self.viewer.sizeHint().expandedTo(QSize(
            self.viewer.minimumSizeHint().width() * 2,
            self.viewer.minimumSizeHint().height() * 2,
        ))
        margins = layout.contentsMargins()
        hint = image_hint + QSize(margins.left() + margins.right(), margins.top() + margins.bottom() + self.close_button.sizeHint().height() + layout.spacing())
        self.resize(hint.boundedTo(QSize(available.width() * 4 // 5, available.height() * 4 // 5)))
        point = anchor.mapToGlobal(QPoint(0, anchor.height()))
        self.move(
            max(available.left(), min(point.x(), available.right() - self.width() + 1)),
            max(available.top(), min(point.y(), available.bottom() - self.height() + 1)),
        )

    def retranslate_ui(self):
        self.title_label.setText(self.tr("Результат обработки"))
        self.setWindowTitle(self.title_label.text())
        text = self.tr("Закрыть предпросмотр")
        self.close_button.setToolTip(text)
        self.close_button.setAccessibleName(text)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate:
            self.close()
        return super().event(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
