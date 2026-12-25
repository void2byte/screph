"""Fixture and evidence contracts for the opt-in real-model delegated journey."""

from hashlib import sha256
import json

from PySide6.QtGui import QImage
import pytest

from application_test_lab.catalog import scenario_catalog
from application_test_lab.journeys.delegated_workflow import (
    _cv_owner_details, _delegated_at_boundary, _has_code_contract, _job_observations, _matching_code_observation, _run_frozen_candidate,
    _stage_statuses, _task_text, _validation_regions,
)


def test_cv_owner_failure_diagnostics_preserve_bounded_redacted_message():
    message = "Choose a CV method or pipeline before running [REDACTED_PATH] " + "x" * 600
    rows = [{"action_kind": "cv.inspect_workflow", "event": "action_apply", "status": "blocked",
             "error_code": "agent.cv.workflow_unavailable", "message": message,
             "output_payload": {"large": "x" * 70_000}}]
    details = _cv_owner_details(rows)
    assert details[0]["message"] == message[:512]
    assert details[0]["omitted_large_payload"] is True
    assert details[0]["error_code"] == "agent.cv.workflow_unavailable"
from application_test_lab.journeys.delegated_workflow_fixture import (
    FORMAT, REGIONS, evaluate_cv_transfer, evaluate_semantic_regions, freeze_saved_cv_bindings,
    materialize_delegated_fixture, release_validation_fixture, run_frozen_cv_bindings,
    runtime_frame_digest, runtime_semantic_regions,
)


def _fixture(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    rows = []
    for role, width in (("construction", 400), ("validation", 320)):
        path = source / f"{role}.png"
        image = QImage(width, 200, QImage.Format.Format_RGB32)
        image.fill(0xFFEEEEEE)
        assert image.save(str(path))
        refs = {
            "navigation": [0, 45, 80 if role == "construction" else 100, 195],
            "address": [80, 10, width - 100, 35],
            "search": [width - 95, 10, width - 5, 35],
            "file_area": [85 if role == "construction" else 105, 85, width - 5, 195],
            "column_headers": [85 if role == "construction" else 105, 55, width - 5, 85],
        }
        rows.append({"role": role, "file": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
                     "width": width, "height": 200, "references": refs})
    (source / "manifest.json").write_text(json.dumps({"format": FORMAT, "images": rows}), encoding="utf-8")
    return source


def test_fixture_is_copied_with_integrity_and_private_references(tmp_path):
    source = _fixture(tmp_path)
    images = materialize_delegated_fixture(str(source), tmp_path / "run")
    assert set(images) == {"construction", "validation"}
    assert images["construction"].path.is_relative_to(tmp_path / "run")
    assert not images["validation"].path.is_relative_to(tmp_path / "run")
    assert all(sha256(image.path.read_bytes()).hexdigest() == image.sha256 for image in images.values())
    assert set(images["construction"].references) == set(REGIONS)
    # The model instruction includes semantic names, but no reference coordinates.
    assert "[0," not in _task_text("markup") and "navigation" in _task_text("markup")


def test_changed_image_digest_fails_before_model_dispatch(tmp_path):
    source = _fixture(tmp_path)
    (source / "validation.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest changed"):
        materialize_delegated_fixture(str(source), tmp_path / "run")


def test_validation_pixels_are_released_only_after_model_result_is_frozen(tmp_path):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    construction, validation = images["construction"], images["validation"]
    authored = dict(construction.references)
    assert evaluate_semantic_regions(authored, construction)["passed"]
    assert not (tmp_path / "run" / "fixtures" / "validation.png").exists()
    released = release_validation_fixture(validation, tmp_path / "run")
    assert released.path.is_relative_to(tmp_path / "run")
    assert sha256(released.path.read_bytes()).hexdigest() == validation.sha256
    with pytest.raises(ValueError, match="more than once"):
        release_validation_fixture(validation, tmp_path / "run")


def test_validation_copy_is_verified_before_release(tmp_path, monkeypatch):
    from application_test_lab.journeys import delegated_workflow_fixture as fixture

    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    monkeypatch.setattr(fixture.shutil, "copy2", lambda _source, target: target.write_bytes(b"changed"))
    with pytest.raises(ValueError, match="while being copied"):
        release_validation_fixture(images["validation"], tmp_path / "run")


def test_stage_evidence_requires_real_applied_owner_actions():
    actions = [{"kind": "canvas.create_regions", "status": "preview"},
               {"kind": "project.save_current", "status": "applied"}]
    assert _stage_statuses("code", actions, markup_passed=True) == {
        "inspect": "passed", "markup": "failed", "cv": "blocked", "project": "blocked", "code": "blocked",
    }


def test_lab_waits_through_queued_delegated_apply_until_a_real_user_boundary():
    from types import SimpleNamespace

    window = SimpleNamespace(is_chat_busy=lambda: False, _pending_chat_turns=[],
                             _task_state=SimpleNamespace(phase="awaiting_confirmation"),
                             _task_interaction=SimpleNamespace(pending=False),
                             _delegated_execution=SimpleNamespace(grant=SimpleNamespace(revoked_reason="")))
    assert not _delegated_at_boundary(window)
    window._task_interaction.pending = True
    assert _delegated_at_boundary(window)
    window._task_interaction.pending = False
    window._delegated_execution.grant.revoked_reason = "outside_scope"
    assert _delegated_at_boundary(window)
    window._delegated_execution.grant = None
    assert _delegated_at_boundary(window)
    window._task_state.phase = "awaiting_job"
    assert not _delegated_at_boundary(window)
    window._task_state.phase = "completed"
    assert _delegated_at_boundary(window)


def test_cv_stage_needs_independent_transfer_even_after_published_owner_run():
    actions = [{"kind": kind, "status": "applied"} for kind in (
        "canvas.create_regions", "cv.create_pipeline_draft", "cv.run_current", "cv.read_run_result")]
    assert _stage_statuses("cv", actions, markup_passed=True)["cv"] == "blocked"
    actions[2]["job_id"] = actions[3]["job_id"] = "j1"
    assert _stage_statuses("cv", actions, markup_passed=True)["cv"] == "blocked"
    assert _stage_statuses("cv", actions, markup_passed=True,
                           cv_transfer_passed=True)["cv"] == "passed"


def test_host_job_observation_is_recorded_separately_from_model_tool_calls():
    decisions = [
        {"decision": "approved", "kind": "project.handoff_to_code", "output": {"delivery_id": "d1"}},
        {"decision": "job_observed", "kind": "project.handoff_status",
         "output": {"delivery_id": "d1", "observed_state": "terminal",
                    "result_observed": True, "completion_status": "completed",
                    "runnable_candidate": {"sha256": "a" * 64}}},
    ]
    assert _job_observations(decisions) == [{
        "source": "task_job_observation", "kind": "project.handoff_status",
        "correlation": {},
        "observed_state": "terminal", "result_observed": True,
        "completion_status": "completed", "task_objective": "",
        "native_execution": {},
        "runnable_candidate": {"sha256": "a" * 64}, "delivery_id": "d1", "job_id": "", "state": "",
    }]


def test_generated_result_parser_rejects_duplicate_or_out_of_bounds_regions():
    payload = {"regions": [{"name": "navigation", "box": [0, 0, 25, 30]}], "texts": ["sample"]}
    assert _validation_regions(payload, width=100, height=50)["navigation"] == (0, 0, 25, 30)
    with pytest.raises(ValueError, match="duplicate"):
        _validation_regions({**payload, "regions": payload["regions"] * 2}, width=100, height=50)
    with pytest.raises(ValueError, match="outside"):
        _validation_regions({**payload, "regions": [{"name": "navigation", "box": [90, 0, 25, 30]}]},
                            width=100, height=50)


def test_code_candidate_is_executable_only_with_model_authored_finite_contract():
    assert _has_code_contract(_task_text("code"))
    extra = "Покажи найденные компоненты и собери имена файлов."
    extended = _task_text("code", extra)
    assert extended.startswith(_task_text("code")) and extended.endswith(extra)
    assert _has_code_contract(extended)
    assert _task_text("code", "   ") == _task_text("code")
    assert not _has_code_contract("Implement a detector and save main.py")


def test_delegated_scenario_is_opt_in_and_has_finite_stages():
    definition = next(row for row in scenario_catalog() if row.scenario_id == "agent.delegated-workflow.external")
    assert not definition.default_selected
    parameters = {row.name: row for row in definition.parameters}
    assert parameters["fixture_directory"].default == ""
    assert parameters["stage"].choices == ("inspect", "markup", "cv", "project", "code")
    assert "max_model_calls" not in parameters
    assert parameters["additional_task"].default == ""
    with pytest.raises(ValueError):
        parameters["additional_task"].validate("x" * 2001)
    assert _task_text("code", "x" * 2000).endswith("x" * 2000)


def _saved_project(tmp_path):
    binding = {"format": "screph.cv-compute-binding.v1", "mode": "Line-Rect-Layout",
               "ui_mode": "single_method", "cv_mode": "general", "params": {},
               "pipeline": {}, "graph": {}, "full_image": True,
               "source_ref": "construction.png", "source_sha256": "a" * 64,
               "presentation_id": "", "presentation_recipe_hash": ""}
    payload = {"json_role": "canonical_project", "project_info": {"project_id": "test-project"},
               "gui_elements": [{"id": name, "uuid_val": name + "-uuid", "name": name,
                                 "properties": {"cv_compute_binding": binding}} for name in REGIONS]}
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _observations(image, frozen):
    digest = runtime_frame_digest(image.path)
    rows = []
    for binding in frozen["bindings"]:
        provenance = {"runtime_frame_sha256": digest, "project_id": frozen["project_id"],
                      "subject_id": binding["subject_id"], "input_roi_xyxy": [0, 0, image.width, image.height]}
        rows.append({"status": "ok", "subject_id": binding["subject_id"],
                     "project_id": frozen["project_id"], "project_sha256": frozen["project_sha256"],
                     "binding_sha256": binding["binding_sha256"], "frame_sha256": digest,
                     "frame_size_px": {"w": image.width, "h": image.height},
                     "coordinate_mapping": "identity", "input_scope": "full_frame",
                     "input_roi_xyxy": [0, 0, image.width, image.height],
                     "source_regions": [{"origin": "element", "bbox_xyxy": list(image.references[binding["name"]]),
                                         "coordinate_space": "screenshot_raw_px", "provenance": provenance}]})
    return rows


def test_saved_cv_snapshot_is_exact_and_retained_if_the_author_project_changes(tmp_path):
    project = _saved_project(tmp_path)
    frozen = freeze_saved_cv_bindings(str(project), tmp_path)
    original = project.read_bytes()
    project.write_text("changed", encoding="utf-8")
    from pathlib import Path
    assert Path(frozen["project_path"]).read_bytes() == original
    assert frozen["project_sha256"] == sha256(original).hexdigest()
    assert len(frozen["bindings"]) == 5
    assert {row["name"] for row in frozen["bindings"]} == set(REGIONS)


@pytest.mark.parametrize("invalid", ["mask_extent", "projected_roi", "stale_frame", "wrong_binding", "text_anchor"])
def test_cv_evaluator_rejects_false_boundary_evidence(tmp_path, invalid):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    image = images["construction"]
    frozen = freeze_saved_cv_bindings(str(_saved_project(tmp_path)))
    observations = _observations(image, frozen)
    assert runtime_semantic_regions(observations, frozen, width=image.width, height=image.height,
                                    frame_sha256=runtime_frame_digest(image.path))["passed"]
    row = observations[0]
    if invalid == "mask_extent":
        row["source_regions"][0]["origin"] = "mask_extent"
    elif invalid == "projected_roi":
        row["input_scope"] = "projected_authoring_roi"
    elif invalid == "stale_frame":
        row["source_regions"][0]["provenance"]["runtime_frame_sha256"] = "old"
    elif invalid == "wrong_binding":
        row["binding_sha256"] = "other"
    elif invalid == "text_anchor":
        row["source_regions"][0]["label"] = "text_anchor_region"
    result = runtime_semantic_regions(observations, frozen, width=image.width, height=image.height,
                                      frame_sha256=runtime_frame_digest(image.path))
    assert not result["passed"]
    assert "navigation" not in result["regions"]


def test_cv_evaluator_does_not_choose_the_oracle_nearest_of_ambiguous_outputs(tmp_path):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    image = images["construction"]
    frozen = freeze_saved_cv_bindings(str(_saved_project(tmp_path)))
    observations = _observations(image, frozen)
    import copy
    other = copy.deepcopy(observations[0]["source_regions"][0])
    other["bbox_xyxy"] = [5, 10, 25, 40]
    observations[0]["source_regions"].append(other)
    result = runtime_semantic_regions(observations, frozen, width=image.width, height=image.height,
                                      frame_sha256=runtime_frame_digest(image.path))
    assert not result["passed"] and "navigation" not in result["regions"]
    for candidate in observations[0]["source_regions"]:
        candidate["name"] = "navigation"
    result = runtime_semantic_regions(observations, frozen, width=image.width, height=image.height,
                                      frame_sha256=runtime_frame_digest(image.path))
    assert not result["passed"] and result["issues"][0]["code"] == "ambiguous_semantic_boundary"


def test_frozen_cv_runs_same_bindings_on_both_frames_and_keeps_independent_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    frozen = freeze_saved_cv_bindings(str(_saved_project(tmp_path)), tmp_path)
    validation = release_validation_fixture(images["validation"], tmp_path / "run")
    calls = []

    def evaluate(project_path, subject, frame, *, checkpoint=None):
        image = images["construction"] if str(frame) == str(images["construction"].path) else validation
        calls.append((project_path, subject, frame))
        observation = next(row for row in _observations(image, frozen) if row["subject_id"] == subject)
        return SimpleNamespace(to_dict=lambda: observation)

    monkeypatch.setattr("automation_runtime.project_cv.evaluate_project_cv", evaluate)
    first, second = [run_frozen_cv_bindings(frozen, image) for image in (images["construction"], validation)]
    transfer = evaluate_cv_transfer(first, second, (400, 200), (320, 200))
    assert transfer["passed"]
    assert len(calls) == 10
    assert {row[0] for row in calls} == {frozen["project_path"]}
    assert first["semantic_evaluation"]["role"] == "construction"
    assert second["semantic_evaluation"]["role"] == "validation"


def test_static_or_scaled_rectangle_sets_are_not_cv_transfer():
    boxes = {name: (10, 20, 30, 40) for name in REGIONS}
    first = {"passed": True, "candidate_evaluation": {"regions": boxes}}
    second = {"passed": True, "candidate_evaluation": {"regions": boxes}}
    assert evaluate_cv_transfer(first, second, (100, 100), (200, 200))["static_rectangles"]
    second["candidate_evaluation"]["regions"] = {name: tuple(value * 2 for value in box) for name, box in boxes.items()}
    result = evaluate_cv_transfer(first, second, (100, 100), (200, 200))
    assert result["scaled_rectangles"] and not result["passed"]


def test_perturbed_scaled_rectangles_cannot_pass_cv_qualification(tmp_path):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    construction, validation = images["construction"], images["validation"]
    scaled = {name: tuple(value * (.8 if index % 2 == 0 else 1) for index, value in enumerate(box))
              for name, box in construction.references.items()}
    scaled["navigation"] = (4, *scaled["navigation"][1:])
    # This used to pass both coarse markup and the all-or-nothing scaling check.
    assert evaluate_semantic_regions(scaled, validation)["passed"]
    strict = evaluate_semantic_regions(scaled, validation, strict_boundaries=True)
    first = {"passed": True, "candidate_evaluation": {"regions": construction.references}}
    second = {"passed": strict["passed"], "candidate_evaluation": {"regions": scaled}}
    transfer = evaluate_cv_transfer(first, second, (400, 200), (320, 200))
    assert not transfer["scaled_rectangles"] and not transfer["passed"]
    assert not strict["boundaries"]["navigation"]["passed"]


@pytest.mark.parametrize("inset", [4, 20])
def test_cv_checks_each_boundary_even_when_iou_is_acceptable(tmp_path, inset):
    image = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")["validation"]
    candidates = dict(image.references)
    x1, y1, x2, y2 = candidates["navigation"]
    candidates["navigation"] = (x1 + inset, y1, x2 - inset, y2)
    assert evaluate_semantic_regions(candidates, image)["passed"]
    result = evaluate_semantic_regions(candidates, image, strict_boundaries=True)
    assert not result["passed"]
    assert result["boundaries"]["navigation"]["errors_xyxy"] == [inset, 0, inset, 0]


def _code_receipts():
    trusted = {"receipt_id": "c" * 32, "canonical_path": "C:/task/project.json", "canonical_sha256": "sha256:" + "a" * 64,
               "project_id": "project", "generation_id": "g1", "manifest_sha256": "sha256:" + "b" * 64}
    report = {**trusted, "canonical_path": "[REDACTED_ABSOLUTE_PATH:project.json]"}
    return trusted, report


@pytest.mark.parametrize("mismatch", [None, "canonical_path", "receipt_id", "canonical_sha256", "project_id", "generation_id", "manifest_sha256", "dispatch_token"])
def test_async_code_result_requires_the_original_dispatch_and_exact_local_save_receipt(mismatch):
    trusted, report = _code_receipts()
    handoff = {"kind": "project.handoff_to_code", "status": "applied",
               "dispatch_token": "dispatch", "saved_receipt": report}
    job = {"kind": "project.handoff_status", "delivery_id": "delivery", "runnable_candidate": {"path": "main.py"},
           "correlation": {"dispatch_token": "dispatch", "saved_receipt": dict(trusted)}}
    if mismatch == "dispatch_token":
        job["correlation"][mismatch] = "unrelated"
    elif mismatch is not None:
        job["correlation"]["saved_receipt"][mismatch] = "C:/other-task/project.json" if mismatch == "canonical_path" else "different"
    result = _matching_code_observation([handoff], [job], trusted_receipt=trusted, report_receipt=report)
    assert result is (job if mismatch in (None, "canonical_path") else None)


@pytest.mark.parametrize("mismatch", ["receipt_id", "canonical_sha256", "project_id", "generation_id", "manifest_sha256", "status"])
def test_async_code_result_requires_the_exact_applied_redacted_handoff_receipt(mismatch):
    trusted, report = _code_receipts()
    handoff = {"kind": "project.handoff_to_code", "status": "applied",
               "dispatch_token": "dispatch", "saved_receipt": dict(report)}
    job = {"kind": "project.handoff_status", "delivery_id": "delivery", "runnable_candidate": {"path": "main.py"},
           "correlation": {"dispatch_token": "dispatch", "saved_receipt": trusted}}
    if mismatch == "status":
        handoff[mismatch] = "blocked"
    else:
        handoff["saved_receipt"][mismatch] = "different"
    assert _matching_code_observation([handoff], [job], trusted_receipt=trusted, report_receipt=report) is None


@pytest.mark.parametrize("delivery_id", ["scoped-delivery", "foreign-delivery"])
def test_direct_code_result_requires_delivery_from_the_exact_saved_handoff(delivery_id):
    trusted, report = _code_receipts()
    handoff = {"kind": "project.handoff_to_code", "status": "applied",
               "delivery_id": "scoped-delivery", "saved_receipt": report}
    status = {"kind": "project.handoff_status", "delivery_id": delivery_id, "runnable_candidate": {"path": "main.py"}}
    result = _matching_code_observation([handoff, status], [], trusted_receipt=trusted, report_receipt=report)
    assert result is (status if delivery_id == "scoped-delivery" else None)


def test_code_observation_does_not_admit_an_old_path_only_receipt():
    trusted, report = _code_receipts()
    old_receipt = {key: value for key, value in report.items() if key != "receipt_id"}
    handoff = {"kind": "project.handoff_to_code", "status": "applied",
               "delivery_id": "delivery", "saved_receipt": old_receipt}
    status = {"kind": "project.handoff_status", "delivery_id": "delivery", "runnable_candidate": {"path": "main.py"}}
    assert _matching_code_observation([handoff, status], [], trusted_receipt=trusted, report_receipt=report) is None


def test_code_trace_captures_runtime_before_candidate_mutates_returned_observation(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from application_test_lab.journeys import delegated_code_validation as wrapper
    import automation_runtime
    import automation_runtime.project_cv as runtime

    project = _saved_project(tmp_path)
    project_digest = sha256(project.read_bytes()).hexdigest()
    candidate = tmp_path / "candidate.py"
    candidate.write_text("pass", encoding="utf-8")
    trace = tmp_path / "trace.json"
    owner = {"status": "ok", "subject_id": "navigation", "source_regions": [{"bbox_xyxy": [10, 20, 30, 40]}]}
    monkeypatch.setattr(runtime, "evaluate_project_cv", lambda *_args, **_kwargs: SimpleNamespace(to_dict=lambda: owner))
    # Restore the facade even though the wrapper assigns it directly.
    monkeypatch.setattr(automation_runtime, "evaluate_project_cv", automation_runtime.evaluate_project_cv)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["wrapper", "--candidate", str(candidate),
                                     "--candidate-sha256", sha256(candidate.read_bytes()).hexdigest(),
                                     "--image", "input.png", "--output", "output.json", "--trace", str(trace),
                                     "--project-sha256", project_digest])

    def candidate_main(_path, *, run_name):
        assert run_name == "__main__"
        assert sys.argv[1:] == ["--image", "input.png", "--output", "output.json"]
        result = automation_runtime.evaluate_project_cv(project, "navigation", "input.png")
        result.to_dict()["source_regions"][0]["bbox_xyxy"][0] = 999

    monkeypatch.setattr(wrapper.runpy, "run_path", candidate_main)
    wrapper.main()
    saved = json.loads(trace.read_text(encoding="utf-8"))
    assert saved["observations"][0]["source_regions"][0]["bbox_xyxy"] == [10, 20, 30, 40]


def test_code_cannot_pass_with_static_json_even_when_it_matches_the_hidden_oracle(tmp_path):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    validation = release_validation_fixture(images["validation"], tmp_path / "run")
    project = _saved_project(tmp_path)
    frozen = freeze_saved_cv_bindings(str(project))
    payload = {"regions": [{"name": name, "box": [box[0], box[1], box[2] - box[0], box[3] - box[1]]}
                           for name, box in validation.references.items()], "texts": []}
    candidate = tmp_path / "candidate.py"
    candidate.write_text("import json, sys\nfrom pathlib import Path\n"
                         "Path(sys.argv[sys.argv.index('--output') + 1]).write_text(json.dumps(" + repr(payload) + "), encoding='utf-8')\n",
                         encoding="utf-8")
    descriptor = {"path": str(candidate), "workspace": str(tmp_path), "sha256": sha256(candidate.read_bytes()).hexdigest()}
    result = _run_frozen_candidate(descriptor, validation, tmp_path / "run", frozen)
    assert result["exit_code"] == 0
    assert result["status"] == "failed"
    assert not result["runtime_evaluation"]["all_bindings_called"]


@pytest.mark.parametrize("when", ["before", "during"])
def test_code_cannot_replace_validation_pixels(tmp_path, monkeypatch, when):
    images = materialize_delegated_fixture(str(_fixture(tmp_path)), tmp_path / "run")
    validation = release_validation_fixture(images["validation"], tmp_path / "run")
    frozen = freeze_saved_cv_bindings(str(_saved_project(tmp_path)))
    candidate = tmp_path / "candidate.py"
    candidate.write_text("import sys\nfrom pathlib import Path\n"
                         "Path(sys.argv[sys.argv.index('--image') + 1]).write_bytes(b'changed')\n", encoding="utf-8")
    descriptor = {"path": str(candidate), "workspace": str(tmp_path), "sha256": sha256(candidate.read_bytes()).hexdigest()}
    if when == "before":
        validation.path.write_bytes(b"changed")

        def no_launch(*_args, **_kwargs):
            pytest.fail("Changed fixture must fail before launching generated code")

        monkeypatch.setattr("application_test_lab.journeys.delegated_workflow.subprocess.Popen", no_launch)
        with pytest.raises(ValueError, match="Fixture image changed"):
            _run_frozen_candidate(descriptor, validation, tmp_path / "run", frozen)
    else:
        result = _run_frozen_candidate(descriptor, validation, tmp_path / "run", frozen)
        assert result["exit_code"] == 0
        assert result["status"] == "failed"
        assert result["reason"] == "Validation image changed during Code execution"
