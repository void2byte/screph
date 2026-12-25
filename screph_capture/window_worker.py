"""Sequential native window ownership behind the trusted bounded protocol."""
from __future__ import annotations

import sys

from .live_protocol import encode_message
from .shared_frame import SharedPixels
from .window_worker_protocol import (
    BASE_COMMAND_KEYS, MAX_WINDOW_COMMAND_BYTES, MAX_WINDOW_FRAME_BYTES,
    MAX_WINDOW_HEADER_BYTES, MAX_WINDOW_ROWS, WindowWorkerProtocol,
)


def serve(protocol: WindowWorkerProtocol, factory, reader=None, writer=None, *, frames=None):
    """Run one fixed provider until EOF, close or failure under caller containment.

    ``frames`` is the worker's shared frame store of a protocol with
    ``shared_frames``: a captured frame is then announced by its header only
    and its pixels are read by the parent from that store's block.
    """
    reader = sys.stdin.buffer if reader is None else reader
    writer = sys.stdout.buffer if writer is None else writer
    if (frames is not None) is not protocol.shared_frames:
        raise ValueError("Window worker frame store does not match its protocol")
    connection = None
    generation = None
    authority = None
    last_request = 0
    command = {"op": "", "request_id": 0, "generation": ""}
    failed = False

    def send(kind, *, pixels=b"", **values):
        try:
            packet = encode_message(
                {"kind": kind, **{name: command[name] for name in BASE_COMMAND_KEYS}, **values},
                pixels, max_frame_bytes=MAX_WINDOW_FRAME_BYTES,
                max_header_bytes=MAX_WINDOW_HEADER_BYTES)
        except (ValueError, TypeError, UnicodeError) as exc:
            raise protocol.failure("output_limit") from exc
        pending = memoryview(packet)
        while pending:
            written = writer.write(pending)
            if type(written) is not int or not 0 < written <= len(pending):
                raise OSError(protocol.code("output_failed"))
            pending = pending[written:]
        writer.flush()

    def checked_window(window, expected=None):
        protocol.validate_window(window)
        reference = window["reference"]
        if reference["authority"] != authority or (expected is not None and reference != expected):
            raise protocol.failure()
        return window

    def execute():
        nonlocal connection, authority, generation
        operation = command["op"]
        if operation == "open":
            if connection is not None:
                raise protocol.failure("already_open")
            connection = factory()
            authority = protocol.identity(connection.authority)
            generation = command["generation"]
            send("reply", result={"authority": authority})
        elif operation == "close":
            if connection is not None:
                closing, connection = connection, None
                try:
                    closing.close()
                except Exception as exc:
                    raise protocol.failure("native_cleanup_failed") from exc
            send("reply", result=None)
            return True
        elif connection is None:
            raise protocol.failure("not_open")
        elif (operation in {"resolve", "capture"}
              and command["reference"]["authority"] != authority):
            raise protocol.failure("reference_invalid")
        elif operation == "suspend_capture":
            if connection.suspend_capture() is not None:
                raise protocol.failure()
            send("reply", result=None)
        elif operation == "enumerate":
            rows = connection.enumerate_windows(exclude_process_id=command["exclude_process_id"])
            if type(rows) is not list or len(rows) > MAX_WINDOW_ROWS:
                raise protocol.failure("window_limit_exceeded")
            for row in rows:
                send("row", window=checked_window(row))
            send("reply", result={"count": len(rows)})
        elif operation == "foreground":
            window = connection.foreground_window(exclude_process_id=command["exclude_process_id"])
            send("reply", result=checked_window(window) if window is not None else None)
        elif operation == "resolve":
            reference = command["reference"]
            send("reply", result=checked_window(connection.resolve(reference), reference))
        elif operation == "capture":
            reference = command["reference"]
            options = {"wait_ms": command["wait_ms"]} if protocol.frame_wait else {}
            metadata, pixels = connection.capture(reference, cursor_capture=command["cursor_capture"],
                                                  after_ns=command["after_ns"], **options)
            if frames is not None:
                # Pixels read straight into the block are announced as they are;
                # owned bytes of another connection are copied into it once.
                if type(pixels) is bytes:
                    pixels = frames.store(pixels)
                elif not isinstance(pixels, SharedPixels):
                    raise protocol.failure()
                window = protocol.validate_shared_frame(metadata, len(pixels))
                captured_at_ns = metadata["captured_at_ns"]
            else:
                if type(pixels) is not bytes:
                    raise protocol.failure()
                validated = protocol.validate_frame(metadata, pixels)
                window, captured_at_ns = validated.window, validated.packet.captured_at_ns
            if captured_at_ns <= command["after_ns"]:
                raise protocol.failure()
            if (window.reference.authority != authority
                    or window.reference.to_dict() != reference):
                raise protocol.failure()
            if frames is not None:
                try:
                    # Announce only a checked frame that is still the block's current one.
                    shared = frames.descriptor(pixels)
                except ValueError as exc:
                    raise protocol.failure() from exc
                send("shared_frame", frame=metadata, shared=shared)
            else:
                send("frame", pixels=pixels, frame=metadata)
        return False

    try:
        while True:
            raw = reader.readline(MAX_WINDOW_COMMAND_BYTES + 1)
            if not raw:
                break
            command = protocol.command(raw)
            if (command["request_id"] <= last_request
                    or (generation is not None and command["generation"] != generation)):
                raise protocol.failure("bad_command")
            last_request = command["request_id"]
            try:
                if execute():
                    break
            except Exception as exc:
                code = protocol.safe_error(exc)
                send("error", code=code)
                if (command["op"] == "suspend_capture"
                        or code not in protocol.request_error_codes or connection is None):
                    failed = True
                    break
    except Exception as exc:
        failed = True
        try:
            send("error", code=protocol.safe_error(exc))
        except Exception:
            pass  # A broken/partial output is terminal; parent retains cleanup.
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                failed = True
        if frames is not None:
            try:
                frames.close()
            except Exception:
                failed = True
    return int(failed)
