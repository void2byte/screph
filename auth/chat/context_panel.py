"""Review and explicit recovery of a frozen delivery with unknown outcome."""

import json
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout,
)
from feedback.media_contract import MediaDescriptor
from feedback.text_references import links_as_labels
from ui_common.non_blocking_dialogs import show_non_blocking_message_box

from .styles import notice_style


class ContextDeliveryPanel(QFrame):
    media_preview_requested = Signal(object)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.setObjectName("contextDeliveryPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        self.setStyleSheet(notice_style().replace("#supportChatNotice", "#contextDeliveryPanel"))
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        self.summary = QLabel(self)
        self.summary.setObjectName("pendingContextSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.preview = QPlainTextEdit(self)
        self.preview.setObjectName("pendingContextExactPreview")
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(160)
        self.preview.hide()
        self.media_choice = QComboBox(self)
        self.media_choice.setObjectName("pendingMediaChoice")
        self.media_preview = QPushButton(self)
        self.media_preview.setObjectName("previewPendingMedia")
        self.media_preview.clicked.connect(self._preview_media)
        media_row = QHBoxLayout()
        media_row.addWidget(self.media_choice, 1)
        media_row.addWidget(self.media_preview)
        layout.addLayout(media_row)
        row = QHBoxLayout()
        self.retry = QPushButton(self)
        self.retry.setObjectName("retryPendingContext")
        self.retry.clicked.connect(lambda: session.retry_pending_context(origin=self.parentWidget()))
        self.archive = QPushButton(self)
        self.archive.setObjectName("archivePendingContext")
        self.archive.clicked.connect(self._archive)
        self.details = QToolButton(self)
        self.details.setObjectName("pendingContextDetails")
        self.details.setCheckable(True)
        self.details.setAutoRaise(True)
        self.details.toggled.connect(self.preview.setVisible)
        row.addWidget(self.retry)
        row.addWidget(self.archive)
        row.addStretch()
        row.addWidget(self.details)
        layout.addLayout(row)
        layout.addWidget(self.preview)
        session.delivery_changed.connect(self.refresh)
        session.busy_changed.connect(self.refresh)
        session.scope_review_changed.connect(self.refresh)
        self.refresh()

    def refresh(self, *_args):
        # A message on its way is not a question to the person yet.
        delivery = self.session._delivery
        pending, unreadable = delivery.unresolved, delivery.storage_error
        self.setVisible(pending is not None or unreadable)
        self.label.setText(delivery.status if unreadable else self.tr(
            "Сервер не подтвердил прошлое сообщение. Повторите отправку: дубликат не появится."))
        for item in (self.summary, self.retry, self.details):
            item.setHidden(unreadable)
        self.retry.setText(self.tr("Повторить"))
        self.details.setText(self.tr("Точные данные"))
        self.details.setToolTip(self.tr("Показать неизменяемый состав прошлого сообщения"))
        self.summary.setText(self._summary(pending) if pending else "")
        self.archive.setText(self.tr("В локальный архив…"))
        self.retry.setEnabled(not self.session.busy and not self.session.scope_review_required)
        self.archive.setEnabled(not self.session.busy)
        self.preview.setPlainText(json.dumps(pending.wire, ensure_ascii=False, indent=2) if pending else "")
        selected = self.media_choice.currentIndex()
        self.media_choice.clear()
        for index, raw in enumerate(pending.wire.get("media", []) if pending else []):
            descriptor = MediaDescriptor.from_dict(raw)
            self.media_choice.addItem(self.tr("Изображение {number} ({width} × {height})").format(
                number=index + 1, width=descriptor.width, height=descriptor.height), descriptor)
        self.media_choice.setCurrentIndex(max(0, min(selected, self.media_choice.count() - 1)))
        self.media_choice.setVisible(bool(self.media_choice.count()))
        self.media_preview.setVisible(bool(self.media_choice.count()))
        self.media_preview.setText(self.tr("Показать изображение"))

    def _summary(self, pending):
        """The message in words; the exact wire data stays one click away."""
        body = " ".join(str(pending.wire.get("body") or "").split())
        text = links_as_labels(body)
        text = text if len(text) <= 160 else text[:159] + "…"
        observations = (pending.wire.get("context") or {}).get("observations") or []
        labels = ", ".join(str(item.get("label") or item.get("id") or "") for item in observations[:4])
        if len(observations) > 4:
            labels += self.tr(" и ещё {count}").format(count=len(observations) - 4)
        parts = [f"«{text}»"] if text else []
        if labels:
            parts.append(self.tr("Объекты: {labels}").format(labels=labels))
        return "\n".join(parts)

    def _preview_media(self):
        descriptor = self.media_choice.currentData()
        pending = self.session.pending_context_submission
        if (isinstance(descriptor, MediaDescriptor) and pending is not None
                and descriptor.to_dict() in pending.wire.get("media", [])):
            self.media_preview_requested.emit(descriptor)

    def _archive(self):
        pending = self.session.pending_context_submission

        def confirmed(button):
            if button == QMessageBox.StandardButton.Yes and self.session.pending_context_submission == pending:
                self.session.archive_pending_context()

        show_non_blocking_message_box(
            self, icon=QMessageBox.Icon.Warning, title=self.tr("Неизвестный результат отправки"),
            text=self.tr("Сообщение могло быть принято сервером. Перемещение в локальный архив не отменяет доставку; новая отправка может создать дубликат. Продолжить?"),
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            default_button=QMessageBox.StandardButton.No, on_button=confirmed)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh()
