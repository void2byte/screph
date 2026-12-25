"""Reference crop authoring freezes pixels and persists the actual replay asset."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from ai_agent.adapters.cv_reference_image import CVReferenceImageAgentAdapter, cv_reference_image_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.reference_assets import PREFIX, artifact_ref, freeze_references, project_store
from tests.test_ai_agent_element_commands import commands  # noqa: F401
from tests.test_agent_external_cv_code_chain import _cv_owner


@pytest.fixture
def reference_owner(commands, qtbot, tmp_path):
    owner = _cv_owner(commands, qtbot, tmp_path)
    project = tmp_path / "saved" / "project.json"
    project.parent.mkdir()
    assert commands.canvas.save_project(str(project))
    cv = commands.runtime.action_router.adapters["cv"]
    cv.workflow._set_method("Template-Match")
    owner.panel.apply_to_full_image_chk.setChecked(True)
    adapter = CVReferenceImageAgentAdapter(commands.canvas, cv_adapter=cv,
        element_commands=commands.service, frames=commands.runtime.canvas_frame_attachment,
        check_policy=lambda: None)
    frame = commands.runtime.capture_canvas_frame()
    spec = cv_reference_image_specs()[0]
    request = ActionRequest(spec.kind, {"image_id": frame.image_id, "box": [12, 16, 24, 24],
        "expected_cv_revision": cv.workflow._snapshot()["revision"],
        "expected_canvas_revision": commands.service.capture_turn_revision().digest}, commands.context)
    return owner, adapter, request, spec, project


def publish(reference_owner):
    owner, adapter, request, spec, project = reference_owner
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    store = project_store(owner.manager.current_project_dir, owner.manager.current_artifact_root_rel)
    ref = artifact_ref(preview.preview_payload["reference_uri"])
    assert not store.has_artifact(ref)
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED, result
    assert store.has_artifact(ref)
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED
    return result.output_payload["reference_uri"]


def test_reference_pixels_run_then_binding_survives_save_as_reopen_and_code_replay(commands, reference_owner, tmp_path):
    from runtime.qt_jobs import CancellationToken, JobRequest
    from screen_selector.cv.async_ops.processing import execute_cv_apply_request
    from automation_runtime.project_cv import evaluate_project_cv

    owner, adapter, _request, _spec, project = reference_owner
    uri = publish(reference_owner)
    cv = adapter.cv_adapter
    # Saving an as-yet-unbound published reference draft must not drop its
    # only asset during artifact-generation rotation.
    assert commands.canvas.save_project(str(project))
    snapshot = cv.workflow._snapshot()
    captured = cv.workflow.assignment._capture(snapshot)
    assert json.loads(captured.params_json)["template_path"] == uri
    assert len(captured.reference_images) == 1
    assert hashlib.sha256(captured.reference_images[0][1]).hexdigest() == uri[len(PREFIX):]
    # Request owns bytes; mutation of the on-disk file cannot alter its worker.
    job = JobRequest("reference-run", "cv", 1, captured.context_revision, 0.0, None)
    result = execute_cv_apply_request(job, CancellationToken(job), captured)
    assert result.frame.normalized_status().value in {"ok", "ok_empty"}
    assert result.frame.metrics["template_source"] == uri
    assert len(result.frame.detections) > 0
    owner.window.deferred_cv_binding.assign_request(captured, element_id=owner.subject_id)
    assert commands.canvas.save_project(str(project))
    assert commands.canvas.save_project(str(project))
    destination = tmp_path / "relocated" / "copy.json"
    destination.parent.mkdir()
    assert commands.canvas.save_project(str(destination))
    payload = json.loads(destination.read_text(encoding="utf-8"))
    copied = project_store(str(destination.parent), payload["artifact_root"])
    frozen = freeze_references({"template_path": uri}, copied)
    assert frozen == captured.reference_images
    assert commands.canvas.load_project(str(destination))
    from ide_interaction.agent_handoff_v2.snapshot.publisher import ensure_current_generation, validate_published_generation
    generation = validate_published_generation(ensure_current_generation(destination))
    reference_resource = next(item for item in generation.manifest.resources if item.semantic_role == "cv_reference_image")
    assert reference_resource.necessity == "required"
    assert reference_resource.sha256_bytes == "sha256:" + uri[len(PREFIX):]
    image = np.zeros((96, 128, 3), dtype=np.uint8)
    image[20:56, 16:64] = 255
    # Export the complete saved artifact package, then retire the original
    # directories. Replay may consume only this copied package.
    exported = tmp_path / "code-delivery"
    exported.mkdir()
    shutil.copy2(destination, exported / "copy.json")
    shutil.copytree(destination.parent / payload["artifact_root"], exported / payload["artifact_root"])
    project.parent.rename(tmp_path / "initial-retired")
    destination.parent.rename(tmp_path / "relocated-retired")
    observation = evaluate_project_cv(exported / "copy.json", owner.subject_id, image)
    assert observation.status in {"ok", "ok_empty"} and observation.detections
    assert observation.source_regions


@pytest.mark.parametrize("change", ["cv", "canvas", "source", "policy", "discard"])
def test_reference_review_rejects_stale_scope_without_writing(commands, reference_owner, change):
    owner, adapter, request, spec, _project = reference_owner
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    uri = preview.preview_payload["reference_uri"]
    if change == "cv":
        owner.panel.method_params_editor.apply_external_params({"threshold": 0.97})
    elif change == "canvas":
        commands.canvas.elements_cache[owner.subject_id].name = "changed"
    elif change == "source":
        commands.canvas._source_revision += 1
    elif change == "policy":
        adapter.check_policy = lambda: (_ for _ in ()).throw(ValueError("image consent revoked"))
    else:
        adapter.discard_preview_token(preview.preview_token)
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED
    store = project_store(owner.manager.current_project_dir, owner.manager.current_artifact_root_rel)
    assert not store.has_artifact(artifact_ref(uri))


def test_missing_or_changed_reference_is_explicit_error(reference_owner):
    owner, _adapter, _request, _spec, _project = reference_owner
    store = project_store(owner.manager.current_project_dir, owner.manager.current_artifact_root_rel)
    with pytest.raises(Exception):
        freeze_references({"template_path": PREFIX + "f" * 64}, store)
    uri = publish(reference_owner)
    path = store.resolve_ref(artifact_ref(uri))
    path.write_bytes(b"wrong image")
    with pytest.raises(ValueError, match="reference_content_changed"):
        freeze_references({"template_path": uri}, store)
