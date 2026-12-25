"""History of the images one Canvas pane has shown.

A pane remembers what it displayed: the image (a timeline frame or another
source) together with the presentation assigned to the pane. The history is a
view aid, not project state: it never changes markup, the timeline or files and
is not saved with the project.

The list is chronological and is never cut. Stepping back moves a cursor; an
image shown afterwards by anything else (the user, the agent, the timeline) is
appended at the end, so a look into the past loses nothing. Two kinds of steps
exist, like a media player's frame step and clip skip: a step goes to the
neighbouring entry, a jump goes to the nearest entry on which something was
done (a recorded project change while the image was shown).

An image that was on screen only for a moment (timeline playback, scrubbing,
a fast pass of the agent) is replaced by the next one instead of piling up.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

DEFAULT_HISTORY_LIMIT = 200
# An entry shown for a shorter time, without actions, is a passing frame.
DEFAULT_DWELL_SECONDS = 0.6


def image_display_key(source: object) -> str:
    """Identity of a shown Canvas image: the frame, else the file, else the pixels.

    ``source`` is a ``CanvasImageSource`` (or None). A republished copy of the
    same frame or file keeps its key; an image without either is identified by
    its pixel buffer, which ``with_context`` shares.
    """

    if source is None:
        return ""
    frame_ref = str(getattr(source, "frame_ref", "") or "")
    if frame_ref:
        return frame_ref
    source_ref = str(getattr(source, "source_ref", "") or "")
    if source_ref:
        return f"source:{source_ref}"
    image = getattr(source, "image", None)
    return f"image:{image.cacheKey()}" if image is not None else ""


@dataclass(frozen=True)
class ImageDisplay:
    """What a pane shows: an image identity and the pane's presentation."""

    image_key: str
    presentation_id: str = "source"
    frame_ref: str = ""
    source_ref: str = ""
    timeline_id: str = ""
    frame_index: int | None = None

    @property
    def identity(self) -> tuple[str, str]:
        return (self.image_key, self.presentation_id)


@dataclass(frozen=True)
class ImageHistoryEntry:
    entry_id: int
    display: ImageDisplay
    shown_at: float
    wall_time: float
    acted: bool = False
    visited: bool = False
    by_agent: bool = False    # shown while the agent acted (an ordering hint, see ai_agent.activity)


class CanvasImageHistory:
    """Chronological history of one pane with a cursor."""

    def __init__(
        self,
        *,
        limit: int = DEFAULT_HISTORY_LIMIT,
        dwell_seconds: float = DEFAULT_DWELL_SECONDS,
    ) -> None:
        if limit < 2:
            raise ValueError("history limit must keep at least two entries")
        self._limit = int(limit)
        self._dwell = max(0.0, float(dwell_seconds))
        self._entries: list[ImageHistoryEntry] = []
        self._cursor = -1
        self._next_id = 1
        self._pending_entry_id: int | None = None

    # -- reading ---------------------------------------------------------------

    @property
    def entries(self) -> tuple[ImageHistoryEntry, ...]:
        return tuple(self._entries)

    @property
    def cursor(self) -> int:
        return self._cursor

    @property
    def current(self) -> ImageHistoryEntry | None:
        if 0 <= self._cursor < len(self._entries):
            return self._entries[self._cursor]
        return None

    @property
    def pending_entry_id(self) -> int | None:
        return self._pending_entry_id

    def index_of(self, entry_id: int) -> int:
        for index, entry in enumerate(self._entries):
            if entry.entry_id == entry_id:
                return index
        return -1

    def step_target(
        self, direction: int, *, reachable: Callable[[ImageHistoryEntry], bool] | None = None
    ) -> int | None:
        """Index of the nearest entry in ``direction`` (-1 or +1) that can be shown."""

        return self._find(direction, lambda entry: reachable is None or reachable(entry))

    def jump_target(
        self, direction: int, *, reachable: Callable[[ImageHistoryEntry], bool] | None = None
    ) -> int | None:
        """Index of the nearest entry with actions in ``direction``."""

        return self._find(
            direction,
            lambda entry: entry.acted and (reachable is None or reachable(entry)),
        )

    def _find(self, direction: int, accept: Callable[[ImageHistoryEntry], bool]) -> int | None:
        step = 1 if direction > 0 else -1
        index = self._cursor + step
        while 0 <= index < len(self._entries):
            if accept(self._entries[index]):
                return index
            index += step
        return None

    # -- changes ---------------------------------------------------------------

    def clear(self) -> None:
        self._entries.clear()
        self._cursor = -1
        self._pending_entry_id = None

    def observe(self, display: ImageDisplay, *, now: float, wall_time: float, by_agent: bool = False) -> bool:
        """Record that the pane now shows ``display``. True if history changed."""

        current = self.current
        if current is not None and current.display.identity == display.identity:
            # The same image is republished (identity computed later, a new
            # revision of the same frame): keep the entry, refresh its details.
            if current.display != display:
                self._entries[self._cursor] = replace(current, display=display)
                return True
            return False
        pending = self._pending_entry_id
        self._pending_entry_id = None
        if pending is not None:
            index = self.index_of(pending)
            if index >= 0 and self._entries[index].display.identity == display.identity:
                self._cursor = index
                self._entries[index] = replace(
                    self._entries[index], display=display, shown_at=now, visited=True, by_agent=False
                )
                return True
        entry = ImageHistoryEntry(self._next_id, display, now, wall_time, by_agent=by_agent)
        self._next_id += 1
        last = len(self._entries) - 1
        if (
            current is not None
            and self._cursor == last
            and not current.acted
            and not current.visited
            and now - current.shown_at < self._dwell
        ):
            # A passing image: the next one takes its place.
            self._entries[last] = entry
        else:
            self._entries.append(entry)
            overflow = len(self._entries) - self._limit
            if overflow > 0:
                del self._entries[:overflow]
        self._cursor = len(self._entries) - 1
        return True

    def mark_acted(self) -> bool:
        """Something was done while the current entry was shown."""

        current = self.current
        if current is None or current.acted:
            return False
        self._entries[self._cursor] = replace(current, acted=True)
        return True

    def request(self, index: int) -> ImageHistoryEntry:
        """Start navigation to ``index``; the owner then shows that image.

        The entry becomes current once the pane reports that it shows the
        same image. Anything else shown meanwhile is recorded as usual.
        """

        if not 0 <= index < len(self._entries):
            raise IndexError("history entry is out of range")
        entry = self._entries[index]
        current = self.current
        if current is not None and current.display.identity == entry.display.identity:
            # The pane already shows this image: nothing will be republished.
            self._pending_entry_id = None
            self._cursor = index
            self._entries[index] = replace(entry, visited=True)
            return self._entries[index]
        self._pending_entry_id = entry.entry_id
        return entry

    def cancel_request(self) -> None:
        self._pending_entry_id = None
