"""Project regression: real provider, geometry producer, store and validator.

No monkeypatch, AST extraction, fake imports, Canvas, runner or store.persist.
The typed evidence is synthetic. The store case uses real JSON/JSONL readers,
append_review_decision and promotion builder, not a user project round-trip.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.candidate_to_markup import canonical_markup_target_revision
from screen_selector.cv.panel import uav_workspace as workspace
from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
from screen_selector.cv.uav.domain.manifests import UavCvSessionManifest
from screen_selector.cv.uav.domain.markup import UavMarkupRef, UavMarkupRefPackage
from screen_selector.cv.uav.domain.promotion import promote_uav_markup_ref_to_canonical_markup
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.runs import UavCvRun
from screen_selector.cv.uav.store import UavCvRunStore
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryV1


RUN_REF = "runs/payload-gate/run.json"
PACKAGE_REF = "artifacts/markup_refs.json"


def _candidate_geometry(type_id, x):
    if type_id == "AOI":
        # REGION consumes the versioned geometry contract, not the element bbox shorthand.
        return GeometryV1.rect(
            GeometryBounds.from_xywh(x, 8, 20, 10), coordinate_space="frame_px",
        ).to_payload()
    return {"space": "frame_px", "bbox": {"x": x, "y": 8, "width": 20, "height": 10}}


@pytest.fixture(params=[("OBJECT_CANDIDATE", "create"), ("OBJECT_CANDIDATE", "update"),
                        ("AOI", "create"), ("AOI", "update")])
def prepared_candidate(request):
    type_id, operation = request.param
    ref = UavMarkupRef(
        markup_candidate_id="uav:payload-gate:detect:detection:one",
        run_id="payload-gate", action_id="detect",
        evidence_kind="aoi" if type_id == "AOI" else "detection", evidence_id="one",
        frame_id="frame-one", type_id=type_id,
        source_artifact_ref="artifacts/detections.jsonl",
        geometry=_candidate_geometry(type_id, 12),
    )
    review = UavReviewDecision(
        decision_id="accepted-one", run_id=ref.run_id, run_ref=RUN_REF,
        artifact_ref=ref.source_artifact_ref, markup_candidate_id=ref.markup_candidate_id,
        type_namespace=ref.type_namespace, type_catalog_id=ref.type_catalog_id,
        type_id=ref.type_id, decision="accepted", created_at="2026-09-20T00:00:00Z",
    )
    package = UavMarkupRefPackage(run_id=ref.run_id, plan_id="payload-plan", refs=(ref,))
    run = UavCvRun(
        run_id=ref.run_id, plan_id=package.plan_id, status="completed",
        artifact_refs={"markup_refs": PACKAGE_REF, "detections": ref.source_artifact_ref},
        outputs={"detect": {"artifacts": {"markup_refs": package.to_dict()}}},
    )
    kwargs = {"target_ref": "payload-target", "operation": operation}
    if operation == "update":
        # This is a real target revision, not proof of a live Canvas match.
        target = promote_uav_markup_ref_to_canonical_markup(ref, review, target_ref="payload-target").target
        kwargs["expected_target_revision"] = canonical_markup_target_revision(target)
    panel = SimpleNamespace(uav_cv_run=run.to_dict())
    decision = review.to_dict()
    outcome = UavCvAgentProvider().preview(CVModeAgentCommand(
        kind="cv.uav.prepare_markup_promotion_patch",
        payload={"plan": None, "run": panel.uav_cv_run, "review_decision": decision,
                 "markup_candidate_id": ref.markup_candidate_id, **kwargs},
    ))
    assert outcome.status == "preview", outcome.diagnostics
    assert not outcome.diagnostics
    patch = deepcopy(outcome.payload["promotion_patch"])
    assert patch["decision_id"] == review.decision_id
    assert patch["target_kind"] == ("feature" if type_id == "AOI" else "element")
    assert len(patch["operations"]) == 1
    return SimpleNamespace(panel=panel, ref=ref, review=review, decision=decision,
                           patch=patch, run=run, package=package, kwargs=kwargs)


def _validate_unchanged(case, patch, decision=None):
    decision = case.decision if decision is None else decision
    before = deepcopy((vars(case.panel), decision, patch))
    try:
        workspace._validate_uav_promotion_patch_for_apply(case.panel, patch, decision)
    finally:
        assert (vars(case.panel), decision, patch) == before
        assert not hasattr(case.panel, "canvas_controller")


def test_real_provider_patch_passes_real_validator_without_canvas(prepared_candidate):
    case = prepared_candidate
    # Each call reconstructs a UUID or feature timestamps; both must pass.
    _validate_unchanged(case, case.patch)
    _validate_unchanged(case, case.patch)


def test_changed_geometry_with_same_review_ids_is_rejected(prepared_candidate):
    case = prepared_candidate
    _validate_unchanged(case, case.patch)
    shifted = replace(case.ref, geometry=_candidate_geometry(case.ref.type_id, 42))
    other = promote_uav_markup_ref_to_canonical_markup(
        shifted, case.review, **case.kwargs,
    ).to_project_patch()
    changed = deepcopy(case.patch)
    changed["operations"] = deepcopy(other["operations"])
    # Keep valid package links; geometry, not an absent link, is the negative case.
    props = changed["operations"][0]["payload"]["properties"]
    props.update(markup_refs_ref=PACKAGE_REF, mode_package_ref=PACKAGE_REF)
    assert changed["operations"][0]["payload"]["geometry"] != case.patch["operations"][0]["payload"]["geometry"]
    assert {k: v for k, v in changed.items() if k != "operations"} == {
        k: v for k, v in case.patch.items() if k != "operations"
    }
    with pytest.raises(ValueError, match="canonical markup payload"):
        _validate_unchanged(case, changed)


def test_real_store_patch_and_provider_patch_agree_on_canonical_intent(prepared_candidate, tmp_path):
    case = prepared_candidate
    store = UavCvRunStore.at(tmp_path / "uav", session_id="payload-session")
    store.layout.ensure()
    run_path = store.layout.root / RUN_REF
    artifact_path = run_path.parent / PACKAGE_REF
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_text(json.dumps(case.package.to_dict()), encoding="utf-8")
    (run_path.parent / case.ref.source_artifact_ref).write_text("", encoding="utf-8")
    run_path.write_text(json.dumps(case.run.to_dict()), encoding="utf-8")
    manifest = UavCvSessionManifest(session_id=store.session_id, run_refs=(RUN_REF,))
    store.layout.manifest_path.write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    decision = store.append_review_decision(case.review).to_dict()
    patch = store.build_markup_promotion_patch(
        run_id=case.ref.run_id, markup_candidate_id=case.ref.markup_candidate_id, **case.kwargs,
    )
    assert patch["markup_refs_ref"] == "runs/payload-gate/artifacts/markup_refs.json"
    files = {p: p.read_bytes() for p in store.layout.root.rglob("*") if p.is_file()}
    _validate_unchanged(case, patch, decision)
    assert {p: p.read_bytes() for p in store.layout.root.rglob("*") if p.is_file()} == files


def test_other_run_package_is_not_an_allowed_reference_alias(prepared_candidate):
    case = prepared_candidate
    _validate_unchanged(case, case.patch)
    changed = deepcopy(case.patch)
    wrong = "runs/another-run/artifacts/markup_refs.json"
    changed["markup_refs_ref"] = wrong
    changed["operations"][0]["payload"]["properties"].update(
        markup_refs_ref=wrong, mode_package_ref=wrong,
    )
    with pytest.raises(ValueError, match="canonical markup payload"):
        _validate_unchanged(case, changed)
