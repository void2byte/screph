"""Host-side SourceSession. No native capture, GUI or input imports."""

from __future__ import annotations

from math import ceil, isfinite
from threading import Event, Lock
from time import perf_counter_ns
from uuid import uuid4

from runtime.inspection import FrameReference
from runtime.sources import SourceFrame, SourceGap
from screph_client.framing import decode_buffers

from .protocol import Binding, CaptureError, VERSION, message, number, parse, require, token


def _timeout(value):
    require(type(value) in (float, int) and 0 < value <= 120 and isfinite(value), "invalid_timeout")
    return ceil(value * 1000)


def _decode(binding, row, payload):
    array = row["array"]
    expected = [binding.height, binding.width, 3]
    require(isinstance(array, dict) and array.get("shape") == expected
            and all(type(n) is int for n in array["shape"]) and array.get("encoding") == binding.encoding
            and number(array.get("length"), 1) and array["length"] == len(payload), "invalid_array")
    (_, pixels), = decode_buffers([array], payload)
    return pixels


class HostCaptureSession:
    """A failed stream is never reused. Each stream has its own generation and request counter."""

    def __init__(self, channel, *, node, slot, kind, encoding="raw", timeout=30):
        self._channel = channel
        self._stop = Event()
        self._abort_read = Event()
        self._reader = Lock()
        self._closed = False
        self._cleanup = False
        self._index = 0
        self._sequence = -1
        self._frame_id = None
        self._captured = -1
        self._digest = ""
        try:
            row, data, _ = self._request("open", _timeout(timeout))
            require(row["result"] == "opened" and not data, "not_open")
            self.binding = b = Binding(**row["source"])
            require((b.node, b.slot, b.kind, b.encoding) == (node, slot, kind, encoding)
                    and row["binding"] == b.digest, "assignment_changed")
            self._digest = b.digest
            self.session_id = b.session_id
            self.spec = b.spec()
        except BaseException:
            try:
                channel.close()
            except CaptureError:
                pass  # Keep the error that prevented acquiring the source.
            raise

    def _request(self, op, timeout_ms, *, deadline_ns=None):
        # The producer waits in its own clock. Keep part of the one caller budget
        # for publishing, transport and verification, without adding a delay.
        wait_ms = timeout_ms - min(timeout_ms // 4, 500) if op == "read" else timeout_ms
        rid = uuid4().hex
        request = message(dict(version=VERSION, op=op, binding=self._digest, index=self._index,
                               request_id=rid, timeout_ms=wait_ms))
        start = perf_counter_ns()
        remaining = (deadline_ns - start) / 1e9 if deadline_ns is not None else timeout_ms / 1000
        require(remaining > 0, "deadline")
        self._index += 1
        response = self._channel.exchange(request, remaining, self._abort_read if op == "read" else None)
        received = perf_counter_ns()
        row, data = parse(response)
        require(row.get("version") == VERSION and row.get("request_id") == rid, "response_changed")
        require(not self._digest or row.get("binding") == self._digest, "binding_changed")
        if row.get("result") == "error":
            reason = row.get("reason")
            raise CaptureError(reason if token(reason) and reason.startswith("capture.") else "capture.node_error")
        metrics = dict(received_at_ns=received, roundtrip_ns=received - start, response_bytes=len(response))
        return row, data, metrics

    def read_next(self, timeout=None):
        timeout = 10 if timeout is None else timeout
        timeout_ms = _timeout(timeout)
        deadline = perf_counter_ns() + int(timeout * 1e9)
        require(self._reader.acquire(blocking=False), "reader_busy")
        try:
            if self._stop.is_set():
                return None
            index = self._index
            try:
                row, data, metrics = self._request("read", timeout_ms, deadline_ns=deadline)
                packet = self._packet(row, data, metrics)
            except Exception as error:
                if isinstance(error, CaptureError) and error.code == "capture.deadline" and index == self._index:
                    return None  # The caller budget elapsed before the channel received a request.
                if self._stop.is_set() and isinstance(error, CaptureError) and error.code == "capture.stopped":
                    return None
                # A busy reply consumed its envelope, but the channel and source
                # are still live. The caller decides when another read is useful.
                # Node packages before 24.12.2026 send execution.busy for a read during input.
                if isinstance(error, CaptureError) and error.code in (
                        "capture.execution.busy", "capture.reader_busy", "capture.no_frame"):
                    raise
                self._stop.set()
                if isinstance(error, CaptureError):
                    raise
                raise CaptureError("capture.invalid_response") from error
            return None if self._stop.is_set() else packet
        finally:
            self._reader.release()

    def _packet(self, row, data, metrics):
        kind = row["result"]
        if kind == "pending":
            require(not data)
            return None
        seq = row["sequence"]
        require(number(seq) and seq > self._sequence, "sequence")
        self._sequence = seq
        if kind == "gap":
            require(not data)
            return SourceGap(self.session_id, self.spec.source_id, seq, "source_gap",
                                    "The assigned source reported a gap.")
        require(kind == "frame" and token(row["frame_id"]))
        require(row["frame_id"] != self._frame_id, "frame_repeated")
        stamp = row["captured_at_ns"]
        require(number(stamp) and stamp > self._captured, "stale")
        require(all(number(row[k]) for k in ("gap_count", "capture_ns", "encode_ns")))
        b = self.binding
        start = perf_counter_ns()
        pixels = _decode(b, row, data)
        metrics.update(decode_ns=perf_counter_ns() - start, capture_ns=row["capture_ns"],
                       encode_ns=row["encode_ns"], payload_bytes=len(data))
        self._captured = stamp
        self._frame_id = row["frame_id"]
        ref = FrameReference(self.session_id, self.spec.source_id, b.generation + "." + row["frame_id"],
                              seq, b.geometry, captured_at_ns=stamp,
                              metadata={"node": b.node, "clock": b.clock, "timestamp_origin": b.timestamp_origin})
        packet = SourceFrame(ref, b.width, b.height, b.width * 3, "bgr8", pixels, metadata=metrics)
        require(packet.pixel_checksum == row.get("xxh3_128"), "pixel_checksum")
        if row["gap_count"]:
            return SourceGap(self.session_id, self.spec.source_id, seq, "source_gap",
                                    "The frame followed an unresolved gap.")
        return packet

    @property
    def cleanup_complete(self):
        return self._cleanup

    def finish_reads(self):
        """Refuse new frames while a paired STOP completes the in-flight exchange on its original deadline."""
        self._stop.set()

    def request_stop(self, reason):
        self.finish_reads()
        self._abort_read.set()

    def close(self, reason):
        if not self._stop.is_set():
            self.request_stop(reason)
        with self._reader:
            if self._closed:
                return
            self._closed = True
            try:
                row, data, _ = self._request("close", 10_000)
                require(not data and row["result"] == "closed" and row["cleanup_complete"] is True,
                        "cleanup_incomplete")
            finally:
                self._channel.close()
            self._cleanup = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        try:
            self.close("owner finished")
        except CaptureError:
            if exc_type is None:
                raise
