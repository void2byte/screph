"""Linux driver-backed implementation of the shared input action API."""

from .capabilities import InputCapabilities
from .errors import InputEmulationError
from .linux_uinput import LinuxUinputTransport, physical_keys
from .linux_desktop import desktop_connection, require_x11_session
from .linux_x11_devices import disable_pointer_acceleration, wait_for_acceptance
from .relative_input import RelativeInputEmulator
from .protocol import (FLAG_MOVE, FLAG_CLICK_LEFT, FLAG_CLICK_RIGHT, FLAG_SCROLL,
                       FLAG_KEYPRESS, FLAG_KEYRELEASE, FLAG_MOUSEPRESS, FLAG_MOUSERELEASE)


_ACCEPTANCE_TIMEOUT = 5.0


class UinputInputEmulator(RelativeInputEmulator):
    capabilities = InputCapabilities(horizontal_scroll=True, mouse_buttons=("left", "right", "middle", "x1", "x2"))

    def __init__(self, *, transport=None):
        super().__init__()
        self.transport = transport if transport is not None else LinuxUinputTransport()
        self._x11_devices: dict[str, int] = {}

    @staticmethod
    def _key_code(key):
        code = RelativeInputEmulator._key_code(key)
        physical_keys(code)
        return code

    @staticmethod
    def _hid_mouse_button(button):
        if isinstance(button, str):
            return 1 << UinputInputEmulator.capabilities.mouse_buttons.index(
                UinputInputEmulator.capabilities.require_button(button))
        if button not in range(5):
            raise InputEmulationError(f"Unsupported mouse button: {button!r}")
        return 1 << button

    def initialize(self) -> bool:
        self._check_cancelled()
        require_x11_session()
        self._apply_runtime_settings(self._settings())
        if self.transport.is_open:
            return True
        try:
            self._load_mouse_tracks()
            self.transport.open(cancel_event=self._cancel_event)
            # Events sent before the X server opened the devices would be lost.
            with desktop_connection() as x11:
                self._x11_devices = wait_for_acceptance(
                    x11, self.transport.event_nodes(), timeout=_ACCEPTANCE_TIMEOUT, cancel_event=self._cancel_event)
        except BaseException:
            self.transport.close(send_release=False)
            raise
        return True

    def _prepare_windows_movement(self) -> None:
        """The shared pre-movement hook: keep our own pointer at one pixel per count."""
        with desktop_connection() as x11:
            disable_pointer_acceleration(x11, self._x11_devices["mouse"])

    def cleanup(self):
        try:
            self.transport.close(send_release=True)
        finally:
            self._pressed_keys.clear()
            self._pressed_mouse_buttons.clear()

    def stop_input(self):
        self.transport.release_all()
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()
        return True

    def enter_bootloader(self):
        raise InputEmulationError("Linux uinput has no Arduino bootloader")

    def scroll(self, vertical=0, horizontal=0):
        self.initialize()
        self.transport.scroll(int(vertical), int(horizontal))
        return True

    def _send_command(self, flag, x=0, y=0, key=0, modifier=0):
        if flag not in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE):
            self._check_cancelled()
        if not self.transport.is_open:
            raise InputEmulationError("Linux uinput is not open")
        if flag == FLAG_MOVE:
            self.transport.move_relative(int(x), int(y))
        elif flag in (FLAG_CLICK_LEFT, FLAG_CLICK_RIGHT):
            button = 1 if flag == FLAG_CLICK_LEFT else 2
            self.transport.mouse_button(button, True)
            try:
                self._wait(0.035)
            finally:
                self.transport.mouse_button(button, False)
        elif flag == FLAG_SCROLL:
            self.transport.scroll(int(y), int(x))
        elif flag == FLAG_KEYPRESS:
            self.transport.key_down(int(key))
        elif flag == FLAG_KEYRELEASE:
            self.transport.key_up(int(key))
        elif flag in (FLAG_MOUSEPRESS, FLAG_MOUSERELEASE):
            self.transport.mouse_button(int(key), flag == FLAG_MOUSEPRESS)
        else:
            raise InputEmulationError(f"Unsupported uinput command: {flag}")
