"""Action capabilities, independent of the transport selected in settings."""

from dataclasses import dataclass
import math

from .errors import InputEmulationError, InputUnavailable

# A held modifier (Ctrl, Alt, Shift) settles before the key or button it modifies is pressed: an
# application that samples the modifier state with the press misses a modifier that went down in
# the same instant and takes Ctrl+click as a plain click.
MODIFIER_SETTLE_S = 0.03
# ...and stays held a moment after the button is released: an application may read the modifier state when
# its next frame handles the release, so a Ctrl let go right after mouse_up makes a plain click.
MODIFIER_RELEASE_S = 0.1


@dataclass(frozen=True, slots=True)
class InputCapabilities:
    horizontal_scroll: bool = False
    mouse_buttons: tuple[str, ...] = ("left", "right", "middle")
    relative_motion: bool = True
    absolute_motion: bool = True
    text_layouts: tuple[str, ...] = ("en_US", "ru_RU")

    def require_button(self, button: str) -> str:
        normalized = str(button).strip().lower()
        if normalized not in self.mouse_buttons:
            raise InputUnavailable(f"Selected input implementation does not support mouse button {button!r}")
        return normalized

    def require_scroll(self, direction: str) -> str:
        normalized = str(direction).strip().lower()
        if normalized not in {"up", "down", "left", "right"}:
            raise ValueError(f"Unsupported scroll direction: {direction!r}")
        if normalized in {"left", "right"} and not self.horizontal_scroll:
            raise InputUnavailable("Selected input implementation does not support horizontal scroll")
        return normalized


def nonnegative_seconds(value: float, name: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{name} must be a finite nonnegative number")
    return result


def integer(value: int, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    result = int(value)
    if result != value or (minimum is not None and result < minimum):
        raise ValueError(f"Invalid {name}: {value!r}")
    return result


def positive_factor(value: float) -> float:
    result = nonnegative_seconds(value, "speed factor")
    if result <= 0:
        raise InputEmulationError("Speed factor must be positive")
    return result
def click_modifiers(value):
    """Validate keys held during a click, identically in LIVE and RECORD.

    Applications also use letter/digit+click gestures, not only OS modifiers.
    The selected device validates each key before movement or key-down.
    """
    if (not isinstance(value, (tuple, list))
            or any(not isinstance(key,str) or not (key in ('CTRL','ALT','SHIFT','WIN')
                or len(key)==1 and key in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789') for key in value)):
        raise ValueError('Click keys must be distinct CTRL/ALT/SHIFT/WIN or uppercase letter/digit keys')
    # These are physical shortcut keys, not text. Uppercase ASCII is a
    # Shift+letter chord on the HID backends and changes an application's binding.
    normalized=tuple(key.lower() if len(key)==1 else key for key in value)
    if len(set(normalized))!=len(normalized):raise ValueError('Click keys must be distinct')
    return normalized
