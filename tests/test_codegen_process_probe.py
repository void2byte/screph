import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codegen import agent_runtime


@pytest.mark.parametrize("exists", [True, False])
def test_process_probe_does_not_signal_the_process(monkeypatch, exists):
    def forbid_signal(*args):
        pytest.fail("Checking process existence must never signal a process")

    calls = []
    monkeypatch.setattr(agent_runtime.os, "kill", forbid_signal)
    monkeypatch.setattr(
        agent_runtime.psutil, "pid_exists", lambda pid: calls.append(pid) or exists
    )
    assert agent_runtime.is_process_running(4242) is exists
    assert calls == [4242]


@pytest.fixture
def registry(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_runtime, "CODEGEN_INSTANCES_DIR", tmp_path)
    return tmp_path


def _record(registry, *, pid=4242, created=1000.0, instance_id=None):
    instance = agent_runtime.CodegenInstance(
        pid=pid, process_create_time=created,
        instance_id=instance_id or uuid.uuid4().hex, session_id="audit",
        shutdown_request_path=str(registry / "shutdown.json"),
    )
    path = registry / f"{instance.instance_id}.json"
    path.write_text(json.dumps({"registry_version": 1, **asdict(instance)}), encoding="utf-8")
    return instance, path


def test_pid_reuse_discards_only_the_stale_launch_without_signalling(monkeypatch, registry):
    old, old_path = _record(registry)
    current, current_path = _record(registry, created=2000.0)
    monkeypatch.setattr(agent_runtime.psutil, "Process", lambda pid: SimpleNamespace(
        create_time=lambda: 2000.0, is_running=lambda: True,
    ))
    monkeypatch.setattr(agent_runtime.os, "kill", lambda *args: pytest.fail("Unexpected signal"))
    assert agent_runtime.list_codegen_instances(clean_stale=False) == [current]
    assert old_path.exists()
    assert agent_runtime.list_codegen_instances() == [current]
    assert not old_path.exists()
    agent_runtime.unregister_codegen_instance(old)
    assert current_path.exists()


@pytest.mark.parametrize("mismatch", ["creation", "session", "unregistered"])
def test_force_shutdown_rejects_stale_or_unregistered_identity(monkeypatch, registry, mismatch):
    target, path = _record(registry)
    process = SimpleNamespace(create_time=lambda: 1000.0, is_running=lambda: True)
    if mismatch == "creation":
        process.create_time = lambda: 2000.0
    elif mismatch == "session":
        target = replace(target, session_id="other-session")
    else:
        path.unlink()
    monkeypatch.setattr(agent_runtime.psutil, "Process", lambda pid: process)
    # The fake deliberately has no kill/children methods: no destructive path may run.
    assert agent_runtime.terminate_codegen_instances([target]) == []


def test_bad_registry_or_denied_probe_is_not_an_empty_process_list(monkeypatch, registry):
    _, path = _record(registry)
    def denied(pid):
        raise agent_runtime.psutil.AccessDenied(pid)
    monkeypatch.setattr(agent_runtime.psutil, "Process", denied)
    with pytest.raises(agent_runtime.CodegenRegistryError):
        agent_runtime.list_codegen_instances()
    assert path.exists()
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(agent_runtime.CodegenRegistryError, match="must be an object"):
        agent_runtime.list_codegen_instances()
    assert path.exists()


def test_termination_timeout_is_not_success(monkeypatch, registry):
    target, path = _record(registry)
    killed = []
    process = SimpleNamespace(
        pid=4242, create_time=lambda: 1000.0, is_running=lambda: True,
        children=lambda recursive: [], kill=lambda: killed.append(4242),
    )
    monkeypatch.setattr(agent_runtime.psutil, "Process", lambda pid: process)
    monkeypatch.setattr(agent_runtime.psutil, "wait_procs", lambda processes, timeout: ([], processes))
    assert agent_runtime.terminate_codegen_instances([target]) == []
    assert killed == [4242]
    assert path.exists()


def test_shutdown_reader_rejects_malformed_and_unaddressed_requests(registry):
    path = registry / "shutdown.json"
    for payload in ([], {"request_id": "old-global-request"}):
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert agent_runtime.get_codegen_shutdown_request_from_path(path) is None
    target_id = uuid.uuid4().hex
    request = agent_runtime.build_codegen_shutdown_request(target_instance_ids=(target_id,), reason="update")
    agent_runtime.write_codegen_shutdown_request_file(path, request)
    assert agent_runtime.get_codegen_shutdown_request_from_path(path) == request


def test_registered_process_tree_can_be_stopped_with_its_exact_reference(registry):
    # Only test-owned processes are created/terminated. No GUI or model runtime.
    script = """
import subprocess, sys, time
from pathlib import Path
from ide_interaction.codegen import agent_runtime as runtime
runtime.CODEGEN_INSTANCES_DIR = Path(sys.argv[1])
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
try:
    instance = runtime.create_codegen_instance(session_id='probe', context_path=str(Path(sys.argv[1]) / 'context.json'), shutdown_request_path=str(Path(sys.argv[1]) / 'shutdown.json'))
    runtime.register_codegen_instance(instance)
    time.sleep(30)
finally:
    child.kill()
    child.wait(timeout=5)
"""
    process = subprocess.Popen([sys.executable, "-c", script, str(registry)], stdout=subprocess.DEVNULL)
    child_refs = []
    owned_refs = []
    try:
        deadline = time.monotonic() + 8.0
        instances = []
        while time.monotonic() < deadline:
            instances = agent_runtime.list_codegen_instances()
            if instances or process.poll() is not None:
                break
            time.sleep(0.05)
        assert len(instances) == 1, f"Child failed to register: {process.poll()}"
        target = instances[0]
        owned_refs = agent_runtime.psutil.Process(process.pid).children(recursive=True)
        assert target.pid in {process.pid, *(child.pid for child in owned_refs)}
        child_refs = agent_runtime.psutil.Process(target.pid).children(recursive=True)
        assert child_refs
        assert agent_runtime.terminate_codegen_instances([target]) == [target.pid]
        assert process.wait(timeout=3) is not None
        assert not any(child.is_running() for child in child_refs)
        assert agent_runtime.list_codegen_instances() == []
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        for child in reversed(owned_refs):
            try:
                child.kill()
            except agent_runtime.psutil.NoSuchProcess:
                pass
