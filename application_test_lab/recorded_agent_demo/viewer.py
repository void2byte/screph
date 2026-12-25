"""Presentation only; never instantiate an Agent runtime or model selector."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from ui_common.agent_chat.transcript_view import ChatTranscriptView, TranscriptMessage


class RecordedAgentDialog(QDialog):
    def __init__(self, reply, parent=None, *, show_origin=True, display=None):
        super().__init__(parent)
        self.reply = reply
        self.display = display
        if display is not None:
            display.verify_source(reply)
        self.show_origin = show_origin
        self.setObjectName("recordedAgentDemoDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.NonModal)
        layout = QVBoxLayout(self)
        self.recorded_label = QLabel(self)
        self.recorded_label.setObjectName("recordedAgentOriginLabel")
        self.recorded_label.setTextFormat(Qt.TextFormat.PlainText)
        self.recorded_label.setWordWrap(True)
        layout.addWidget(self.recorded_label)
        self.metadata_label = QLabel(self)
        self.metadata_label.setTextFormat(Qt.TextFormat.PlainText)
        self.metadata_label.setWordWrap(True)
        layout.addWidget(self.metadata_label)
        self.transcript = ChatTranscriptView(self)
        self.transcript.setObjectName("recordedAgentTranscript")
        self.transcript.set_allowed_link(lambda _url: False)
        layout.addWidget(self.transcript, 1)
        self.resize(1100, 760)
        self.retranslate_ui()
        self.recorded_label.setVisible(True)
        self.metadata_label.hide()

    def retranslate_ui(self):
        if self.display is not None:
            # The finite film companion owns its translated text. The badge must
            # remain visible even when the film omits repeated origin metadata.
            chinese = self.display.locale == "zh-CN"
            self.setWindowTitle("智能体请求 — 录制内容译文" if chinese else "Agent request — translated recording")
            self.recorded_label.setText(("预先准备的模型回答 · " if chinese else "Prepared model response · ") + self.reply.provenance["model"])
            self.metadata_label.setText("Executor: {backend} · Connection: {provider} · Model: {model} · Recorded: {date}".format(
                backend=self.reply.provenance["backend"], provider=self.reply.provenance["provider"],
                model=self.reply.provenance["model"], date=self.reply.provenance["recorded_at"]))
            self.transcript.set_messages([
                TranscriptMessage("recorded-prompt", "user", "请求译文" if chinese else "Translated request", self.display.prompt),
                TranscriptMessage("recorded-answer", "assistant", self.recorded_label.text(), self.display.answer, markdown=True),
            ])
            return
        self.setWindowTitle(self.tr("Запрос к агенту — сохранённый ответ"))
        self.recorded_label.setText(self.tr("Заранее подготовленный ответ модели · {model}").format(
            model=self.reply.provenance["model"]))
        self.metadata_label.setText(self.tr("Исполнитель: {backend} · Подключение: {provider} · Модель: {model} · Записано: {date}").format(
            backend=self.reply.provenance["backend"], provider=self.reply.provenance["provider"],
            model=self.reply.provenance["model"], date=self.reply.provenance["recorded_at"]))
        self.transcript.set_messages([
            TranscriptMessage("recorded-prompt", "user", self.tr("Записанный запрос") if self.show_origin else self.tr("Запрос"), self.reply.prompt),
            TranscriptMessage("recorded-answer", "assistant", self.recorded_label.text(), self.reply.answer, markdown=True),
        ])

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
