import ast
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from mode_plugins.api import ImageSnapshot
from mode_plugins.welding.model import Parameters, Review, Source
from mode_plugins.welding.platform_export import bundle_files, export_bundle, validate_bundle


def reviewed():
    source = Source.capture(ImageSnapshot(np.zeros((80, 100), dtype=np.uint8), "fixture:plate", 3, (10., 20., 100., 80.)))
    review = Review(source, (0, 0, 100, 80), Parameters(), (), "empty").add_manual()
    return review.decide(review.candidates[0].id, "accepted", source)


@pytest.mark.parametrize("platform", ["ros2", "abb_robotstudio", "fanuc_roboguide", "custom"])
def test_bundle_binds_exact_evidence_target_and_inventory(platform):
    selection = {"platform_id": platform}
    if platform == "custom":
        selection.update(custom_name="My welding cell", custom_instructions="Version X; adapter receives JSON")
    review = reviewed()
    files = bundle_files(review, selection)
    observations, target, manifest = (json.loads(files[name]) for name in ("observations.json", "target.json", "manifest.json"))
    assert observations["coordinate_space"] == "source_image_px"
    assert observations["kind"] == "reviewed_image_snapshot"
    assert observations["accepted"][0]["start"] == list(review.candidates[0].start)
    assert target["platform_id"] == platform
    assert observations["target"] == manifest["target"] == target
    assert manifest["source_digest"] == review.source.digest
    for name, digest in manifest["files"].items():
        assert hashlib.sha256(files[name]).hexdigest() == digest["sha256"]
        assert len(files[name]) == digest["size"]
    assert any(name.endswith("node.py") for name in files) == (platform == "ros2")
    assert not any(name.endswith((".mod", ".ls", ".tp")) for name in files)


def test_ros_program_loads_integrity_bound_snapshot_without_ros_installed():
    files = bundle_files(reviewed(), {"platform_id": "ros2"})
    source = files["ros2_ws/src/screph_welding_review/screph_welding_review/node.py"]
    tree = ast.parse(source)
    # Exercise the generated input boundary without importing a ROS SDK.
    nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.Assign)) and
             (getattr(node, "name", None) == "load_observations" or isinstance(node, ast.Assign))]
    class BytesPath:
        data = files["observations.json"]
        def __init__(self, _path): pass
        def read_bytes(self): return self.data
    scope = {"json": json, "hashlib": hashlib, "Path": BytesPath}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "generated_node.py", "exec"), scope)
    assert json.loads(scope["load_observations"]("unused"))["accepted"]
    BytesPath.data += b" "
    with pytest.raises(ValueError, match="Snapshot changed"):
        scope["load_observations"]("unused")


def test_export_requires_acceptance_and_does_not_replace_user_directory(tmp_path):
    review = reviewed()
    with pytest.raises(ValueError, match="requires_accepted"):
        bundle_files(replace(review, candidates=()), {"platform_id": "ros2"})
    path = tmp_path / "bundle"
    assert export_bundle(path, review, {"platform_id": "ros2"}) == str(path)
    user_file = path / "my_adapter.py"
    user_file.write_text("authored", encoding="utf-8")
    with pytest.raises(FileExistsError):
        export_bundle(path, review, {"platform_id": "ros2"})
    assert user_file.read_text(encoding="utf-8") == "authored"


def test_cancel_before_commit_removes_only_owned_temporary_directory(tmp_path):
    calls = 0
    def checkpoint():
        nonlocal calls
        calls += 1
        if calls == 4:
            raise RuntimeError("cancelled")
    sentinel = tmp_path / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with pytest.raises(RuntimeError, match="cancelled"):
        export_bundle(tmp_path / "bundle", reviewed(), {"platform_id": "ros2"}, checkpoint)
    assert list(tmp_path.iterdir()) == [sentinel]


def test_delivery_rechecks_evidence_but_allows_authored_code(tmp_path):
    review, selection = reviewed(), {"platform_id": "ros2"}
    path = tmp_path / "bundle"
    export_bundle(path, review, selection)
    node = path / "ros2_ws/src/screph_welding_review/screph_welding_review/node.py"
    node.write_text(node.read_text(encoding="utf-8") + "\n# Authored adapter\n", encoding="utf-8")
    validate_bundle(path, review, selection)
    target = path / "target.json"
    data = json.loads(target.read_bytes())
    data["platform_id"] = "fanuc_roboguide"
    target.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="evidence_changed:target.json"):
        validate_bundle(path, review, selection)


@pytest.mark.parametrize("create_conflicting_directory", [False, True])
def test_windows_sharing_retry_never_overwrites_destination(tmp_path, monkeypatch, create_conflicting_directory):
    original = Path.rename
    calls = []
    destination = tmp_path / "bundle"
    def rename(path, target):
        calls.append(path)
        if len(calls) == 1:
            if create_conflicting_directory:
                destination.mkdir()
                (destination / "keep").write_text("user", encoding="utf-8")
            error = PermissionError("scanner sharing lock")
            error.winerror = 32
            raise error
        return original(path, target)
    monkeypatch.setattr(Path, "rename", rename)
    if create_conflicting_directory:
        with pytest.raises(FileExistsError):
            export_bundle(destination, reviewed(), {"platform_id": "ros2"})
        assert (destination / "keep").read_text(encoding="utf-8") == "user"
        assert len(calls) == 1
    else:
        export_bundle(destination, reviewed(), {"platform_id": "ros2"})
        assert (destination / "manifest.json").is_file()
        assert len(calls) == 2


def test_workspace_prepares_current_bundle_and_rejects_changed_evidence(qtbot, qt_application, tmp_path):
    from tests.welding.test_workspace import Host
    from mode_plugins.welding.widgets import WeldingWorkspace
    host = Host()
    qtbot.addWidget(host.parent)
    workspace = WeldingWorkspace(host)
    workspace.use_current()
    workspace.add_manual()
    workspace.decide("accepted")
    path = tmp_path / "bundle"
    workspace.export_path(path)
    qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=10000)
    assert workspace._status == "exported", workspace.status.text()
    assert workspace._current_package() == str(path)
    workspace.reverse_direction()
    with pytest.raises(ValueError, match="новый пакет"):
        workspace._current_package()
    with pytest.raises(ValueError, match="примите"):
        workspace.export_path(tmp_path / "second")
    workspace.shutdown()
