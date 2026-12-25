"""Manual draft choice -> real review journal; no Canvas mutation."""

from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox

from test_uav_evidence_folder import _files
from test_uav_manual_object_task import _fill_and_accept, _workspace
from screen_selector.cv.panel.uav_object_task_dialog import UavObjectTaskDialog
from screen_selector.cv.uav.store import UavCvRunStore


def _ready(qtbot, tmp_path, monkeypatch, *, multiple=False):
    module, panel, workspace, errors = _workspace(qtbot, tmp_path, monkeypatch)

    def use_task(dialog):
        if not multiple:
            return _fill_and_accept(dialog)
        # Include the real second object outside the usual ROI.
        for key, value in {"x": 0, "y": 0, "width": 96, "height": 64,
                           "threshold": 200, "min_area": 1}.items():
            dialog.fields[key].setValue(value)
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        assert dialog.result() == dialog.DialogCode.Accepted
        return dialog.result()

    monkeypatch.setattr(UavObjectTaskDialog, "exec", use_task)
    workspace.create_object_task_btn.click()
    folder = tmp_path / "evidence"
    folder.mkdir()
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    workspace.choose_evidence_folder_btn.click()
    run = module.run_uav_cv_plan(panel)  # Real runner/store, not Qt job dispatch.
    assert run["status"] == "completed" and not run["diagnostics"]
    workspace.explain_markup_links_btn.click()
    assert panel.uav_cv_markup_links["candidate_count"] == (2 if multiple else 1)
    workspace.markup_candidate_combo.setCurrentIndex(1)
    assert not errors and not workspace.review_decision_combo.isEnabled()
    workspace.prepare_review_draft_btn.click()
    assert not errors and workspace.review_decision_combo.isEnabled()
    assert panel.uav_cv_review_draft["decision"] == "needs_rework"
    workspace.workspace_tabs.setCurrentWidget(workspace.apply_page)
    workspace.show()
    store = UavCvRunStore.at(folder, session_id=panel.uav_cv_session_id)
    return module, panel, workspace, store, errors


def _choose(qtbot, workspace, decision):
    combo = workspace.review_decision_combo
    assert combo.isEnabled()
    index = combo.findData(decision)
    assert index >= 0
    qtbot.keyClick(combo, Qt.Key.Key_Home)
    for _ in range(index):
        qtbot.keyClick(combo, Qt.Key.Key_Down)
    assert combo.currentData() == decision


@pytest.mark.parametrize("decision", ["accepted", "rejected", "needs_rework"])
def test_choice_only_changes_draft_until_explicit_apply(qtbot, tmp_path, monkeypatch, decision):
    _, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch)
    old = panel.uav_cv_review_draft
    before = deepcopy(old)
    files = _files(store.layout.root)
    _choose(qtbot, workspace, decision)
    assert not errors and old == before
    draft = panel.uav_cv_review_draft
    assert draft == {**before, "decision": decision}
    workspace.refresh_from_panel()
    workspace.retranslate_ui()
    assert panel.uav_cv_review_draft is draft
    assert workspace.review_decision_combo.currentData() == decision
    assert _files(store.layout.root) == files and store.list_review_decisions() == ()
    assert not getattr(panel, "uav_cv_markup_promotion_patch", None)
    workspace.apply_review_draft_btn.click()
    assert not errors
    rows = store.list_review_decisions()
    assert len(rows) == 1 and rows[0].decision == decision
    assert rows[0].decision_id == before["decision_id"]
    assert rows[0].markup_candidate_id == before["markup_candidate_id"]
    assert rows[0].run_ref == panel.uav_cv_stored_run["run_ref"]
    assert panel.uav_cv_review_draft is None
    assert not workspace.review_decision_combo.isEnabled()
    assert not getattr(panel, "uav_cv_markup_promotion_result", None)


def test_new_decisions_append_without_reviving_old_acceptance(qtbot, tmp_path, monkeypatch):
    module, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch)
    ids = []
    expected = []
    for decision in ("accepted", "rejected", "needs_rework", "accepted"):
        if ids:
            workspace.prepare_review_draft_btn.click()
        draft = panel.uav_cv_review_draft
        assert draft["decision"] == "needs_rework"  # Never carry acceptance forward.
        assert draft["decision_id"] not in ids
        ids.append(draft["decision_id"])
        _choose(qtbot, workspace, decision)
        workspace.apply_review_draft_btn.click()
        assert not errors and panel.uav_cv_markup_promotion_patch is None
        expected.append(decision)
        assert [r.decision for r in store.list_review_decisions()] == expected
        if decision == "accepted":
            patch = module.prepare_uav_cv_markup_promotion_patch(panel)
            assert patch["decision_id"] == ids[-1]
        else:
            with pytest.raises(ValueError, match="accepted"):
                module.prepare_uav_cv_markup_promotion_patch(panel)
    assert len(set(ids)) == 4
    assert not getattr(panel, "uav_cv_markup_promotion_result", None)


def test_other_selected_candidate_cannot_apply_the_old_draft(qtbot, tmp_path, monkeypatch):
    _, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch, multiple=True)
    _choose(qtbot, workspace, "accepted")
    draft = panel.uav_cv_review_draft
    before = deepcopy(draft)
    files = _files(store.layout.root)
    workspace.markup_candidate_combo.setCurrentIndex(2)
    assert panel.uav_cv_selected_markup_candidate_id != draft["markup_candidate_id"]
    assert not workspace.review_decision_combo.isEnabled()
    workspace.apply_review_draft_btn.click()
    assert len(errors) == 1 and isinstance(errors[0][-1], ValueError)
    assert _files(store.layout.root) == files and store.list_review_decisions() == ()
    assert panel.uav_cv_review_draft is draft and draft == before
    workspace.markup_candidate_combo.setCurrentIndex(1)
    assert workspace.review_decision_combo.isEnabled()
    assert workspace.review_decision_combo.currentData() == "accepted"


def test_busy_refresh_does_not_reenable_choice_or_write_a_decision(qtbot, tmp_path, monkeypatch):
    _, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch)
    draft = panel.uav_cv_review_draft
    files = _files(store.layout.root)
    workspace._set_job_controls(running=True)
    workspace.refresh_from_panel()
    assert not workspace.review_decision_combo.isEnabled()
    workspace.review_decision_changed(1)  # A late slot invocation is a no-op.
    assert panel.uav_cv_review_draft is draft
    assert _files(store.layout.root) == files and not errors
    workspace._set_job_controls(running=False)
    assert workspace.review_decision_combo.isEnabled()
    assert workspace.review_decision_combo.currentData() == "needs_rework"


def test_duplicate_retry_does_not_clear_a_prepared_patch(qtbot, tmp_path, monkeypatch):
    module, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch)
    _choose(qtbot, workspace, "accepted")
    workspace.apply_review_draft_btn.click()
    assert not errors
    patch = module.prepare_uav_cv_markup_promotion_patch(panel)
    # Reproduce a retry with an already appended identity, not a new decision.
    retry = store.list_review_decisions()[0].to_dict()
    panel.uav_cv_review_draft = retry
    workspace.refresh_from_panel()
    files = _files(store.layout.root)
    workspace.apply_review_draft_btn.click()
    assert len(errors) == 1 and isinstance(errors[0][-1], FileExistsError)
    assert panel.uav_cv_markup_promotion_patch is patch
    assert panel.uav_cv_review_draft is retry
    assert _files(store.layout.root) == files
    assert len(store.list_review_decisions()) == 1


def test_lost_store_binding_blocks_a_late_choice(qtbot, tmp_path, monkeypatch):
    _, panel, workspace, store, errors = _ready(qtbot, tmp_path, monkeypatch)
    draft = panel.uav_cv_review_draft
    files = _files(store.layout.root)
    # Simulate a context change before the next UI refresh/choice signal.
    panel.uav_cv_store_root = ""
    workspace.review_decision_combo.setCurrentIndex(
        workspace.review_decision_combo.findData("accepted")
    )
    assert not workspace.review_decision_combo.isEnabled()
    assert panel.uav_cv_review_draft is draft and draft["decision"] == "needs_rework"
    assert _files(store.layout.root) == files and not errors
