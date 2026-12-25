"""Local facts for a single live click or drag. Never a dispatch permission."""

from dataclasses import dataclass, field


@dataclass(slots=True)
class PointerProgress:
    phase: str = field(init=False, default="waiting")
    release: str = field(init=False, default="not_held")

    @classmethod
    def _begin(cls, progress):
        if progress is None:
            progress = cls()
        if type(progress) is not cls or progress.phase != "waiting":
            raise ValueError("A fresh PointerProgress is required")
        progress.phase = "preparing"
        return progress
