"""Independent item/crop evidence and bounded exact-code approval contracts."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from PIL import Image
import pytest

from application_test_lab.catalog import scenario_catalog
from application_test_lab.journeys.explorer_items import TASK
from application_test_lab.journeys.explorer_items_evidence import (
    actual_agent_cv_run, runtime_items, validate_found_items, replay_items, ItemObservationError, ItemReplayError,
)
from application_test_lab.journeys.explorer_items_program import freeze_candidate
from application_test_lab.journeys.explorer_items_review import approve_reviewed_code, REVIEW_FIELDS
from application_test_lab.journeys.delegated_workflow_fixture import FixtureImage, runtime_frame_digest


@pytest.mark.parametrize("gui", [False, True])
def test_validation_launcher_forwards_exact_cv_python_to_candidate(tmp_path, gui):
    """Exercise the real CLI handoff; this fixture contains no CV algorithm."""
    from application_test_lab.journeys import explorer_items_validation

    candidate = tmp_path / "argument witness.py"
    candidate.write_text(
        "import argparse,json\nfrom pathlib import Path\n"
        "p=argparse.ArgumentParser()\n"
        "for name in ('project','cv-python','image','output'): p.add_argument('--'+name, required=True)\n"
        "p.add_argument('--gui', action='store_true')\na=p.parse_args()\n"
        "Path(a.output).write_text(json.dumps(vars(a)), encoding='utf-8')\n",
        encoding="utf-8",
    )
    output, trace = tmp_path / "arguments.json", tmp_path / "trace.json"
    image_path = tmp_path / "source with spaces.png"
    project_path = tmp_path / "project with spaces.json"
    cv_python = str(Path(sys.executable).resolve())
    result = subprocess.run([
        sys.executable, "-I", explorer_items_validation.__file__,
        "--candidate", str(candidate), "--candidate-sha256", sha256(candidate.read_bytes()).hexdigest(),
        "--project", str(project_path),
        "--image", str(image_path), "--output", str(output), "--trace", str(trace),
        "--project-sha256", "unused-transport-fixture", "--cv-python", cv_python,
        *(["--gui"] if gui else []),
    ], capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert result.returncode == 0, result.stderr
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "project": str(project_path), "cv_python": cv_python, "image": str(image_path), "output": str(output), "gui": gui,
    }
    assert json.loads(trace.read_text(encoding="utf-8"))["observations"] == []


def fixture(tmp_path):
    path = tmp_path / "source.png"
    source = Image.new("RGB", (100, 80), (10, 30, 50))
    source.putpixel((30, 30), (100, 200, 90))
    source.save(path)
    return FixtureImage("validation", path, sha256(path.read_bytes()).hexdigest(), 100, 80,
                        {"file_area": (20, 20, 90, 70)})


def outputs(tmp_path):
    frame = fixture(tmp_path)
    root = tmp_path / "results"
    root.mkdir()
    with Image.open(frame.path) as source:
        source.crop((25, 25, 45, 40)).save(root / "item.png")
    supported = [{"kind": "file", "bbox_xyxy": [25, 25, 45, 40]}]
    payload = {"found_items": [{"kind": "file", "box": [25, 25, 20, 15], "crop": "item.png"}]}
    return frame, root, payload, supported


def test_catalog_is_independent_and_prompt_contains_only_contract():
    definition = next(item for item in scenario_catalog() if item.scenario_id == "agent.explorer-items.external")
    assert definition.estimated_seconds == 1200
    assert definition.default_selected is False
    assert not {"stage", "additional_task"} & {field.name for field in definition.parameters}
    assert all(token in TASK for token in ("python_code", "cv.review_pipeline_code", "--image", "--output", "found_items", "--gui"))
    assert "column_headers" not in TASK and "construction.png" not in TASK and "256" not in TASK


def test_crop_evidence_checks_exact_pixels_without_recall_claim(tmp_path):
    frame, root, payload, supported = outputs(tmp_path)
    result = validate_found_items(payload, frame, root, supported)
    assert result["passed"] and result["count"] == 1
    assert result["precision_recall"] == "not_evaluated"


@pytest.mark.parametrize("change,match", [
    (lambda p: p["found_items"][0].update(box=[5, 25, 20, 15]), "main content"),
    (lambda p: p["found_items"][0].update(box=[25.0, 25, 20, 15]), "integer"),
    (lambda p: p["found_items"][0].update(kind="navigation"), "kind"),
    (lambda p: p.update(found_items=[]), "nonempty"),
    (lambda p: p["found_items"].append(deepcopy(p["found_items"][0])), "unique"),
    (lambda p: p["found_items"][0].update(crop="../source.png"), "inside"),
])
def test_invalid_or_outside_cli_items_are_rejected(tmp_path, change, match):
    frame, root, payload, supported = outputs(tmp_path)
    change(payload)
    with pytest.raises(ValueError, match=match):
        validate_found_items(payload, frame, root, supported)


def test_crop_pixel_substitution_and_unbacked_item_rejected(tmp_path):
    frame, root, payload, supported = outputs(tmp_path)
    with pytest.raises(ValueError, match="not backed"):
        validate_found_items(payload, frame, root, [])
    Image.new("RGB", (20, 15), "red").save(root / "item.png")
    with pytest.raises(ValueError, match="pixels differ"):
        validate_found_items(payload, frame, root, supported)


def observation(frame):
    digest = runtime_frame_digest(frame.path)
    frozen = {"project_sha256": "p", "project_id": "project", "bindings": [{"subject_id": "s", "binding_sha256": "b"}]}
    provenance = {"runtime_frame_sha256": digest, "project_id": "project", "subject_id": "s", "input_roi_xyxy": [0, 0, 100, 80]}
    row = {"subject_id": "s", "status": "ok", "project_sha256": "p", "project_id": "project", "binding_sha256": "b",
           "frame_sha256": digest, "frame_size_px": {"w": 100, "h": 80}, "coordinate_mapping": "identity",
           "input_scope": "full_frame", "input_roi_xyxy": [0, 0, 100, 80],
           "source_regions": [{"origin": "detection", "label": "file", "bbox_xyxy": [25, 25, 45, 40],
                               "coordinate_space": "screenshot_raw_px", "provenance": provenance}]}
    return frozen, row


def test_runtime_provenance_and_full_frame_required(tmp_path):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    assert runtime_items([row], frozen, frame) == [{"kind": "file", "bbox_xyxy": [25, 25, 45, 40]}]
    row["input_scope"] = "selection"
    with pytest.raises(ValueError, match="provenance"):
        runtime_items([row], frozen, frame)


def test_unlabeled_and_outside_runtime_candidates_are_not_silently_filtered(tmp_path):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    row["source_regions"][0]["label"] = "text_anchor_region"
    with pytest.raises(ValueError, match="unlabeled"):
        runtime_items([row], frozen, frame)
    row["source_regions"][0].update(label="folder", bbox_xyxy=[10, 25, 40, 45])
    with pytest.raises(ValueError, match="main content"):
        runtime_items([row], frozen, frame)


@pytest.mark.parametrize("status,regions,code", [
    ("ok_empty", [], "empty_runtime_result"),
    ("failed", [], "runtime_status_rejected"),
    ("ok", [], "empty_item_output"),
    ("ok_empty", "keep", "empty_runtime_result"),
])
def test_empty_or_failed_status_is_distinct_from_verified_provenance(tmp_path, status, regions, code):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    row["status"] = status
    if regions != "keep":
        row["source_regions"] = regions
    with pytest.raises(ItemObservationError) as rejected:
        runtime_items([row], frozen, frame)
    assert rejected.value.code == code
    assert rejected.value.details["provenance_verified"] is True
    assert "provenance" not in str(rejected.value)


@pytest.mark.parametrize("field", ["project_sha256", "project_id", "binding_sha256", "frame_sha256",
                                  "frame_size_px", "coordinate_mapping", "input_scope", "input_roi_xyxy"])
def test_provenance_failure_identifies_exact_field_even_for_empty_status(tmp_path, field):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    row.update(status="ok_empty", source_regions=[])
    row[field] = None
    with pytest.raises(ItemObservationError) as rejected:
        runtime_items([row], frozen, frame)
    assert rejected.value.code == "runtime_provenance_mismatch"
    assert rejected.value.details == {"fields": [field]}
    assert field in str(rejected.value)


def test_spatial_provenance_and_missing_or_duplicate_bindings_remain_rejected(tmp_path):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    row["source_regions"][0]["provenance"]["runtime_frame_sha256"] = "foreign-frame"
    with pytest.raises(ItemObservationError) as rejected:
        runtime_items([row], frozen, frame)
    assert rejected.value.details == {"fields": ["source_regions.provenance.runtime_frame_sha256"]}
    frozen, row = observation(frame)
    with pytest.raises(ItemObservationError, match="subject_id") as rejected:
        runtime_items([row, row], frozen, frame)
    assert rejected.value.details["reason"] == "duplicate_subject"
    with pytest.raises(ItemObservationError) as rejected:
        runtime_items([], frozen, frame)
    assert rejected.value.code == "missing_runtime_bindings"


def replay_fixture(tmp_path, monkeypatch, row_transform=lambda row: None):
    frame = fixture(tmp_path)
    frozen, row = observation(frame)
    frozen["project_path"] = str(tmp_path / "owner-project.json")
    row_transform(row)
    calls = []
    def evaluate(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(to_dict=lambda: deepcopy(row))
    monkeypatch.setattr("automation_runtime.project_cv.evaluate_project_cv", evaluate)
    monkeypatch.setattr("screen_selector.selector.persistence.project_location.read_project_document",
                        lambda path: ({}, frozen["project_sha256"]))
    return frame, frozen, row, calls


def test_rejected_replay_keeps_actual_empty_status_and_issues(tmp_path, monkeypatch):
    frame, frozen, row, calls = replay_fixture(tmp_path, monkeypatch,
        lambda row: row.update(status="ok_empty", source_regions=[], issues=[{
            "status": "warning", "code": "runtime_example", "message": "PRIVATE", "source": "PRIVATE"}],
            text="PRIVATE", pixels="PRIVATE", source="PRIVATE", metrics={"private": "PRIVATE"}))
    with pytest.raises(ItemReplayError) as rejected:
        replay_items(frozen, frame, python_executable="selected-cv-python")
    evidence = rejected.value.evidence
    assert evidence["passed"] is False and evidence["role"] == "validation"
    assert evidence["failure"]["code"] == "empty_runtime_result"
    actual = evidence["observations"][0]
    assert actual["status"] == "ok_empty"
    assert actual["issues"] == [{"status": "warning", "code": "runtime_example"}]
    assert actual["source_region_count"] == 0 and actual["issue_count"] == 1
    assert "PRIVATE" not in json.dumps(evidence)
    assert calls[0][1]["python_executable"] == "selected-cv-python"
    assert calls[0][1]["allow_custom_execution"] is True


def test_rejected_replay_keeps_actual_status_without_claiming_mismatched_provenance(tmp_path, monkeypatch):
    frame, frozen, row, _calls = replay_fixture(tmp_path, monkeypatch,
        lambda row: row.update(frame_sha256="foreign", status="ok"))
    with pytest.raises(ItemReplayError) as rejected:
        replay_items(frozen, frame, python_executable="selected")
    evidence = rejected.value.evidence
    assert evidence["passed"] is False
    assert evidence["observations"][0]["status"] == "ok"
    assert evidence["failure"]["code"] == "runtime_provenance_mismatch"
    assert evidence["failure"]["details"] == {"fields": ["frame_sha256"]}


@pytest.mark.parametrize("box,code,details", [
    ([25, 69, 40, 71], "item_outside_content_field", {"violated_sides": ["bottom"]}),
    ([25, 69, 40, 81], "item_outside_frame", {"frame_size_px": [100, 80]}),
])
def test_rejected_candidate_survives_region_sample_truncation(tmp_path, monkeypatch, box, code, details):
    frame, frozen, row, _calls = replay_fixture(tmp_path, monkeypatch)
    template = row["source_regions"][0]
    row["source_regions"] = [{**deepcopy(template), "bbox_xyxy": [25 + index * 2, 25, 26 + index * 2, 40]}
                             for index in range(8)]
    row["source_regions"].append({**deepcopy(template), "bbox_xyxy": box})
    with pytest.raises(ItemReplayError) as rejected:
        replay_items(frozen, frame, python_executable="selected")
    evidence = rejected.value.evidence
    assert evidence["failure"]["code"] == code
    assert evidence["failure"]["details"] == {"bbox_xyxy": box, **details}
    assert len(evidence["observations"][0]["source_regions"]) == 8
    assert evidence["observations"][0]["source_regions_truncated"] is True
    assert "references" not in json.dumps(evidence) and "file_area" not in json.dumps(evidence)


def test_failure_projection_is_finite_and_omits_custom_payloads(tmp_path, monkeypatch):
    from application_test_lab.journeys.explorer_items_evidence import _rejected_replay_evidence
    frame = fixture(tmp_path)
    _frozen, row = observation(frame)
    row.update(issues=[{"status": "界" * 1000, "code": "界" * 1000, "source": "SECRET"}] * 1000,
               source_regions=[deepcopy(row["source_regions"][0])] * 1000, pixels="SECRET", source="SECRET")
    row["source_regions"][0].update(label="界" * 1000, custom_payload="SECRET")
    error = ItemObservationError("Rejected", code="runtime_provenance_mismatch", details={"fields": ["frame_sha256"]})
    evidence = _rejected_replay_evidence(error, [row] * 30, frame)
    encoded = json.dumps(evidence, ensure_ascii=False, allow_nan=False).encode("utf-8")
    assert len(encoded) <= 131_072 and len(evidence["observations"]) <= 20
    assert evidence["observation_count"] == 30 and evidence["observations_truncated"] is True
    assert b"SECRET" not in encoded
    assert evidence["observations"][0]["issue_count"] == 1000
    assert len(evidence["observations"][0]["issues"]) <= 16


def test_replay_preserves_success_and_does_not_wrap_cancellation(tmp_path, monkeypatch):
    frame, frozen, _row, calls = replay_fixture(tmp_path, monkeypatch)
    result = replay_items(frozen, frame, python_executable="selected")
    assert result["passed"] and len(result["items"]) == 1
    def cancel():
        raise RuntimeError("Explorer validation cancelled")
    with pytest.raises(RuntimeError, match="cancelled") as rejected:
        replay_items(frozen, frame, python_executable="selected", checkpoint=cancel)
    assert not isinstance(rejected.value, ItemReplayError) and len(calls) == 1


def test_submitted_cv_job_does_not_count_as_completed_run():
    def record(kind, output):
        return {"action_kind": kind, "event": "action_apply", "status": "applied", "output_payload": output}
    records = [record("cv.run_current", {"job_id": "job"})]
    with pytest.raises(ValueError, match="actually completed"):
        actual_agent_cv_run(records)
    records += [record("cv.run_status", {"job_id": "job", "state": "completed", "runtime_job_id": "runtime", "current_source": True}),
                record("cv.read_run_result", {"job_id": "job", "runtime_job_id": "runtime", "status": "ok"})]
    assert actual_agent_cv_run(records)["runtime_job_id"] == "runtime"


def test_successful_owner_read_proves_completion_without_an_optional_status_poll():
    submitted = {"action_kind": "cv.run_current", "event": "action_apply", "status": "applied",
                 "output_payload": {"job_id": "owned"}}
    read = {"action_kind": "cv.read_run_result", "event": "action_apply", "status": "applied",
            "output_payload": {"job_id": "owned", "runtime_job_id": "native", "status": "ok"}}
    assert actual_agent_cv_run([submitted, read]) == {"job_id": "owned", "runtime_job_id": "native"}
    for changed in ({"job_id": "foreign"}, {"runtime_job_id": ""}, {"status": "failed"}):
        invalid = {**read, "output_payload": {**read["output_payload"], **changed}}
        with pytest.raises(ValueError, match="actually completed"):
            actual_agent_cv_run([submitted, invalid])
    with pytest.raises(ValueError, match="actually completed"):
        actual_agent_cv_run([submitted, {**read, "status": "blocked"}])


def test_candidate_digest_is_frozen_before_validation_release(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = workspace / "program.py"
    source.write_text("# Test-only script identity fixture; no detector\n", encoding="utf-8")
    receipt = {"path": str(source), "workspace": str(workspace), "sha256": sha256(source.read_bytes()).hexdigest()}
    result = freeze_candidate(receipt, tmp_path / "frozen")
    assert result["sha256"] == receipt["sha256"]
    source.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="delivery"):
        freeze_candidate(receipt, tmp_path / "other")


def test_review_command_rejects_nonowned_or_arbitrary_requests():
    wrong = SimpleNamespace(done=False, cancel_requested=False, scenario_id="canvas.coordinates")
    with pytest.raises(ValueError, match="active owned"):
        approve_reviewed_code(wrong, {field: "value" for field in REVIEW_FIELDS})
    owned = SimpleNamespace(done=False, cancel_requested=False, scenario_id="agent.explorer-items.external")
    with pytest.raises(ValueError, match="active owned"):
        approve_reviewed_code(owned, {"evaluate": "anything"})


def test_exact_review_clicks_normal_card_button_and_rejects_replay(tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget, QTabWidget, QVBoxLayout
    from ai_agent.ui.action_card import AgentActionRecordList
    from screen_selector.cv.programmable.contracts import default_params, publish_source
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    tabs = QTabWidget(window)
    actions = AgentActionRecordList()
    tabs.addTab(actions, "Actions")
    layout = QVBoxLayout(window)
    layout.addWidget(tabs)
    params = publish_source(default_params("python_code"), "def process(inputs):\n    return {'image': inputs['image']}\n")
    preview = {"step_id": "step", "source": params["source"], "contract": params["contract"],
               "source_digest": params["source_digest"], "source_contract_digest": params["source_contract_digest"], "revision": 1}
    record = {"id": "card", "action_kind": "cv.review_pipeline_code", "status": "blocked",
              "error_code": "agent.confirmation_required", "metadata": {"preview_payload": preview,
              "action_request": {"request_id": "action", "kind": "cv.review_pipeline_code"}}}
    actions.set_records([record])
    window.views = SimpleNamespace(actions_list=actions, tabs=tabs)
    window._task_state = SimpleNamespace(phase="awaiting_confirmation", task_id="task", pending_action_ids={"action"}, decisions=[])
    window._pending_preview_tokens = {"card": ("owner-token", object())}
    window.is_chat_busy = lambda: False
    execution = SimpleNamespace(done=False, cancel_requested=False, scenario_id="agent.explorer-items.external",
                                delegated_window=window, final_evidence={}, output=tmp_path)
    receipt = {"task_id": "task", "action_id": "action", "step_id": "step",
               "source_digest": params["source_digest"], "source_contract_digest": params["source_contract_digest"]}
    clicks = []
    def approved(row):
        clicks.append(row["id"])
        window._task_state.decisions.append({"action_id": "action", "decision": "approved", "status": "applied"})
        window._task_state.pending_action_ids.clear()
        window._pending_preview_tokens.clear()
    actions.approve_requested.connect(approved)
    window.show()
    app.processEvents()
    try:
        with pytest.raises(ValueError, match="differs"):
            approve_reviewed_code(execution, {**receipt, "source_digest": "0" * 64})
        assert clicks == []
        assert approve_reviewed_code(execution, receipt)["approved"]
        assert clicks == ["card"]
        with pytest.raises(ValueError, match="No current"):
            approve_reviewed_code(execution, receipt)
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_live_endpoint_rejects_review_outside_owned_execution():
    from application_test_lab.session_server import ApplicationTestSessionServer
    replies = []
    fake = SimpleNamespace(is_running=False, _respond=lambda request, result: replies.append((request, result)))
    ApplicationTestSessionServer._dispatch(fake, {"request_id": "request", "command": "approve-reviewed-code", "review": {}})
    assert replies[0][1]["approved"] is False
    assert "active owned" in replies[0][1]["error"]


def test_control_review_forwards_only_exact_receipt_and_waits_for_live_response():
    from application_test_lab.control_server import TestLabControlServer
    from PySide6.QtCore import QObject, Signal
    class Client(QObject):
        response_received = Signal(object)
    calls, replies = [], []
    client = Client()
    fake = SimpleNamespace(_live_requests={}, _live_response_connected=False,
        controller=SimpleNamespace(session=SimpleNamespace(client=client),
            approve_reviewed_code=lambda review: calls.append(review) or "live-request"),
        _respond=lambda identity, result: replies.append((identity, result)))
    fake._live_response = lambda response: TestLabControlServer._live_response(fake, response)
    review = {key: "exact" for key in REVIEW_FIELDS}
    TestLabControlServer._dispatch(fake, {"request_id": "control-request", "command": "approve-reviewed-code", "review": review})
    assert calls == [review] and replies == []
    client.response_received.emit({"request_id": "live-request", "result": {"approved": False, "error": "stale"}})
    assert replies == [("control-request", {"approved": False, "error": "stale"})]
    with pytest.raises(ValueError, match="exact"):
        TestLabControlServer._dispatch(fake, {"request_id": "other", "command": "approve-reviewed-code", "review": {**review, "eval": "anything"}})
