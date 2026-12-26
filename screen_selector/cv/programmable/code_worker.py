"""Worker for trusted programmable CV transforms in the selected Python."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import re


MAX_SOURCE_BYTES = 4 * 1024 * 1024


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--memory-limit-mb", required=True, type=int)
    return parser.parse_args()


def _load_local_modules(memory_limit_mb: int):
    worker_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(worker_root))
    from process_limits import apply_memory_limit

    limit_owner = apply_memory_limit(memory_limit_mb)
    import wire

    return wire, limit_owner


def _safe_exception_message(exc: BaseException) -> str:
    # User values and filesystem details can appear in exception strings. The
    # host receives only the bounded exception class; stdout/stderr stay in the
    # separately bounded process receipt and are not part of the public error.
    name = type(exc).__name__
    return name if len(name) <= 128 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else "BaseException"


def _exception_diagnostics(exc: BaseException) -> dict[str, object]:
    exception_type = type(exc)
    qualified = exception_type.__module__ + "." + exception_type.__qualname__
    if (len(qualified) > 128 or re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", qualified) is None):
        qualified = "builtins.BaseException"
    locations = []
    traceback = exc.__traceback__
    # Bound traversal as well as output; omit library/host frames and source text.
    for _ in range(128):
        if traceback is None:
            break
        code = traceback.tb_frame.f_code
        if code.co_filename == "<cv-code>":
            function = code.co_name
            if (len(function) > 96 or (function not in {"<module>", "<lambda>"}
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function) is None)):
                function = "unknown"
            if 1 <= traceback.tb_lineno <= 10_000_000:
                locations.append({"source": "<cv-code>", "function": function, "line": traceback.tb_lineno})
                locations = locations[-4:]
        traceback = traceback.tb_next
    result = {"exception_type": qualified, "locations": locations}
    if qualified == "cv2.error":
        code = getattr(exc, "code", None)
        if type(code) is int and -(2**31) <= code < 2**31:
            result["opencv_error_code"] = code
    return result


def _read_exact(stream, size):
    output = bytearray()
    while len(output) < size:
        chunk = stream.read(min(65536, size - len(output)))
        if not chunk:
            raise ValueError("incomplete CV memory message")
        output.extend(chunk)
    return bytes(output)


def _write_response(stream, response):
    pending = memoryview(response)
    while pending:
        written = stream.write(pending)
        if type(written) is not int or not 0 < written <= len(pending):
            raise OSError("CV protocol output was not completely written")
        pending = pending[written:]
    stream.flush()


def main() -> int:
    args = _arguments()
    # Hold a private protocol descriptor, then redirect OS fd 1 so native
    # printf/extension output follows the bounded diagnostic stream as well.
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    wire = None
    limit_owner = None
    response_started = False
    identity = json.loads(args.identity)
    try:
        wire, limit_owner = _load_local_modules(args.memory_limit_mb)
        if (not isinstance(identity, dict) or set(identity) != {"request_id", "source_sha256", "worker_sha256"}
                or any(not isinstance(value, str) for value in identity.values())
                or not re.fullmatch(r"[a-f0-9]{32}", identity["request_id"])
                or any(not re.fullmatch(r"[a-f0-9]{64}", identity[key])
                       for key in ("source_sha256", "worker_sha256"))
                or hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != identity["worker_sha256"]):
            raise ValueError("invalid CV memory identity")
        length = int.from_bytes(_read_exact(sys.stdin.buffer, 8), "big")
        if not 0 < length <= wire.MAX_MEMORY_ENVELOPE_BYTES:
            raise ValueError("invalid CV memory message size")
        inputs, source = wire.decode_memory_message(_read_exact(sys.stdin.buffer, length),
                                                    expected_identity=identity, expect_source=True)
        if (not isinstance(source, str) or not 0 < len(source.encode("utf-8")) <= MAX_SOURCE_BYTES
                or hashlib.sha256(source.encode("utf-8")).hexdigest() != identity["source_sha256"]):
            raise ValueError("invalid CV source digest")
        namespace = {"__name__": "__screph_cv_code__", "__file__": "<cv-code>", "__builtins__": __builtins__}
        exec(compile(source, "<cv-code>", "exec"), namespace, namespace)
        process = namespace.get("process")
        if not callable(process):
            raise TypeError("source must define callable process(inputs)")
        response = wire.encode_memory_message(process(inputs), identity=identity)
        response_started = True
        _write_response(protocol, response)
        return 0
    except BaseException as exc:
        if wire is not None and not response_started:
            try:
                response = wire.encode_memory_message({}, identity=identity, error=dict(
                    code="execution_error", message=_safe_exception_message(exc),
                    diagnostics=_exception_diagnostics(exc)))
                _write_response(protocol, response)
            except BaseException:
                pass
        print("CV code worker failed", file=sys.stderr)
        return 2
    finally:
        protocol.close()
        del limit_owner


if __name__ == "__main__":
    raise SystemExit(main())
