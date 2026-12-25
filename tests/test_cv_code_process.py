from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import threading
import time

import numpy as np
import pytest

from runtime.qt_jobs import JobCancelled
from screen_selector.cv.programmable.code_process import CodeExecutionError, execute_code
from screen_selector.cv.programmable.runtime_selection import selected_cv_python
from screen_selector.cv.programmable.wire import (
    encode_memory_message, decode_memory_message,
    WireError,
)


def test_execute_code_transforms_array_and_nested_json_values() -> None:
    image = np.arange(12, dtype=np.uint8).reshape(3, 4)
    result = execute_code(
        """
import numpy as np
def process(inputs):
    return {
        'image': inputs['image'] + np.uint8(inputs['offset']),
        'meta': {'labels': list(reversed(inputs['labels']))},
    }
""",
        {"image": image, "offset": 2, "labels": ["a", "b"]},
        python_executable=sys.executable,
    )

    np.testing.assert_array_equal(result["image"], image + 2)
    assert result["meta"] == {"labels": ["b", "a"]}


def test_execute_code_accepts_empty_output_map() -> None:
    assert execute_code(
        "def process(inputs):\n    return {}\n",
        {},
        python_executable=sys.executable,
    ) == {}


def test_code_requires_explicit_python_and_selected_runtime_settings() -> None:
    from types import SimpleNamespace

    with pytest.raises(CodeExecutionError) as missing:
        execute_code("def process(inputs):\n    return {}\n", {})
    assert missing.value.code == "runtime_required"

    with pytest.raises(CodeExecutionError) as missing_settings:
        selected_cv_python(panel=None)
    assert missing_settings.value.code == "runtime_required"

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            assert key == "runtime_dependencies.components"
            return {"cv.runtime": {
                "selected_source": "custom",
                "custom_path": sys.executable,
            }}

    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=Settings()))
    assert Path(selected_cv_python(panel=panel)).resolve() == Path(sys.executable).resolve()

    class MissingSettings(Settings):
        def get_setting(self, key, default=None, expected_type=None):
            return {"cv.runtime": {"selected_source": "skip"}}

    missing_panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=MissingSettings()))
    with pytest.raises(CodeExecutionError) as unavailable:
        selected_cv_python(panel=missing_panel)
    assert unavailable.value.code == "runtime_unavailable"


@pytest.mark.parametrize(
    ("source", "expected_code"),
    [
        ("def process(inputs):\n    raise ValueError('bad value')\n", "execution_error"),
        ("import os\ndef process(inputs):\n    os._exit(23)\n", "worker_crashed"),
    ],
)
def test_execute_code_reports_exception_and_crash(
    source: str, expected_code: str
) -> None:
    with pytest.raises(CodeExecutionError) as caught:
        execute_code(source, {}, python_executable=sys.executable)
    assert caught.value.code == expected_code


def test_execute_code_times_out_and_cancels() -> None:
    source = "import time\ndef process(inputs):\n    time.sleep(30)\n    return {}\n"
    with pytest.raises(CodeExecutionError) as timed_out:
        execute_code(
            source,
            {},
            timeout_seconds=0.2,
            python_executable=sys.executable,
        )
    assert timed_out.value.code == "timeout"

    cancel = threading.Event()
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    try:
        started = time.monotonic()
        with pytest.raises(CodeExecutionError) as cancelled:
            execute_code(
                source,
                {},
                timeout_seconds=10,
                cancel_requested=cancel.is_set,
                python_executable=sys.executable,
            )
        assert cancelled.value.code == "cancelled"
        assert time.monotonic() - started < 5
    finally:
        timer.cancel()


def test_cancel_cleans_up_worker_process_tree(tmp_path: Path) -> None:
    marker = tmp_path / "orphan.txt"
    source = """
import subprocess
import sys
import time
def process(inputs):
    child = "import pathlib,sys,time; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('orphan')"
    subprocess.Popen([sys.executable, '-c', child, inputs['marker']])
    time.sleep(30)
    return {}
"""
    cancel = threading.Event()
    timer = threading.Timer(0.25, cancel.set)
    timer.start()
    try:
        with pytest.raises(CodeExecutionError) as cancelled:
            execute_code(
                source,
                {"marker": str(marker)},
                timeout_seconds=10,
                cancel_requested=cancel.is_set,
                python_executable=sys.executable,
            )
        assert cancelled.value.code == "cancelled"
    finally:
        timer.cancel()
    time.sleep(1.2)
    assert not marker.exists()


def test_raising_cancel_callback_is_propagated_after_tree_cleanup(
    tmp_path: Path,
) -> None:
    started_marker = tmp_path / "started.txt"
    orphan_marker = tmp_path / "orphan.txt"
    source = """
import pathlib
import subprocess
import sys
import time
def process(inputs):
    child = "import pathlib,sys,time; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('orphan')"
    subprocess.Popen([sys.executable, '-c', child, inputs['orphan_marker']])
    pathlib.Path(inputs['started_marker']).write_text('started')
    time.sleep(30)
    return {}
"""

    def checkpoint() -> bool:
        if started_marker.exists():
            raise JobCancelled("test cancellation")
        return False

    with pytest.raises(JobCancelled, match="test cancellation"):
        execute_code(
            source,
            {
                "started_marker": str(started_marker),
                "orphan_marker": str(orphan_marker),
            },
            timeout_seconds=10,
            cancel_requested=checkpoint,
            python_executable=sys.executable,
        )
    time.sleep(1.2)
    assert not orphan_marker.exists()


IDENTITY = dict(request_id="a"*32, source_sha256="b"*64, worker_sha256="c"*64)


@pytest.mark.parametrize("edit", [
    {"file": "../outside"}, {"dtype": "O", "dtype_descr": "|O", "nbytes": 8, "size": 8},
    {"sha256": "0"*64}, {"sha256": None}, {"sha256": "é"*64},
    {"shape": [2**30]}, {"shape": [True]}, {"nbytes": True},
])
def test_ram_array_rejects_escape_object_hash_and_shape_before_allocation(monkeypatch, edit):
    raw = encode_memory_message({"value": np.arange(3, dtype=np.int16)}, identity=IDENTITY)
    document = json.loads(raw)
    document["payload"]["items"][0][1].update(edit)
    monkeypatch.setattr(np, "frombuffer", lambda *args, **kwargs: pytest.fail("invalid array allocated"))
    with pytest.raises(WireError):
        decode_memory_message(json.dumps(document).encode(), expected_identity=IDENTITY)


@pytest.mark.parametrize("value", [
    np.array(7, dtype=">i4"), np.zeros((0, 3), np.float64),
    np.array([(1, 2.5)], dtype=[("number", ">i2"), ("value", "<f8")]),
    np.zeros((2,), dtype="V0"), np.array([float("nan"), float("inf")], np.float64),
])
def test_ram_array_preserves_scalar_empty_structured_endian_and_raw_float_bits(value):
    message = encode_memory_message({"value": value}, identity=IDENTITY)
    returned, source = decode_memory_message(message, expected_identity=IDENTITY)
    assert source is None and returned["value"].dtype == value.dtype
    assert returned["value"].shape == value.shape
    assert returned["value"].tobytes() == value.tobytes()


@pytest.mark.parametrize("raw", [b'{"schema":0,"schema":1}', b'{"number":NaN}'])
def test_ram_wire_rejects_duplicate_and_nonfinite_metadata(raw):
    with pytest.raises(WireError):
        decode_memory_message(raw, expected_identity=IDENTITY)


def test_real_ram_worker_isolates_native_stdout_and_keeps_per_call_work_directory_empty():
    source = """import os
def process(inputs):
    os.write(1, b'NATIVE PRINT MUST NOT REPLACE PROTOCOL')
    print('Python diagnostic')
    return {'image': inputs['image'], 'files': os.listdir('.'), 'source_path': __file__}
"""
    result = execute_code(source, {"image": np.zeros((915, 1282, 3), np.uint8)},
                          python_executable=sys.executable)
    assert result["files"] == [] and result["source_path"] == "<cv-code>"
    assert result["image"].shape == (915, 1282, 3)


def test_ram_wire_rejects_object_values_and_wrong_request_identity():
    with pytest.raises(WireError, match="object"):
        encode_memory_message({"image": np.array([object()], dtype=object)}, identity=IDENTITY)
    valid = encode_memory_message({}, identity=IDENTITY)
    with pytest.raises(WireError, match="identity"):
        decode_memory_message(valid, expected_identity={**IDENTITY, "request_id":"d"*32})

def test_cleanup_timeout_retains_exact_owner_and_preserves_primary_cancellation():
    from types import SimpleNamespace
    from pathlib import Path
    from screen_selector.cv.programmable import code_process as owner
    execution = owner._CodeExecutionOwner()
    workspace = Path(execution.workspace.name)
    original = JobCancelled("original cancellation")
    class Process:
        stopped = 0
        ready = False
        def request_stop(self, reason):
            self.stopped += 1
        def wait(self, timeout):
            if not self.ready:
                raise TimeoutError("cleanup delayed")
            return SimpleNamespace(process_tree_cleanup_error=False)
    process = Process()
    execution.process = process
    try:
        assert execution.close(original) is False
        assert original.cv_execution_owner is execution
        assert original.cv_cleanup_complete is False
        assert workspace.is_dir() and execution in owner._RETAINED_EXECUTIONS
        assert not execution.cleanup_complete
        process.ready = True
        assert execution.close() and execution.cleanup_complete
        assert execution not in owner._RETAINED_EXECUTIONS and not workspace.exists()
    finally:
        process.ready = True
        execution.close()


def test_terminal_cleanup_error_uses_shared_retry_and_releases_workspace_after_confirmation():
    from pathlib import Path
    from types import SimpleNamespace
    from screen_selector.cv.programmable import code_process as owner
    execution = owner._CodeExecutionOwner()
    path = Path(execution.workspace.name)
    failed = SimpleNamespace(process_tree_cleanup_error="job_close_failed")
    confirmed = SimpleNamespace(process_tree_cleanup_error="")
    retries = []
    def retry(*, timeout):
        retries.append(timeout)
        return confirmed
    execution.process = SimpleNamespace(retry_cleanup=retry)
    execution.receipt = failed
    assert execution.close()
    assert retries == [2.0] and execution.receipt is confirmed
    assert execution.cleanup_complete and not path.exists()


def test_memory_transfer_retries_only_blocked_chunk_with_bounded_backpressure():
    from screen_selector.cv.programmable import code_process as owner
    class Process:
        def __init__(self):
            self.accepted = []
            self.blocked = False
        def send_input(self, chunk):
            if not self.blocked:
                self.blocked = True
                raise BufferError("queue full")
            self.accepted.append(chunk)
            return True
        def wait(self, timeout):
            raise TimeoutError()
    process = Process()
    payload = b"x" * 150000
    owner._send_request(process, b"header", payload, None)
    assert b"".join(process.accepted) == b"header" + payload
    assert max(map(len, process.accepted)) <= 65536


def test_ram_envelope_limits_source_and_metadata_before_array_decode(monkeypatch):
    from screen_selector.cv.programmable import wire
    valid = json.loads(encode_memory_message({}, identity=IDENTITY))
    valid["source"] = "x" * (4 * 1024 * 1024 + 1)
    monkeypatch.setattr(wire, "_decode", lambda *args: pytest.fail("source rejected after values"))
    with pytest.raises(WireError, match="source"):
        decode_memory_message(json.dumps(valid).encode(), expected_identity=IDENTITY, expect_source=True)


def test_worker_protocol_writes_all_bytes_after_partial_writes():
    from screen_selector.cv.programmable.code_worker import _write_response
    class Writer:
        def __init__(self):
            self.output = bytearray()
            self.flushes = 0
        def write(self, value):
            assert isinstance(value, memoryview)
            self.output.extend(value[:3])
            return min(3, len(value))
        def flush(self):
            self.flushes += 1
    writer = Writer()
    _write_response(writer, b"complete native protocol message")
    assert writer.output == b"complete native protocol message" and writer.flushes == 1


@pytest.mark.parametrize("written", [0, None, -1, 100, True])
def test_worker_protocol_rejects_invalid_write_count_without_replaying(written):
    from types import SimpleNamespace
    from screen_selector.cv.programmable.code_worker import _write_response
    with pytest.raises(OSError):
        _write_response(SimpleNamespace(write=lambda _: written, flush=lambda:pytest.fail("incomplete flushed")),
                        b"message")


@pytest.mark.parametrize("raising", [False, True])
def test_late_cancellation_after_completed_receipt_cannot_publish_result(monkeypatch, raising):
    from types import SimpleNamespace
    from runtime.process_host import ProcessTerminalState
    from screen_selector.cv.programmable import code_process as owner
    decoded = []
    original = JobCancelled("late caller cancellation")
    def checkpoint():
        if decoded:
            if raising:
                raise original
            return True
        return False
    class Host:
        def start(self, spec, *, on_output):
            identity = json.loads(spec.argv[4])
            raw = encode_memory_message({"result": "finished"}, identity=identity)
            on_output(SimpleNamespace(value="stdout"), raw.decode("ascii"))
            return SimpleNamespace(send_input=lambda _:True,
                wait=lambda timeout:SimpleNamespace(state=ProcessTerminalState.COMPLETED,
                                                    process_tree_cleanup_error=False))
    real_decode = owner.decode_memory_message
    def decode(*args, **kwargs):
        value = real_decode(*args, **kwargs)
        decoded.append(True)
        return value
    monkeypatch.setattr(owner, "ControlledProcessHost", Host)
    monkeypatch.setattr(owner, "decode_memory_message", decode)
    with pytest.raises(JobCancelled if raising else CodeExecutionError) as caught:
        execute_code("def process(inputs):\n    return {}\n", {}, python_executable=sys.executable,
                     cancel_requested=checkpoint)
    if raising:
        assert caught.value is original
    else:
        assert caught.value.code == "cancelled"
