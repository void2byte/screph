from copy import deepcopy
import hashlib
import json
import sys
import threading
from types import SimpleNamespace

import pytest

from experiments.ros_film.external_code.contracts import SCHEMA, export_identity, measure_ports, verify_authored_input
from experiments.ros_film.external_code.client import verify_receipt, _Child


INPUT = dict(schema="screph.ros.node-input.v1", mode="ros_topic", topic="/screph/ros_film/input",
             message_type="sensor_msgs/msg/Image", qos="reliable")
INPUT_SHA = hashlib.sha256(json.dumps(INPUT, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def make_export(tmp_path):
    root = tmp_path / "export"
    package = root / "src/inspection/inspection"
    package.mkdir(parents=True)
    manifest = {"default_subject_id": "run:one", "project_id": "p", "canonical_sha256": "c",
        "node_input": INPUT, "node_input_sha256": INPUT_SHA, "ros": {"domain_id": 178},
        "cv_files": {}, "subjects": {"run:one": {"entrypoint": "cv_methods.pkg.pipeline:run",
            "input": {"color_order": "BGR", "dtype": "uint8", "shape": [2, 2, 3], "roi": [0, 0, 2, 2]}}}}
    raw = json.dumps(manifest).encode()
    (package / "package_manifest.json").write_bytes(raw)
    receipt = {"schema": "screph.ros.package-materials.v1", "package_name": "inspection",
        "selected_subject_ids": ["run:one"], "files": {
            "src/inspection/inspection/package_manifest.json": hashlib.sha256(raw).hexdigest()}}
    raw = json.dumps(receipt).encode()
    (root / "ROS_PACKAGE.json").write_bytes(raw)
    return root, hashlib.sha256(raw).hexdigest()


def test_export_pin_and_each_generated_file_are_verified(tmp_path):
    root, digest = make_export(tmp_path)
    assert export_identity(root, digest)["cv_code_subject_id"] == "run:one"
    (root / "src/inspection/inspection/package_manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="file identity"):
        export_identity(root, digest)
    with pytest.raises(ValueError, match="manifest identity"):
        export_identity(root, "0" * 64)


def test_export_path_escape_is_rejected_even_if_manifest_is_pinned(tmp_path):
    root, _ = make_export(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("pass")
    manifest = json.loads((root / "ROS_PACKAGE.json").read_text())
    manifest["files"]["../outside.py"] = hashlib.sha256(outside.read_bytes()).hexdigest()
    raw = json.dumps(manifest).encode()
    (root / "ROS_PACKAGE.json").write_bytes(raw)
    with pytest.raises(ValueError, match="path or size"):
        export_identity(root, hashlib.sha256(raw).hexdigest())


def receipt_fixture():
    identity = dict(export_manifest_sha256="export", package_manifest_sha256="package", cv_code_subject_id="run:one",
        node_input=deepcopy(INPUT), node_input_sha256=INPUT_SHA, domain_id=178,
        entrypoint="cv_methods.pkg.pipeline:run", source_shape=[200, 200, 3], roi=[10, 20, 100, 100],
        canonical_sha256="project-revision", project_id="project")
    expected = {"header": {"sec": 2, "nanosec": 0, "frame_id": "source"}, "frame_sha256": "pixels", "frame_index": 1}
    value = {key: identity[key] for key in ("package_manifest_sha256", "source_shape", "roi", "canonical_sha256", "project_id")}
    value.update(header=deepcopy(expected["header"]), source_sha256="pixels", schema=SCHEMA,
        input_mode="ros_topic", input_sha256=INPUT_SHA, input_topic=INPUT["topic"],
        executor_pid=100, status="ok", subject_id="run:one", ports={"result:contours": {
            "kind": "contours", "state": "present", "coordinate_space": "base_roi", "roi_offset": [10, 20],
            "value": [{"dtype": "int32", "shape": [4, 1, 2], "points": [[[0, 0]], [[40, 0]], [[40, 20]], [[0, 20]]]}]}})
    return {"value": value, "consumer_pid": 200, "transport": "DDS", "geometries": measure_ports(value)}, identity, expected


def test_geometry_is_derived_from_dds_points_with_roi_offset_once():
    event, identity, expected = receipt_fixture()
    result = verify_receipt(event, identity, expected, 100, 200)
    assert result["geometries"][0]["center_px"] == [30, 30]
    assert result["geometries"][0]["area_px2"] == 800
    assert result["frame_index"] == 1 and result["executor_pid"] != result["consumer_pid"]
    assert "required_count" not in result and "decision" not in result


def test_actual_status_requires_authored_input_and_domain():
    event, identity, _ = receipt_fixture()
    status = {**event["value"], "domain_id": 178}
    assert verify_authored_input(status, identity)["input_sha256"] == INPUT_SHA
    status["domain_id"] = 179
    with pytest.raises(ValueError, match="authored export"):
        verify_authored_input(status, identity)


@pytest.mark.parametrize("field,value", [("source_sha256", "other"), ("header", {}),
    ("package_manifest_sha256", "changed"), ("subject_id", "run:other"),
    ("executor_pid", 200), ("status", "failed"), ("source_shape", [2, 2, 3]),
    ("input_mode", "camera"), ("input_sha256", "override"), ("input_topic", "/different")])
def test_rejects_stale_tampered_or_different_process_dds_result(field, value):
    event, identity, expected = receipt_fixture()
    event["value"][field] = value
    with pytest.raises(ValueError):
        verify_receipt(event, identity, expected, 100, 200)


def test_consumer_cannot_invent_geometry():
    event, identity, expected = receipt_fixture()
    event["geometries"][0]["center_px"][0] += 100
    with pytest.raises(ValueError, match="consumer geometry"):
        verify_receipt(event, identity, expected, 100, 200)


@pytest.mark.parametrize("change", ["nan", "shape", "dtype"])
def test_malformed_contour_arrays_rejected(change):
    event, _, _ = receipt_fixture()
    row = event["value"]["ports"]["result:contours"]["value"][0]
    if change == "nan":
        row["dtype"] = "float64"
        row["points"][0][0][0] = float("nan")
    elif change == "shape":
        row["shape"] = [2, 1, 2]
    else:
        row["dtype"] = "object"
    with pytest.raises(ValueError):
        measure_ports(event["value"])


@pytest.mark.parametrize("closing", [False, True])
def test_clean_exit_only_expected_after_explicit_close(closing, tmp_path):
    child = _Child("python", [], tmp_path, 178)
    child.state["ready"] = True
    child.closing = closing
    child.process = SimpleNamespace(poll=lambda: 0, returncode=0)
    child.poll()
    assert child.state["ready"] is False
    assert bool(child.state["error"]) is not closing


def test_repeated_close_commands_are_bounded_and_expected(tmp_path):
    child = _Child("python", [], tmp_path, 178)
    child.process = SimpleNamespace(poll=lambda: None)
    first, second = child.command("close"), child.command("close")
    assert first != second and child.closing
    assert child.commands.qsize() == 2


def test_delayed_spawn_cannot_escape_close_timeout(tmp_path, monkeypatch):
    from experiments.ros_film.external_code import client
    spawned = threading.Event()
    release_spawn = threading.Event()
    instances = []
    class Child:
        def __init__(self, _python, arguments, _directory, _domain):
            self.role = arguments[1]
            self.process = None
            self.state = {"ready": False, "cleanup_complete": False, "error": ""}
            instances.append(self)
        def start(self):
            assert self.role == "consumer", "Executor must never spawn after close request"
            spawned.set()
            assert release_spawn.wait(3)
            self.process = object()
            self.state["ready"] = True
        def close(self, _timeout):
            self.process = None
            self.state.update(ready=False, cleanup_complete=True)
    monkeypatch.setattr(client, "_Child", Child)
    monkeypatch.setattr(client, "export_identity", lambda *_args: {"node_input": INPUT, "domain_id": 178})
    from experiments.ros_film.external_code import build
    monkeypatch.setattr(build, "build_package", lambda *_args: {})
    session = client.ExternalCodeSession(sys.executable, tmp_path, "pin", tmp_path / "run")
    failures = []
    def start():
        try:
            session.start()
        except RuntimeError as exc:
            failures.append(str(exc))
    thread = threading.Thread(target=start)
    thread.start()
    try:
        assert spawned.wait(2)
        session.request_close()  # Must not wait for a blocked process constructor.
        with pytest.raises(TimeoutError, match="cleanup is pending"):
            session.close(timeout=.01)
        assert not session.snapshot["cleanup_complete"]
    finally:
        release_spawn.set()
        thread.join(timeout=3)
    assert not thread.is_alive()
    assert failures == ["External startup cancelled"]
    assert session.snapshot["cleanup_complete"]
    assert all(child.process is None for child in instances)
    with pytest.raises(RuntimeError, match="closing"):
        session.start()


def test_consumer_geometry_allows_cyclic_box_order_and_subpixel_roundoff():
    event, identity, expected = receipt_fixture()
    corners = event["geometries"][0]["rotated_rectangle_px"]
    event["geometries"][0]["rotated_rectangle_px"] = corners[1:] + corners[:1]
    event["geometries"][0]["rotated_rectangle_px"][0][0] += .0001
    receipt = verify_receipt(event, identity, expected, 100, 200)
    assert receipt["geometries"] == event["geometries"]
