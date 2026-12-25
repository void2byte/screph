"""Small parts of the support composer: the chosen image and the reason that blocks sending."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QWidget

from ui_common.compact_icons import set_compact_icon

from .header import ElidedHeaderLabel
from .images import decode_image
from .styles import attachment_chip_style, notice_style

PREVIEW_SIZE = QSize(72, 48)


def size_text(size: int) -> str:
    if size < 1024 * 1024:
        return QCoreApplication.translate("AccountMessages", "{value:.0f} КБ").format(value=size / 1024)
    return QCoreApplication.translate("AccountMessages", "{value:.1f} МБ").format(value=size / (1024 * 1024))


class AttachmentChip(QFrame):
    """The image that will be sent, with its preview and removal."""

    removed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("supportChatAttachment")
        self.setStyleSheet(attachment_chip_style())
        self._path = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 4, 4, 4)
        self.preview = QLabel(self)
        self.preview.setObjectName("supportChatAttachmentPreview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.preview)
        self.label = ElidedHeaderLabel(preferred_chars=30, minimum_chars=8, parent=self)
        self.label.setObjectName("supportChatAttachmentName")
        row.addWidget(self.label, 1)
        self.remove_button = QToolButton(self)
        self.remove_button.setObjectName("supportChatRemoveAttachment")
        self.remove_button.setAutoRaise(True)
        self.remove_button.clicked.connect(self.removed)
        row.addWidget(self.remove_button)
        self.retranslate_ui()
        self.hide()

    def set_path(self, path: str) -> None:
        if path != self._path:
            self._path = path
            self.preview.clear()
            self.preview.hide()
            if path:
                ratio = self.devicePixelRatioF()
                decode_image(path, lambda image: self._show_preview(path, image, ratio),
                             bound=PREVIEW_SIZE * ratio)
        self.setVisible(bool(path))
        self._update_text()

    def _show_preview(self, path: str, image: QImage | None, ratio: float) -> None:
        if path != self._path or image is None:
            return
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self.preview.setPixmap(pixmap)
        self.preview.show()

    def _update_text(self) -> None:
        if not self._path:
            self.label.setText("")
            return
        path = Path(self._path)
        try:
            size = path.stat().st_size
        except OSError:
            self.label.setText(QCoreApplication.translate(
                "DeveloperSupportChatWidget", "Файл недоступен: {name}").format(name=path.name))
            return
        name = self.tr("Снимок из буфера обмена") if path.name.startswith("pasted-") else path.name
        self.label.setText(f"{name} · {size_text(size)}")

    def retranslate_ui(self) -> None:
        set_compact_icon(self.remove_button, QCoreApplication.translate(
            "DeveloperSupportChatWidget", "Убрать вложение"), glyph="close")
        self._update_text()


class SendNotice(QFrame):
    """Explains next to the composer why the draft cannot be sent now."""

    confirmed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("supportChatNotice")
        self.setStyleSheet(notice_style())
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        self.label = QLabel(self)
        self.label.setObjectName("supportChatNoticeText")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        self.confirm_button = QPushButton(self)
        self.confirm_button.setObjectName("supportChatConfirmDraft")
        self.confirm_button.clicked.connect(self.confirmed)
        row.addWidget(self.confirm_button)
        self.hide()

    def show_reason(self, text: str, *, action: str = "") -> None:
        self.label.setText(text)
        self.confirm_button.setText(action)
        self.confirm_button.setVisible(bool(action))
        self.setVisible(bool(text))
