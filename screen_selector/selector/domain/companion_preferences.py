"""Device-local choices for viewing an agent on Canvas. No project data."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True, slots=True)
class CompanionPreferences:
    """The preview is useful on its own, including in builds without the character."""

    preview: bool = True
    collapsed: bool = False
    size: str = "normal"
    detail: bool = True
    inspect: bool = True
    beside: bool = True
    travel: bool = True
    camera: bool = True
    laser: bool = True
    spotlight: bool = True
    gestures: bool = True
    idle: bool = True

    def __post_init__(self):
        if self.size not in ("small", "normal", "large"):
            raise ValueError("Unknown agent preview size")
        if any(type(getattr(self, f.name)) is not bool for f in fields(self) if f.name != "size"):
            raise ValueError("Expected boolean companion options")

    def payload(self) -> dict:
        return asdict(self)

    @classmethod
    def valid(cls, payload) -> bool:
        if not isinstance(payload, dict):
            return False
        try:
            cls(**payload)
        except (TypeError, ValueError):
            return False
        return True
