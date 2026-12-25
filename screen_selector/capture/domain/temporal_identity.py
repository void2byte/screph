"""Durable source and timeline identity contracts for temporal consumers."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping
from uuid import uuid4


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def new_media_asset_id() -> str:
    return _new_id("asset")


def new_media_asset_revision_id() -> str:
    return _new_id("asset_revision")


def new_timeline_clip_id() -> str:
    return _new_id("clip")


def new_timeline_id() -> str:
    return _new_id("timeline")


def require_identity(value: object, *, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    return normalized


@dataclass(frozen=True, slots=True)
class SourceFrameRef:
    asset_id: str
    asset_revision_id: str
    source_frame_ordinal: int | None = None
    pts_ns: int | None = None
    duration_ns: int | None = None
    member_revision_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "asset_id",
            require_identity(self.asset_id, field_name="asset_id"),
        )
        object.__setattr__(
            self,
            "asset_revision_id",
            require_identity(
                self.asset_revision_id,
                field_name="asset_revision_id",
            ),
        )
        if self.source_frame_ordinal is not None and self.source_frame_ordinal < 0:
            raise ValueError("source_frame_ordinal must be non-negative.")
        if self.duration_ns is not None and self.duration_ns < 0:
            raise ValueError("duration_ns must be non-negative.")
        if self.member_revision_id is not None:
            object.__setattr__(
                self,
                "member_revision_id",
                require_identity(
                    self.member_revision_id,
                    field_name="member_revision_id",
                ),
            )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "asset_id": self.asset_id,
            "asset_revision_id": self.asset_revision_id,
        }
        for key, value in (
            ("source_frame_ordinal", self.source_frame_ordinal),
            ("pts_ns", self.pts_ns),
            ("duration_ns", self.duration_ns),
            ("member_revision_id", self.member_revision_id),
        ):
            if value is not None:
                payload[key] = value
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "SourceFrameRef":
        return cls(
            asset_id=str(payload.get("asset_id") or ""),
            asset_revision_id=str(payload.get("asset_revision_id") or ""),
            source_frame_ordinal=_optional_int(
                payload.get("source_frame_ordinal"),
                field_name="source_frame_ordinal",
            ),
            pts_ns=_optional_int(payload.get("pts_ns"), field_name="pts_ns"),
            duration_ns=_optional_int(
                payload.get("duration_ns"),
                field_name="duration_ns",
            ),
            member_revision_id=(
                str(payload.get("member_revision_id") or "").strip() or None
            ),
        )


@dataclass(frozen=True, slots=True)
class TimelinePlacement:
    timeline_id: str
    timeline_revision: int
    clip_id: str
    timeline_frame_index: int
    source_frame_ref: SourceFrameRef

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "timeline_id",
            require_identity(self.timeline_id, field_name="timeline_id"),
        )
        object.__setattr__(
            self,
            "clip_id",
            require_identity(self.clip_id, field_name="clip_id"),
        )
        if self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")
        if self.timeline_frame_index < 0:
            raise ValueError("timeline_frame_index must be non-negative.")
        if not isinstance(self.source_frame_ref, SourceFrameRef):
            raise TypeError("source_frame_ref must be a SourceFrameRef.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "timeline_id": self.timeline_id,
            "timeline_revision": self.timeline_revision,
            "clip_id": self.clip_id,
            "timeline_frame_index": self.timeline_frame_index,
            "source_frame_ref": self.source_frame_ref.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class SourceFrameRange:
    """Inclusive source ordinals from one exact asset revision."""

    asset_id: str
    asset_revision_id: str
    start_ordinal: int
    end_ordinal: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "asset_id", require_identity(self.asset_id, field_name="asset_id"))
        object.__setattr__(self, "asset_revision_id", require_identity(
            self.asset_revision_id, field_name="asset_revision_id"
        ))
        if self.start_ordinal < 0 or self.end_ordinal < self.start_ordinal:
            raise ValueError("Source frame range must have ordered non-negative bounds.")

    @property
    def source_ref(self) -> str:
        return f"{self.asset_id}@{self.asset_revision_id}"


class _SourceIntervals:
    """Disjoint source ranges, with repeated or overlapping cuts in timeline order."""

    def __init__(self, clips):
        self.starts = []
        groups = []
        source_stop = -1
        for clip in sorted(clips, key=lambda row: row["source_start_frame"]):
            first = _required_int(clip, "source_start_frame")
            if first < 0:
                raise ValueError("Source frame ordinal must be non-negative")
            if first >= source_stop:
                self.starts.append(first)
                groups.append([])
            source_stop = max(source_stop, first + _required_int(clip, "frame_count"))
            groups[-1].append(clip)
        self.ranges = []
        for group in groups:
            group.sort(key=lambda row: row["start_frame"])
            self.ranges.append((tuple(row["end_frame"] for row in group), tuple(group)))

    def candidates(self, ordinal, start, stop):
        group = bisect_right(self.starts, ordinal) - 1
        if group < 0:
            return
        ends, rows = self.ranges[group]
        for position in range(bisect_left(ends, start), len(rows)):
            clip = rows[position]
            if stop is not None and clip["start_frame"] >= stop:
                break
            yield clip


class TimelineMappingService:
    """Immutable projection over one captured timeline revision."""

    def __init__(
        self,
        *,
        timeline_id: str,
        timeline_revision: int,
        clips: Iterable[Mapping[str, Any]],
        time_map=None,
    ) -> None:
        self.timeline_id = require_identity(timeline_id, field_name="timeline_id")
        self.timeline_revision = int(timeline_revision)
        if self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")
        self._clips = tuple(dict(clip) for clip in clips)
        self._time_map = time_map
        self._starts = None

    def index_placements(self) -> None:
        """Prepare repeated random reads and half-open temporal range queries on this snapshot."""
        if self._starts is not None:
            return
        ordered = tuple(sorted(self._clips, key=lambda clip: _required_int(clip, "start_frame")))
        by_source = defaultdict(list)
        previous = -1
        for clip in ordered:
            if _required_int(clip, "start_frame") <= previous:
                raise ValueError("Timeline placements overlap")
            previous = _required_int(clip, "end_frame")
            by_source[clip["asset_id"], clip["asset_revision_id"]].append(clip)
        self._by_source = {key: _SourceIntervals(rows) for key, rows in by_source.items()}
        self._ordered = ordered
        self._starts = tuple(row["start_frame"] for row in ordered)

    def iter_source_placements(self, ref: SourceFrameRef, *, start: int = 0,
                               stop: int | None = None) -> Iterator[TimelinePlacement]:
        """Stream occurrences in timeline order. The cursor is an inclusive frame index."""
        if type(start) is not int or start < 0 or (stop is not None and (type(stop) is not int or stop < start)):
            raise ValueError("Invalid timeline range")
        self.index_placements()
        if ref.source_frame_ordinal is None:
            return
        intervals = self._by_source.get((ref.asset_id, ref.asset_revision_id))
        if intervals is None:
            return
        for clip in intervals.candidates(ref.source_frame_ordinal, start, stop):
            offset = ref.source_frame_ordinal - clip["source_start_frame"]
            if 0 <= offset < clip["frame_count"]:
                index = clip["start_frame"] + offset
                if index >= start and (stop is None or index < stop):
                    yield TimelinePlacement(self.timeline_id, self.timeline_revision, clip["clip_id"], index, ref)

    def resolve_placement(self, timeline_frame_index: int) -> TimelinePlacement:
        frame_index = int(timeline_frame_index)
        if frame_index < 0:
            raise ValueError("timeline_frame_index must be non-negative.")
        if self._starts is None:
            candidates = self._clips
        else:
            position = bisect_right(self._starts, frame_index) - 1
            candidates = (self._ordered[position],) if position >= 0 else ()
        for clip in candidates:
            start = _required_int(clip, "start_frame")
            end = _required_int(clip, "end_frame")
            if start <= frame_index <= end:
                source_ordinal = (
                    _required_int(clip, "source_start_frame")
                    + frame_index
                    - start
                )
                source_ref = SourceFrameRef(
                    asset_id=str(clip.get("asset_id") or ""),
                    asset_revision_id=str(clip.get("asset_revision_id") or ""),
                    source_frame_ordinal=source_ordinal,
                )
                if self._time_map is not None:
                    timing = self._time_map.frame_timing(frame_index)
                    if timing.source_pts_ns is not None:
                        source_ref = SourceFrameRef(
                            asset_id=source_ref.asset_id,
                            asset_revision_id=source_ref.asset_revision_id,
                            source_frame_ordinal=source_ordinal,
                            pts_ns=timing.source_pts_ns,
                            duration_ns=timing.source_duration_ns,
                        )
                return TimelinePlacement(
                    timeline_id=self.timeline_id,
                    timeline_revision=self.timeline_revision,
                    clip_id=str(clip.get("clip_id") or ""),
                    timeline_frame_index=frame_index,
                    source_frame_ref=source_ref,
                )
        raise LookupError(
            f"Timeline frame {frame_index} is not placed in timeline "
            f"{self.timeline_id!r} revision {self.timeline_revision}."
        )

    def resolve_source_ranges(
        self, frame_ranges: Iterable[tuple[int, int]],
    ) -> tuple[SourceFrameRange, ...]:
        """Project selected intervals without decoding or enumerating frames."""
        ranges = tuple(frame_ranges)
        grouped: dict[tuple[str, str], list[tuple[int, int]]] = {}
        for clip in self._clips:
            clip_start = _required_int(clip, "start_frame")
            clip_end = _required_int(clip, "end_frame")
            source_start = _required_int(clip, "source_start_frame")
            for start, end in ranges:
                first, last = max(start, clip_start), min(end, clip_end)
                if first <= last:
                    identity = (str(clip.get("asset_id") or ""),
                                str(clip.get("asset_revision_id") or ""))
                    grouped.setdefault(identity, []).append((
                        source_start + first - clip_start,
                        source_start + last - clip_start,
                    ))
        result = []
        for (asset_id, revision_id), intervals in grouped.items():
            merged: list[tuple[int, int]] = []
            for start, end in sorted(intervals):
                if merged and start <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            result.extend(SourceFrameRange(asset_id, revision_id, start, end)
                          for start, end in merged)
        return tuple(result)

    def project_source_ref(
        self,
        source_frame_ref: SourceFrameRef,
    ) -> tuple[TimelinePlacement, ...]:
        if not isinstance(source_frame_ref, SourceFrameRef):
            raise TypeError("source_frame_ref must be a SourceFrameRef.")
        if source_frame_ref.source_frame_ordinal is None:
            return ()
        return tuple(self.project_source_refs((source_frame_ref,)))

    def project_source_refs(
        self, refs: Iterable[SourceFrameRef],
    ) -> Iterator[TimelinePlacement]:
        """Join sparse authored frames to clips without scanning all frames or ref × clip pairs."""
        grouped = defaultdict(dict)
        for ref in refs:
            if ref.source_frame_ordinal is not None:
                grouped[ref.asset_id, ref.asset_revision_id][ref.source_frame_ordinal] = ref
        ordinals = {key: sorted(by_ordinal) for key, by_ordinal in grouped.items()}
        for clip in self._clips:
            key = (str(clip.get("asset_id") or ""), str(clip.get("asset_revision_id") or ""))
            if key not in grouped:
                continue
            source_start = _required_int(clip, "source_start_frame")
            frame_count = _required_int(clip, "frame_count")
            values = ordinals[key]
            start = bisect_left(values, source_start)
            end = bisect_left(values, source_start + frame_count, lo=start)
            for position in range(start, end):
                ordinal = values[position]
                yield TimelinePlacement(
                    timeline_id=self.timeline_id,
                    timeline_revision=self.timeline_revision,
                    clip_id=str(clip.get("clip_id") or ""),
                    timeline_frame_index=_required_int(clip, "start_frame") + ordinal - source_start,
                    source_frame_ref=grouped[key][ordinal],
                )


def _optional_int(value: object, *, field_name: str) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer or null.") from exc


def _required_int(payload: Mapping[str, Any], key: str) -> int:
    try:
        return int(payload[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Timeline clip requires integer {key!r}.") from exc


__all__ = [
    "SourceFrameRef",
    "SourceFrameRange",
    "TimelineMappingService",
    "TimelinePlacement",
    "new_media_asset_id",
    "new_media_asset_revision_id",
    "new_timeline_clip_id",
    "new_timeline_id",
    "require_identity",
]
