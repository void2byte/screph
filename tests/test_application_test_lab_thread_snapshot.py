"""Diagnose a stalled owned worker without inspecting values or executing code."""

from hashlib import sha256
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from application_test_lab import thread_snapshot as snapshots


def test_waiting_worker_locations_exclude_locals_source_and_absolute_paths(tmp_path):
    started, release = threading.Event(), threading.Event()

    def blocked_worker():
        private_marker = "PRIVATE_THREAD_VALUE_NOT_FOR_DIAGNOSTICS"
        started.set()
        release.wait(10)
        return private_marker

    worker = threading.Thread(target=blocked_worker, name="lab-owned-blocked-worker")
    worker.start()
    try:
        assert started.wait(2)
        receipt = snapshots.write_thread_snapshot(tmp_path)
        raw = Path(receipt["path"]).read_bytes()
        value = json.loads(raw)
        row = next(row for row in value["threads"] if row["thread_id"] == worker.ident)
        assert row['daemon'] is False
        assert any(frame["function"] == "blocked_worker" for frame in row["frames"])
        assert receipt["captured"] and receipt["pid"] == os.getpid()
        assert receipt["sha256"] == sha256(raw).hexdigest()
        assert b"PRIVATE_THREAD_VALUE_NOT_FOR_DIAGNOSTICS" not in raw
        assert b"private_marker" not in raw
        assert all(set(frame) == {"file", "function", "line"} and not Path(frame["file"]).is_absolute()
                   for thread in value["threads"] for frame in thread["frames"])
        assert not value["locals_included"] and not value["source_lines_included"]
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive()


def test_thread_frame_string_and_byte_limits(tmp_path, monkeypatch):
    frame = SimpleNamespace(f_code=SimpleNamespace(co_filename="/ignored/" + "文" * 400,
                                                   co_name="文" * 400), f_lineno=3)
    frame.f_back = frame
    monkeypatch.setattr(snapshots.sys, "_current_frames", lambda: {i: frame for i in range(100)})
    monkeypatch.setattr(snapshots.threading, "enumerate", lambda: [])
    receipt = snapshots.write_thread_snapshot(tmp_path)
    raw = Path(receipt["path"]).read_bytes()
    value = json.loads(raw)
    assert len(raw) <= snapshots.MAX_BYTES
    assert value["thread_count"] == 100 and value["threads_truncated"]
    assert len(value["threads"]) == snapshots.MAX_THREADS
    assert all(row["frames_truncated"] and 1 <= len(row["frames"]) <= snapshots.MAX_FRAMES
               for row in value["threads"])
    assert all(len(location["file"]) <= 160 and len(location["function"]) <= 160
               for row in value["threads"] for location in row["frames"])


def test_snapshot_quota_keeps_existing_evidence(tmp_path):
    directory = tmp_path / "test-diagnostics"
    directory.mkdir()
    for index in range(32):
        (directory / f"thread-snapshot-{index}.json").write_text("existing", encoding="utf-8")
    with pytest.raises(ValueError, match="limit"):
        snapshots.write_thread_snapshot(tmp_path)
    assert len(list(directory.iterdir())) == 32
    assert all(path.read_text(encoding="utf-8") == "existing" for path in directory.iterdir())


def test_controller_requires_connected_owned_process():
    from application_test_lab.controller import TestLabController
    calls = []
    client = SimpleNamespace(is_connected=True, request=lambda command: calls.append(command) or "owned-request")
    host = SimpleNamespace(session=SimpleNamespace(is_process_running=False, client=client))
    with pytest.raises(RuntimeError, match="managed application"):
        TestLabController.thread_snapshot(host)
    host.session.is_process_running = True
    client.is_connected = False
    with pytest.raises(RuntimeError, match="managed application"):
        TestLabController.thread_snapshot(host)
    assert calls == []
    client.is_connected = True
    assert TestLabController.thread_snapshot(host) == "owned-request"
    assert calls == ["thread-snapshot"]


def test_control_forwards_to_live_owner_and_matches_response(qtbot):
    from PySide6.QtCore import QObject, Signal
    from application_test_lab.control_server import TestLabControlServer
    class Client(QObject):
        response_received = Signal(object)
    client = Client()
    replies = []
    fake = SimpleNamespace(_live_requests={}, _live_response_connected=False,
        controller=SimpleNamespace(session=SimpleNamespace(client=client), thread_snapshot=lambda: "live-request"),
        _respond=lambda request, result: replies.append((request, result)))
    fake._live_response = lambda response: TestLabControlServer._live_response(fake, response)
    TestLabControlServer._dispatch(fake, {"request_id": "caller", "command": "thread-snapshot"})
    assert replies == []
    client.response_received.emit({"request_id": "unrelated", "result": {"captured": True}})
    assert replies == []
    result = {"captured": True, "path": "owned-snapshot"}
    client.response_received.emit({"request_id": "live-request", "result": result})
    client.response_received.emit({"request_id": "live-request", "result": result})
    assert replies == [("caller", result)] and not fake._live_requests


def test_live_endpoint_only_writes_owned_workspace_and_returns_failure(tmp_path, monkeypatch):
    from application_test_lab.session_server import ApplicationTestSessionServer
    replies = []
    fake = SimpleNamespace(context=SimpleNamespace(workspace_root=tmp_path),
                           _respond=lambda request, result: replies.append((request, result)))
    ApplicationTestSessionServer._dispatch(fake, {"request_id": "capture", "command": "thread-snapshot",
                                                 "path": "untrusted-destination", "code": "must not execute"})
    assert Path(replies[-1][1]["path"]).parent == tmp_path / "test-diagnostics"
    def reject(_workspace):
        raise ValueError("snapshot limit")
    monkeypatch.setattr("application_test_lab.session_server.write_thread_snapshot", reject)
    ApplicationTestSessionServer._dispatch(fake, {"request_id": "reject", "command": "thread-snapshot"})
    assert replies[-1] == ("reject", {"captured": False, "error": "snapshot limit"})


def test_post_event_loop_lifecycle_records_remaining_threads_and_barrier(tmp_path, capsys):
    from application_test_lab.lifecycle_diagnostics import record_test_lifecycle
    application = SimpleNamespace(app=SimpleNamespace(_application_shutdown_barrier=SimpleNamespace(
        snapshot=lambda: {'quitting': True, 'resource_count': 0})))
    record_test_lifecycle(tmp_path, 'app_run_returned', application=application, snapshot=True, exit_code=0)
    row = json.loads(capsys.readouterr().out.removeprefix('[demo-check] '))
    assert row['phase'] == 'app_run_returned' and row['exit_code'] == 0
    assert row['shutdown_barrier']['resource_count'] == 0
    assert Path(row['thread_snapshot']['path']).is_relative_to(tmp_path / 'test-diagnostics')
    assert json.loads(Path(row['thread_snapshot']['path']).read_text('utf-8'))['pid'] == os.getpid()
