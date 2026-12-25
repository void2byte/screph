"""Test input that never takes the user's mouse, keyboard or focus.

The user keeps working in other programs while a live test runs. On the
``windows`` Qt platform every press, move, wheel and key therefore reaches the
application as a window message sent to its own window (``SendMessageW``).
This is the path real input takes through the Qt Windows plugin, so Qt still
translates buttons, modifiers, double clicks, popups and shortcuts itself.
Nothing moves the cursor (no ``SendInput`` and no ``SetCursorPos``), and
nothing asks Windows to activate a window.

- Shortcuts need an active window only inside Qt, and
  ``QApplication.setActiveWindow`` provides that without a system focus change.
- Modifier keys are set in the GUI thread's own keyboard state for the length
  of one message, so the user's keyboard is not affected.
- Windows posts ``WM_MOUSELEAVE`` at once, because the real cursor is
  elsewhere. That message is dropped, so the simulated pointer stays inside
  the window it entered.

``install_quiet_windows`` applies the same rule to a whole test process:

- windows open without activation;
- ``QWidget.activateWindow`` only activates inside Qt;
- ``QCursor.setPos`` fails, and ``QTest.mouseMove`` (which moves the real
  cursor on this platform) becomes a window message;
- on request, windows stay below the user's windows.

Demonstrations, which are watched and recorded on screen, call
``activate_for_viewers`` and ``allow_cursor_for_viewers``.

On other platforms (``offscreen``) the same calls fall back to Qt test events
delivered inside the process.
"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
import warnings

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QWidget

BEHIND_ENV = "SCREPH_TEST_LAB_WINDOWS_BEHIND"

WM_WINDOWPOSCHANGING = 0x46
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE = 0x200
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x201, 0x202, 0x203
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x204, 0x205
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x207, 0x208
WM_MOUSEWHEEL = 0x20A
WM_MOUSELEAVE = 0x2A3
MK_LBUTTON, MK_RBUTTON, MK_SHIFT, MK_CONTROL, MK_MBUTTON = 0x1, 0x2, 0x4, 0x8, 0x10
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LSHIFT, VK_LCONTROL, VK_LMENU = 0xA0, 0xA2, 0xA4
SWP_NOZORDER, SWP_NOACTIVATE = 0x4, 0x10
HWND_BOTTOM = 1
NATIVE_MESSAGE_TYPES = (b"windows_generic_MSG", b"windows_dispatcher_MSG")

BUTTONS = {
    Qt.MouseButton.LeftButton: (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
    Qt.MouseButton.RightButton: (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
    Qt.MouseButton.MiddleButton: (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
}
MODIFIER_KEYS = (
    (Qt.KeyboardModifier.ControlModifier, VK_CONTROL, VK_LCONTROL),
    (Qt.KeyboardModifier.ShiftModifier, VK_SHIFT, VK_LSHIFT),
    (Qt.KeyboardModifier.AltModifier, VK_MENU, VK_LMENU),
)
# Keys whose scan codes carry the "extended" flag on a standard keyboard.
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5D}
NAMED_KEYS = {
    Qt.Key.Key_Escape: 0x1B, Qt.Key.Key_Return: 0x0D, Qt.Key.Key_Enter: 0x0D, Qt.Key.Key_Tab: 0x09,
    Qt.Key.Key_Backtab: 0x09, Qt.Key.Key_Backspace: 0x08, Qt.Key.Key_Delete: 0x2E, Qt.Key.Key_Insert: 0x2D,
    Qt.Key.Key_Space: 0x20, Qt.Key.Key_Left: 0x25, Qt.Key.Key_Up: 0x26, Qt.Key.Key_Right: 0x27,
    Qt.Key.Key_Down: 0x28, Qt.Key.Key_Home: 0x24, Qt.Key.Key_End: 0x23, Qt.Key.Key_PageUp: 0x21,
    Qt.Key.Key_PageDown: 0x22, Qt.Key.Key_Equal: 0xBB, Qt.Key.Key_Plus: 0xBB, Qt.Key.Key_Minus: 0xBD,
    Qt.Key.Key_BracketLeft: 0xDB, Qt.Key.Key_BracketRight: 0xDD, Qt.Key.Key_Menu: 0x5D,
    Qt.Key.Key_Comma: 0xBC, Qt.Key.Key_Period: 0xBE, Qt.Key.Key_Slash: 0xBF,
    Qt.Key.Key_Control: VK_CONTROL, Qt.Key.Key_Shift: VK_SHIFT, Qt.Key.Key_Alt: VK_MENU,
}


def virtual_key(key) -> int:
    value = int(getattr(key, "value", key))
    if ord("A") <= value <= ord("Z") or ord("0") <= value <= ord("9"):
        return value
    if int(Qt.Key.Key_F1.value) <= value <= int(Qt.Key.Key_F24.value):
        return 0x70 + value - int(Qt.Key.Key_F1.value)
    for known, vk in NAMED_KEYS.items():
        if int(known.value) == value:
            return vk
    raise ValueError(f"No virtual key for Qt key {value}")


def _flags(modifiers) -> int:
    value = 0
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        value |= MK_CONTROL
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        value |= MK_SHIFT
    return value


def keyboard_layout() -> str:
    """The GUI thread's keyboard layout: Windows translates key messages with the user's current layout."""
    if QGuiApplication.platformName() != "windows":
        return ""
    user32 = ctypes.WinDLL("user32")
    user32.GetKeyboardLayout.restype = ctypes.c_void_p
    return f"{(user32.GetKeyboardLayout(0) or 0) & 0xFFFFFFFF:08x}"


def activate_inside_qt(window: QWidget) -> None:
    """Make ``window`` Qt's active window (shortcuts, focus) without a system focus change."""
    window = window.window()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        QApplication.setActiveWindow(window)


class _WindowPos(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("hwndInsertAfter", ctypes.c_void_p), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", ctypes.c_uint)]


class _NativeQuiet(QAbstractNativeEventFilter):
    """Drop the leave Windows reports for the absent real cursor; keep windows inactive and, on request, behind."""

    def __init__(self):
        super().__init__()
        import ctypes.wintypes as wt

        self._msg_type = wt.MSG
        self.windows = False
        self.behind = False

    def nativeEventFilter(self, kind, message):
        if bytes(kind) not in NATIVE_MESSAGE_TYPES:
            return False, 0
        msg = self._msg_type.from_address(int(message))
        if msg.message == WM_MOUSELEAVE:
            return True, 0
        if msg.message == WM_WINDOWPOSCHANGING and self.windows and msg.lParam:
            position = _WindowPos.from_address(msg.lParam)
            position.flags |= SWP_NOACTIVATE
            if self.behind:
                position.hwndInsertAfter = HWND_BOTTOM
                position.flags &= ~SWP_NOZORDER
        return False, 0


class _ShowQuietly(QObject):
    """Top-level windows open without asking Windows for focus; dialogs become active inside Qt."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            # Qt sends Show after creating the native window and before showing it. The
            # attribute is copied to the native window only at creation, so set both.
            watched.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            handle = watched.windowHandle()
            if handle is not None:
                handle.setProperty("_q_showWithoutActivating", True)
            if watched.isModal() or watched.windowType() == Qt.WindowType.Dialog:
                activate_inside_qt(watched)
        return False


_native_quiet: _NativeQuiet | None = None
_show_quietly: _ShowQuietly | None = None
_system_activate = None
_system_set_cursor = None
_cursor_for_viewers = False


class CursorTakeover(RuntimeError):
    """A test tried to move the user's real cursor."""


def _refuse_cursor(*args):
    if _cursor_for_viewers:
        return _system_set_cursor(*args)
    raise CursorTakeover("Тест не должен двигать курсор пользователя: используйте window_input.test_input()")


def _move_by_message(widget, pos=None, delay=-1):
    if not isinstance(widget, QWidget):
        raise CursorTakeover("QTest.mouseMove для QWindow двигает курсор пользователя")
    point = QPoint(pos) if pos is not None and not QPoint(pos).isNull() else widget.rect().center()
    test_input().move(widget, point)


def allow_cursor_for_viewers() -> None:
    """Demonstrations show a real cursor on screen; only they may move it."""
    global _cursor_for_viewers
    _cursor_for_viewers = True


def _ensure_native_filter() -> _NativeQuiet:
    global _native_quiet
    if _native_quiet is None:
        _native_quiet = _NativeQuiet()
        QApplication.instance().installNativeEventFilter(_native_quiet)
    return _native_quiet


def install_quiet_windows(*, behind: bool = False) -> bool:
    """Keep every window of this test process from taking the user's focus.

    Only on the ``windows`` platform. ``behind`` also keeps the windows below
    the user's windows; demonstrations, which are watched, must not use it.
    """
    global _show_quietly, _system_activate
    if QGuiApplication.platformName() != "windows":
        return False
    native = _ensure_native_filter()
    native.windows = True
    native.behind = native.behind or behind
    if _show_quietly is None:
        global _system_set_cursor
        _show_quietly = _ShowQuietly()
        QApplication.instance().installEventFilter(_show_quietly)
        _system_activate = QWidget.activateWindow
        QWidget.activateWindow = activate_inside_qt
        _system_set_cursor = QCursor.setPos
        QCursor.setPos = staticmethod(_refuse_cursor)
        QTest.mouseMove = staticmethod(_move_by_message)
    return True


def activate_for_viewers(window: QWidget) -> None:
    """System activation for routes that are watched or recorded on screen."""
    window = window.window()
    window.raise_()
    (_system_activate or QWidget.activateWindow)(window)


class QtTestInput:
    """Offscreen: Qt test events delivered inside the process."""

    name = "qt-test-events"
    # Events go straight to the widget, so Qt does not turn a right release into a context menu.
    synthesizes_context_menu = False

    def move(self, widget, point, *, buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier):
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(widget.mapToGlobal(point)),
                            Qt.MouseButton.NoButton, buttons, modifiers)
        QApplication.sendEvent(widget, event)

    def press(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mousePress(widget, button, modifiers, point)

    def release(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mouseRelease(widget, button, modifiers, point)

    def click(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(widget, button, modifiers, point)

    def double_click(self, widget, point, modifiers=Qt.KeyboardModifier.NoModifier):
        """A click and the second press: ``QTest.mouseDClick`` alone sends a widget no first click."""
        self.click(widget, point, Qt.MouseButton.LeftButton, modifiers)
        QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, modifiers, point)

    def wheel(self, widget, point, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        event = QWheelEvent(QPointF(point), QPointF(widget.mapToGlobal(point)), QPoint(0, 0), QPoint(0, delta),
                            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, event)

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(widget, key, modifiers)

    def key_press(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyPress(widget, key, modifiers)

    def key_release(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyRelease(widget, key, modifiers)


class WindowMessageInput:
    """``windows`` platform: window messages to the application's own windows."""

    name = "window-messages"
    synthesizes_context_menu = True

    def __init__(self):
        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
        user32.MapVirtualKeyW.restype = wt.UINT
        self.user32 = user32
        self._held = 0
        _ensure_native_filter()

    # --- plumbing ---------------------------------------------------------------------------
    @staticmethod
    def _target(widget: QWidget, point: QPoint):
        window = widget.window()
        local = widget.mapTo(window, point) if widget is not window else QPoint(point)
        _trace("target", widget=widget, point=point, receiver=window.childAt(local) or window,
               popup=QApplication.activePopupWidget(), grabber=QWidget.mouseGrabber())
        ratio = window.devicePixelRatioF()
        return int(window.winId()), round(local.x() * ratio), round(local.y() * ratio), window

    @staticmethod
    def _lparam(x, y) -> int:
        return ((y & 0xFFFF) << 16) | (x & 0xFFFF)

    def _send(self, hwnd, message, wparam, lparam):
        self.user32.SendMessageW(hwnd, message, wparam, lparam)

    @staticmethod
    def _deliver():
        # The Qt Windows plugin queues translated input; deliver it like the event loop would.
        QApplication.processEvents()

    @contextmanager
    def _modifier_state(self, modifiers):
        """Hold modifiers in the GUI thread's own keyboard state only."""
        if not modifiers:
            yield
            return
        state = (ctypes.c_ubyte * 256)()
        self.user32.GetKeyboardState(state)
        saved = bytes(state)
        for flag, generic, left in MODIFIER_KEYS:
            if modifiers & flag:
                state[generic] |= 0x80
                state[left] |= 0x80
        self.user32.SetKeyboardState(state)
        try:
            yield
        finally:
            self.user32.SetKeyboardState((ctypes.c_ubyte * 256).from_buffer_copy(saved))

    def _key_lparam(self, vk, up):
        scan = self.user32.MapVirtualKeyW(vk, 0)
        value = 1 | (scan << 16) | ((1 << 24) if vk in EXTENDED else 0)
        if up:
            value |= (1 << 30) | (1 << 31)
        return value

    # --- mouse ------------------------------------------------------------------------------
    def move(self, widget, point, *, buttons=Qt.MouseButton.NoButton, modifiers=Qt.KeyboardModifier.NoModifier):
        hwnd, x, y, _window = self._target(widget, point)
        held = 0
        for button, (_down, _up, flag) in BUTTONS.items():
            if buttons & button:
                held |= flag
        with self._modifier_state(modifiers):
            self._send(hwnd, WM_MOUSEMOVE, held | _flags(modifiers), self._lparam(x, y))
            self._deliver()

    def press(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        hwnd, x, y, _window = self._target(widget, point)
        down, _up, flag = BUTTONS[button]
        with self._modifier_state(modifiers):
            self._send(hwnd, WM_MOUSEMOVE, self._held | _flags(modifiers), self._lparam(x, y))
            self._held |= flag
            self._send(hwnd, down, self._held | _flags(modifiers), self._lparam(x, y))
            self._deliver()

    def release(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        hwnd, x, y, _window = self._target(widget, point)
        _down, up, flag = BUTTONS[button]
        self._held &= ~flag
        with self._modifier_state(modifiers):
            self._send(hwnd, up, self._held | _flags(modifiers), self._lparam(x, y))
            self._deliver()

    def click(self, widget, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
        if isinstance(widget, QMenu) and isinstance(widget.parentWidget(), QMenu):
            # The real cursor is elsewhere, so the Qt Windows plugin sends a submenu Leave together with
            # the button release. That drops the pressed item, and the click only closes the menu.
            # A Qt Test event reaches the submenu without the platform's leave and moves no cursor.
            QTest.mouseClick(widget, button, modifiers, point)
            return
        self.press(widget, point, button, modifiers)
        self.release(widget, point, button, modifiers)

    def double_click(self, widget, point, modifiers=Qt.KeyboardModifier.NoModifier):
        """Press, release and the second press; like ``QTest.mouseDClick`` the caller releases."""
        hwnd, x, y, _window = self._target(widget, point)
        self.click(widget, point, Qt.MouseButton.LeftButton, modifiers)
        self._held |= MK_LBUTTON
        with self._modifier_state(modifiers):
            self._send(hwnd, WM_LBUTTONDBLCLK, self._held | _flags(modifiers), self._lparam(x, y))
            self._deliver()

    def wheel(self, widget, point, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        hwnd, _x, _y, window = self._target(widget, point)
        ratio = window.devicePixelRatioF()
        screen = widget.mapToGlobal(point)
        wparam = ((delta & 0xFFFF) << 16) | _flags(modifiers)
        with self._modifier_state(modifiers):
            self._send(hwnd, WM_MOUSEWHEEL, wparam, self._lparam(round(screen.x() * ratio), round(screen.y() * ratio)))
            self._deliver()

    # --- keyboard ---------------------------------------------------------------------------
    def _key_messages(self, widget, key, modifiers, *, down=True, up=True):
        activate_inside_qt(widget)
        if not widget.hasFocus():
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
        _trace("key", widget=widget, key=key, focus=QApplication.focusWidget(), active=QApplication.activeWindow(),
               popup=QApplication.activePopupWidget(), grabber=QWidget.keyboardGrabber())
        hwnd = int(widget.window().winId())
        vk = virtual_key(key)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        key_down, key_up = (WM_SYSKEYDOWN, WM_SYSKEYUP) if alt else (WM_KEYDOWN, WM_KEYUP)
        held = [generic for flag, generic, _left in MODIFIER_KEYS if modifiers & flag and generic != vk]
        with self._modifier_state(modifiers):
            if down:
                for generic in held:
                    self._send(hwnd, WM_SYSKEYDOWN if alt else WM_KEYDOWN, generic, self._key_lparam(generic, False))
                self._send(hwnd, key_down, vk, self._key_lparam(vk, False))
            if up:
                self._send(hwnd, key_up, vk, self._key_lparam(vk, True))
                for generic in reversed(held):
                    self._send(hwnd, WM_SYSKEYUP if alt else WM_KEYUP, generic, self._key_lparam(generic, True))
            self._deliver()

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        self._key_messages(widget, key, modifiers)

    def key_press(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        self._key_messages(widget, key, modifiers, up=False)

    def key_release(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        self._key_messages(widget, key, modifiers, down=False)


def _trace(kind, **fields):
    """Diagnostics: SCREPH_WINDOW_INPUT_TRACE names a file that receives one line per input."""
    import os

    path = os.environ.get("SCREPH_WINDOW_INPUT_TRACE")
    if not path:
        return

    def name(value):
        if isinstance(value, QWidget):
            return f"{type(value).__name__}:{value.objectName()}"
        return str(value)

    with open(path, "a", encoding="utf-8") as stream:
        stream.write(kind + " " + " ".join(f"{key}={name(value)}" for key, value in fields.items()) + "\n")


_input = None


def test_input():
    """Window messages on the real Windows platform, Qt test events elsewhere."""
    global _input
    if _input is None:
        _input = WindowMessageInput() if QGuiApplication.platformName() == "windows" else QtTestInput()
    return _input
