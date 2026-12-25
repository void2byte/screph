"""Portable selectors and immutable results; no saved HWND/PID authority."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

MAX_SELECTOR_UTF16_CODE_UNITS = 255


def _utf16_code_unit_length(value: str) -> int:
    try:
        return len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError as exc:
        raise ValueError("Selector properties must be valid Unicode") from exc


@dataclass(frozen=True)
class UiSelector:
    control_type: str
    automation_id: str = ""
    name: str = ""
    class_name: str = ""

    def __post_init__(self):
        for value in asdict(self).values():
            if (
                not isinstance(value, str)
                or _utf16_code_unit_length(value) > MAX_SELECTOR_UTF16_CODE_UNITS
                or "\x00" in value
            ):
                raise ValueError("Selector properties must be short strings")
            if "redacted]" in value.lower():
                raise ValueError("Masked values cannot be used as UI selectors")
        if not self.control_type.startswith("ControlType.") or not self.control_type[12:].isalpha():
            raise ValueError("A UI selector requires a ControlType")

    @property
    def has_identity(self) -> bool:
        return bool(self.automation_id.strip() or self.name.strip())

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value}

    @classmethod
    def from_dict(cls, value: dict) -> UiSelector:
        if not isinstance(value, dict) or set(value) - {"control_type", "automation_id", "name", "class_name"}:
            raise ValueError("Invalid UI selector fields")
        return cls(**value)


@dataclass(frozen=True)
class UiLocator:
    window: UiSelector
    target: UiSelector
    ancestors: tuple[UiSelector, ...] = ()  # nearest parent first, excludes window

    def __post_init__(self):
        if not isinstance(self.window, UiSelector) or not isinstance(self.target, UiSelector):
            raise ValueError("Window and target selectors are required")
        if self.window.control_type != "ControlType.Window":
            raise ValueError("Search must be scoped to an application window")
        if not (self.window.has_identity or self.window.class_name.strip()):
            raise ValueError("Window selector has no identity")
        if not self.target.has_identity:
            raise ValueError("Target selector requires an AutomationId or name")
        if (not isinstance(self.ancestors, tuple) or len(self.ancestors) > 8
                or not all(isinstance(item, UiSelector) for item in self.ancestors)):
            raise ValueError("Invalid ancestor path")

    def to_dict(self) -> dict:
        return {"schema": "screph.windows-ui-locator.v1", "window": self.window.to_dict(),
                "target": self.target.to_dict(), "ancestors": [item.to_dict() for item in self.ancestors]}

    @classmethod
    def from_dict(cls, value: dict) -> UiLocator:
        if (not isinstance(value, dict) or value.get("schema") != "screph.windows-ui-locator.v1"
                or set(value) != {"schema", "window", "target", "ancestors"}
                or not isinstance(value["ancestors"], list)):
            raise ValueError("Invalid Windows UI locator")
        return cls(UiSelector.from_dict(value["window"]), UiSelector.from_dict(value["target"]),
                   tuple(UiSelector.from_dict(item) for item in value["ancestors"]))


@dataclass(frozen=True)
class UiMatch:
    bounds: tuple[float, float, float, float]
    is_enabled: bool
    is_offscreen: bool

    @classmethod
    def from_dict(cls, value: dict) -> UiMatch:
        bounds = value.get("bounds")
        if (not isinstance(bounds, list) or len(bounds) != 4
                or not all(type(x) in (int, float) and math.isfinite(x) for x in bounds)
                or bounds[2] <= 0 or bounds[3] <= 0
                or type(value.get("is_enabled")) is not bool
                or type(value.get("is_offscreen")) is not bool):
            raise ValueError("Invalid UI match")
        return cls(tuple(float(x) for x in bounds), value["is_enabled"], value["is_offscreen"])


@dataclass(frozen=True)
class FindResult:
    status: str
    candidates: tuple[UiMatch, ...] = ()
    reason: str = ""

    @property
    def matched(self) -> bool:
        return self.status == "matched" and len(self.candidates) == 1

    @property
    def target(self) -> UiMatch | None:
        return self.candidates[0] if self.matched else None
