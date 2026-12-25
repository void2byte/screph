"""Internal settings resolver for the unified input API.

Settings are captured for a complete action. The code author does not need to
choose or construct a transport. Explicit overrides are reserved for setup/labs.
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import logging
import sys
import threading
from typing import Any

from screph_input.settings import INPUT_CONNECTION_MODES, load_input_emulation_settings
from screph_input.timeout_profile import effective_settings
from screph_input.backend_selection import apply_process_backend
from screph_input.backend_profiles import gui_input_backend_supported
from .errors import InputEmulationError

logger = logging.getLogger(__name__)


class InputEmulatorWrapper:
    """Own lazily created implementations and pin settings during each action."""

    def __init__(self, *, hid_backend=None, serial_backend=None, faker_input_backend=None,
                 uinput_backend=None, vhf_backend=None, ps2_filter_backend=None):
        self._backends = {"hid": hid_backend, "serial": serial_backend, "faker_input": faker_input_backend,
                          "uinput": uinput_backend, "vhf": vhf_backend, "ps2_filter": ps2_filter_backend}
        self._mode_override: str | None = None
        self._active_mode: str | None = None
        self._lock = threading.RLock()
        self._action_settings: dict | None = None
        self._cleanup_pending_modes: set[str] = set()

    def _finish_pending_cleanup(self):
        failures = []
        for mode in tuple(self._cleanup_pending_modes):
            try:
                self._backends[mode].cleanup()
            except Exception as exc:
                failures.append(f"{mode}: {exc}")
            else:
                self._cleanup_pending_modes.remove(mode)
                if self._active_mode == mode:
                    self._active_mode = None
        if failures:
            raise InputEmulationError("Previous input cleanup is still pending: " + "; ".join(failures))

    @staticmethod
    def _normalize_mode(mode: str) -> str:
        normalized = str(mode).strip().lower()
        if normalized not in INPUT_CONNECTION_MODES:
            raise InputEmulationError(f"Unsupported input connection mode: {mode!r}")
        return normalized

    def current_connection_mode(self) -> str:
        with self._lock:
            if self._action_settings is not None:
                return self._action_settings["connection_mode"]
            if self._mode_override is not None:
                return self._mode_override
            return self._normalize_mode(
                apply_process_backend(load_input_emulation_settings(allow_missing=True))["connection_mode"])

    def set_connection_mode(self, mode: str) -> None:
        normalized = self._normalize_mode(mode)
        with self._lock:
            if self._action_settings is not None:
                raise InputEmulationError("Cannot change input implementation during an action")
            self._finish_pending_cleanup()
            if self._active_mode is not None and self._active_mode != normalized:
                self._cleanup_pending_modes.add(self._active_mode)
                self._finish_pending_cleanup()
                self._active_mode = None
            self._mode_override = normalized

    def clear_connection_mode_override(self) -> None:
        with self._lock:
            if self._action_settings is not None:
                raise InputEmulationError("Cannot change input implementation during an action")
            self._mode_override = None

    @contextmanager
    def action(self, cancel_event: threading.Event):
        """Use one settings snapshot for validation, preflight and input events."""
        with self._lock:
            if self._action_settings is not None:
                raise InputEmulationError("Input actions cannot be nested")
            settings = effective_settings(apply_process_backend(load_input_emulation_settings(allow_missing=False)))
            settings["connection_mode"] = self._normalize_mode(self._mode_override or settings["connection_mode"])
            self._action_settings = settings
            try:
                backend = self._selected_backend()
                backend.configure(settings, cancel_event=cancel_event)
                yield backend, dict(settings)
            finally:
                self._action_settings = None

    def _backend_for_mode(self, mode: str):
        backend = self._backends.get(mode)
        if backend is None:
            if mode == "hid":
                from .hid_protocol import ArduinoHidInputEmulator
                backend = ArduinoHidInputEmulator()
            elif mode == "serial":
                from .arduino_protocol import ArduinoInputEmulator
                backend = ArduinoInputEmulator()
            elif mode == "faker_input":
                from .faker_input import FakerInputInputEmulator
                backend = FakerInputInputEmulator()
            elif mode == "uinput":
                from .uinput_protocol import UinputInputEmulator
                backend = UinputInputEmulator()
            elif mode in {"vhf", "ps2_filter"}:
                from .native_driver import NativeDriverInputEmulator
                backend = NativeDriverInputEmulator(mode)
            else:
                raise InputEmulationError(f"Unsupported input connection mode: {mode!r}")
            self._backends[mode] = backend
        return backend

    def _selected_backend(self):
        with self._lock:
            self._finish_pending_cleanup()
            mode = self.current_connection_mode()
            if not gui_input_backend_supported(mode):
                raise InputEmulationError(f"Selected input backend {mode!r} is unsupported on {sys.platform}")
            if sys.platform.startswith("linux"):
                from .linux_desktop import require_x11_session
                require_x11_session()
            if self._active_mode is not None and self._active_mode != mode:
                self._cleanup_pending_modes.add(self._active_mode)
                self._finish_pending_cleanup()
            backend = self._backend_for_mode(mode)
            self._active_mode = mode
            return backend

    def initialize(self) -> bool:
        with self._lock:
            return self._selected_backend().initialize()

    def prepare_connection_mode(self, mode: str | None = None):
        """Explicit setup entry point used by the settings menu/laboratory."""
        with self._lock:
            if mode is not None:
                self.set_connection_mode(mode)
            prepare = getattr(self._selected_backend(), "prepare", None)
            return prepare() if callable(prepare) else None

    def cleanup(self) -> None:
        failures = []
        with self._lock:
            for mode, backend in self._backends.items():
                if backend is None:
                    continue
                try:
                    backend.cleanup()
                except Exception as exc:
                    self._cleanup_pending_modes.add(mode)
                    failures.append(f"{mode}: {exc}")
                else:
                    self._cleanup_pending_modes.discard(mode)
                    if self._active_mode == mode:
                        self._active_mode = None
        if failures:
            raise InputEmulationError("Failed to release input implementations: " + "; ".join(failures))

    def release_for_emergency(self) -> dict:
        """Release only the already selected implementation; never reopen it."""
        with self._lock:
            mode = self._active_mode
            backend = self._backends.get(mode)
            if backend is None:
                return {"status": "not_open", "backend": mode or "none"}
            backend.stop_input()
            return {"status": "sent_unconfirmed" if mode == "serial" else "confirmed", "backend": mode}

    def enter_bootloader(self) -> None:
        with self._lock:
            self._selected_backend().enter_bootloader()
            self._active_mode = None

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._selected_backend(), name)


input_emulator = InputEmulatorWrapper()


def _cleanup_input_emulator_at_exit() -> None:
    try:
        input_emulator.cleanup()
    except Exception:
        logger.exception("Failed to release input at process exit")


atexit.register(_cleanup_input_emulator_at_exit)

__all__ = ["InputEmulatorWrapper", "InputEmulationError", "input_emulator"]
