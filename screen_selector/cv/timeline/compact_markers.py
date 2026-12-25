"""Bounded frame landmarks for the existing timeline coordinate projection."""
from dataclasses import dataclass
from math import ceil


@dataclass(frozen=True)
class CompactFrameLandmarks:
    frames: tuple[int, ...]
    individual: bool


def compact_frame_landmarks(start: int, end: int, width: float, *, spacing=18.0):
    """Keep exact frame indices, including endpoints, without iterating dense input."""
    if end < start:
        return CompactFrameLandmarks((), True)
    count = end - start + 1
    capacity = max(2, int(max(0.0, width) // spacing) + 1)
    if count <= capacity:
        return CompactFrameLandmarks(tuple(range(start, end + 1)), True)
    step = ceil((count - 1) / (capacity - 1))
    frames = list(range(start, end + 1, step))
    if frames[-1] != end:
        # A short final remainder would place two dots on top of each other.
        # Replace its preceding sample; keep both exact viewport endpoints.
        if end - frames[-1] < step and len(frames) > 1:
            frames[-1] = end
        else:
            frames.append(end)
    return CompactFrameLandmarks(tuple(frames), False)
