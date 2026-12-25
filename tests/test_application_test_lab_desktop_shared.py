"""Offline qualification uses the published stdio command and two HTTP owners."""

from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Event, Thread

import pytest

from ai_agent.external.client import ScrephClient
from ai_agent.external.handoff import create_handoff_bundle
from application_test_lab.agent_codex_desktop_shared import StdioProbe


PRIVATE = "private-context-must-never-enter-evidence"
REQUEST_B = "request-b-current"
TASK_A = "Task A; preserve its independent constraints."
TASK_B = "Task B; inspect the current owner without changing it."


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@contextmanager
def endpoint(*, task, request_id, status_request_id=None, gate=None):
    calls = []
    bearer = "test-private-bearer-must-not-enter-evidence"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.headers["Authorization"] == "Bearer " + bearer
            size = int(self.headers["Content-Length"])
            assert 0 < size <= 8 * 1024 * 1024
            request = json.loads(self.rfile.read(size))
            name = request["params"]["name"]
            calls.append(name)
            if gate is not None:
                assert gate.wait(5)
            payload = {
                "screph_context": {"request_id": request_id, "task": task,
                                   "context_snapshot": {"private": PRIVATE}},
                "screph_catalog": {"tools": [{"name": "canvas.inspect_objects"},
                                             {"name": "project.read_state"}]},
                "screph_status": {"request_id": status_request_id or request_id,
                                  "ready": True, "task": {"phase": "running"}},
            }[name]
            raw = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {
                "content": [{"type": "text", "text": json.dumps(payload)}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield {"url": f"http://127.0.0.1:{server.server_port}/mcp",
               "http_headers": {"Authorization": "Bearer " + bearer}}, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


@pytest.fixture(autouse=True)
def isolated_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))


def bundle_pair(tmp_path, config_a, config_b):
    return (create_handoff_bundle(tmp_path / "session-a" / "external", config_a, TASK_A),
            create_handoff_bundle(tmp_path / "session-b" / "external", config_b, TASK_B))


def wait(probe):
    assert probe.done.wait(15), "Stdio worker did not complete its bounded run"
    return probe.result


def test_real_generated_stdio_rejects_stopped_a_preserves_b_and_redacts_evidence(tmp_path):
    gate = Event()
    with endpoint(task=TASK_A, request_id="request-a") as (config_a, calls_a):
        with endpoint(task=TASK_B, request_id=REQUEST_B, gate=gate) as (config_b, calls_b):
            a, b = bundle_pair(tmp_path, config_a, config_b)
            try:
                a.remove_connection()
                probe = StdioProbe(a, b, expected_b_request_id=REQUEST_B,
                                   expected_b_task_text_hash=sha256(TASK_B)).start()
                assert not probe.done.is_set()  # HTTP owner remains gated; start never joins it.
                gate.set()
                result = wait(probe)
                assert probe.error == "", result
                assert result["status"] == "passed"
                assert result["transport"] == "generated_project_mcp_stdio"
                assert result["revoked_a_rejected"]
                assert result["shared_workspace"] and result["different_task_paths"]
                assert result["connection_a_id"] == a.connection_id
                assert result["connection_b_id"] == b.connection_id
                assert result["task_a_sha256"] == sha256(TASK_A)
                assert result["task_b_sha256"] == result["b_context_task_sha256"] == sha256(TASK_B)
                assert result["b_context_request_id"] == result["b_status_request_id"] == REQUEST_B
                assert result["catalog_names"] == ["canvas.inspect_objects", "project.read_state"]
                assert calls_a == []
                assert calls_b == ["screph_context", "screph_catalog", "screph_status"]
                follow_up = ScrephClient(b.connection_path).context()
                assert json.loads(follow_up["content"][0]["text"])["request_id"] == REQUEST_B
                assert a.prompt_path.read_text(encoding="utf-8") == TASK_A
                safe = json.dumps(result)
                assert not any(value in safe for value in (PRIVATE, TASK_A, TASK_B,
                    "test-private-bearer", config_b["url"], str(b.connection_path), str(b.prompt_path)))
            finally:
                gate.set()
                a.remove_connection()
                b.remove_connection()


def test_live_a_is_a_failure_instead_of_passing_revocation(tmp_path):
    with endpoint(task=TASK_A, request_id="request-a") as (config_a, _calls_a):
        with endpoint(task=TASK_B, request_id=REQUEST_B) as (config_b, _calls_b):
            a, b = bundle_pair(tmp_path, config_a, config_b)
            try:
                probe = StdioProbe(a, b, expected_b_request_id=REQUEST_B).start()
                assert wait(probe)["status"] == "failed"
                assert probe.error == "stdio_probe_revoked_a_accepted"
            finally:
                a.remove_connection()
                b.remove_connection()


@pytest.mark.parametrize("kind,expected_error", [
    ("context", "stdio_probe_b_context_request_mismatch"),
    ("status", "stdio_probe_b_status_request_mismatch"),
    ("task", "stdio_probe_b_task_hash_mismatch"),
])
def test_b_identity_and_optional_task_hash_are_asserted(tmp_path, kind, expected_error):
    with endpoint(task=TASK_A, request_id="request-a") as (config_a, _calls_a):
        with endpoint(task=TASK_B, request_id="wrong-context" if kind == "context" else REQUEST_B,
                      status_request_id="wrong-status" if kind == "status" else None) as (config_b, _calls_b):
            a, b = bundle_pair(tmp_path, config_a, config_b)
            try:
                a.remove_connection()
                probe = StdioProbe(a, b, expected_b_request_id=REQUEST_B,
                    expected_b_task_text_hash="0" * 64 if kind == "task" else None).start()
                assert wait(probe)["status"] == "failed"
                assert probe.error == expected_error
                assert PRIVATE not in json.dumps(probe.result)
            finally:
                b.remove_connection()


def fake_command(tmp_path, b, source):
    script = tmp_path / "controlled_probe_child.py"
    script.write_text(source, encoding="utf-8")
    (b.workspace / ".codex" / "config.toml").write_text(
        "[mcp_servers.screph]\ncommand = " + json.dumps(sys.executable) + "\nargs = ["
        + json.dumps(str(script)) + ', "--stdio"]\n', encoding="utf-8")


@pytest.mark.parametrize("cancel", [False, True])
def test_timeout_or_cancel_kills_and_reaps_only_probe_child(tmp_path, monkeypatch, cancel):
    from application_test_lab import agent_codex_desktop_shared as helper

    config = {"url": "http://127.0.0.1:43210/mcp", "http_headers": {"Authorization": "Bearer unused"}}
    a, b = bundle_pair(tmp_path, config, config)
    spawned = []
    real_popen = helper.subprocess.Popen

    def popen(*args, **kwargs):
        child = real_popen(*args, **kwargs)
        spawned.append(child)
        return child

    monkeypatch.setattr(helper.subprocess, "Popen", popen)
    fake_command(tmp_path, b, "import time\ntime.sleep(15)\n")
    try:
        a.remove_connection()
        probe = StdioProbe(a, b, expected_b_request_id=REQUEST_B, timeout_seconds=0.2).start()
        if cancel:
            probe.cancel()
        assert wait(probe)["status"] == "failed"
        assert probe.error == ("stdio_probe_cancelled" if cancel else "stdio_probe_timeout")
        assert probe.result["process_reaped"]
        assert all(child.poll() is not None for child in spawned)
    finally:
        b.remove_connection()


def test_oversized_response_is_bounded_and_never_saved(tmp_path, monkeypatch):
    from application_test_lab import agent_codex_desktop_shared as helper

    config = {"url": "http://127.0.0.1:43210/mcp", "http_headers": {"Authorization": "Bearer unused"}}
    a, b = bundle_pair(tmp_path, config, config)
    monkeypatch.setattr(helper, "MAX_RESPONSE_BYTES", 32)
    fake_command(tmp_path, b, "import sys,time\nsys.stdout.write('x'*1024);sys.stdout.flush()\ntime.sleep(15)\n")
    try:
        a.remove_connection()
        probe = StdioProbe(a, b, expected_b_request_id=REQUEST_B).start()
        assert wait(probe)["status"] == "failed"
        assert probe.error == "stdio_probe_response_limit_or_eof"
        assert probe.result["process_reaped"]
        assert "xxxx" not in json.dumps(probe.result)
    finally:
        b.remove_connection()
