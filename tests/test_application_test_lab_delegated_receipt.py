"""Local owner receipt admission must not interpret privacy-redacted paths."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.delegated_workflow import _trusted_saved_project_receipt
from application_test_lab.journeys.delegated_workflow_fixture import freeze_saved_cv_bindings


def _saved(tmp_path):
    root = tmp_path / "task-output"
    root.mkdir()
    project = root / "project.json"
    payload = {"json_role": "canonical_project", "project_info": {"project_id": "task-project"}, "gui_elements": []}
    project.write_text(json.dumps(payload), encoding="utf-8")
    receipt = {"receipt_id": "d" * 32, "canonical_path": str(project), "canonical_sha256": "sha256:" + sha256(project.read_bytes()).hexdigest(),
               "project_id": "task-project", "generation_id": "generation-1", "manifest_sha256": "sha256:" + "c" * 64}
    decision = {"action_id": "save-action", "kind": "project.save_current", "decision": "approved",
                "status": "applied", "output": {"saved_receipt": receipt}}
    grant = SimpleNamespace(task_id="current-task", revoked_reason="", project_path=str(project), output_root=str(root),
                            receipts={"save-action": {"kind": "project.save_current", "status": "applied"}})
    window = SimpleNamespace(_task_state=SimpleNamespace(task_id="current-task", decisions=[decision]),
                             _delegated_execution=SimpleNamespace(grant=grant),
                             context=SimpleNamespace(project_path=str(project)))
    canvas = SimpleNamespace(current_project_file_path=str(project))
    persisted = {**receipt, "canonical_path": "[REDACTED_ABSOLUTE_PATH:project.json]"}
    events = [{"request_id": "save-action", "event": "action_apply", "action_kind": "project.save_current",
               "status": "applied", "output_payload": {"saved_project_path": persisted["canonical_path"], "saved_receipt": persisted}}]
    return window, canvas, events, project


def test_redacted_history_correlates_to_local_host_receipt_without_changing_model_or_ui_data(tmp_path):
    window, canvas, events, project = _saved(tmp_path)
    before = deepcopy(events)
    result = _trusted_saved_project_receipt(window, canvas, events)
    assert result["action_id"] == "save-action"
    assert Path(result["saved_project_path"]) == project
    assert result["saved_receipt"]["canonical_sha256"] == "sha256:" + sha256(project.read_bytes()).hexdigest()
    assert result["report_receipt"]["canonical_path"].startswith("[REDACTED_ABSOLUTE_PATH:")
    assert events == before
    result["saved_receipt"]["canonical_path"] = "modified by report consumer"
    assert window._task_state.decisions[0]["output"]["saved_receipt"]["canonical_path"] == str(project)


@pytest.mark.parametrize("invalid", ["other_task", "revoked", "other_action", "failed_grant", "wrong_owner_kind",
                                     "preview_owner", "foreign_owner_id", "duplicate_owner", "redacted_local_path",
                                     "foreign_context", "foreign_canvas", "foreign_grant_path", "outside_scope"])
def test_receipt_admission_rejects_foreign_or_unapplied_authority(tmp_path, invalid):
    window, canvas, events, project = _saved(tmp_path)
    grant = window._delegated_execution.grant
    decision = window._task_state.decisions[0]
    if invalid == "other_task":
        grant.task_id = "old-task"
    elif invalid == "revoked":
        grant.revoked_reason = "user_cancelled"
    elif invalid == "other_action":
        decision["action_id"] = "foreign-action"
    elif invalid == "failed_grant":
        grant.receipts["save-action"]["status"] = "blocked"
    elif invalid == "wrong_owner_kind":
        events[0]["action_kind"] = "project.handoff_to_code"
    elif invalid == "preview_owner":
        events[0]["event"] = "action_preview"
    elif invalid == "foreign_owner_id":
        events[0]["request_id"] = "old-save"
    elif invalid == "duplicate_owner":
        events.append(deepcopy(events[0]))
    elif invalid == "redacted_local_path":
        decision["output"]["saved_receipt"]["canonical_path"] = events[0]["output_payload"]["saved_project_path"]
    elif invalid == "foreign_context":
        window.context.project_path = str(project.parent / "other.json")
    elif invalid == "foreign_canvas":
        canvas.current_project_file_path = str(project.parent / "other.json")
    elif invalid == "foreign_grant_path":
        grant.project_path = str(project.parent / "other.json")
    elif invalid == "outside_scope":
        grant.output_root = str(tmp_path / "other-task-output")
    with pytest.raises(ValueError):
        _trusted_saved_project_receipt(window, canvas, events)


@pytest.mark.parametrize("field", ["receipt_id", "project_id", "canonical_sha256", "generation_id", "manifest_sha256"])
def test_receipt_immutable_identifiers_must_match_the_exact_owner_event(tmp_path, field):
    window, canvas, events, _project = _saved(tmp_path)
    events[0]["output_payload"]["saved_receipt"][field] = "different"
    with pytest.raises(ValueError, match="applied owner identity"):
        _trusted_saved_project_receipt(window, canvas, events)


@pytest.mark.parametrize("invalid", ["bare_digest", "wrong_digest", "wrong_project", "wrong_role", "changed_bytes"])
def test_receipt_requires_exact_canonical_bytes_and_current_digest_contract(tmp_path, invalid):
    window, canvas, events, project = _saved(tmp_path)
    local = window._task_state.decisions[0]["output"]["saved_receipt"]
    persisted = events[0]["output_payload"]["saved_receipt"]
    if invalid == "bare_digest":
        local["canonical_sha256"] = persisted["canonical_sha256"] = local["canonical_sha256"][7:]
    elif invalid == "wrong_digest":
        local["canonical_sha256"] = persisted["canonical_sha256"] = "sha256:" + "a" * 64
    elif invalid == "wrong_project":
        local["project_id"] = persisted["project_id"] = "foreign-project"
    elif invalid == "wrong_role":
        payload = json.loads(project.read_text(encoding="utf-8"))
        payload["json_role"] = "result_project"
        project.write_text(json.dumps(payload), encoding="utf-8")
        local["canonical_sha256"] = persisted["canonical_sha256"] = "sha256:" + sha256(project.read_bytes()).hexdigest()
    elif invalid == "changed_bytes":
        project.write_text(project.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        _trusted_saved_project_receipt(window, canvas, events)


def test_receipt_resolution_does_not_turn_a_project_without_cv_bindings_into_success(tmp_path):
    window, canvas, events, _project = _saved(tmp_path)
    trusted = _trusted_saved_project_receipt(window, canvas, events)
    with pytest.raises(ValueError, match="stable bindings"):
        freeze_saved_cv_bindings(trusted["saved_project_path"], tmp_path)
