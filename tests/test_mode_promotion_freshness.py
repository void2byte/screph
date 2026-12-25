"""A promotion draft must not outlive the candidate it was prepared from."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from screen_selector.cv.ground_robotics.domain.markup import (
    map_ground_robotics_evidence_to_markup_refs,
)
from screen_selector.cv.ground_robotics.domain.review import (
    GroundRoboticsReviewDecision,
)
from screen_selector.cv.ground_robotics.workflow_status import (
    GROUND_ROBOTICS_DEV_WORKSPACE_ENV,
)
from screen_selector.cv.mode_markup import ModeMarkupRefPackage, make_mode_markup_ref
from screen_selector.cv.panel.ground_robotics_workspace import (
    apply_ground_robotics_cv_markup_promotion_patch,
    prepare_ground_robotics_cv_markup_promotion_patch,
)
from screen_selector.cv.panel.gui_automation_workspace import (
    apply_gui_automation_cv_markup_promotion_patch,
    prepare_gui_automation_cv_markup_promotion_patch,
)

_MODES = {
    "gui_automation": (
        prepare_gui_automation_cv_markup_promotion_patch,
        apply_gui_automation_cv_markup_promotion_patch,
    ),
    "ground_robotics": (
        prepare_ground_robotics_cv_markup_promotion_patch,
        apply_ground_robotics_cv_markup_promotion_patch,
    ),
}


@pytest.fixture(autouse=True)
def _ground_robotics_workspace(monkeypatch):
    monkeypatch.setenv(GROUND_ROBOTICS_DEV_WORKSPACE_ENV, "1")


def _candidate_package(mode):
    if mode == "ground_robotics":
        return map_ground_robotics_evidence_to_markup_refs(
            {"obstacles": [{
                "obstacle_id": "candidate_A", "confidence": 0.9,
                "bbox": {"x": 7, "y": 9, "w": 15, "h": 17},
            }]},
            source_id="source_A",
            artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
        ).to_dict()
    ref = make_mode_markup_ref(
        source_id="source_A", catalog_id=mode, type_value="REGION",
        evidence_kind="object_detection", evidence_id="candidate_A",
        geometry={
            "type": "bbox", "space": "image_px",
            "bbox": {"x": 7, "y": 9, "width": 15, "height": 17},
        },
        properties={"confidence": 0.9},
    )
    return ModeMarkupRefPackage(
        source_id="source_A", type_catalog_id=mode, refs=(ref,)
    ).to_dict()


def _panel(mode):
    package = _candidate_package(mode)
    (ref,) = package["refs"]
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_A", "source_id": "source_A",
        "markup_candidate_id": ref["markup_candidate_id"],
        "type_catalog_id": mode, "type_id": ref["type_id"],
        "decision": "accepted", "notes": "Accepted A",
    }
    if mode == "ground_robotics":
        review["schema_version"] = GroundRoboticsReviewDecision.schema_version
        review["artifact_ref"] = "artifacts/obstacles.jsonl"

    @contextmanager
    def transaction():
        yield

    elements = {}
    canvas = SimpleNamespace(
        elements_cache=elements,
        canonical_markup_apply_transaction=transaction,
        create_element=lambda element: elements.setdefault(element.id, element),
    )
    panel = SimpleNamespace(
        canvas_controller=canvas, mw=SimpleNamespace(canvas_controller=canvas)
    )
    setattr(panel, f"{mode}_cv_markup_refs", package)
    setattr(panel, f"{mode}_cv_markup_refs_ref", "sources/source_A/markup_refs.json")
    setattr(panel, f"{mode}_cv_review_decision", review)
    return panel


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("change", ["geometry", "properties", "review", "store_ref"])
def test_changed_candidate_or_review_is_refused_before_any_mutation(mode, change):
    prepare, apply = _MODES[mode]
    panel = _panel(mode)
    patch = prepare(panel)
    ref = getattr(panel, f"{mode}_cv_markup_refs")["refs"][0]
    if change == "geometry":
        ref["geometry"]["bbox"]["x"] = 70
    elif change == "properties":
        ref["properties"]["confidence"] = 0.1
    elif change == "review":
        getattr(panel, f"{mode}_cv_review_decision")["notes"] = "Different review"
    else:
        setattr(panel, f"{mode}_cv_markup_refs_ref", "sources/other/markup_refs.json")

    with pytest.raises(ValueError, match="does not match the current candidate"):
        apply(panel)

    assert panel.canvas_controller.elements_cache == {}
    assert getattr(panel, f"{mode}_cv_markup_promotion_patch") == patch


@pytest.mark.parametrize("mode", _MODES)
def test_unchanged_draft_is_applied_with_its_own_identity(mode):
    prepare, apply = _MODES[mode]
    panel = _panel(mode)
    payload = deepcopy(prepare(panel)["operations"][0]["payload"])

    apply(panel)

    (target,) = panel.canvas_controller.elements_cache.values()
    assert (target.x1, target.y1) == (7, 9)
    assert target.uuid_val == payload["uuid_val"]


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("reference", ["", "sources/source_A/markup_refs.json"])
def test_agent_draft_with_its_own_name_is_still_applied(mode, reference):
    """An agent names the target; the package link is optional in its draft."""
    prepare, apply = _MODES[mode]
    panel = _panel(mode)
    setattr(panel, f"{mode}_cv_markup_refs_ref", reference)
    patch = prepare(panel)
    patch["operations"][0]["payload"]["name"] = "Save button"
    setattr(panel, f"{mode}_cv_markup_promotion_patch", patch)
    setattr(panel, f"{mode}_cv_markup_refs_ref", "sources/source_A/markup_refs.json")

    apply(panel)

    (target,) = panel.canvas_controller.elements_cache.values()
    assert target.name == "Save button"

