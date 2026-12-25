"""A producer can wait for a frame without spending the caller's reply budget."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from time import sleep

import pytest

from runtime.transport import zenoh_link
from runtime.host_capture import session as capture
from runtime.host_capture.channels import RecordingChannel
from runtime.host_capture.protocol import CaptureError, MAX_BODY, VERSION, message, parse
from runtime.host_execution.assigned_channel import AssignedChannel
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.session import ExecutionSession
from runtime.host_execution.testing import RecordingDrag, offer
from tests.test_runtime_host_capture import Tape, endpoint, open_tape


def paired(stack, handler, *, owner=None):
    lane = AssignedChannel((zenoh_link.LOOPBACK, *offer(owner or stack, handler)), response_limit=MAX_BODY)
    stack.callback(lane.close)
    return lane


def test_pending_at_source_limit_arrives_before_host_deadline_then_frame_and_independent_stop(tmp_path):
    tape, device = Tape(), RecordingDrag()
    publisher = endpoint(tape, encoding="zstd")
    ready, finish = Event(), Event()
    reads, original = [], tape.read_next

    def read(timeout):
        reads.append(timeout)
        if len(reads) == 1:
            sleep(timeout)
            return None
        if len(reads) == 3:
            ready.set()
            assert finish.wait(5)
        return original(timeout)

    tape.read_next = read
    with ExitStack() as stack:
        node = ExecutionNode(tmp_path, resource=device.resource, open_pair=lambda _: (publisher, device),
                             run="run", release="project.1", clock_ns=lambda: 105)
        stack.callback(node.close)

        def deliver(body):
            answer = node.capture(body)
            if parse(answer)[0]["result"] == "pending":
                sleep(.07)  # Delayed reply from the original incident reproduction.
            return answer

        frames = open_tape(paired(stack, deliver), encoding="zstd")
        commands = paired(stack, lambda body: node.exchange("commands", body))
        control = paired(stack, lambda body: node.exchange("control", body))
        with ExecutionSession(frames, commands, control, run_id="run", release="project.1") as session:
            assert session.read_next(.8) is None and 0 < reads[0] < .73
            frame = session.read_next(2)
            assert frame.frame_ref.sequence == 1 and frame.frame_ref.session_id == session.session_id
            with ThreadPoolExecutor(1) as pool:
                waiting = pool.submit(session.read_next, 8)
                try:
                    assert ready.wait(3)
                    session.request_stop("operator")
                    assert device.cancelled.wait(3) and not waiting.done()
                finally:
                    finish.set()
                assert waiting.result(timeout=3) is None
        assert session.cleanup_complete and session.executor.revoked
        assert session.executor.stop_report.reason == "execution.stopped"
        assert len(reads) == 3 and not device.calls and tape.cleanup_complete


def test_completed_read_survives_slow_decode_and_next_frame_is_available(monkeypatch):
    tape = Tape()
    with open_tape(RecordingChannel(endpoint(tape))) as session:
        now = 0

        def decode(*args):
            nonlocal now
            pixels = original(*args)
            now += 1_000_000_001
            return pixels

        original = capture._decode
        monkeypatch.setattr(capture, "perf_counter_ns", lambda: now)
        monkeypatch.setattr(capture, "_decode", decode)
        assert session.read_next(1).frame_ref.sequence == 1
        assert session.read_next(1).frame_ref.sequence == 2


def test_read_budget_spent_locally_does_not_close_or_skip_a_request(monkeypatch):
    tape = Tape()
    with open_tape(RecordingChannel(endpoint(tape))) as session:
        with monkeypatch.context() as clock:
            clock.setattr(capture, "perf_counter_ns", iter((0, 1_000_000_001)).__next__)
            assert session.read_next(1) is None
        assert session.read_next(1).frame_ref.sequence == 1
    assert session.cleanup_complete


def test_busy_reply_does_not_close_the_stream():
    class Busy(RecordingChannel):
        def exchange(self, request, timeout, stop):
            header, _ = parse(request)
            if header["index"] == 1:
                # The reply of a node package before 24.12.2026 to a read during input.
                self._publisher._next += 1
                return message(dict(version=VERSION, request_id=header["request_id"], result="error",
                                    binding=header["binding"], reason="capture.execution.busy"))
            return super().exchange(request, timeout, stop)

    tape = Tape()
    with open_tape(Busy(endpoint(tape))) as session:
        with pytest.raises(CaptureError, match="capture.execution.busy"):
            session.read_next(1)
        assert session.read_next(1).frame_ref.sequence == 1
    assert session.cleanup_complete


@pytest.mark.parametrize("failure", ["deadline", "disconnected"])
def test_real_transport_failure_keeps_first_read_reason(failure):
    tape = Tape()
    publisher = endpoint(tape)
    with ExitStack() as stack:
        stack.callback(publisher.close)
        owner = stack.enter_context(ExitStack())

        def deliver(body):
            answer = publisher.exchange(body)
            if parse(answer)[0]["result"] == "frame":
                sleep(.65)
            return answer

        lane = paired(stack, deliver, owner=owner)
        with pytest.raises(CaptureError) as error, open_tape(lane) as session:
            if failure == "disconnected":
                # Drop the actual TLS peer, without calling the host-side channel's close.
                owner.close()
            session.read_next(.3 if failure == "deadline" else 3)
        assert error.value.code == "capture." + failure
        assert not session.cleanup_complete and session.read_next() is None
        assert tape.frames == (1 if failure == "deadline" else 0)


@pytest.mark.parametrize(("available", "expected"), [(9, 3), (2, 2), (1, 1)])
def test_a_direct_read_skips_frames_queued_before_it_and_keeps_the_last_one_of_a_still_screen(available, expected):
    """A frame captured before the request was sent over the link only to be discarded by the caller."""
    tape = Tape()
    publisher, original = endpoint(tape), tape.read_next
    tape.read_next = lambda timeout: original(timeout) if tape.frames < available else None

    class Direct(RecordingChannel):
        def exchange(self, request, timeout, stop):
            return self._publisher.exchange(request, prefer_after_ns=250)

    with open_tape(Direct(publisher)) as session:
        assert session.read_next(2).frame_ref.sequence == expected
        if available > expected:
            # Every newer frame is delivered. None is skipped without the caller's boundary.
            assert session.read_next(2).frame_ref.sequence == expected + 1
