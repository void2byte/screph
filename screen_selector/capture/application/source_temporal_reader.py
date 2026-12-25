"""Bridge exact source sessions into the temporal reader port."""

from __future__ import annotations

import threading
from collections.abc import Callable

from runtime.sources import (
    SourceFrame,
    SourceGap,
    SourceProvider,
    SourceSpec,
)

SOURCE_TEMPORAL_READER_ID = "screph.capture.runtime_temporal_reader.v1"


class SourceTemporalFrameReader:
    """Pull a bounded source through the existing temporal reader API.

    The adapter is deliberately stream-only.  It preserves the Workbench frame
    identity through callbacks while the Temporal owner receives its existing
    ``DecodedFramePacket`` and ``SourceFrameRef`` contracts.
    """

    implementation_id = SOURCE_TEMPORAL_READER_ID

    def __init__(
        self,
        *,
        source_provider: SourceProvider,
        source_spec: SourceSpec,
        session_id: str,
        frame_callback: Callable[[SourceFrame], None] | None = None,
        gap_callback: Callable[[SourceGap], None] | None = None,
    ) -> None:
        if not isinstance(source_provider, SourceProvider):
            raise TypeError("source_provider must implement SourceProvider")
        if not isinstance(source_spec, SourceSpec):
            raise TypeError("source_spec must be a SourceSpec")
        normalized_session = str(session_id or "").strip()
        if not normalized_session:
            raise ValueError("session_id must not be empty")
        if frame_callback is not None and not callable(frame_callback):
            raise TypeError("frame_callback must be callable")
        if gap_callback is not None and not callable(gap_callback):
            raise TypeError("gap_callback must be callable")
        self._source_provider = source_provider
        self._source_spec = source_spec
        self._session_id = normalized_session
        self._frame_callback = frame_callback
        self._gap_callback = gap_callback
        self._source_session = None
        self._opened = False
        self._opening = False
        self._reading = False
        self._reader_thread: threading.Thread | None = None
        self._closed = False
        self._stop_requested = threading.Event()
        self._cleanup_complete = True
        self._lock = threading.RLock()

    @property
    def cleanup_complete(self) -> bool:
        """Cached proof; a stop request alone never releases the source."""
        return self._cleanup_complete

    def request_stop(self, reason: str = "runtime_temporal_reader_stopped") -> None:
        self._stop_requested.set()
        source_session = self._source_session
        if source_session is not None:
            source_session.request_stop(str(reason))

    def open(self, read_spec) -> None:
        from screen_selector.capture.application.temporal_reader import (
            TemporalReadSpec,
        )

        if not isinstance(read_spec, TemporalReadSpec):
            raise TypeError("read_spec must be a TemporalReadSpec")
        if read_spec.decode_implementation_id != self.implementation_id:
            raise ValueError("Temporal source reader implementation mismatch")
        if read_spec.input_snapshot.entries:
            raise ValueError(
                "Temporal source reader requires an empty streaming snapshot"
            )
        if read_spec.color_space.upper() != "BGR":
            raise ValueError("Temporal source reader publishes BGR only")
        with self._lock:
            if self._opening or self._source_session is not None:
                raise RuntimeError("Temporal source reader is already open")
            if self._closed or self._stop_requested.is_set():
                raise RuntimeError("Temporal source reader was stopped before open")
            self._opening = True
            self._cleanup_complete = False
            self._opened = False
            self._reader_thread = threading.current_thread()
        try:
            source_session = self._source_provider.open_source(
                self._source_spec,
                session_id=self._session_id,
            )
        except BaseException:
            with self._lock:
                self._opening = False
                self._cleanup_complete = True
            raise
        with self._lock:
            self._opening = False
            self._source_session = source_session
            self._opened = True
            closed = self._closed or self._stop_requested.is_set()
        if closed:
            self.close("reader_closed_during_open")

    def read_next(self):
        with self._lock:
            if not self._opened:
                raise RuntimeError("Temporal source reader is not open")
            current = threading.current_thread()
            if self._reader_thread is not None and self._reader_thread is not current:
                raise RuntimeError("Temporal source reader belongs to another thread")
            if self._reading:
                raise RuntimeError("Temporal source reader does not allow reentrant reads")
            self._reader_thread = current
            self._reading = True
            source_session = self._source_session
        try:
            with self._lock:
                if (
                    self._closed
                    or self._stop_requested.is_set()
                    or source_session is None
                ):
                    return None
            try:
                packet = source_session.read_next(timeout=0.5)
            except RuntimeError:
                with self._lock:
                    if self._closed or self._stop_requested.is_set():
                        return None
                raise
            with self._lock:
                if self._closed or self._stop_requested.is_set():
                    return None
            if packet is None:
                return None
            if isinstance(packet, SourceGap):
                self._validate_gap_identity(packet)
                if self._gap_callback is not None:
                    self._gap_callback(packet)
                return self._gap_packet(packet)
            if not isinstance(packet, SourceFrame):
                raise TypeError(
                    "Source returned unsupported packet "
                    f"{type(packet).__name__}"
                )
            self._validate_frame_identity(packet)
            if self._frame_callback is not None:
                self._frame_callback(packet)
            return self._decoded_packet(packet)
        finally:
            with self._lock:
                self._reading = False
                closed = self._closed or self._stop_requested.is_set()
            if closed:
                self.close("reader_cancelled")

    def close(self, reason: str) -> None:
        self.request_stop(str(reason or "runtime_temporal_reader_closed"))
        with self._lock:
            self._closed = True
            source_session = self._source_session
            owns_source = self._reader_thread in (None, threading.current_thread())
            if source_session is None:
                self._cleanup_complete = not self._opening and not self._reading
                return
        if not owns_source:
            return
        source_session.close(str(reason or "runtime_temporal_reader_closed"))
        if source_session.cleanup_complete is not True:
            raise RuntimeError("Temporal source cleanup is incomplete")
        with self._lock:
            if self._source_session is source_session:
                self._source_session = None
                self._cleanup_complete = not self._opening and not self._reading

    def _validate_frame_identity(self, frame: SourceFrame) -> None:
        ref = frame.frame_ref
        if ref.session_id != self._session_id:
            raise ValueError("Source frame belongs to another session")
        if ref.source_id != self._source_spec.source_id:
            raise ValueError("Source frame belongs to another source")
        if (
            ref.coordinate_space_revision
            != self._source_spec.coordinate_space.revision
        ):
            raise ValueError("Source coordinate-space revision changed")
        if (
            frame.width != self._source_spec.coordinate_space.width
            or frame.height != self._source_spec.coordinate_space.height
        ):
            raise ValueError("Source frame dimensions changed")
        if frame.pixel_format.lower() != "bgra8":
            raise ValueError("Temporal source reader requires exact bgra8 frames")

    def _validate_gap_identity(self, gap: SourceGap) -> None:
        if gap.session_id != self._session_id:
            raise ValueError("Source gap belongs to another session")
        if gap.source_id != self._source_spec.source_id:
            raise ValueError("Source gap belongs to another source")

    def _decoded_packet(self, frame: SourceFrame):
        import numpy as np

        from screen_selector.capture.application.temporal_reader import (
            DecodedFramePacket,
            TimestampQuality,
        )
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        rows = np.frombuffer(frame.pixels, dtype=np.uint8)[
            : frame.stride * frame.height
        ].reshape(
            frame.height,
            frame.stride,
        )
        bgra = rows[:, : frame.width * 4].reshape(frame.height, frame.width, 4)
        bgr = np.ascontiguousarray(bgra[:, :, :3])
        frame_ref = frame.frame_ref
        if self._source_spec.kind.is_live:
            timestamp_ns = frame_ref.captured_at_ns
            quality = (
                TimestampQuality.CAPTURED_MONOTONIC
                if timestamp_ns is not None
                else TimestampQuality.UNAVAILABLE
            )
        else:
            declared_quality = str(
                self._source_spec.details.get("timestamp_quality") or ""
            ).strip()
            quality = (
                TimestampQuality(declared_quality)
                if declared_quality
                else TimestampQuality.UNAVAILABLE
            )
            timestamp_ns = (
                frame_ref.media_timestamp_ns
                if quality is not TimestampQuality.UNAVAILABLE
                else None
            )
        return DecodedFramePacket(
            sequence_number=frame_ref.sequence,
            source_frame_ref=SourceFrameRef(
                asset_id=self._source_spec.source_id,
                asset_revision_id=self._source_spec.source_revision,
                source_frame_ordinal=frame_ref.sequence,
                pts_ns=frame_ref.media_timestamp_ns,
            ),
            timeline_placement=None,
            image=bgr,
            color_space="BGR",
            timestamp_ns=timestamp_ns,
            timestamp_quality=quality,
        )

    def _gap_packet(self, gap: SourceGap):
        from screen_selector.capture.application.temporal_reader import (
            DecodedFramePacket,
            FrameGap,
            FrameGapReason,
            TimestampQuality,
        )
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        return DecodedFramePacket(
            sequence_number=gap.sequence,
            source_frame_ref=SourceFrameRef(
                asset_id=self._source_spec.source_id,
                asset_revision_id=self._source_spec.source_revision,
                source_frame_ordinal=gap.sequence,
            ),
            timeline_placement=None,
            image=None,
            color_space="BGR",
            timestamp_quality=TimestampQuality.UNAVAILABLE,
            gap=FrameGap(
                FrameGapReason.SOURCE_GAP,
                f"{gap.reason}: {gap.detail}",
            ),
        )


__all__ = [
    "SOURCE_TEMPORAL_READER_ID",
    "SourceTemporalFrameReader",
]
