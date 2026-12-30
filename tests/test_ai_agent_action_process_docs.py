from __future__ import annotations

import hashlib
import json

from ai_agent.contracts import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AgentContextSnapshot,
)
from ai_agent.history import AgentHistoryStore


def _store(tmp_path) -> AgentHistoryStore:
    return AgentHistoryStore(
        history_path=tmp_path / "history.jsonl",
        sessions_root=tmp_path / "sessions",
        mirror_project_history=False,
        auto_save_turn_docs=True,
    )


def test_applied_action_preserves_fields_and_records_only_preview_token_digest(tmp_path):
    store = _store(tmp_path)
    token = "preview-token-must-not-be-written"
    payload = {"query_ref": "query-1", "mode": "replace", "text": "Login api_key=example"}
    request = ActionRequest(
        kind="canvas.rename_elements",
        input_payload=payload,
        preview_token=token,
        context=AgentContextSnapshot(
            source="selector",
            competence="canvas",
            subject_id="node_1",
            session_id="selector_session",
        ),
        confirmed=True,
        request_id="rename_1",
    )
    result = ActionResult(
        status=ActionStatus.APPLIED,
        kind=request.kind,
        competence="canvas",
        message="Element renamed.",
        output_payload={"element_id": "node_1"},
    )

    store.append_action(phase="apply", request=request, result=result)

    turns_root = tmp_path / "sessions" / "selector_session" / "turns"
    turn_dirs = list(turns_root.glob("action_*"))
    assert len(turn_dirs) == 1
    turn_dir = turn_dirs[0]
    assert "rename_1" not in turn_dir.name
    assert (turn_dir / "turn.json").exists()
    assert (turn_dir / "turn.md").exists()
    assert (turn_dir / "execution_log.jsonl").exists()
    plan = json.loads((turn_dir / "action_plan.json").read_text(encoding="utf-8"))
    assert plan["request"]["input_payload"] == payload
    digest = "sha256:" + hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert plan["request"]["preview_token_digest"] == digest
    event = json.loads(store.history_path.read_text(encoding="utf-8"))
    assert event["preview_token_digest"] == digest
    assert event["input_payload"] == payload
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert token.encode("utf-8") not in path.read_bytes(), path
    assert plan["result"]["status"] == "applied"
    turn = json.loads((turn_dir / "turn.json").read_text(encoding="utf-8"))
    assert turn["metadata"]["request_id"] == "rename_1"
    assert turn["metadata"]["phase"] == "apply"


def test_preview_does_not_write_completed_action_turn(tmp_path):
    store = _store(tmp_path)
    request = ActionRequest(
        kind="canvas.rename_elements",
        input_payload={"query_ref": "query-1", "mode": "replace", "text": "Login"},
        context=AgentContextSnapshot(source="selector", session_id="preview_session"),
        request_id="preview_1",
    )
    result = ActionResult(
        status=ActionStatus.PREVIEW,
        kind=request.kind,
        competence="canvas",
    )

    store.append_action(phase="preview", request=request, result=result)

    assert not (tmp_path / "sessions" / "preview_session" / "turns").exists()


def test_action_without_session_uses_runtime_actions_session(tmp_path):
    store = _store(tmp_path)
    request = ActionRequest(
        kind="settings.open_page",
        context=AgentContextSnapshot(source="settings"),
        confirmed=True,
        request_id="settings_1",
    )
    result = ActionResult(
        status=ActionStatus.APPLIED,
        kind=request.kind,
        competence="settings",
    )

    store.append_action(phase="apply", request=request, result=result)

    turns_root = tmp_path / "sessions" / "runtime_actions" / "turns"
    turn_dirs = list(turns_root.glob("action_*"))
    assert len(turn_dirs) == 1
    assert "settings_1" not in turn_dirs[0].name
    turn = json.loads((turn_dirs[0] / "turn.json").read_text(encoding="utf-8"))
    assert turn["metadata"]["request_id"] == "settings_1"
