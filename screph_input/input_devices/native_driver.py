"""PS/2 and VHF adapters for the existing backend-neutral action API."""

from .capabilities import InputCapabilities, integer
from .errors import InputEmulationError
from .protocol import (DIRECT_MOVE_MAX_STEP, FLAG_MOVE, FLAG_CLICK_LEFT, FLAG_CLICK_RIGHT, FLAG_SCROLL,
                       FLAG_KEYPRESS, FLAG_KEYRELEASE, FLAG_MOUSEPRESS, FLAG_MOUSERELEASE)
from .relative_input import RelativeInputEmulator
from screph_input.windows_native.driver_devices import create_driver_transport
from screph_input.windows_native.driver_transport import BackendError, DriverCommand
from screph_input.windows_native.scan_codes import MODIFIER_SCANS, physical_scan_key


class NativeDriverInputEmulator(RelativeInputEmulator):
    """One explicitly selected installed driver, with no install/input fallback."""

    capabilities = InputCapabilities(horizontal_scroll=True)
    free_move_max_step = DIRECT_MOVE_MAX_STEP

    def __init__(self, backend_id: str, *, transport=None):
        super().__init__()
        if backend_id not in {"vhf", "ps2_filter"}:
            raise InputEmulationError(f"Unsupported native input backend: {backend_id!r}")
        self.backend_id = backend_id
        self.transport = transport if transport is not None else create_driver_transport(backend_id)
        self._connected = False
        self._cleanup_pending = False
        self._release_required = False
        self._logical_keys = {}

    def initialize(self) -> bool:
        self._check_cancelled()
        if self._cleanup_pending:
            raise InputEmulationError("Native input cleanup is still pending")
        self._apply_runtime_settings(self._settings())
        if self._connected:
            return True
        try:
            self.transport.open()
            self.transport.command(DriverCommand.PING)
            self._load_mouse_tracks()
            self.refresh_windows_mouse_tuning(log_warnings=True)
            self._connected = True
        except Exception as error:
            failure = InputEmulationError(f"Cannot initialize {self.backend_id}: {error}")
            try:
                self.cleanup()
            except Exception as cleanup_error:
                failure.cleanup_owner = self
                failure.cleanup_error = cleanup_error
            raise failure from error
        return True

    def cleanup(self) -> None:
        self._cleanup_pending = True
        try:
            self.stop_input()
            self.transport.close()
        except Exception as error:
            failure = InputEmulationError(f"Native input cleanup failed: {error}")
            failure.cleanup_owner = self
            raise failure from error
        self._connected = False
        self._cleanup_pending = False

    def stop_input(self) -> bool:
        if self._release_required:
            self.transport.command(DriverCommand.RELEASE_ALL)
            self._release_required = False
        self._logical_keys.clear()
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()
        return True

    @staticmethod
    def _key_code(key):
        code = RelativeInputEmulator._key_code(key)
        try:
            physical_scan_key(code)
        except BackendError as error:
            raise InputEmulationError(str(error)) from error
        return code

    def _dispatch(self, command, *arguments):
        self._release_required = True  # Delivery can be uncertain even on exception.
        try:
            self.transport.command(command, *arguments)
        except Exception as error:
            from .emergency import InputEmergencyStopped
            if isinstance(error, InputEmergencyStopped):
                raise
            self._cleanup_pending = True
            failure = InputEmulationError(f"Native input command failed: {error}")
            failure.cleanup_owner = self
            raise failure from error

    def _key_event(self, code: int, pressed: bool):
        spec = physical_scan_key(code)
        before = set().union(*(key.physical_keys for key in self._logical_keys.values()))
        if pressed:
            self._logical_keys[code] = spec
        else:
            self._logical_keys.pop(code, None)
        after = set().union(*(key.physical_keys for key in self._logical_keys.values()))
        # Shared modifiers survive another logical key's release. Retain the
        # intended state before I/O so uncertain dispatch remains cleanup-owned.
        for scan, extended in sorted(before - after, key=lambda key: (key in MODIFIER_SCANS, key)):
            self._dispatch(DriverCommand.KEY_SCAN, scan, int(extended), 0)
        for scan, extended in sorted(after - before, key=lambda key: (key not in MODIFIER_SCANS, key)):
            self._dispatch(DriverCommand.KEY_SCAN, scan, int(extended), 1)

    def scroll(self, vertical=0, horizontal=0):
        vertical = integer(vertical, "vertical scroll")
        horizontal = integer(horizontal, "horizontal scroll")
        self.initialize()
        while vertical or horizontal:
            self._check_cancelled()
            v, h = max(-127, min(127, vertical)), max(-127, min(127, horizontal))
            self._dispatch(DriverCommand.MOUSE_WHEEL, v, h)
            vertical, horizontal = vertical - v, horizontal - h
        return True

    def _send_command(self, flag, x=0, y=0, key=0, modifier=0):
        del modifier
        releasing = flag in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE)
        self._check_transport_command(flag)
        if not self._connected or (self._cleanup_pending and not releasing):
            raise InputEmulationError("Native input driver is closed or cleanup is pending")
        if flag == FLAG_MOVE:
            self._dispatch(DriverCommand.MOVE_RELATIVE, int(x), int(y))
        elif flag == FLAG_SCROLL:
            self.scroll(vertical=y, horizontal=x)
        elif flag in (FLAG_KEYPRESS, FLAG_KEYRELEASE):
            self._key_event(int(key), flag == FLAG_KEYPRESS)
        elif flag in (FLAG_MOUSEPRESS, FLAG_MOUSERELEASE):
            button = {1: 1, 2: 2, 4: 3}.get(key)
            if button is None:
                raise InputEmulationError(f"Unsupported native mouse button: {key!r}")
            self._dispatch(DriverCommand.MOUSE_BUTTON, button, int(flag == FLAG_MOUSEPRESS))
        elif flag in (FLAG_CLICK_LEFT, FLAG_CLICK_RIGHT):
            button = 1 if flag == FLAG_CLICK_LEFT else 2
            self._dispatch(DriverCommand.MOUSE_BUTTON, button, 1)
            try:
                self._wait(0.035)
            finally:
                self._dispatch(DriverCommand.MOUSE_BUTTON, button, 0)
        else:
            raise InputEmulationError(f"Unsupported native input flag: {flag}")
