"""One pull per decision. Never open a native window, acquire the desktop or submit input."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import subprocess
import sys
from threading import Event
from zipfile import ZipFile

import pytest

from runtime.host_capture.channels import ZenohChannel, RecordingChannel
from runtime.host_capture.protocol import CaptureError, message, parse
from runtime.host_capture.publisher import FramePublisher
from runtime.host_capture.session import HostCaptureSession
from runtime.host_capture.ssh import WindowsSshTarget
from runtime.host_capture.window import WindowSource
from runtime.inspection import FrameReference
from runtime.program.history import HistoryView, RunHistory
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from runtime.sources import CoordinateSpace, SourceFrame, SourceGap, SourceSpec
from screph_capture.window_provider_factory import create_window_capture_session
from screph_client.framing import encodings
from tests.test_window_capture_session import BlockingCall, FakeProvider


class Tape:
    def __init__(self, value=1):
        self.value = value
        self.spec = SourceSpec("camera", "image_series", "tape", "clip-1",
                                      CoordinateSpace("pixels", "v2", 2, 2))
        self.frames = 0
        self.cleanup_complete = False

    def read_next(self, timeout=None):
        self.frames += 1
        ref = FrameReference("session", "camera", str(self.frames), self.frames, "v2", self.frames * 100)
        row = bytes([self.value, 2, 3, 255, 4, 5, 6, 255, 88, 88])
        return SourceFrame(ref, 2, 2, 10, "bgra8", row * 2)

    def close(self, reason):
        self.cleanup_complete = True

    request_stop = close


def endpoint(tape, *, slot="left", encoding="raw"):
    return FramePublisher(tape, node="workcell", slot=slot, session_id="session", encoding=encoding,
                          clock="recording", timestamp_origin="sequence", origin=(-1200, 100))


def open_tape(channel, slot="left", encoding="raw"):
    return HostCaptureSession(channel, node="workcell", slot=slot, kind="image_series", encoding=encoding)


@pytest.mark.parametrize("codec", encodings())
def test_padded_bgra_same_size_same_local_ids_are_independent(tmp_path, codec, request):
    first, second = Tape(1), Tape(9)
    with (open_tape(RecordingChannel(endpoint(first, encoding=codec)), encoding=codec) as a,
          open_tape(RecordingChannel(endpoint(second, slot="right", encoding=codec)), "right", codec) as b):
        with ThreadPoolExecutor(2) as pool:
            fa, fb = [pool.submit(session.read_next, 2) for session in (a, b)]
            left, right = fa.result(), fb.result()
        assert a.spec.source_id != b.spec.source_id
        assert left.frame_ref.frame_id != right.frame_ref.frame_id
        assert left.frame_ref.sequence == right.frame_ref.sequence == 1
        assert left.pixels == bytes([1, 2, 3, 4, 5, 6] * 2)
        assert right.pixels == bytes([9, 2, 3, 4, 5, 6] * 2)
        assert a.binding.physical_point(1, 1) == (-1199, 101)
        with pytest.raises(CaptureError, match="outside_source"):
            a.binding.physical_point(2, 0)
        a.request_stop("owner")
        assert a.read_next() is None
        a.close("owner")
        assert first.cleanup_complete and not second.cleanup_complete
        assert b.read_next().frame_ref.captured_at_ns == 200 and first.frames == 1
        history = RunHistory(tmp_path / "r.db", run_id="run", versions={"v": 1}, fields=("transfer",))
        request.addfinalizer(history.close)
        args = dict(run_id="run", session_id=b.session_id, source=b,
                    recognize=lambda p: Observation(p.frame_ref, {}), history=history)
        with pytest.raises(ValueError, match="observation_only"):
            ProgramSession(**args, executor=object())
        result = ProgramSession(**args).step(lambda _: Decision("observe"), timeout=2)
        assert result.status == "skipped"
        evidence = HistoryView.open(history.path).step(result.step_id)["events"][1]["data"]
        assert evidence["frame"]["clock"] == "recording" and evidence["frame"]["captured_at_ns"] == 300
        assert evidence["transfer"]["received_at_ns"] > 0 and evidence["transfer"]["payload_bytes"] > 0
        assert "pixels" not in json.dumps(evidence)
    assert a.cleanup_complete and b.cleanup_complete


class Change(RecordingChannel):
    alter = None

    def exchange(self, request, timeout, stop):
        data = super().exchange(request, timeout, stop)
        if self.alter and parse(request)[0]["op"] == "read":
            header, pixels = parse(data)
            self.alter(header)
            data = message(header, pixels)
        return data


@pytest.mark.parametrize(("alter", "reason"), [
    (lambda h: h.update(request_id="other"), "response_changed"),
    (lambda h: h.update(binding="previous"), "binding_changed"),
    (lambda h: h.update(sequence=1), "sequence"),
    (lambda h: h.update(frame_id="1"), "frame_repeated"),
    (lambda h: h.update(captured_at_ns=100), "stale"),
    (lambda h: h.update(xxh3_128="0" * 32), "pixel_checksum"),
    (lambda h: h.pop("xxh3_128"), "pixel_checksum"),
    (lambda h: h["array"].update(shape=[2, 2, 4]), "invalid_array"),
    (lambda h: h["array"].update(length=2**50), "invalid_array"),
    (lambda h: h["array"].update(encoding="jpeg"), "invalid_array"),
])
def test_bad_answer_stops_exactly_one_stream(alter, reason):
    channel = Change(endpoint(Tape()))
    with open_tape(channel) as session:
        assert session.read_next()
        channel.alter = alter
        with pytest.raises(CaptureError, match=reason):
            session.read_next()
        assert session.read_next() is None


def test_changed_pixel_with_valid_size_and_original_header_ends_stream():
    class Corrupt(RecordingChannel):
        def exchange(self, request, timeout, stop):
            original = super().exchange(request, timeout, stop)
            row, pixels = parse(original)
            if row["result"] == "frame":
                changed = bytes([pixels[0] ^ 1]) + bytes(pixels[1:])
                return message(row, changed)
            return original

    with open_tape(Corrupt(endpoint(Tape()))) as session:
        with pytest.raises(CaptureError, match="pixel_checksum"):
            session.read_next()
        assert session.read_next() is None


def test_reopen_and_wrong_route_and_binary_length():
    first = Tape()
    with pytest.raises(CaptureError, match="assignment_changed"):
        open_tape(RecordingChannel(endpoint(first)), slot="other")
    assert first.cleanup_complete and first.frames == 0
    with open_tape(RecordingChannel(endpoint(Tape()))) as a:
        old = a.read_next().frame_ref
    with open_tape(RecordingChannel(endpoint(Tape()))) as b:
        new = b.read_next().frame_ref
        assert old.source_id != new.source_id and old.sequence == new.sequence
    with pytest.raises(CaptureError, match="message_size"):
        parse(b"\x00\x01\x00\x00")


def test_publication_refuses_rebinding_gap_and_wrong_session():
    tape = Tape()
    with open_tape(RecordingChannel(endpoint(tape))) as session:
        tape.read_next = lambda timeout: None
        assert session.read_next() is None
        tape.read_next = lambda timeout: SourceGap("session", "camera", 3, "missing", "private detail")
        gap = session.read_next()
        assert isinstance(gap, SourceGap) and gap.sequence == 3 and "private" not in gap.detail
        tape.read_next = lambda timeout: SourceGap("wrong", "camera", 4, "missing", "detail")
        with pytest.raises(CaptureError, match="source_changed"):
            session.read_next()
    tape = Tape()
    with open_tape(RecordingChannel(endpoint(tape))) as session:
        tape.spec = replace(tape.spec, source_revision="changed")
        with pytest.raises(CaptureError, match="source_changed"):
            session.read_next()
        assert not tape.frames


def test_cancel_one_read_and_reject_concurrent_reader():
    started, release = Event(), Event()
    tape = Tape()
    read = tape.read_next

    def held(timeout):
        started.set()
        assert release.wait(5)
        return read(timeout)

    tape.read_next = held
    with (open_tape(RecordingChannel(endpoint(tape))) as held_session,
          open_tape(RecordingChannel(endpoint(Tape()))) as independent, ThreadPoolExecutor(1) as pool):
        task = pool.submit(held_session.read_next)
        try:
            assert started.wait(5)
            with pytest.raises(CaptureError, match="reader_busy"):
                held_session.read_next()
            held_session.request_stop("owner")
            assert independent.read_next().frame_ref.sequence == 1
        finally:
            release.set()
        assert task.result(timeout=5) is None


def windows():
    provider = FakeProvider()
    provider.windows = {k: replace(v, reference=replace(v.reference, provider="win32"))
                        for k, v in provider.windows.items()}
    return provider, create_window_capture_session(provider_factory=lambda: provider)


def test_short_read_does_not_cancel_or_replace_a_pending_native_capture():
    provider, owner = windows()
    wait = BlockingCall()
    provider.handlers["capture"] = wait
    window = WindowSource(20, hwnd=10, owner=owner, clock=lambda: 51, timeout=2)
    try:
        assert window.read_next(.02) is None
        assert wait.entered.wait(1)
        assert owner.snapshot()["state"] == "active"
        wait.release.set()
        assert window.read_next(2).frame_ref.captured_at_ns == 51
        assert [c[0] for c in provider.calls].count("capture") == 1
    finally:
        wait.release.set()
        window.close("test cleanup")


def test_window_source_selects_dense_bgr_and_publishes_the_original_bytes(monkeypatch):
    from screph_capture import window_provider_factory
    from screph_capture.window_worker_protocol import WIN32_PROTOCOL
    from tests.test_window_process_provider import case

    started = []

    def make_provider(*, output_format):
        started.append(output_format)
        return case(WIN32_PROTOCOL, output_format=output_format).host

    monkeypatch.setattr(window_provider_factory, "current_platform", lambda: "windows")
    monkeypatch.setattr(window_provider_factory, "_win32_provider", make_provider)
    window = WindowSource(15, hwnd=7, clock=lambda: 15, timeout=5)
    read = window.read_next
    original = []

    def keep(timeout):
        packet = read(timeout)
        original.append(packet)
        return packet

    monkeypatch.setattr(window, "read_next", keep)
    publisher = window.publish(node="workcell", slot="left", encoding="raw")
    with HostCaptureSession(RecordingChannel(publisher), node="workcell", slot="left", kind="window") as host:
        received = host.read_next(5)
    assert started == ["bgr8"]
    assert original[0].pixel_format == "bgr8" and original[0].stride == 6
    assert received.pixels is original[0].pixels and received.pixels == bytes(6)
    assert received.frame_ref.captured_at_ns == 15 and window.cleanup_complete


@pytest.mark.parametrize("first", ["frame", "timeout", "expired"])
def test_one_read_is_spent_before_native_capture_even_if_no_frame_is_returned(first):
    provider, owner = windows()
    window = WindowSource(20, hwnd=10, owner=owner, clock=lambda: 51, timeout=2, read_limit=1)
    checks = []

    def guard():
        checks.append(sum(c[0] == "capture" for c in provider.calls))
        if first == "expired":
            raise CaptureError("capture.window.approval_expired")

    window.check_frame = guard
    try:
        if first == "expired":
            with pytest.raises(CaptureError, match="approval_expired"):
                window.read_next(2)
        elif first == "timeout":
            assert window.read_next(0) is None
        else:
            assert window.read_next(2).frame_ref.captured_at_ns == 51 and checks == [0, 1]
        # Opening a new publisher for the same source cannot reset the original reservation.
        pub = window.publish(node="workcell", slot="left", encoding="raw")
        with HostCaptureSession(RecordingChannel(pub), node="workcell", slot="left", kind="window") as host:
            with pytest.raises(CaptureError, match="capture.read_limit"):
                host.read_next(2)
        assert sum(c[0] == "capture" for c in provider.calls) == (1 if first == "frame" else 0)
    finally:
        if not window.cleanup_complete:
            window.close("test cleanup")


def test_window_skips_a_future_wgc_sample_without_updating_its_time_or_renewing_a_read():
    provider, owner = windows()
    # The first native timestamp (51) is still ahead of the client's QPC at receipt.
    # Ask for a later rendering. A later reading of the same pixels is not evidence.
    clock = iter((50, 52))
    window = WindowSource(20, hwnd=10, owner=owner, clock=lambda: next(clock), timeout=2, read_limit=1)
    try:
        packet = window.read_next(2)
        assert packet.frame_ref.captured_at_ns == 52
        captures = [call[-1] for call in provider.calls if call[0] == "capture"]
        assert [c["after_ns"] for c in captures] == [0, 51]
        with pytest.raises(CaptureError, match="capture.read_limit"):
            window.read_next(2)
    finally:
        window.close("test cleanup")


def test_future_samples_share_the_original_read_deadline(monkeypatch):
    from runtime.host_capture import window as source

    provider, owner = windows()
    window = WindowSource(20, hwnd=10, owner=owner, clock=lambda: 50, timeout=2, read_limit=1)
    try:
        # Only the first poll fits. A later clock reading cannot redeem its pixels.
        with monkeypatch.context() as patch:
            ticks = iter((0., .1, 2.))
            patch.setattr(source, "monotonic", lambda: next(ticks))
            assert window.read_next(2) is None
        assert [c[-1]["after_ns"] for c in provider.calls if c[0] == "capture"] == [0]
        with pytest.raises(CaptureError, match="capture.read_limit"):
            window.read_next(2)
    finally:
        window.close("test cleanup")


def test_native_adapter_pins_one_window_and_never_uses_host_clocks():
    provider, owner = windows()
    window = WindowSource(20, hwnd=10, owner=owner, clock=lambda: 50 + provider.sequence, timeout=2)
    pub = window.publish(node="workcell", slot="left", encoding="raw")
    with HostCaptureSession(RecordingChannel(pub), node="workcell", slot="left", kind="window") as host:
        assert host.read_next(timeout=2).frame_ref.captured_at_ns == 51
        assert host.read_next(timeout=2).frame_ref.captured_at_ns == 52
        captures = [call[-1] for call in provider.calls if call[0] == "capture"]
        assert [c["after_ns"] for c in captures] == [0, 51]
        assert all(not c["cursor_capture"] for c in captures)
        provider.windows[10] = replace(provider.windows[10], geometry_revision=2)
        with pytest.raises(CaptureError, match="window_changed"):
            host.read_next(timeout=2)
    assert host.cleanup_complete and window.cleanup_complete
    assert "foreground" not in [call[0] for call in provider.calls]


@pytest.mark.parametrize(("pid", "code"), [(20, "window_not_unique"), (33, "window_unavailable")])
def test_refuse_ambiguous_window_or_no_window_and_close(pid, code):
    _, owner = windows()
    with pytest.raises(CaptureError, match=code):
        WindowSource(pid, owner=owner, timeout=2)
    assert owner.snapshot()["cleanup_complete"]


def test_private_zenoh_replay_has_no_host_capture_or_input():
    source = """
import sys
from runtime.host_capture.zenoh_owner import serve
from tests.test_runtime_host_capture import Tape, endpoint
serve(endpoint(Tape()))
"""
    channel = ZenohChannel([sys.executable, "-B", "-u", "-c", source])
    with open_tape(channel) as reader:
        assert reader.read_next().frame_ref.sequence == 1
        assert reader.read_next().frame_ref.sequence == 2
    assert reader.cleanup_complete


def test_program_records_only_explicit_source_codes(tmp_path, request):
    with open_tape(RecordingChannel(endpoint(Tape()))) as session:
        history = RunHistory(tmp_path / "source.db", run_id="fail", versions={"v": 1})
        request.addfinalizer(history.close)
        program = ProgramSession(run_id="fail", session_id=session.session_id, source=session,
                                 recognize=lambda _: pytest.fail("unexpected frame"), history=history)
        for error, expected in ((CaptureError("capture.deadline"), "capture.deadline"),
                                (CaptureError("private path"), "source_error"),
                                (OSError("private path"), "source_error")):
            def refuse(timeout):
                raise error
            session.read_next = refuse
            step = program.step(lambda _: pytest.fail("unexpected decision"), timeout=2)
            assert step.status == "blocked" and step.reason == expected
            record = HistoryView.open(history.path).step(step.step_id)
            assert record["events"][-1]["data"]["reason"] == expected
            assert "private" not in json.dumps(record)


def test_gap_in_frame_is_not_delivered_to_recognition():
    channel = Change(endpoint(Tape()))
    with open_tape(channel) as session:
        channel.alter = lambda row: row.update(gap_count=2)
        program = ProgramSession(run_id="gap", session_id=session.session_id, source=session,
                                 recognize=lambda _: pytest.fail("lost frames"))
        step = program.step(lambda _: pytest.fail("lost frames"), timeout=2)
        assert step.status == "blocked" and step.reason == "source_gap"
        channel.alter = None
        assert session.read_next().frame_ref.sequence == 2


@pytest.mark.parametrize("failure", [None, "open", "cleanup"])
def test_console_handoff_needs_a_verified_connection_and_removed_task(tmp_path, monkeypatch, failure):
    from runtime.host_capture import _interactive

    python = tmp_path / "interactive user's Python" / "python.exe"
    python.parent.mkdir()
    python.with_name("pythonw.exe").touch()
    monkeypatch.setattr(sys, "executable", str(python))
    trace = []

    def schedule(script):
        if not trace:
            trace.append("create")
            assert "interactive user''s Python" in script
            assert "runtime.host_execution.window_console worker --ticket" in script
            assert "Principal.RunLevel = 0" in script and "Principal.LogonType = 3" in script
            assert "RegisterTaskDefinition($name, $definition, 2," in script
            if failure == "open":
                raise CaptureError("capture.console_deadline")
        else:
            assert "$a.Arguments -cne $arguments" in script and "DeleteTask($name, 0)" in script
            trace.append("delete")
            if failure == "cleanup":
                raise CaptureError("capture.console_task")

    @contextmanager
    def connect(ticket):
        trace.append("connect")
        try:
            yield ticket
        finally:
            trace.append("close")

    monkeypatch.setattr(_interactive, "_task", schedule)
    monkeypatch.setattr(_interactive, "relay_connection", connect)
    if failure:
        with pytest.raises(CaptureError, match="console_deadline" if failure == "open" else "console_task"):
            with _interactive.interactive_capture(endpoint="window"):
                pytest.fail("No assignment before cleanup")
        assert trace == (["create", "delete"] if failure == "open" else ["create", "connect", "delete", "close"])
    else:
        with _interactive.interactive_capture(endpoint="window"):
            assert trace == ["create", "connect", "delete"]
        assert trace[-1] == "close"


def test_windows_target_accepts_only_literal_owner_assignments(tmp_path, monkeypatch):
    profile = tmp_path / "trusted profile"
    profile.touch()
    target = WindowsSshTarget("known", profile, r"C:\Screph Core", r"D:\Apps\python.exe", "warp",
                              dict(host="192.0.2.2", ports=dict(frames=57001)))
    cmd = target.command("left", 91, hwnd=200, encoding="zstd")
    assert cmd[:4] == ["ssh", "-T", "-F", str(profile.resolve())]
    assert {"BatchMode=yes", "StrictHostKeyChecking=yes", "ClearAllForwardings=yes"}.issubset(cmd)
    assert cmd[-2] == "known" and cmd[-1].endswith("--driver warp --encoding zstd --hwnd 200")
    # Existing SSH installations receive only their fixed command and endpoint, never the local pool.
    assert "--image-pool-bytes" not in cmd[-1]
    monkeypatch.setattr("runtime.host_capture.ssh.ZenohChannel", lambda command, *, endpoint: (command, endpoint))
    monkeypatch.setattr("runtime.host_capture.ssh.HostCaptureSession", lambda channel, **fields: (channel, fields))
    channel, fields = target.open("left", 91, hwnd=200)
    assert channel == (cmd, ("192.0.2.2", 57001)) and fields["encoding"] == "zstd"
    for bad in (dict(profile="-other"), dict(root=r"C:\..\temp"), dict(root="relative"),
                dict(python=r"C:\%NAME%\python.exe"), dict(driver="auto"), dict(root=r"C:\path & exit")):
        with pytest.raises(CaptureError):
            replace(target, **bad).command("left", 91)
    for slot, pid in (("x & exit", 91), ("left", True), ("left", 0), ("left", "91")):
        with pytest.raises(CaptureError):
            target.command(slot, pid)


def test_console_open_failure_is_correlated_and_has_no_local_paths(monkeypatch):
    from runtime.host_capture import console
    from runtime.host_capture.protocol import VERSION

    @contextmanager
    def refused(*, endpoint):
        raise OSError("private path")
        yield

    monkeypatch.setattr(console, "interactive_capture", refused)
    with ExitStack() as stack:
        exchange = console.relay(stack, {})
        row, data = parse(exchange(message(dict(version=VERSION, request_id="trial", binding="", op="open"))))
    assert not data and row == dict(version=VERSION, request_id="trial", binding="",
                                    result="error", reason="capture.console_failure")


def test_broken_process_does_not_repeat_or_interrupt_its_peer():
    program = """
import sys
from runtime.host_capture.zenoh_owner import serve_exchange
from tests.test_runtime_host_capture import Tape, endpoint
pub = endpoint(Tape())
def fail_read(body):
    if pub._next:
        raise OSError("link lost")
    return pub.exchange(body)
serve_exchange(fail_read)
"""
    other = RecordingChannel(endpoint(Tape(4)))
    with open_tape(other) as peer:
        failed = open_tape(ZenohChannel([sys.executable, "-B", "-u", "-c", program]))
        with pytest.raises(CaptureError, match="disconnected"):
            failed.read_next(timeout=5)
        assert failed.read_next() is None
        with pytest.raises(CaptureError, match="disconnected"):
            failed.close("ended")
        assert not failed.cleanup_complete
        assert peer.read_next().pixels[0] == 4


def test_standalone_windows_node_reproducible_without_host_packages(tmp_path):
    from scripts.dev.build_capture_node import build

    archive = tmp_path / "source.zip"
    assert build(archive) == build(tmp_path / "other.zip")
    with pytest.raises(FileExistsError):
        build(archive)
    with ZipFile(archive) as packed:
        manifest = json.loads(packed.read("capture-node.json"))
        assert manifest["schema"] == "screph.capture.windows.3"
        assert "eclipse-zenoh==1.10.2+screph.4" in manifest["requires"]
        assert "xxhash==3.8.1" in manifest["requires"]
        assert "screph_capture/bgr.py" in manifest["files"]
        assert set(packed.namelist()) == set(manifest["files"]) | {"capture-node.json"}
        for name, digest in manifest["files"].items():
            assert sha256(packed.read(name)).hexdigest() == digest
            assert name.endswith(".py")
            assert not any(term in name for term in
                           ("desktop", "program/", "execution", "ssh.py", "settings", "input", "recognition"))
        packed.extractall(tmp_path / "node")
    check = """
import sys, pathlib
root = pathlib.Path.cwd()
sys.path.insert(0, str(root))
from runtime.host_capture import console, window
from screph_capture import win32_window_worker, win32_window_connection
from screph_process import pipe_transport_windows_atomic
for name, mod in sys.modules.items():
    if name.startswith(('runtime.', 'screph_')):
        assert pathlib.Path(mod.__file__).resolve().is_relative_to(root)
assert not {'screph_input','PySide6','automation_runtime'}.intersection(sys.modules)
"""
    if sys.platform == "win32":
        subprocess.run([sys.executable, "-B", "-I", "-c", check], cwd=tmp_path / "node",
                       timeout=30, check=True)


def test_local_capture_pool_retains_ten_raw_qhd_frames_across_stop():
    from tests.runtime_recognition_probe import MODULE, _version, shared

    command = [sys.executable, "-B", "-u", "-m", MODULE, "--camera", "2560", "1440", _version()[0]]
    with open_tape(ZenohChannel(command)) as reader:
        frames = [reader.read_next() for _ in range(10)]
        assert all(shared(frame.pixels) for frame in frames)
        reader.request_stop("owner")
    assert [frame.pixels[-3] for frame in frames] == list(range(1, 11))


@pytest.mark.parametrize("size", [(560, 300), (1920, 1032)])
@pytest.mark.parametrize("encoding", encodings())
def test_zenoh_frame_has_one_payload_and_verified_immutable_buffer(size, encoding, monkeypatch):
    import numpy as np
    from runtime.transport import zenoh_link
    from runtime.host_capture import session as source
    from screph_client.framing import Parts

    width, height = size
    command = """
import sys
from runtime.host_capture.zenoh_owner import serve
from runtime.inspection import FrameReference
from runtime.sources import CoordinateSpace, SourceFrame, SourceSpec
from tests.test_runtime_host_capture import Tape, endpoint
w, h = map(int, sys.argv[1:3])
class Surface(Tape):
    def read_next(self, timeout=None):
        self.frames += 1
        ref = FrameReference("session", "camera", str(self.frames), self.frames, "v2", self.frames * 100)
        return SourceFrame(ref, w, h, w * 3, "bgr8", bytes([self.frames]) * (w * h * 3))
tape = Surface()
tape.spec = SourceSpec("camera", "image_series", "tape", "clip-1", CoordinateSpace("px", "v2", w, h))
serve(endpoint(tape, encoding=sys.argv[3]))
"""
    seen, buffers = [], []
    receive, decode = zenoh_link._received, source.decode_buffers

    def capture(packet, limit):
        result = receive(packet, limit)
        if isinstance(result, Parts):
            seen.append(result)
        return result

    def decoded(rows, data):
        values = decode(rows, data)
        buffers.append(values[0][1])
        return values

    monkeypatch.setattr(zenoh_link, "_received", capture)
    monkeypatch.setattr(source, "decode_buffers", decoded)
    lane = ZenohChannel([sys.executable, "-B", "-u", "-c", command, str(width), str(height), encoding])
    with open_tape(lane, encoding=encoding) as reader:
        first, second = reader.read_next(), reader.read_next()
    assert len(seen) == len(buffers) == 2
    for i, frame in enumerate((first, second)):
        assert frame.pixels is buffers[i]
        if encoding == "raw":
            assert frame.pixels is seen[i].payload
            assert isinstance(frame.pixels, memoryview)
            assert frame.pixels.readonly and frame.pixels.c_contiguous
        view = np.frombuffer(frame.pixels, np.uint8).reshape(height, width, 3)
        assert not view.flags.writeable and np.shares_memory(view, np.frombuffer(buffers[i], np.uint8))
        assert np.all(view == i + 1)
