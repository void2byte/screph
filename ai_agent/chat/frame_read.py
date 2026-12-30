"""One activity on a frame. No tool arguments, grants or images."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from itertools import count
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from screen_selector.capture.domain.temporal_identity import TimelinePlacement
    from .tool_session import ToolExecution


# A clock tick on Windows can span several calls. Creation order, including for
# concurrent dialogues on the GUI thread, is independent of timestamp resolution.
_sequence = count(1)


@dataclass(frozen=True, slots=True)
class AgentSpot:
    """A user's address in source pixels. The second corner is exclusive."""

    kind: str
    points: tuple[tuple[int, int], ...]
    intent: str = ""
    material: str = "frame"


@dataclass(frozen=True, slots=True)
class AgentRegion:
    """Source pixels. Boxes use the top-left and bottom-right corners."""

    id: str
    name: str
    shape: str
    points: tuple[tuple[float, float], ...]
    state: str = "proposed"


@dataclass(frozen=True, slots=True)
class AgentCVInputs:
    """Identities only. The journal owns the values, the panel owns all images."""

    subject: tuple[str, str]
    source: str
    settings: str


@dataclass(frozen=True, slots=True)
class AgentPlace:
    """The dialogue supplies the roster key and session for a local jump."""

    agent_key: str = ""
    session_id: str = ""
    operation_id: str = field(default_factory=lambda: uuid4().hex)
    sequence: int = field(default_factory=_sequence.__next__)
    kind: str = "capture.read_frame"
    phase: str = "running"
    target: TimelinePlacement | None = None
    origin: TimelinePlacement | None = None
    source_size: tuple[int, int] | None = None
    regions: tuple[AgentRegion, ...] = ()
    before_regions: tuple[AgentRegion, ...] = ()
    pixel_kind: str = ""
    focus_rect: tuple[float, float, float, float] | None = None
    run_id: str = ""
    cv_inputs: AgentCVInputs | None = None
    method: str = ""
    found: int | None = None
    stale: bool = False
    image_delivered: bool | None = None
    reason: str = ""
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None

    @property
    def highlights_frame(self) -> bool:
        """Only live work and its last valid result can identify an agent frame."""
        return (self.target is not None and not self.stale
                and self.phase in ("running", "proposed", "done", "applied"))

    def finished(self, result: ToolExecution | None, *, cancelled=False, received=True) -> AgentPlace:
        """A successful metadata-only read is different from providing the image."""
        phase, reason, delivered = "unknown", "", None
        source_size = self.source_size
        if cancelled:
            phase = "cancelled"
        elif received and result is not None:
            payload = result.payload
            if payload.get("status") == "applied":
                output = payload.get("output", {})
                delivery = output.get("image_delivery", {})
                if isinstance(delivery.get("delivered"), bool):
                    delivered = delivery["delivered"]
                    phase = "done"
                    reason = delivery.get("message", "")
                    # The transferred image can be reduced or omitted altogether.
                    # The local preview reports pixels in the original frame.
                    size = output.get("source_size")
                    if (isinstance(size, (list, tuple)) and len(size) == 2
                            and all(type(side) is int and side > 0 for side in size)):
                        source_size = tuple(size)
            else:
                # The adapter reports a decode error as blocked too. Once a frame
                # was frozen, the read itself failed, not the address check.
                refused = self.target is None and payload.get("status") == "blocked"
                phase = "refused" if refused else "failed"
                reason = payload.get("message", "")
        return replace(self, phase=phase, reason=reason, image_delivered=delivered, source_size=source_size,
                       finished_at=datetime.now(timezone.utc))
