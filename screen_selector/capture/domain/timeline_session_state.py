"""In-process timeline checkpoints. Media readers and files retain their owner."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, eq=False)
class TimelineSessionState:
    timeline_id: str
    epoch: int
    frame_source: Any = field(repr=False)
    sources: tuple = field(repr=False)
    clips: tuple
    specs: tuple
    captured_keys: tuple[int, ...]
    retained_frames: Any = field(repr=False)
    timestamps: tuple
    metadata: tuple = field(repr=False)
    captured_identity: tuple
    current_frame: int
    clip_groups: tuple = ()

    def __deepcopy__(self, memo):
        # Private immutable checkpoint; never clone readers, locks or pixels.
        return self


def remap_reordered_frame(frame: int, segments) -> int:
    """Map one old frame through (old start, old end, new start) pieces."""
    for start, end, destination in segments:
        if start <= frame <= end:
            return destination + frame - start
    return frame
