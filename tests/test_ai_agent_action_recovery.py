from __future__ import annotations

from ai_agent.chat.workspace_store import (
    recoverable_workspace_action_records,
    resolve_workspace_action_records,
)


def _proposed(action_id="action_1"):
    return {
        "id": action_id,
        "action_kind": "canvas.rename_selected_element",
        "status": "blocked",
        "error_code": "agent.confirmation_required",
        "metadata": {
            "phase": "proposed_action",
            "requires_confirmation": True,
            "action_request": {
                "kind": "canvas.rename_selected_element",
                "input_payload": {"target_id": "a", "new_name": "B"},
                "request_id": "request_1",
            },
        },
    }


def test_unresolved_confirmation_action_is_recoverable_without_auto_apply():
    rows = recoverable_workspace_action_records([_proposed()])

    assert len(rows) == 1
    assert rows[0]["metadata"]["recovered_after_restart"] is True
    assert rows[0]["metadata"]["action_request"]["input_payload"]["new_name"] == "B"


def test_approval_resolves_original_proposed_action():
    approval = {
        "id": "approval_1",
        "status": "approved",
        "metadata": {
            "phase": "approval",
            "source_action_record_id": "action_1",
        },
    }

    resolved = resolve_workspace_action_records([_proposed(), approval])

    assert resolved[0]["metadata"]["resolved_by_action_record_id"] == "approval_1"
    assert recoverable_workspace_action_records([_proposed(), approval]) == []


def test_rejection_resolves_original_proposed_action():
    rejection = {
        "id": "rejection_1",
        "status": "rejected",
        "metadata": {
            "phase": "approval",
            "source_action_record_id": "action_1",
        },
    }

    assert recoverable_workspace_action_records([_proposed(), rejection]) == []


def test_invalid_recovery_payload_is_not_recovered():
    row = _proposed()
    row["metadata"]["action_request"]["input_payload"] = "not-an-object"

    assert recoverable_workspace_action_records([row]) == []


def test_unrelated_result_does_not_resolve_action():
    unrelated = {
        "id": "result_other",
        "status": "applied",
        "metadata": {
            "phase": "apply",
            "source_action_record_id": "another_action",
        },
    }

    assert len(recoverable_workspace_action_records([_proposed(), unrelated])) == 1
