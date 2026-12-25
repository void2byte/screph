"""A preview replacement revokes its previous execution identity atomically."""

from PySide6.QtCore import Signal, QSize, Qt
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid


class ResultPreviewLabel(QLabel):
    preview_changed = Signal()
    result_display = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._preview_popup = None
        self.processing_preview = None

    def has_preview_image(self):
        pixmap = self.pixmap()
        return pixmap is not None and not pixmap.isNull()

    def create_popup_button(self, parent=None):
        from .preview_popup import PreviewPopupButton

        return PreviewPopupButton(self, parent)

    def show_large_preview(self, origin=None, settings_dialog=None):
        if self.processing_preview is not None:
            return self.processing_preview.open_window(origin, settings_dialog)
        if not self.has_preview_image():
            return None
        from .preview_popup import PreviewPopup

        self._close_preview_popup()
        popup = PreviewPopup(self.pixmap().toImage().copy(), self)
        self._preview_popup = popup
        popup.destroyed.connect(lambda: self._popup_destroyed(popup))
        popup.show()
        popup.viewer.setFocus(Qt.FocusReason.PopupFocusReason)
        return popup

    def _popup_destroyed(self, popup):
        if self._preview_popup is popup:
            self._preview_popup = None

    def _close_preview_popup(self):
        popup, self._preview_popup = self._preview_popup, None
        if popup is not None and isValid(popup):
            popup.close()

    def setPixmap(self, pixmap):
        if self.processing_preview is None:
            self._close_preview_popup()
        self.result_display = None
        super().setPixmap(pixmap)
        self.preview_changed.emit()

    def setText(self, text):
        if self.processing_preview is None:
            self._close_preview_popup()
        self.result_display = None
        super().setText(text)
        self.preview_changed.emit()

    def clear(self):
        if self.processing_preview is None:
            self._close_preview_popup()
        self.result_display = None
        super().clear()
        self.preview_changed.emit()

    def sizeHint(self):
        return QSize(320, 160) if self.processing_preview is not None else super().sizeHint()

    def minimumSizeHint(self):
        return QSize(120, 120) if self.processing_preview is not None else super().minimumSizeHint()
