"""Arduino Leonardo input emulator backed by the vendor-HID bridge."""

from __future__ import annotations

import logging
import sys

from .relative_input import RelativeInputEmulator
from .errors import InputEmulationError
from .protocol import FLAG_KEYRELEASE, FLAG_MOUSERELEASE, HID_REPORT_MAX_MOVE_STEP
from .motion import _clamp_int16
from .hid_transport import (
    COMMAND_RELEASE_ALL,
    HidCommandTransport,
    HidDeviceSelector,
    HidTransportError,
    enumerate_hid_control_devices,
)

logger = logging.getLogger("ArduinoHidProtocol")


class ArduinoHidInputEmulator(RelativeInputEmulator):
    """Input emulator using the Leonardo composite HID control bridge."""

    def __init__(self) -> None:
        super().__init__()
        self.transport: HidCommandTransport | None = None
        self._selector_signature: tuple[int, int, int, int, str, int, int, str] | None = None
        self._release_recovery_only = False

    @property
    def free_move_max_step(self) -> int:
        """Only widen free movement on a negotiated, unscaled pointer."""
        link = self.transport
        if link is None or not link.is_open or self._pressed_mouse_buttons:
            return HID_REPORT_MAX_MOVE_STEP
        if sys.platform == 'win32':
            tuning = self._windows_mouse_tuning
            if tuning is None or not tuning.safe_for_direct_relative_arduino:
                return HID_REPORT_MAX_MOVE_STEP
        return link.move_limit

    def initialize(self) -> bool:
        if self._release_recovery_only:
            raise InputEmulationError('Release recovery cannot become an ordinary input session')
        self._check_cancelled()
        if self.transport is not None and self.transport.is_closing:
            raise InputEmulationError("Previous Arduino HID cleanup is still pending")
        settings = self._settings()
        selector = HidDeviceSelector.from_settings(settings)
        self._apply_runtime_settings(settings)
        if self.transport is not None and self.transport.is_open:
            if self._selector_signature == selector.signature:
                from screph_input.timeout_profile import effective_multiplier
                self.transport.ack_timeout_multiplier = float(effective_multiplier(
                    settings.get('ack_timeout_multiplier', 1.0)))
                return True
            self.cleanup()

        transport = HidCommandTransport(selector, ack_timeout_multiplier=settings.get('ack_timeout_multiplier', 1.0))
        self.transport = transport
        try:
            transport.open()
            self._selector_signature = selector.signature
            self._load_mouse_tracks()
            self.refresh_windows_mouse_tuning(log_warnings=True)
        except Exception as exc:
            try:
                transport.close(send_release=False)
            except Exception as cleanup_error:
                raise InputEmulationError(
                    f"Cannot initialize Arduino HID bridge: {exc}; cleanup failed: {cleanup_error}"
                ) from exc
            self.transport = None
            self._selector_signature = None
            if isinstance(exc, InputEmulationError):
                raise
            raise InputEmulationError(
                f"Cannot initialize Arduino HID bridge: {exc}"
            ) from exc
        logger.info(
            "Arduino HID input emulator initialized: VID=%04X PID=%04X usage=%04X:%04X",
            selector.vendor_id,
            selector.product_id,
            selector.usage_page,
            selector.usage,
        )
        return True

    def open_release_recovery(self, expected_device) -> None:
        """Safety cleanup connection: no normal input ticket, tracks or UI."""
        if self.transport is not None:
            raise InputEmulationError('An existing transport must be drained by its original owner')
        settings = self._settings()
        selector = HidDeviceSelector.from_settings(settings)
        if list(selector.signature) != expected_device['selector']:
            raise InputEmulationError('Release recovery selector changed')
        self._release_recovery_only = True
        transport = HidCommandTransport(selector,
            ack_timeout_multiplier=settings.get('ack_timeout_multiplier', 1.0),
            release_only=True, expected_path_hex=expected_device['device_path_hex'])
        self.transport = transport
        try:
            transport.open()
            self._selector_signature = selector.signature
        except BaseException:
            # HELLO/heartbeat have no held state; retain failed native disposal.
            transport.close(send_release=False)
            self.transport = None
            raise

    def cleanup(self) -> None:
        transport = self.transport
        if transport is not None:
            transport.close(send_release=bool(self._selector_signature is not None
                or self._pressed_keys or self._pressed_mouse_buttons))
        self.transport = None
        self._selector_signature = None
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()

    def stop_input(self) -> bool:
        transport = self.transport
        if transport is None or not transport.is_open:
            if self._pressed_keys or self._pressed_mouse_buttons:
                raise InputEmulationError(
                    "Cannot release held Arduino HID input because the device is closed"
                )
            return True
        try:
            transport.send_command(COMMAND_RELEASE_ALL)
        except HidTransportError as exc:
            raise InputEmulationError(str(exc)) from exc
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()
        return True

    def enter_bootloader(self) -> None:
        self.initialize()
        transport = self.transport
        if transport is None:
            raise InputEmulationError("Arduino HID device is not open")
        try:
            transport.enter_bootloader()
        except HidTransportError as exc:
            raise InputEmulationError(str(exc)) from exc
        else:
            self.transport = None
            self._selector_signature = None
            self._pressed_keys.clear()
            self._pressed_mouse_buttons.clear()

    def _send_command(
        self,
        flag: int,
        x: int = 0,
        y: int = 0,
        key: int = 0,
        modifier: int = 0,
    ) -> None:
        if flag not in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE):
            # The transport runs the full dispatch check immediately before
            # its write; a second native probe here doubled its cost per report.
            self._checkpoint()
        transport = self.transport
        if transport is None or not transport.is_open:
            raise InputEmulationError("Arduino HID device is not open")
        try:
            transport.send_command(
                flag,
                x=_clamp_int16(x),
                y=_clamp_int16(y),
                key=int(key) & 0xFFFF,
                modifier=int(modifier) & 0xFFFF,
            )
        except HidTransportError as exc:
            raise InputEmulationError(str(exc)) from exc

    @staticmethod
    def available_devices(vendor_id: int = 0, product_id: int = 0) -> list[dict]:
        try:
            return enumerate_hid_control_devices(vendor_id, product_id)
        except HidTransportError as exc:
            raise InputEmulationError(str(exc)) from exc


__all__ = ["ArduinoHidInputEmulator"]
