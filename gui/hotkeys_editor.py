"""Grouped shortcut editor; persistence and command ownership stay outside UI."""

from ui_common.compact_icons import set_compact_icon

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QHBoxLayout,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class ShortcutRow:
    action_id: str
    group: str
    label: str
    context: str
    default: str
    scope: str = "local"
    supported_sequences: tuple[str, ...] = ()


class _ShortcutRowDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + 16, max(28, hint.height()))


class HotkeysEditor(QWidget):
    """Edit a draft without modifying the active bindings while recording."""

    draft_changed = Signal()
    apply_requested = Signal()
    discard_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HotkeysEditor")
        self._rows = {}
        self._items = {}
        self._bindings = {}
        self._issues = {}
        self._scope = "all"
        layout = QVBoxLayout(self)
        self.scope_filter = QComboBox(self)
        self.scope_filter.setObjectName("HotkeysScopeFilter")
        self.scope_filter.addItem("", "all")
        self.scope_filter.addItem("", "global")
        self.scope_filter.addItem("", "local")
        layout.addWidget(self.scope_filter)
        self.global_enabled = QCheckBox(self)
        self.global_enabled.setObjectName("HotkeysGlobalEnabled")
        self.global_enabled.setChecked(True)
        layout.addWidget(self.global_enabled)
        self.global_status = QLabel(self)
        self.global_status.setObjectName("HotkeysGlobalStatus")
        self.global_status.setWordWrap(True)
        self.global_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.global_status)
        diagnostic_row = QHBoxLayout()
        self.test_global_button = QPushButton(self)
        self.test_global_button.setObjectName("HotkeysTestGlobalDelivery")
        self.cancel_global_test_button = QPushButton(self)
        self.cancel_global_test_button.setObjectName("HotkeysCancelGlobalDelivery")
        diagnostic_row.addWidget(self.test_global_button)
        diagnostic_row.addWidget(self.cancel_global_test_button)
        diagnostic_row.addStretch()
        layout.addLayout(diagnostic_row)
        self.diagnostic_status = QLabel(self)
        self.diagnostic_status.setObjectName("HotkeysGlobalDiagnosticStatus")
        self.diagnostic_status.setWordWrap(True)
        self.diagnostic_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.diagnostic_status)
        self.search = QLineEdit(self)
        self.search.setObjectName("HotkeysSearch")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("HotkeysActions")
        self.tree.setColumnCount(4)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setItemDelegate(_ShortcutRowDelegate(self.tree))
        # The action and its context share the width left after the two
        # shortcut columns and elide; with every column sized to its
        # contents the table scrolled sideways and cut "Active in"
        # in a 900 px window. The full texts are in the tooltips.
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.tree, 1)
        self.help_label = QLabel(self)
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)
        edit_row = QHBoxLayout()
        self.key_label = QLabel(self)
        self.key_edit = QKeySequenceEdit(self)
        self.key_edit.setObjectName("HotkeysSequenceEdit")
        self.key_edit.setMaximumSequenceLength(1)
        from ui_common.shortcut_recording import protect_shortcut_recorder

        protect_shortcut_recorder(self.key_edit)
        self.key_label.setBuddy(self.key_edit)
        edit_row.addWidget(self.key_label)
        edit_row.addWidget(self.key_edit, 1)
        self.preset_edit = QComboBox(self)
        self.preset_edit.setObjectName("HotkeysGlobalPreset")
        edit_row.addWidget(self.preset_edit, 1)
        self.clear_button = QPushButton(self)
        self.reset_button = QPushButton(self)
        edit_row.addWidget(self.clear_button)
        edit_row.addWidget(self.reset_button)
        layout.addLayout(edit_row)
        self.status = QLabel(self)
        self.status.setObjectName("HotkeysValidationStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.reset_all_button = QPushButton(self)
        self.discard_button = QPushButton(self)
        self.apply_button = QPushButton(self)
        self.apply_button.setObjectName("HotkeysApply")
        buttons.addWidget(self.reset_all_button)
        buttons.addStretch()
        buttons.addWidget(self.discard_button)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)
        self.search.textChanged.connect(self._filter)
        self.scope_filter.currentIndexChanged.connect(self._scope_changed)
        self.global_enabled.toggled.connect(self.draft_changed)
        self.preset_edit.currentIndexChanged.connect(self._record_preset)
        self.tree.currentItemChanged.connect(self._select)
        self.tree.itemActivated.connect(self._focus_recorder)
        self.key_edit.keySequenceChanged.connect(self._record)
        self.clear_button.clicked.connect(self.key_edit.clear)
        self.reset_button.clicked.connect(self._reset_selected)
        self.reset_all_button.clicked.connect(self._reset_all)
        self.apply_button.clicked.connect(self.apply_requested)
        self.discard_button.clicked.connect(self.discard_requested)
        self.retranslate_ui()
        self._select()

    def selected_id(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def select_global_scope(self):
        self.search.clear()
        self.scope_filter.setCurrentIndex(self.scope_filter.findData("global"))
        for key, row in self._rows.items():
            if row.scope == "global":
                self.tree.setCurrentItem(self._items[key])
                break

    def set_global_enabled(self, enabled):
        with QSignalBlocker(self.global_enabled):
            self.global_enabled.setChecked(enabled)

    def _scope_changed(self, *_):
        self._scope = self.scope_filter.currentData()
        self._filter()

    def _focus_recorder(self, *_):
        row = self._rows.get(self.selected_id())
        (self.preset_edit if row and row.scope == "global" else self.key_edit).setFocus()

    def set_rows(self, rows):
        """Also used for retranslation: keep the draft and selected action."""
        selected = self.selected_id()
        self._rows = {row.action_id: row for row in rows}
        self._items.clear()
        with QSignalBlocker(self.tree):
            self.tree.clear()
            groups = {}
            for row in self._rows.values():
                if row.group not in groups:
                    group = QTreeWidgetItem(self.tree, [row.group])
                    group.setFirstColumnSpanned(True)
                    group.setExpanded(True)
                    font = group.font(0)
                    font.setBold(True)
                    group.setFont(0, font)
                    groups[row.group] = group
                item = QTreeWidgetItem(groups[row.group])
                item.setData(0, Qt.ItemDataRole.UserRole, row.action_id)
                item.setText(0, row.label)
                item.setToolTip(0, row.label)
                item.setText(2, self._display_sequence(row.default))
                item.setText(3, row.context)
                item.setToolTip(3, row.context)
                self._items[row.action_id] = item
                self._bindings.setdefault(row.action_id, row.default)
                item.setText(1, self._display_sequence(self._bindings[row.action_id]))
            if selected in self._items:
                self.tree.setCurrentItem(self._items[selected])
        self._filter()
        self.global_enabled.setVisible(any(row.scope == "global" for row in self._rows.values()))
        self.global_status.setVisible(any(row.scope == "global" for row in self._rows.values()))
        for widget in (self.test_global_button, self.cancel_global_test_button, self.diagnostic_status):
            widget.setVisible(any(row.scope == "global" for row in self._rows.values()))
        self._select()

    def set_bindings(self, bindings):
        self._bindings = dict(bindings)
        for action_id, item in self._items.items():
            item.setText(1, self._display_sequence(self._bindings[action_id]))
        self._select()

    def bindings(self):
        return {action_id: self._bindings[action_id] for action_id in self._rows}

    def set_feedback(self, message, *, can_apply, dirty, issues=None):
        self.status.setText(message)
        self.apply_button.setEnabled(can_apply and dirty)
        self.discard_button.setEnabled(dirty)
        self._issues = issues or {}
        for action_id, item in self._items.items():
            issue = self._issues.get(action_id, "")
            item.setToolTip(1, issue)
            item.setText(
                1,
                self._display_sequence(self._bindings[action_id])
                + (" ⚠" if issue else ""),
            )

    def _display_sequence(self, value):
        return (
            (
                QKeySequence.fromString(
                    value, QKeySequence.SequenceFormat.PortableText
                ).toString(QKeySequence.SequenceFormat.NativeText)
            )
            if value
            else self.tr("Не назначено")
        )

    def _select(self, *_):
        action_id = self.selected_id()
        enabled = action_id in self._rows
        row = self._rows.get(action_id)
        global_row = bool(row and row.scope == "global")
        self.key_edit.setVisible(not global_row)
        self.preset_edit.setVisible(global_row)
        for widget in (self.key_edit, self.preset_edit, self.clear_button, self.reset_button):
            widget.setEnabled(enabled)
        with QSignalBlocker(self.preset_edit):
            self.preset_edit.clear()
            if global_row:
                self.preset_edit.addItem(self.tr("Не назначено"), "")
                for value in row.supported_sequences:
                    normalized = QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText).toString(QKeySequence.SequenceFormat.PortableText)
                    self.preset_edit.addItem(self._display_sequence(normalized), normalized)
                self.preset_edit.setCurrentIndex(self.preset_edit.findData(self._bindings[action_id]))
        with QSignalBlocker(self.key_edit):
            self.key_edit.setKeySequence(
                QKeySequence.fromString(
                    self._bindings.get(action_id, ""),
                    QKeySequence.SequenceFormat.PortableText,
                )
            )
        self._refresh_key_placeholder()
        self._refresh_help()

    def _refresh_help(self):
        row = self._rows.get(self.selected_id())
        if row and row.scope == "global":
            self.help_label.setText(self.tr(
                "Глобальные сочетания действуют во всех приложениях. Выберите сочетание "
                "из поддерживаемого списка или очистите назначение. ОС не гарантирует "
                "исключительное владение сочетанием. После применения дождитесь подключения."
            ))
        else:
            self.help_label.setText(self.tr(
                "Выберите действие и нажмите новое сочетание в поле ниже. "
                "Изменения вступят в силу после применения."
            ))

    def _refresh_key_placeholder(self):
        self.key_edit.findChild(QLineEdit).setPlaceholderText(
            self.tr("Нажмите сочетание")
        )

    def _record(self, sequence):
        action_id = self.selected_id()
        if action_id not in self._rows:
            return
        self._bindings[action_id] = sequence.toString(
            QKeySequence.SequenceFormat.PortableText
        )
        self._items[action_id].setText(
            1, self._display_sequence(self._bindings[action_id])
        )
        if self._rows[action_id].scope == "global":
            with QSignalBlocker(self.preset_edit):
                self.preset_edit.setCurrentIndex(self.preset_edit.findData(self._bindings[action_id]))
        self._refresh_key_placeholder()
        self.draft_changed.emit()

    def _record_preset(self, index):
        action_id = self.selected_id()
        if index < 0 or action_id not in self._rows:
            return
        value = self.preset_edit.itemData(index)
        self.key_edit.setKeySequence(QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText))

    def _reset_selected(self):
        action_id = self.selected_id()
        if action_id in self._rows:
            self.key_edit.setKeySequence(
                QKeySequence.fromString(
                    self._rows[action_id].default,
                    QKeySequence.SequenceFormat.PortableText,
                )
            )

    def _reset_all(self):
        self.set_bindings({row.action_id: row.default for row in self._rows.values()})
        self.set_global_enabled(True)
        self.draft_changed.emit()

    def _filter(self, *_):
        query = self.search.text().casefold().strip()
        for action_id, item in self._items.items():
            row = self._rows[action_id]
            haystack = " ".join(
                (
                    action_id,
                    row.group,
                    row.label,
                    row.context,
                    self._bindings[action_id],
                )
            ).casefold()
            item.setHidden(bool(query and query not in haystack) or (self._scope != "all" and row.scope != self._scope))
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            group.setHidden(
                all(group.child(j).isHidden() for j in range(group.childCount()))
            )

    def retranslate_ui(self):
        self.scope_filter.setItemText(0, self.tr("Все сочетания"))
        self.scope_filter.setItemText(1, self.tr("Глобальные"))
        self.scope_filter.setItemText(2, self.tr("Внутри Screph"))
        self.scope_filter.setAccessibleName(self.tr("Область действия сочетаний"))
        self.global_enabled.setText(self.tr("Включить глобальные сочетания"))
        self.test_global_button.setText(self.tr("Проверить нажатие"))
        self.cancel_global_test_button.setText(self.tr("Отменить проверку"))
        self.preset_edit.setAccessibleName(self.tr("Глобальное сочетание"))
        self.search.setPlaceholderText(self.tr("Найти действие или сочетание…"))
        self.search.setAccessibleName(self.tr("Поиск горячих клавиш"))
        self.tree.setHeaderLabels(
            [
                self.tr("Действие"),
                self.tr("Сочетание"),
                self.tr("По умолчанию"),
                self.tr("Где действует"),
            ]
        )
        self._refresh_help()
        self.key_label.setText(self.tr("Новое сочетание:"))
        self.key_edit.setAccessibleName(self.tr("Новое сочетание"))
        self.key_edit.findChild(QLineEdit).setPlaceholderText(
            self.tr("Нажмите сочетание")
        )
        set_compact_icon(self.clear_button, self.tr("Очистить"), glyph='clear')
        self.reset_button.setText(self.tr("Сбросить действие"))
        self.reset_all_button.setText(self.tr("Вернуть все по умолчанию"))
        self.discard_button.setText(self.tr("Отменить изменения"))
        self.apply_button.setText(self.tr("Применить"))
