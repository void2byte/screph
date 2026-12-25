"""Focus-aware routing for the selector's single Undo/Redo action pair."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QLineEdit,
    QMenuBar,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)
from shiboken6 import isValid

from .history_contracts import HistoryKey, HistoryMoveResult
from .undo_context_registry import UndoContextRegistry


def _living(widget: QWidget | None) -> QWidget | None:
    return widget if widget is not None and isValid(widget) else None


class UndoRouter(QObject):
    """Route common actions to native editors, a local panel, or the project."""

    move_completed = Signal(object)
    move_failed = Signal(object)

    def __init__(
        self,
        registry: UndoContextRegistry,
        *,
        action_parent: QWidget,
        application: QApplication | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent or action_parent)
        self._registry = registry
        self._application = application or QApplication.instance()
        if self._application is None:
            raise RuntimeError("UndoRouter requires a QApplication")
        self._focus_widget: QWidget | None = None
        self._native_editor: QWidget | None = None
        self._line_selection: tuple[int, int] | None = None
        self._native_signal_connections: list[tuple[object, object]] = []

        self.undo_action = QAction(
            QCoreApplication.translate("UndoRouter", "Отменить"),
            action_parent,
        )
        self.undo_action.setObjectName("selectorUndoAction")
        self.undo_action.setShortcuts(
            QKeySequence.keyBindings(QKeySequence.StandardKey.Undo)
        )
        self.undo_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.undo_action.triggered.connect(lambda _checked=False: self.move_previous())

        self.redo_action = QAction(
            QCoreApplication.translate("UndoRouter", "Повторить"),
            action_parent,
        )
        self.redo_action.setObjectName("selectorRedoAction")
        redo_shortcuts = list(
            QKeySequence.keyBindings(QKeySequence.StandardKey.Redo)
        )
        alternate = QKeySequence("Ctrl+Shift+Z")
        if alternate not in redo_shortcuts:
            redo_shortcuts.append(alternate)
        self.redo_action.setShortcuts(redo_shortcuts)
        self.redo_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.redo_action.triggered.connect(lambda _checked=False: self.move_next())

        action_parent.addAction(self.undo_action)
        action_parent.addAction(self.redo_action)
        registry.active_context_changed.connect(self._refresh_actions)
        registry.active_history_changed.connect(self._refresh_actions)
        self._application.focusChanged.connect(self._on_focus_changed)
        self._on_focus_changed(None, self._application.focusWidget())

    @property
    def active_adapter(self):
        return self._registry.active_adapter

    @property
    def focus_widget(self) -> QWidget | None:
        """The widget that has the keyboard focus, also while a menu is open."""
        return _living(self._focus_widget)

    @property
    def native_editor(self) -> QWidget | None:
        """The text field that has the keyboard focus, also while a menu is open."""
        return _living(self._native_editor)

    def retranslate_ui(self) -> None:
        """Refresh action text for the currently routed history owner."""

        self._refresh_actions()

    def move_previous(self, *, key: HistoryKey | None = None) -> HistoryMoveResult | None:
        adapter = self._adapter_for_explicit_key(key)
        # Explicit panel controls name their history owner and must remain
        # usable even when a child editor currently has native text history.
        # Only the shared application shortcut yields to the editor.
        if adapter is None or (key is None and self._native_owns_history()):
            return None
        result = adapter.move_previous()
        self._publish_result(result)
        return result

    def move_next(self, *, key: HistoryKey | None = None) -> HistoryMoveResult | None:
        adapter = self._adapter_for_explicit_key(key)
        if adapter is None or (key is None and self._native_owns_history()):
            return None
        result = adapter.move_next()
        self._publish_result(result)
        return result

    def move_to(
        self,
        entry_id: str,
        *,
        key: HistoryKey | None = None,
    ) -> HistoryMoveResult | None:
        adapter = self._adapter_for_explicit_key(key)
        if adapter is None or (key is None and self._native_owns_history()):
            return None
        result = adapter.move_to(entry_id)
        self._publish_result(result)
        return result

    def dispose(self) -> None:
        self._disconnect_native_signals()
        try:
            self._application.focusChanged.disconnect(self._on_focus_changed)
        except (RuntimeError, TypeError):
            pass

    def _adapter_for_explicit_key(self, key: HistoryKey | None):
        if key is None:
            return self._registry.active_adapter
        adapter = self._registry.adapter(key)
        if adapter is not None:
            self._registry.activate(key, reason="explicit-control")
        return adapter

    def _publish_result(self, result: HistoryMoveResult) -> None:
        if result.ok:
            self.move_completed.emit(result)
        else:
            self.move_failed.emit(result)
        self._refresh_actions()

    def _on_focus_changed(self, _old, current) -> None:
        if isinstance(current, QMenuBar):
            # Alt opened a menu; its commands are for the widget that had the focus.
            if self._line_selection is not None and self.native_editor is not None:
                self._native_editor.setSelection(*self._line_selection)
            return
        self._disconnect_native_signals()
        self._focus_widget = current
        self._native_editor = self._resolve_native_editor(current)
        self._connect_native_signals(self._native_editor)
        self._registry.activate_for_widget(current)
        self._refresh_actions()

    def _resolve_native_editor(self, widget) -> QWidget | None:
        if isinstance(widget, QAbstractSpinBox):
            return widget.lineEdit()
        if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return widget
        return None

    def _remember_line_selection(self) -> None:
        """Qt clears the selection of a line when Alt gives the focus to the menu bar."""
        editor = self._native_editor
        if editor.hasSelectedText():
            self._line_selection = editor.selectionStart(), editor.selectionLength()
        elif not isinstance(self._application.focusWidget(), QMenuBar):
            self._line_selection = None

    def _connect_native_signals(self, editor: QWidget | None) -> None:
        self._line_selection = None
        if editor is None:
            return
        if isinstance(editor, QLineEdit):
            editor.selectionChanged.connect(self._remember_line_selection)
            self._native_signal_connections.append(
                (editor.selectionChanged, self._remember_line_selection))
            self._remember_line_selection()
        sources = [editor]
        if isinstance(editor, (QTextEdit, QPlainTextEdit)):
            sources.append(editor.document())
        for source in sources:
            for signal_name in ("undoAvailable", "redoAvailable"):
                signal = getattr(source, signal_name, None)
                if signal is None:
                    continue
                try:
                    signal.connect(self._refresh_actions)
                except (RuntimeError, TypeError):
                    continue
                self._native_signal_connections.append(
                    (signal, self._refresh_actions)
                )
        # QLineEdit does not consistently expose/emit undoAvailable across
        # supported Qt bindings.  Content changes are the reliable moment to
        # re-query isUndoAvailable()/isRedoAvailable().  The document signal
        # also covers QTextEdit/QPlainTextEdit implementations where the
        # availability notification is deferred.
        change_sources = [(editor, "textChanged")]
        if isinstance(editor, (QTextEdit, QPlainTextEdit)):
            change_sources.append((editor.document(), "contentsChanged"))
        for source, signal_name in change_sources:
            signal = getattr(source, signal_name, None)
            if signal is None:
                continue
            try:
                signal.connect(self._refresh_actions)
            except (RuntimeError, TypeError):
                continue
            self._native_signal_connections.append((signal, self._refresh_actions))

    def _disconnect_native_signals(self) -> None:
        for signal, slot in self._native_signal_connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._native_signal_connections.clear()

    def _native_owns_history(self) -> bool:
        editor = self._native_editor
        if editor is None:
            return False
        try:
            if isinstance(editor, QLineEdit):
                return bool(editor.isUndoAvailable() or editor.isRedoAvailable())
            if isinstance(editor, (QTextEdit, QPlainTextEdit)):
                document = editor.document()
                return bool(
                    document.isUndoAvailable() or document.isRedoAvailable()
                )
        except RuntimeError:
            return False
        return False

    def _refresh_actions(self, *_args) -> None:
        if self._native_owns_history():
            self.undo_action.setText(
                QCoreApplication.translate("UndoRouter", "Отменить ввод")
            )
            self.redo_action.setText(
                QCoreApplication.translate("UndoRouter", "Повторить ввод")
            )
            self.undo_action.setToolTip(
                QCoreApplication.translate(
                    "UndoRouter",
                    "Отмена обрабатывается активным полем ввода",
                )
            )
            self.redo_action.setToolTip(
                QCoreApplication.translate(
                    "UndoRouter",
                    "Повтор обрабатывается активным полем ввода",
                )
            )
            # Disabled routed actions let the editor's own shortcut win.
            self.undo_action.setEnabled(False)
            self.redo_action.setEnabled(False)
            return

        adapter = self._registry.active_adapter
        if adapter is None:
            self.undo_action.setText(
                QCoreApplication.translate("UndoRouter", "Отменить")
            )
            self.redo_action.setText(
                QCoreApplication.translate("UndoRouter", "Повторить")
            )
            no_history = QCoreApplication.translate(
                "UndoRouter",
                "Нет активной истории",
            )
            self.undo_action.setToolTip(no_history)
            self.redo_action.setToolTip(no_history)
            self.undo_action.setEnabled(False)
            self.redo_action.setEnabled(False)
            return

        previous = adapter.previous_label()
        next_label = adapter.next_label()
        if previous:
            undo_text = QCoreApplication.translate(
                "UndoRouter",
                "Отменить: {operation}",
            ).format(operation=previous)
        else:
            undo_text = QCoreApplication.translate("UndoRouter", "Отменить")
        if next_label:
            redo_text = QCoreApplication.translate(
                "UndoRouter",
                "Повторить: {operation}",
            ).format(operation=next_label)
        else:
            redo_text = QCoreApplication.translate("UndoRouter", "Повторить")
        self.undo_action.setText(undo_text)
        self.redo_action.setText(redo_text)
        self.undo_action.setToolTip(
            self._undo_tooltip(previous, adapter.context_label)
        )
        self.redo_action.setToolTip(
            self._redo_tooltip(next_label, adapter.context_label)
        )
        self.undo_action.setEnabled(adapter.can_move_previous())
        self.redo_action.setEnabled(adapter.can_move_next())

    @staticmethod
    def _undo_tooltip(label: str, context: str) -> str:
        if label:
            return QCoreApplication.translate(
                "UndoRouter",
                "Отменить «{operation}» · {context}",
            ).format(operation=label, context=context)
        return QCoreApplication.translate(
            "UndoRouter",
            "Отменить · {context}",
        ).format(context=context)

    @staticmethod
    def _redo_tooltip(label: str, context: str) -> str:
        if label:
            return QCoreApplication.translate(
                "UndoRouter",
                "Повторить «{operation}» · {context}",
            ).format(operation=label, context=context)
        return QCoreApplication.translate(
            "UndoRouter",
            "Повторить · {context}",
        ).format(context=context)
