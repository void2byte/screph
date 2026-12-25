"""The kind of a message in the composer and the separate consent to process a request with AI."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ui_common.palette import make_secondary

from .request_card import consent_explanation
from .request_session import QUESTION


class RequestKindSelector(QComboBox):
    """Shown only when the site takes requests; an ordinary message stays the default."""

    def __init__(self, session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("supportRequestKind")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        for kind in (QUESTION, "error", "change"):
            self.addItem("", kind)
        self.currentIndexChanged.connect(
            lambda _index: session.choose_request(self.currentData(), session.request_ai_consent))
        self.retranslate_ui()

    def sync(self) -> None:
        with QSignalBlocker(self):
            self.setCurrentIndex(self.findData(self.session.request_kind))
        self.setVisible(self.session.request_capability() is not None)

    def wheelEvent(self, event) -> None:
        event.ignore()  # Scrolling over the composer must not change the kind of the message.

    def retranslate_ui(self) -> None:
        with QSignalBlocker(self):
            self.setItemText(0, self.tr("Вопрос"))
            self.setItemText(1, self.tr("Ошибка"))
            self.setItemText(2, self.tr("Изменение"))
        self.setAccessibleName(self.tr("Вид сообщения"))
        self.setToolTip(self.tr(
            "Вопрос уходит обычным сообщением. Ошибка и изменение получают номер, "
            "и в чате видно, что с ними происходит."))
        self.sync()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class AiConsent(QWidget):
    """Never ticked in advance, and visible only for a request that a named provider may process."""

    def __init__(self, session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("supportRequestAiConsent")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.box = QCheckBox(self)
        self.box.setObjectName("supportRequestAiConsentBox")
        self.box.toggled.connect(lambda checked: session.choose_request(session.request_kind, checked))
        layout.addWidget(self.box)
        self.label = QLabel(self)
        self.label.setObjectName("supportRequestAiConsentText")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        make_secondary(self.label, "font-size: 11px;")
        layout.addWidget(self.label)
        self.retranslate_ui()

    def sync(self) -> None:
        with QSignalBlocker(self.box):
            self.box.setChecked(self.session.request_ai_consent)
        ai = (self.session.request_capability() or {}).get("ai")
        self.setVisible(bool(ai) and self.session.request_kind != QUESTION)
        text = consent_explanation(ai) if ai else ""
        self.label.setText(text)
        self.box.setAccessibleDescription(text)

    def retranslate_ui(self) -> None:
        self.box.setText(self.tr("Разрешаю обработать эту просьбу с помощью ИИ"))
        self.sync()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
