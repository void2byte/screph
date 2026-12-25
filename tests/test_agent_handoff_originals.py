from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
"""Originals are editable sources; copied handoffs retain their frozen bytes."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import ResourceHashMismatchError, ResourceOutOfRootError
from ide_interaction.agent_handoff_v2.project_files import resolve_original_reference
from ide_interaction.agent_handoff_v2.snapshot import validate_published_generation
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator
from tests.test_agent_handoff_v2 import _canonical_payload, _write_project


def _project(root):
    root.mkdir()
    payload = _canonical_payload()
    payload["gui_elements"] = [{"id": "box", "element_type": "generic",
        "bounding_box": {"x1": 1, "y1": 2, "width": 3, "height": 4},
        "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
            "space": "screenshot_raw_px", "units": "px", "origin": "top_left", "closed": True,
            "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}, "geometry_revision": 0,
            "source": {"revision": "frame-1"}}}]
    image = root / "frame.png"
    image.write_bytes(b"fixture-original-png-bytes")
    payload["source_images"] = [{"id": "frame-1", "role": "source", "ref": image.name,
        "path": image.name, "mime": "image/png", "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
        "size_px": {"w": 10, "h": 10}}]
    return _write_project(root, payload), image


@pytest.mark.parametrize("mode", ["originals", "copy"])
def test_project_file_modes_roundtrip_and_helper_edits_actual_original(tmp_path, mode):
    project, image = _project(tmp_path / "project")
    workspace = project.parent
    store = ControlStore(tmp_path / "control.sqlite3")
    def prepare():
        return prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
            adapter_profile_id="screph_code", objective="Update bounding boxes",
            control_store=store, project_file_policy=all_project_file_policy() if mode == "copy" else {"copy_categories": []})
    prepared = prepare()
    assert prepared.bundle.transport["project_file_policy"] == (all_project_file_policy() if mode == "copy" else {"copy_categories": []})
    source = prepared.bundle.resource_paths("source_visual_evidence")[0]
    if mode == "originals":
        assert prepared.bundle.canonical_path == project
        assert source == image
        assert not (prepared.bundle.root / "canonical.json").exists()
        assert not list(prepared.published.root.glob("objects/sha256/**/*.png"))
        WritePolicyEvaluator.from_payload(workspace_root=workspace,
            write_policy=prepared.intent.task.write_policy).assert_write_allowed(
                raw_path=project.name, resolved_path=project)
    else:
        assert prepared.bundle.canonical_path != project and source != image
    helper = workspace / "update_boxes.py"
    helper.write_text("import json,sys\nfrom pathlib import Path\np=Path(sys.argv[1])\n"
        "d=json.loads(p.read_text(encoding='utf-8'))\ne=d['gui_elements'][0]\n"
        "e['bounding_box']['x1']=42\ne['geometry']['bbox']['x']=42\n"
        "e['geometry']['geometry_revision']+=1\np.write_text(json.dumps(d),encoding='utf-8')\n", "utf-8")
    subprocess.run([sys.executable, "-X", "utf8", str(helper), str(project)], check=True)
    assert json.loads(project.read_text("utf-8"))["gui_elements"][0]["bounding_box"]["x1"] == 42
    if mode == "originals":
        with pytest.raises(ResourceHashMismatchError):
            load_and_validate_delivery_bundle(transport_path=prepared.bundle.transport_path,
                                               workspace=workspace)
    else:
        validate_published_generation(prepared.published)
        assert json.loads(prepared.bundle.canonical_path.read_text("utf-8"))["gui_elements"][0]["bounding_box"]["x1"] == 1
    fresh = prepare()
    assert fresh.published.manifest.generation_id != prepared.published.manifest.generation_id
    assert json.loads(fresh.bundle.canonical_path.read_text("utf-8"))["gui_elements"][0]["bounding_box"]["x1"] == 42


def test_original_refs_reject_traversal_or_undeclared_files(tmp_path):
    project, _ = _project(tmp_path / "project")
    prepared = prepare_agent_handoff(workspace=project.parent, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Build", control_store=ControlStore(tmp_path / "control.db"))
    assert prepared.bundle.transport["project_file_policy"] == {"copy_categories": []}
    contract = prepared.published.manifest.project_files
    with pytest.raises(ResourceOutOfRootError):
        resolve_original_reference(contract, "unissued")
    changed = json.loads(json.dumps(contract))
    changed["refs"]["canonical"]["ref"] = "../outside.json"
    with pytest.raises(ResourceOutOfRootError):
        resolve_original_reference(changed, "canonical")


@pytest.mark.parametrize("categories", [[], ["images"], ["project_document"], ["images", "project_document"]])
def test_partial_policy_exact_mutable_files_and_duplicate_source_refs(tmp_path, categories):
    from ide_interaction.agent_handoff_v2.project_files import ProjectFileView
    project, image = _project(tmp_path / "source")
    payload = json.loads(project.read_text("utf-8"))
    payload["source_images"].append({**payload["source_images"][0], "id": "frame-2"})
    project.write_text(json.dumps(payload), "utf-8")
    workspace = tmp_path / "code"
    workspace.mkdir()
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Edit chosen geometry",
        control_store=ControlStore(tmp_path / "control.db"),
        project_file_policy={"copy_categories": categories})
    view = ProjectFileView.from_delivery(prepared.bundle.transport_path, workspace)
    selected_image = view.resolve_project_ref(image.name)
    assert (selected_image != image) == ("images" in categories)
    assert (view.canonical_path != project) == ("project_document" in categories)
    assert len(set(prepared.bundle.resource_paths("source_visual_evidence"))) == 1
    policy = WritePolicyEvaluator.from_payload(workspace_root=workspace,
                                               write_policy=prepared.intent.task.write_policy)
    policy.assert_write_allowed(raw_path=str(view.canonical_path), resolved_path=view.canonical_path)
    edited = view.read_canonical()
    edited["gui_elements"][0]["geometry"]["bbox"]["x"] = 99
    edited["gui_elements"][0]["bounding_box"]["x1"] = 99
    view.canonical_path.write_text(json.dumps(edited), "utf-8")
    assert json.loads(project.read_text("utf-8"))["gui_elements"][0]["bounding_box"]["x1"] == (1 if "project_document" in categories else 99)
    assert view.read_canonical()["gui_elements"][0]["bounding_box"]["x1"] == 99
    with pytest.raises(ResourceHashMismatchError):
        load_and_validate_delivery_bundle(transport_path=prepared.bundle.transport_path, workspace=workspace)
    reopened = ProjectFileView.open_current(prepared.bundle.transport_path, workspace)
    assert reopened.read_canonical()["gui_elements"][0]["bounding_box"]["x1"] == 99
    manifest = prepared.bundle.generation_manifest_path
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(ResourceHashMismatchError):
        ProjectFileView.open_current(prepared.bundle.transport_path, workspace)


@pytest.mark.parametrize("copy_images", [False, True])
def test_image_view_dependency_closure_uses_selected_files(tmp_path, copy_images):
    import numpy as np
    from project_core.storage import ArtifactStore
    from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter, encode_png
    from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
    from ide_interaction.agent_handoff_v2.project_files import ProjectFileView
    project, _image = _project(tmp_path / "source")
    store = ArtifactStore(project.parent / "assets")
    writer = ImageArtifactWriter(store, producer="test")
    pixels = np.random.default_rng(9).integers(0, 255, (64, 64, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255
    source = writer.raster(encode_png(pixels))
    crop = pixels[8:40, 8:40].copy()
    crop[:, :, 3] = np.random.default_rng(10).integers(0, 255, (32, 32), dtype=np.uint8)
    result = writer.derived(encode_png(crop), source=source, window_px=(8, 8, 32, 32), replace_alpha=True)
    payload = json.loads(project.read_text("utf-8"))
    logical = "assets/" + result.artifact_ref
    payload["source_images"] = [{"id": "frame-1", "role": "source", "ref": logical,
        "path": logical, "mime": result.media_type, "sha256": result.content_sha256.removeprefix("sha256:"),
        "size_px": {"w": 32, "h": 32}}]
    project.write_text(json.dumps(payload), "utf-8")
    workspace = tmp_path / "code"
    workspace.mkdir()
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Read image",
        control_store=ControlStore(tmp_path / "control.db"),
        project_file_policy={"copy_categories": ["images"] if copy_images else []})
    view = ProjectFileView.from_delivery(prepared.bundle.transport_path, workspace)
    import cv2
    decoded = ImageArtifactReader().read(view.resolve_project_ref(logical),
        verify=True, project_files=view, project_ref=logical)
    np.testing.assert_array_equal(cv2.cvtColor(decoded, cv2.COLOR_BGRA2RGBA), crop)
    assert len([item for item in prepared.published.manifest.resources if item.project_ref]) == 3


@pytest.mark.parametrize("category,role", [("runtime", "runtime_dependency_source"), ("models", "ml_model_weights"), ("task_context", "task_notes")])
@pytest.mark.parametrize("copy_file", [False, True])
def test_delivery_source_categories_use_real_selected_file(tmp_path, category, role, copy_file):
    from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
    from ide_interaction.agent_handoff_v2.project_files import ProjectFileView
    project, _ = _project(tmp_path / "source")
    source = project.parent / "dependency.txt"
    source.write_text("project-owned-data", "utf-8")
    resource = DeliveryResource.from_file(source_path=source, semantic_role=role,
        media_type="text/plain", entity_kind="project", entity_id="dependency",
        original_name=source.name, project_ref=source.name)
    workspace = tmp_path / "code"
    workspace.mkdir()
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Use dependency",
        control_store=ControlStore(tmp_path / "control.db"), delivery_resources=(resource,),
        project_file_policy={"copy_categories": [category] if copy_file else []})
    view = ProjectFileView.from_delivery(prepared.bundle.transport_path, workspace)
    selected = view.resolve_project_ref(source.name)
    assert (selected != source) == copy_file
    grant = "read_files" if category == "models" and not copy_file else "project_files"
    assert str(selected) in prepared.intent.task.write_policy[grant]
    if grant == "read_files":
        assert str(selected) not in prepared.intent.task.write_policy["project_files"]
        selected.write_bytes(b"x" * selected.stat().st_size)
        with pytest.raises(ResourceHashMismatchError):
            ProjectFileView.open_current(prepared.bundle.transport_path, workspace)
        return
    selected.write_text("changed", "utf-8")
    assert source.read_text("utf-8") == ("project-owned-data" if copy_file else "changed")
    assert ProjectFileView.open_current(prepared.bundle.transport_path, workspace).resolve_project_ref(source.name).read_text("utf-8") == "changed"


def test_product_guide_original_has_no_write_grant(tmp_path):
    project, _ = _project(tmp_path / "source")
    guide = tmp_path / "PRODUCT_GUIDE.md"
    guide.write_text("product contract", "utf-8")
    workspace = tmp_path / "code"
    workspace.mkdir()
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Read guide", guide_paths=(guide,),
        control_store=ControlStore(tmp_path / "control.db"), project_file_policy={"copy_categories": []})
    assert prepared.bundle.authoring_guide_paths == (guide,)
    assert str(guide) not in prepared.intent.task.write_policy["project_files"]


def test_delivery_capacity_counts_shared_destination_once(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ide_interaction.agent_handoff_v2 import storage_budget
    project, image = _project(tmp_path / "source")
    image.write_bytes(b"x" * (300 * 1024))
    payload = json.loads(project.read_text("utf-8"))
    row = payload["source_images"][0]
    row["sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
    payload["source_images"] = [{**row, "id": "frame-" + str(index)} for index in range(1, 5)]
    project.write_text(json.dumps(payload), "utf-8")
    # 1.2 MiB semantic references share one 300 KiB file; 700 KiB is sufficient.
    monkeypatch.setattr(storage_budget.shutil, "disk_usage", lambda _: SimpleNamespace(free=700 * 1024))
    workspace = tmp_path / "code"
    workspace.mkdir()
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Read repeated source",
        control_store=ControlStore(tmp_path / "control.db"), project_file_policy={"copy_categories": ["images"]})
    assert len(prepared.bundle.resource_paths("source_visual_evidence")) == 4
    assert len(set(prepared.bundle.resource_paths("source_visual_evidence"))) == 1
