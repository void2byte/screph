"""One offered or received change before the person decides. Everything it shows was signed."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from runtime.program_changes.store import OFF_WITHDRAWN
from ui_common.palette import make_secondary

from .difference_view import DifferenceView
from .review import ChangeReview, ReceivedChange
from .texts import content_lines, state_text


def plain_label(parent: QWidget, name: str, *, secondary: bool = False, selectable: bool = False) -> QLabel:
    """The text came from a person or from the site, so nothing in it may act as markup."""
    label = QLabel(parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if secondary:
        make_secondary(label)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                      | Qt.TextInteractionFlag.TextSelectableByKeyboard)
    return label


class ChangeReviewDialog(QDialog):
    switch_requested = Signal(str, bool)  # change id, on

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("programChangeReview")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._review: ChangeReview | None = None
        self._item: ReceivedChange | None = None
        self._switched_off = self._busy = False
        self._message = ""
        root = QVBoxLayout(self)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(self.scroll)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.title_label = plain_label(body, "changeTitle", selectable=True)
        font = self.title_label.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.25)
        self.title_label.setFont(font)
        self.summary_label = plain_label(body, "changeSummary", selectable=True)
        self.facts_label = plain_label(body, "changeFacts", secondary=True, selectable=True)
        self.warning_label = plain_label(body, "changeWarning")
        self.difference = DifferenceView(body)
        for widget in (self.title_label, self.summary_label, self.facts_label, self.warning_label):
            layout.addWidget(widget)
        layout.addWidget(self.difference, 1)
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)
        self.status_label = plain_label(self, "changeStatus", selectable=True)
        root.addWidget(self.status_label)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.close_button = QPushButton(self)
        self.close_button.setObjectName("changeClose")
        self.close_button.clicked.connect(self.close)
        self.switch_button = QPushButton(self)
        self.switch_button.setObjectName("changeSwitch")
        self.switch_button.clicked.connect(self._switch)
        # Enter must never turn a change on by itself.
        self.switch_button.setAutoDefault(False)
        self.close_button.setDefault(True)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.switch_button)
        root.addLayout(buttons)
        metrics = self.fontMetrics()
        self.resize(metrics.averageCharWidth() * 100, metrics.lineSpacing() * 40)
        self.show_loading()

    # --- What is shown --------------------------------------------------------------------------

    def show_loading(self) -> None:
        self.show_message(self.tr("Получаем изменение…"))

    def show_message(self, text: str) -> None:
        """There is nothing to decide about yet: the change is being loaded or was refused."""
        self._review = self._item = None
        self._message, self._busy = text, False
        self._render()

    def show_review(self, review: ChangeReview) -> None:
        self._review, self._message = review, ""
        self._item = ReceivedChange(review.record, problem=review.problem)
        self.difference.show_review(review)
        self._render()
        self.scroll.verticalScrollBar().setValue(0)

    @property
    def change_id(self) -> str:
        return self._review.record.id if self._review else ""

    def show_state(self, item: ReceivedChange, *, switched_off: bool, busy: bool, message: str) -> None:
        self._item, self._switched_off, self._busy, self._message = item, switched_off, busy, message
        self._render()

    def _switch(self) -> None:
        if self._review is not None and not self._busy:
            self.switch_requested.emit(self._review.record.id, not self._item.record.enabled)

    def _render(self) -> None:
        review, item = self._review, self._item
        self.scroll.setVisible(review is not None)
        self.switch_button.setVisible(review is not None)
        self.setWindowTitle(self.tr("Изменение программы"))
        self.close_button.setText(self.tr("Закрыть"))
        if review is None:
            self.status_label.setText(self._message)
            self.status_label.show()
            return
        change, record = review.change, item.record
        self.setWindowTitle(self.tr("Изменение по запросу № {number}").format(number=change.request_number))
        self.title_label.setText(change.title)
        self.summary_label.setText(change.summary)
        self.facts_label.setText("\n".join((
            *content_lines(change),
            self.tr("Подписано ключом разработчика: {names}").format(names=", ".join(review.signers)))))
        self.warning_label.setText(self.tr(
            "Изменение прислал разработчик программы. Оно работает с теми же правами, что и вся программа: "
            "видит ваши файлы и может управлять компьютером. Включайте его, если ждали и доверяете разработчику. "
            "Разработчик узнает, включили вы его или выключили."))
        self.switch_button.setText(self.tr("Выключить") if record.enabled else self.tr("Включить"))
        self.switch_button.setEnabled(not self._busy and (
            record.enabled or item.problem is None and record.off_reason != OFF_WITHDRAWN))
        if not record.enabled and self.switch_button.isEnabled():
            self.close_button.setText(self.tr("Не сейчас"))
        state = state_text(item, switched_off=self._switched_off)
        self.status_label.setText("\n".join(line for line in (state, self._message) if line))
        self.status_label.show()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "switch_button"):
            self.difference.retranslate_ui()
            self._render()
