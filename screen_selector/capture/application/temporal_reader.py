"""Qt-free pull reader contracts for deterministic temporal CV input."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from pathlib import Path
from typing import Callable, Protocol

import cv2
import numpy as np

from screen_selector.capture.domain.video_position import (
    VideoFramePositionError,
    seek_video_frame,
    verify_next_video_frame,
)

from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)


class TimestampQuality(str, Enum):
    EXACT_PTS = "exact_pts"
    CAPTURED_MONOTONIC = "captured_monotonic"
    DERIVED_CFR = "derived_cfr"
    UNAVAILABLE = "unavailable"


class FrameGapReason(str, Enum):
    SOURCE_MEMBER_MISSING = "source_member_missing"
    SOURCE_REVISION_MISMATCH = "source_revision_mismatch"
    DECODE_FAILED = "decode_failed"
    UNSUPPORTED_TIMESTAMP_QUALITY = "unsupported_timestamp_quality"
    NON_MONOTONIC_TIMESTAMP = "non_monotonic_timestamp"
    LIVE_BACKPRESSURE_DROP = "live_backpressure_drop"
    SOURCE_GAP = "runtime_source_gap"


@dataclass(frozen=True, slots=True)
class FrameGap:
    reason: FrameGapReason
    message: str


@dataclass(frozen=True, slots=True)
class TemporalInputEntry:
    sequence_number: int
    source_frame_ref: SourceFrameRef
    timeline_placement: TimelinePlacement | None = None

    def __post_init__(self) -> None:
        if self.sequence_number < 0:
            raise ValueError("sequence_number must be non-negative.")
        if not isinstance(self.source_frame_ref, SourceFrameRef):
            raise TypeError("source_frame_ref must be a SourceFrameRef.")
        if self.timeline_placement is not None:
            if self.timeline_placement.source_frame_ref != self.source_frame_ref:
                raise ValueError(
                    "timeline_placement.source_frame_ref must match the input entry."
                )


@dataclass(frozen=True, slots=True)
class TemporalInputSnapshot:
    snapshot_id: str
    entries: tuple[TemporalInputEntry, ...]
    timeline_id: str = ""
    timeline_revision: int | None = None

    def __post_init__(self) -> None:
        if not str(self.snapshot_id or "").strip():
            raise ValueError("snapshot_id must not be empty.")
        object.__setattr__(self, "entries", tuple(self.entries))
        sequence = [entry.sequence_number for entry in self.entries]
        if sequence != list(range(len(sequence))):
            raise ValueError(
                "TemporalInputSnapshot entries must use contiguous sequence numbers "
                "starting at zero."
            )
        if self.timeline_revision is not None and self.timeline_revision < 0:
            raise ValueError("timeline_revision must be non-negative.")


@dataclass(frozen=True, slots=True)
class TemporalReadSpec:
    input_snapshot: TemporalInputSnapshot
    decode_implementation_id: str
    color_space: str = "BGR"

    def __post_init__(self) -> None:
        if not str(self.decode_implementation_id or "").strip():
            raise ValueError("decode_implementation_id must not be empty.")
        if str(self.color_space or "").upper() not in {"BGR", "RGB"}:
            raise ValueError("color_space must be BGR or RGB.")


@dataclass(frozen=True, slots=True)
class DecodedFramePacket:
    sequence_number: int
    source_frame_ref: SourceFrameRef
    timeline_placement: TimelinePlacement | None
    image: np.ndarray | None
    color_space: str
    timestamp_ns: int | None = None
    duration_ns: int | None = None
    timestamp_quality: TimestampQuality = TimestampQuality.UNAVAILABLE
    gap: FrameGap | None = None
    source_generation: int | None = None

    @property
    def has_image(self) -> bool:
        return self.image is not None and self.gap is None


@dataclass(frozen=True, slots=True)
class ResolvedFrameSource:
    path: Path
    asset_revision_id: str
    source_kind: str = "image_file"
    fps: float = 0.0
    timestamp_quality: TimestampQuality = TimestampQuality.UNAVAILABLE


class SourceFrameResolver(Protocol):
    def resolve(self, source_frame_ref: SourceFrameRef) -> ResolvedFrameSource: ...


class TemporalFrameReader(Protocol):
    def open(self, read_spec: TemporalReadSpec) -> None: ...

    def read_next(self) -> DecodedFramePacket | None: ...

    def close(self, reason: str) -> None: ...


def read_image_file(path: Path, color_space: str) -> np.ndarray | None:
    """Decode one image file as Capture shows it; None means its contents are unreadable.

    The turn written by a camera is not applied, and a transparent pixel is black
    whatever colour the file keeps under it: Selector frames have the same pixels.
    Raises FileNotFoundError for a missing file. Python reads the bytes because
    OpenCV on Windows opens no path outside the ANSI code page.
    """
    try:
        data = np.frombuffer(path.read_bytes(), np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
        if image is not None:
            transparent = image[:, :, 3] == 0 if image.ndim == 3 and image.shape[2] == 4 else None
            if image.dtype == np.uint8 and image.ndim == 3 and image.shape[2] in (3, 4):
                image = image if transparent is None else cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
            else:  # Grey and deep images take the common 8-bit colour form.
                image = cv2.imdecode(data, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
            if transparent is not None:
                image[transparent] = 0
    except FileNotFoundError:
        raise
    except (OSError, cv2.error):
        return None
    if image is not None and color_space.upper() == "RGB":
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return image


class CapturedFrameTemporalReader:
    implementation_id = "screph.capture.captured_array_reader.v1"

    def __init__(self, frame_array_getter) -> None:
        self._getter = frame_array_getter
        self._read_spec: TemporalReadSpec | None = None
        self._next_index = 0

    def open(self, read_spec: TemporalReadSpec) -> None:
        if self._read_spec is not None:
            raise RuntimeError("Captured frame reader is already open.")
        if read_spec.decode_implementation_id != self.implementation_id:
            raise ValueError("Captured frame reader implementation mismatch.")
        self._read_spec = read_spec
        self._next_index = 0

    def read_next(self) -> DecodedFramePacket | None:
        read_spec = self._read_spec
        if read_spec is None:
            raise RuntimeError("Captured frame reader is not open.")
        entries = read_spec.input_snapshot.entries
        if self._next_index >= len(entries):
            return None
        entry = entries[self._next_index]
        self._next_index += 1
        ordinal = entry.source_frame_ref.source_frame_ordinal
        reason = FrameGapReason.DECODE_FAILED
        try:
            image = self._getter(int(ordinal), read_spec.color_space.lower())
        except FileNotFoundError:
            image, reason = None, FrameGapReason.SOURCE_MEMBER_MISSING
        if image is None:
            return DecodedFramePacket(
                entry.sequence_number,
                entry.source_frame_ref,
                entry.timeline_placement,
                None,
                read_spec.color_space.upper(),
                gap=FrameGap(reason, f"Captured frame {ordinal} is unavailable."),
            )
        return DecodedFramePacket(
            entry.sequence_number,
            entry.source_frame_ref,
            entry.timeline_placement,
            image,
            read_spec.color_space.upper(),
            timestamp_ns=entry.source_frame_ref.pts_ns,
            duration_ns=entry.source_frame_ref.duration_ns,
            timestamp_quality=(
                TimestampQuality.CAPTURED_MONOTONIC
                if entry.source_frame_ref.pts_ns is not None
                else TimestampQuality.UNAVAILABLE
            ),
        )

    def close(self, reason: str) -> None:
        del reason
        self._read_spec = None
        self._next_index = 0


class ImageSequenceTemporalFrameReader:
    """Pull reader for image/image-sequence refs resolved by Capture."""

    implementation_id = "screph.capture.opencv_image_reader.v1"

    def __init__(self, resolver: SourceFrameResolver) -> None:
        self._resolver = resolver
        self._read_spec: TemporalReadSpec | None = None
        self._next_index = 0
        self._closed = True

    def open(self, read_spec: TemporalReadSpec) -> None:
        if self._read_spec is not None and not self._closed:
            raise RuntimeError("Temporal frame reader is already open.")
        if read_spec.decode_implementation_id != self.implementation_id:
            raise ValueError(
                "Decode implementation mismatch: "
                f"requested={read_spec.decode_implementation_id!r} "
                f"actual={self.implementation_id!r}."
            )
        self._read_spec = read_spec
        self._next_index = 0
        self._closed = False

    def read_next(self) -> DecodedFramePacket | None:
        if self._read_spec is None or self._closed:
            raise RuntimeError("Temporal frame reader is not open.")
        entries = self._read_spec.input_snapshot.entries
        if self._next_index >= len(entries):
            return None
        entry = entries[self._next_index]
        self._next_index += 1
        try:
            resolved = self._resolver.resolve(entry.source_frame_ref)
        except Exception as exc:
            return self._gap_packet(
                entry,
                FrameGapReason.SOURCE_MEMBER_MISSING,
                f"Source frame could not be resolved: {exc}",
            )
        if resolved.asset_revision_id != entry.source_frame_ref.asset_revision_id:
            return self._gap_packet(
                entry,
                FrameGapReason.SOURCE_REVISION_MISMATCH,
                "Resolved source revision does not match SourceFrameRef.",
            )
        color_space = self._read_spec.color_space.upper()
        try:
            image = read_image_file(resolved.path, color_space)
        except FileNotFoundError:
            return self._gap_packet(
                entry,
                FrameGapReason.SOURCE_MEMBER_MISSING,
                f"Source image is missing: {resolved.path}",
            )
        if image is None:
            return self._gap_packet(
                entry,
                FrameGapReason.DECODE_FAILED,
                f"Source image could not be decoded: {resolved.path}",
            )
        return DecodedFramePacket(
            sequence_number=entry.sequence_number,
            source_frame_ref=entry.source_frame_ref,
            timeline_placement=entry.timeline_placement,
            image=image,
            color_space=color_space,
            timestamp_ns=entry.source_frame_ref.pts_ns,
            duration_ns=entry.source_frame_ref.duration_ns,
            timestamp_quality=(
                TimestampQuality.EXACT_PTS
                if entry.source_frame_ref.pts_ns is not None
                else TimestampQuality.UNAVAILABLE
            ),
        )

    def close(self, reason: str) -> None:
        del reason
        self._closed = True
        self._read_spec = None
        self._next_index = 0

    def _gap_packet(
        self,
        entry: TemporalInputEntry,
        reason: FrameGapReason,
        message: str,
    ) -> DecodedFramePacket:
        if self._read_spec is None:
            raise RuntimeError("Temporal frame reader is not open.")
        return DecodedFramePacket(
            sequence_number=entry.sequence_number,
            source_frame_ref=entry.source_frame_ref,
            timeline_placement=entry.timeline_placement,
            image=None,
            color_space=self._read_spec.color_space.upper(),
            gap=FrameGap(reason=reason, message=message),
        )


class CfrVideoTemporalFrameReader(ImageSequenceTemporalFrameReader):
    """OpenCV adapter for sources explicitly verified as constant-frame-rate."""

    implementation_id = "screph.capture.opencv_cfr_video_reader.v1"

    def read_next(self) -> DecodedFramePacket | None:
        if self._read_spec is None or self._closed:
            raise RuntimeError("Temporal frame reader is not open.")
        entries = self._read_spec.input_snapshot.entries
        if self._next_index >= len(entries):
            return None
        entry = entries[self._next_index]
        self._next_index += 1
        try:
            resolved = self._resolver.resolve(entry.source_frame_ref)
        except Exception as exc:
            return self._gap_packet(
                entry,
                FrameGapReason.SOURCE_MEMBER_MISSING,
                f"Video source could not be resolved: {exc}",
            )
        if resolved.asset_revision_id != entry.source_frame_ref.asset_revision_id:
            return self._gap_packet(
                entry,
                FrameGapReason.SOURCE_REVISION_MISMATCH,
                "Resolved source revision does not match SourceFrameRef.",
            )
        if (
            resolved.source_kind != "video_file"
            or resolved.fps <= 0
            or resolved.timestamp_quality is not TimestampQuality.DERIVED_CFR
        ):
            return self._gap_packet(
                entry,
                FrameGapReason.UNSUPPORTED_TIMESTAMP_QUALITY,
                "Video source is not explicitly verified as CFR with a positive "
                "frame rate.",
            )
        ordinal = entry.source_frame_ref.source_frame_ordinal
        if ordinal is None:
            return self._gap_packet(
                entry,
                FrameGapReason.DECODE_FAILED,
                "Video SourceFrameRef requires source_frame_ordinal.",
            )
        capture = cv2.VideoCapture(str(resolved.path))
        try:
            if not capture.isOpened():
                return self._gap_packet(
                    entry,
                    FrameGapReason.DECODE_FAILED,
                    f"Video source could not be opened: {resolved.path}",
                )
            if ordinal:
                seek_video_frame(capture, cv2, ordinal)
            verify_next_video_frame(capture, cv2, ordinal)
            ok, image = capture.read()
            if not ok or image is None:
                return self._gap_packet(
                    entry,
                    FrameGapReason.DECODE_FAILED,
                    f"Video frame {ordinal} could not be decoded: {resolved.path}",
                )
            verify_next_video_frame(capture, cv2, ordinal + 1)
        except (VideoFramePositionError, cv2.error) as exc:
            return self._gap_packet(entry, FrameGapReason.DECODE_FAILED, str(exc))
        finally:
            capture.release()
        color_space = self._read_spec.color_space.upper()
        if color_space == "RGB":
            image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        duration_ns = round(1_000_000_000 / resolved.fps)
        timestamp_ns = entry.source_frame_ref.pts_ns
        quality = TimestampQuality.EXACT_PTS
        if timestamp_ns is None:
            timestamp_ns = ordinal * duration_ns
            quality = TimestampQuality.DERIVED_CFR
        return DecodedFramePacket(
            sequence_number=entry.sequence_number,
            source_frame_ref=entry.source_frame_ref,
            timeline_placement=entry.timeline_placement,
            image=image,
            color_space=color_space,
            timestamp_ns=timestamp_ns,
            duration_ns=entry.source_frame_ref.duration_ns or duration_ns,
            timestamp_quality=quality,
        )


class PyAvVideoTemporalFrameReader(ImageSequenceTemporalFrameReader):
    """Sequential exact-PTS video reader backed by PyAV.

    A range that starts at a known PTS is decoded from the keyframe before it,
    not from the beginning of the file.
    """

    implementation_id = "screph.capture.pyav_pts_video_reader.v1"

    def __init__(self, resolver: SourceFrameResolver, *, max_pixels: int | None = None,
                 cancelled: Callable[[], bool] | None = None) -> None:
        if max_pixels is not None and (type(max_pixels) is not int or max_pixels <= 0):
            raise ValueError("Video pixel limit must be a positive integer")
        self._max_pixels = max_pixels
        self._cancelled = cancelled or (lambda: False)
        super().__init__(resolver)
        self._container = None
        self._decoded = None
        self._decoded_ordinal = -1
        self._decoded_frame = None
        self._last_pts_ns: int | None = None

    def open(self, read_spec: TemporalReadSpec) -> None:
        super().open(read_spec)
        try:
            import av
        except Exception as exc:
            super().close("pyav_unavailable")
            raise RuntimeError(f"PyAV exact-PTS reader is unavailable: {exc}") from exc
        entries = read_spec.input_snapshot.entries
        if not entries:
            return
        resolved = [self._resolver.resolve(item.source_frame_ref) for item in entries]
        paths = {item.path.resolve(strict=False) for item in resolved}
        revisions = {item.asset_revision_id for item in resolved}
        if len(paths) != 1 or len(revisions) != 1:
            super().close("mixed_video_source")
            raise ValueError("PyAV reader requires one video asset revision per snapshot.")
        ordinals = [item.source_frame_ref.source_frame_ordinal for item in entries]
        if any(item is None for item in ordinals) or ordinals != sorted(ordinals):
            super().close("non_monotonic_ordinals")
            raise ValueError("PyAV reader requires monotonically ordered frame ordinals.")
        try:
            self._container = av.open(str(next(iter(paths))))
            self._decoded = iter(self._container.decode(video=0))
        except Exception:
            super().close("video_open_failed")
            raise
        self._decoded_ordinal = -1
        self._decoded_frame = None
        self._last_pts_ns = None

    def read_next(self) -> DecodedFramePacket | None:
        if self._read_spec is None or self._closed:
            raise RuntimeError("Temporal frame reader is not open.")
        entries = self._read_spec.input_snapshot.entries
        if self._next_index >= len(entries):
            return None
        entry = entries[self._next_index]
        self._next_index += 1
        target = entry.source_frame_ref.source_frame_ordinal
        try:
            if self._decoded_ordinal < 0 and target and entry.source_frame_ref.pts_ns is not None:
                self._seek_exact(int(target), entry.source_frame_ref.pts_ns)
            frame = self._decoded_frame if self._decoded_ordinal == int(target) else None
            decoded_new_frame = False
            while self._decoded_ordinal < int(target):
                if self._cancelled():
                    return self._gap_packet(entry, FrameGapReason.DECODE_FAILED, "Video read was cancelled.")
                frame = next(self._decoded)
                if self._max_pixels is not None and not 0 < frame.width * frame.height <= self._max_pixels:
                    return self._gap_packet(entry, FrameGapReason.DECODE_FAILED,
                                            "Decoded video dimensions exceed the consumer pixel limit.")
                self._decoded_ordinal += 1
                self._decoded_frame = frame
                decoded_new_frame = True
        except StopIteration:
            return self._gap_packet(
                entry,
                FrameGapReason.DECODE_FAILED,
                f"Video ended before source frame ordinal {target}.",
            )
        except Exception as exc:
            return self._gap_packet(
                entry,
                FrameGapReason.DECODE_FAILED,
                f"PyAV decode failed at ordinal {target}: {exc}",
            )
        if frame is None:
            return self._gap_packet(
                entry,
                FrameGapReason.DECODE_FAILED,
                f"PyAV did not produce frame ordinal {target}.",
            )
        if frame.pts is None or frame.time_base is None:
            return self._gap_packet(
                entry,
                FrameGapReason.UNSUPPORTED_TIMESTAMP_QUALITY,
                f"Video frame {target} has no PTS/time_base.",
            )
        pts_ns = round(float(frame.pts * frame.time_base) * 1_000_000_000)
        if (
            decoded_new_frame
            and self._last_pts_ns is not None
            and pts_ns <= self._last_pts_ns
        ):
            return self._gap_packet(
                entry,
                FrameGapReason.NON_MONOTONIC_TIMESTAMP,
                f"Video PTS is not monotonic at ordinal {target}: {pts_ns} <= {self._last_pts_ns}.",
            )
        if decoded_new_frame:
            self._last_pts_ns = pts_ns
        if self._max_pixels is not None and not 0 < frame.width * frame.height <= self._max_pixels:
            return self._gap_packet(entry, FrameGapReason.DECODE_FAILED,
                                    "Decoded video dimensions exceed the consumer pixel limit.")
        image = frame.to_ndarray(format="bgr24")
        color_space = self._read_spec.color_space.upper()
        if color_space == "RGB":
            image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        duration_ns = None
        if frame.duration is not None:
            duration_ns = round(float(frame.duration * frame.time_base) * 1_000_000_000)
        return DecodedFramePacket(
            entry.sequence_number,
            entry.source_frame_ref,
            entry.timeline_placement,
            image,
            color_space,
            timestamp_ns=pts_ns,
            duration_ns=duration_ns,
            timestamp_quality=TimestampQuality.EXACT_PTS,
        )

    def _seek_exact(self, ordinal: int, pts_ns: int) -> None:
        """Stand on ``ordinal`` when a keyframe seek reaches its exact PTS, else on the file start.

        A frame counts only after a decoded keyframe: some containers land the
        seek between keyframes, where frames are built from missing references.
        """
        import av

        stream = self._container.streams.video[0]
        frames, keyframe = iter(self._container.decode(stream)), False
        try:
            position = int(Fraction(pts_ns, 1_000_000_000) / stream.time_base)
            self._container.seek(position, stream=stream)
            landed = next(self._container.demux(stream), None)
            if landed is not None and None not in (landed.pts, landed.dts) and landed.pts > position:
                # An index of decode times can lead to the keyframe right after the frame.
                position = landed.dts - 1
            self._container.seek(position, stream=stream)
            for frame in frames:
                if self._cancelled() or frame.pts is None or frame.time_base is None:
                    break
                keyframe = keyframe or frame.key_frame
                found_ns = round(Fraction(frame.pts) * frame.time_base * 1_000_000_000)
                if found_ns < pts_ns:
                    continue
                if found_ns == pts_ns and keyframe and not frame.is_corrupt:
                    self._decoded, self._decoded_ordinal, self._decoded_frame = frames, ordinal, frame
                    self._last_pts_ns = round(float(frame.pts * frame.time_base) * 1_000_000_000)
                    return
                break
        except av.error.FFmpegError:
            pass  # The container has no usable index; the sequential start below still works.
        path = self._container.name
        self._container.close()
        self._container = av.open(path)
        self._decoded = iter(self._container.decode(video=0))

    def close(self, reason: str) -> None:
        del reason
        if self._container is not None:
            self._container.close()
        self._container = None
        self._decoded = None
        self._decoded_ordinal = -1
        self._decoded_frame = None
        self._last_pts_ns = None
        super().close("closed")


__all__ = [
    "DecodedFramePacket",
    "CfrVideoTemporalFrameReader",
    "CapturedFrameTemporalReader",
    "FrameGap",
    "FrameGapReason",
    "ImageSequenceTemporalFrameReader",
    "PyAvVideoTemporalFrameReader",
    "ResolvedFrameSource",
    "SourceFrameResolver",
    "TemporalFrameReader",
    "TemporalInputEntry",
    "TemporalInputSnapshot",
    "TemporalReadSpec",
    "TimestampQuality",
    "read_image_file",
]
