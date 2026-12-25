from __future__ import annotations

import json

from ai_agent.chat.workspace_store import (
    AgentWorkspaceStore,
    audit_project_mirror,
    project_workspace_mirror_paths,
)


def _mirrored_project(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="session_1",
    )
    store.ensure_session({"project_path": str(project_path)})
    store.append_message(
        role="user",
        content="Project task",
        metadata={"project_path": str(project_path)},
    )
    store.append_timeline_event(
        kind="task",
        metadata={"project_path": str(project_path)},
    )
    store.append_action_record(
        {
            "action_kind": "project.validate_artifacts",
            "status": "applied",
            "metadata": {"project_path": str(project_path)},
        }
    )
    return project_path


def test_project_mirror_audit_reports_complete_mirror(tmp_path):
    report = audit_project_mirror(_mirrored_project(tmp_path))

    assert report["status"] == "ok"
    assert report["stream_counts"] == {"messages": 1, "timeline": 1, "actions": 1}
    assert report["reference_session_ids"] == ["session_1"]


def test_project_mirror_audit_detects_missing_session_reference(tmp_path):
    project_path = _mirrored_project(tmp_path)
    paths = project_workspace_mirror_paths(project_path)
    payload = json.loads(paths.project_ref_json.read_text(encoding="utf-8"))
    payload["sessions"] = []
    paths.project_ref_json.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_project_mirror(project_path)

    assert report["status"] == "error"
    assert "mirror_session_ref_missing" in {item["code"] for item in report["errors"]}


def test_project_mirror_audit_detects_stale_index_count(tmp_path):
    project_path = _mirrored_project(tmp_path)
    paths = project_workspace_mirror_paths(project_path)
    payload = json.loads(paths.mirror_index_json.read_text(encoding="utf-8"))
    payload["streams"]["actions"]["count"] = 99
    paths.mirror_index_json.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_project_mirror(project_path)

    assert report["status"] == "error"
    assert "mirror_index_count_mismatch" in {item["code"] for item in report["errors"]}


def test_project_mirror_audit_missing_files_is_explicit_error(tmp_path):
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")

    report = audit_project_mirror(project_path)

    assert report["status"] == "error"
    assert {item["code"] for item in report["errors"]} == {
        "project_ref_missing",
        "mirror_index_missing",
    }
