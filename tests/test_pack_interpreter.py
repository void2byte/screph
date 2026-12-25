import io
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

from runtime.dependencies.install_process import InstallProcess, InstallProcessResult
from runtime.dependencies.pack_interpreter import InterpreterProbeError, SelectedInterpreterProbe, PROBE_FORMAT
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from runtime.pack_target import InterpreterObservation, validate_interpreter_target


def observation():
    return InterpreterObservation(tuple({
        "implementation_name": "cpython", "implementation_version": "3.12.10", "os_name": "nt",
        "platform_machine": "AMD64", "platform_python_implementation": "CPython",
        "platform_release": "11", "platform_system": "Windows", "platform_version": "10.0.26100",
        "python_full_version": "3.12.10", "python_version": "3.12", "sys_platform": "win32",
    }.items()), 64, False, False, "", "cp312-win_amd64", "cpython-312", None, None)


class ProtocolProcess:
    def __init__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs
        self.cleanup_complete = True
        self.cleanup_error_code = None
        self.forced_cancel_observed_alive = False
        self.cancelled = False
        self.output = None

    def run(self):
        payload = {"format": PROBE_FORMAT, "nonce": self.command[-1],
                   "executable": os.path.realpath(self.command[0]), "observation": observation().to_document()}
        content = (json.dumps(payload) + "\n").encode() if self.output is None else self.output
        return InstallProcessResult(0, content, b"", self.cancelled, None, self.cleanup_complete)

    def request_stop(self):
        self.cancelled = True

    def finish_cleanup(self):
        return self.cleanup_complete


def test_probe_is_inert_and_runs_only_explicit_isolated_stdlib(tmp_path):
    made = []
    def factory(command, **kwargs):
        made.append(ProtocolProcess(command, **kwargs))
        return made[-1]
    selected = str(tmp_path / "selected.exe")
    probe = SelectedInterpreterProbe((selected,), cwd=tmp_path, process_factory=factory)
    assert probe.observation is None
    assert made[0].command[:4] == (selected, "-I", "-S", "-c")
    script = made[0].command[4]
    assert "packaging" not in script and "site-packages" not in script
    assert probe.run() == observation()


@pytest.mark.parametrize("payload", [b'{}\n', b'{"nonce":1,"nonce":2}\n', b'{}\n{}\n', b'\xff\n', b'NaN\n'])
def test_probe_rejects_invalid_or_duplicate_protocol(tmp_path, payload):
    process = None
    def factory(command, **kwargs):
        nonlocal process
        process = ProtocolProcess(command, **kwargs)
        process.output = payload
        return process
    probe = SelectedInterpreterProbe((str(tmp_path / "python.exe"),), cwd=tmp_path, process_factory=factory)
    with pytest.raises(InterpreterProbeError, match="interpreter_probe_invalid"):
        probe.run()


def test_probe_does_not_publish_before_cleanup(tmp_path):
    def factory(command, **kwargs):
        value = ProtocolProcess(command, **kwargs)
        value.cleanup_complete = False
        value.cleanup_error_code = "install_tree_cleanup_incomplete"
        return value
    probe = SelectedInterpreterProbe((str(tmp_path / "python.exe"),), cwd=tmp_path, process_factory=factory)
    with pytest.raises(InterpreterProbeError, match="install_cleanup_pending"):
        probe.run()
    assert probe.observation is None and probe.cleanup_complete is False


def test_cancel_does_not_hide_complete_invalid_reply(tmp_path):
    def factory(command, **kwargs):
        value = ProtocolProcess(command, **kwargs)
        value.cancelled = True
        value.output = b'{}\n'
        return value
    probe = SelectedInterpreterProbe((str(tmp_path / "python.exe"),), cwd=tmp_path, process_factory=factory)
    with pytest.raises(InterpreterProbeError, match="interpreter_probe_invalid"):
        probe.run()


class Owner:
    def __init__(self, output=b"ok", *, code=0, finish_results=(True,), stdout=None):
        self.stdout = stdout or io.BytesIO(output)
        self.stderr = io.BytesIO(b"diagnostic")
        self.stdin = io.BytesIO()
        self.process = SimpleNamespace(stdin=self.stdin, stdout=self.stdout, stderr=self.stderr)
        self.status = SimpleNamespace(identity=object(), error_code=None,
                                      exit_receipt=None if code is None else SimpleNamespace(returncode=code))
        self.finishes = list(finish_results)
        self.stop = threading.Event()
        self.started = False
        self.signal_count = 0

    def start(self, command, **kwargs):
        self.started = True

    def poll_target_status(self):
        return self.status

    def request_stop(self):
        self.stop.set()

    def signal_stop(self):
        self.signal_count += 1
        if self.status.exit_receipt is None:
            self.status.error_code = "target_status_unknown"

    def has_exited(self):
        return False

    def finish(self, **kwargs):
        return self.finishes.pop(0) if len(self.finishes) > 1 else self.finishes[0]


def process(tmp_path, owner, **kwargs):
    return InstallProcess((str(tmp_path / "python"),), cwd=tmp_path, owner_factory=lambda: owner,
                          pipe_read=lambda stream, budget, platform: stream.read(budget), platform="linux", **kwargs)


def test_process_flood_is_bounded_and_tree_is_cleaned(tmp_path):
    owner = Owner(output=b"x" * 5000)
    runner = process(tmp_path, owner, max_stdout_bytes=100, max_output_bytes=1000)
    result = runner.run()
    assert result.error_code == "install_output_limit"
    assert result.stdout == b"" and len(result.stderr) <= 8192
    assert result.cleanup_complete is True
    assert owner.stdout.closed and owner.stderr.closed and owner.stdin.closed


def test_process_retains_same_owner_for_explicit_cleanup_retry(tmp_path):
    owner = Owner(finish_results=(False, True))
    runner = process(tmp_path, owner)
    result = runner.run()
    assert result.cleanup_complete is False
    assert runner.cleanup_error_code == "install_tree_cleanup_incomplete"
    assert not owner.stdout.closed
    assert runner.finish_cleanup() is True
    assert runner._owner is owner and owner.stdout.closed


def test_linux_own_cancel_unknown_receipt_is_not_fake_target_failure(tmp_path):
    owner = Owner(code=None)
    runner = process(tmp_path, owner)
    entered = threading.Event()
    original = owner.poll_target_status
    def status():
        entered.set()
        return original()
    owner.poll_target_status = status
    results = []
    thread = threading.Thread(target=lambda: results.append(runner.run()))
    thread.start()
    assert entered.wait(1)
    runner.request_stop()
    thread.join(2)
    assert not thread.is_alive()
    assert results[0].cancelled and results[0].error_code is None and results[0].cleanup_complete


def test_natural_nonzero_before_cancel_remains_primary(tmp_path):
    owner = Owner(code=7)
    runner = process(tmp_path, owner)
    original = owner.poll_target_status
    def status():
        runner.request_stop()
        return original()
    owner.poll_target_status = status
    result = runner.run()
    assert result.cancelled and result.error_code == "install_command_failed"


def test_ambiguous_stdio_close_is_sticky(tmp_path):
    class BadClose(io.BytesIO):
        calls = 0
        def close(self):
            self.calls += 1
            super().close()
            raise OSError("close failed after closed changed")
    stream = BadClose(b"ok")
    runner = process(tmp_path, Owner(stdout=stream))
    assert runner.run().cleanup_complete is False
    assert runner.finish_cleanup() is False
    assert stream.calls == 1 and runner.cleanup_error_code == "install_stdio_close_uncertain"


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows read-only fixture")
def test_actual_selected_interpreter_isolated_stdlib_fixture(tmp_path):
    # No packages, venv, ML, download or installation are performed.
    (tmp_path / "sitecustomize.py").write_text("raise RuntimeError('must remain isolated')")
    probe = SelectedInterpreterProbe((sys.executable,), cwd=tmp_path)
    value = probe.run()
    assert value.platform == "windows" and value.pointer_bits == 64
    assert value.python_full_version.startswith("3.12.")
    validate_interpreter_target(WINDOWS_CPYTHON_312_CPU_TARGET, value)
    assert probe.cleanup_complete is True
