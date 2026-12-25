"""Declarative settings schema primitives."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable


class SettingsScope(str, Enum):
    USER = "user"
    LOCAL_STATE = "local_state"
    SECRET = "secret"  # pragma: allowlist secret
    RUNTIME_OVERRIDE = "runtime_override"
    CACHE = "cache"
    PROJECT_STATE = "project_state"


class FallbackPolicy(str, Enum):
    REPORT_AND_DEFAULT = "report_and_default"
    FAIL_CLOSED = "fail_closed"
    IGNORE_MISSING = "ignore_missing"
    USER_CONFIRMED_RESET = "user_confirmed_reset"


class SettingsValidationError(ValueError):
    """Raised when a setting cannot satisfy its declared spec."""


_UNSET = object()


@dataclass(frozen=True)
class SettingSpec:
    key: str
    value_type: type | tuple[type, ...] = object
    default: Any = _UNSET
    default_factory: Callable[[], Any] | None = None
    choices: tuple[Any, ...] | None = None
    validator: Callable[[Any], bool] | None = None
    scope: SettingsScope | str = SettingsScope.USER
    owner: str = ""
    fallback_policy: FallbackPolicy | str = FallbackPolicy.REPORT_AND_DEFAULT
    redact: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        key = str(self.key or "").strip()
        if not key:
            raise ValueError("SettingSpec.key must not be empty")
        if key.startswith(".") or key.endswith(".") or ".." in key:
            raise ValueError(f"Invalid setting key: {key!r}")
        if self.default is not _UNSET and self.default_factory is not None:
            raise ValueError("Use either default or default_factory, not both")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "scope", _enum_value(self.scope))
        object.__setattr__(
            self,
            "fallback_policy",
            _enum_value(self.fallback_policy),
        )
        if self.choices is not None and not isinstance(self.choices, tuple):
            object.__setattr__(self, "choices", tuple(self.choices))

    @property
    def has_default(self) -> bool:
        return self.default is not _UNSET or self.default_factory is not None

    def default_value(self) -> Any:
        if self.default_factory is not None:
            return self.default_factory()
        if self.default is _UNSET:
            return None
        return copy.deepcopy(self.default)

    def validate(self, value: Any) -> Any:
        coerced = self.coerce(value)
        if self.choices is not None and coerced not in self.choices:
            raise SettingsValidationError(
                f"{self.key} must be one of {self.choices!r}, got {coerced!r}"
            )
        if self.validator is not None and not self.validator(coerced):
            raise SettingsValidationError(
                f"{self.key} failed custom validation"
            )
        return coerced

    def coerce(self, value: Any) -> Any:
        expected = self.value_type
        if expected is object or expected == object:
            return value
        if isinstance(value, bool) and (
            expected is int
            or (
                isinstance(expected, tuple)
                and int in expected
                and bool not in expected
            )
        ):
            raise SettingsValidationError(
                f"{self.key} must be {_type_name(expected)}, got bool"
            )
        if isinstance(value, expected):
            return value

        target_type = expected[0] if isinstance(expected, tuple) else expected
        try:
            if target_type is bool:
                return _coerce_bool(value)
            if target_type in (dict, list, tuple):
                raise TypeError(
                    f"Cannot safely coerce {type(value).__name__} "
                    f"to {target_type.__name__}"
                )
            return target_type(value)
        except Exception as exc:
            expected_name = _type_name(expected)
            raise SettingsValidationError(
                f"{self.key} must be {expected_name}, "
                f"got {type(value).__name__}"
            ) from exc


def _enum_value(value: Any) -> str:
    return str(value.value if isinstance(value, Enum) else value)


def _type_name(value_type: type | tuple[type, ...]) -> str:
    if isinstance(value_type, tuple):
        return " | ".join(t.__name__ for t in value_type)
    return value_type.__name__


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    raise TypeError(f"Cannot coerce {value!r} to bool")
