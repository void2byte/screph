"""The «Вид» section of the Extensions window: every view adjustment and the way back."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import view_texts as texts
from .view_adjustments import OFF, AdjustmentRow, ViewAdjustments, view_adjustments
from .window_kinds import window_kind

logger = logging.getLogger(__name__)


def plain_label(text: str = "", parent: QWidget | None = None) -> QLabel:
    """Captions of controls and texts of received changes are never read as markup."""
    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


class RowList(QScrollArea):
    """Rows of wrapped text, each with its own button, in a scrolled column."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.set_rows([])

    def set_rows(self, rows: list[QWidget]) -> None:
        place, old, focused = self.verticalScrollBar().value(), self.takeWidget(), -1
        if old is not None:
            focused = next((index for index, control in enumerate(old.findChildren(QAbstractButton))
                            if control.hasFocus()), -1)
            old.hide()
            old.deleteLater()  # its button may have asked for the new rows
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        for row in rows:
            column.addWidget(row)
        column.addStretch(1)
        self.setWidget(body)
        body.setAutoFillBackground(False)  # the page behind has its own colour
        self.verticalScrollBar().setValue(place)
        controls = body.findChildren(QAbstractButton)
        if focused >= 0 and controls:
            controls[min(focused, len(controls) - 1)].setFocus(Qt.FocusReason.OtherFocusReason)


def text_row(title: str, details: str, control: QWidget) -> QFrame:
    row = QFrame()
    row.setFrameShape(QFrame.Shape.StyledPanel)
    layout = QHBoxLayout(row)
    column = QVBoxLayout()
    column.setSpacing(2)
    name = plain_label(title, row)
    font = name.font()
    font.setBold(True)
    name.setFont(font)
    column.addWidget(name)
    column.addWidget(plain_label(details, row))
    layout.addLayout(column, 1)
    control.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    layout.addWidget(control)
    return row


class ViewPage(QWidget):
    def __init__(self, settings_manager=None, parent=None, *, engine: ViewAdjustments | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("viewAdjustmentsPage")
        self.engine = engine or view_adjustments(settings_manager)
        layout = QVBoxLayout(self)
        self.note = plain_label(parent=self)
        layout.addWidget(self.note)
        self.empty = plain_label(parent=self)
        self.empty.setObjectName("viewAdjustmentsEmpty")
        layout.addWidget(self.empty)
        self.list = RowList(self)
        self.list.setObjectName("viewAdjustmentsList")
        layout.addWidget(self.list, 1)
        self.status = plain_label(parent=self)
        self.status.setObjectName("viewAdjustmentsStatus")
        self.status.hide()
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.choose_button = QPushButton(self)
        self.choose_button.setObjectName("viewAdjustmentsChoose")
        self.choose_menu = QMenu(self.choose_button)
        self.choose_menu.aboutToShow.connect(self._fill_windows)
        self.choose_button.setMenu(self.choose_menu)
        buttons.addWidget(self.choose_button)
        buttons.addStretch(1)
        self.all_button = QPushButton(self)
        self.all_button.setObjectName("viewAdjustmentsGiveBackAll")
        self.all_button.clicked.connect(lambda: self._run(self.engine.give_back_all))
        buttons.addWidget(self.all_button)
        layout.addLayout(buttons)
        self.engine.changed.connect(self.refresh)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.note.setText(self.tr("Здесь собраны изменения вида: ваши и полученные от разработчика. "
                                  "Каждое можно вернуть, перезапуск не нужен."))
        self.empty.setText(self.tr("Все элементы показаны так, как задумано в программе."))
        self.choose_button.setText(self.tr("Настроить вид…"))
        self.all_button.setText(self.tr("Вернуть всё"))
        self.refresh()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def refresh(self) -> None:
        rows = self.engine.rows()
        self.list.set_rows([self._row(row) for row in rows])
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.all_button.setEnabled(any(row.can_give_back for row in rows))

    def _row(self, row: AdjustmentRow) -> QFrame:
        name = row.original or row.record["path"].rpartition("/")[2]
        details = " · ".join(filter(None, (
            texts.operation_text(row.record), texts.window_title(row.record["window"]),
            texts.source_text(row), texts.state_text(row))))
        button = QPushButton()
        button.setObjectName("viewAdjustmentsGiveBack")
        if row.state == OFF:
            button.setText(self.tr("Применить снова"))
            button.clicked.connect(lambda: self._run(lambda: self.engine.resume(row)))
        else:
            button.setText(self.tr("Вернуть"))
            button.setEnabled(row.can_give_back)
            button.clicked.connect(lambda: self._run(lambda: self.engine.give_back(row)))
        button.setAccessibleName(f"{button.text()}: {name}")
        return text_row(name, details, button)

    def _run(self, operation) -> None:
        try:
            operation()
        except (OSError, ValueError, RuntimeError):
            logger.warning("View adjustments are not saved", exc_info=True)
            self.status.setText(self.tr("Не удалось сохранить. Попробуйте ещё раз."))
            self.status.show()
        else:
            self.status.hide()

    def _fill_windows(self) -> None:
        self.choose_menu.clear()
        for window in self.engine.open_windows():
            action = self.choose_menu.addAction(texts.window_title(window_kind(window)))
            action.setToolTip(window.windowTitle())
            action.triggered.connect(lambda _checked=False, window=window: self._choose(window))
        if self.choose_menu.isEmpty():
            self.choose_menu.addAction(self.tr("Сначала откройте окно, вид которого хотите изменить")).setEnabled(False)

    def _choose(self, window) -> None:
        from .view_chooser import choose_control

        window.raise_()
        window.activateWindow()
        if not choose_control(window, self.engine):
            self.status.setText(self.tr("Завершите текущее действие в этом окне и повторите."))
            self.status.show()
