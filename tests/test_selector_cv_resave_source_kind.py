"""Cold-loaded CV results retain their exact selection kind across repeated saves."""

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import time

from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.async_ops.processing import execute_cv_apply_request
from screen_selector.cv.auto_tune.background_contracts import canonical_json
from screen_selector.cv.delivery_contracts import CVDeliveryProfile
from screen_selector.cv.methods.core.registry import get_method_descriptor_by_step_type
from screen_selector.cv.pipeline.registry import merge_params_with_defaults
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeBuilder
from screen_selector.cv.results.cv_saver import persist_background_cv_bundle
from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
from screen_selector.selector.persistence.data_manager import DataManager
from test_cv_background_persistence import completed_roi
from test_selector_cv_metadata_persistence import (
    _DummyCanvasController, _canonical_source_element,
)


def test_cold_load_then_two_saves_preserve_cv_sources_and_delivery(tmp_path, completed_roi):
    frozen, request, _, _ = completed_roi
    # Real GraphManager owns numeric subject IDs. Keep the frozen CV origin and
    # canonical subject aligned instead of relying on the former fake graph.
    context = replace(frozen.target.context, element_id="1")
    token = frozen.input_snapshot.roi_input_token_payload()
    token["selection_context"] = context.to_dict()
    snapshot = replace(frozen.input_snapshot, roi_input_token=token)
    target = replace(frozen.target, element_id="1", selection_context_json=canonical_json(context.to_dict()))
    frozen = replace(frozen, target=target, input_snapshot=snapshot)
    request = replace(request, context_revision=context.stable_key, input_token_json=canonical_json(token))
    # Code delivery requires the complete normalized parameters frozen at Apply.
    params = merge_params_with_defaults("canny", json.loads(request.params_json))
    recipe = CVExecutionRecipeBuilder(
        descriptor_resolver=get_method_descriptor_by_step_type,
        params_normalizer=merge_params_with_defaults,
    ).build_single(
        recipe_id=frozen.target.owner_id, cv_mode="general",
        lineage=frozen.input_snapshot.lineage,
        input_contract=frozen.input_snapshot.recipe_input(),
        method_key="canny", params=params,
    )
    request = replace(request, params_json=canonical_json(params),
                      execution_recipe_json=canonical_json(recipe.to_dict()),
                      execution_recipe_hash=recipe.recipe_hash)
    frozen = replace(frozen, params_json=request.params_json)
    job = JobRequest("resave", "cv_apply", 1, request.context_revision, time.monotonic(), None)
    result = execute_cv_apply_request(job, CancellationToken(job), request)
    prepared = persist_background_cv_bundle(
        frozen=frozen, request=request, result=result, validate_target=lambda: None,
    )
    entry = prepared.entry
    element = _canonical_source_element(x1=8, y1=7, x2=32, y2=27, id="1", name="Edges")
    assert entry.cv_metadata["source_kind"] == "element_view"
    # Region association must not replace the typed original selection kind.
    entry.region_id = "region:cv"
    element.image_series = [entry]
    path = tmp_path / "project.json"
    initial = DataManager(_DummyCanvasController({"1": element}))
    initial.set_current_cv_delivery_profile(CVDeliveryProfile("code").to_dict())
    assert initial.save_annotations(str(path))

    def saved_run():
        payload = json.loads(path.read_bytes())
        manifest = json.loads((tmp_path / payload["cv_result_manifest_path"]).read_bytes())
        run = manifest["cv_runs"][0]
        root = tmp_path / payload["artifact_root"]
        recipe = (root / run["execution_recipe_ref"]).read_bytes()
        assert manifest["selections"][0]["source_kind"] == "element_view"
        assert not any(x["message"] == "artifact_source_missing"
                       for x in run["metadata"]["write_report"].get("warnings", []))
        for asset in run["outputs"]["assets"]:
            assert hashlib.sha256((root / asset["artifact_ref"]).read_bytes()).hexdigest() == asset["sha256"]
        return deepcopy(run["outputs"]["assets"]), recipe

    expected_assets, expected_recipe = saved_run()
    assert expected_assets
    controller = _DummyCanvasController()
    manager = DataManager(controller)
    assert manager.load_annotations(str(path)).elements_loaded
    loaded_element = next(iter(controller.graph_manager.elements.values()))
    controller.elements_map[loaded_element.id] = loaded_element
    controller.current_project_file_path = str(path)
    assert loaded_element.image_series[0].cv_metadata["source_kind"] == "element_view"
    for _ in range(2):
        assert manager.save_annotations(str(path))
        assets, recipe = saved_run()
        assert assets == expected_assets
        assert recipe == expected_recipe
        delivery = build_cv_project_delivery(path)
        assert delivery.mode == "code"
        assert len(delivery.index["subjects"]) == 1
