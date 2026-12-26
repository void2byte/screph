from __future__ import annotations

import json
import time
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
from PySide6.QtGui import QImage

import ai_agent.history as history_module
from ai_agent import AIAgentRuntime, ActionRequest, ActionResult, ActionStatus
from ai_agent.chat import load_project_mirror_index, load_project_mirror_rows
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.history import AgentHistoryStore, load_recent_history

from tests.settings_test_double import MutableSettingsTestDouble


class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _build_context_snapshot_for_test(
    *,
    project_path: str = "",
    subject_id: str = "",
    metadata=None,
):
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element" if subject_id else "",
        subject_id=subject_id,
        project_path=project_path,
        metadata=metadata,
    )


def test_assistant_history_store_writes_main_and_project_mirror(tmp_path):
    project_path = tmp_path / "project" / "result.json"
    project_path.parent.mkdir()
    store = AgentHistoryStore(
        history_path=tmp_path / "main_history.jsonl",
        mirror_project_history=True,
    )
    context = _build_context_snapshot_for_test(
        project_path=str(project_path),
        subject_id="root",
    )
    request = ActionRequest(
        kind="canvas.split_region_grid",
        input_payload={"rows": 2, "columns": 2},
        context=context,
        confirmed=False,
    )
    result = ActionResult(
        status=ActionStatus.PREVIEW,
        kind="canvas.split_region_grid",
        competence="canvas",
        preview_payload={"cells": [{"row": 1}]},
        preview_token="preview-token-history",
    )

    main_path = store.append_action(
        phase="preview",
        request=request,
        result=result,
    )

    main_rows = load_recent_history(main_path)
    mirror_rows = load_recent_history(
        project_path.parent / ".screph_ai_assistant" / "history.jsonl"
    )
    assert main_rows[0]["event"] == "action_preview"
    assert main_rows[0]["preview_token_digest"].startswith("sha256:")
    assert "preview-token-history" not in main_path.read_text(encoding="utf-8")
    assert main_rows[0]["context"]["project_path"] == str(project_path)
    assert mirror_rows[0]["action_kind"] == "canvas.split_region_grid"


def test_action_history_persists_opaque_request_ids_in_distinct_safe_turns(tmp_path):
    store = AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", sessions_root=tmp_path / "sessions",
        mirror_project_history=False, auto_save_turn_docs=True,
    )
    request_ids = ("chatreq_demo:tool_1", "chatreq_demo/tool_1", "x" * 300)
    result = ActionResult(status=ActionStatus.APPLIED, kind="canvas.query_elements", competence="canvas")
    for request_id in request_ids:
        store.append_action(phase="apply", request=ActionRequest(kind=result.kind, request_id=request_id), result=result)
    # Repeating a phase of the same request updates that turn, rather than
    # creating another directory; different opaque IDs must never collide.
    store.append_action(phase="apply", request=ActionRequest(kind=result.kind, request_id=request_ids[0]), result=result)
    store.append_action(phase="revert", request=ActionRequest(kind=result.kind, request_id=request_ids[0]), result=result)
    workspace = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="runtime_actions")
    records = workspace.load_turn_process_records(limit=10)
    turn_paths = list(workspace.paths.session_dir.glob("turns/*/turn.json"))
    assert len(turn_paths) == 4
    turns = [json.loads(path.read_text(encoding="utf-8")) for path in turn_paths]
    assert {(turn["metadata"]["phase"], turn["metadata"]["request_id"]) for turn in turns} == {
        *(("apply", request_id) for request_id in request_ids), ("revert", request_ids[0]),
    }
    assert {record["turn_id"] for record in records} == {path.parent.name for path in turn_paths}
    assert all(len(path.parent.name) <= 120 and ":" not in path.parent.name for path in turn_paths)


def test_history_and_turn_keep_the_same_project_fields_without_scanning(tmp_path):
    store = AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", sessions_root=tmp_path / "sessions",
        mirror_project_history=False, auto_save_turn_docs=True,
    )
    request = ActionRequest(
        kind="workspace.view", request_id="read",
        input_payload=MappingProxyType({"api_key": "sample"}),
    )
    result = ActionResult(
        status=ActionStatus.APPLIED, kind=request.kind, competence="canvas",
        output_payload=MappingProxyType({"rows": ({"id": 1, "note": "token=example"}, {"id": 2, "note": "safe"})}),
    )
    store.append_action(phase="apply", request=request, result=result)
    audit, = store.load_recent()
    turn, = (tmp_path / "sessions").glob("**/turns/*/action_plan.json")
    plan = json.loads(turn.read_text(encoding="utf-8"))
    assert not turn.with_name("redaction_report.json").exists()
    assert "redaction_report" not in audit
    assert audit["input_payload"] == plan["request"]["input_payload"] == {"api_key": "sample"}
    assert audit["output_payload"] == plan["result"]["output_payload"] == {
        "rows": [{"id": 1, "note": "token=example"}, {"id": 2, "note": "safe"}],
    }


def test_runtime_records_preview_history(tmp_path):
    from ai_agent.action_registry import AgentActionRegistry
    from ai_agent.contracts import ActionSpec

    registry = AgentActionRegistry()
    registry.register(ActionSpec(kind="test.preview", competence="canvas", adapter_key="test", title="Test preview"))
    adapter = SimpleNamespace(preview=lambda request, spec: ActionResult(
        status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence,
    ))
    store = AgentHistoryStore(
        history_path=tmp_path / "history.jsonl",
        mirror_project_history=False,
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=store,
        action_registry=registry,
    )
    runtime.action_router.adapters["test"] = adapter
    result = runtime.preview_action(ActionRequest(
        kind="test.preview", context=_build_context_snapshot_for_test(subject_id="root"),
    ))

    assert result.status is ActionStatus.PREVIEW
    rows = load_recent_history(tmp_path / "history.jsonl")
    assert rows[0]["event"] == "action_preview"
    assert rows[0]["status"] == "preview"
    assert rows[0]["action_kind"] == "test.preview"
    assert rows[0]["context"]["subject_id"] == "root"


def test_assistant_history_retention_scan_is_amortized(tmp_path, monkeypatch):
    history_path = tmp_path / "history.jsonl"
    store = AgentHistoryStore(
        history_path=history_path,
        mirror_project_history=False,
    )
    prune_calls = []
    monkeypatch.setattr(store, "_prune", lambda path: prune_calls.append(path))

    store.append_event({"event": "first"})
    store.append_event({"event": "second"})

    assert prune_calls == []
    schedule_key = str(history_path.resolve(strict=False))
    history_module._LAST_PRUNE_MONOTONIC_BY_PATH[schedule_key] = (
        time.monotonic() - history_module._PRUNE_INTERVAL_SECONDS - 1
    )
    store.append_event({"event": "after-interval"})

    assert prune_calls == [history_path]


def test_agent_workspace_store_writes_session_messages_and_timeline(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="session_demo",
    )

    message = store.append_message(
        role="user",
        content="раздели область на четыре части",
        metadata={"surface": "selector", "competence": "canvas"},
    )
    event = store.append_timeline_event(
        kind="user_message",
        surface="selector",
        competence="canvas",
        role_used="canvas",
        message_id=message["id"],
    )
    action = store.append_action_record(
        {
            "action_kind": "canvas.split_region_grid",
            "status": "preview",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Preview: 4 cells",
            "message_id": message["id"],
            "metadata": {"diagnostics": {"code": "agent.canvas.preview"}},
        }
    )

    assert store.paths.session_json.exists()
    assert store.paths.messages_jsonl.exists()
    assert store.paths.timeline_jsonl.exists()
    assert store.paths.actions_jsonl.exists()
    assert store.load_messages()[0]["content"] == "раздели область на четыре части"
    assert store.load_timeline()[0]["id"] == event["id"]
    assert store.load_actions()[0]["id"] == action["id"]
    assert store.load_actions()[0]["action_kind"] == "canvas.split_region_grid"


def test_workspace_store_sanitizes_preview_tokens_at_persistence_boundary(
    tmp_path,
):
    project_path = tmp_path / "project" / "demo.screph"
    project_path.parent.mkdir()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="preview_token_boundary",
    )
    raw_token = "cvpt_direct-store-secret"

    record = store.append_action_record(
        {
            "action_kind": "cv.patch_graph_spec",
            "status": "blocked",
            "error_code": "agent.confirmation_required",
            "metadata": {
                "project_path": str(project_path),
                "action_request": {
                    "kind": "cv.patch_graph_spec",
                    "input_payload": {"operations": []},
                    "preview_token": raw_token,
                },
                "diagnostics": {
                    "nested": [
                        {
                            "preview_token": raw_token,
                        }
                    ]
                },
            },
        }
    )

    serialized_record = json.dumps(record, ensure_ascii=False)
    session_payload = store.paths.actions_jsonl.read_text(encoding="utf-8")
    mirror_payload = (
        project_path.parent
        / ".screph_ai_assistant"
        / "actions.mirror.jsonl"
    ).read_text(encoding="utf-8")
    assert raw_token not in serialized_record
    assert raw_token not in session_payload
    assert raw_token not in mirror_payload
    action_request = record["metadata"]["action_request"]
    assert "preview_token" not in action_request
    assert action_request["preview_token_digest"].startswith("sha256:")
    nested = record["metadata"]["diagnostics"]["nested"][0]
    assert "preview_token" not in nested
    assert nested["preview_token_digest"] == (
        action_request["preview_token_digest"]
    )


def test_agent_workspace_store_collects_artifact_refs(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="artifact_session",
    )
    message = store.append_message(
        role="assistant",
        content="Подготовлен снимок CV.",
        metadata={
            "artifact_refs": [
                {
                    "id": "msg_cv_snapshot",
                    "kind": "cv_result",
                    "label": "CV snapshot",
                    "path": "cv/snapshots/current.json",
                }
            ]
        },
    )
    store.append_timeline_event(
        kind="agent_response",
        message_id=message["id"],
        metadata={
            "diagnostics": {
                "artifact_refs": [
                    {
                        "id": "timeline_mask",
                        "kind": "image",
                        "label": "Mask preview",
                        "uri": "screph://cv/masks/current",
                    }
                ]
            }
        },
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "applied",
            "summary": "CV explanation",
            "metadata": {
                "preview_payload": {
                    "artifact_refs": [
                        {
                            "id": "preview_graph",
                            "kind": "graph",
                            "label": "Method graph",
                            "path": "cv/graphs/current.json",
                        }
                    ]
                },
                "output_payload": {
                    "artifact_refs": [
                        {
                            "id": "output_report",
                            "kind": "report",
                            "label": "CV explanation report",
                            "path": "cv/reports/explain.json",
                            "metadata": {"summary": "Short CV state report."},
                        }
                    ]
                },
            },
        }
    )

    refs = store.load_artifact_refs(limit=10)

    assert [ref["id"] for ref in refs] == [
        "msg_cv_snapshot",
        "preview_graph",
        "output_report",
        "timeline_mask",
    ]
    output_ref = next(ref for ref in refs if ref["id"] == "output_report")
    assert output_ref["source"] == "action"
    assert output_ref["action_kind"] == "cv.explain_current_state"
    assert output_ref["metadata"]["source_path"] == (
        "metadata.output_payload.artifact_refs"
    )
    assert output_ref["metadata"]["summary"] == "Short CV state report."


def test_agent_workspace_store_materializes_attachment_records(tmp_path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    image_path = project_dir / "frame.png"
    notes_path = project_dir / "notes.txt"
    image = QImage(24, 12, QImage.Format.Format_ARGB32)
    image.fill(0xFF00AA55)
    assert image.save(str(image_path), "PNG")
    notes_path.write_text("hello", encoding="utf-8")

    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="attachment_materialize_session",
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "CV preview",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "history_image",
                        "kind": "image",
                        "label": "History image",
                        "path": str(image_path),
                    }
                ]
            },
        }
    )

    records = store.materialize_attachment_records(
        context_payload={
            "source": "selector",
            "competence": "canvas",
            "project_path": str(project_dir / "demo.screph"),
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "context_notes",
                        "kind": "document",
                        "label": "Context notes",
                        "path": "notes.txt",
                    }
                ]
            },
        },
        project_path=str(project_dir / "demo.screph"),
        retention_mode="full_project_artifacts",
        artifact_ref_limit=10,
    )

    assert {record["artifact_id"] for record in records} == {
        "history_image",
        "context_notes",
    }
    by_id = {record["artifact_id"]: record for record in records}
    assert Path(by_id["history_image"]["thumbnail_path"]).is_file()
    assert Path(by_id["history_image"]["stored_path"]).is_file()
    assert by_id["history_image"]["media_kind"] == "image"
    assert Path(by_id["context_notes"]["stored_path"]).is_file()
    assert by_id["context_notes"]["status"] == "stored"
    loaded = store.load_attachment_records(limit=10)
    assert {record["artifact_id"] for record in loaded} == {
        "history_image",
        "context_notes",
    }


def test_agent_workspace_store_writes_and_indexes_context_snapshots(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="context_session",
    )

    snapshot = store.append_context_snapshot(
        {
            "source": "selector",
            "competence": "canvas",
            "subject_type": "element",
            "subject_id": "node_42",
            "project_path": "demo.screph",
            "metadata": {
                "mode": "selection",
                "refresh_token": "secret-refresh-token",
                "debug_path": r"C:\Users\demo\secret.txt",
            },
        },
        reason="user_message",
        message_id="msg_demo",
    )

    snapshot_path = store.paths.context_snapshots_dir / f"{snapshot['id']}.json"
    assert snapshot_path.exists()
    snapshots = store.load_context_snapshots(limit=10)
    assert [item["id"] for item in snapshots] == [snapshot["id"]]
    assert snapshots[0]["payload"]["metadata"]["mode"] == "selection"
    assert snapshots[0]["payload"]["metadata"]["refresh_token"] == "secret-refresh-token"
    assert snapshots[0]["payload"]["metadata"]["debug_path"] == r"C:\Users\demo\secret.txt"
    assert "redaction_report" not in snapshots[0]
    assert snapshots[0]["message_id"] == "msg_demo"

    rows = store.list_sessions(limit=10)
    assert rows[0]["context_snapshot_count"] == 1
    assert rows[0]["last_context_snapshot"]["subject_id"] == "node_42"
    search_rows = store.search_sessions("node_42", limit=10)
    assert [row["session_id"] for row in search_rows] == ["context_session"]


def test_agent_workspace_store_writes_project_mirror_split(tmp_path):
    project_path = tmp_path / "project" / "demo.screph"
    project_path.parent.mkdir()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="project_mirror_session",
        mirror_project_history=True,
    )
    store.ensure_session(
        {
            "surface": "selector",
            "competence": "canvas",
            "project_path": str(project_path),
        }
    )

    message = store.append_message(
        role="user",
        content="раздели область",
        metadata={"surface": "selector"},
    )
    event = store.append_timeline_event(
        kind="user_message",
        surface="selector",
        competence="canvas",
        message_id=message["id"],
        metadata={"subject_id": "node_1"},
    )
    action = store.append_action_record(
        {
            "action_kind": "canvas.split_region_grid",
            "status": "preview",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Split selected region",
            "message_id": message["id"],
        }
    )

    mirror_dir = project_path.parent / ".screph_ai_assistant"
    project_ref = json.loads((mirror_dir / "project_ref.json").read_text("utf-8"))
    messages = load_project_mirror_rows(project_path, "messages", limit=10)
    timeline = load_project_mirror_rows(project_path, "timeline", limit=10)
    actions = load_project_mirror_rows(project_path, "actions", limit=10)
    mirror_index = load_project_mirror_index(project_path)

    assert project_ref["project_path"] == str(project_path)
    assert project_ref["sessions"][0]["session_id"] == "project_mirror_session"
    assert mirror_index["project_path"] == str(project_path)
    assert mirror_index["session_count"] == 1
    assert mirror_index["sessions"] == ["project_mirror_session"]
    assert mirror_index["streams"]["messages"]["count"] == 1
    assert mirror_index["streams"]["timeline"]["count"] == 1
    assert mirror_index["streams"]["actions"]["count"] == 1
    assert "Split selected region" in mirror_index["search_text"]
    assert messages[0]["id"] == message["id"]
    assert messages[0]["project_path"] == str(project_path)
    assert messages[0]["mirror"]["stream"] == "messages"
    assert timeline[0]["id"] == event["id"]
    assert timeline[0]["mirror"]["stream"] == "timeline"
    assert actions[0]["id"] == action["id"]
    assert actions[0]["action_kind"] == "canvas.split_region_grid"
    assert actions[0]["mirror"]["stream"] == "actions"


def test_agent_workspace_store_skips_relative_project_mirror(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="relative_project_mirror_session",
        mirror_project_history=True,
    )
    store.ensure_session(
        {"surface": "selector", "competence": "canvas", "project_path": "demo.screph"}
    )

    store.append_message(role="user", content="relative project should not mirror")

    assert not (tmp_path / ".screph_ai_assistant").exists()


def test_agent_workspace_store_lists_and_searches_sessions(tmp_path):
    sessions_root = tmp_path / "sessions"
    canvas_store = AgentWorkspaceStore(
        sessions_root=sessions_root,
        session_id="canvas_session",
    )
    canvas_store.ensure_session(
        {"surface": "selector", "competence": "canvas", "project_path": "demo.screph"}
    )
    canvas_message = canvas_store.append_message(
        role="user",
        content="переименуй кнопку входа",
    )
    canvas_store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "preview",
            "summary": "Rename login button",
            "message_id": canvas_message["id"],
        }
    )
    cv_store = AgentWorkspaceStore(
        sessions_root=sessions_root,
        session_id="cv_session",
    )
    cv_store.ensure_session({"surface": "cv", "competence": "cv"})
    cv_store.append_message(role="assistant", content="Текущее состояние CV")

    rows = canvas_store.list_sessions(limit=10)
    assert {row["session_id"] for row in rows} == {"canvas_session", "cv_session"}
    canvas_row = next(row for row in rows if row["session_id"] == "canvas_session")
    assert canvas_row["metadata"]["competence"] == "canvas"
    assert canvas_row["message_count"] == 1
    assert canvas_row["action_count"] == 1
    assert canvas_row["last_action"]["action_kind"] == (
        "canvas.rename_selected_element"
    )
    assert canvas_store.paths.session_index_json.exists()
    canvas_index = json.loads(
        canvas_store.paths.session_index_json.read_text(encoding="utf-8")
    )
    assert canvas_index["session_id"] == "canvas_session"
    assert canvas_index["message_count"] == 1
    assert canvas_index["action_count"] == 1
    assert "login button" in canvas_index["search_text"]

    search_rows = canvas_store.search_sessions("login button", limit=10)
    assert [row["session_id"] for row in search_rows] == ["canvas_session"]
    assert "login" in search_rows[0]["match_excerpt"]


def test_agent_workspace_store_persists_session_search_index(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="indexed_session",
    )
    store.ensure_session({"surface": "selector", "competence": "canvas"})
    store.append_message(role="user", content="persistent alpha marker")

    assert store.paths.session_index_json.exists()
    row = json.loads(store.paths.session_index_json.read_text(encoding="utf-8"))
    assert row["schema_version"] == 1
    assert row["session_id"] == "indexed_session"
    assert row["message_count"] == 1
    assert "persistent alpha marker" in row["search_text"]

    store.paths.messages_jsonl.unlink()

    search_rows = store.search_sessions("persistent alpha marker", limit=10)
    assert [item["session_id"] for item in search_rows] == ["indexed_session"]
    assert search_rows[0]["message_count"] == 1


def test_agent_workspace_store_writes_turn_process_files_and_indexes_them(
    tmp_path,
):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="turn_process_session",
    )
    message = store.append_message(role="user", content="record turn process")
    action = store.append_action_record(
        {
            "action_kind": "canvas.split_region_grid",
            "status": "applied",
            "summary": "turn process marker action",
            "message_id": message["id"],
        }
    )

    turn = store.write_turn_process_files(
        turn_id="turn_canvas_split_1",
        title="Canvas split turn",
        summary="turn process marker summary",
        status="applied",
        message_id=message["id"],
        action_id=action["id"],
        context_snapshot={"subject_id": "node_42"},
        action_plan={"kind": "canvas.split_region_grid", "rows": 2, "cols": 2},
        execution_events=(
            {"event": "preview_generated", "status": "ok"},
            {"event": "action_applied", "status": "ok"},
        ),
        artifact_refs=(
            {"id": "artifact_1", "label": "Preview", "uri": "memory://preview"},
        ),
        before_snapshots={"canvas_elements": {"count": 1}},
        after_snapshots={"canvas_elements": {"count": 4}},
    )

    turn_dir = store.paths.turn_dir("turn_canvas_split_1")
    assert turn["turn_id"] == "turn_canvas_split_1"
    assert (turn_dir / "turn.json").exists()
    assert (turn_dir / "turn.md").exists()
    assert (turn_dir / "context_snapshot.json").exists()
    assert (turn_dir / "action_plan.json").exists()
    assert (turn_dir / "execution_log.jsonl").exists()
    assert (turn_dir / "artifact_refs.json").exists()
    assert (turn_dir / "before" / "canvas_elements.json").exists()
    assert (turn_dir / "after" / "canvas_elements.json").exists()
    assert not (turn_dir / "redaction_report.json").exists()

    records = store.load_turn_process_records(limit=10)
    assert [record["turn_id"] for record in records] == ["turn_canvas_split_1"]
    rows = store.search_sessions("turn process marker", limit=10)
    assert [row["session_id"] for row in rows] == ["turn_process_session"]
    assert rows[0]["turn_count"] == 1
    assert rows[0]["last_turn"]["action_id"] == action["id"]


def test_agent_workspace_store_writes_decision_files_and_indexes_them(
    tmp_path,
):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="decision_session",
    )
    message = store.append_message(role="user", content="choose action policy")
    action = store.append_action_record(
        {
            "action_kind": "codegen.review_result",
            "status": "skipped",
            "summary": "Review is disabled by default",
            "message_id": message["id"],
        }
    )

    decision = store.append_decision_record(
        title="Review default",
        decision="decision marker keep review disabled by default",
        rationale="User asked for full functionality with review disabled.",
        status="accepted",
        message_id=message["id"],
        action_id=action["id"],
    )

    assert store.paths.decisions_jsonl.exists()
    assert store.paths.decisions_md.exists()
    records = store.load_decision_records(limit=10)
    assert [record["id"] for record in records] == [decision["id"]]
    assert "decision marker" in store.paths.decisions_md.read_text(encoding="utf-8")
    rows = store.search_sessions("decision marker", limit=10)
    assert [row["session_id"] for row in rows] == ["decision_session"]
    assert rows[0]["decision_count"] == 1
    assert rows[0]["last_decision"]["action_id"] == action["id"]


@pytest.mark.parametrize("identifier", ["", " ", "..", "../escape", "/escape", r"C:\escape", r"..\escape", "CON", "nul.json", "name.", "name:stream"])
def test_workspace_rejects_unsafe_session_and_turn_identifiers(tmp_path, identifier):
    from ai_agent.chat.workspace_store import AgentSessionPaths

    with pytest.raises(ValueError):
        AgentWorkspaceStore(sessions_root=tmp_path, session_id=identifier)
    with pytest.raises(ValueError):
        AgentSessionPaths(root=tmp_path, session_id=identifier)
    paths = AgentSessionPaths(root=tmp_path, session_id="safe")
    with pytest.raises(ValueError):
        paths.turn_dir(identifier)
    assert list(tmp_path.iterdir()) == []


def test_attachment_ids_stay_metadata_and_distinct_sources_keep_their_images(tmp_path):
    from ai_agent.chat.workspace_store import _materialize_attachment_record

    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions")
    records = []
    for name, width in (("first", 12), ("second", 24)):
        source = tmp_path / name / "frame.png"
        source.parent.mkdir()
        image = QImage(width, 10, QImage.Format.Format_ARGB32)
        image.fill(0xFF00AA55)
        assert image.save(str(source), "PNG")
        records.append(_materialize_attachment_record(
            store.paths,
            ref={"id": "../../escape:frame", "path": str(source)},
            retention_mode="full_project_artifacts",
            project_path="",
        ))
    assert {row["artifact_id"] for row in records} == {"../../escape:frame"}
    for field, directory in (("stored_path", store.paths.attachment_files_dir), ("thumbnail_path", store.paths.attachment_thumbnails_dir)):
        assert len({row[field] for row in records}) == 2
        for row, width in zip(records, (12, 24)):
            path = Path(row[field])
            assert path.parent == directory
            assert path.is_file()
            if field == "stored_path":
                assert QImage(str(path)).width() == width
    assert all(row["status"] == "stored" for row in records)


def test_workspace_snapshot_collision_is_rejected_before_writing(tmp_path):
    from ai_agent.chat.workspace_store import _write_turn_snapshot_group

    with pytest.raises(ValueError, match="collide"):
        _write_turn_snapshot_group(tmp_path, {"a/b": {"value": 1}, "a:b": {"value": 2}}, label="before")
    assert list(tmp_path.iterdir()) == []


def test_workspace_failed_atomic_write_preserves_saved_session(tmp_path, monkeypatch):
    import utils.file_publication as publication
    from ai_agent.chat.workspace_store import _write_turn_json_file

    path = tmp_path / "state.json"
    path.write_text('{"old": true}', encoding="utf-8")

    def fail_publish(*args, **kwargs):
        raise OSError("publication failed")

    monkeypatch.setattr(publication, "publish_staged_file", fail_publish)
    with pytest.raises(OSError, match="publication failed"):
        _write_turn_json_file(path, {"new": True}, label="state")
    assert json.loads(path.read_text(encoding="utf-8")) == {"old": True}
    assert list(tmp_path.iterdir()) == [path]


def test_workspace_tail_skips_bad_and_oversized_rows_without_loading_file(tmp_path, monkeypatch):
    from ai_agent.chat import workspace_store as module

    path = tmp_path / "history.jsonl"
    path.write_bytes(b'{"n": 1}\n' + b'x' * 300 + b'\n' + b'{"bad": "\xff"}\n' + b'{"n": 2}\n{"n": 3}\n')
    monkeypatch.setattr(module, "_MAX_JSONL_RECORD_BYTES", 64)

    def forbid_whole_file(*args, **kwargs):
        raise AssertionError("The entire journal must not be loaded")

    monkeypatch.setattr(Path, "read_text", forbid_whole_file)
    assert module._tail_jsonl(path, limit=2) == [{"n": 2}, {"n": 3}]
    before = path.read_bytes()
    with pytest.raises(ValueError, match="limit"):
        module._append_line(path, {"content": "x" * 80})
    assert path.read_bytes() == before
