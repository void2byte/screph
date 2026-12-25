"""Finite stdin/stdout live acquisition worker; starts no QApplication."""
from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import json
import sys
import time

from screph_capture.live_protocol import LiveSourceRequest, MAX_COMMAND_BYTES, encode_message


def serve(factory, reader=None, writer=None):
    reader = reader or sys.stdin.buffer
    writer = writer or sys.stdout.buffer
    device = None
    request = None
    sequence = 0
    failed = False

    def send(kind, pixels=b"", **values):
        identity = request.to_dict() if request else {"generation": 0, "source_identity": ""}
        # Do not echo source targets (URL may contain credentials) into diagnostics.
        writer.write(encode_message({"kind": kind, "generation": identity["generation"],
                                    "source_identity": identity["source_identity"], **values}, pixels))
        writer.flush()

    try:
        while True:
            raw = reader.readline(MAX_COMMAND_BYTES + 1)
            if not raw:
                break
            if len(raw) > MAX_COMMAND_BYTES or not raw.endswith(b"\n"):
                raise ValueError("Invalid live command size")
            command = json.loads(raw)
            kind = command.get("command")
            if kind == "open" and request is None:
                data = command["source"]
                request = LiveSourceRequest(int(data["generation"]), data["source_type"],
                                            data["target"], data["backend"])
                if request.identity != data["source_identity"]:
                    raise ValueError("Live source identity mismatch")
                send("phase", stage="open")
                device = factory()
                device.open(request)
                send("opened")
            elif kind == "read" and device is not None:
                send("phase", stage="read")
                width, height, channels, pixels = device.read()
                sequence += 1
                send("frame", pixels, width=width, height=height, channels=channels,
                     sequence=sequence, acquired_unix_ns=time.time_ns(),
                     acquired_monotonic_ns=time.monotonic_ns())
            elif kind == "stop":
                break
            else:
                raise ValueError("Unexpected live command")
    except Exception as exc:
        failed = True
        # Native exception text can contain source credentials. Keep a bounded code/type.
        send("error", code="live_acquisition_failed", error_type=type(exc).__name__)
    finally:
        if device is not None:
            try:
                send("phase", stage="release")
                device.release()
            except Exception as exc:
                failed = True
                send("error", code="live_release_failed", error_type=type(exc).__name__)
    send("closed")
    return 1 if failed else 0


def main():
    from .live_capture import OpenCVLiveDevice
    return serve(OpenCVLiveDevice)


if __name__ == "__main__":
    raise SystemExit(main())
