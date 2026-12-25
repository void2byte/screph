"""An assigned surface and physical capabilities. No program, markup, native handles or route selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath
import re

from runtime.host_capture.protocol import number, token

from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require
from .window_actions import FOCUS, RESOURCE_ACTIONS

_PATTERN = re.compile(r"resource\.1\.(observe|focus|input)\.([0-9a-f]{64})")


def valid_executable(name):
    """A literal Windows image basename. No paths, devices, shell lines or wildcards."""
    return (type(name) is str and 4 < len(name) <= 255 and name.isprintable()
            and name == name.strip() and name.lower().endswith(".exe")
            and not any(c in name for c in '<>:"/\\|?*') and not PureWindowsPath(name).is_reserved())


def resource_key(release: str) -> tuple[str, str]:
    match = _PATTERN.fullmatch(release) if isinstance(release, str) else None
    require(match, "window.invalid_resource")
    return match.groups()


@dataclass(frozen=True, slots=True)
class WindowResource:
    """The owner exports this reference only. Knowing an ID is not a grant."""

    node: str
    slot: str
    instance_id: str
    width: int
    height: int
    operations: tuple[str, ...]
    reference: str

    def __post_init__(self):
        require(token(self.node) and token(self.slot) and hex_string(self.instance_id)
                and number(self.width, 1, 32768) and number(self.height, 1, 32768)
                and type(self.operations) is tuple and all(op in RESOURCE_ACTIONS for op in self.operations)
                and len(set(self.operations)) == len(self.operations)
                and hex_string(self.reference), "window.invalid_resource")

    @classmethod
    def read(cls, path):
        from .window_identity import read_document
        try:
            row = read_document(Path(path).absolute())
            require(type(row.get("operations")) is list, "window.invalid_resource")
            return cls(**dict(row, operations=tuple(row["operations"])))
        except (TypeError, ValueError, OSError):
            raise Refused("window.invalid_resource") from None

    @property
    def identity(self):
        return digest(asdict(self))

    def select(self, access: str):
        return WindowEndpoint(self, access)


@dataclass(frozen=True, slots=True)
class WindowEndpoint:
    """Only a narrower view of the same installed resource. Observation never acquires input."""

    assigned: WindowResource
    access: str

    def __post_init__(self):
        require(type(self.assigned) is WindowResource and self.access in ("observe", "input", "focus")
                and (self.access == "observe" or bool(self.operations)), "window.access_denied")

    @property
    def release(self):
        return f"resource.1.{self.access}.{self.assigned.identity}"

    @property
    def node(self):
        return self.assigned.node

    @property
    def slot(self):
        return self.assigned.slot

    @property
    def instance_id(self):
        return self.assigned.instance_id

    @property
    def resource(self):
        return DESKTOP_RESOURCE if self.operations else "window.observe." + self.instance_id

    @property
    def operations(self):
        if self.access == "observe":
            return ()
        return tuple(op for op in self.assigned.operations if (op == FOCUS) == (self.access == "focus"))

    @property
    def conditions(self):
        return (FOCUS,) if self.access == "focus" else ()

    def check_binding(self, binding):
        require((binding.node, binding.slot, binding.kind, binding.width, binding.height)
                == (self.node, self.slot, "window", self.assigned.width, self.assigned.height),
                "window.binding_changed")
