"""Owned image interchange and exact ROS Code material export, without ROS."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import numpy as np
import pytest

from ros_integration import frames
from ros_integration.export import export_code_workspace
from ros_integration.frames import frame_from_wire, load_frame, save_frame, wire_from_frame
from ros_integration.settings_schema import RosConfig


def image_wire():
    # Two RGB pixels in each row, with two explicit padding bytes per row.
    return {
        "height": 2, "width": 2, "encoding": "rgb8", "is_bigendian": 1, "step": 8,
        "data_base64": base64.b64encode(bytes([1, 2, 3, 4, 5, 6, 99, 99,
                                              7, 8, 9, 10, 11, 12, 88, 88])).decode("ascii"),
        "header": {"sec": -1, "nanosec": 900000000, "frame_id": "camera_optical"},
    }


def frame():
    return frame_from_wire(image_wire(), metadata={"topic": "/camera/image", "clock": {"epoch": "first"}})


def signed_document(body):
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {**body, "sha256": hashlib.sha256(encoded).hexdigest()}


def test_padded_rgb_wire_has_owned_bgr_pixels_exact_header_and_conversion_metadata():
    message = image_wire()
    metadata = {"topic": "/camera/image", "clock": {"epoch": "first"}}
    received = frame_from_wire(message, metadata=metadata)
    expected = np.array([[[3, 2, 1], [6, 5, 4]], [[9, 8, 7], [12, 11, 10]]], dtype=np.uint8)
    np.testing.assert_array_equal(received.image, expected)
    assert received.image.flags.owndata and received.image.flags.c_contiguous
    assert not received.image.flags.writeable
    assert received.header == {"sec": -1, "nanosec": 900000000, "frame_id": "camera_optical"}
    assert received.metadata["source_encoding"] == "rgb8"
    assert received.metadata["pixel_encoding"] == "bgr8"
    message["header"]["sec"] = 0
    metadata["clock"]["epoch"] = "changed"
    assert received.header["sec"] == -1
    assert received.metadata["clock"]["epoch"] == "first"
    packed = wire_from_frame(received)
    assert packed["step"] == 6 and packed["is_bigendian"] == 0
    assert packed["encoding"] == "bgr8"
    np.testing.assert_array_equal(frame_from_wire(packed).image, expected)


def test_frame_document_roundtrip_and_checksum_detects_metadata_or_pixel_change(tmp_path):
    source = frame()
    path = save_frame(source, tmp_path)
    restored = load_frame(path)
    np.testing.assert_array_equal(restored.image, source.image)
    assert restored.header == source.header and restored.metadata == source.metadata
    document = json.loads(path.read_bytes())
    document["metadata"]["topic"] = "/changed"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        load_frame(path)


@pytest.mark.parametrize("bad", [None, [], "wrong", 3, False])
def test_signed_frame_document_rejects_nonobject_metadata(tmp_path, bad):
    # A correct checksum is not schema validation or permission to normalize
    # malformed null/empty values into a successful frame.
    body = {"schema": frames.FRAME_SCHEMA, "image": image_wire(), "metadata": bad}
    path = tmp_path / "malformed.json"
    path.write_text(json.dumps(signed_document(body)), encoding="utf-8")
    with pytest.raises(ValueError):
        load_frame(path)


@pytest.mark.parametrize("key,value", [
    ("step", 5), ("height", 0), ("width", True), ("data_base64", "!bad!"),
    ("encoding", "16UC1"), ("data_base64", ""),
])
def test_frame_wire_rejects_invalid_shape_encoding_or_bytes(key, value):
    message = image_wire()
    message[key] = value
    with pytest.raises(ValueError):
        frame_from_wire(message)


def test_frame_byte_budgets_are_checked_before_writes_or_large_decode(tmp_path, monkeypatch):
    source = frame()
    path = save_frame(source, tmp_path)
    monkeypatch.setattr(frames, "MAX_IMAGE_BYTES", 15)
    with pytest.raises(ValueError, match="limit|max_bytes"):
        frame_from_wire(image_wire())  # 16 source bytes include row padding.
    monkeypatch.setattr(frames, "MAX_IMAGE_BYTES", 16 * 1024 * 1024)
    monkeypatch.setattr(frames, "MAX_FILE_BYTES", 32)
    with pytest.raises(ValueError, match="byte limit"):
        load_frame(path)
    before = {member.name: member.read_bytes() for member in tmp_path.iterdir()}
    with pytest.raises(ValueError, match="byte limit"):
        save_frame(source, tmp_path)
    assert {member.name: member.read_bytes() for member in tmp_path.iterdir()} == before


def test_frame_filename_collision_does_not_overwrite_or_remove_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(frames, "uuid4", lambda: SimpleNamespace(hex="fixed"))
    existing = tmp_path / "ros-frame-fixed.json"
    existing.write_bytes(b"owned by another export")
    with pytest.raises(FileExistsError):
        save_frame(frame(), tmp_path)
    assert existing.read_bytes() == b"owned by another export"
    assert list(tmp_path.iterdir()) == [existing]


def verify_export_inventory(root):
    manifest = json.loads((root / "screph-ros-export.json").read_bytes())
    assert manifest["schema"] == "screph.ros.workspace.v1"
    actual = {member.relative_to(root).as_posix(): member.read_bytes()
              for member in root.rglob("*") if member.is_file()}
    assert set(manifest["files"]) == set(actual) - {"screph-ros-export.json"}
    for relative, expected in manifest["files"].items():
        assert hashlib.sha256(actual[relative]).hexdigest() == expected
    return actual


def test_default_codegen_exports_verified_skill_resources_without_host_paths(tmp_path):
    from runtime.agent_skills.packages import builtin_entries, package_metadata

    private_python = str(tmp_path / "private-interpreter" / "python.exe")
    config = RosConfig(python_executable=private_python)
    target = tmp_path / "ros-code"
    receipt = export_code_workspace(config, target)
    assert receipt == {"path": str(target), "files": receipt["files"],
                       "cv_included": False, "status": "materials_ready"}
    files = verify_export_inventory(target)
    assert receipt["files"] == len(files)
    entries, _errors = builtin_entries()
    skill = next(item for item in entries if item.name == "ros2-codegen")
    for relative, expected in skill.files.items():
        material = files[f".agents/skills/ros2-codegen/{relative}"]
        assert material == (Path(skill.path).parent / relative).read_bytes()
        assert hashlib.sha256(material).hexdigest() == expected
    copied_metadata, _digest = package_metadata(target / ".agents/skills/ros2-codegen/screph-specialization.json")
    assert copied_metadata["files"] == skill.files
    profile = json.loads(files["ros_target.json"])
    assert profile["schema"] == "screph.ros.target.v1"
    assert profile["target_os"] is None and profile["target_python"] is None
    assert profile["observation_type"] == "std_msgs/msg/String"
    assert "python_executable" not in profile and "project_path" not in profile
    assert not any(str(tmp_path).encode() in material or private_python.encode() in material
                   for material in files.values())
    assert not (target / "cv_methods").exists()


def test_codegen_existing_directory_and_user_code_are_preserved(tmp_path):
    target = tmp_path / "existing"
    target.mkdir()
    (target / "main.py").write_bytes(b"# edited by the user\n")
    (target / "ros_target.json").write_bytes(b"user profile")
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    with pytest.raises(ValueError, match="ros_workspace_must_be_new"):
        export_code_workspace(RosConfig(), target)
    assert {p.name: p.read_bytes() for p in target.iterdir()} == before
    assert not list(tmp_path.glob(".screph-ros-*"))


def test_codegen_tampered_shipped_resource_blocks_export_before_publication(tmp_path, monkeypatch):
    from runtime.agent_skills import SkillError, packages

    library = tmp_path / "builtin"
    library.mkdir()
    shutil.copytree(packages.BUILTIN_ROOT / "ros2-codegen", library / "ros2-codegen")
    (library / "catalog.json").write_text(json.dumps({"schema_version": "1.0", "skills": ["ros2-codegen"]}))
    resource = library / "ros2-codegen/assets/ros_image.py.txt"
    resource.write_bytes(resource.read_bytes() + b"\n# changed\n")
    monkeypatch.setattr(packages, "BUILTIN_ROOT", library)
    target = tmp_path / "tampered-code"
    with pytest.raises((SkillError, ValueError)):
        export_code_workspace(RosConfig(), target)
    assert not target.exists()


@pytest.fixture
def cv_delivery(tmp_path, monkeypatch):
    # Reuse the existing boundary fixture, which captures a real supported CPU
    # method and uses the real emitter, immutable producer and verified loader.
    from tests.test_cv_code_document_delivery import _project

    source = tmp_path / "cv-project"
    source.mkdir()
    return _project(source, monkeypatch)


def test_codegen_exact_saved_cpu_cv_delivery_runs_outside_screph(cv_delivery, tmp_path):
    from vision.cv_algorithms.frame_operations import adaptive_threshold

    project, delivery = cv_delivery
    before = project.read_bytes()
    target = tmp_path / "with-cv"
    receipt = export_code_workspace(RosConfig(project_path=str(project), subject_id="method:camera"), target)
    assert receipt["cv_included"] is True
    assert project.read_bytes() == before
    files = verify_export_inventory(target)
    for member in delivery.files:
        assert files[member.target_ref] == member.source.read_bytes()
    index = json.loads(files["SCREPH_CV_EXPORT.json"])
    assert index["canonical_sha256"] == hashlib.sha256(before).hexdigest()
    assert index["generation_id"] == delivery.index["generation_id"]
    assert index["verification_status"] == "not_verified"
    assert index["subjects"] == delivery.index["subjects"]
    assert not any(str(project).encode() in data or str(project.parent).encode() in data for data in files.values())
    script = """
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import numpy as np
from cv_methods import CV_METHODS
pixels = np.arange(48 * 64 * 3, dtype=np.uint8).reshape(48, 64, 3)
output = CV_METHODS['method:camera'](pixels)
ports = []
for row in output['ports'].values():
    if row['kind'] == 'mask':
        value = row['value']
        ports.append({'shape': list(value.shape), 'dtype': str(value.dtype),
                      'sha256': hashlib.sha256(value.tobytes()).hexdigest(),
                      'coordinate_space': row['coordinate_space'], 'roi_offset': row['roi_offset']})
assert not any(name == 'screen_selector' or name == 'vision' or name == 'automation_runtime' for name in sys.modules)
print(json.dumps({'ports': ports, 'source': output['source']}))
"""
    completed = subprocess.run([sys.executable, "-I", "-c", script], cwd=target,
                               capture_output=True, text=True, timeout=30, check=True)
    output = json.loads(completed.stdout)
    pixels = np.arange(48 * 64 * 3, dtype=np.uint8).reshape(48, 64, 3)
    expected = adaptive_threshold(pixels, {"block_size": 9, "c_value": 0})["mask"]
    assert len(output["ports"]) == 1
    assert output["ports"][0]["shape"] == [48, 64]
    assert output["ports"][0]["dtype"] == "uint8"
    assert output["ports"][0]["sha256"] == hashlib.sha256(expected.tobytes()).hexdigest()
    assert output["ports"][0]["roi_offset"] == [0, 0]
    assert output["source"]["shape"] == [48, 64, 3]


def test_codegen_corrupt_saved_cpu_source_is_rejected_without_target(cv_delivery, tmp_path):
    project, delivery = cv_delivery
    first = delivery.files[0].source
    first.write_bytes(first.read_bytes() + b"tampered")
    target = tmp_path / "corrupted-cv"
    with pytest.raises(ValueError):
        export_code_workspace(RosConfig(project_path=str(project)), target)
    assert not target.exists()


@pytest.fixture
def applied_cv_project(tmp_path):
    """Canonical object plus a real persisted applied run and emitted sources."""
    from ros_integration.qualification.fixture import authored_pixels, create_saved_project
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    from screen_selector.cv.methods.core.registry import get_method, get_method_descriptor_by_step_type
    from screen_selector.cv.pipeline.registry import merge_params_with_defaults
    from screen_selector.cv.result_store.execution_recipe import (
        CVExecutionLineage, CVExecutionRecipeBuilder, CVExecutionRecipeInput, CVRecipeInputSource,
    )
    from screen_selector.cv.result_store.store import save_result
    from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot

    project = create_saved_project(tmp_path / "applied-project")
    payload = json.loads(project.read_bytes())
    image = authored_pixels()
    params = merge_params_with_defaults("canny", {"threshold1": 20, "threshold2": 60, "blur": 3})
    builder = CVExecutionRecipeBuilder(descriptor_resolver=get_method_descriptor_by_step_type,
                                      params_normalizer=merge_params_with_defaults)
    recipe = builder.build_single(
        recipe_id="ros-export-applied", cv_mode="general",
        lineage=CVExecutionLineage("source.png", 1, 1),
        input_contract=CVExecutionRecipeInput(
            "input", CVRecipeInputSource.CANONICAL_SOURCE, "image", "source.png", 1, 1,
            pixel_format="uint8x3", color_space="bgr", shape=image.shape,
            dtype="uint8", coordinate_space="source_image_px"),
        method_key="canny", params=params,
    )
    result = get_method("Edges").run(None, image, params)
    snapshot = build_config_snapshot(mode="Edges", applied_config={
        **params, "execution_recipe_graph": recipe.to_dict(),
    })
    saved = save_result(
        "project", {"x": 0, "y": 0, "w": 32, "h": 24, "source_image_id": "canvas"},
        {"type": "edges", "mode_key": "Edges"}, result.mask, result.contours, result.metrics,
        source_image=image, config_snapshot=snapshot.to_dict(),
        session_dir=project.parent / payload["artifact_root"],
    )
    run_id = json.loads(saved.manifest_path.read_bytes())["cv_runs"][0]["run_id"]
    payload["cv_result_manifest_path"] = saved.manifest_path.relative_to(project.parent).as_posix()
    payload["cv_delivery"] = CVDeliveryProfile("code").to_dict()
    payload["gui_elements"][0]["properties"]["cv_run_id"] = run_id
    project.write_text(json.dumps(payload), encoding="utf-8")
    return project, "run:" + run_id


@pytest.mark.parametrize("identity", ["dds-rectangle", "dds-qualification-rectangle"])
def test_codegen_resolves_canonical_object_id_and_uuid_to_saved_run(applied_cv_project, tmp_path, identity):
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery

    project, code_subject = applied_cv_project
    delivery = build_cv_project_delivery(project)
    before = project.read_bytes()
    target = tmp_path / "canonical-code"
    export_code_workspace(RosConfig(project_path=str(project), subject_id=identity), target)
    files = verify_export_inventory(target)
    profile = json.loads(files["ros_target.json"])
    assert profile["subject_id"] == identity
    assert profile["cv_code_subject_id"] == code_subject
    assert json.loads(files["SCREPH_CV_EXPORT.json"])["subjects"] == delivery.index["subjects"]
    assert project.read_bytes() == before
    for member in delivery.files:
        assert files[member.target_ref] == member.source.read_bytes()


@pytest.mark.parametrize("problem", ["missing", "reused-id", "ambiguous"])
def test_codegen_rejects_unresolved_canonical_object_delivery(applied_cv_project, tmp_path, monkeypatch, problem):
    from screen_selector.cv.code_export import capture_subject, project_subjects
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery

    project, _code_subject = applied_cv_project
    captured = project_subjects.capture_project_subjects(json.loads(project.read_bytes()), project_dir=project.parent)
    subject = captured[0]
    binding = subject.source_binding
    if problem == "missing":
        binding["entity_refs"] = []
    elif problem == "reused-id":
        binding["entity_identities"]["gui_elements:dds-rectangle"] = "previous-object-uuid"
    altered = capture_subject(subject.subject_id, subject.config, source_binding=binding, recipe=subject.recipe)
    subjects = (altered,)
    if problem == "ambiguous":
        subjects += (capture_subject("run:second-run", subject.config,
                                     source_binding={**binding, "run_id": "second-run"}, recipe=subject.recipe),)
    monkeypatch.setattr(project_subjects, "capture_project_subjects", lambda *args, **kwargs: subjects)
    build_cv_project_delivery(project)
    target = tmp_path / "unresolved-code"
    error = "ros_cv_code_subject_required" if problem == "ambiguous" else "ros_unknown_cv_subject"
    with pytest.raises(ValueError, match=error):
        export_code_workspace(RosConfig(project_path=str(project), subject_id="dds-rectangle"), target)
    assert not target.exists()


def test_codegen_wrong_subject_or_parameter_only_delivery_is_rejected(cv_delivery, tmp_path):
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    from screen_selector.selector.persistence.cv_code_delivery import (
        build_cv_project_delivery, update_project_cv_delivery_profile,
    )

    project, _delivery = cv_delivery
    target = tmp_path / "wrong-subject"
    with pytest.raises(ValueError, match="ros_unknown_cv_subject"):
        export_code_workspace(RosConfig(project_path=str(project), subject_id="unknown"), target)
    assert not target.exists()
    update_project_cv_delivery_profile(project, CVDeliveryProfile("parameters").to_dict())
    build_cv_project_delivery(project)
    with pytest.raises(ValueError, match="ros_requires_saved_cv_source_delivery"):
        export_code_workspace(RosConfig(project_path=str(project)), target)
    assert not target.exists()


@pytest.mark.parametrize("problem", [None, "unknown", "uuid", "run-identity", "membership"])
def test_explicit_code_run_is_resolved_only_with_exact_object_membership(
        applied_cv_project, tmp_path, monkeypatch, problem):
    from screen_selector.cv.code_export import capture_subject, project_subjects
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    from ros_integration.ui.subjects import list_saved_subjects_with_code

    project, original_id = applied_cv_project
    original = project_subjects.capture_project_subjects(json.loads(project.read_bytes()), project_dir=project.parent)[0]
    binding = {**original.source_binding, "run_id": "second-run"}
    if problem == "uuid":
        binding["entity_identities"] = {"gui_elements:dds-rectangle": "reused-object-id"}
    elif problem == "run-identity":
        binding["run_id"] = "different-run"
    elif problem == "membership":
        binding["entity_refs"] = []
    second = capture_subject("run:second-run", original.config, source_binding=binding, recipe=original.recipe)
    monkeypatch.setattr(project_subjects, "capture_project_subjects", lambda *args, **kwargs: (original, second))
    delivery = build_cv_project_delivery(project)
    config = RosConfig(project_path=str(project), subject_id="dds-rectangle",
                       code_subject_id="run:unknown" if problem == "unknown" else "run:second-run")
    target = tmp_path / "explicit-code"
    if problem:
        with pytest.raises(ValueError, match="ros_unknown_cv_code_subject"):
            export_code_workspace(config, target)
        assert not target.exists()
    else:
        projected = list_saved_subjects_with_code(str(project))
        assert {run["id"] for run in projected[0]["code_subjects"]} == {original_id, "run:second-run"}
        assert all(run["methods"] for run in projected[0]["code_subjects"])
        before = project.read_bytes()
        export_code_workspace(config, target)
        files = verify_export_inventory(target)
        assert json.loads(files["ros_target.json"])["cv_code_subject_id"] == "run:second-run"
        assert json.loads(files["ros_target.json"])["subject_id"] == "dds-rectangle"
        for member in delivery.files:
            assert files[member.target_ref] == member.source.read_bytes()
        assert project.read_bytes() == before


def test_image_codec_and_delivered_codegen_adapter_remain_exact_source_peers():
    root = Path(__file__).resolve().parents[1]
    integration = root / "ros_integration/image_codec.py"
    delivered = root / "runtime/agent_skills/builtin/ros2-codegen/assets/ros_image.py.txt"
    # Python source checkout may use CRLF; the frozen delivered asset keeps its
    # hashed bytes. Universal newlines do not hide any source-code differences.
    assert integration.read_text(encoding="utf-8") == delivered.read_text(encoding="utf-8")


@pytest.mark.build_tooling
def test_bridge_worker_assets_are_declared_for_python_package_and_main_bundle():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert "assets/*.py.txt" in project["tool"]["setuptools"]["package-data"]["ros_integration.bridge"]
    assets = root / "ros_integration/bridge/assets"
    assert (assets / "worker.py.txt").is_file()
    assert (root / "ros_integration/bridge/__init__.py").is_file()
    manifest = json.loads((root / "scripts/nuitka_build_manifest.json").read_bytes())
    dirs = manifest["targets"]["main"]["data_dirs"]
    normalized = {(row["source"].replace("\\", "/"), row["target"].replace("\\", "/"))
                  for row in dirs}
    assert ("ros_integration/bridge/assets", "ros_integration/bridge/assets") in normalized
    assert ("runtime/agent_skills/builtin", "runtime/agent_skills/builtin") in normalized
