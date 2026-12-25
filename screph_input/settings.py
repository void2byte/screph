"""Local settings and resource paths for the Screph Input Emulation Library.

The input settings menu chooses the implementation behind the unified API.
Wrapper overrides are internal setup/laboratory tools. This local store is not an automatic configuration
delivery contract for every generated program.
"""

from __future__ import annotations

import json
import math
import os
import time
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .paths import legacy_runtime_file, resource_dir, runtime_file
from .settings_specs import (
    ACK_TIMEOUT_SPEC,
    ALL_SPECS,
    CLICK_HOLD_SPEC,
    InputSettingValidationError,
    MOUSE_TRACKS_FILE_SPEC,
    REPLAY_TIMEOUT_SPEC,
    SAFETY_STARTUP_SPEC,
    SECTION,
    TYPING_SPECS,
)

from .backend_profiles import (
    GUI_INPUT_BACKEND_FAKER_INPUT,
    GUI_INPUT_BACKEND_HID,
    GUI_INPUT_BACKEND_IDS,
    GUI_INPUT_BACKEND_SERIAL,
    GUI_INPUT_BACKEND_UINPUT,
)

_TRACKS_SPEC = MOUSE_TRACKS_FILE_SPEC
SETTINGS_FILE_NAME = "input_emulation_settings.json"

# The host program may journal every settings write. The provider returns an
# object with ``track_write(section, before, after, *, apply_boundaries)`` used
# as a context manager around the file replacement; without a provider the
# write is not journaled.
_HISTORY_PROVIDER = None


def register_settings_history(provider) -> None:
    """Install (or clear with ``None``) the host's settings-history provider."""
    global _HISTORY_PROVIDER
    _HISTORY_PROVIDER = provider


@contextmanager
def _no_history(*_args, **_kwargs):
    yield


class _NoHistory:
    track_write = staticmethod(_no_history)


ALL_MONITORS_ID = "all"
# Duration multiplier: speed +40% means dividing the original duration by 1.4.
DEFAULT_MOUSE_MOVE_DURATION = 1.0 / 1.4
ARDUINO_CONNECTION_MODE_HID = GUI_INPUT_BACKEND_HID
ARDUINO_CONNECTION_MODE_SERIAL = GUI_INPUT_BACKEND_SERIAL
INPUT_CONNECTION_MODE_FAKER_INPUT = GUI_INPUT_BACKEND_FAKER_INPUT
INPUT_CONNECTION_MODE_UINPUT = GUI_INPUT_BACKEND_UINPUT
INPUT_CONNECTION_MODES = GUI_INPUT_BACKEND_IDS
ARDUINO_USB_PROFILE_COMPATIBLE = "compatible"
ARDUINO_USB_PROFILE_HID_ONLY = "hid_only"
ARDUINO_USB_PROFILE_INPUT_ONLY = "input_only"
ARDUINO_USB_PROFILES = frozenset(
    {
        ARDUINO_USB_PROFILE_COMPATIBLE,
        ARDUINO_USB_PROFILE_HID_ONLY,
        ARDUINO_USB_PROFILE_INPUT_ONLY,
    }
)

# The bundled development firmware is built for an original Leonardo. Products
# distributed with custom USB identifiers must override these values with a VID
# and PID they are authorized to use.
DEFAULT_HID_VENDOR_ID = 0x2341
DEFAULT_HID_PRODUCT_ID = 0x8036
DEFAULT_HID_USAGE_PAGE = 0xFF60
DEFAULT_HID_USAGE = 0x0061
PRIVATE_TEST_HID_VENDOR_ID = 0x1209
PRIVATE_TEST_HID_PRODUCT_ID = 0x0002


def arduino_usb_profile_settings(profile: str) -> dict:
    """Return transport and firmware settings for a tested USB profile."""

    normalized = str(profile).strip().lower()
    arduino_dir = resource_dir() / "arduino"
    if normalized == ARDUINO_USB_PROFILE_COMPATIBLE:
        return {
            "usb_profile": normalized,
            "hid_vendor_id": DEFAULT_HID_VENDOR_ID,
            "hid_product_id": DEFAULT_HID_PRODUCT_ID,
            "hid_usage_page": DEFAULT_HID_USAGE_PAGE,
            "hid_usage": DEFAULT_HID_USAGE,
            "hid_interface_number": 3,
            "hid_control_report_id": 0,
            "hid_control_method": "interrupt",
            "hex_file_path": os.fspath(arduino_dir / "leonardo_hid_bridge.ino.hex"),
        }
    if normalized == ARDUINO_USB_PROFILE_HID_ONLY:
        return {
            "usb_profile": normalized,
            "hid_vendor_id": PRIVATE_TEST_HID_VENDOR_ID,
            "hid_product_id": PRIVATE_TEST_HID_PRODUCT_ID,
            "hid_usage_page": DEFAULT_HID_USAGE_PAGE,
            "hid_usage": DEFAULT_HID_USAGE,
            "hid_interface_number": 1,
            "hid_control_report_id": 0,
            "hid_control_method": "interrupt",
            "hex_file_path": os.fspath(arduino_dir / "leonardo_hid_only.ino.hex"),
        }
    if normalized == ARDUINO_USB_PROFILE_INPUT_ONLY:
        return {
            "usb_profile": normalized,
            "hid_vendor_id": PRIVATE_TEST_HID_VENDOR_ID,
            "hid_product_id": PRIVATE_TEST_HID_PRODUCT_ID,
            "hid_usage_page": 0x0001,
            "hid_usage": 0x0006,
            "hid_interface_number": 0,
            "hid_control_report_id": 3,
            "hid_control_method": "feature",
            "hex_file_path": os.fspath(arduino_dir / "leonardo_input_only.ino.hex"),
        }
    raise InputEmulationSettingsError(f"Unsupported Arduino usb_profile: {profile!r}")


class InputEmulationSettingsError(RuntimeError):
    """Raised when input emulation settings cannot be read or written."""


def settings_file_path() -> Path:
    """The settings file: the library's own, or the one written before the library
    existed while the new one does not exist yet (reads and writes use the same file)."""
    path = runtime_file(SETTINGS_FILE_NAME)
    if not path.exists():
        legacy = legacy_runtime_file(SETTINGS_FILE_NAME)
        if legacy.exists():
            return legacy
    return path


def default_input_emulation_settings() -> dict:
    settings = {
        "connection_mode": ARDUINO_CONNECTION_MODE_HID,
        "port": "",
        "active_monitor": ALL_MONITORS_ID,
        "baud_rate": 115200,
        "hid_vendor_id": DEFAULT_HID_VENDOR_ID,
        "hid_product_id": DEFAULT_HID_PRODUCT_ID,
        "hid_usage_page": DEFAULT_HID_USAGE_PAGE,
        "hid_usage": DEFAULT_HID_USAGE,
        "hid_interface_number": 3,
        "hid_control_report_id": 0,
        "hid_control_method": "interrupt",
        "hid_serial_number": "",
        "typing_speed": 1.0,
        "mouse_move_duration": DEFAULT_MOUSE_MOVE_DURATION,
        "replay_timeout_multiplier": REPLAY_TIMEOUT_SPEC.default_value(),
        "ack_timeout_multiplier": ACK_TIMEOUT_SPEC.default_value(),
        "safety_startup_timeout_s": SAFETY_STARTUP_SPEC.default_value(),
        "click_hold_s": CLICK_HOLD_SPEC.default_value(),
        "mouse_tracks_file": _TRACKS_SPEC.default_value(),
        "avrdude_path": os.fspath(resource_dir() / "arduino" / "avrdude" / "avrdude.exe"),
        "hex_file_path": os.fspath(
            resource_dir() / "arduino" / "leonardo_hid_bridge.ino.hex"
        ),
        "serial_hex_file_path": os.fspath(
            resource_dir() / "arduino" / "leonardo_input_emulate.ino.hex"
        ),
        "hid_hex_file_path": os.fspath(
            resource_dir() / "arduino" / "leonardo_hid_bridge.ino.hex"
        ),
        "hid_only_hex_file_path": os.fspath(
            resource_dir() / "arduino" / "leonardo_hid_only.ino.hex"
        ),
        "input_only_hex_file_path": os.fspath(
            resource_dir() / "arduino" / "leonardo_input_only.ino.hex"
        ),
    }
    settings.update(arduino_usb_profile_settings(ARDUINO_USB_PROFILE_COMPATIBLE))
    settings.update({spec.key.split(".", 1)[1]: spec.default_value() for spec in TYPING_SPECS})
    return settings


def load_input_emulation_settings(*, allow_missing: bool) -> dict:
    path = settings_file_path()
    if not path.exists():
        if allow_missing:
            return default_input_emulation_settings()
        raise InputEmulationSettingsError(
            f"Arduino settings file is missing: {path}. "
            "Open input emulation settings, choose the Arduino connection mode, "
            "and save."
        )

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InputEmulationSettingsError(
            f"Cannot read Arduino settings file: {path}: {exc}"
        ) from exc

    section = data.get("INPUT_EMULATION") if isinstance(data, dict) else None
    if not isinstance(section, dict):
        raise InputEmulationSettingsError(
            f"Settings file has no INPUT_EMULATION object: {path}"
        )

    settings = default_input_emulation_settings()
    stored_profile = section.get("usb_profile")
    if stored_profile is not None:
        settings.update(arduino_usb_profile_settings(str(stored_profile)))
    settings.update(section)
    _migrate_legacy_serial_defaults(settings, section)
    _validate_input_emulation_settings(settings)
    if "mouse_move_duration" in section:
        # Older stores materialized the original-speed or 1.3x library default.
        # A saved default follows the library. An explicit override keeps its value.
        saved_defaults = (
            (data["mouse_move_duration_default"],)
            if "mouse_move_duration_default" in data
            else (1.0, 1.0 / 1.3)
        )
        if float(settings["mouse_move_duration"]) in saved_defaults:
            settings["mouse_move_duration"] = DEFAULT_MOUSE_MOVE_DURATION
    return settings


def save_input_emulation_settings(input_settings: dict, *, history=None) -> None:
    with _settings_write_lock():
        _save_input_emulation_settings(input_settings, history=history)


@contextmanager
def _settings_write_lock():
    # Reuse the existing OS-handle advisory lock. Readers observe the atomic
    # replacement; all owner writers serialize without a GUI-thread wait.
    path = settings_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = _SettingsFileLock(path.with_suffix(path.suffix + ".lock"))
        lock.acquire()
    except (OSError, ValueError, RuntimeError) as exc:
        raise InputEmulationSettingsError("Input settings store is busy or unavailable") from exc
    try:
        yield
    finally:
        lock.release()


class _SettingsFileLock:
    """OS-level advisory lock on a sidecar file; writers of one store serialize across processes."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle = None

    def acquire(self) -> None:
        """Take the lock now or fail: a busy store is reported, never waited for."""
        handle = open(self._path, "a+b")
        try:
            _lock_handle(handle)
        except OSError:
            handle.close()
            raise
        self._handle = handle

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            _unlock_handle(handle)
        finally:
            handle.close()
        # Leave no empty sidecar behind: other lock owners of the same path
        # refuse a file they did not write.
        try:
            if self._path.stat().st_size == 0:
                self._path.unlink()
        except OSError:
            pass


if os.name == "nt":
    import msvcrt

    def _lock_handle(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock_handle(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_handle(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_handle(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def update_input_emulation_settings(transform, *, history=None) -> dict:
    """Validate a fresh snapshot and atomically publish an owner transformation."""
    with _settings_write_lock():
        current = load_input_emulation_settings(allow_missing=True)
        candidate = transform(deepcopy(current))
        _save_input_emulation_settings(candidate, history=history)
        return load_input_emulation_settings(allow_missing=False)


def save_input_emulation_draft(draft: dict, baseline: dict, *, displayed_baseline=None, history=None) -> dict:
    """Merge only the user's changes; reject concurrent edits to that group."""
    displayed = baseline if displayed_baseline is None else displayed_baseline
    changed = {key: deepcopy(value) for key, value in draft.items()
               if key not in displayed or value != displayed[key]}
    profile_fields = set(arduino_usb_profile_settings(draft["usb_profile"]))
    if draft["usb_profile"] != displayed.get("usb_profile"):
        # A profile and its implied HID/firmware fields are one atomic edit.
        changed.update({key: deepcopy(draft[key]) for key in profile_fields})
        compared = set(changed) | profile_fields
    else:
        # get_config derives HID fields; unchanged profiles must preserve the
        # fresh owner's identifiers instead of treating derivation as user input.
        for key in profile_fields - {"hex_file_path", "usb_profile"}:
            changed.pop(key, None)
        compared = set(changed)
    def transform(current):
        for key in compared:
            if (key in current) != (key in baseline) or current.get(key) != baseline.get(key):
                raise InputEmulationSettingsError("input.settings.draft_conflict")
        current.update(changed)
        return current
    return update_input_emulation_settings(transform, history=history)


def _history_keys() -> frozenset:
    """Keys of the library's own settings contract: the stored defaults and the specs."""
    return frozenset(default_input_emulation_settings()) | frozenset(spec.key for spec in ALL_SPECS)


def _history_values(values):
    """Section values handed to the settings history: only the library's own keys,
    so a foreign field found in the file never reaches a journal."""
    known = _history_keys()
    return {SECTION + "." + key: deepcopy(value)
            for key, value in values.items() if key in known}


def _save_input_emulation_settings(input_settings: dict, *, history=None) -> None:
    if not isinstance(input_settings, dict):
        raise InputEmulationSettingsError(
            f"Input emulation settings must be an object, got {type(input_settings)!r}"
        )
    merged_settings = default_input_emulation_settings()
    stored_profile = input_settings.get("usb_profile")
    if stored_profile is not None:
        merged_settings.update(arduino_usb_profile_settings(str(stored_profile)))
    merged_settings.update(input_settings)
    _validate_input_emulation_settings(merged_settings)

    if history is not None:
        journal = history
    elif _HISTORY_PROVIDER is not None:
        journal = _HISTORY_PROVIDER()
    else:
        journal = _NoHistory()
    before = _history_values(load_input_emulation_settings(allow_missing=True))
    after = _history_values(merged_settings)

    path = settings_file_path()
    temp_path = path.with_suffix(path.suffix + ".tmp")
    payload = {"INPUT_EMULATION": input_settings}
    if "mouse_move_duration" in input_settings:
        payload["mouse_move_duration_default"] = DEFAULT_MOUSE_MOVE_DURATION
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with journal.track_write("input", before, after,
                                 apply_boundaries={key: "next_input_operation" for key in after}):
            temp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=4),
                encoding="utf-8",
            )
            os.replace(temp_path, path)
    except Exception as exc:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise InputEmulationSettingsError(
            f"Cannot save Arduino settings file: {path}: {exc}"
        ) from exc


def reset_input_emulation_settings_to_defaults(
    reason: object | None = None,
) -> tuple[dict, Path | None]:
    with _settings_write_lock():
        return _reset_input_emulation_settings_to_defaults(reason)


def _reset_input_emulation_settings_to_defaults(reason) -> tuple[dict, Path | None]:
    """Quarantine the current settings file and write fresh defaults."""
    path = settings_file_path()
    archived_path: Path | None = None
    if path.exists():
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        archived_path = _unique_quarantine_path(
            path.with_name(f"{path.name}.invalid-{timestamp}")
        )
        try:
            archived_path.parent.mkdir(parents=True, exist_ok=True)
            path.replace(archived_path)
        except Exception as exc:
            raise InputEmulationSettingsError(
                "Cannot quarantine invalid Arduino settings file: "
                f"{path} -> {archived_path}: {exc}"
            ) from exc

    defaults = default_input_emulation_settings()
    try:
        _save_input_emulation_settings(defaults)
    except Exception as exc:
        raise InputEmulationSettingsError(
            f"Cannot reset Arduino settings to defaults after {reason!r}: {exc}"
        ) from exc
    return defaults, archived_path


def _unique_quarantine_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.name}.{index}")
        if not candidate.exists():
            return candidate
    raise InputEmulationSettingsError(
        f"Cannot find a free quarantine path for Arduino settings: {path}"
    )


def _validate_input_emulation_settings(settings: dict) -> None:
    try:
        settings["mouse_tracks_file"] = _TRACKS_SPEC.validate(settings["mouse_tracks_file"])
        settings["replay_timeout_multiplier"] = REPLAY_TIMEOUT_SPEC.validate(settings["replay_timeout_multiplier"])
        settings["ack_timeout_multiplier"] = ACK_TIMEOUT_SPEC.validate(settings["ack_timeout_multiplier"])
        settings["safety_startup_timeout_s"] = SAFETY_STARTUP_SPEC.validate(settings["safety_startup_timeout_s"])
        settings["click_hold_s"] = CLICK_HOLD_SPEC.validate(settings["click_hold_s"])
        for spec in TYPING_SPECS:
            name = spec.key.split(".", 1)[1]
            settings[name] = spec.validate(settings[name])
    except InputSettingValidationError as exc:
        raise InputEmulationSettingsError(str(exc)) from exc
    connection_mode = str(settings.get("connection_mode", "")).strip().lower()
    if connection_mode not in INPUT_CONNECTION_MODES:
        raise InputEmulationSettingsError(
            f"Input connection_mode must be one of {sorted(INPUT_CONNECTION_MODES)}, "
            f"got {settings.get('connection_mode')!r}"
        )

    usb_profile = str(settings.get("usb_profile", "")).strip().lower()
    if usb_profile not in ARDUINO_USB_PROFILES:
        raise InputEmulationSettingsError(
            "Arduino usb_profile must be 'compatible', 'hid_only', or "
            f"'input_only', got {settings.get('usb_profile')!r}"
        )

    monitor_id = settings.get("active_monitor")
    if not isinstance(monitor_id, str) or not monitor_id.strip():
        raise InputEmulationSettingsError(
            "Arduino active_monitor must be a stable Qt screen name or 'all', "
            f"got {monitor_id!r}"
        )

    try:
        baud_rate = int(settings.get("baud_rate", 115200))
    except (TypeError, ValueError) as exc:
        raise InputEmulationSettingsError(
            f"Arduino baud_rate must be an integer, got {settings.get('baud_rate')!r}"
        ) from exc
    if baud_rate != 115200:
        raise InputEmulationSettingsError(
            f"Arduino sketch requires 115200 baud, got {baud_rate}"
        )

    for key in (
        "hid_vendor_id",
        "hid_product_id",
        "hid_usage_page",
        "hid_usage",
    ):
        raw_value = settings.get(key)
        try:
            value = int(raw_value, 0) if isinstance(raw_value, str) else int(raw_value)
        except (TypeError, ValueError) as exc:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be a 16-bit integer, got {raw_value!r}"
            ) from exc
        if not 0 <= value <= 0xFFFF:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be in range 0..65535, got {value}"
            )

    for key in ("hid_interface_number", "hid_control_report_id"):
        raw_value = settings.get(key)
        try:
            value = int(raw_value, 0) if isinstance(raw_value, str) else int(raw_value)
        except (TypeError, ValueError) as exc:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be an 8-bit integer, got {raw_value!r}"
            ) from exc
        if not 0 <= value <= 0xFF:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be in range 0..255, got {value}"
            )

    control_method = str(settings.get("hid_control_method", "")).strip().lower()
    if control_method not in {"interrupt", "feature"}:
        raise InputEmulationSettingsError(
            "Arduino hid_control_method must be 'interrupt' or 'feature', "
            f"got {settings.get('hid_control_method')!r}"
        )

    serial_number = settings.get("hid_serial_number", "")
    if not isinstance(serial_number, str):
        raise InputEmulationSettingsError(
            "Arduino hid_serial_number must be a string, " f"got {serial_number!r}"
        )

    for key in ("typing_speed", "mouse_move_duration"):
        try:
            factor = float(settings.get(key, 1.0))
        except (TypeError, ValueError) as exc:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be a positive number, got {settings.get(key)!r}"
            ) from exc
        if not math.isfinite(factor) or factor <= 0:
            raise InputEmulationSettingsError(
                f"Arduino {key} must be positive, got {factor}"
            )


def _migrate_legacy_serial_defaults(settings: dict, stored_section: dict) -> None:
    """Make HID the default for settings written before connection_mode existed."""
    if "connection_mode" in stored_section or "usb_profile" in stored_section:
        return
    defaults = default_input_emulation_settings()
    stored_hex = str(stored_section.get("hex_file_path", "")).strip()
    if (
        not stored_hex
        or Path(stored_hex).name == Path(defaults["serial_hex_file_path"]).name
    ):
        settings["hex_file_path"] = defaults["hid_hex_file_path"]
