"""Views and edits of inline character cues in an existing speech document."""
from __future__ import annotations

import re

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView,
    QLabel, QMenu, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QWidgetAction,
)

from .action_catalog import ACTION_CATALOG, ACTION_BY_NAME, TARGET_ACTIONS
from .action_picker import AnimatedActionPicker
from .speech_score import combine_scores, format_cue, parse_score


def _qt_position(text, position):
    """Parser offsets are Python characters; Qt positions count UTF-16 units."""
    return len(text[:position].encode("utf-16-le")) // 2


def _python_position(text, position):
    return len(text.encode("utf-16-le")[:position * 2].decode("utf-16-le", errors="ignore"))


def _set_row_enabled(combo, row, enabled):
    """Switch one row of a combo box through its model, never through its native item.

    PySide keeps a wrapper taken with ``model().item()`` registered after Qt has
    deleted the item with its combo box. The next Qt object at that address then
    reaches Python as a QStandardItem: the inventory's application-wide event
    filter ended the process in ``event.type()``. The model changes the same
    flags by index and creates no wrapper.
    """
    model = combo.model()
    index = model.index(row, combo.modelColumn(), combo.rootModelIndex())
    flags = model.flags(index)
    if bool(flags & Qt.ItemFlag.ItemIsEnabled) == bool(enabled):
        return
    flags = flags | Qt.ItemFlag.ItemIsEnabled if enabled else flags & ~Qt.ItemFlag.ItemIsEnabled
    # QStandardItem stores its flags as the data of this role.
    model.setData(index, flags.value, Qt.ItemDataRole.UserRole - 1)


class _ScoreHighlighter(QSyntaxHighlighter):
    def __init__(self, edit):
        super().__init__(edit.document())
        self.edit = edit
        self.error_span = None

    def highlightBlock(self, text):
        style = QTextCharFormat()
        style.setForeground(self.edit.palette().link())
        style.setFontWeight(600)
        for match in re.finditer(r"\[\[skrep(?:[^\]]|\](?!\]))*(?:\]\]|$)", text, re.IGNORECASE):
            style_start = _qt_position(text, match.start())
            self.setFormat(style_start, _qt_position(text, match.end()) - style_start, style)
        if self.error_span is not None:
            start, end = self.error_span
            offset = self.currentBlock().position()
            local_start = max(0, start - offset)
            local_end = min(_qt_position(text, len(text)), end - offset)
            if local_start < local_end:
                error_style = QTextCharFormat(style)
                error_style.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                error_style.setUnderlineColor(self.edit.palette().link().color())
                self.setFormat(local_start, local_end - local_start, error_style)


class SpeechScoreEditor(QWidget):
    """No independent text buffer: every mutation edits the bound QTextDocument."""

    edit_text_requested = Signal(object)

    def __init__(self, speech_edit, result_edit=None, parent=None, *, compact=False):
        super().__init__(parent)
        self.setObjectName("skrepSpeechScoreEditor")
        self._sources = [speech_edit] + ([result_edit] if result_edit is not None else [])
        self._parsed = None
        self._refreshing = False
        self._highlighters = [_ScoreHighlighter(edit) for edit in self._sources]
        layout = QVBoxLayout(self)
        # The owning tab already supplies the outer frame spacing.
        layout.setContentsMargins(0, 0, 0, 0)
        source_row = QHBoxLayout()
        self.source_choice = QComboBox(self)
        self.source_choice.setObjectName("skrepScoreSpeechSource")
        source_row.addWidget(self.source_choice, 1)
        self.edit_text = QPushButton(self)
        self.edit_text.setObjectName("skrepScoreEditRawText")
        self.edit_text.clicked.connect(self._request_text)
        source_row.addWidget(self.edit_text)
        layout.addLayout(source_row)
        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.table = QTableWidget(0, 3, self)
        self.table.setObjectName("skrepScoreCues")
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.form = QFormLayout()
        self.at_seconds = QDoubleSpinBox(self)
        self.at_seconds.setObjectName("skrepScoreCueTime")
        self.at_seconds.setRange(0, 300)
        self.at_seconds.setDecimals(3)
        self.at_seconds.setSingleStep(.25)
        self.action = AnimatedActionPicker(self)
        self.action.setObjectName("skrepScoreCueAction")
        self.seconds = QDoubleSpinBox(self)
        self.seconds.setObjectName("skrepScoreCueDuration")
        self.seconds.setRange(.25, 15)
        self.seconds.setDecimals(2)
        self.seconds.setSingleStep(.25)
        for widget in (self.at_seconds, self.action, self.seconds):
            self.form.addRow(QLabel(self), widget)
        layout.addLayout(self.form)
        row = QHBoxLayout()
        self.insert = QPushButton(self)
        self.insert.setObjectName("skrepScoreInsertCue")
        self.update = QPushButton(self)
        self.update.setObjectName("skrepScoreUpdateCue")
        self.delete = QPushButton(self)
        self.delete.setObjectName("skrepScoreDeleteCue")
        for button in (self.insert, self.update, self.delete):
            row.addWidget(button)
        layout.addLayout(row)
        self.diagnostic = QLabel(self)
        self.diagnostic.setObjectName("skrepScoreDiagnostics")
        self.diagnostic.setWordWrap(True)
        self.diagnostic.setTextFormat(Qt.TextFormat.PlainText)
        self.diagnostic.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.diagnostic)
        self.clean_label = QLabel(self)
        self.clean_text = QPlainTextEdit(self)
        self.clean_text.setObjectName("skrepScoreCleanSpeech")
        self.clean_text.setReadOnly(True)
        self.clean_preview = None
        self._clean_menu = None
        if compact:
            self.clean_label.hide()
            self.clean_preview = QPushButton(self)
            self.clean_preview.setObjectName("skrepScoreShowCleanSpeech")
            self._clean_menu = QMenu(self)
            self._clean_menu.setObjectName("skrepScoreCleanSpeechPopup")
            preview = QWidgetAction(self._clean_menu)
            preview.setDefaultWidget(self.clean_text)
            self._clean_menu.addAction(preview)
            self.clean_preview.clicked.connect(self._show_clean_preview)
            layout.addWidget(self.clean_preview)
        else:
            layout.addWidget(self.clean_label)
            layout.addWidget(self.clean_text, 1)
        self.insert.clicked.connect(lambda: self._replace("insert"))
        self.update.clicked.connect(lambda: self._replace("update"))
        self.delete.clicked.connect(lambda: self._replace("delete"))
        self.source_choice.currentIndexChanged.connect(self.refresh)
        self.table.currentCellChanged.connect(self._select)
        for edit in self._sources:
            edit.textChanged.connect(self.refresh)
        self.undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self.undo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.undo_shortcut.activated.connect(lambda: self.speech_edit.undo())
        self.redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, self)
        self.redo_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.redo_shortcut.activated.connect(lambda: self.speech_edit.redo())
        self.retranslate_ui()

    @property
    def speech_edit(self):
        return self._sources[max(0, self.source_choice.currentIndex())]

    def _show_clean_preview(self):
        """The same readonly preview lives in the popup, never a second buffer."""
        if self._clean_menu.isVisible():
            self._clean_menu.hide()
            return
        metrics = self.clean_text.fontMetrics()
        frame = 2 * self.clean_text.frameWidth() + 2 * int(self.clean_text.document().documentMargin())
        available = self.screen().availableGeometry()
        width = min(metrics.horizontalAdvance("M") * 54 + frame, available.width() - 32)
        height = min(metrics.lineSpacing() * 6 + frame, available.height() - 32)
        self.clean_text.setFixedSize(width, height)
        self._clean_menu.popup(self.clean_preview.mapToGlobal(QPoint(0, self.clean_preview.height())))
        self.clean_text.setFocus(Qt.FocusReason.PopupFocusReason)

    def hideEvent(self, event):
        if self._clean_menu is not None:
            self._clean_menu.hide()
        super().hideEvent(event)

    def valid_scores(self):
        """Immediate UI guard; full scene/plan validation belongs to the caller."""
        try:
            combine_scores(*(edit.toPlainText() for edit in self._sources))
            return True
        except ValueError:
            return False

    def refresh(self, *_):
        if self._refreshing:
            return
        self._refreshing = True
        selected = self.table.currentRow()
        cue_count = 0
        source_errors = []
        try:
            for source_index, (edit, highlighter) in enumerate(zip(self._sources, self._highlighters)):
                try:
                    cue_count += len(parse_score(edit.toPlainText()).cues)
                    highlighter.error_span = None
                except ValueError as error:
                    source_errors.append((source_index, str(error)))
                    raw = edit.toPlainText()
                    highlighter.error_span = (_qt_position(raw, getattr(error, "start", 0)),
                                              _qt_position(raw, getattr(error, "end", len(raw))))
                highlighter.rehighlight()
            if not source_errors:
                try:
                    combine_scores(*(edit.toPlainText() for edit in self._sources))
                except ValueError as error:
                    source_index = getattr(error, "text_index", 0)
                    source_errors.append((source_index, str(error)))
                    raw = self._sources[source_index].toPlainText()
                    highlighter = self._highlighters[source_index]
                    highlighter.error_span = (_qt_position(raw, error.start), _qt_position(raw, error.end))
                    highlighter.rehighlight()
            if len(self._sources) > 1:
                _set_row_enabled(self.source_choice, 1, not self._sources[1].isHidden())
                if self._sources[1].isHidden() and self.source_choice.currentIndex() == 1:
                    self.source_choice.setCurrentIndex(0)
            try:
                self._parsed = parse_score(self.speech_edit.toPlainText())
                self.diagnostic.setText(self.tr("Метки в репликах сцены: {count} из 8. В озвучку попадает только текст ниже.").format(count=cue_count))
                if source_errors:
                    source_index, error = source_errors[0]
                    self.diagnostic.setText(self.tr("Проверьте реплику «{source}»: {error}").format(source=self.source_choice.itemText(source_index), error=error))
                elif cue_count > 8:
                    self.diagnostic.setText(self.tr("В репликах сцены больше 8 меток. Удалите лишние действия перед запуском."))
                self.clean_text.setPlainText(self._parsed.speech_text)
            except ValueError as error:
                self._parsed = None
                self.diagnostic.setText(self.tr("Исправьте метку в тексте реплики: {error}").format(error=str(error)))
                self.clean_text.clear()
            cues = self._parsed.cues if self._parsed is not None else ()
            self.table.setRowCount(len(cues))
            for index, cue in enumerate(cues):
                label = self._action_label(cue.action)
                for column, value in enumerate((f"{cue.at_seconds:.3f}", label, f"{cue.seconds:g}")):
                    self.table.setItem(index, column, QTableWidgetItem(value))
            if cues:
                self.table.setCurrentCell(min(max(selected, 0), len(cues) - 1), 0)
            editable = not self.speech_edit.isReadOnly() and self.speech_edit.isEnabled()
            self.insert.setEnabled(editable and self._parsed is not None and cue_count < 8)
            for widget in (self.at_seconds, self.action, self.seconds):
                widget.setEnabled(editable)
        finally:
            self._refreshing = False
        self._select(self.table.currentRow(), highlight=False)

    @staticmethod
    def _action_label(name):
        return QCoreApplication.translate("CharacterActionCatalog", ACTION_BY_NAME[name].label)

    def _request_text(self):
        edit = self.speech_edit
        span = self._highlighters[self._sources.index(edit)].error_span
        if span is not None:
            cursor = edit.textCursor()
            cursor.setPosition(span[0])
            cursor.setPosition(span[1], QTextCursor.MoveMode.KeepAnchor)
            edit.setTextCursor(cursor)
        self.edit_text_requested.emit(edit)

    def _select(self, row, *_, highlight=True):
        if self._refreshing:
            return
        valid = self._parsed is not None and 0 <= row < len(self._parsed.cues)
        editable = valid and not self.speech_edit.isReadOnly() and self.speech_edit.isEnabled()
        self.update.setEnabled(editable)
        self.delete.setEnabled(editable)
        if not valid:
            return
        cue = self._parsed.cues[row]
        self.at_seconds.setValue(cue.at_seconds)
        self.action.setCurrentIndex(self.action.findData(cue.action))
        self.seconds.setValue(cue.seconds)
        if highlight:
            text = self.speech_edit.toPlainText()
            cursor = self.speech_edit.textCursor()
            cursor.setPosition(_qt_position(text, cue.start))
            cursor.setPosition(_qt_position(text, cue.end), QTextCursor.MoveMode.KeepAnchor)
            self.speech_edit.setTextCursor(cursor)

    def _replace(self, operation):
        if self.speech_edit.isReadOnly() or self._parsed is None:
            return
        text = self.speech_edit.toPlainText()
        cursor = self.speech_edit.textCursor()
        if operation == "insert":
            start = end = _python_position(text, cursor.position())
            # Inserting from a selected table row places a new marker after it.
        else:
            row = self.table.currentRow()
            if not 0 <= row < len(self._parsed.cues):
                return
            cue = self._parsed.cues[row]
            start, end = cue.start, cue.end
        try:
            replacement = "" if operation == "delete" else format_cue(
                self.at_seconds.value(), self.action.currentData(), self.seconds.value())
            combine_scores(*(text[:start] + replacement + text[end:] if edit is self.speech_edit
                             else edit.toPlainText() for edit in self._sources))
        except ValueError as error:
            self.diagnostic.setText(self.tr("Метка не изменена: {error}").format(error=str(error)))
            return
        cursor.setPosition(_qt_position(text, start))
        cursor.setPosition(_qt_position(text, end), QTextCursor.MoveMode.KeepAnchor)
        cursor.beginEditBlock()
        cursor.insertText(replacement)
        cursor.endEditBlock()
        self.speech_edit.setTextCursor(cursor)
        self.refresh()
        if replacement and self._parsed is not None:
            row = next((index for index, cue in enumerate(self._parsed.cues) if cue.start == start), -1)
            if row >= 0:
                self.table.setCurrentCell(row, 0)

    def retranslate_ui(self):
        active = max(0, self.source_choice.currentIndex())
        self.source_choice.blockSignals(True)
        self.source_choice.clear()
        self.source_choice.addItem(self.tr("Основная реплика"))
        if len(self._sources) > 1:
            self.source_choice.addItem(self.tr("Реплика результата"))
        self.source_choice.setCurrentIndex(active)
        self.source_choice.blockSignals(False)
        choice = self.action.currentData()
        self.action.clear()
        for action in ACTION_CATALOG:
            if action.name not in TARGET_ACTIONS:
                self.action.addItem(self._action_label(action.name), action.name)
        if choice is not None:
            self.action.setCurrentIndex(self.action.findData(choice))
        self.seconds.setValue(ACTION_BY_NAME[self.action.currentData()].seconds)
        self.notice.setText(self.tr("Метки выполняются параллельно реплике, от начала шага. До 8 действий; пересечения запрещены."))
        self.notice.setToolTip(self.tr("Пользовательская пауза не входит во время шага; длительность движения входит. Метки редактируются в исходном тексте, например [[skrep 00:01.200 nod 1.5s]]. Ctrl+Z отменяет правку в выбранной реплике."))
        self.table.setHorizontalHeaderLabels((self.tr("Начало, с"), self.tr("Действие"), self.tr("Длительность, с")))
        for widget, label in ((self.at_seconds, self.tr("От начала шага")), (self.action, self.tr("Действие Скрепа")), (self.seconds, self.tr("Длительность"))):
            self.form.labelForField(widget).setText(label)
            widget.setAccessibleName(label)
        for button, label in ((self.insert, self.tr("Вставить метку")), (self.update, self.tr("Изменить метку")), (self.delete, self.tr("Удалить метку"))):
            button.setText(label)
            button.setAccessibleName(label)
        self.source_choice.setAccessibleName(self.tr("Редактируемая реплика"))
        self.edit_text.setText(self.tr("Править текст реплики"))
        self.edit_text.setAccessibleName(self.edit_text.text())
        self.table.setAccessibleName(self.tr("Метки действий Скрепа"))
        self.clean_label.setText(self.tr("Текст озвучки без меток"))
        self.clean_text.setAccessibleName(self.clean_label.text())
        if self.clean_preview is not None:
            self.clean_preview.setText(self.clean_label.text())
            self.clean_preview.setAccessibleName(self.clean_label.text())
        self.refresh()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.PaletteChange:
            for highlighter in self._highlighters:
                highlighter.rehighlight()
