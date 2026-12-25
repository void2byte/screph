"""Input takeover notice. Resolve automatic settings only on the machine with the device."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
import os
from pathlib import Path
from threading import Lock


@cache
def _virtual_desktop() -> bool:
    # A Hyper-V host may expose a hypervisor too. Require a guest firmware identity.
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as bios:
                vendor, model = (winreg.QueryValueEx(bios, name)[0]
                                 for name in ("SystemManufacturer", "SystemProductName"))
        else:
            dmi = Path("/sys/class/dmi/id")
            vendor, model = ((dmi / name).read_text(encoding="utf-8") for name in ("sys_vendor", "product_name"))
    except (OSError, UnicodeError):
        return False
    return (str(vendor).strip().casefold(), str(model).strip().casefold()) in {
        ("microsoft corporation", "virtual machine"),
        ("vmware, inc.", "vmware virtual platform"),
        ("innotek gmbh", "virtualbox"),
        ("oracle corporation", "virtualbox"),
        ("qemu", "standard pc (q35 + ich9, 2009)"),
        ("qemu", "standard pc (i440fx + piix, 1996)"),
    }


@dataclass(frozen=True, slots=True)
class InputWarning:
    """Optional fields are inherited independently. Disabling preserves the configured duration."""

    input_warning_timer: bool | None = None
    input_warning_ms: int | None = None

    def __post_init__(self):
        if self.input_warning_timer is not None and type(self.input_warning_timer) is not bool:
            raise TypeError("input_warning_timer must be a bool or None")
        ms = self.input_warning_ms
        if ms is not None and (type(ms) is not int or not 1 <= ms <= 60_000):
            raise ValueError("input_warning_ms must be an integer from 1 to 60000 or None")

    def options(self):
        return {key: value for key, value in (("input_warning_timer", self.input_warning_timer),
                                               ("input_warning_ms", self.input_warning_ms)) if value is not None}

    def override(self, *, input_warning_timer=None, input_warning_ms=None) -> InputWarning:
        return InputWarning(self.input_warning_timer if input_warning_timer is None else input_warning_timer,
                            self.input_warning_ms if input_warning_ms is None else input_warning_ms)

    def effective_ms(self) -> int:
        with _lock:
            choice = _defaults.override(**self.options())
        enabled = choice.input_warning_timer
        if enabled is None:
            enabled = not _virtual_desktop()
        return (choice.input_warning_ms or 4000) if enabled else 0


_lock = Lock()
_defaults = InputWarning()
_UNSET = object()


def configure_input_warning(*, input_warning_timer=_UNSET, input_warning_ms=_UNSET) -> InputWarning:
    """Set process defaults for future admissions. None clears a field, no arguments reset both."""
    global _defaults
    with _lock:
        if input_warning_timer is _UNSET and input_warning_ms is _UNSET:
            _defaults = InputWarning()
        else:
            _defaults = InputWarning(
                _defaults.input_warning_timer if input_warning_timer is _UNSET else input_warning_timer,
                _defaults.input_warning_ms if input_warning_ms is _UNSET else input_warning_ms,
            )
        return _defaults
