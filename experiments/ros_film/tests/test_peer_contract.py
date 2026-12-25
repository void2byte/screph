"""Receipt semantics and owned process cleanup without requiring ROS SDK."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from experiments.ros_film.peer import consumer_decision, load_frames
from experiments.ros_film.peer_client import FilmPeerClient, verify_receipt


@pytest.fixture
def contract():
    header = {"sec": 1, "nanosec": 0, "frame_id": "synthetic_0_1"}
    expected = {"project_id": "project", "project_sha256": "a" * 64, "subject_id": "washers",
                "subject_uuid": "uuid", "binding_sha256": "b" * 64}
    frame = {"index": 0, "width": 12, "height": 10, "frame_sha256": "c" * 64,
             "source_sha256": "d" * 64}
    observation = {**expected, "frame_sha256": frame["frame_sha256"],
                   "frame_size_px": {"w": 12, "h": 10}, "method": "Contours", "status": "ok",
                   "issues": [], "metrics": {"contours_count": 6}, "source_regions": []}
    value = {"schema": "screph.ros.observation.v1", "header": header,
             "project": {"project_id": "project", "sha256": "a" * 64, "subject_id": "washers"},
             "observation": observation}
    return value, {"header": deepcopy(header), "frame": frame, "expected": expected}


@pytest.mark.parametrize(("count", "decision"), [(6, "complete"), (5, "missing"), (7, "excess"),
                                               (6.0, "complete"), (5.0, "missing")])
def test_consumer_uses_actual_contours_metric(contract, count, decision):
    value, kwargs = contract
    value["observation"]["metrics"]["contours_count"] = count
    value["observation"]["source_regions"] = [{"irrelevant": True}] * 20
    receipt = verify_receipt(value, **kwargs)
    assert receipt["count"] == count
    assert receipt["decision"] == decision
    assert receipt["transport"] == "DDS"
    assert type(receipt["count"]) is int
    assert type(receipt["observation"]["metrics"]["contours_count"]) is type(count)
    assert consumer_decision(value) == {"count": count, "required_count": 6, "decision": decision}


@pytest.mark.parametrize("count", [None, True, "6", 6.1, float("nan"), float("inf"), -1, 100001])
def test_external_consumer_does_not_guess_counts(contract, count):
    value, kwargs = contract
    value["observation"]["metrics"]["contours_count"] = count
    assert consumer_decision(value) is None
    with pytest.raises(ValueError, match="receipt_count_invalid"):
        verify_receipt(value, **kwargs)


@pytest.mark.parametrize("change", [
    lambda v: v.update(schema="unrelated"),
    lambda v: v["header"].update(sec=2),
    lambda v: v["project"].update(sha256="changed"),
    lambda v: v["observation"].update(project_sha256="changed"),
    lambda v: v["observation"].update(subject_id="other"),
    lambda v: v["observation"].update(subject_uuid="other"),
    lambda v: v["observation"].update(binding_sha256="other"),
    lambda v: v["observation"].update(frame_sha256="other"),
    lambda v: v["observation"].update(frame_size_px={"w": 1, "h": 1}),
    lambda v: v["observation"].update(method="Canny"),
    lambda v: v["observation"].update(status="failed"),
    lambda v: v["observation"].update(issues=[{"status": "error"}]),
    lambda v: v["observation"].update(issues=[None]),
    lambda v: v["observation"].update(metrics={"regions_count": 6}),
    lambda v: v["observation"].update(metrics={"contours_count": True}),
    lambda v: v["observation"].update(metrics={"contours_count": 6.5}),
    lambda v: v["observation"].update(metrics={"contours_count": -1}),
    lambda v: v.update(observation=[]),
])
def test_invalid_or_stale_receipts_never_drive_decision(contract, change):
    value, kwargs = contract
    change(value)
    with pytest.raises(ValueError):
        verify_receipt(value, **kwargs)


def test_raw_input_hash_rechecked(tmp_path):
    import hashlib
    raw_path = tmp_path / "frame.bgr"
    raw_path.write_bytes(bytes(36))
    row = {"wire_path": str(raw_path), "width": 4, "height": 3, "step": 12,
           "encoding": "bgr8", "frame_sha256": hashlib.sha256(bytes(36)).hexdigest()}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema": "screph.ros-film.inputs.v1", "frames": [row] * 3}))
    assert len(load_frames(manifest)) == 3
    raw_path.write_bytes(bytes([1]) * 36)
    with pytest.raises(ValueError, match="pixels_changed"):
        load_frames(manifest)


def test_switch_invalidates_result_before_ack(tmp_path, contract):
    client = FilmPeerClient(sys.executable, "unused", tmp_path)
    class Running:
        def poll(self):
            return None
    client.process = Running()
    client._state["verified_receipt"] = {"count": 6}
    command = client.select_frame(2)
    assert client.snapshot["header"] is None
    assert client.snapshot["verified_receipt"] is None
    client._events.put({"event": "ack", "id": command - 1, "op": "frame", "generation": 1,
                        "header": contract[0]["header"]})
    assert client.poll()["header"] is None
    assert client._commands.get_nowait()["index"] == 2


@pytest.mark.parametrize("wrong_consumer", [False, True])
def test_poll_persists_only_verified_external_decision(tmp_path, contract, wrong_consumer):
    value, kwargs = contract
    client = FilmPeerClient(sys.executable, "unused", tmp_path)
    class Running:
        pid = 123
        def poll(self):
            return None
    client.process = Running()
    client._frames = [kwargs["frame"]]
    client._expected = kwargs["expected"]
    client._state.update(selected_frame=0, header=kwargs["header"], generation=1)
    consumer = consumer_decision(value)
    if wrong_consumer:
        consumer["count"] = 5
    client._events.put({"event": "result", "value": value, "consumer": consumer, "consumer_pid": 123})
    state = client.poll()
    if wrong_consumer:
        assert state["verified_receipt"] is None
        assert state["last_rejection"] == "receipt_external_consumer_mismatch"
        assert not (tmp_path / "receipt-001.json").exists()
    else:
        assert state["verified_receipt"]["count"] == 6
        assert state["verified_receipt"]["consumer_pid"] == 123
        assert json.loads((tmp_path / "receipt-001.json").read_text())["decision"] == "complete"


@pytest.mark.parametrize("cooperative", [True, False])
def test_close_reaps_only_owned_process_and_threads(tmp_path, cooperative):
    """Exercise real pipes and EOF, plus the forced termination timeout branch."""
    client = FilmPeerClient(sys.executable, "unused", tmp_path)
    source = "import sys; sys.stdin.read()" if cooperative else "import time; time.sleep(120)"
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    client.process = subprocess.Popen([sys.executable, "-u", "-c", source],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", **options)
    for target in (client._read, client._read_stderr, client._write):
        thread = threading.Thread(target=target, daemon=True)
        client._threads.append(thread)
        thread.start()
    client.request_close()
    result = client.close(timeout=4 if cooperative else .4)
    assert result["cleanup_complete"] is True
    assert client.process.poll() is not None
    assert all(not t.is_alive() for t in client._threads)
    assert all(s.closed for s in (client.process.stdin, client.process.stdout, client.process.stderr))
    assert json.loads((tmp_path / "cleanup.json").read_text())["owned_process_stopped"] is True
    assert client.close(timeout=.1)["cleanup_complete"] is True
    if cooperative:
        assert client.process.returncode == 0, list(client._stderr)
