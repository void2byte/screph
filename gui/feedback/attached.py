"""What goes with the message: every attached object under its number, by the name its owner gives now."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from ui_common.context_picker.objects import DELETED


class AttachedList(QWidget):
    menu_requested = Signal(str, object)  # the object's link and the global position

    def __init__(self, workspace, parent, *, visible_rows=4):
        super().__init__(parent)
        self.workspace = workspace
        self._visible_rows = visible_rows
        self._shown = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.title = QLabel(self)
        head.addWidget(self.title, 1)
        self.gone_button = QPushButton(self)
        self.gone_button.setObjectName("feedbackRemoveGone")
        self.gone_button.clicked.connect(workspace.remove_gone)
        head.addWidget(self.gone_button)
        self.remove_button = QPushButton(self)
        self.remove_button.setObjectName("feedbackRemoveAttached")
        self.remove_button.clicked.connect(self._remove)
        head.addWidget(self.remove_button)
        layout.addLayout(head)
        self.list = QListWidget(self)
        self.list.setObjectName("feedbackAttachedObjects")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.list)
        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.list)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self._remove)
        workspace.changed.connect(self._draft_changed)
        self.retranslate_ui()

    def _draft_changed(self):
        # A letter typed in the message does not ask the owners again.
        if self._shown is None or self._shown[0] is not self.workspace.draft.objects:
            self.refresh()

    def refresh(self):
        """Asks the owners for the names: they may have changed since the last look."""
        draft = self.workspace.draft
        answers = iter(self.workspace.owners.read([item.target for item in draft.observations]))
        rows, any_gone = [], False
        for item in draft.objects:
            states = [next(answers) for _member in item.observations]
            gone = sum(state == DELETED for state, _facts in states)
            facts = states[0][1]
            name = item.label if item.is_set or facts is None else f"{item.number}: {facts.label}"
            if gone:
                any_gone = True
                name += self.tr(" — нет в проекте: {missing} из {count}").format(missing=gone, count=len(states)) \
                    if item.is_set else self.tr(" — уже нет в проекте")
            rows.append((item.id, " ".join(name.split())))
        if self._shown is None or self._shown[1] != rows:
            self._fill(rows)
        self._shown = draft.objects, rows
        self.gone_button.setVisible(any_gone)

    def _fill(self, rows):
        selected = set(self.selected())
        self.list.clear()
        for identity, name in rows:
            row = QListWidgetItem(name, self.list)
            row.setData(Qt.ItemDataRole.UserRole, identity)
            row.setToolTip(name)
            row.setSelected(identity in selected)
        self.title.setText(self.tr("Объекты: {count}").format(count=len(rows)))
        if rows:
            self.list.setFixedHeight(self.list.sizeHintForRow(0) * min(len(rows), self._visible_rows)
                                     + 2 * self.list.frameWidth())
        self.setVisible(bool(rows))

    def selected(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.list.selectedItems()]

    def _selection_changed(self):
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def _remove(self):
        for identity in self.selected():
            self.workspace.draft.remove(identity)

    def _menu(self, position):
        item = self.list.itemAt(position)
        if item is not None:
            self.menu_requested.emit(item.data(Qt.ItemDataRole.UserRole), self.list.viewport().mapToGlobal(position))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def retranslate_ui(self):
        self.list.setAccessibleName(self.tr("Вложенные объекты"))
        self.gone_button.setText(self.tr("Убрать удалённые"))
        self.gone_button.setToolTip(self.tr("Убрать из сообщения то, чего уже нет в проекте. "
                                            "Остальные рамки набора останутся под его номером."))
        self.remove_button.setText(self.tr("Убрать"))
        self.remove_button.setToolTip(self.tr("Убрать выбранные объекты из сообщения (Delete)"))
        self._shown = None
        self.refresh()
        self._selection_changed()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "list"):
            self.retranslate_ui()
