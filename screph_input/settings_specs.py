"""Typed specifications of the input settings the library validates itself.

The host program may mirror these into its own settings registry (Screph does
so in ``InputEmulationLibrary/settings_schema.py``); the library never imports
that registry.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

SECTION = "INPUT_EMULATION"


class InputSettingValidationError(ValueError):
    """A value does not satisfy its specification."""


@dataclass(frozen=True)
class InputSettingSpec:
    name: str                      # key inside the INPUT_EMULATION section
    value_type: type | tuple[type, ...]
    default: Any
    validator: Callable[[Any], bool] | None = None
    choices: tuple[Any, ...] | None = None
    description: str = ""

    @property
    def key(self) -> str:
        return f"{SECTION}.{self.name}"

    def default_value(self) -> Any:
        return copy.deepcopy(self.default)

    def validate(self, value: Any) -> Any:
        coerced = self.coerce(value)
        if self.choices is not None and coerced not in self.choices:
            raise InputSettingValidationError(f"{self.key} must be one of {self.choices!r}, got {coerced!r}")
        if self.validator is not None and not self.validator(coerced):
            raise InputSettingValidationError(f"{self.key} failed custom validation")
        return coerced

    def coerce(self, value: Any) -> Any:
        expected = self.value_type
        if isinstance(value, bool) and (
            expected is int
            or (isinstance(expected, tuple) and int in expected and bool not in expected)
        ):
            raise InputSettingValidationError(f"{self.key} must be {_type_name(expected)}, got bool")
        if isinstance(value, expected):
            return value
        target = expected[0] if isinstance(expected, tuple) else expected
        try:
            if target is bool:
                return _coerce_bool(value)
            if target in (dict, list, tuple):
                raise TypeError("container values are not coerced")
            return target(value)
        except Exception as exc:
            raise InputSettingValidationError(
                f"{self.key} must be {_type_name(expected)}, got {type(value).__name__}"
            ) from exc


def _type_name(expected: Any) -> str:
    if isinstance(expected, tuple):
        return " or ".join(t.__name__ for t in expected)
    return expected.__name__


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    raise TypeError("not a boolean")


def _finite_between(low: float, high: float) -> Callable[[Any], bool]:
    return lambda value: type(value) in (int, float) and math.isfinite(value) and low <= value <= high


MOUSE_TRACKS_FILE_SPEC = InputSettingSpec(
    "mouse_tracks_file", str, "",
    validator=lambda value: value == "" or ("\x00" not in value and Path(value).is_absolute()),
    description="Absolute personal mouse-track XML path; empty selects the bundled set. Applies at the next input operation.",
)

TYPING_SPECS = (
    InputSettingSpec("typing_profile", str, "exact", validator=lambda value: value in {"exact", "humanlike"},
                     description="Text input behaviour; applies at the next operation."),
    InputSettingSpec("keyboard_layout", str, "en_US", validator=lambda value: value in {"en_US", "ru_RU"},
                     description="Expected target keyboard layout; never switches the target layout."),
    InputSettingSpec("typing_errors", bool, False,
                     description="Explicitly simulate corrected typos in humanlike typing only."),
    InputSettingSpec("typing_random_pauses", bool, True,
                     description="Vary pauses in humanlike typing only."),
)

REPLAY_TIMEOUT_SPEC = InputSettingSpec(
    "replay_timeout_multiplier", (int, float), 1.0, validator=_finite_between(1, 6),
    description="Finite performance allowance for recorded replay only (1..6); does not change path, pacing or safety. Applies at the next operation.",
)

ACK_TIMEOUT_SPEC = InputSettingSpec(
    "ack_timeout_multiplier", (int, float), 1.0, validator=_finite_between(1, 6),
    description="Finite HID command/safety-release ACK allowance (1..6), captured at the next operation; never retries effects or changes the firmware watchdog.",
)

SAFETY_STARTUP_SPEC = InputSettingSpec(
    "safety_startup_timeout_s", (int, float), 5.0, validator=_finite_between(5, 600),
    description="Finite native safety presentation startup budget (5..600s), applied to the next host start; does not shorten warning/countdown or affect release-only cleanup.",
)

# A press shorter than one frame of the target falls between two of its input polls and is lost: an
# application below ~28 frames/s on a loaded PC misses 35 ms presses.
CLICK_HOLD_SPEC = InputSettingSpec(
    "click_hold_s", (int, float), 0.105, validator=_finite_between(0.02, 0.2),
    description="How long a click holds the mouse button (0.02..0.2s), varied by +-15 %; applies at the next operation.",
)

ALL_SPECS: tuple[InputSettingSpec, ...] = (
    MOUSE_TRACKS_FILE_SPEC, *TYPING_SPECS, REPLAY_TIMEOUT_SPEC, ACK_TIMEOUT_SPEC, SAFETY_STARTUP_SPEC,
    CLICK_HOLD_SPEC,
)
