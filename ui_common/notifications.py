"""Acknowledgement-only messages that keep the desktop usable.

Decisions belong to explicit dialogs with an accepted/rejected outcome. These
functions only report an outcome; their return value is the live message widget.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import logging

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import isValid

from .non_blocking_dialogs import (
    show_non_blocking_action_message, show_non_blocking_dialog, show_non_blocking_message_box,
)
from .interaction_policy import is_simplified_mode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotificationAction:
    """One more button of a message. It runs only after a click, which also closes the message."""

    name: str
    label: str
    run: Callable[[], None]


# (parent, title, text, help topic) -> actions
ErrorActionProvider = Callable[[object, str, str, str | None], Iterable[NotificationAction]]
_error_actions: ErrorActionProvider | None = None


def set_error_actions(provider: ErrorActionProvider | None) -> None:
    """Let the host application offer help in error windows; None removes the offer."""
    global _error_actions
    _error_actions = provider


def _auto_dismiss_information(dialog: QMessageBox) -> None:
    """Only acknowledgements expire; decisions and error details stay available."""
    if (dialog.icon() != QMessageBox.Icon.Information or len(dialog.buttons()) > 1
            or not is_simplified_mode()):
        return
    timer = getattr(dialog, "_simplified_dismiss_timer", None)
    if timer is None:
        timer = QTimer(dialog)
        timer.setSingleShot(True)
        timer.setInterval(8000)
        # A mode change before expiry keeps the ordinary acknowledgement UI.
        timer.timeout.connect(lambda: dialog.accept() if is_simplified_mode() else None)
        dialog._simplified_dismiss_timer = timer
    timer.start()


def _offered_actions(parent, title: str, text: str, help_topic: str | None) -> tuple:
    if _error_actions is None:
        return ()
    try:
        return tuple(_error_actions(parent, title, text, help_topic))
    except Exception:
        # The error itself must be shown even when the offer of help fails.
        logger.exception("Failed to prepare the actions of an error window")
        return ()


def _show_with_actions(parent, title: str, text: str, icon: QMessageBox.Icon,
                       actions: Iterable[NotificationAction]) -> QMessageBox:
    dialog = QMessageBox(parent if isinstance(parent, QWidget) else None)
    dialog.setIcon(icon)
    dialog.setWindowTitle(title)
    dialog.setText(text)
    dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
    dialog.setDefaultButton(QMessageBox.StandardButton.Ok)
    dialog.setEscapeButton(QMessageBox.StandardButton.Ok)
    callbacks = {}
    for action in actions:
        button = dialog.addButton(action.label, QMessageBox.ButtonRole.ActionRole)
        button.setObjectName(action.name)
        callbacks[button] = action.run
    return show_non_blocking_action_message(dialog, callbacks, owner=parent)


def _show(parent, title: str, text: str, icon: QMessageBox.Icon,
          actions: Iterable[NotificationAction] = ()) -> QMessageBox:
    owner = parent if parent is not None else QApplication.instance()
    # Repeated failures from a timer/job do not accumulate identical windows.
    for dialog in tuple(getattr(owner, "_non_blocking_dialogs", ())):
        if (
            isinstance(dialog, QMessageBox)
            and dialog.objectName() == "screphNotification"
            and dialog.icon() == icon
            and dialog.windowTitle() == title
            and dialog.text() == text
        ):
            _auto_dismiss_information(dialog)
            return dialog
    if actions:
        dialog = _show_with_actions(parent, title, text, icon, actions)
    else:
        dialog = show_non_blocking_message_box(
            parent,
            icon=icon,
            title=title,
            text=text,
            buttons=QMessageBox.StandardButton.Ok,
        )
    dialog.setObjectName("screphNotification")
    _auto_dismiss_information(dialog)
    return dialog


def information(parent, title: str, text: str, *,
                actions: Iterable[NotificationAction] = ()) -> QMessageBox:
    return _show(parent, title, text, QMessageBox.Icon.Information, tuple(actions))


def warning(parent, title: str, text: str, *, help_topic: str | None = None) -> QMessageBox:
    """``help_topic`` marks a failure that the person can fix or report, not an ordinary remark."""
    return _show(parent, title, text, QMessageBox.Icon.Warning,
                 _offered_actions(parent, title, text, help_topic) if help_topic is not None else ())


def critical(parent, title: str, text: str, *, help_topic: str | None = None) -> QMessageBox:
    """Report a failed operation; this does not authorize continuing that operation."""
    return _show(parent, title, text, QMessageBox.Icon.Critical,
                 _offered_actions(parent, title, text, help_topic))


class _CountedNotification(QMessageBox):
    """A presentation of an owner's count; closing does not reset that count."""

    def __init__(self, parent=None, *, input_transparent=False):
        super().__init__(parent)
        self.occurrences = 1
        self.setObjectName("screphCountedNotification")
        self.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStandardButtons(QMessageBox.StandardButton.Close)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        if input_transparent:
            self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
            self.button(QMessageBox.StandardButton.Close).hide()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def set_occurrences(self, count):
        self.occurrences = count
        self.setInformativeText(self.tr("Occurrences: {count}").format(count=count))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.set_occurrences(self.occurrences)


def counted(parent, *, key: str, title: str, text: str, count: int,
            severity: str = "warning", sound: bool = False,
            input_transparent: bool = False) -> QMessageBox:
    """Update one modeless, non-activating window per key on the GUI thread.

    The caller owns identity, occurrence counting and sound rate limiting.
    This function never changes the running operation or asks for a decision.
    """
    if not key or type(count) is not int or count < 1:
        raise ValueError("A stable key and positive occurrence count are required")
    icon = {"info": QMessageBox.Icon.Information, "warning": QMessageBox.Icon.Warning,
            "error": QMessageBox.Icon.Critical, "critical": QMessageBox.Icon.Critical}[severity]
    owner = parent if parent is not None else QApplication.instance()
    if owner is None:
        raise RuntimeError("A QApplication is required")
    dialog = next((item for item in tuple(getattr(owner, "_non_blocking_dialogs", ()))
                   if isinstance(item, _CountedNotification)
                   and item.property("notificationKey") == key), None)
    fresh = dialog is None
    if fresh:
        dialog = _CountedNotification(parent if isinstance(parent, QWidget) else None,
                                      input_transparent=input_transparent)
        dialog.setProperty("notificationKey", key)
    dialog.setIcon(icon)
    dialog.setWindowTitle(title)
    dialog.setText(text)
    dialog.set_occurrences(count)
    if fresh:
        show_non_blocking_dialog(dialog, owner=owner)
    if sound:
        QApplication.beep()
    return dialog


_tray_presenter = None
_main_windows = tuple


def set_tray_presenter(presenter, main_windows=tuple) -> None:
    """``presenter(title, text, on_click) -> bool`` of the running tray, or ``None`` without a tray.

    ``main_windows()`` are the windows the program is used through.
    """
    global _tray_presenter, _main_windows
    _tray_presenter, _main_windows = presenter, main_windows


def _window_chain(widget):
    """The window of ``widget`` and the windows that own it, the innermost first."""
    window = widget.window()
    while window is not None:
        yield window
        owner = window.parentWidget()
        window = owner.window() if owner is not None else None


def _on_screen(window) -> bool:
    # Windows hides the windows owned by a minimized one, and Qt still calls them visible:
    # only the native window knows that it is not exposed.
    handle = window.windowHandle()
    return bool(window.isVisible() and not window.isMinimized() and handle is not None and handle.isExposed())


class _AwayNotice(QObject):
    """One wait announced by the tray, until its window is on the screen again."""

    waiting_notices: list["_AwayNotice"] = []

    def __init__(self, window, chain, key, waiting, present):
        super().__init__(window)
        self.window, self.chain = window, chain
        self.key, self.waiting, self.present = key, waiting, present
        for item in self.chain:
            item.installEventFilter(self)
        self.waiting_notices.append(self)

    def active(self) -> bool:
        return self in self.waiting_notices and isValid(self.window) and bool(self.waiting())

    def eventFilter(self, watched, event):
        if event.type() in {QEvent.Type.Show, QEvent.Type.WindowStateChange}:
            # The new state is complete only after this event.
            QTimer.singleShot(0, self, lambda: self._returned(watched))
        return False

    def _returned(self, window):
        # The program itself may show a window of a minimized owner: that is not the user coming back.
        if isValid(window) and all(item.isVisible() and not item.isMinimized() for item in _window_chain(window)):
            self.settle(present=True)

    def settle(self, *, present: bool) -> None:
        """Runs once, however the user came back; the tray may keep ``clicked`` for longer."""
        if self not in self.waiting_notices:
            return
        present = present and self.active()
        self.waiting_notices.remove(self)
        if isValid(self):
            for item in self.chain:
                if isValid(item):
                    item.removeEventFilter(self)
            self.deleteLater()
        if present:
            self.present()

    def clicked(self) -> None:
        """The tray does not tell which notification was clicked: an answered one gives way to a wait."""
        if not self.active():
            for other in reversed(tuple(self.waiting_notices)):
                if other.active():
                    other.clicked()
                    return
            if not isValid(self.window) or not self.window.isVisible():
                return  # Answered, and its window is closed.
        for item in reversed(self.chain):
            if isValid(item) and item.isMinimized():
                item.setWindowState(item.windowState() & ~Qt.WindowState.WindowMinimized)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.settle(present=True)


def announce_away(widget, title: str, *, key, waiting, present) -> bool:
    """Let the tray say that someone waits for the user in a window nobody can see.

    False when the window or an owner of it is on the screen, or without a tray: the caller
    then presents the request itself. Otherwise there is one notification per ``key``, without
    a sound of its own and without taking the focus, and ``present`` runs once when the user
    clicks it or brings the window back, provided that ``waiting()`` is still true.
    """
    window = widget.window()
    chain = tuple(_window_chain(window))
    if chain == (window,) and not window.isVisible():
        # The window of a subagent or of an external task has no owner and is not shown by itself.
        chain += tuple(item for item in _main_windows() if item is not window)
    if _tray_presenter is None or any(_on_screen(item) for item in chain):
        return False
    for notice in tuple(_AwayNotice.waiting_notices):
        if not notice.active():
            notice.settle(present=False)
        elif notice.key == key:
            return True
    notice = _AwayNotice(window, chain, key, waiting, present)
    text = QCoreApplication.translate("AwayNotice", "Щёлкните, чтобы открыть окно «{window}».").format(
        window=window.windowTitle())
    if not _tray_presenter(title, text, notice.clicked):
        notice.settle(present=False)
        return False
    # Do Not Disturb hides the notification; the taskbar button of a minimized window keeps the sign.
    QApplication.alert(next((item for item in chain if item.isMinimized()), chain[-1]))
    return True


def open_waiting() -> None:
    """A click on a notification that leads nowhere: open the window that still waits, if there is one."""
    for notice in reversed(tuple(_AwayNotice.waiting_notices)):
        if notice.active():
            notice.clicked()
            return
