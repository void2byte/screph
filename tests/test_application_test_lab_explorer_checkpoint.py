"""Checkpoint recovery verifies actual owner contracts without model/UI calls."""

from hashlib import sha256
import json
from pathlib import Path
import uuid

from PIL import Image
import pytest

from application_test_lab.journeys.delegated_workflow_fixture import FixtureImage
from application_test_lab.journeys.explorer_items_checkpoint import (
    assert_same_recipe, prepare_explorer_checkpoint,
)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(value, ensure_ascii=False).encode("utf-8"))


@pytest.fixture
def checkpoint(tmp_path):
    from screen_selector.cv.programmable.contracts import default_params, publish_source
    from ide_interaction.agent_handoff_v2.snapshot.publisher import ensure_current_generation
    session = tmp_path / "session"
    fixture_path = session / "workspace" / "journeys" / "owned" / "construction.png"
    fixture_path.parent.mkdir(parents=True)
    Image.new("RGB", (12, 10), "blue").save(fixture_path)
    construction = FixtureImage("construction", fixture_path,
        sha256(fixture_path.read_bytes()).hexdigest(), 12, 10, {})
    project = session / "config" / "runtime" / "ai_assistant" / "projects" / "request" / "project" / "SCREPH_SOURCE_PROJECT" / "project.json"
    source_ref = "project_artifacts/context/base/base_screenshot.png"
    source = project.parent / source_ref
    source.parent.mkdir(parents=True)
    # Different PNG bytes, same construction pixels, as in the actual owner save.
    with Image.open(fixture_path) as image:
        image.save(source, compress_level=0)
    source_digest = sha256(source.read_bytes()).hexdigest()
    params = publish_source(default_params("python_code"),
        "def process(inputs):\n    return inputs\n")  # Transport witness, no detector.
    params["trusted_code"] = True
    binding = {"format": "screph.cv-compute-binding.v1", "mode": "Pipeline",
        "ui_mode": "pipeline_linear", "cv_mode": "general", "params": {},
        "pipeline": {"steps": [{"id": "step", "type": "python_code", "enabled": True,
            "params": params}], "revision": 1}, "graph": {}, "full_image": True,
        "source_ref": source_ref, "source_sha256": "sha256:" + source_digest,
        "presentation_id": "", "presentation_recipe_hash": ""}
    document = {"$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "project", "version": "2.0.0",
                         "annotation_timestamp": "2026-10-01T00:00:00Z"},
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left"},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
        "canvas_layer_state": {"layers": [{"id": name, "visible": True, "opacity": 1.0}
            for name in ("base", "cv", "annotations", "features", "agent", "measurements")]},
        "artifact_root": "project_artifacts", "gui_elements": [{"id": "1", "uuid_val": "subject",
            "name": "items", "properties": {"cv_compute_binding": binding},
            "bounding_box": {"x1": 0, "y1": 0, "width": 12, "height": 10},
            "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
                "space": "screenshot_raw_px", "units": "px", "origin": "top_left", "closed": True,
                "geometry_revision": 0, "source": {"revision": "sha256:" + source_digest},
                "bbox": {"x": 0, "y": 0, "w": 12, "h": 10}}}],
        "source_images": [{"id": "source", "role": "base_screenshot", "mime": "image/png",
            "ref": "context/base/base_screenshot.png", "path": source_ref,
            "sha256": source_digest, "size_px": {"w": 12, "h": 10}}],
        "image_features": [], "edges": [], "markup_groups": []}
    write_json(project, document)
    write_json(project.parent / "SOURCE_PROJECT.json", {"schema_version": "1.0.0",
        "role": "canonical_source_project", "project_file": project.name})
    published = ensure_current_generation(project)
    actions = [{"source": "workspace_action_card", "kind": kind, "status": "applied", "job_id": "job"}
        for kind in ("cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.review_pipeline_code",
                     "cv.run_current", "cv.assign_current_workflow")]
    actions.append({"source": "owner_tool_history", "kind": "cv.read_run_result", "status": "applied"})
    actions.append({"source": "workspace_action_card", "kind": "project.save_current", "status": "applied",
        "saved_project_path": str(project), "saved_receipt": {"canonical_path": str(project),
            "canonical_sha256": "sha256:" + sha256(project.read_bytes()).hexdigest(),
            "project_id": document["project_info"]["project_id"],
            "generation_id": published.manifest.generation_id,
            "manifest_sha256": published.manifest_sha256_bytes}})
    evidence = {"backend": "codex", "model": "gpt-6.1-sol", "oracle_transmitted": False,
        "withheld_pixels_transmitted": False, "artifact_consent_clicks": 1,
        "steps": [{"action": "Only construction pixels attached", "status": "passed", "actual": [12, 10]}],
        "task_request": {"submitted": True}, "agent_actions": actions,
        "job_observations": [{"source": "task_job_observation", "kind": "cv.run_status",
                              "job_id": "job", "state": "completed"}],
        "fixture": {"construction": {"file": str(fixture_path), "sha256": construction.sha256,
                                      "size": [12, 10]},
                    "validation": {"file": "withheld", "sha256": "f" * 64}}}
    report = {"format": "screph.application-test-run-report.v1", "status": "blocked",
        "shutdown_status": "passed", "process_exit_code": 0, "model_shutdown_error": "",
        "cancelled": 0, "failed": 0, "run_id": "prior-native-run",
        "results": [{"scenario_id": "agent.explorer-items.external", "status": "blocked", "evidence": evidence}],
        "model_usage": {"records": [{"feature": "agent", "model": "gpt-6.1-sol",
            "native_source": "chatgpt", "thread_id": "thread", "turn_id": "turn",
            "usage_status": "reported", "total_tokens": 123}]}}
    report_path = session / "reports" / "run.json"
    write_json(report_path, report)
    return report_path, tmp_path / "new-output", construction, project, report


def test_checkpoint_copies_exact_canonical_and_preserves_blocked_provenance(checkpoint):
    report, output, construction, project, _ = checkpoint
    original_report = report.read_bytes()
    result = prepare_explorer_checkpoint(report, output, construction)
    copied = Path(result["project_path"])
    assert copied.read_bytes() == project.read_bytes()
    assert copied.is_relative_to(output)
    assert result["baseline"]["code_blocks"][0]["revision"] == 1
    assert result["evidence"]["prior_report_status"] == "blocked"
    assert result["evidence"]["old_receipt_reusable_as_live_authority"] is False
    assert result["evidence"]["prior_runtime_receipt_lineage_qualified"] is False
    assert report.read_bytes() == original_report
    assert_same_recipe(result["baseline"], copied, construction)


@pytest.mark.parametrize("field,value,match", [
    ("oracle_transmitted", True, "held-out/oracle"),
    ("withheld_pixels_transmitted", True, "held-out/oracle"),
    ("backend", "local", "native evidence"),
    ("artifact_consent_clicks", 2, "held-out/oracle"),
])
def test_checkpoint_rejects_leaks_and_local_proposal_evidence(checkpoint, field, value, match):
    report, output, construction, _, payload = checkpoint
    payload["results"][0]["evidence"][field] = value
    write_json(report, payload)
    with pytest.raises(ValueError, match=match):
        prepare_explorer_checkpoint(report, output, construction)
    assert not output.exists()


@pytest.mark.parametrize("kind", ["cv.patch_pipeline_spec", "cv.review_pipeline_code",
                                  "cv.assign_current_workflow", "cv.read_run_result"])
def test_checkpoint_rejects_missing_native_authoring_or_read(checkpoint, kind):
    report, output, construction, _, payload = checkpoint
    evidence = payload["results"][0]["evidence"]
    evidence["agent_actions"] = [row for row in evidence["agent_actions"] if row["kind"] != kind]
    write_json(report, payload)
    with pytest.raises(ValueError, match="missing native|owner result read"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_rejects_missing_native_turn_identity(checkpoint):
    report, output, construction, _, payload = checkpoint
    payload["model_usage"]["records"][0]["turn_id"] = ""
    write_json(report, payload)
    with pytest.raises(ValueError, match="authorship IDs"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_rejects_canonical_and_generation_receipt_tampering(checkpoint):
    report, output, construction, project, payload = checkpoint
    project.write_bytes(project.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="canonical hash"):
        prepare_explorer_checkpoint(report, output, construction)
    project.write_bytes(project.read_bytes()[:-1])
    payload["results"][0]["evidence"]["agent_actions"][-1]["saved_receipt"]["manifest_sha256"] = "sha256:" + "0" * 64
    write_json(report, payload)
    with pytest.raises(ValueError, match="save receipt"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_rejects_source_pixel_substitution(checkpoint):
    report, output, construction, project, _ = checkpoint
    source = project.parent / "project_artifacts/context/base/base_screenshot.png"
    Image.new("RGB", (12, 10), "red").save(source)
    with pytest.raises(ValueError, match="published source hash"):
        prepare_explorer_checkpoint(report, output, construction)


def test_resave_allows_only_owner_source_publication_rebase(checkpoint):
    report, output, construction, _, _ = checkpoint
    result = prepare_explorer_checkpoint(report, output, construction)
    project = Path(result["project_path"])
    document = json.loads(project.read_text("utf-8"))
    ref = "project_artifacts/context/base/rebased.png"
    with Image.open(construction.path) as image:
        image.save(project.parent / ref)
    digest = sha256((project.parent / ref).read_bytes()).hexdigest()
    document["source_images"][0].update(path=ref, sha256=digest)
    binding = document["gui_elements"][0]["properties"]["cv_compute_binding"]
    binding.update(source_ref=ref, source_sha256="sha256:" + digest)
    document["capture_context"] = {"timestamp": "new-owner-publication"}
    write_json(project, document)
    assert_same_recipe(result["baseline"], project, construction)
    binding["pipeline"]["steps"][0]["params"]["timeout_seconds"] = 99
    write_json(project, document)
    with pytest.raises(ValueError, match="processing recipe"):
        assert_same_recipe(result["baseline"], project, construction)


def test_checkpoint_never_overwrites_existing_output(checkpoint):
    report, output, construction, _, _ = checkpoint
    output.mkdir()
    with pytest.raises(ValueError, match="new owned output"):
        prepare_explorer_checkpoint(report, output, construction)


@pytest.mark.parametrize("change", ["same_pixels", "different_pixels", "hash_mismatch", "stale_binding"])
def test_resave_checks_every_retained_source_publication(checkpoint, change):
    report, output, construction, _, _ = checkpoint
    result = prepare_explorer_checkpoint(report, output, construction)
    project = Path(result["project_path"])
    document = json.loads(project.read_text("utf-8"))
    original = dict(document["source_images"][0])
    ref = "project_artifacts/context/base/reencoded.png"
    with Image.open(construction.path) as image:
        image.save(project.parent / ref)
    digest = sha256((project.parent / ref).read_bytes()).hexdigest()
    assert digest != original["sha256"]
    document["source_images"].append({**original, "id": "second-publication", "path": ref, "sha256": digest})
    if change == "different_pixels":
        Image.new("RGB", (12, 10), "red").save(project.parent / ref)
        document["source_images"][1]["sha256"] = sha256((project.parent / ref).read_bytes()).hexdigest()
    elif change == "hash_mismatch":
        document["source_images"][1]["sha256"] = "0" * 64
    elif change == "stale_binding":
        document["gui_elements"][0]["properties"]["cv_compute_binding"]["source_sha256"] = "sha256:" + digest
    write_json(project, document)
    if change == "same_pixels":
        assert assert_same_recipe(result["baseline"], project, construction)["construction_pixels_verified"]
    else:
        with pytest.raises(ValueError, match="source pixels|published source hash|stale construction"):
            assert_same_recipe(result["baseline"], project, construction)


def test_checkpoint_rejects_artifact_symlink(checkpoint):
    report, output, construction, project, _ = checkpoint
    link = project.parent / "project_artifacts" / "link.png"
    try:
        link.symlink_to(construction.path)
    except OSError:
        pytest.skip("Symlink creation unavailable on this host")
    with pytest.raises(ValueError, match="traverses a link"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_rejects_extra_pixels_and_oracle_closure(checkpoint):
    report, output, construction, project, _ = checkpoint
    extra = project.parent / "project_artifacts" / "holdout.png"
    Image.new("RGB", (12, 10), "red").save(extra)
    with pytest.raises(ValueError, match="pixels beyond construction"):
        prepare_explorer_checkpoint(report, output, construction)
    extra.unlink()
    (extra.parent / "oracle.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="held-out/oracle"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_rejects_unowned_canonical_and_missing_attachment(checkpoint):
    report, output, construction, project, payload = checkpoint
    evidence = payload["results"][0]["evidence"]
    evidence["agent_actions"][-1]["saved_project_path"] = str(project.parent.parent.parent / "outside.json")
    write_json(report, payload)
    with pytest.raises(ValueError, match="session-owned"):
        prepare_explorer_checkpoint(report, output, construction)
    evidence["agent_actions"][-1]["saved_project_path"] = str(project)
    evidence["steps"] = []
    write_json(report, payload)
    with pytest.raises(ValueError, match="attachment evidence"):
        prepare_explorer_checkpoint(report, output, construction)


def test_checkpoint_enforces_finite_closure_budget(checkpoint, monkeypatch):
    from application_test_lab.journeys import explorer_items_checkpoint
    report, output, construction, _, _ = checkpoint
    monkeypatch.setattr(explorer_items_checkpoint, "MAX_CLOSURE_BYTES", 1)
    with pytest.raises(ValueError, match="oversized"):
        prepare_explorer_checkpoint(report, output, construction)
    assert not output.exists()
