"""Interactive terminal groups owned by the Screph Code window."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QEvent, QObject, Qt, Signal, Slot
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QInputDialog, QLabel, QMenu, QSplitter,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from .session import TerminalEvent, TerminalSession, readiness_error, shell_profiles
from .view import TerminalView
from ui_common.application_shutdown import application_shutdown_barrier



class _EventRelay(QObject):
    received = Signal(object)

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._open = True

    def post(self, event: TerminalEvent) -> None:
        with self._lock:
            if not self._open:
                return
            try:
                self.received.emit(event)
            except RuntimeError:
                # Shutdown can delete the QObject before a worker finishes.
                self._open = False

    def close(self) -> None:
        with self._lock:
            self._open = False


@dataclass
class _Entry:
    session: TerminalSession
    view: TerminalView
    group: QSplitter
    title: str
    started: bool = False
    render_failed: bool = False
    state: str = "starting"
    exit_code: int | None = None
    user_named: bool = False
    failure_text: str = ""


class TerminalPanel(QWidget):
    """Explicitly launched shell tabs; each tab may contain split terminals."""

    def __init__(self, cwd: Path, parent: QWidget | None = None, *,
                 session_factory=TerminalSession, view_factory=TerminalView):
        super().__init__(parent)
        self.setObjectName("codegenTerminalPanel")
        self._cwd = Path(cwd)
        self._session_factory = session_factory
        self._view_factory = view_factory
        self._entries: dict[str, _Entry] = {}
        self._active_id: str | None = None
        self._closed = False
        self._readiness_failure = ""
        self._relay = _EventRelay(self)
        self._relay.received.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self._shutdown_barrier = application_shutdown_barrier()
        self._shutdown_barrier.watch_tasks(self, self.describe_active_shutdown_tasks)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)
        bar = QHBoxLayout()
        self.profile_combo = QComboBox(self)
        self.profile_combo.setObjectName("codegenTerminalProfile")
        self._profiles = shell_profiles()
        for profile in self._profiles:
            self.profile_combo.addItem(profile.title, profile.id)
        bar.addWidget(self.profile_combo, 1)

        self.new_button = self._button(bar, "codegenTerminalNew", self.new_terminal)
        self.split_button = self._button(bar, "codegenTerminalSplit", self.split_terminal)
        self.close_button = self._button(bar, "codegenTerminalClose", self.close_active)
        self.options_button = QToolButton(self)
        self.options_button.setObjectName("codegenTerminalOptions")
        self.options_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.options_menu = QMenu(self.options_button)
        self.rename_action = self.options_menu.addAction("")
        self.rename_action.setObjectName("codegenTerminalRename")
        self.rename_action.triggered.connect(self.rename_active)
        self.clear_action = self.options_menu.addAction("")
        self.clear_action.setObjectName("codegenTerminalClear")
        self.clear_action.triggered.connect(self._on_clear)
        self.copy_action = self.options_menu.addAction("")
        self.copy_action.setObjectName("codegenTerminalCopy")
        self.copy_action.triggered.connect(self._on_copy)
        self.paste_action = self.options_menu.addAction("")
        self.paste_action.setObjectName("codegenTerminalPaste")
        self.paste_action.triggered.connect(self._on_paste)
        self.options_button.setMenu(self.options_menu)
        bar.addWidget(self.options_button)
        layout.addLayout(bar)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("codegenTerminalGroups")
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_group_at)
        self.tabs.currentChanged.connect(self._select_group)
        layout.addWidget(self.tabs, 1)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("codegenTerminalStatus")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.retranslate_ui()
        self._update_controls()

    def _button(self, row: QHBoxLayout, name: str, callback) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName(name)
        button.clicked.connect(callback)
        row.addWidget(button)
        return button

    def set_workspace_root(self, cwd: Path) -> None:
        """Only future terminals use a newly selected workspace."""
        self._cwd = Path(cwd)

    def _selected_profile(self):
        profile_id = self.profile_combo.currentData()
        return next((p for p in self._profiles if p.id == profile_id), None)

    def new_terminal(self):
        return self._create(split=False)

    def split_terminal(self):
        return self._create(split=True)

    def _create(self, *, split: bool):
        if self._closed:
            return None
        error = readiness_error()
        if error:
            self._readiness_failure = error
            self._show_readiness_failure()
            return None
        self._readiness_failure = ""
        profile = self._selected_profile()
        if profile is None:
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Нет доступной оболочки."))
            return None
        current = self._active_entry()
        if split and current is not None:
            group = current.group
            cwd = current.session.cwd
            profile = current.session.profile
        else:
            group = QSplitter(Qt.Orientation.Horizontal, self.tabs)
            group.setObjectName("codegenTerminalGroup")
            group.setChildrenCollapsible(False)
            cwd = self._cwd
        if split and len([e for e in self._entries.values() if e.group is group]) >= 4:
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "В группе может быть не более четырёх терминалов."))
            return None
        try:
            session = self._session_factory(cwd, profile, on_event=self._relay.post)
        except Exception as exc:
            if self.tabs.indexOf(group) < 0:
                group.deleteLater()
            self.status_label.setText(str(exc))
            return None
        try:
            view = self._view_factory(group)
        except Exception as exc:
            session.close()
            if self.tabs.indexOf(group) < 0:
                group.deleteLater()
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Ошибка терминала: ") + str(exc))
            return None
        view.setObjectName("codegenTerminalView")
        view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if view.layout() is not None:
            view.layout().setContentsMargins(2, 2, 2, 2)
        view.setStyleSheet('QWidget#codegenTerminalView[active="true"] { border: 1px solid palette(highlight); }')
        view.set_input_enabled(False)
        view.set_theme(self.palette().color(QPalette.ColorRole.Window).lightness() < 128)
        entry = _Entry(session, view, group, profile.title)
        self._entries[session.id] = entry
        self._shutdown_barrier.retain(
            session, request_stop=session.close,
            is_stopped=lambda: session.cleanup_complete,
        )
        view.ready.connect(lambda sid=session.id: self._start(sid))
        view.input_received.connect(lambda value, sid=session.id: self._input(sid, value))
        view.resized.connect(lambda cols, rows, sid=session.id: self._resize(sid, cols, rows))
        view.output_consumed.connect(lambda count, sid=session.id: self._acknowledge(sid, count))
        view.title_changed.connect(lambda title, sid=session.id: self._title_changed(sid, title))
        view.failed.connect(lambda reason, sid=session.id: self._renderer_failed(sid, reason))
        view.activated.connect(lambda sid=session.id: self._activate(sid))
        view.installEventFilter(self)
        group.addWidget(view)
        if self.tabs.indexOf(group) < 0:
            self.tabs.addTab(group, profile.title)
        self.tabs.setCurrentWidget(group)
        self._activate(session.id)
        self._update_controls()
        view.focus_terminal()
        return entry

    def _start(self, sid: str) -> None:
        entry = self._entries.get(sid)
        if entry is None or entry.started or entry.render_failed or self._closed:
            return
        entry.started = True
        try:
            entry.session.start()
        except Exception as exc:
            self.status_label.setText(str(exc))
            entry.view.set_input_enabled(False)

    def _input(self, sid: str, value: str) -> None:
        entry = self._entries.get(sid)
        if entry is not None:
            self._active_id = sid
            try:
                entry.session.write(value)
            except (BufferError, ValueError) as exc:
                self.status_label.setText(str(exc))

    def _resize(self, sid: str, cols: int, rows: int) -> None:
        entry = self._entries.get(sid)
        if entry is not None:
            entry.session.resize(cols, rows)

    def _acknowledge(self, sid: str, count: int) -> None:
        entry = self._entries.get(sid)
        if entry is not None:
            entry.session.acknowledge(count)

    @Slot(object)
    def _receive(self, event: TerminalEvent) -> None:
        entry = self._entries.get(event.session_id)
        if entry is None or self._closed:
            return
        if event.kind == "output":
            entry.view.write_output(event.text)
            return
        if event.kind != "state":
            return
        if entry.render_failed:
            return
        entry.state = event.state
        entry.exit_code = event.exit_code
        if event.state in {"exited", "failed"}:
            self._shutdown_barrier.release(entry.session)
        entry.view.set_input_enabled(event.state == "running")
        if event.state == "failed":
            entry.failure_text = event.text
        self._refresh_group_title(entry.group)
        if self._active_entry() is entry:
            self._show_entry_status(entry)

    def _renderer_failed(self, sid: str, reason: str) -> None:
        entry = self._entries.get(sid)
        if entry is None or entry.render_failed:
            return
        entry.render_failed = True
        entry.state = "failed"
        entry.failure_text = reason
        self._shutdown_barrier.release(entry.session)
        entry.view.set_input_enabled(False)
        self._refresh_group_title(entry.group)
        if self._active_entry() is entry:
            self._show_entry_status(entry)

    def _show_entry_status(self, entry: _Entry) -> None:
        if entry.state == "running":
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Терминал запущен."))
        elif entry.state == "failed":
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Ошибка терминала: ") + entry.failure_text)
        elif entry.state == "exited":
            code = "" if entry.exit_code is None else f" ({entry.exit_code})"
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Терминал завершён") + code)
        else:
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Запуск терминала…"))

    def _refresh_group_title(self, group: QSplitter) -> None:
        index = self.tabs.indexOf(group)
        if index < 0:
            return
        entries = [entry for entry in self._entries.values() if entry.group is group]
        if not entries:
            return
        active = self._entries.get(self._active_id or "")
        displayed = active if active in entries else next(
            (entry for entry in entries if entry.state in ("starting", "running")), entries[0]
        )
        suffix = ""
        if all(entry.state in ("exited", "failed") for entry in entries):
            suffix = " · " + QCoreApplication.translate('CodeTerminalPanel', "завершён")
        count = f" ({len(entries)})" if len(entries) > 1 else ""
        self.tabs.setTabText(index, displayed.title + count + suffix)

    def _activate(self, sid: str) -> None:
        entry = self._entries.get(sid)
        if entry is None:
            return
        self._active_id = sid
        for candidate in self._entries.values():
            active = candidate is entry and candidate.group is self.tabs.currentWidget()
            candidate.view.setProperty("active", active)
            candidate.view.style().unpolish(candidate.view)
            candidate.view.style().polish(candidate.view)
        self._refresh_group_title(entry.group)
        self._show_entry_status(entry)
        self._update_controls()

    def _title_changed(self, sid: str, title: str) -> None:
        entry = self._entries.get(sid)
        if entry is not None and title.strip() and not entry.user_named:
            entry.title = title.strip()[:80]
            self._refresh_group_title(entry.group)

    def _active_entry(self) -> _Entry | None:
        entry = self._entries.get(self._active_id or "")
        group = self.tabs.currentWidget()
        if entry is not None and entry.group is group:
            return entry
        return next((e for e in self._entries.values() if e.group is group), None)

    def _select_group(self, _index: int) -> None:
        entry = self._active_entry()
        if entry is not None:
            self._activate(entry.session.id)
        else:
            self._active_id = None
            self._update_controls()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress):
            for sid, entry in self._entries.items():
                if watched is entry.view:
                    self._activate(sid)
                    break
        return super().eventFilter(watched, event)

    def close_active(self) -> None:
        entry = self._active_entry()
        if entry is not None:
            self._remove(entry)

    def _close_group_at(self, index: int) -> None:
        group = self.tabs.widget(index)
        for entry in tuple(self._entries.values()):
            if entry.group is group:
                self._remove(entry)

    def _remove(self, entry: _Entry) -> None:
        group_entries = [e for e in self._entries.values() if e.group is entry.group]
        position = group_entries.index(entry)
        replacement = (
            group_entries[position + 1] if position + 1 < len(group_entries)
            else group_entries[position - 1] if position > 0 else None
        )
        was_active = self._active_id == entry.session.id
        self._entries.pop(entry.session.id, None)
        self._shutdown_barrier.release(entry.session)
        entry.view.shutdown()
        entry.view.hide()
        entry.view.setParent(None)
        entry.view.deleteLater()
        group = entry.group
        if not any(other.group is group for other in self._entries.values()):
            index = self.tabs.indexOf(group)
            if index >= 0:
                self.tabs.removeTab(index)
            group.deleteLater()
        if was_active:
            next_entry = replacement or self._active_entry()
            self._active_id = None
            if next_entry is not None:
                self._activate(next_entry.session.id)
                next_entry.view.focus_terminal()
        else:
            self._refresh_group_title(group)
            self._update_controls()
        if not self._entries:
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Нет открытых терминалов. Нажмите «Новый»."))

    def rename_active(self) -> None:
        entry = self._active_entry()
        if entry is None:
            return
        title, accepted = QInputDialog.getText(self, QCoreApplication.translate('CodeTerminalPanel', "Переименовать терминал"),
                                                QCoreApplication.translate('CodeTerminalPanel', "Имя:"), text=entry.title)
        if accepted and title.strip():
            entry.user_named = True
            entry.title = title.strip()[:80]
            self._refresh_group_title(entry.group)

    def _on_clear(self) -> None:
        entry = self._active_entry()
        if entry is not None:
            entry.view.clear()

    def _on_copy(self) -> None:
        entry = self._active_entry()
        if entry is not None:
            entry.view.copy_selection()

    def _on_paste(self) -> None:
        entry = self._active_entry()
        if entry is not None:
            entry.view.paste()

    def _update_controls(self) -> None:
        active = self._active_entry() is not None
        self.split_button.setEnabled(active)
        for button in (self.close_button, self.options_button):
            button.setEnabled(active)

    def focus_terminal(self) -> None:
        entry = self._active_entry()
        if entry is not None:
            entry.view.focus_terminal()

    def describe_active_shutdown_tasks(self) -> list[str]:
        if any(entry.started and entry.state in {"starting", "running", "closing"}
               for entry in self._entries.values()):
            return [self.tr("Терминалы Screph Code открыты; выход остановит их оболочки и выполняемые команды.")]
        return []

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._relay.close()
        for entry in tuple(self._entries.values()):
            self._remove(entry)

    def retranslate_ui(self) -> None:
        from ui_common.icons import themed_icon

        for button, glyph, caption in ((self.new_button, "+", QT_TRANSLATE_NOOP('CodeTerminalPanel', "Новый терминал")),
                                       (self.split_button, "▥", QT_TRANSLATE_NOOP('CodeTerminalPanel', "Разделить терминал")),
                                       (self.close_button, "×", QT_TRANSLATE_NOOP('CodeTerminalPanel', "Закрыть терминал")),
                                       (self.options_button, "...", QT_TRANSLATE_NOOP('CodeTerminalPanel', "Действия терминала"))):
            button.setText(glyph)
            button.setToolTip(QCoreApplication.translate('CodeTerminalPanel', caption))
            button.setAccessibleName(QCoreApplication.translate('CodeTerminalPanel', caption))
        for button, icon in ((self.new_button, "plus"), (self.split_button, "layout"),
                             (self.close_button, "trash")):
            button.setText("")
            button.setIcon(themed_icon(icon))
        for action, caption in ((self.rename_action, QT_TRANSLATE_NOOP('CodeTerminalPanel', "Переименовать")),
                                (self.clear_action, QT_TRANSLATE_NOOP('CodeTerminalPanel', "Очистить")),
                                (self.copy_action, QT_TRANSLATE_NOOP('CodeTerminalPanel', "Копировать")),
                                (self.paste_action, QT_TRANSLATE_NOOP('CodeTerminalPanel', "Вставить"))):
            action.setText(QCoreApplication.translate('CodeTerminalPanel', caption))
        self.profile_combo.setAccessibleName(QCoreApplication.translate('CodeTerminalPanel', "Оболочка нового терминала"))
        self.profile_combo.setToolTip(QCoreApplication.translate('CodeTerminalPanel', "Оболочка нового терминала"))
        self.tabs.setAccessibleName(QCoreApplication.translate('CodeTerminalPanel', "Группы терминалов"))
        if self._readiness_failure:
            self._show_readiness_failure()
        elif not self._entries:
            self.status_label.setText(QCoreApplication.translate('CodeTerminalPanel', "Нет открытых терминалов. Нажмите «Новый»."))

    def _show_readiness_failure(self) -> None:
        self.status_label.setText(QCoreApplication.translate(
            "CodeTerminalPanel", "Терминал недоступен: {reason}"
        ).format(reason=self._readiness_failure))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        if event.type() == QEvent.Type.PaletteChange:
            dark = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
            for entry in self._entries.values():
                entry.view.set_theme(dark)

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
