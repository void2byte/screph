from __future__ import annotations

import hashlib
import sys

import numpy as np
import pytest

from screen_selector.cv.code_export import (
    CVCodeError, capture_project_subjects, capture_subject, compare_outputs,
    create_verification, generate_bundle,
)
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, GraphEdgeSpec, serialize_graph_spec


def _image():
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[10:35, 14:48] = (240, 180, 250)
    image[18:24, 22:32] = (20, 80, 50)
    return image


def _source():
    return {"source_ref": "source.png", "source_revision": 3, "context_revision": 2,
            "shape": [48, 64, 3], "dtype": "uint8", "color_order": "BGR", "roi": [5, 7, 50, 33]}


def _single(method="AdaptiveThreshold", params=None):
    return capture_subject("region:test", {"run_kind": "single_method", "method_key": method, "single_method_params": params or {}}, source_binding=_source())


def test_portable_graph_omits_drafts_and_refuses_ordered_lists():
    from screen_selector.cv.code_export.compiler import compile_subject
    from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes

    graph = GraphSpec(
        nodes=[build_graph_node(kind, node_id=name) for kind, name in [
            ("source_image", "source"), ("canny", "edges"), ("result_output", "result"),
            ("merge_mask", "list"), ("ai_request", "draft"),
        ]],
        output_binding=GraphOutputBinding("result"),
    )

    def connect(source, key, target, port):
        assert connect_graph_nodes(graph, source_node_id=source, source_port_key=key,
                                   target_node_id=target, target_port_key=port).ok

    def compile_draft():
        return compile_subject(capture_subject("graph:draft", {
            "run_kind": "advanced_method_flow", "advanced_method_flow_spec": serialize_graph_spec(graph),
        }, source_binding=_source(), draft=True))

    connect("source", "image", "edges", "image")
    connect("edges", "mask", "list", "masks")
    connect("edges", "mask", "result", "mask")
    payload = compile_draft().payload
    assert payload["omitted_node_ids"] == ["draft", "list"]
    assert [(e["target_port_key"], e["input_order"]) for e in payload["edges"]] == [("image", 0), ("mask", 0)]
    graph.edges.pop()
    connect("list", "mask", "result", "mask")
    with pytest.raises(CVCodeError, match="list.masks") as error:
        compile_draft()
    assert error.value.issue.code == "unsupported_multi_input"


def _verify(tmp_path, subject, inputs=None, candidate_directory=None):
    bundle = generate_bundle(subject)
    assert bundle.ready, [issue.to_dict() for issue in bundle.issues]
    service = create_verification(subject, bundle, inputs or {"pattern": _image()},
        python_executable=sys.executable, work_directory=tmp_path, candidate_directory=candidate_directory)
    return bundle, service.run()


@pytest.mark.parametrize("method,params", [
    ("AdaptiveThreshold", {"block_size": 9, "c_value": -2, "open_k": 3}),
    ("Color", {"h_min": 90, "h_max": 179, "output_mode": ["cutout"]}),
    ("Edges", {"threshold1": 0, "threshold2": 90, "blur": 5}),
    ("Contours", {"threshold1": 0, "blur": 0, "contour_area_min": 4}),
])
def test_delivered_single_source_executes_outside_checkout_and_matches_all_roi_outputs(tmp_path, method, params):
    bundle, report = _verify(tmp_path, _single(method, params))
    assert report["status"] == "passed", report
    assert report["inputs"][0]["process_receipt"]["exit_code"] == 0
    assert report["inputs"][0]["ports"]
    assert all("from screen_selector" not in data.decode() and "from vision" not in data.decode()
               for name, data in bundle.files.items() if name.endswith(".py"))


def test_linear_mask_transitions_and_full_image_helper_closure(tmp_path):
    spec = PipelineSpec(spec_id="cv-delivery-test", steps=[
        StepSpec("gray", "preprocess_grayscale", params={"keep_channels": True}),
        StepSpec("contrast", "preprocess_brightness_contrast", params={"alpha": 1.2, "beta": -12}),
        StepSpec("gamma", "preprocess_gamma", params={"gamma": 0.7}),
        StepSpec("gaussian", "preprocess_gaussian_blur", params={"kernel": 5}),
        StepSpec("median", "preprocess_median_blur", params={"kernel": 3}),
        StepSpec("clahe", "preprocess_clahe", params={}),
        StepSpec("threshold", "adaptive_threshold", params={"output_mode": ["grayscale"]}),
        StepSpec("morph", "morph", params={"close_k": 3, "erode_k": 3}),
        StepSpec("invert", "invert_mask"),
        StepSpec("contours", "extract_contours", params={"area_min": 1}),
    ])
    subject = capture_subject("linear:test", {"run_kind": "linear_pipeline", "linear_pipeline_spec": serialize_pipeline_spec(spec)}, source_binding=_source())
    _, report = _verify(tmp_path, subject, {"pattern": _image(), "empty": np.zeros_like(_image())})
    assert report["status"] == "passed", report
    assert len(report["inputs"]) == 2
    assert "result:contours" in report["inputs"][0]["ports"]


def test_branched_graph_preserves_explicit_mask_and_structured_result_ports(tmp_path):
    nodes = [build_graph_node(kind, node_id=name) for kind, name in [
        ("source_image", "source"), ("adaptive_threshold", "threshold"),
        ("morph", "morph"), ("extract_contours", "contours"), ("result_output", "result"),
    ]]
    edges = [GraphEdgeSpec(str(i), *e) for i, e in enumerate([
        ("source", "image", "threshold", "image"), ("threshold", "mask", "morph", "mask"),
        ("threshold", "mask", "contours", "mask"), ("morph", "mask", "result", "mask"),
        ("contours", "contours", "result", "contours"),
    ])]
    graph = GraphSpec(nodes=nodes, edges=edges, spec_id="branched-cv-code", output_binding=GraphOutputBinding("result"))
    subject = capture_subject("graph:test", {"run_kind": "advanced_method_flow", "advanced_method_flow_spec": serialize_graph_spec(graph)}, source_binding=_source())
    bundle, report = _verify(tmp_path, subject)
    assert report["status"] == "passed", report
    assert report["inputs"][0]["ports"] == ["result:contours", "result:mask"]
    output_uses = [item for item in bundle.manifest["source_map"] if item["role"] == "output_use"]
    assert {(item["output_binding"]["producer_node_id"], item["output_binding"]["producer_port"],
             item["output_binding"]["output_key"]) for item in output_uses} == {
        ("contours", "contours", "result:contours"), ("morph", "mask", "result:mask"),
    }


def test_source_emission_is_frozen_deterministic_and_subject_strings_are_data():
    config = {"run_kind": "single_method", "method_key": "Edges", "single_method_params": {"threshold1": 80}}
    subject = capture_subject('subject\"\"\"\nraise RuntimeError("injection")', config, source_binding=_source())
    first = generate_bundle(subject)
    config["single_method_params"]["threshold1"] = 150
    second = generate_bundle(subject)
    assert first.ready and first.files == second.files
    assert first.manifest["bundle_digest"] == second.manifest["bundle_digest"]
    assert b"'threshold1': 80" in first.files["pipeline.py"]


def test_manifest_source_map_has_digest_bound_exact_ranges_and_output_bindings():
    bundle = generate_bundle(_single("Edges", {"threshold1": 80, "threshold2": 120}))
    assert bundle.ready, bundle.issues
    source_map = bundle.manifest["source_map"]
    assert bundle.manifest["schema_version"] == "2.0.0"
    assert source_map
    implementation = next(item for item in source_map if item["role"] == "implementation")
    output_use = next(item for item in source_map if item["role"] == "output_use")
    for item in (implementation, output_use):
        assert item["file"] == "pipeline.py"
        assert item["file_sha256"] == hashlib.sha256(bundle.files["pipeline.py"]).hexdigest()
        assert set(item["range"]) == {"start", "end"}
        assert item["range"]["start"]["line"] >= 1
        assert item["range"]["start"]["column"] >= 1
        assert item["range"]["end"]["line"] >= item["range"]["start"]["line"]
    assert output_use["output_binding"]["producer_node_id"] == implementation["node_id"]
    assert output_use["output_binding"]["producer_port"] in {"mask", "contours"}
    assert output_use["output_binding"]["output_key"].startswith("result:")
    closure = bundle.manifest["source_closure"]
    assert all("range" in symbol and "source_range" in symbol
               for module in closure.values() for symbol in module["symbols"].values())


def test_unsupported_nodes_and_invalid_input_never_return_partial_code():
    unsupported = generate_bundle(_single("TextOCR"))
    assert not unsupported.ready and not unsupported.files
    assert unsupported.issues
    bad = _source(); bad["roi"] = [40, 2, 80, 4]
    invalid = generate_bundle(capture_subject("bad", _single().config, source_binding=bad))
    assert not invalid.ready and invalid.issues[0].code == "input_roi"


def test_actual_modified_candidate_file_is_executed_and_does_not_inherit_passed(tmp_path):
    subject = _single("Edges")
    bundle = generate_bundle(subject)
    candidate = tmp_path / "edited"
    candidate.mkdir()
    for name, data in bundle.files.items():
        path = candidate / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    path = candidate / "algorithms" / "frame_operations.py"
    text = path.read_text(encoding="utf-8")
    text = text.replace('"mask": mask, "contours": contours', '"mask": np.zeros_like(mask), "contours": contours')
    path.write_text(text, encoding="utf-8")
    _, report = _verify(tmp_path, subject, candidate_directory=candidate)
    assert report["status"] == "mismatch", report
    assert report["inputs"][0]["differences"]


def test_comparison_distinguishes_empty_absent_extra_port_and_coordinate_mismatch():
    baseline = {"ports": {"result:mask": {"kind": "mask", "state": "empty", "roi_offset": [4, 8], "value": np.zeros((3, 3), dtype=np.uint8)}}}
    for changed in [
        {"ports": {}},
        {"ports": {"result:mask": {"kind": "mask", "state": "absent", "roi_offset": [4, 8], "value": None}}},
        {"ports": {"result:mask": {"kind": "mask", "state": "empty", "roi_offset": [0, 0], "value": np.zeros((3, 3), dtype=np.uint8)}}},
    ]:
        assert not compare_outputs(baseline, changed)["passed"]


def test_project_subject_capture_does_not_scan_unreferenced_files_and_rejects_missing_run(tmp_path):
    (tmp_path / "untrusted.py").write_text('raise RuntimeError("must not execute")')
    assert capture_project_subjects({}, project_dir=tmp_path) == ()
    with pytest.raises(CVCodeError):
        capture_project_subjects({"regions": {"r": {"cv_run_id": "missing"}}}, project_dir=tmp_path)


def test_verification_cancelled_before_launch_has_no_passing_report(tmp_path):
    subject = _single()
    service = create_verification(subject, generate_bundle(subject), {"pattern": _image()},
                                  python_executable=sys.executable, work_directory=tmp_path)
    service.cancel()
    report = service.run()
    assert report["status"] == "cancelled" and report["inputs"] == []


def test_saved_applied_run_project_capture_and_portable_execution(tmp_path):
    import json
    import uuid
    from screen_selector.cv.methods.core.registry import get_method_descriptor_by_step_type, get_method
    from screen_selector.cv.pipeline.registry import merge_params_with_defaults
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeBuilder, CVExecutionLineage, CVExecutionRecipeInput, CVRecipeInputSource
    from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
    from screen_selector.cv.result_store.store import save_result
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    from screen_selector.selector.persistence.result_project_adapter import (
        paths_for_result_project, prepare_source_project, declared_result_source_files, rebuild_result_project)
    paths = paths_for_result_project(tmp_path / "result", "project")
    prepare_source_project(paths, language_code="ru_RU")
    image = _image()
    params = merge_params_with_defaults("canny", {"threshold1": 32, "threshold2": 110})
    builder = CVExecutionRecipeBuilder(descriptor_resolver=get_method_descriptor_by_step_type, params_normalizer=merge_params_with_defaults)
    recipe = builder.build_single(recipe_id="applied-test", cv_mode="general", lineage=CVExecutionLineage("source.png", 3, 2),
        input_contract=CVExecutionRecipeInput("input", CVRecipeInputSource.CANONICAL_SOURCE, "image", "source.png", 3, 2,
            pixel_format="uint8x3", color_space="bgr", shape=image.shape, dtype="uint8", coordinate_space="source_image_px"),
        method_key="canny", params=params)
    result = get_method("Edges").run(None, image, params)
    snapshot = build_config_snapshot(mode="Edges", applied_config={**params, "execution_recipe_graph": recipe.to_dict()})
    saved = save_result("project", {"x": 0, "y": 0, "w": 64, "h": 48, "source_image_id": "canvas"},
        {"type": "edges", "mode_key": "Edges"}, result.mask, result.contours, result.metrics,
        source_image=image, config_snapshot=snapshot.to_dict(), session_dir=paths.source_root / "artifacts")
    manifest = json.loads(saved.manifest_path.read_bytes())
    run_id = manifest["cv_runs"][0]["run_id"]
    project = {"artifact_root": "artifacts", "cv_result_manifest_path": saved.manifest_path.relative_to(paths.source_root).as_posix(),
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "project"},
        "cv_delivery": CVDeliveryProfile("code").to_dict(),
        "regions": {"selected": {"cv_run_id": run_id}},
        "image_features": [{"id": "edge-feature", "properties": {"source_cv_run_id": run_id}}]}
    subjects = capture_project_subjects(project, project_dir=paths.source_root)
    assert len(subjects) == 1
    assert subjects[0].source_binding["entity_refs"] == ["image_features:edge-feature", "region:selected"]
    changed = subjects[0].config
    changed["single_method_params"]["threshold1"] = 200
    stale = generate_bundle(capture_subject(subjects[0].subject_id, changed,
        source_binding=subjects[0].source_binding, recipe=subjects[0].recipe))
    assert not stale.ready and stale.issues[0].code == "recipe_operation_binding"
    paths.source_project_path.write_text(json.dumps(project), encoding="utf-8")
    delivery = build_cv_project_delivery(paths.source_project_path)
    assert delivery.mode == "code" and len(delivery.index["subjects"]) == 1
    receipt = rebuild_result_project(paths, source_files=declared_result_source_files(paths), language_code="ru_RU")
    assert not receipt.conflicts
    bundle = generate_bundle(subjects[0])
    package = paths.result_root / "cv_methods" / bundle.manifest["package_name"]
    assert (package / "pipeline.py").read_bytes() == bundle.files["pipeline.py"]
    report = create_verification(subjects[0], bundle, {"saved-input": image}, python_executable=sys.executable,
        work_directory=tmp_path, candidate_directory=package).run()
    assert report["status"] == "passed", report
