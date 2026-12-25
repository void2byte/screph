from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from runtime.process_host import (
    PROCESS_PROTOCOL_VERSION,
    ControlledProcessHost,
    ProcessLaunchError,
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessStream,
    ProcessSubjectRef,
    ProcessTerminalState,
)


def _subject(path: Path, *, digest: str | None = None) -> ProcessSubjectRef:
    actual = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return ProcessSubjectRef(
        subject_id=f"test-script:{path.name}",
        subject_revision=actual,
        file_path=str(path.resolve()),
        digest=digest or actual,
    )


def _spec(
    path: Path,
    *,
    protocol_mode: ProcessProtocolMode = ProcessProtocolMode.RAW,
    timeout_seconds: float | None = None,
    stop_grace_seconds: float = 0.5,
    stdout_limit_bytes: int = 4096,
    stderr_limit_bytes: int = 4096,
    environment: dict[str, str] | None = None,
    subject: ProcessSubjectRef | None = None,
) -> ProcessLaunchSpec:
    inherited = tuple(
        name
        for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    )
    return ProcessLaunchSpec(
        launch_id=f"launch:{path.stem}",
        executable=str(Path(sys.executable).resolve()),
        argv=("-I", "-u", str(path.resolve())),
        cwd=str(path.parent.resolve()),
        subject=subject or _subject(path),
        inherited_environment=inherited,
        environment={
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            **dict(environment or {}),
        },
        protocol_mode=protocol_mode,
        timeout_seconds=timeout_seconds,
        stop_grace_seconds=stop_grace_seconds,
        stdout_limit_bytes=stdout_limit_bytes,
        stderr_limit_bytes=stderr_limit_bytes,
    )


def test_raw_process_uses_exact_subject_allowlisted_environment_and_streams(
    tmp_path,
    monkeypatch,
):
    script = tmp_path / "raw_child.py"
    script.write_text(
        """
import os
import sys

print(os.environ["SCREPH_VISIBLE_ENV"])
print(os.environ.get("SCREPH_HIDDEN_ENV", "hidden-is-absent"))
print("stderr-line", file=sys.stderr)
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("SCREPH_HIDDEN_ENV", "must-not-leak")
    observed: list[tuple[ProcessStream, str]] = []

    session = ControlledProcessHost().start(
        _spec(script, environment={"SCREPH_VISIBLE_ENV": "visible"}),
        on_output=lambda stream, text: observed.append((stream, text)),
    )
    receipt = session.wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.COMPLETED
    assert receipt.exit_code == 0
    assert receipt.subject_digest == _subject(script).digest
    assert "visible" in receipt.stdout_tail
    assert "hidden-is-absent" in receipt.stdout_tail
    assert "must-not-leak" not in receipt.stdout_tail
    assert "stderr-line" in receipt.stderr_tail
    assert any(stream is ProcessStream.STDOUT for stream, _text in observed)
    assert any(stream is ProcessStream.STDERR for stream, _text in observed)
    assert receipt.containment in {"windows_job", "posix_process_group"}
    assert receipt.process_tree_cleanup in {
        "job_terminated_and_closed",
        "process_group_already_empty",
        "process_group_kill_sent",
    }
    assert receipt.process_tree_cleanup_error == ""


def test_subject_digest_mismatch_is_rejected_before_launch(tmp_path):
    script = tmp_path / "digest_child.py"
    script.write_text("print('must not run')\n", encoding="utf-8")
    stale = _subject(script, digest="sha256:" + "0" * 64)

    with pytest.raises(ProcessLaunchError, match="digest mismatch"):
        ControlledProcessHost().start(_spec(script, subject=stale))


def test_duplex_input_uses_bounded_writer_and_existing_terminal_receipt(tmp_path):
    script = tmp_path / 'duplex_child.py'
    script.write_text('import sys\nvalue = sys.stdin.buffer.read(4)\nsys.stdout.buffer.write(value)\nsys.stdout.flush()\n', encoding='utf-8')
    session = ControlledProcessHost().start(_spec(script, protocol_mode=ProcessProtocolMode.RAW_DUPLEX))
    try:
        with pytest.raises(ValueError): session.send_control({'command': 'anything'})
        with pytest.raises(ValueError): session.send_input(b'x' * 65537)
        assert session.send_input('шаг'.encode('utf-8')[:4])
        receipt = session.wait(timeout=10)
        assert receipt.state is ProcessTerminalState.COMPLETED
        assert receipt.stdout_tail == 'ша'
        assert receipt.process_tree_cleanup_error == ''
        assert session.send_input(b'late') is False
    finally:
        session.close()


def test_process_output_is_bounded_and_reports_total_bytes(tmp_path):
    script = tmp_path / "large_output_child.py"
    script.write_text("print('x' * 10000)\n", encoding="utf-8")

    receipt = ControlledProcessHost().start(
        _spec(script, stdout_limit_bytes=128)
    ).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.COMPLETED
    assert receipt.stdout_truncated is True
    assert receipt.stdout_total_bytes > 10_000
    assert len(receipt.stdout_tail.encode("utf-8")) <= 128


def test_typed_terminal_outcome_remains_distinct_from_exit_code(tmp_path):
    script = tmp_path / "typed_mismatch_child.py"
    script.write_text(
        f"""
import json
import sys

def emit(kind, payload):
    print(json.dumps({{"protocol": {PROCESS_PROTOCOL_VERSION!r}, "type": kind, "payload": payload}}, separators=(",", ":")), flush=True)

emit("ready", {{"worker": "test"}})
emit("event", {{"name": "progress", "value": 1}})
emit("terminal", {{"status": "succeeded", "summary": "typed success", "result": {{"value": 7}}}})
sys.exit(7)
""".strip(),
        encoding="utf-8",
    )
    events = []

    receipt = ControlledProcessHost().start(
        _spec(script, protocol_mode=ProcessProtocolMode.NDJSON_V1),
        on_protocol_event=events.append,
    ).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.FAILED
    assert receipt.exit_code == 7
    assert receipt.protocol_terminal_status == "succeeded"
    assert receipt.protocol_terminal_summary == "typed success"
    assert receipt.protocol_result["value"] == 7
    assert [event.message_type for event in events] == [
        "ready",
        "event",
        "terminal",
    ]


def test_unknown_protocol_message_is_terminal_protocol_error(tmp_path):
    script = tmp_path / "unknown_protocol_child.py"
    script.write_text(
        f"""
import json
print(json.dumps({{"protocol": {PROCESS_PROTOCOL_VERSION!r}, "type": "mystery", "payload": {{}}}}), flush=True)
""".strip(),
        encoding="utf-8",
    )

    receipt = ControlledProcessHost().start(
        _spec(script, protocol_mode=ProcessProtocolMode.NDJSON_V1)
    ).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.PROTOCOL_ERROR
    assert "unsupported child message type" in receipt.protocol_error


def test_typed_stop_is_cooperative_and_receipted(tmp_path):
    script = tmp_path / "cooperative_child.py"
    script.write_text(
        f"""
import json
import sys

def emit(kind, payload):
    print(json.dumps({{"protocol": {PROCESS_PROTOCOL_VERSION!r}, "type": kind, "payload": payload}}, separators=(",", ":")), flush=True)

emit("ready", {{"worker": "test"}})
request = json.loads(sys.stdin.readline())
assert request["protocol"] == {PROCESS_PROTOCOL_VERSION!r}
assert request["type"] == "stop"
emit("terminal", {{"status": "cancelled", "summary": request["payload"]["reason"], "result": {{}}}})
""".strip(),
        encoding="utf-8",
    )
    ready = threading.Event()

    def observe(message) -> None:
        if message.message_type == "ready":
            ready.set()

    session = ControlledProcessHost().start(
        _spec(
            script,
            protocol_mode=ProcessProtocolMode.NDJSON_V1,
            stop_grace_seconds=1.0,
        ),
        on_protocol_event=observe,
    )
    assert ready.wait(5.0)
    assert session.request_stop("test cancellation")
    receipt = session.wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.CANCELLED
    assert receipt.stop_requested is True
    assert receipt.stop_reason == "test cancellation"
    assert receipt.protocol_terminal_status == "cancelled"
    assert receipt.protocol_terminal_summary == "test cancellation"
    assert receipt.forced_termination is False


def test_timeout_terminates_process_and_is_not_reported_as_success(tmp_path):
    script = tmp_path / "timeout_child.py"
    script.write_text(
        "import time\nprint('started', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )

    receipt = ControlledProcessHost().start(
        _spec(
            script,
            timeout_seconds=0.2,
            stop_grace_seconds=0.1,
        )
    ).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.TIMED_OUT
    assert receipt.stop_requested is True
    assert receipt.stop_reason == "process timeout"
    # The deadline can expire before Python imports site on a busy host.
    # Timeout classification and process cleanup do not depend on startup output.


def test_typed_timeout_first_requests_cooperative_stop(tmp_path):
    script = tmp_path / "cooperative_timeout_child.py"
    script.write_text(
        f"""
import json
import sys

def emit(kind, payload):
    print(json.dumps({{"protocol": {PROCESS_PROTOCOL_VERSION!r}, "type": kind, "payload": payload}}, separators=(",", ":")), flush=True)

emit("ready", {{"worker": "timeout-test"}})
request = json.loads(sys.stdin.readline())
emit("terminal", {{"status": "cancelled", "summary": request["payload"]["reason"], "result": {{}}}})
""".strip(),
        encoding="utf-8",
    )

    receipt = ControlledProcessHost().start(
        _spec(
            script,
            protocol_mode=ProcessProtocolMode.NDJSON_V1,
            timeout_seconds=0.2,
            stop_grace_seconds=1.0,
        )
    ).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.TIMED_OUT
    assert receipt.stop_reason == "process timeout"
    assert receipt.protocol_terminal_status == "cancelled"
    assert receipt.protocol_terminal_summary == "process timeout"
    assert receipt.forced_termination is False


def test_root_exit_cleans_descendants_before_terminal_receipt(tmp_path):
    marker = tmp_path / "descendant-survived.txt"
    child_code = (
        "import time; from pathlib import Path; "
        f"time.sleep(2.0); Path({str(marker)!r}).write_text('survived', encoding='utf-8')"
    )
    script = tmp_path / "spawn_descendant.py"
    script.write_text(
        "import subprocess, sys\n"
        f"subprocess.Popen([sys.executable, '-I', '-c', {child_code!r}])\n"
        "print('root-exited', flush=True)\n",
        encoding="utf-8",
    )

    receipt = ControlledProcessHost().start(_spec(script)).wait(timeout=10.0)

    assert receipt.state is ProcessTerminalState.COMPLETED
    assert receipt.process_tree_cleanup_error == ""
    assert receipt.process_tree_cleanup in {
        "job_terminated_and_closed",
        "process_group_kill_sent",
    }
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline and not marker.exists():
        time.sleep(0.05)
    assert not marker.exists(), "a descendant outlived the controlled process receipt"


def test_typed_input_is_framed_and_late_input_is_revoked(tmp_path):
    script = tmp_path / "input_peer.py"
    script.write_text(
        "import json, sys\n"
        f"protocol = {PROCESS_PROTOCOL_VERSION!r}\n"
        "def emit(kind, payload):\n"
        " print(json.dumps(dict(protocol=protocol, type=kind, payload=payload)), flush=True)\n"
        "emit('ready', {})\n"
        "frame = json.loads(sys.stdin.buffer.readline().decode('utf-8'))\n"
        "assert frame['type'] == 'control' and frame['protocol'] == protocol\n"
        "emit('terminal', dict(status='succeeded', summary='received', result=frame['payload']))\n",
        encoding="utf-8",
    )
    session = ControlledProcessHost().start(_spec(script, protocol_mode=ProcessProtocolMode.NDJSON_V1))
    assert session.send_control({"kind": "input", "text": "Привет\n"})
    receipt = session.wait(10)
    assert receipt.state is ProcessTerminalState.COMPLETED
    assert receipt.protocol_result["text"] == "Привет\n"
    assert not session.send_control({"kind": "input", "text": "late"})


def test_backpressured_stdin_does_not_block_cancellation(tmp_path):
    script = tmp_path / "stalled_reader.py"
    script.write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    session = ControlledProcessHost().start(_spec(
        script, protocol_mode=ProcessProtocolMode.NDJSON_V1, stop_grace_seconds=.1,
    ))
    try:
        for _ in range(200):
            try:
                session.send_control({"text": "x" * 32000})
            except BufferError:
                break
        before = time.monotonic()
        assert session.request_stop("stop stalled terminal")
        assert time.monotonic() - before < .5
        receipt = session.wait(10)
        assert receipt.stop_requested
        assert receipt.forced_termination
        assert not session.send_control({"text": "late"})
    finally:
        session.close()


def _terminal_cleanup_session(job):
    """Exercise retained authority without launching any process."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    import queue
    from runtime.process_host import ControlledProcessSession, ProcessTerminalReceipt

    session = object.__new__(ControlledProcessSession)
    session._windows_job = job
    session._linux_session = None
    session._cleanup_lock = threading.Lock()
    session._lock = threading.RLock()
    session._done = threading.Event()
    session._done.set()
    session._tree_cleanup_result = None
    session._reader_threads = ()
    session._writer_thread = None
    session._control_queue = queue.Queue(maxsize=128)
    session._process = SimpleNamespace(stdin=None)
    now = datetime.now(timezone.utc)
    session._receipt = ProcessTerminalReceipt(
        launch_id="retained-launch", subject_id="test", subject_revision="revision",
        subject_digest="sha256:" + "a" * 64, state=ProcessTerminalState.PROTOCOL_ERROR,
        exit_code=7, started_at=now, completed_at=now, duration_ms=10,
        stdout_tail="", stderr_tail="", stdout_total_bytes=0, stderr_total_bytes=0,
        stdout_truncated=False, stderr_truncated=False, containment="windows_job",
        process_tree_cleanup="job_cleanup_failed", process_tree_cleanup_error="initial error",
        protocol_error="primary protocol failure",
    )
    session._on_terminal = lambda _: pytest.fail("retry repeated the terminal callback")
    return session


class _RetryJob:
    def __init__(self, *, failure=None):
        self.failure = failure
        self.calls = []
        self.empty = True

    def _call(self, name):
        self.calls.append(name)
        if self.failure == name:
            self.failure = None
            raise OSError("injected " + name)

    def terminate(self, exit_code):
        self._call("terminate")

    def is_empty(self):
        self._call("is_empty")
        return self.empty

    def close(self):
        self._call("close")


@pytest.mark.parametrize("failure", ["terminate", "is_empty", "close"])
def test_cleanup_retry_retains_exact_job_until_empty_and_closed(failure):
    job = _RetryJob(failure=failure)
    session = _terminal_cleanup_session(job)
    original = session._receipt
    failed = session.retry_cleanup(timeout=.1)
    assert failed.process_tree_cleanup_error
    assert session._windows_job is job
    if failure != "close":
        assert "close" not in job.calls
    recovered = session.retry_cleanup(timeout=.1)
    assert recovered.process_tree_cleanup_error == ""
    assert session._windows_job is None
    assert recovered.state is original.state
    assert recovered.protocol_error == original.protocol_error
    assert recovered.exit_code == original.exit_code
    assert recovered.completed_at == original.completed_at
    assert original.process_tree_cleanup_error == "initial error"
    calls = list(job.calls)
    assert session.retry_cleanup(timeout=0).process_tree_cleanup_error == ""
    assert job.calls == calls


def test_cleanup_retry_waits_for_empty_with_a_bounded_deadline():
    job = _RetryJob()
    job.empty = False
    session = _terminal_cleanup_session(job)
    started = time.monotonic()
    receipt = session.retry_cleanup(timeout=.03)
    assert time.monotonic() - started < .5
    assert receipt.process_tree_cleanup_error
    assert session._windows_job is job and "close" not in job.calls
    job.empty = True
    assert session.retry_cleanup(timeout=.1).process_tree_cleanup_error == ""


def test_cleanup_retry_serializes_authority_and_reports_busy_without_losing_it():
    job = _RetryJob()
    session = _terminal_cleanup_session(job)
    entered = threading.Event()
    release = threading.Event()
    def terminate(exit_code):
        job.calls.append("terminate")
        entered.set()
        assert release.wait(1)
    job.terminate = terminate
    results = []
    thread = threading.Thread(target=lambda: results.append(session.retry_cleanup(timeout=1)))
    thread.start()
    try:
        assert entered.wait(1)
        assert "busy" in session.retry_cleanup(timeout=.01).process_tree_cleanup_error
        assert session._windows_job is job
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()
    assert results[0].process_tree_cleanup_error == ""
    assert job.calls.count("terminate") == 1


def test_cleanup_retry_requires_stream_drain_and_never_closes_a_live_writer():
    from types import SimpleNamespace
    job = _RetryJob()
    session = _terminal_cleanup_session(job)
    active = True
    thread = SimpleNamespace(join=lambda timeout: None, is_alive=lambda: active)
    session._writer_thread = thread
    session._reader_threads = (thread,)
    closed = []
    session._process.stdin = SimpleNamespace(close=lambda: closed.append(True))
    receipt = session.retry_cleanup(timeout=0)
    assert receipt.process_tree_cleanup_error
    assert session._windows_job is None and not closed
    active = False
    assert session.retry_cleanup(timeout=0).process_tree_cleanup_error == ""
    assert closed == [True]


def test_cleanup_retry_rejects_active_session_and_does_not_reconstruct_lost_authority():
    session = _terminal_cleanup_session(None)
    session._done.clear()
    with pytest.raises(RuntimeError, match="terminal"):
        session.retry_cleanup()
    session._done.set()
    assert "unavailable" in session.retry_cleanup(timeout=0).process_tree_cleanup_error
    for timeout in (True, -1, 151, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            session.retry_cleanup(timeout=timeout)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job containment qualification")
def test_windows_cancel_drains_original_job_with_a_live_descendant(tmp_path):
    marker = tmp_path / "descendant-survived.txt"
    child = ("import time; from pathlib import Path; time.sleep(1.5); "
             f"Path({str(marker)!r}).write_text('orphan')")
    script = tmp_path / "cancel_tree.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-I', '-c', {child!r}])\n"
        "print('descendant-started', flush=True)\ntime.sleep(60)\n",
        encoding="utf-8",
    )
    ready = threading.Event()
    callbacks = []
    session = ControlledProcessHost().start(
        _spec(script),
        on_output=lambda stream, text: ready.set() if "descendant-started" in text else None,
        on_terminal=callbacks.append,
    )
    try:
        assert ready.wait(5)
        job = session._windows_job
        assert job is not None
        session.request_stop("cancel complete tree")
        receipt = session.wait(10)
        assert receipt.state is ProcessTerminalState.CANCELLED
        assert not receipt.process_tree_cleanup_error
        assert not job.is_open and session._windows_job is None
        assert not any(thread.is_alive() for thread in session._reader_threads)
        session._monitor_thread.join(1)
        session.retry_cleanup(timeout=.1)
        assert callbacks == [receipt]
        time.sleep(1.6)
        assert not marker.exists()
    finally:
        session.close()
