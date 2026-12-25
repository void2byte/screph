"""Immutable source PTS and a piecewise projection over retained media clips.

No I/O is performed here. Source PTS remain in the original clock; timeline
time starts at zero and concatenates each retained clip's presentation span.
"""
from __future__ import annotations

from array import array
import base64
from bisect import bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
import math
import sys
from typing import Mapping, Sequence
import zlib

MAX_TIMING_FRAMES = 1_000_000
_ENCODING = "i64le-zlib-base64-v1"


@dataclass(frozen=True, slots=True)
class MediaTimeMap:
    pts_ns: tuple[int, ...]
    durations_ns: tuple[int | None, ...]
    source_size_bytes: int = 0
    source_modified_ns: int = 0
    _encoded_data: str = field(default="", compare=False, repr=False)

    def __post_init__(self):
        pts, durations = tuple(self.pts_ns), tuple(self.durations_ns)
        if not 0 < len(pts) <= MAX_TIMING_FRAMES or len(pts) != len(durations):
            raise ValueError("Invalid media time-map frame count")
        if any(type(value) is not int or not -(2**63) <= value < 2**63 for value in pts):
            raise ValueError("Media PTS must be signed 64-bit nanoseconds")
        if any(right <= left for left, right in zip(pts, pts[1:])):
            raise ValueError("Media PTS must be strictly increasing in presentation order")
        if any(value is not None and (type(value) is not int or not 0 < value < 2**63)
               for value in durations):
            raise ValueError("Media frame durations must be positive nanoseconds or unknown")
        if any(type(value) is not int or value < 0
               for value in (self.source_size_bytes, self.source_modified_ns)):
            raise ValueError("Media timing source signature must be non-negative integers")
        object.__setattr__(self, "pts_ns", pts)
        object.__setattr__(self, "durations_ns", durations)
        if not self._encoded_data:
            values = array("q", pts)
            values.extend(-1 if value is None else value for value in durations)
            if sys.byteorder != "little":
                values.byteswap()
            object.__setattr__(self, "_encoded_data", base64.b64encode(zlib.compress(values.tobytes())).decode("ascii"))

    @property
    def frame_count(self):
        return len(self.pts_ns)

    def frame_duration_ns(self, ordinal: int) -> int | None:
        """Presentation hold until the next PTS; retain raw duration separately."""
        if not 0 <= ordinal < self.frame_count:
            raise IndexError("Source frame is outside the media time map")
        if ordinal + 1 < self.frame_count:
            return self.pts_ns[ordinal + 1] - self.pts_ns[ordinal]
        return self.durations_ns[ordinal]

    def to_dict(self):
        return dict(encoding=_ENCODING, frame_count=self.frame_count,
                    data=self._encoded_data,
                    source_size_bytes=self.source_size_bytes, source_modified_ns=self.source_modified_ns)

    @classmethod
    def from_dict(cls, payload: Mapping):
        if not isinstance(payload, Mapping):
            raise ValueError("Media time-map payload must be an object")
        if payload.get("encoding") != _ENCODING:
            raise ValueError("Unsupported media time-map encoding")
        count = payload.get("frame_count")
        if type(count) is not int or not 0 < count <= MAX_TIMING_FRAMES:
            raise ValueError("Invalid media time-map frame count")
        encoded = payload.get("data")
        if not isinstance(encoded, str) or len(encoded) > MAX_TIMING_FRAMES * 24:
            raise ValueError("Media time-map payload exceeds its bound")
        try:
            compressed = base64.b64decode(encoded, validate=True)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(compressed, count * 16 + 1)
            if len(raw) != count * 16 or not decoder.eof or decoder.unused_data:
                raise ValueError("Media time-map data size does not match frame count")
            values = array("q")
            values.frombytes(raw)
            if sys.byteorder != "little":
                values.byteswap()
            return cls(tuple(values[:count]), tuple(None if item == -1 else item for item in values[count:]),
                       payload.get("source_size_bytes", 0), payload.get("source_modified_ns", 0), encoded)
        except (ValueError, zlib.error) as exc:
            raise ValueError(f"Invalid media time-map payload: {exc}") from exc


@dataclass(frozen=True, slots=True)
class TimelineFrameTiming:
    timeline_timestamp_ns: int | None
    source_pts_ns: int | None
    duration_ns: int | None
    timestamp_quality: str
    source_duration_ns: int | None = None


@dataclass(frozen=True, slots=True)
class _ClipTime:
    start: int
    end: int
    source_start: int
    offset_ns: int | None
    source_map: MediaTimeMap | None
    rate: Fraction | None
    duration_ns: int | None
    offset_quality: str = "exact_pts"

    def source_offset_ns(self, ordinal):
        if self.source_map is not None:
            return self.source_map.pts_ns[ordinal]
        if self.rate is not None:
            return round(Fraction(ordinal * 1_000_000_000, 1) / self.rate)
        return None

    def frame_duration_ns(self, ordinal):
        if self.source_map is not None:
            return self.source_map.frame_duration_ns(ordinal)
        if self.rate is not None:
            return self.source_offset_ns(ordinal + 1) - self.source_offset_ns(ordinal)
        return None


@dataclass(frozen=True, slots=True, init=False, eq=False)
class TimelineTimeMap:
    """Snapshot derived from matching clips/specs; callers cache by revision."""

    _clips: tuple[_ClipTime, ...]
    _starts: tuple[int, ...]
    frame_count: int
    duration_ns: int | None

    def __init__(self, clips: Sequence[Mapping], specs: Sequence[object]):
        by_id = {spec.clip_id: spec for spec in specs}
        projected = []
        offset_ns: int | None = 0
        offset_quality = "exact_pts"
        next_frame = 0
        for clip in clips:
            start, end = int(clip["start_frame"]), int(clip["end_frame"])
            if start != next_frame or end < start:
                raise ValueError("Timeline clips must cover a contiguous frame range in order")
            spec = by_id.get(str(clip["clip_id"]))
            if spec is None or spec.asset_id != clip["asset_id"] or spec.asset_revision_id != clip["asset_revision_id"]:
                raise ValueError("Timeline timing requires a matching source asset revision")
            source_start = int(clip.get("source_start_frame", 0))
            if source_start < 0:
                raise ValueError("Retained source frame ordinal must be non-negative")
            source_end = source_start + end - start
            source_map = spec.frame_timing if spec.kind == "video_file" else None
            if source_map is not None and source_end >= source_map.frame_count:
                raise ValueError("Retained clip exceeds the source time map")
            fps = float(spec.fps)
            rate = Fraction(str(fps)) if spec.kind == "video_file" and math.isfinite(fps) and fps > 0 else None
            temporary = _ClipTime(start, end, source_start, offset_ns, source_map, rate, None, offset_quality)
            first = temporary.source_offset_ns(source_start)
            last = temporary.source_offset_ns(source_end)
            hold = temporary.frame_duration_ns(source_end)
            duration = last - first + hold if first is not None and last is not None and hold is not None else None
            projected.append(_ClipTime(start, end, source_start, offset_ns, source_map, rate, duration, offset_quality))
            offset_ns = offset_ns + duration if offset_ns is not None and duration is not None else None
            if offset_ns is None:
                offset_quality = "unknown"
            elif source_map is None:
                offset_quality = "derived_cfr"
            next_frame = end + 1
        object.__setattr__(self, "_clips", tuple(projected))
        object.__setattr__(self, "_starts", tuple(clip.start for clip in projected))
        object.__setattr__(self, "frame_count", next_frame)
        object.__setattr__(self, "duration_ns", offset_ns if projected else 0)

    def frame_timing(self, frame_index: int) -> TimelineFrameTiming:
        if not 0 <= frame_index < self.frame_count:
            raise IndexError("Frame is outside the timeline time map")
        clip = self._clips[bisect_right(self._starts, frame_index) - 1]
        ordinal = clip.source_start + frame_index - clip.start
        source_offset = clip.source_offset_ns(ordinal)
        first_offset = clip.source_offset_ns(clip.source_start)
        timestamp = (clip.offset_ns + source_offset - first_offset
                     if clip.offset_ns is not None and source_offset is not None else None)
        quality = ("unknown" if timestamp is None else "exact_pts"
                   if clip.source_map is not None and clip.offset_quality == "exact_pts" else "derived_cfr")
        return TimelineFrameTiming(
            timestamp,
            clip.source_map.pts_ns[ordinal] if clip.source_map is not None else None,
            clip.frame_duration_ns(ordinal), quality,
            clip.source_map.durations_ns[ordinal] if clip.source_map is not None else None,
        )

    def frame_at_time(self, timestamp_ns: int) -> int:
        """Seek to the frame containing time; unknown preceding spans reject it."""
        if self.frame_count == 0 or self.duration_ns is None:
            raise LookupError("Timeline time is unavailable")
        target = max(0, min(int(timestamp_ns), max(0, self.duration_ns - 1)))
        low, high = 0, self.frame_count
        while low < high:
            middle = (low + high) // 2
            position = self.frame_timing(middle).timeline_timestamp_ns
            if position is None:
                raise LookupError("Timeline time is unavailable")
            if position <= target:
                low = middle + 1
            else:
                high = middle
        return max(0, low - 1)
