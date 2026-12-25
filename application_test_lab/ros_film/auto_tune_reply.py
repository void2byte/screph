"""Read-only presentation of the exact response used by the native CV parser."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout
from shiboken6 import isValid
from ui_common.agent_chat.transcript_view import ChatTranscriptView, TranscriptMessage
from .auto_tune_recording import USER_GOAL


class RecordedCVAnswerView(QDialog):
    def __init__(self, evidence, parent):
        super().__init__(parent)
        if evidence["mode"] != "replay" or evidence["model_invocations"] != 0:
            raise ValueError("Film viewer requires a verified offline replay")
        self.evidence = evidence
        self.setObjectName("rosFilmRecordedCVAnswer")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(1120, 800)
        layout = QVBoxLayout(self)
        self.disclosure = QLabel(self)
        self.disclosure.setWordWrap(True)
        self.disclosure.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.disclosure)
        self.transcript = ChatTranscriptView(self)
        self.transcript.set_allowed_link(lambda _url: False)
        layout.addWidget(self.transcript, 1)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Подбор обработки · записанный ответ VLM"))
        self.disclosure.setText(self.tr(
            "Ответ получен заранее. В этом показе запрос к модели не отправляется. "
            "Операция и параметры применены штатным кодом; изображение обработано заново."))
        self.transcript.set_messages([
            TranscriptMessage("cv-goal", "user", self.tr("Задача обработки"), USER_GOAL),
            TranscriptMessage("cv-answer", "assistant", self.tr("Точный записанный ответ"),
                              self.evidence["raw_response_text"], markdown=True),
        ])

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


def show_answer(ex, evidence):
    view = RecordedCVAnswerView(evidence, ex.selector)
    def close():
        ex.set_host(ex.selector)
        if isValid(view):
            view.close()
            view.deleteLater()
    ex.defer(close)
    try:
        view.showMaximized()
        view.raise_()
        ex.set_host(view)
        yield ex.wait(view.isVisible, "Открыт записанный ответ VLM", 10)
        bar = view.transcript.verticalScrollBar()
        bar.setValue(bar.minimum())
        yield from ex.presentation.point(view.disclosure)
        yield ex.settle(ex.presentation.timing.result_hold)
        # Read the exact response without inventing an extra agent explanation.
        for _ in range(5):
            if bar.value() >= bar.maximum():
                break
            bar.setValue(min(bar.maximum(), bar.value() + max(1, bar.pageStep())))
            yield ex.settle(ex.presentation.timing.result_hold)
        from application_test_lab.narration import finish_speaking
        yield from finish_speaking(ex)
        return [{"manifest_sha256": evidence["manifest_sha256"], "model_invocations": 0,
                 "recording_disclosure": view.disclosure.text(),
                 "screenshot": ex.screenshot("recorded-vlm-response")}]
    finally:
        close()
