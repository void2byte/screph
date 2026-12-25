"""Closed CV output identities with no path, pixel or arbitrary trace metadata."""

from copy import deepcopy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from feedback.cv_result_policy import result_identity, validate_cv_result_metadata
from screen_selector.cv.pipeline.result_identity import publish_apply_identity, trace_publication, variant_publication


def properties():
    return {"schema": "cv-result-feedback.v1", "source": "result", "run_id": "native-job-123",
            "run_kind": "cv_apply", "runtime": "chain", "recipe_digest": "a" * 64,
            "context_digest": "b" * 64, "entity_kind": "result", "revision_status": "unknown",
            "outputs": [{"scope": "stage", "stage_id": "native-step", "direction": "output", "port_key": "mask",
                         "kind": "mask", "available": True}]}


def item_for(value):
    key, revision = result_identity(value)
    return {"level": "domain", "status": "ready", "target": {
        "kind": "domain", "owner": "cv", "key": key, "revision": revision, "project_id": "project-1"}}


def test_cv_result_backend_parity_and_recipe_is_not_output_revision():
    path = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support/context_cv_result_policy.py"
    if not path.is_file():
        pytest.skip("the website backend is not part of this copy")
    spec = importlib.util.spec_from_file_location("isolated_cv_result_policy", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    value = properties()
    item = item_for(value)
    assert item["target"]["revision"] == ""
    validate_cv_result_metadata(item, value)
    module.validate_cv_result_metadata(item, value)
    assert module.result_identity(value) == result_identity(value)
    final = deepcopy(value)
    final["outputs"][0].update(scope="result", stage_id="result")
    step = deepcopy(final)
    step["outputs"][0]["scope"] = "stage"
    assert result_identity(final)[0] != result_identity(step)[0]


@pytest.mark.parametrize("mutation", ["path", "extra", "pixels", "duplicate", "digest", "wrong_id"])
def test_rejects_unsafe_or_conflicting_output_metadata(mutation):
    value = properties()
    item = item_for(value)
    if mutation == "path":
        value["outputs"][0]["stage_id"] = "C:/private/model"
    elif mutation == "extra":
        value["filename"] = "private.png"
    elif mutation == "pixels":
        value["outputs"][0]["image"] = [1, 2, 3]
    elif mutation == "duplicate":
        value["entity_kind"] = "comparison"
        value["outputs"].append(deepcopy(value["outputs"][0]))
    elif mutation == "digest":
        value["recipe_digest"] = "private/path"
    else:
        value["run_id"] = "another-native-job"
    with pytest.raises(ValueError):
        validate_cv_result_metadata(item, value)


def test_publication_uses_native_job_and_does_not_relabel_old_trace_after_method_apply():
    window = SimpleNamespace(canvas_controller=SimpleNamespace(
        data_manager=SimpleNamespace(current_project_id="project-1"), _project_generation=2))
    trace = []
    panel = SimpleNamespace(mw=window, _pipeline_step_previews=trace)
    request = SimpleNamespace(mode="Pipeline", pipeline_runtime="pipeline_graph", method_flow_json="{}", execution_recipe_hash="a" * 64,
                              context_revision="private/source", input_token_json='{"path":"private"}')
    publish_apply_identity(panel, request, "native-job", object())
    publication = trace_publication(panel, trace)
    assert publication.run_id == "native-job" and publication.runtime == "graph"
    assert "private" not in repr(publication)
    assert trace_publication(panel, list(trace)) is None
    request.mode = "Edges"
    publish_apply_identity(panel, request, "next-native-job", object())
    assert trace_publication(panel, trace) is None


def test_variant_publication_keeps_specific_run_not_current_case():
    window = SimpleNamespace(canvas_controller=SimpleNamespace(
        data_manager=SimpleNamespace(current_project_id="project-1"), _project_generation=3))
    run = SimpleNamespace(run_id="old-run", state="completed", compiled_digest="a" * 64,
                          case_digest="b" * 64, input_digest="c" * 64, case_snapshot={"runtime_kind": "linear"})
    study = SimpleNamespace(study_id="study-1", project_id="project-1")
    value = variant_publication(run, study, window)
    assert value.run_id == "old-run" and value.runtime == "chain"
    study.project_id = "other-project"
    assert variant_publication(run, study, window) is None


def test_authoring_route_scope_token_changes_when_case_copy_with_same_spec_is_bound():
    from screen_selector.cv.context_feedback.provider import CVAuthoringContextProvider

    class Window:
        pass

    window = Window()
    scope = SimpleNamespace(active=True, generation=1)
    window.cv_panel_widget = SimpleNamespace(pipeline_editor=SimpleNamespace(variant_scope=scope))
    provider = CVAuthoringContextProvider(window)
    original = provider._scope_token()
    scope.generation += 1
    assert provider._scope_token() != original
