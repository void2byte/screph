"""Sparse, two-way join of authored frames with the current Capture revision."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from heapq import merge
from itertools import islice
from typing import Iterable, Iterator

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelineMappingService
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref

from .model import Link, Ref


def frame_key(ref: SourceFrameRef) -> Ref:
    return Ref("frame", f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}")


def recording(frame: Ref) -> str:
    """What the frames of one recording have in common. A standalone image is a recording of its own."""
    return frame.id if frame.scope else frame.id.rpartition(":")[0]


@dataclass(frozen=True, slots=True)
class PlacementPage:
    indices: tuple[int, ...]
    next_start: int | None


def placement_page(mapping: TimelineMappingService | None, frame: Ref, *,
                   start: int = 0, stop: int | None = None, limit: int = 32) -> PlacementPage:
    if (frame.kind != "frame" or type(limit) is not int or not 1 <= limit <= 128
            or type(start) is not int or start < 0
            or (stop is not None and (type(stop) is not int or stop < start))):
        raise ValueError("Invalid placement page")
    ref = parse_source_frame_ref(frame.id) if not frame.scope else None
    if not ref or mapping is None:
        return PlacementPage((), None)
    places = mapping.iter_source_placements(ref, start=start, stop=stop)
    indices = tuple(p.timeline_frame_index for p in islice(places, limit + 1))
    return PlacementPage(indices[:limit], indices[limit] if len(indices) > limit else None)


def nearest_placement(mapping: TimelineMappingService, frame: Ref, playhead: int) -> int:
    """The two neighbours of the playhead may be on different pages. Prefer the earlier on a tie."""
    ref = parse_source_frame_ref(frame.id)
    best = None
    if ref is not None:
        for place in mapping.iter_source_placements(ref):
            index = place.timeline_frame_index
            if best is None or abs(index - playhead) < abs(best - playhead):
                best = index
            if index >= playhead:
                break
    if best is None:
        raise ValueError("source_unavailable")
    return best


def _outwards(ordinals, start: int, stop: int, centre: int) -> Iterator[int]:
    """Positions of sorted ordinals within a range, the closest to ``centre`` first."""
    right = min(max(bisect_left(ordinals, centre), start), stop)
    left = right - 1
    while left >= start or right < stop:
        if right == stop or left >= start and centre - ordinals[left] <= ordinals[right] - centre:
            yield left
            left -= 1
        else:
            yield right
            right += 1


class TimelineLinks:
    """Store each frame and each clip once, even when the same video repeats."""

    def __init__(self, mapping, clips, frames: Iterable[Ref], *, base=None):
        self.mapping = mapping
        self.mapping.index_placements()
        self._clips = base._clips if base else {row["clip_id"]: row for row in clips}
        self._base = base
        grouped = defaultdict(dict)
        for key in frames:
            if key.scope:
                continue
            source = parse_source_frame_ref(key.id)
            if source:
                grouped[source.asset_id, source.asset_revision_id][source.source_frame_ordinal] = key
        self._frames = {k: (sorted(rows), rows) for k, rows in grouped.items()}

    def window(self, frames):
        return TimelineLinks(self.mapping, (), frames, base=self)

    @property
    def clips(self) -> list[dict]:
        """Every clip in the order of time."""
        return sorted(self._clips.values(), key=lambda clip: clip["start_frame"])

    def known(self, clip) -> set[int]:
        """Frames of a clip, counted from its start, that are nodes of the map: with markup or opened."""
        found = {index - clip["start_frame"] for index, _ in self._entries(clip, None)}
        return found | self._base.known(clip) if self._base else found

    def _entries(self, clip, near):
        ordinals, frames = self._frames.get((clip["asset_id"], clip["asset_revision_id"]), ((), {}))
        first = clip["source_start_frame"]
        shift = clip["start_frame"] - first
        start, stop = bisect_left(ordinals, first), bisect_left(ordinals, first + clip["frame_count"])
        for pos in range(start, stop) if near is None else _outwards(ordinals, start, stop, near - shift):
            yield ordinals[pos] + shift, frames[ordinals[pos]]

    def links(self, key: Ref, *, near: int | None = None) -> Iterator[Link]:
        """Placements of a frame, or the frames of a clip: in order, or from ``near`` outwards."""
        if key.kind == "frame" and not key.scope:
            ref = parse_source_frame_ref(key.id)
            if ref:
                for place in self.mapping.iter_source_placements(ref):
                    yield Link("in_clip", key, Ref("clip", place.clip_id), index=place.timeline_frame_index)
        elif key.kind == "clip" and key.id in self._clips:
            clip = self._clips[key.id]
            rows = self._entries(clip, near)
            if self._base:
                rows = merge(rows, self._base._entries(clip, near),
                             key=lambda row: row[0] if near is None else (abs(row[0] - near), row[0]))
            previous = None
            for index, frame in rows:
                if index != previous:
                    yield Link("in_clip", frame, key, index=index)
                previous = index
