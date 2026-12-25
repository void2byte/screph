"""The list of received changes on the updates page. Absent until something was received."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QGroupBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from runtime.program_changes.store import OFF_WITHDRAWN

from .controller import ProgramChangesController, program_changes_controller
from .review import ReceivedChange
from .review_dialog import plain_label
from .texts import state_text


class _ChangeRow(QFrame):
    def __init__(self, controller: ProgramChangesController, item: ReceivedChange, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("receivedChange")
        self._controller, self._item = controller, item
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        self.title_label = plain_label(self, "receivedChangeTitle")
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.state_label = plain_label(self, "receivedChangeState")
        self.problem_label = plain_label(self, "receivedChangeProblem")
        for label in (self.title_label, self.state_label, self.problem_label):
            layout.addWidget(label)
        buttons = QHBoxLayout()
        self.switch_button = QPushButton(self)
        self.switch_button.setObjectName("receivedChangeSwitch")
        self.switch_button.clicked.connect(self._switch)
        self.review_button = QPushButton(self)
        self.review_button.setObjectName("receivedChangeReview")
        self.review_button.clicked.connect(self._review)
        self.request_button = QPushButton(self)
        self.request_button.setObjectName("receivedChangeRequest")
        self.request_button.clicked.connect(
            lambda: self._controller.open_request(self._item.record.request_sha256, self.window()))
        for button in (self.switch_button, self.review_button, self.request_button):
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)

    def _review(self) -> None:
        self._controller.review_received(self._item.record.id, self.window())

    def _switch(self) -> None:
        record = self._item.record
        if not record.enabled and not record.off_reason:
            self._review()  # it was never on: the person decides where the change is explained
        else:
            self._controller.set_enabled(record.id, not record.enabled)

    def show_item(self, item: ReceivedChange) -> None:
        self._item, record = item, item.record
        self.title_label.setText(record.title)
        self.state_label.setText(state_text(item, switched_off=self._controller.switched_off))
        message = self._controller.message(record.id)
        if not message and item.elsewhere and record.off_reason != OFF_WITHDRAWN:
            message = self.tr("Запрос отправлен из другой переписки, например до входа в аккаунт. "
                              "Если разработчик отзовёт изменение, программа узнает об этом только там.")
        self.problem_label.setText(message)
        self.problem_label.setVisible(bool(message))
        self.switch_button.setText(self.tr("Выключить") if record.enabled else self.tr("Включить"))
        self.switch_button.setEnabled(not self._controller.is_busy(record.id) and (
            record.enabled or item.problem is None and record.off_reason != OFF_WITHDRAWN))
        self.review_button.setText(self.tr("Что изменилось"))
        self.request_button.setText(self.tr("Запрос № {number}").format(number=record.number))
        self.request_button.setVisible(self._controller.can_open_requests)
        for button in (self.switch_button, self.review_button, self.request_button):
            button.setAccessibleName(f"{button.text()}: {record.title}")


class ReceivedChangesGroup(QGroupBox):
    def __init__(self, parent: QWidget | None = None, *, controller: ProgramChangesController | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("receivedChanges")
        self._controller = controller or program_changes_controller()
        self._rows: dict[str, _ChangeRow] = {}
        layout = QVBoxLayout(self)
        self.problem_label = plain_label(self, "receivedChangesProblem")
        layout.addWidget(self.problem_label)
        self.reset_button = QPushButton(self)
        self.reset_button.setObjectName("receivedChangesReset")
        self.reset_button.clicked.connect(self._controller.reset)
        reset_row = QHBoxLayout()
        reset_row.addWidget(self.reset_button)
        reset_row.addStretch()
        layout.addLayout(reset_row)
        self._list = QVBoxLayout()
        layout.addLayout(self._list)
        self.hint_label = plain_label(self, "receivedChangesHint", secondary=True, selectable=True)
        layout.addWidget(self.hint_label)
        self._controller.changed.connect(self.sync)
        self.sync()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._controller.refresh()

    def sync(self) -> None:
        self.setTitle(self.tr("Полученные изменения"))
        self.hint_label.setText(self.tr(
            "Если программа перестала запускаться, запустите её без изменений: python main.py --without-changes"))
        problem = self._controller.list_problem
        self.problem_label.setText(problem)
        self.problem_label.setVisible(bool(problem))
        self.reset_button.setText(self.tr("Начать список заново"))
        self.reset_button.setVisible(self._controller.can_reset)
        items = tuple(reversed(self._controller.received))
        for gone in self._rows.keys() - {item.record.id for item in items}:
            row = self._rows.pop(gone)
            self._list.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, item in enumerate(items):
            row = self._rows.get(item.record.id)
            if row is None:
                row = self._rows[item.record.id] = _ChangeRow(self._controller, item, self)
                self._list.insertWidget(index, row)
            row.show_item(item)
        self.setVisible(self._controller.anything_received)

    def retranslate_ui(self) -> None:
        self.sync()
