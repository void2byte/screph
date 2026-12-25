"""Bounded live packet reader with explicit backpressure and shutdown."""

from __future__ import annotations

from collections import deque
from threading import Condition, Event

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    FrameGap,
    FrameGapReason,
    TemporalReadSpec,
)


class LiveBackpressureError(RuntimeError):
    pass


class LiveTemporalFrameReader:
    implementation_id = "screph.capture.live_packet_reader.v1"

    def __init__(self, *, capacity: int = 4, backpressure_policy: str = "reject") -> None:
        if capacity <= 0:
            raise ValueError("Live temporal reader capacity must be positive.")
        self.capacity = int(capacity)
        if backpressure_policy not in {"reject", "drop_oldest", "drop_newest"}:
            raise ValueError(f"Unsupported live backpressure policy: {backpressure_policy!r}.")
        self.backpressure_policy = backpressure_policy
        self._condition = Condition()
        self._queue: deque[DecodedFramePacket] = deque()
        self._pending_gaps: deque[DecodedFramePacket] = deque()
        self._open = False
        self._finished = False
        self._last_sequence = -1
        self._opened_event = Event()
        self.dropped_count = 0

    def open(self, read_spec: TemporalReadSpec) -> None:
        if read_spec.decode_implementation_id != self.implementation_id:
            raise ValueError("Live temporal reader implementation mismatch.")
        with self._condition:
            if self._open:
                raise RuntimeError("Live temporal reader is already open.")
            self._open = True
            self._finished = False
            self._queue.clear()
            self._pending_gaps.clear()
            self._last_sequence = -1
            self.dropped_count = 0
            self._opened_event.set()

    def wait_until_open(self, timeout: float | None = None) -> bool:
        return self._opened_event.wait(timeout)

    def push(self, packet: DecodedFramePacket) -> None:
        with self._condition:
            if not self._open or self._finished:
                raise RuntimeError("Live temporal reader is not accepting packets.")
            if packet.sequence_number <= self._last_sequence:
                raise ValueError(
                    f"Live packet sequence must increase: {packet.sequence_number} "
                    f"<= {self._last_sequence}."
                )
            if len(self._queue) >= self.capacity:
                if self.backpressure_policy == "reject":
                    raise LiveBackpressureError(
                        f"Live temporal queue is full ({self.capacity}); packet was not accepted."
                    )
                dropped = self._queue.popleft() if self.backpressure_policy == "drop_oldest" else packet
                self._pending_gaps.append(_backpressure_gap(dropped, self.backpressure_policy))
                self.dropped_count += 1
                self._last_sequence = packet.sequence_number
                if self.backpressure_policy == "drop_newest":
                    self._condition.notify()
                    return
            self._queue.append(packet)
            self._last_sequence = packet.sequence_number
            self._condition.notify()

    def finish(self) -> None:
        with self._condition:
            self._finished = True
            self._condition.notify_all()
            self._opened_event.clear()

    def read_next(self) -> DecodedFramePacket | None:
        with self._condition:
            if not self._open:
                raise RuntimeError("Live temporal reader is not open.")
            while not self._queue and not self._pending_gaps and not self._finished:
                self._condition.wait()
            if self._pending_gaps and (
                not self._queue
                or self._pending_gaps[0].sequence_number < self._queue[0].sequence_number
            ):
                return self._pending_gaps.popleft()
            if self._queue:
                return self._queue.popleft()
            return None

    def close(self, reason: str) -> None:
        del reason
        with self._condition:
            self._finished = True
            self._open = False
            self._queue.clear()
            self._pending_gaps.clear()
            self._condition.notify_all()
            self._opened_event.clear()


def _backpressure_gap(packet: DecodedFramePacket, policy: str) -> DecodedFramePacket:
    return DecodedFramePacket(
        packet.sequence_number,
        packet.source_frame_ref,
        packet.timeline_placement,
        None,
        packet.color_space,
        packet.timestamp_ns,
        packet.duration_ns,
        packet.timestamp_quality,
        FrameGap(
            FrameGapReason.LIVE_BACKPRESSURE_DROP,
            f"Live frame was dropped by explicit {policy} backpressure policy.",
        ),
        source_generation=packet.source_generation,
    )


__all__ = ["LiveBackpressureError", "LiveTemporalFrameReader"]
