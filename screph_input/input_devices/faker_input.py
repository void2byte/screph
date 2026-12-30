"""FakerInput transport adapter behind the unified input interface."""

from __future__ import annotations

import logging
import time
from typing import Any
from .desktop import mouse_button_held
from .capabilities import InputCapabilities

from screph_input.windows_native.faker_input import (
    FakerInputDeploymentManager,
    FakerInputInstallResult,
)
from screph_input.windows_native.faker_input_transport import FakerInputError, FakerInputProbe, FakerInputTransport
from .relative_input import RelativeInputEmulator
from .errors import InputEmulationError
from .protocol import (
    DIRECT_MOVE_MAX_STEP,
    FLAG_CLICK_LEFT,
    FLAG_CLICK_RIGHT,
    FLAG_KEYPRESS,
    FLAG_KEYRELEASE,
    FLAG_MOUSEPRESS,
    FLAG_MOUSERELEASE,
    FLAG_MOVE,
    FLAG_SCROLL,
)


logger = logging.getLogger("FakerInputProtocol")
_BUTTON_RELEASE_SETTLE_S = 0.1
_BUTTON_RELEASE_POLL_S = 0.005


class FakerInputInputEmulator(RelativeInputEmulator):
    """Expose FakerInput through the existing input-emulator public API."""

    capabilities = InputCapabilities(horizontal_scroll=True, mouse_buttons=("left", "right", "middle", "x1", "x2"))
    free_move_max_step = DIRECT_MOVE_MAX_STEP

    @staticmethod
    def _hid_mouse_button(button: int | str) -> int:
        if isinstance(button, str):
            normalized = button.strip().lower()
            return 1 << FakerInputInputEmulator.capabilities.mouse_buttons.index(
                FakerInputInputEmulator.capabilities.require_button(normalized)
            )
        if button not in range(5):
            raise InputEmulationError(f"Unsupported mouse button: {button!r}")
        return 1 << button

    def __init__(
        self,
        *,
        transport: FakerInputTransport | None = None,
        deployment: FakerInputDeploymentManager | None = None,
    ) -> None:
        super().__init__()
        self.transport = transport or FakerInputTransport()
        self.deployment = deployment or FakerInputDeploymentManager()
        self._cleanup_pending = False

    def probe(self) -> FakerInputProbe:
        return self.transport.probe()

    def prepare(self) -> FakerInputInstallResult:
        """Install the bundled signed driver if the selected mode needs it."""

        if self._cleanup_pending:
            raise InputEmulationError("FakerInput cleanup is still pending")
        self.transport.require_cleanup_complete()
        try:
            result = self.deployment.install_if_needed()
        except FakerInputError as exc:
            error = InputEmulationError(str(exc))
            if getattr(exc, "cleanup_owner", None) is not None:
                self._cleanup_pending = True
                error.cleanup_owner = self
                error.cleanup_error = exc
            raise error from exc
        if not result.ready:
            raise InputEmulationError(result.detail)
        return result

    def initialize(self) -> bool:
        self._check_cancelled()
        if self._cleanup_pending:
            raise InputEmulationError("FakerInput cleanup is still pending")
        self.transport.require_cleanup_complete()
        settings = self._settings()
        self._apply_runtime_settings(settings)
        if self.transport.is_open:
            return True
        try:
            probe = self.deployment.probe()
            if not probe.ready:
                raise InputEmulationError("FakerInput is not ready; complete driver setup in Input Emulation settings")
            self.transport.open()
            self._load_mouse_tracks()
            self.refresh_windows_mouse_tuning(log_warnings=True)
        except Exception as exc:
            try:
                self.cleanup()
            except Exception as cleanup_error:
                exc.cleanup_owner = self
                exc.cleanup_error = cleanup_error
                exc.add_note("FakerInput initialization cleanup remains pending; retry cleanup_owner.cleanup().")
            if isinstance(exc, InputEmulationError):
                raise
            error = InputEmulationError(f"Cannot initialize FakerInput: {exc}")
            if self._cleanup_pending:
                error.cleanup_owner = self
                error.cleanup_error = getattr(exc, "cleanup_error", None)
            raise error from exc
        logger.info("Signed FakerInput Virtual HID emulator initialized")
        return True

    def cleanup(self) -> None:
        self._cleanup_pending = True
        errors = []
        try:
            self.transport.close(send_release=True)
        except Exception as error:
            errors.append(error)
        try:
            self.deployment.cleanup()
        except Exception as error:
            errors.append(error)
        if errors:
            error = InputEmulationError("FakerInput cleanup failed: " + "; ".join(map(str, errors)))
            error.cleanup_owner = self
            raise error from errors[0]
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()
        self._cleanup_pending = False

    def stop_input(self) -> bool:
        if self._cleanup_pending:
            raise InputEmulationError("FakerInput cleanup is still pending")
        if not self.transport.is_open:
            if self._pressed_keys or self._pressed_mouse_buttons:
                raise InputEmulationError(
                    "Cannot release held FakerInput state because Virtual HID is closed"
                )
            return True
        try:
            self.transport.release_all()
        except FakerInputError as exc:
            raise InputEmulationError(str(exc)) from exc
        self._pressed_keys.clear()
        self._pressed_mouse_buttons.clear()
        return True

    def enter_bootloader(self) -> None:
        raise InputEmulationError("Virtual HID mode has no Arduino bootloader")

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool:
        self.initialize()
        try:
            self.transport.scroll(int(vertical), int(horizontal))
        except FakerInputError as exc:
            raise InputEmulationError(str(exc)) from exc
        return True

    def _send_command(
        self,
        flag: int,
        x: int = 0,
        y: int = 0,
        key: int = 0,
        modifier: int = 0,
    ) -> None:
        del modifier
        self._check_transport_command(flag)
        if not self.transport.is_open:
            raise InputEmulationError("FakerInput Virtual HID is not open")
        try:
            if flag == FLAG_MOVE:
                self.transport.move_relative(int(x), int(y))
            elif flag == FLAG_CLICK_LEFT:
                self._tap_button("left")
            elif flag == FLAG_CLICK_RIGHT:
                self._tap_button("right")
            elif flag == FLAG_SCROLL:
                self.transport.scroll(int(y), int(x))
            elif flag == FLAG_KEYPRESS:
                self.transport.key_down(int(key))
            elif flag == FLAG_KEYRELEASE:
                self.transport.key_up(int(key))
            elif flag == FLAG_MOUSEPRESS:
                self.transport.mouse_button(int(key), True)
            elif flag == FLAG_MOUSERELEASE:
                self._release_button(int(key))
            else:
                raise FakerInputError(f"Unsupported input command flag: {flag}")
        except FakerInputError as exc:
            raise InputEmulationError(str(exc)) from exc

    def _tap_button(self, button: str) -> None:
        mask = self._hid_mouse_button(button)
        self._pressed_mouse_buttons.add(mask)
        try:
            self.transport.mouse_button(button, True)
            self._wait(0.035)
        finally:
            self.mouse_release(button)

    def _release_button(self, mask: int) -> None:
        button = self.capabilities.mouse_buttons[mask.bit_length() - 1]
        for attempt in range(2):
            self.transport.mouse_button(mask, False)
            deadline = time.monotonic() + _BUTTON_RELEASE_SETTLE_S
            while mouse_button_held(button):
                if time.monotonic() >= deadline:
                    break
                time.sleep(_BUTTON_RELEASE_POLL_S)
            else:
                return
            if attempt == 0:
                logger.warning("FakerInput %s button still down; sending one release report again", button)
        raise InputEmulationError(f"FakerInput {button} button still down after two release reports")

    def available_devices(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        probe = self.transport.probe()
        if not probe.ready:
            return []
        return [
            {
                "path": probe.device_path,
                "product_string": "FakerInput Device",
                "manufacturer_string": "Ryodigi Solutions LLC",
            }
        ]


__all__ = ["FakerInputInputEmulator"]
