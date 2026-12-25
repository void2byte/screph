"""Read-only display positions over canonical Capture frame ordinals."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TimelineFrameProjection:
    frame_count: int
    frames: tuple[int, ...] | None = None
    generation: int = 0

    def __post_init__(self):
        if type(self.frame_count) is not int or self.frame_count < 0:
            raise ValueError("Invalid canonical frame count")
        if self.frames is not None:
            frames = tuple(self.frames)
            if any(type(frame) is not int or not 0 <= frame < self.frame_count for frame in frames):
                raise ValueError("Projected frames must be canonical frame ordinals")
            if any(left >= right for left, right in zip(frames, frames[1:])):
                raise ValueError("Projected frames must be sorted and unique")
            object.__setattr__(self, "frames", frames)

    @property
    def is_filtered(self) -> bool:
        return self.frames is not None

    @property
    def display_count(self) -> int:
        return self.frame_count if self.frames is None else len(self.frames)

    def contains(self, frame: int) -> bool:
        if not 0 <= frame < self.frame_count:
            return False
        if self.frames is None:
            return True
        index = bisect_left(self.frames, frame)
        return index < len(self.frames) and self.frames[index] == frame

    def frame_at_position(self, position: int) -> int:
        if not self.display_count:
            raise IndexError("Empty frame projection")
        position = max(0, min(int(position), self.display_count - 1))
        return position if self.frames is None else self.frames[position]

    def position_of_frame(self, frame: int) -> int:
        """Nearest displayed position; ties resolve to the earlier frame."""
        if not self.display_count:
            raise IndexError("Empty frame projection")
        if self.frames is None:
            return max(0, min(int(frame), self.frame_count - 1))
        index = bisect_left(self.frames, frame)
        if index == len(self.frames):
            return index - 1
        if index and frame - self.frames[index - 1] <= self.frames[index] - frame:
            return index - 1
        return index

    def position_range(self, start: int, end: int) -> tuple[int, int]:
        """Inclusive display positions in a canonical interval; empty is (0,-1)."""
        start, end = sorted((int(start), int(end)))
        if self.frames is None:
            first, last = max(0, start), min(self.frame_count - 1, end)
        else:
            first, last = bisect_left(self.frames, start), bisect_right(self.frames, end) - 1
        return (first, last) if first <= last else (0, -1)

    def count_in_range(self, start: int, end: int) -> int:
        first, last = self.position_range(start, end)
        return max(0, last - first + 1)

    def neighbor(self, frame: int, direction: int) -> int | None:
        if self.frames is None:
            candidate = frame + (1 if direction > 0 else -1)
            return candidate if 0 <= candidate < self.frame_count else None
        index = bisect_right(self.frames, frame) if direction > 0 else bisect_left(self.frames, frame) - 1
        return self.frames[index] if 0 <= index < len(self.frames) else None

    def intersect_ranges(self, start: int, end: int) -> tuple[tuple[int, int], ...]:
        first, last = self.position_range(start, end)
        if last < first:
            return ()
        if self.frames is None:
            return ((first, last),)
        ranges = []
        begin = previous = self.frames[first]
        for index in range(first + 1, last + 1):
            frame = self.frames[index]
            if frame != previous + 1:
                ranges.append((begin, previous))
                begin = frame
            previous = frame
        ranges.append((begin, previous))
        return tuple(ranges)
