"""To whom the message goes: one of the agents, or support."""

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QSizePolicy


class RecipientBox(QComboBox):
    """``currentData`` is the row of an agent, ``support``, or None while there is no agent to write to."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("feedbackRecipient")
        self.setProperty("screph_full_width", True)  # the theme keeps other lists narrow
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.by_person = False
        self._fill([], 0)
        for chosen in (self.activated, self.currentIndexChanged):
            chosen.connect(self._chosen_by_person)

    @property
    def row(self):
        index = self.currentIndex()
        return self._rows[index] if 0 <= index < len(self._rows) else None

    def is_on(self, recipient):
        """Whether the message goes where that one went."""
        return self.row is not None and _same(self.row, (recipient,)) is not None

    def choose_default(self):
        """The agent the person wrote to last."""
        with QSignalBlocker(self):
            self.setCurrentIndex(0)
        self.setToolTip(self.currentText())
        self.by_person = False

    def set_rows(self, rows):
        """The chosen agent stays chosen even when it is gone: a message never turns to another one by itself."""
        if self.view().isVisible():
            return  # the rows must not move under the pointer; they are read again in a few seconds
        rows, chosen, place = list(rows), self.row, 0
        if chosen is not None:
            now = _same(chosen, rows)
            if now is None and (rows or not chosen.own):
                now = replace(chosen, asleep=not chosen.own, hint=(
                    self.tr("сейчас недоступен, выберите другого получателя") if chosen.own else
                    self.tr("не на связи, сообщение подождёт")))
                rows.append(now)
            place = rows.index(now) if now is not None else 0
        elif self.currentData() == "support":
            place = max(len(rows), 1)
        if rows != self._rows:
            self._fill(rows, place)

    def follow(self, recipient):
        """The message has gone there, perhaps as the first one of a dialogue: the next one continues it."""
        self._fill([recipient if row is self.row else row for row in self._rows], self.currentIndex())
        self.by_person = False

    def _fill(self, rows, place):
        with QSignalBlocker(self):
            self.clear()
            for row in rows:
                self.addItem(f"{row.agent} · {row.title}", row)
            if not rows:
                self.addItem(self.tr("Агентов нет"))
            self.addItem(self.tr("Поддержка"), "support")
            self._rows = rows
            self.setCurrentIndex(place)
        self.setToolTip(self.currentText())

    def _chosen_by_person(self):
        self.by_person = True
        self.setToolTip(self.currentText())

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Кому"))
        self._fill(self._rows, self.currentIndex())


def _same(chosen, rows):
    """A dialogue keeps its number; a connection keeps its session when the first message makes it a dialogue."""
    name = "conversation_id" if chosen.conversation_id or chosen.own else "session"
    return next((row for row in rows if row.own == chosen.own and getattr(row, name) == getattr(chosen, name)), None)
