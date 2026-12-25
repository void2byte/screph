"""Folder admission is read-only; project cases use real controls/runner/store."""

import json
from pathlib import Path

import pytest

from screen_selector.cv.uav.domain.manifests import UavCvSessionManifest
from screen_selector.cv.uav.stored_run_loader import inspect_uav_store_folder


def _files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_empty_folder_is_not_initialized_by_selection(tmp_path):
    assert inspect_uav_store_folder(tmp_path) == (tmp_path.resolve(), "uav_session")
    assert list(tmp_path.iterdir()) == []


def test_existing_folder_uses_its_manifest_session_without_writes(tmp_path):
    manifest = UavCvSessionManifest(session_id="existing-session")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    (tmp_path / "keep.bin").write_bytes(b"kept")
    before = _files(tmp_path)
    assert inspect_uav_store_folder(tmp_path) == (tmp_path.resolve(), "existing-session")
    assert _files(tmp_path) == before


@pytest.mark.parametrize("payload", [None, [], {}, {"schema_version": "foreign"}, "broken"])
def test_invalid_manifest_does_not_turn_into_a_new_store(tmp_path, payload):
    text = "{" if payload == "broken" else json.dumps(payload)
    (tmp_path / "manifest.json").write_text(text, encoding="utf-8")
    before = _files(tmp_path)
    with pytest.raises(ValueError):
        inspect_uav_store_folder(tmp_path)
    assert _files(tmp_path) == before


def test_nonempty_unrecognized_directory_is_not_adopted(tmp_path):
    (tmp_path / "source.png").write_bytes(b"not a store")
    before = _files(tmp_path)
    with pytest.raises(ValueError, match="nonempty_without_manifest"):
        inspect_uav_store_folder(tmp_path)
    assert _files(tmp_path) == before


@pytest.mark.parametrize("kind", ["missing", "file", "blank"])
def test_missing_or_non_directory_is_not_created(tmp_path, kind):
    target = tmp_path / "target"
    if kind == "file":
        target.write_bytes(b"keep")
    before = _files(tmp_path)
    with pytest.raises((OSError, ValueError)):
        inspect_uav_store_folder("" if kind == "blank" else target)
    assert _files(tmp_path) == before
    assert not target.is_dir()


def _manual_workspace(qtbot, tmp_path, monkeypatch):
    from test_uav_manual_object_task import _fill_and_accept, _workspace
    from screen_selector.cv.panel.uav_object_task_dialog import UavObjectTaskDialog

    module, panel, workspace, errors = _workspace(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(UavObjectTaskDialog, "exec", _fill_and_accept)
    workspace.create_object_task_btn.click()
    assert not errors and panel.uav_cv_plan is not None
    return module, panel, workspace, errors


@pytest.mark.parametrize("existing", [False, True])
def test_project_folder_then_real_run_persists_and_can_draft_review(
    qtbot, tmp_path, monkeypatch, existing,
):
    from screen_selector.cv.uav.store import UavCvRunStore
    from screen_selector.cv.panel.uav_workspace_jobs import capture_uav_workspace_job_snapshot

    module, panel, workspace, errors = _manual_workspace(qtbot, tmp_path, monkeypatch)
    folder = tmp_path / "evidence"
    folder.mkdir()
    session = "existing-session" if existing else "uav_session"
    if existing:
        manifest = UavCvSessionManifest(session_id=session).to_dict()
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    before = _files(folder)
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    plan, inputs = panel.uav_cv_plan, panel.uav_cv_input_bundle
    workspace.choose_evidence_folder_btn.click()
    assert not errors and _files(folder) == before
    assert Path(panel.uav_cv_store_root) == folder.resolve()
    assert panel.uav_cv_session_id == session
    assert str(folder.resolve()) in workspace.evidence_folder_label.text()
    snapshot = capture_uav_workspace_job_snapshot(panel)
    assert dict(snapshot.panel_state)["uav_cv_store_root"] == str(folder.resolve())
    assert dict(snapshot.panel_state)["uav_cv_session_id"] == session
    # Exercise the real generator with an ISO timestamp containing fractional seconds.
    monkeypatch.setattr(module, "_utc_stamp", lambda: "2026-09-20T12:34:56.123456+00:00")
    run = module.run_uav_cv_plan(panel)  # Real writer; not Qt job dispatch.
    assert run["run_id"] == f"uav_{plan.plan_id}_2026-09-20T12_34_56_123456_00_00"
    assert run["status"] == "completed"
    stored = panel.uav_cv_stored_run
    store = UavCvRunStore.at(folder, session_id=session)
    assert store.list_runs()[0]["run_id"] == run["run_id"]
    refs = json.loads((folder / stored["markup_refs_ref"]).read_text(encoding="utf-8"))
    assert len(refs["refs"]) == 1
    assert refs["refs"][0]["geometry"]["bbox"] == {"x": 28, "y": 22, "width": 20, "height": 12}
    workspace.explain_markup_links_btn.click()
    workspace.prepare_review_draft_btn.click()
    assert not errors
    draft = panel.uav_cv_review_draft
    assert draft["run_ref"] == stored["run_ref"] and draft["decision"] == "needs_rework"
    assert draft["markup_candidate_id"] == refs["refs"][0]["markup_candidate_id"]
    assert not store.list_review_decisions()  # A draft is not accepted/appended.
    workspace.choose_evidence_folder_btn.click()  # Same binding is a no-op.
    assert not errors and panel.uav_cv_review_draft is draft
    saved = _files(folder)
    other = tmp_path / "other-evidence"
    other.mkdir()
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(other))
    workspace.choose_evidence_folder_btn.click()
    assert not errors and _files(folder) == saved and list(other.iterdir()) == []
    assert panel.uav_cv_plan is plan and panel.uav_cv_input_bundle is inputs
    assert panel.uav_cv_run is None and panel.uav_cv_review_draft is None
    assert panel.uav_cv_stored_run is None and panel.uav_cv_markup_refs_ref == ""


@pytest.mark.parametrize("choice", ["cancel", "invalid", "stale"])
def test_project_cancel_invalid_or_changed_context_preserves_binding(
    qtbot, tmp_path, monkeypatch, choice,
):
    from dataclasses import replace

    module, panel, workspace, errors = _manual_workspace(qtbot, tmp_path, monkeypatch)
    plan = panel.uav_cv_plan
    folder = tmp_path / "new-evidence"
    folder.mkdir()
    if choice == "invalid":
        (folder / "unrelated.txt").write_text("keep", encoding="utf-8")
    before = _files(folder)

    def choose(*args, **kwargs):
        if choice == "stale":
            panel.uav_cv_plan = replace(plan, plan_id="changed-while-dialog-open")
        return "" if choice == "cancel" else str(folder)

    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", choose)
    workspace.choose_evidence_folder_btn.click()
    assert len(errors) == int(choice != "cancel")
    assert not getattr(panel, "uav_cv_store_root", None)
    assert _files(folder) == before
    if choice == "stale":
        assert panel.uav_cv_plan.plan_id == "changed-while-dialog-open"
    else:
        assert panel.uav_cv_plan is plan


def test_project_folder_selection_is_disabled_while_job_controls_are_busy(qtbot, tmp_path, monkeypatch):
    module, _, workspace, errors = _manual_workspace(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a, **k: pytest.fail("chooser called"))
    workspace._set_job_controls(running=True)
    assert not workspace.choose_evidence_folder_btn.isEnabled()
    assert workspace.choose_evidence_folder_from_panel() is None
    workspace._set_job_controls(running=False)
    assert workspace.choose_evidence_folder_btn.isEnabled() and not errors


def test_project_generated_run_ids_preserve_precision_and_fit_layout(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from screen_selector.cv.panel import uav_workspace as module
    from screen_selector.cv.uav.domain.manifests import UavCvArtifactLayout

    plan = SimpleNamespace(plan_id="manual-object-0123456789abcdef0123456789abcdef-plan")
    layout = UavCvArtifactLayout(tmp_path)
    ids, paths = [], []
    for stamp, suffix in (
        ("2026-09-20T12:34:56.000001+00:00", "2026-09-20T12_34_56_000001_00_00"),
        ("2026-09-20T12:34:56.000002+00:00", "2026-09-20T12_34_56_000002_00_00"),
        ("2026-09-20T12:34:56+00:00", "2026-09-20T12_34_56_00_00"),
    ):
        monkeypatch.setattr(module, "_utc_stamp", lambda value=stamp: value)
        run_id = module._current_uav_run_id(SimpleNamespace(), plan)
        assert run_id == f"uav_{plan.plan_id}_{suffix}"
        path = layout.run_dir(run_id)  # Real validation and deterministic compaction.
        assert path.parent == tmp_path / "runs" and len(path.name) <= 48
        ids.append(run_id)
        paths.append(path)
    assert len(set(ids)) == len(set(paths)) == 3
    assert not (tmp_path / "runs").exists()
    assert module._safe_run_component("candidate.v1") == "candidate.v1"


def test_project_explicit_run_ids_keep_precedence_and_validation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from screen_selector.cv.panel import uav_workspace as module
    from screen_selector.cv.uav.domain.manifests import UavCvArtifactLayout

    def no_clock():
        pytest.fail("Explicit run IDs must not use the automatic generator")

    monkeypatch.setattr(module, "_utc_stamp", no_clock)
    layout = UavCvArtifactLayout(tmp_path)
    for fields, expected in (
        ({"uav_cv_run_id": "run-fixed_1"}, "run-fixed_1"),
        ({"uav_run_id": "legacy-run"}, "legacy-run"),
        ({"uav_cv_run_id": "primary", "uav_run_id": "legacy"}, "primary"),
        ({"uav_cv_run_id": "invalid.run"}, "invalid.run"),
    ):
        actual = module._current_uav_run_id(SimpleNamespace(**fields), object())
        assert actual == expected
        if expected == "invalid.run":
            with pytest.raises(ValueError, match="UAV run_id may contain only"):
                layout.run_dir(actual)
        else:
            assert layout.run_dir(actual) == tmp_path / "runs" / expected
