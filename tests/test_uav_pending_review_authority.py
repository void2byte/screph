"""Current journal review must authorize a pending patch, not a cached decision.

These project tests use real store/DTO/JSONL operations. Provider and the Canvas
admission boundary are explicit doubles: passing is not a successful apply.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from screen_selector.cv.agent_contracts import CVModeAgentOutcome
from screen_selector.cv.panel import uav_workspace as workspace
from screen_selector.cv.uav.domain.manifests import UavCvSessionManifest
from screen_selector.cv.uav.domain.markup import UavMarkupRef, UavMarkupRefPackage
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.runs import UavCvRun
from screen_selector.cv.uav.store import UavCvRunStore

RUN_ID = "run_1"
RUN_REF = "runs/run_1/run.json"
CANDIDATE_ID = "candidate-a"
ARTIFACT_REF = "artifacts/markup_refs.json"


def _decision(identity, state="accepted", **changes):
    return replace(UavReviewDecision(
        decision_id=identity, run_id=RUN_ID, run_ref=RUN_REF,
        artifact_ref=ARTIFACT_REF, markup_candidate_id=CANDIDATE_ID,
        decision=state,
    ), **changes)


@pytest.fixture
def journal(tmp_path):
    # Typed disk fixture, not a CV run or a call to store.persist.
    store = UavCvRunStore.at(tmp_path / "uav", session_id="review-session")
    store.layout.ensure()
    for run_id in (RUN_ID, "run_2"):
        run_path = store.layout.root / f"runs/{run_id}/run.json"
        artifact_path = run_path.parent / ARTIFACT_REF
        artifact_path.parent.mkdir(parents=True)
        package = UavMarkupRefPackage(
            run_id=run_id, plan_id="plan_1",
            refs=tuple(UavMarkupRef(
                markup_candidate_id=candidate, run_id=run_id, action_id="detect",
                evidence_kind="detection", evidence_id=f"det-{candidate}",
                frame_id="frame_1", type_id="OBJECT_CANDIDATE",
                source_artifact_ref=ARTIFACT_REF,
                geometry={"space": "frame_px", "bbox": {
                    "x": 1, "y": 2, "width": 3, "height": 4,
                }},
            ) for candidate in (CANDIDATE_ID, "candidate-b")),
        )
        artifact_path.write_text(json.dumps(package.to_dict()), encoding="utf-8")
        run = UavCvRun(run_id=run_id, plan_id="plan_1", status="completed",
                       artifact_refs={"markup_refs": ARTIFACT_REF})
        run_path.write_text(json.dumps(run.to_dict()), encoding="utf-8")
    manifest = UavCvSessionManifest(
        session_id=store.session_id, run_refs=(RUN_REF, "runs/run_2/run.json"),
    )
    store.layout.manifest_path.write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    return store


def _panel(journal, cached=None, cache_field="uav_cv_review_decision"):
    panel = SimpleNamespace(
        uav_cv_store_root=str(journal.layout.root), uav_cv_session_id=journal.session_id,
        uav_cv_run={"run_id": RUN_ID},
        uav_cv_selected_markup_candidate_id=CANDIDATE_ID,
    )
    if cached is not None:
        setattr(panel, cache_field, cached.to_dict())
    return panel


def _files(store):
    return {p.relative_to(store.layout.root).as_posix(): p.read_bytes()
            for p in store.layout.root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
@pytest.mark.parametrize("field", ["uav_cv_review_decision", "uav_cv_review_draft",
                                    "uav_review_decision", "uav_review_draft"])
def test_journal_refusal_overrides_cache_and_draft(journal, state, field):
    accepted = journal.append_review_decision(_decision("A"))
    panel = _panel(journal, accepted, field)
    journal.append_review_decision(_decision("B", state))
    before = deepcopy(vars(panel)), _files(journal)
    with pytest.raises(ValueError, match="requires an accepted"):
        workspace._accepted_uav_review_for_promotion(panel)
    assert (vars(panel), _files(journal)) == before


@pytest.mark.parametrize("field", ["uav_cv_review_decision", "uav_cv_review_draft"])
def test_reacceptance_returns_exact_latest_payload_without_changing_cache(journal, field):
    accepted = journal.append_review_decision(_decision("A"))
    panel = _panel(journal, accepted, field)
    journal.append_review_decision(_decision("B", "rejected"))
    latest = journal.append_review_decision(_decision(
        "C", notes="explicit correction", created_at="2000-01-01T00:00:00Z",
        edited_geometry={"bbox": {"x": 9, "y": 8, "width": 7, "height": 6}},
    ))
    journal.append_review_decision(_decision("other-candidate", "rejected",
                                              markup_candidate_id="candidate-b"))
    journal.append_review_decision(_decision("other-run", "rejected", run_id="run_2",
                                              run_ref="runs/run_2/run.json"))
    before = deepcopy(vars(panel)), _files(journal)
    actual = workspace._accepted_uav_review_for_promotion(panel)
    assert actual == latest.to_dict()
    assert (vars(panel), _files(journal)) == before
    # Returned parsed metadata is not an alias of the cached dictionary.
    actual["edited_geometry"]["bbox"]["x"] = 100
    assert (vars(panel), _files(journal)) == before


@pytest.mark.parametrize("use_cache", [False, True])
def test_selected_identity_resolves_without_latest_run_fallback(journal, use_cache):
    a = journal.append_review_decision(_decision("A"))
    b = journal.append_review_decision(_decision("B", markup_candidate_id="candidate-b"))
    panel = _panel(journal, a if use_cache else None)
    panel.uav_cv_selected_markup_candidate_id = "candidate-b"
    assert workspace._accepted_uav_review_for_promotion(panel) == b.to_dict()
    assert panel.uav_cv_run == {"run_id": RUN_ID}


def test_current_run_not_old_cache_selects_journal_scope(journal):
    a = journal.append_review_decision(_decision("A"))
    b = journal.append_review_decision(_decision("B", run_id="run_2",
                                                  run_ref="runs/run_2/run.json"))
    panel = _panel(journal, a)
    panel.uav_cv_run = {"run_id": "run_2"}
    assert workspace._accepted_uav_review_for_promotion(panel) == b.to_dict()


def test_cache_can_supply_lookup_ids_but_not_edited_review_content(journal):
    a = journal.append_review_decision(_decision("A"))
    panel = _panel(journal, a)
    del panel.uav_cv_run
    del panel.uav_cv_selected_markup_candidate_id
    panel.uav_cv_review_decision["notes"] = "not in journal"
    assert workspace._accepted_uav_review_for_promotion(panel) == a.to_dict()


@pytest.mark.parametrize("broken", ["missing_journal", "empty_journal", "corrupt_journal",
                                    "missing_manifest", "wrong_session", "unknown_run"])
def test_persisted_failure_never_falls_back_to_cached_acceptance(journal, broken):
    a = journal.append_review_decision(_decision("A"))
    panel = _panel(journal, a)
    path = journal.layout.review_dir / "decisions.jsonl"
    if broken == "missing_journal":
        path.unlink()
    elif broken == "empty_journal":
        path.write_text("", encoding="utf-8")
    elif broken == "corrupt_journal":
        path.write_text("{broken\n", encoding="utf-8")
    elif broken == "missing_manifest":
        journal.layout.manifest_path.unlink()
    elif broken == "wrong_session":
        panel.uav_cv_session_id = "another-session"
    else:
        panel.uav_cv_run = {"run_id": "unknown"}
    before = deepcopy(vars(panel)), _files(journal)
    with pytest.raises(ValueError):
        workspace._accepted_uav_review_for_promotion(panel)
    assert (vars(panel), _files(journal)) == before


@pytest.mark.parametrize("missing", ["uav_cv_store_root", "uav_cv_session_id"])
def test_partial_store_binding_cannot_use_transient_path(journal, missing):
    panel = _panel(journal, journal.append_review_decision(_decision("A")))
    delattr(panel, missing)
    with pytest.raises(ValueError, match="store_root and session_id"):
        workspace._accepted_uav_review_for_promotion(panel)


@pytest.mark.parametrize("missing", ["run", "candidate"])
def test_missing_lookup_identity_does_not_select_latest_history(journal, missing):
    journal.append_review_decision(_decision("A"))
    panel = _panel(journal)
    delattr(panel, "uav_cv_run" if missing == "run" else "uav_cv_selected_markup_candidate_id")
    before = deepcopy(vars(panel))
    with pytest.raises(ValueError, match="requires run_id and markup_candidate_id"):
        workspace._accepted_uav_review_for_promotion(panel)
    assert vars(panel) == before


@pytest.mark.parametrize("later_ref,blocked", [("", True), ("runs/other/run.json", False)])
def test_journal_matching_preserves_empty_run_ref_semantics(journal, later_ref, blocked):
    a = journal.append_review_decision(_decision("A"))
    # Historical row written explicitly: current append fills/rejects run_ref.
    row = _decision("B", "rejected", run_ref=later_ref).to_dict()
    with (journal.layout.review_dir / "decisions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    if blocked:
        with pytest.raises(ValueError, match="requires an accepted"):
            workspace._accepted_uav_review_for_promotion(_panel(journal, a))
    else:
        assert workspace._accepted_uav_review_for_promotion(_panel(journal, a)) == a.to_dict()


def test_artifact_review_is_not_candidate_wildcard(journal):
    a = journal.append_review_decision(_decision("A"))
    journal.append_review_decision(_decision("artifact", "rejected",
                                              markup_candidate_id="", target_ref=RUN_ID))
    assert workspace._accepted_uav_review_for_promotion(_panel(journal, a)) == a.to_dict()


@pytest.mark.parametrize("state", ["accepted", "rejected", "needs_rework"])
def test_unbound_transient_behavior_is_preserved(state):
    payload = _decision("A", state).to_dict()
    panel = SimpleNamespace(uav_cv_review_draft=payload)
    if state == "accepted":
        assert workspace._accepted_uav_review_for_promotion(panel) == payload
    else:
        with pytest.raises(ValueError, match="requires an accepted"):
            workspace._accepted_uav_review_for_promotion(panel)


def _patch(decision_id, operation="create"):
    # Explicit provider double, now including the operation required by the gate.
    patch = {
        "markup_candidate_id": CANDIDATE_ID, "decision_id": decision_id,
        "target_kind": "element", "target_ref": "canonical-target", "operation": operation,
        "expected_target_revision": "sha256:" + "a" * 64 if operation == "update" else "",
    }

    patch["operations"] = [{
        "operation": operation, "target_kind": "element", "target_ref": "canonical-target",
        "expected_target_revision": patch["expected_target_revision"],
        "payload": {
            "id": "canonical-target", "uuid_val": "11111111-1111-4111-8111-111111111111",
            "geometry": {"space": "frame_px", "bbox": {"x": 1, "y": 2, "width": 3, "height": 4}},
            "properties": {"review": {"decision_id": decision_id}},
        },
    }]
    return patch


@pytest.fixture
def provider_input(monkeypatch):
    state = SimpleNamespace(expected=None, calls=[], diagnostics=())
    monkeypatch.setattr(workspace, "_current_uav_plan_for_provider", lambda _: None)

    class Provider:
        def build_snapshot(self, **kwargs):
            state.calls.append(("snapshot", deepcopy(kwargs)))
            return {"context_revision": "review-current"}

        def apply(self, command):
            assert command.expected_context_revision == "review-current"
            state.calls.append(("apply", deepcopy(command.payload)))
            return CVModeAgentOutcome(
                status="failed" if state.diagnostics else "applied",
                payload={"promotion_patch": deepcopy(state.expected)},
                diagnostics=state.diagnostics,
            )

    monkeypatch.setattr(workspace, "UavCvAgentProvider", Provider)
    return state


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("old_id", ["A", "", None])
def test_old_or_missing_decision_id_is_rejected_before_provider(provider_input, operation, old_id):
    patch = _patch(old_id, operation)
    if old_id is None:
        del patch["decision_id"]
    provider_input.expected = _patch("C", operation)
    with pytest.raises(ValueError, match="decision_id"):
        workspace._validate_uav_promotion_patch_for_apply(
            SimpleNamespace(), patch, _decision("C").to_dict(),
        )
    assert provider_input.calls == []


@pytest.mark.parametrize("field", ["decision_id", "markup_candidate_id", "target_kind",
                                   "target_ref", "operation", "expected_target_revision"])
def test_provider_returned_identity_and_existing_guards_are_checked(provider_input, field):
    patch = _patch("C", "update")
    provider_input.expected = {**patch, field: "different"}
    with pytest.raises(ValueError, match=field):
        workspace._validate_uav_promotion_patch_for_apply(
            SimpleNamespace(), patch, _decision("C").to_dict(),
        )


def test_provider_failure_remains_failure(provider_input):
    provider_input.diagnostics = ({"code": "test.rejected", "message": "Explicit refusal"},)
    with pytest.raises(ValueError, match="test.rejected"):
        workspace._validate_uav_promotion_patch_for_apply(
            SimpleNamespace(), _patch("C"), _decision("C").to_dict(),
        )


class _CanvasBoundaryReached(Exception):
    pass


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("state", ["rejected", "needs_rework", "accepted"])
def test_pending_apply_uses_latest_review_before_canvas(journal, provider_input, monkeypatch,
                                                        operation, state):
    a = journal.append_review_decision(_decision("A"))
    panel = _panel(journal, a)
    panel.uav_cv_markup_promotion_patch = _patch("A", operation)
    canvas_calls = []

    def canvas_boundary(_):
        canvas_calls.append("reached")
        raise _CanvasBoundaryReached

    monkeypatch.setattr(workspace, "_canvas_controller_for_promotion", canvas_boundary)
    provider_input.expected = _patch("A", operation)
    # Positive control: actual entrypoint reaches Canvas acquisition, no mutation.
    with pytest.raises(_CanvasBoundaryReached):
        workspace.apply_uav_cv_markup_promotion_patch(panel)
    assert canvas_calls == ["reached"]
    canvas_calls.clear()
    provider_input.calls.clear()
    current = journal.append_review_decision(_decision(
        "C", state, notes="new decision",
        edited_geometry={"bbox": {"x": 8, "y": 7, "width": 6, "height": 5}},
    ))
    provider_input.expected = _patch("C", operation)
    before = deepcopy(vars(panel)), _files(journal)
    with pytest.raises(ValueError):
        workspace.apply_uav_cv_markup_promotion_patch(panel)
    assert not canvas_calls and not provider_input.calls
    assert (vars(panel), _files(journal)) == before
    if state == "accepted":
        # Admission fields for C pass; no new geometry is constructed here.
        panel.uav_cv_markup_promotion_patch = _patch("C", operation)
        with pytest.raises(_CanvasBoundaryReached):
            workspace.apply_uav_cv_markup_promotion_patch(panel)
        assert provider_input.calls[-1][1]["review_decision"] == current.to_dict()
        assert _files(journal) == before[1]
