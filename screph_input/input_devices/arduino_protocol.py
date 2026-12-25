"""Serial transport adapter for the Arduino input firmware."""
from __future__ import annotations

import logging
import struct
from .serial_transport import available_ports, serial_connection, serial_port_identity
from .relative_input import RelativeInputEmulator
from .errors import InputEmulationError
from .motion import (
    _clamp_int16,
)
from .protocol import (
    PREAMBLE,
    FLAG_KEYRELEASE,
    FLAG_MOUSERELEASE,
)

logger = logging.getLogger("ArduinoSerialInput")
class ArduinoInputEmulator(RelativeInputEmulator):
    """Arduino serial adapter selected for the host OS, independent of Qt."""

    def __init__(self):
        super().__init__()
        self.serial = None
        self.port_name = ""
        self.baud_rate = 115200

    def initialize(self) -> bool:
        self._check_cancelled()
        settings = self._settings()
        port_name = str(settings.get("port", "")).strip()
        if not port_name:
            raise InputEmulationError("Arduino serial port is not configured")
        if serial_port_identity(port_name) not in {serial_port_identity(info["port"]) for info in available_ports()}:
            raise InputEmulationError(f"Configured serial port is unavailable: {port_name!r}")
        self.baud_rate = int(settings.get("baud_rate", 115200) or 115200)
        if self.baud_rate != 115200:
            raise InputEmulationError(
                f"Arduino sketch expects 115200 baud, got {self.baud_rate}"
            )
        self._apply_runtime_settings(settings)

        if self.serial is not None and self.serial.is_open:
            if serial_port_identity(self.port_name) == serial_port_identity(port_name):
                return True
            self.cleanup()

        serial = serial_connection(port_name)
        try:
            serial.open()
        except Exception as exc:
            raise InputEmulationError(f"Cannot open configured serial port {port_name}: {exc}") from exc
        self.serial = serial
        self.port_name = port_name
        try:
            self._load_mouse_tracks()
            self.refresh_windows_mouse_tuning(log_warnings=True)
            self._wait(2.0)
        except Exception:
            serial.close()
            self.serial = None
            self.port_name = ""
            raise
        logger.info("Arduino input emulator initialized on %s", port_name)
        return True

    def cleanup(self) -> None:
        release_error: Exception | None = None
        serial = self.serial
        if serial is not None and serial.is_open:
            try:
                self.stop_input()
            except Exception as exc:
                release_error = exc
                logger.exception("Failed to release Arduino HID state during cleanup")
            finally:
                serial.close()
        elif self._pressed_keys or self._pressed_mouse_buttons:
            release_error = InputEmulationError(
                "Cannot release held Arduino input during cleanup because the serial "
                f"port is closed: keys={sorted(self._pressed_keys)}, "
                f"mouse_buttons={sorted(self._pressed_mouse_buttons)}"
            )
        self.serial = None
        self.port_name = ""
        if release_error is not None:
            raise InputEmulationError(
                f"Arduino port was closed, but held input could not be released: "
                f"{release_error}"
            ) from release_error

    def stop_input(self) -> bool:
        if not self._pressed_keys and not self._pressed_mouse_buttons:
            return True
        if self.serial is None or not self.serial.is_open:
            raise InputEmulationError(
                "Cannot release held Arduino input because the serial port is closed: "
                f"keys={sorted(self._pressed_keys)}, "
                f"mouse_buttons={sorted(self._pressed_mouse_buttons)}"
            )

        failures: list[str] = []
        for key_code in sorted(self._pressed_keys):
            try:
                self._send_command(FLAG_KEYRELEASE, key=key_code)
                self._pressed_keys.discard(key_code)
            except Exception as exc:
                failures.append(f"key {key_code}: {exc}")
        for button_code in sorted(self._pressed_mouse_buttons):
            try:
                self._send_command(FLAG_MOUSERELEASE, key=button_code)
                self._pressed_mouse_buttons.discard(button_code)
            except Exception as exc:
                failures.append(f"mouse button {button_code}: {exc}")
        if failures:
            raise InputEmulationError(
                "Failed to release held Arduino input: " + "; ".join(failures)
            )
        return True

    def _send_command(
        self,
        flag: int,
        x: int = 0,
        y: int = 0,
        key: int = 0,
        modifier: int = 0,
    ) -> None:
        if flag not in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE):
            self._check_cancelled()
        if self.serial is None or not self.serial.is_open:
            raise InputEmulationError("Arduino serial port is not open")
        packet = struct.pack(
            "<BBhhHH",
            PREAMBLE,
            flag,
            _clamp_int16(x),
            _clamp_int16(y),
            int(key) & 0xFFFF,
            int(modifier) & 0xFFFF,
        )
        try:
            self.serial.write(packet)
        except InputEmulationError:
            raise
        except Exception as exc:
            raise InputEmulationError(f"Serial command outcome is uncertain on {self.port_name}: {exc}") from exc
