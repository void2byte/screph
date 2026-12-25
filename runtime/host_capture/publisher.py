"""One serial endpoint for one already opened, owner-authorized source."""

from dataclasses import asdict
from threading import Lock
from time import monotonic, perf_counter_ns
from uuid import uuid4

import numpy as np

from runtime.sources import SourceFrame, SourceGap, SourceSession, frame_checksum
from screph_client.framing import encode_arrays

from .protocol import Binding, CaptureError, VERSION, message, number, parse, require, token


def _bgr(packet):
    channels = {"bgr8": 3, "bgra8": 4}.get(packet.pixel_format)
    require(channels and packet.stride >= packet.width * channels
            and len(packet.pixels) == packet.stride * packet.height, "invalid_pixels")
    data = packet.pixels
    if channels != 3 or packet.stride != packet.width * 3:
        # A dense BGR recording can be replayed on an application host without the capture library.
        from screph_capture.bgr import packed_bgr
        data = packed_bgr(data, packet.width, packet.height, packet.stride, channels)
    return np.frombuffer(data, np.uint8).reshape(packet.height, packet.width, 3)


# The capture pool holds the frames that followed the previous read. Sending one costs the caller a whole
# transfer it then discards. A screen that does not change keeps its queued frame after this wait.
FRESH_WAIT_S = .25


class ReadLimit:
    """One owner-side budget. Consume before touching a source, even on a failed or empty read."""

    def __init__(self, maximum):
        require(number(maximum, 1), "invalid_read_limit")
        self._remaining = maximum
        self._lock = Lock()

    def reserve(self):
        with self._lock:
            require(self._remaining > 0, "read_limit")
            self._remaining -= 1


class FramePublisher:
    """The host cannot change the window, query another source or send input on this channel."""

    def __init__(self, source: SourceSession, *, node, slot, session_id, clock, timestamp_origin,
                 origin=(0, 0), encoding="raw"):
        self._source, self._spec = source, source.spec
        space = self._spec.coordinate_space
        require(self._spec.roi is None and (space.origin, space.unit) == ("top_left", "physical_pixel"),
                "unsupported_space")
        self.binding = Binding(node, slot, session_id, uuid4().hex, self._spec.kind.value,
                               self._spec.source_revision, space.revision, *origin, space.width, space.height,
                               clock, timestamp_origin, encoding)
        self._next = 0
        self._sequence = -1
        self._captured = -1
        self._frame_id = None
        self.closed = False

    def close(self):
        if not self.closed:
            self.closed = True
            self._source.close("capture channel closed")
        return self._source.cleanup_complete

    def exchange(self, body, *, after_ns=None, prefer_after_ns=None, stopped=None, reads_only=False):
        """Only the node may supply a completion boundary in the source clock.

        ``prefer_after_ns`` skips frames queued before the request while a newer one arrives in time.

        A remote read carries neither a timestamp nor a selectable clock.
        ``reads_only``: a command owns the device, so the source is neither opened nor closed now.
        """
        header, payload = parse(body)
        rid = header.get("request_id")
        require(not self.closed and not payload and token(rid) and header.get("version") == VERSION)
        reply = dict(version=VERSION, request_id=rid, binding=self.binding.digest)
        try:
            expected = {"version", "request_id", "op", "binding", "index", "timeout_ms"}
            require(set(header) == expected and number(header["index"]) and header["index"] == self._next,
                    "request_order")
            require(number(header["timeout_ms"], 1, 120_000), "invalid_timeout")
            require(not reads_only or (header["op"] == "read" and self._next > 0), "not_read")
            self._next += 1
            if header["index"] == 0:
                require(header["op"] == "open" and header["binding"] == "", "not_open")
                return message(dict(reply, result="opened", source=asdict(self.binding)))
            require(header["binding"] == self.binding.digest, "binding_changed")
            if header["op"] == "close":
                return message(dict(reply, result="closed", cleanup_complete=self.close()))
            require(header["op"] == "read", "unknown_operation")
            return self._read(reply, header["timeout_ms"] / 1000, after_ns, prefer_after_ns, stopped)
        except CaptureError as error:
            return message(dict(reply, result="error", reason=str(error)))
        except Exception:
            return message(dict(reply, result="error", reason="capture.source_error"))

    def _read(self, reply, timeout, after_ns, prefer_after_ns, stopped):
        require(all(edge is None or number(edge) for edge in (after_ns, prefer_after_ns)), "invalid_boundary")
        start = perf_counter_ns()
        deadline = monotonic() + timeout
        fresh_by = min(deadline, monotonic() + FRESH_WAIT_S)
        queued = None
        b = self.binding
        while True:
            if stopped is not None and stopped.is_set():
                raise CaptureError("capture.stopped")
            remaining = (fresh_by if queued else deadline) - monotonic()
            if remaining <= 0:
                if queued:
                    packet, ref, captured = queued
                    break
                return message(dict(reply, result="pending"))
            require(self._source.spec == self._spec, "source_changed")
            packet = self._source.read_next(remaining)
            captured = perf_counter_ns()
            if stopped is not None and stopped.is_set():
                raise CaptureError("capture.stopped")
            require(self._source.spec == self._spec, "source_changed")
            if packet is None:
                if queued:
                    packet, ref, captured = queued
                    break
                return message(dict(reply, result="pending"))
            require(isinstance(packet, (SourceFrame, SourceGap)), "invalid_packet")
            ref = packet.frame_ref if isinstance(packet, SourceFrame) else packet
            require(ref.session_id == b.session_id and ref.source_id == self._spec.source_id, "source_changed")
            require(number(ref.sequence) and ref.sequence > self._sequence, "sequence")
            self._sequence = ref.sequence
            if isinstance(packet, SourceFrame):
                require((ref.coordinate_space_revision, packet.width, packet.height) == (b.geometry, b.width, b.height),
                        "geometry_changed")
            if isinstance(packet, SourceGap) or ref.gap_count:
                return message(dict(reply, result="gap", sequence=ref.sequence))
            require(token(ref.frame_id) and ref.frame_id != self._frame_id, "frame_repeated")
            require(number(ref.captured_at_ns) and ref.captured_at_ns > self._captured, "stale")
            self._captured, self._frame_id = ref.captured_at_ns, ref.frame_id
            # A queued sample can arrive after the effect despite originating before it.
            # Only consume consecutive source frames. Never hide a gap or encode stale pixels.
            if after_ns is None or ref.captured_at_ns > after_ns:
                if prefer_after_ns is None or ref.captured_at_ns > prefer_after_ns:
                    break
                queued = packet, ref, captured
        pixels = _bgr(packet)
        digest = (packet.pixel_checksum if packet.pixel_format == "bgr8" and packet.stride == packet.width * 3
                  else frame_checksum(memoryview(pixels)))
        arrays, data = encode_arrays([pixels], encoding=b.encoding)
        return message(dict(reply, result="frame", sequence=ref.sequence, frame_id=ref.frame_id,
                            captured_at_ns=ref.captured_at_ns, gap_count=ref.gap_count, array=arrays[0],
                            xxh3_128=digest, capture_ns=captured - start, encode_ns=perf_counter_ns() - captured),
                       data)
