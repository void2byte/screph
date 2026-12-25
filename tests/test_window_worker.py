"""Private protocol tests with a synthetic connection and no display access."""
from __future__ import annotations

from copy import deepcopy
import io
import json
import sys
from types import SimpleNamespace

import pytest

from screph_capture import window_worker as worker
from screph_capture import window_worker_protocol as wire
from screph_capture import x11_window_worker
from screph_capture import win32_window_worker
from screph_capture.live_protocol import decode_message
from screph_capture.shared_frame import SharedFrameWriter, validate_shared_descriptor
from screph_capture.contracts import (
    CaptureBackendUnavailableError, CaptureFramePendingError, CaptureTargetUnavailableError,
)

@pytest.fixture(params=(wire.X11_PROTOCOL, wire.WIN32_PROTOCOL), ids=("x11", "win32"))
def protocol(request):
    return request.param


AUTHORITY, TOKEN, GENERATION = "a" * 32, "b" * 32, "c" * 32


def window(protocol, native_id=7):
    return {"reference": {"provider": protocol.provider, "authority": AUTHORITY,
                          "token": f"{native_id:032x}", "native_id": native_id},
            "process_id": 15, "title": "Окно", "class_name": "Fixture",
            "mapped": True, "minimized": False,
            "rect": {"left": -12, "top": 6, "width": 2, "height": 1},
            "geometry_revision": 1}


PROTOCOLS = {"x11": wire.X11_PROTOCOL, "win32": wire.WIN32_PROTOCOL}


def command(operation, request_id, **arguments):
    if operation == "capture":
        arguments.setdefault("after_ns", 0)
        reference = arguments.get("reference")
        provider = reference.get("provider") if isinstance(reference, dict) else None
        if provider in PROTOCOLS and PROTOCOLS[provider].frame_wait:
            arguments.setdefault("wait_ms", 0)
    return {"op": operation, "request_id": request_id, "generation": GENERATION, **arguments}


class RecordingFrames(SharedFrameWriter):
    """The worker closes its block on exit; keep what each announced frame held."""

    def __init__(self):
        super().__init__()
        self.announced = []

    def descriptor(self, token):
        value = super().descriptor(token)
        self.announced.append(bytes(token.array))
        return value


def error(kind, code):
    result = kind("native private display details must not cross the pipe")
    result.code = code
    return result


class Connection:
    authority = AUTHORITY

    def __init__(self, protocol):
        self.closed = 0
        self.calls = []
        self.rows = [window(protocol)]
        self.capture_results = []
        self.suspend_results = []
        self.resolve_results = []
        self.close_error = None
        self.waits = []

    def enumerate_windows(self, exclude_process_id=None):
        self.calls.append(("enumerate", exclude_process_id))
        return deepcopy(self.rows)

    def foreground_window(self, exclude_process_id=None):
        self.calls.append(("foreground", exclude_process_id))
        return deepcopy(self.rows[0]) if self.rows else None

    def resolve(self, reference):
        self.calls.append(("resolve", reference))
        result = self.resolve_results.pop(0) if self.resolve_results else self.rows[0]
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)

    def capture(self, reference, *, cursor_capture, after_ns=0, wait_ms=0):
        self.calls.append(("capture", reference, cursor_capture))
        self.waits.append(wait_ms)
        if self.capture_results:
            result = self.capture_results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return frame(self.rows[0]), b"\x00\x00\x00\xff" * 2

    def suspend_capture(self):
        self.calls.append(("suspend_capture",))
        result = self.suspend_results.pop(0) if self.suspend_results else None
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        self.closed += 1
        if self.close_error is not None:
            raise self.close_error


def frame(info):
    return {"window": deepcopy(info), "sequence": 1, "captured_at_ns": 12,
            "width": 2, "height": 1, "stride": 8, "pixel_format": "bgra8"}


def run(protocol, commands, connection=None, *, raw=None, writer=None):
    connection = Connection(protocol) if connection is None else connection
    created = []
    def factory():
        created.append(connection)
        return connection
    if raw is None:
        raw = b"".join((json.dumps(item, ensure_ascii=False) + "\n").encode() for item in commands)
    writer = io.BytesIO() if writer is None else writer
    frames = RecordingFrames() if protocol.shared_frames else None
    status = worker.serve(protocol, factory, io.BytesIO(raw), writer, frames=frames)
    messages, buffer = [], bytearray(writer.getvalue())
    announced = iter(frames.announced if frames is not None else ())
    while buffer:
        message = decode_message(buffer, max_frame_bytes=wire.MAX_WINDOW_FRAME_BYTES,
                                 max_header_bytes=wire.MAX_WINDOW_HEADER_BYTES)
        assert message is not None
        header, pixels = message
        if header["kind"] == "shared_frame":
            # Same frame, delivered through the shared block instead of the pipe.
            assert not pixels and header["pixel_bytes"] == 0
            pixels = next(announced)
            _name, size = validate_shared_descriptor(header.pop("shared"))
            assert size == len(pixels)
            header.update(kind="frame", pixel_bytes=size)
            message = header, pixels
        messages.append(message)
    assert next(announced, None) is None
    return SimpleNamespace(status=status, messages=messages, connection=connection, created=created,
                           frames=frames)


def test_factory_waits_for_open_and_empty_stdin_never_opens_display(protocol):
    case = run(protocol, [])
    assert case.status == 0 and case.created == [] and case.messages == []
    case = run(protocol, [command("close", 1)])
    assert case.status == 0 and case.created == []
    assert case.messages[0][0]["result"] is None


@pytest.mark.parametrize("boundary", [None, -1, True, 1.0, 2**63])
def test_worker_rejects_missing_or_invalid_frame_boundary(protocol, boundary):
    request = command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False)
    if boundary is None:
        del request["after_ns"]
    else:
        request["after_ns"] = boundary
    case = run(protocol, [command("open", 1), request])
    assert case.status == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


def test_worker_does_not_send_pixels_for_a_result_violating_the_boundary(protocol):
    request = command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False, after_ns=12)
    case = run(protocol, [command("open", 1), request])
    assert case.status == 1
    assert all(header["kind"] != "frame" and not pixels for header, pixels in case.messages)


def test_finite_operations_stream_rows_and_keep_frame_origin_with_pixels(protocol):
    reference = window(protocol)["reference"]
    case = run(protocol, [command("open", 1), command("enumerate", 2, exclude_process_id=33),
                command("foreground", 3, exclude_process_id=None),
                command("resolve", 4, reference=reference),
                command("capture", 5, reference=reference, cursor_capture=True), command("close", 6)])
    assert case.status == 0 and case.connection.closed == 1
    assert [header["kind"] for header, _ in case.messages] == [
        "reply", "row", "reply", "reply", "reply", "frame", "reply"]
    assert case.messages[0][0]["result"] == {"authority": AUTHORITY}
    assert case.messages[2][0]["result"] == {"count": 1}
    header, pixels = case.messages[5]
    assert header["frame"]["window"]["reference"] == reference
    assert header["frame"]["window"]["rect"]["left"] == -12 and len(pixels) == 8
    assert all(header["generation"] == GENERATION for header, _ in case.messages)


@pytest.mark.parametrize("raw", [
    b"[]\n", b"{\n", b"{}\n", b"{}", b"z" * 8193 + b"\n",
    b'{"op":"open","op":"close","request_id":1,"generation":"' + GENERATION.encode() + b'"}\n',
    b'{"op":"open","request_id":NaN,"generation":"' + GENERATION.encode() + b'"}\n',
])
def test_bad_stdin_never_creates_connection_or_echoes_input(protocol, raw):
    case = run(protocol, [], raw=raw)
    assert case.status == 1 and case.created == []
    assert case.messages[0][0]["code"] == protocol.code("bad_command")
    assert set(case.messages[0][0]) == {"kind", "op", "request_id", "generation", "code", "pixel_bytes"}


@pytest.mark.parametrize("mutate", [
    lambda value: value.update(request_id=True),
    lambda value: value.update(generation="wrong"),
    lambda value: value.update(extra="secret"),
    lambda value: value.update(op="exec"),
])
def test_command_types_and_exact_fields_are_rejected(protocol, mutate):
    item = command("open", 1)
    mutate(item)
    case = run(protocol, [item])
    assert case.status == 1 and case.created == []
    assert case.messages[0][0]["code"] == protocol.code("bad_command")


@pytest.mark.parametrize("mutate", [
    lambda value: value["reference"].update(native_id=True),
    lambda value: value.update(cursor_capture=1),
    lambda value: value["reference"].update(token="old"),
])
def test_bad_capture_command_is_terminal_before_native_capture(protocol, mutate):
    arguments = {"reference": window(protocol)["reference"], "cursor_capture": False}
    mutate(arguments)
    case = run(protocol, [command("open", 1), command("capture", 2, **arguments)])
    assert case.status == 1 and case.connection.closed == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


@pytest.mark.parametrize("second", [command("open", 1), command("close", 1),
    {**command("close", 2), "generation": "d" * 32}])
def test_request_replay_or_foreign_generation_stops_existing_connection(protocol, second):
    case = run(protocol, [command("open", 1), second])
    assert case.status == 1 and case.connection.closed == 1
    assert case.messages[-1][0]["kind"] == "error"


@pytest.mark.parametrize("protocol,code", [
    (wire.X11_PROTOCOL, "x11_frame_pending"),
    (wire.WIN32_PROTOCOL, "win32_frame_pending"),
    (wire.WIN32_PROTOCOL, "win32_frame_incomplete"),
])
def test_pending_then_success_keeps_same_claim_and_connection(protocol, code):
    connection = Connection(protocol)
    connection.capture_results = [error(CaptureFramePendingError, code)]
    reference = window(protocol)["reference"]
    case = run(protocol, [command("open", 1), command("capture", 2, reference=reference, cursor_capture=False),
                command("capture", 3, reference=reference, cursor_capture=False), command("close", 4)], connection)
    assert case.status == 0 and case.connection.closed == 1
    assert case.messages[1][0]["code"] == code and code in protocol.pending_codes
    assert "shared" not in case.messages[1][0] and not case.messages[1][1]
    assert case.messages[2][0]["frame"]["window"]["reference"] == reference
    assert len(case.created) == 1


def test_destroyed_target_error_preserves_other_window_claims(protocol):
    connection = Connection(protocol)
    connection.resolve_results = [error(CaptureTargetUnavailableError, protocol.code("reference_stale")), window(protocol, 8)]
    case = run(protocol, [command("open", 1), command("resolve", 2, reference=window(protocol)["reference"]),
                command("resolve", 3, reference=window(protocol, 8)["reference"]), command("close", 4)], connection)
    assert case.status == 0 and case.messages[1][0]["code"] == protocol.code("reference_stale")
    assert case.messages[2][0]["result"]["reference"] == window(protocol, 8)["reference"]


def test_cursor_error_is_request_only_and_does_not_force_cursorless_fallback(protocol):
    connection = Connection(protocol)
    connection.capture_results = [error(CaptureBackendUnavailableError, protocol.code("cursor_unavailable"))]
    reference = window(protocol)["reference"]
    case = run(protocol, [command("open", 1), command("capture", 2, reference=reference, cursor_capture=True),
                command("capture", 3, reference=reference, cursor_capture=True), command("close", 4)], connection)
    assert case.status == 0 and case.messages[1][0]["code"] == protocol.code("cursor_unavailable")
    assert [call[2] for call in connection.calls] == [True, True]


def test_backend_request_error_preserves_claim_for_explicit_same_target_retry(protocol):
    native_code = protocol.code("window_hierarchy_unsupported" if protocol.provider == "x11" else "claim_limit_exceeded")
    connection = Connection(protocol)
    connection.capture_results = [error(CaptureBackendUnavailableError, native_code)]
    reference = window(protocol)["reference"]
    case = run(protocol, [command("open", 1), command("capture", 2, reference=reference, cursor_capture=False),
                command("capture", 3, reference=reference, cursor_capture=False), command("close", 4)], connection)
    assert case.status == 0 and case.messages[1][0]["code"] == native_code
    assert case.messages[2][0]["frame"]["window"]["reference"] == reference
    assert len(case.created) == 1 and connection.closed == 1


def test_enumeration_overflow_reports_failure_without_partial_truncation(protocol):
    connection = Connection(protocol)
    connection.rows *= wire.MAX_WINDOW_ROWS + 1
    case = run(protocol, [command("open", 1), command("enumerate", 2, exclude_process_id=None), command("close", 3)], connection)
    assert case.status == 0
    assert [header["kind"] for header, _ in case.messages] == ["reply", "error", "reply"]
    assert case.messages[1][0]["code"] == protocol.code("window_limit_exceeded")


def test_unknown_native_exception_is_terminal_and_safe(protocol):
    connection = Connection(protocol)
    connection.capture_results = [RuntimeError("private display and secret native details")]
    case = run(protocol, [command("open", 1), command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False)], connection)
    assert case.status == 1 and case.connection.closed == 1
    assert case.messages[-1][0]["code"] == protocol.code("native_failed")
    assert "private" not in str(case.messages)


def test_native_close_ambiguity_is_not_retried(protocol):
    connection = Connection(protocol)
    connection.close_error = RuntimeError("private native close details")
    case = run(protocol, [command("open", 1), command("close", 2)], connection)
    assert case.status == 1 and case.connection.closed == 1
    assert case.messages[-1][0]["code"] == protocol.code("native_cleanup_failed")


def test_foreign_authority_never_reaches_native_reference_resolver(protocol):
    reference = {**window(protocol)["reference"], "authority": "d" * 32}
    case = run(protocol, [command("open", 1), command("resolve", 2, reference=reference), command("close", 3)])
    assert case.status == 0 and case.connection.calls == []
    assert case.messages[1][0]["code"] == protocol.code("reference_invalid")


def test_invalid_native_frame_metadata_is_terminal(protocol):
    connection = Connection(protocol)
    metadata = frame(window(protocol))
    metadata["window"]["rect"]["width"] = 3
    connection.capture_results = [(metadata, b"\x00" * 8)]
    case = run(protocol, [command("open", 1), command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False)], connection)
    assert case.status == 1 and case.messages[-1][0]["code"] == protocol.code("protocol_failed")


def test_provider_native_identifier_width_survives_every_window_operation(protocol):
    native_id = (1 << (32 if protocol.provider == "x11" else 64)) - 1
    connection = Connection(protocol)
    connection.rows = [window(protocol, native_id)]
    reference = connection.rows[0]["reference"]
    case = run(protocol, [command("open", 1), command("enumerate", 2, exclude_process_id=None),
                          command("resolve", 3, reference=reference),
                          command("capture", 4, reference=reference, cursor_capture=False),
                          command("close", 5)], connection)
    assert case.status == 0
    assert case.messages[1][0]["window"]["reference"] == reference
    assert case.messages[3][0]["result"]["reference"] == reference
    assert case.messages[4][0]["frame"]["window"]["reference"] == reference
    assert connection.calls[-1][1]["native_id"] == native_id


def test_stdin_reference_cannot_select_the_opposite_native_provider(protocol):
    reference = window(protocol)["reference"]
    reference["provider"] = "win32" if protocol.provider == "x11" else "x11"
    case = run(protocol, [command("open", 1), command("resolve", 2, reference=reference)])
    assert case.status == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


def test_nested_duplicate_reference_key_is_rejected_before_native_dispatch(protocol):
    opened = (json.dumps(command("open", 1)) + "\n").encode()
    capture = json.dumps(command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False))
    capture = capture.replace('"native_id": 7', '"native_id": 7, "native_id": 8')
    case = run(protocol, [], raw=opened + (capture + "\n").encode())
    assert case.status == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


def test_foreign_provider_error_code_never_crosses_trusted_worker_pipe(protocol):
    other = wire.WIN32_PROTOCOL if protocol is wire.X11_PROTOCOL else wire.X11_PROTOCOL
    connection = Connection(protocol)
    connection.capture_results = [error(CaptureFramePendingError, other.code("frame_pending"))]
    case = run(protocol, [command("open", 1), command("capture", 2,
                          reference=window(protocol)["reference"], cursor_capture=False)], connection)
    assert case.status == 1 and case.connection.closed == 1
    assert case.messages[-1][0]["code"] == protocol.code("native_failed")


def test_suspend_releases_acquisition_without_closing_claims_and_capture_resumes(protocol):
    reference = window(protocol)["reference"]
    case = run(protocol, [command("open", 1),
                          command("capture", 2, reference=reference, cursor_capture=False),
                          command("suspend_capture", 3), command("suspend_capture", 4),
                          command("capture", 5, reference=reference, cursor_capture=False),
                          command("resolve", 6, reference=reference), command("close", 7)])
    assert case.status == 0 and case.connection.closed == 1
    assert [call[0] for call in case.connection.calls] == [
        "capture", "suspend_capture", "suspend_capture", "capture", "resolve",
    ]
    assert case.messages[2][0]["result"] is None and case.messages[3][0]["result"] is None
    assert case.messages[2][0]["pixel_bytes"] == 0 and case.messages[2][1] == b""
    assert case.messages[1][0]["frame"]["window"]["reference"] == reference
    assert case.messages[4][0]["frame"]["window"]["reference"] == reference
    assert case.messages[5][0]["result"]["reference"] == reference
    assert len(case.created) == 1


@pytest.mark.parametrize("argument", ["reference", "cursor_capture", "provider", "module"])
def test_suspend_command_has_no_arguments_and_never_selects_native_module(protocol, argument):
    case = run(protocol, [command("open", 1), command("suspend_capture", 2, **{argument: "private"})])
    assert case.status == 1 and case.connection.closed == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


@pytest.mark.parametrize("bad_ack", [False, True, 0, {"complete": True}])
def test_invalid_native_suspend_ack_is_terminal_without_publishing_cleanup_proof(protocol, bad_ack):
    connection = Connection(protocol)
    connection.suspend_results = [bad_ack]
    case = run(protocol, [command("open", 1), command("suspend_capture", 2), command("close", 3)], connection)
    assert case.status == 1 and case.connection.closed == 1
    assert [header["kind"] for header, _pixels in case.messages] == ["reply", "error"]
    assert case.messages[-1][0]["code"] == protocol.code("protocol_failed")


@pytest.mark.parametrize("failure", ["unknown", "cleanup", "backend"])
def test_native_suspend_failure_ends_worker_including_known_request_backend_error(protocol, failure):
    connection = Connection(protocol)
    code = protocol.code({"unknown": "native_failed", "cleanup": "native_cleanup_failed",
                          "backend": "cursor_unavailable"}[failure])
    connection.suspend_results = [RuntimeError("private native cleanup details") if failure == "unknown"
                                  else error(CaptureBackendUnavailableError, code)]
    case = run(protocol, [command("open", 1), command("suspend_capture", 2),
                          command("capture", 3, reference=window(protocol)["reference"], cursor_capture=False)], connection)
    assert case.status == 1 and case.connection.closed == 1
    assert case.connection.calls == [("suspend_capture",)]
    assert case.messages[-1][0]["code"] == code and "private" not in repr(case.messages)


@pytest.mark.parametrize("entrypoint, native_module, class_name, selected", [
    (x11_window_worker, "x11_connection", "X11WindowConnection", wire.X11_PROTOCOL),
    (win32_window_worker, "win32_window_connection", "Win32WindowConnection", wire.WIN32_PROTOCOL),
])
def test_main_imports_connection_only_in_worker_and_sets_explicit_gate(monkeypatch, entrypoint, native_module, class_name, selected):
    created = []
    module = SimpleNamespace(**{class_name: lambda **options: created.append(options) or Connection(selected)})
    monkeypatch.setitem(sys.modules, "screph_capture." + native_module, module)
    def fake_serve(protocol, factory, *, frames=None):
        assert protocol is selected
        # A protocol with shared frames hands the same store to serve and to its connection.
        assert (frames is not None) is selected.shared_frames
        factory()
        assert created[-1].pop("frame_store", None) is frames
        return 0
    monkeypatch.setattr(entrypoint, "serve", fake_serve)
    assert entrypoint.main() == 0 and created == [{"worker_process": True}]


def test_frame_store_must_match_the_protocol_delivery(protocol):
    frames = None if protocol.shared_frames else SharedFrameWriter()
    with pytest.raises(ValueError):
        worker.serve(protocol, lambda: Connection(protocol), io.BytesIO(b""), io.BytesIO(), frames=frames)


def test_frame_wait_reaches_only_a_connection_whose_protocol_declares_it(protocol):
    reference = window(protocol)["reference"]
    request = command("capture", 2, reference=reference, cursor_capture=False)
    if protocol.frame_wait:
        request["wait_ms"] = 250
    else:
        assert "wait_ms" not in request
    case = run(protocol, [command("open", 1), request, command("close", 3)])
    assert case.status == 0 and case.connection.waits == [250 if protocol.frame_wait else 0]
    foreign = {**command("capture", 2, reference=reference, cursor_capture=False)}
    if protocol.frame_wait:
        del foreign["wait_ms"]
    else:
        foreign["wait_ms"] = 0
    case = run(protocol, [command("open", 1), foreign])
    assert case.status == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


@pytest.mark.parametrize("wait", [-1, True, 1.0, wire.MAX_FRAME_WAIT_MS + 1])
def test_worker_rejects_an_invalid_frame_wait(wait):
    protocol = wire.WIN32_PROTOCOL
    request = command("capture", 2, reference=window(protocol)["reference"], cursor_capture=False)
    request["wait_ms"] = wait
    case = run(protocol, [command("open", 1), request])
    assert case.status == 1 and case.connection.calls == []
    assert case.messages[-1][0]["code"] == protocol.code("bad_command")


def test_shared_frame_header_names_the_block_and_carries_no_pipe_pixels():
    protocol = wire.WIN32_PROTOCOL
    connection = Connection(protocol)
    reference = window(protocol)["reference"]
    writer = io.BytesIO()
    frames = RecordingFrames()
    raw = b"".join((json.dumps(item) + "\n").encode() for item in (
        command("open", 1), command("capture", 2, reference=reference, cursor_capture=False)))
    assert worker.serve(protocol, lambda: connection, io.BytesIO(raw), writer, frames=frames) == 0
    buffer = bytearray(writer.getvalue())
    decode_message(buffer, max_frame_bytes=wire.MAX_WINDOW_FRAME_BYTES, max_header_bytes=wire.MAX_WINDOW_HEADER_BYTES)
    header, pixels = decode_message(buffer, max_frame_bytes=wire.MAX_WINDOW_FRAME_BYTES,
                                    max_header_bytes=wire.MAX_WINDOW_HEADER_BYTES)
    assert header["kind"] == "shared_frame" and pixels == b"" and header["pixel_bytes"] == 0
    assert set(header["shared"]) == {"name", "bytes"} and header["shared"]["bytes"] == 8
    assert frames.announced == [b"\x00\x00\x00\xff" * 2]
