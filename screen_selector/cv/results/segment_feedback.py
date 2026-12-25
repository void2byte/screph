"""One native, retranslated feedback surface for a segment-save batch."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout
from shiboken6 import isValid

from .segment_attachment import retry_segment_attachment
from .segment_receipt import AttachmentStatus, BundleStatus


class SegmentSaveFeedback(QDialog):
    def __init__(self, panel, receipts):
        super().__init__(panel)
        self.setObjectName("cvSegmentSaveFeedback")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._panel = panel
        self.receipts = tuple(receipts)
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setObjectName("cvSegmentSaveSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary)
        self.details = QTextEdit(self)
        self.details.setObjectName("cvSegmentSaveDetails")
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.addWidget(self.details, 1)
        buttons = QHBoxLayout()
        self.retry_button = QPushButton(self)
        self.retry_button.setObjectName("cvSegmentRetryAttachment")
        self.retry_button.clicked.connect(self._retry)
        buttons.addWidget(self.retry_button)
        self.close_button = QPushButton(self)
        self.close_button.setObjectName("cvSegmentSaveClose")
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        self.retranslate_ui()

    def _retry(self):
        self.retry_button.setEnabled(False)
        try:
            self.receipts = tuple(retry_segment_attachment(self._panel, item)
                                  if item.can_retry_attachment else item for item in self.receipts)
            self._panel.last_segment_save_receipts = self.receipts
        finally:
            self.retranslate_ui()

    def _outcome(self, item) -> str:
        if item.bundle_status == BundleStatus.FAILED:
            return self.tr("Пакет результата не завершён. Записанные артефакты сохранены; привязка не выполнена.")
        if item.attachment_status == AttachmentStatus.ATTACHED:
            if item.complete:
                return self.tr("Результат сохранён и прикреплён к исходному объекту.")
            return self.tr("Результат прикреплён, но сохранение или последующие действия завершились с замечаниями.")
        if item.attachment_status == AttachmentStatus.NOT_REQUESTED:
            return self.tr("Результат сохранён отдельно: объект для привязки не выбран.")
        if item.attachment_status == AttachmentStatus.BLOCKED:
            return self.tr("Результат сохранён, но привязка заблокирована. Проверьте исходный проект, объект и изображение.")
        return self.tr("Результат сохранён, но не прикреплён к объекту. Повторная привязка не создаёт новый пакет.")

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Сохранение сегментов"))
        saved = sum(item.bundle_status != BundleStatus.FAILED for item in self.receipts)
        attached = sum(item.attachment_status == AttachmentStatus.ATTACHED for item in self.receipts)
        if self.receipts and all(item.complete for item in self.receipts):
            text = self.tr("Сохранено и прикреплено к исходному объекту: {count}.").format(count=attached)
        else:
            text = self.tr("Сохранено пакетов: {saved}. Прикреплено: {attached}. Не все действия завершены полностью.").format(
                saved=saved, attached=attached)
        text += "\n" + self.tr("Повторить можно только привязку к исходной цели. Завершение автосохранения проекта проверяется отдельно.")
        self.summary.setText(text)
        self.summary.setAccessibleName(text)
        lines = []
        for number, item in enumerate(self.receipts, 1):
            metadata = item.metadata
            lines.extend((self.tr("Результат {number}: {status}").format(number=number, status=self._outcome(item)),
                          self.tr("Объект: {id}; запуск: {run}").format(id=item.target.context.element_id, run=metadata.get("run_id", "")),
                          self.tr("Артефакт: {}").format(item.image_path or item.target.artifact_root),
                          self.tr("Квитанция: {}").format(Path(item.target.artifact_root) / item.receipt_ref)))
            technical = {key: value for key, value in {
                "error_code": item.error_code, "error_detail": item.error_detail,
                "feedback_error": item.feedback_error, "receipt_error": item.receipt_error,
                "write_report": metadata.get("write_report") if item.bundle_status != BundleStatus.SAVED else None,
            }.items() if value}
            if technical:
                lines.extend((self.tr("Технические подробности:"), json.dumps(technical, ensure_ascii=False, indent=2)))
            lines.append("")
        self.details.setPlainText("\n".join(lines))
        self.details.setAccessibleName(self.tr("Пути и состояние сохранённых результатов"))
        self.retry_button.setText(self.tr("Повторить привязку"))
        self.retry_button.setToolTip(self.tr("Использовать уже сохранённые артефакты; не менять исходную цель."))
        self.retry_button.setEnabled(any(item.can_retry_attachment for item in self.receipts))
        self.close_button.setText(self.tr("Закрыть"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "summary"):
            self.retranslate_ui()


def present_segment_receipts(panel, receipts):
    previous = getattr(panel, "_segment_save_feedback", None)
    if previous is not None and isValid(previous):
        previous.close()
    panel.last_segment_save_receipts = tuple(receipts)
    dialog = SegmentSaveFeedback(panel, receipts)
    panel._segment_save_feedback = dialog
    dialog.show()
    return dialog
