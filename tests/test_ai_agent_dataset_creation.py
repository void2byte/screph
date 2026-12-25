from types import SimpleNamespace

import pytest

from learning_data import DETECTION_TASK_REF
from learning_workspace.dataset_assistant.dataset_creation import (
    DatasetCreationSubmissions,
)


def _owner(tmp_path, mode_checks=None):
    workspace = SimpleNamespace(
        scope_root=tmp_path,
        _scope_root=tmp_path,
        _artifacts=object(),
        current_store=None,
        _training_data_locked=lambda: False,
        _settings_manager=None,
        _project_scope_identity=lambda: "project:test",
        _require_mode_action=lambda action, *, task_ref="": (
            None if mode_checks is None else mode_checks.append((action, task_ref))),
        _ensure_project_scope=lambda **kwargs: None,
        _refresh_dataset_choices=lambda **kwargs: None,
    )
    return SimpleNamespace(workspace=workspace, is_busy=False)


def test_dataset_creation_waits_for_existing_agent_queue(tmp_path):
    owner = _owner(tmp_path)
    owner.is_busy = True
    with pytest.raises(ValueError, match="Finish the current"):
        DatasetCreationSubmissions(owner).describe()


def test_dataset_creation_preview_is_lightweight_and_apply_uses_store_owner(tmp_path, monkeypatch):
    mode_checks = []
    owner = _owner(tmp_path, mode_checks)
    monkeypatch.setattr(
        "learning_workspace.dataset_assistant.dataset_creation._settings",
        lambda workspace: None,
    )
    submissions = DatasetCreationSubmissions(owner)
    target = submissions.describe()
    arguments = {
        "expected_revision": target["revision"],
        "name": "Parts",
        "description": "Boxes",
        "task_ref": DETECTION_TASK_REF,
        "class_names": ["Bolt", "Nut"],
    }
    token, preview = submissions.prepare(arguments)
    assert not (tmp_path / "datasets").exists()
    assert preview["class_names"] == ["Bolt", "Nut"]
    result = submissions.apply(token, arguments)
    assert mode_checks == [("dataset.create", DETECTION_TASK_REF)]
    assert result["task_ref"] == DETECTION_TASK_REF
    assert [item["name"] for item in result["classes"]] == ["Bolt", "Nut"]
    assert (tmp_path / "datasets").exists()


def test_dataset_creation_rejects_stale_scope_and_replay(tmp_path):
    owner = _owner(tmp_path)
    submissions = DatasetCreationSubmissions(owner)
    target = submissions.describe()
    arguments = {
        "expected_revision": target["revision"],
        "name": "Parts",
        "task_ref": DETECTION_TASK_REF,
        "class_names": ["Bolt"],
    }
    token, _ = submissions.prepare(arguments)
    with pytest.raises(ValueError, match="expired or changed"):
        submissions.apply(token, {**arguments, "name": "Changed"})
    token, _ = submissions.prepare(arguments)
    owner.workspace.scope_root = tmp_path / "changed"
    with pytest.raises(ValueError, match="changed"):
        submissions.apply(token, arguments)
    owner.workspace.scope_root = tmp_path
    with pytest.raises(ValueError, match="expired"):
        submissions.apply(token, arguments)


def test_dataset_creation_rejects_duplicate_or_oversized_classes(tmp_path):
    owner = _owner(tmp_path)
    submissions = DatasetCreationSubmissions(owner)
    revision = submissions.describe()["revision"]
    base = {"expected_revision": revision, "name": "Parts", "task_ref": DETECTION_TASK_REF}
    with pytest.raises(ValueError, match="unique"):
        submissions.prepare({**base, "class_names": ["Bolt", " bolt "]})
    with pytest.raises(ValueError, match="1..32"):
        submissions.prepare({**base, "class_names": [str(i) for i in range(33)]})


def test_uninitialized_scope_can_prepare_but_identity_change_blocks_apply(tmp_path):
    owner = _owner(tmp_path)
    ensure_calls = []
    identity = ["project:initial"]
    owner.workspace.scope_root = None
    owner.workspace._scope_root = None
    owner.workspace._artifacts = None
    owner.workspace._project_scope_identity = lambda: identity[0]
    owner.workspace._ensure_project_scope = lambda **kwargs: ensure_calls.append(kwargs)
    submissions = DatasetCreationSubmissions(owner)
    target = submissions.describe()
    arguments = {
        "expected_revision": target["revision"],
        "name": "Parts",
        "task_ref": DETECTION_TASK_REF,
        "class_names": ["Bolt"],
    }
    token, _ = submissions.prepare(arguments)
    assert not (tmp_path / "datasets").exists()
    identity[0] = "project:changed"
    with pytest.raises(ValueError, match="changed"):
        submissions.apply(token, arguments)
    assert ensure_calls == []
    assert not (tmp_path / "datasets").exists()
