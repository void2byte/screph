"""Saved Selector CV data, through the real final-project/Handoff boundary."""
from __future__ import annotations

import json

import numpy as np
import pytest

from project_core.serialization import canonical_json_bytes

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.project_files import resolve_delivery_ref
from screen_selector.cv.methods.core.types import CVFrame, CVResult
from screen_selector.cv.programmable.contracts import OperationContract, OperationPort
from screen_selector.cv.programmable.payloads import validate_outputs
from screen_selector.cv.programmable.values import CVValuePayload
from screen_selector.cv.results.cv_saver import save_preview_to_results
from screen_selector.cv.utils.geometry_preview import build_geometry_preview
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.result_project_adapter import (
    declared_result_source_files, paths_for_result_project, prepare_source_project,
    rebuild_result_project,
)
from test_selector_cv_metadata_persistence import (
    _DummyCanvasController, _DummySaverPanel, _attach_custom_saver_context,
    _canonical_source_element, _custom_method_contract,
)


def _save_final_project(tmp_path, value, *, only_values=False, name="typed"):
    paths = paths_for_result_project(tmp_path / "code-workspace", name)
    prepare_source_project(paths, language_code="ru_RU")
    image = np.full((80, 100, 3), 30, np.uint8)
    declarations = [
        {"geometry_format": "rect_xywh", "data": [10, 15, 30, 20]},
        {"geometry_format": "rotated_rect", "data": [[50, 40], [25, 15], -35]},
        {"geometry_format": "polygon", "data": [[[10, 10]], [[20, 30]], [[30, 10]]]},
        {"geometry_format": "points", "data": [[[25, 40]], [[60, 30]]]},
        {"geometry_format": "line_segments", "data": [[[10, 10, 80, 50]]]},
        {"geometry_format": "hough_lines", "data": [[[30., 0.]]]},
        {"geometry_format": "circles", "data": [[[50, 50, 10]]]},
        {"geometry_format": "ellipses", "data": [[[50, 40], [30, 12], 65]]},
        {"geometry_format": "keypoints", "data": [{"pt": [50, 50], "size": 12, "angle": 40}]},
    ]
    contract = OperationContract((OperationPort("image", "image"),), (OperationPort("elements", "elements"),))
    elements = validate_outputs(contract, {"elements": declarations}, {"image": image})["elements"]
    contours = [np.array([[[4, 5]], [[25, 5]], [[25, 30]], [[4, 30]]], dtype=np.int32)]
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[5:30, 4:25] = 255
    frame = CVFrame.from_roi_image(image).apply_result(CVResult(
        image=image, mask=mask, contours=contours, elements=elements,
        detections=[{"bbox": [40, 10, 60, 30], "label": "target"}],
        text="typed result", values=CVValuePayload(value), replace_derived_payloads=True,
    ))
    preview = build_geometry_preview(image=image, mask=mask, contours=contours, elements=elements, detections=frame.detections)
    panel = _DummySaverPanel("PythonCode", {"contract": _custom_method_contract("image", "mask", "contours", "elements", "detections", "text", "values")})
    panel.last_mask = mask
    panel.last_contours = contours
    panel.last_elements = elements
    panel.last_values = frame.values
    if only_values:
        frame = CVFrame.from_roi_image(image).apply_result(CVResult(values=CVValuePayload(value), replace_derived_payloads=True))
        frame.image = None
        panel = _DummySaverPanel("PythonCode", {"contract": _custom_method_contract("values")})
        panel.last_mask = None
        panel.last_values = frame.values
        preview = None
    element = _canonical_source_element(x1=0, y1=0, x2=100, y2=80, id="1", name="Typed outputs", image_series=[], properties={})
    _attach_custom_saver_context(panel, paths.source_root, element, image)
    entry = save_preview_to_results(panel, preview, overwrite=False, result_frame=frame)
    assert entry is not None
    # save_preview_to_results publishes the entry to the actual selected element.
    if not element.image_series:
        element.image_series = [entry]
    manager = DataManager(_DummyCanvasController({"1": element}))
    assert manager.save_annotations(str(paths.source_project_path), project_name="Typed outputs")
    receipt = rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    assert not receipt.conflicts
    canonical = json.loads(paths.source_project_path.read_bytes())
    reopened_manager = DataManager(_DummyCanvasController())
    load_result = reopened_manager.load_annotations(str(paths.source_project_path))
    loaded = load_result.elements_loaded
    _ = load_result.edges_loaded
    assert loaded
    reopened_payloads = next(iter(reopened_manager.graph_manager.elements.values())).image_series[0].cv_metadata["result_payloads"]
    if not only_values:
        assert reopened_payloads["elements"] == elements
        assert reopened_payloads["contours"] == [contours[0].reshape(-1, 2).tolist()]
    restored = CVValuePayload.from_data(reopened_payloads["values"])
    assert restored.to_data() == frame.values.to_data()
    assert "cv_metadata" not in canonical["gui_elements"][0]["image_series"][0]
    manifest_path = paths.source_root / canonical["cv_result_manifest_path"]
    manifest = json.loads(manifest_path.read_bytes())
    run_id = canonical["gui_elements"][0]["image_series"][0]["cv_run_id"]
    run = next(run for run in manifest["cv_runs"] if run["run_id"] == run_id)
    return paths, canonical, manifest, run, elements, contours


def _delivered(bundle, descriptor):
    """The file behind a reference of the delivery: project files are named in place, not copied."""
    return resolve_delivery_ref(bundle.root, descriptor["path_ref"], bundle.transport["project_files"])


def _prepare(paths):
    return prepare_agent_handoff(
        workspace=paths.result_root, canonical_project_path=paths.source_project_path,
        adapter_profile_id="codex_vscode_manual_bridge", objective="Use the saved typed CV outputs",
        control_store=ControlStore(paths.result_root / "handoff.sqlite3"),
    )


@pytest.mark.parametrize(("name", "value"), [("typed", None), ("typed", False), ("Заказы смены (копия)", 0), ("typed", {
    "null": None, "false": False, "zero": 0,
    "descriptors": np.arange(12, dtype=np.float32).reshape(3, 4),
    "scalar": np.array(7, dtype=np.int16),
})])
def test_saved_mixed_cv_outputs_are_exact_required_resources_in_code_workspace(tmp_path, qt_application, name, value):
    paths, canonical, manifest, run, elements, contours = _save_final_project(tmp_path, value, name=name)
    preparation = _prepare(paths)
    bundle = preparation.bundle
    transport, _, _ = load_and_validate_delivery_bundle(transport_path=bundle.transport_path, workspace=paths.result_root)
    frozen_descriptors = json.loads((bundle.root / "generation_manifest.json").read_bytes())["resources"]
    materialized_by_id = {item["resource_id"]: item for item in transport["resources"]}
    resources = {item["source_ref"]["entity_id"]: materialized_by_id[item["resource_id"]] for item in frozen_descriptors
                 if item["semantic_role"] in {"cv_result_manifest", "cv_result_artifact"}}
    assert canonical["cv_result_manifest_path"] in resources
    for asset in run["outputs"]["assets"]:
        original_ref = f"{canonical['artifact_root']}/{asset['artifact_ref']}"
        assert original_ref in resources
        descriptor = resources[original_ref]
        assert descriptor["necessity"] == "required"
        materialized = _delivered(bundle, descriptor)
        assert materialized.read_bytes() == (paths.source_root / original_ref).read_bytes()
        assert descriptor["sha256_bytes"] == "sha256:" + asset["sha256"]
        assert descriptor["size_bytes"] == materialized.stat().st_size
    for key in ("config_snapshot_ref", "metrics_ref"):
        assert f"{canonical['artifact_root']}/{run[key]}" in resources
    returned = next(block for block in run["metadata"]["structured_results"] if block["kind"] == "returned_data")
    if returned["storage"] == "artifact":
        ref = f"{canonical['artifact_root']}/{returned['artifact_ref']}"
        payload = json.loads(_delivered(bundle, resources[ref]).read_bytes())["payload"]
    else:
        frozen_manifest = json.loads(_delivered(bundle, resources[canonical["cv_result_manifest_path"]]).read_bytes())
        frozen_run = next(item for item in frozen_manifest["cv_runs"] if item["run_id"] == run["run_id"])
        payload = next(block["value"] for block in frozen_run["metadata"]["structured_results"] if block["kind"] == "returned_data")
    assert payload["elements"] == elements
    assert payload["text"] == "typed result"
    assert payload["detections"] == [{"bbox": [40, 10, 60, 30], "label": "target"}]
    restored = CVValuePayload.from_data(payload["values"])
    if isinstance(value, dict):
        assert restored.value["null"] is None and restored.value["false"] is False and restored.value["zero"] == 0
        for key in ("descriptors", "scalar"):
            np.testing.assert_array_equal(restored.value[key], value[key])
            assert restored.value[key].dtype == value[key].dtype
    else:
        assert restored.value is value or restored.value == value
    geometry_asset = next(asset for asset in run["outputs"]["assets"] if asset["kind"] == "contours_json" and asset["role"] == "geometry")
    geometry_ref = f"{canonical['artifact_root']}/{geometry_asset['artifact_ref']}"
    geometry = json.loads(_delivered(bundle, resources[geometry_ref]).read_bytes())
    assert geometry["contours"][0] == contours[0].reshape(-1, 2).tolist()
    assert geometry["coordinate_contract"] == geometry_asset["coordinate_contract"]


@pytest.mark.parametrize("value", [None, False, 0, np.arange(6, dtype=np.uint16).reshape(2, 3)])
def test_values_without_output_raster_remain_present_in_code_delivery(tmp_path, qt_application, value):
    paths, canonical, _, run, _, _ = _save_final_project(tmp_path, value, only_values=True)
    assert run["metadata"]["declared_output_kinds"] == ["values"]
    assert not any(asset.get("mime", "").startswith("image/") for asset in run["outputs"]["assets"])
    preparation = _prepare(paths)
    transport, _, _ = load_and_validate_delivery_bundle(transport_path=preparation.bundle.transport_path, workspace=paths.result_root)
    descriptors = preparation.published.manifest.resources
    by_ref = {item.source_ref["entity_id"]: item for item in descriptors if item.semantic_role == "cv_result_artifact"}
    block = next(item for item in run["metadata"]["structured_results"] if item["kind"] == "returned_data")
    if block["storage"] == "inline":
        payload = block["value"]
    else:
        descriptor = by_ref[f"{canonical['artifact_root']}/{block['artifact_ref']}"]
        materialized = next(item for item in transport["resources"] if item["resource_id"] == descriptor.resource_id)
        payload = json.loads(_delivered(preparation.bundle, materialized).read_bytes())["payload"]
    assert "values" in payload["canonical_payload_keys"]
    assert not {"image", "mask", "elements", "contours"}.intersection(payload["canonical_payload_keys"])
    restored = CVValuePayload.from_data(payload["values"])
    assert restored.to_data() == CVValuePayload(value).to_data()


def test_image_view_closure_delivers_exact_source_alpha_and_pixels(tmp_path, qt_application):
    from pathlib import Path
    from project_core.storage import ArtifactStore
    from screen_selector.cv.image_artifacts.reader import image_reader
    from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter, encode_png
    from screen_selector.cv.result_store.contracts import ArtifactEnvelope

    paths, canonical, manifest, run, _, _ = _save_final_project(tmp_path, None)
    store = ArtifactStore(paths.source_root / canonical["artifact_root"])
    writer = ImageArtifactWriter(store, producer="test-handoff")
    source = np.random.default_rng(12).integers(0, 256, (120, 130, 4), dtype=np.uint8)
    source[:, :, 3] = 255
    original = writer.raster(encode_png(source))
    pixels = source[20:100, 10:110].copy()
    pixels[:10, :, 3] = 0
    derived = writer.derived(encode_png(pixels), source=original, window_px=(10, 20, 100, 80), replace_alpha=True)
    assert derived.artifact_ref.endswith(".image.json")
    asset = ArtifactEnvelope.from_record(derived, kind="cutout", role="typed_output").to_dict()
    run["outputs"]["assets"].append(asset)
    (paths.source_root / canonical["cv_result_manifest_path"]).write_bytes(canonical_json_bytes(manifest))
    preparation = _prepare(paths)
    bundle = preparation.bundle
    load_and_validate_delivery_bundle(transport_path=bundle.transport_path, workspace=paths.result_root)
    resource_by_id = {item["resource_id"]: item for item in bundle.transport["resources"]}
    copied = {}
    # Reconstruct solely by the existing source-ref → delivery path mapping.
    relocated = tmp_path / "relocated"
    for item in preparation.published.manifest.resources:
        if item.semantic_role != "cv_result_artifact":
            continue
        ref = item.source_ref["entity_id"]
        target = relocated / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_delivered(bundle, resource_by_id[item.resource_id]).read_bytes())
        copied[ref] = target
    view_ref = f"{canonical['artifact_root']}/{derived.artifact_ref}"
    view = json.loads(copied[view_ref].read_bytes())
    for dependency in (view["source"], view["alpha"]):
        dependency_ref = (Path(view_ref).parent / dependency["file"]).as_posix()
        assert dependency_ref in copied
    np.testing.assert_array_equal(image_reader.rgba(copied[view_ref], verify=True), pixels)


@pytest.mark.parametrize("damage", ["missing", "hash", "size", "escape", "absolute", "aliases",
                                    "second_digest", "empty_digest", "source_alias", "structured_alias"])
def test_required_cv_artifact_failure_blocks_handoff_publication(tmp_path, qt_application, damage):
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError, ResourceHashMismatchError, ResourceMissingError, ResourceOutOfRootError
    paths, canonical, manifest, run, _, _ = _save_final_project(tmp_path, None)
    asset = next(asset for asset in run["outputs"]["assets"] if asset["kind"] == "contours_json" and asset["role"] == "geometry")
    target = paths.source_root / canonical["artifact_root"] / asset["artifact_ref"]
    if damage == "missing":
        target.unlink()
    elif damage == "hash":
        target.write_bytes(target.read_bytes() + b" ")
    elif damage == "size":
        asset["size_bytes"] = target.stat().st_size + 1
        (paths.source_root / canonical["cv_result_manifest_path"]).write_bytes(canonical_json_bytes(manifest))
    else:
        if damage == "second_digest":
            asset["content_hash"] = "sha256:" + "0" * 64
        elif damage == "empty_digest":
            asset["content_hash"] = ""
        elif damage == "source_alias":
            run["metadata"]["canonical_source_asset"]["ref"] = "different.png"
        elif damage == "structured_alias":
            block = next(block for block in run["metadata"]["structured_results"] if block.get("storage") == "artifact")
            block["ref"] = "different.json"
        elif damage == "aliases":
            asset["ref"] = "different.json"
        else:
            asset["artifact_ref"] = "../../outside.json" if damage == "escape" else str(target)
            asset["ref"] = asset["artifact_ref"]
        (paths.source_root / canonical["cv_result_manifest_path"]).write_bytes(canonical_json_bytes(manifest))
    expected_message = {
        "missing": "unavailable", "hash": "declared SHA-256", "size": "declared size",
        "escape": "dot segments", "absolute": "artifact ref", "aliases": "aliases disagree",
        "second_digest": "declared SHA-256", "empty_digest": "invalid SHA-256",
        "source_alias": "aliases disagree", "structured_alias": "aliases disagree",
    }[damage]
    with pytest.raises((InvalidContractError, ResourceHashMismatchError, ResourceMissingError, ResourceOutOfRootError), match=expected_message):
        _prepare(paths)
    from ide_interaction.agent_handoff_v2.snapshot.publisher import generation_root_for_project
    assert not (generation_root_for_project(paths.source_project_path) / "current.json").exists()
    assert not list((paths.result_root / "screph_agent_handoff").rglob("transport.json"))


def test_damaged_current_cv_source_keeps_previous_delivery_and_pointer(tmp_path, qt_application):
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError, ResourceHashMismatchError
    paths, canonical, _, run, _, _ = _save_final_project(tmp_path, False)
    first = _prepare(paths)
    pointer_before = first.published.pointer_path.read_bytes()
    manifest_before = first.bundle.transport_path.read_bytes()
    asset = next(asset for asset in run["outputs"]["assets"] if asset["kind"] == "contours_json")
    target = paths.source_root / canonical["artifact_root"] / asset["artifact_ref"]
    target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ResourceHashMismatchError, match="declared SHA-256"):
        _prepare(paths)
    assert first.published.pointer_path.read_bytes() == pointer_before
    assert first.bundle.transport_path.read_bytes() == manifest_before
    # The delivery names the original instead of copying it, so it refuses the damaged file too.
    with pytest.raises(InvalidContractError, match="size is invalid"):
        load_and_validate_delivery_bundle(transport_path=first.bundle.transport_path, workspace=paths.result_root)


def test_saved_verified_recipe_and_its_resource_reach_code_without_execution(tmp_path, qt_application):
    from dataclasses import replace
    from project_core.storage import ArtifactStore
    from screen_selector.cv.result_store.execution_recipe import CVExecutionResourceRef
    from screen_selector.cv.result_store.recipe_persistence import load_verified_recipe_for_run
    from screen_selector.cv.result_store.contracts import ResultManifest
    from screen_selector.cv.result_store.store import save_result
    from test_cv_result_recipe_persistence import _recipe, _snapshot

    paths, canonical, _, _, _, _ = _save_final_project(tmp_path, 0)
    root = paths.source_root / canonical["artifact_root"]
    store = ArtifactStore(root)
    resource = store.write_bytes("recipe_resources/reference.py", b"raise RuntimeError('do not execute saved evidence')\n",
                                 media_type="text/x-python", file_ext="py", producer="test-handoff")
    recipe = replace(_recipe(), resources=(CVExecutionResourceRef("reference", "python_code", resource.content_sha256,
                                                                artifact_ref=resource.artifact_ref),))
    saved = save_result("session", {"x": 1, "y": 2, "w": 5, "h": 4, "source_image_id": "canvas"},
                        {"type": "edges", "mode_key": "Edges"}, np.full((4, 5), 255, dtype=np.uint8), None, {},
                        source_image=np.zeros((4, 5, 3), dtype=np.uint8), config_snapshot=_snapshot(recipe),
                        primary_output_kind="mask", session_dir=root)
    manifest = ResultManifest.from_dict(json.loads(saved.manifest_path.read_bytes()))
    run = next(run for run in manifest.cv_runs if run.execution_recipe_ref)
    assert load_verified_recipe_for_run(store, run).recipe_hash == recipe.recipe_hash
    preparation = _prepare(paths)
    bundle = preparation.bundle
    transport, _, _ = load_and_validate_delivery_bundle(transport_path=bundle.transport_path, workspace=paths.result_root)
    materialized = {item["resource_id"]: item for item in transport["resources"]}
    descriptors = {item.source_ref["entity_id"]: item for item in preparation.published.manifest.resources
                   if item.semantic_role == "cv_result_artifact"}
    for ref in (run.execution_recipe_ref, run.config_snapshot_ref, resource.artifact_ref):
        descriptor = descriptors[f"{canonical['artifact_root']}/{ref}"]
        assert descriptor.necessity == "required"
        assert _delivered(bundle, materialized[descriptor.resource_id]).read_bytes() == store.read_bytes(ref)

