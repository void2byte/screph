from __future__ import annotations

import json
import os
import time

import pytest

from ai_agent.chat.session_retention import execute_agent_session_prune, preview_agent_session_prune
from ai_agent.chat.workspace_store import (
    AgentSessionPaths,
    refresh_workspace_session_index,
)


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


def _session(root, session_id, *, age_days):
    paths = AgentSessionPaths(root=root, session_id=session_id)
    paths.session_dir.mkdir(parents=True)
    paths.session_json.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "session_id": session_id,
                "created_at": "2026-01-01T00:00:00+00:00",
                "metadata": {},
            }
        ),
        encoding="utf-8",
    )
    refresh_workspace_session_index(paths)
    _age(paths, age_days)
    return paths


def _age(paths, days):
    for path in paths.session_dir.iterdir():
        os.utime(path, (time.time() - days * 86400,) * 2)


def _delete_old(root, **values):
    plan = preview_agent_session_prune(root, max_age_days=7, minimum_retained=0, **values)
    return plan, execute_agent_session_prune(plan, root)


def test_retention_removes_only_expired_completed_session(tmp_path):
    root = tmp_path / "sessions"
    old = _session(root, "old", age_days=30)
    recent = _session(root, "recent", age_days=1)

    _, receipt = _delete_old(root)

    assert receipt.removed_session_ids == ("old",)
    assert not old.session_dir.exists()
    assert recent.session_dir.exists()


def test_retention_preserves_native_conversation_binding(tmp_path):
    root = tmp_path / "sessions"
    native = _session(root, "native", age_days=300)
    _session(root, "recent", age_days=1)
    (native.session_dir / "backend.json").write_text(json.dumps({
        "schema_version": 1, "backend_id": "codex", "model_id": "fixture",
        "native_thread_id": "native-id", "scope": "scope",
    }), encoding="utf-8")
    _age(native, 300)
    plan, _ = _delete_old(root)
    assert native.session_dir.exists()
    assert plan.protected_session_ids("native_history_owner") == ("native",)


def test_retention_never_removes_protected_session(tmp_path):
    root = tmp_path / "sessions"
    active = _session(root, "active", age_days=30)

    plan, receipt = _delete_old(root, protected_session_ids=("active",))

    assert not receipt.removed_session_ids and plan.protected_session_ids("explicit") == ("active",)
    assert active.session_dir.exists()


def test_retention_preserves_session_with_unresolved_confirmation(tmp_path):
    root = tmp_path / "sessions"
    pending = _session(root, "pending", age_days=30)
    pending.actions_jsonl.write_text(
        json.dumps(
            {
                "id": "action_1",
                "status": "blocked",
                "error_code": "agent.confirmation_required",
                "metadata": {
                    "action_request": {
                        "kind": "canvas.rename_selected_element",
                        "input_payload": {"target_id": "a", "new_name": "B"},
                    }
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    _age(pending, 30)

    plan, _ = _delete_old(root)

    assert plan.protected_session_ids("unresolved_action") == ("pending",)
    assert pending.session_dir.exists()


def test_foreign_folder_among_dialogues_is_not_touched(tmp_path):
    root = tmp_path / "sessions"
    folder = root / "notes"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("mine", encoding="utf-8")
    os.utime(folder / "notes.txt", (0, 0))

    plan, _ = _delete_old(root)

    assert plan.protected_session_ids("not_a_dialogue") == ("notes",) and folder.exists()
