"""Pure operation-comparison contract; these fixtures do not execute a provider."""
from copy import deepcopy

import pytest

from screen_selector.cv.uav.promotion_payload import require_matching_uav_promotion_operations


RUN_REF = "runs/run-one/run.json"
PACKAGE = "artifacts/markup_refs.json"
ROOT_PACKAGE = "runs/run-one/artifacts/markup_refs.json"


def _patch(kind="element", linked=True):
    payload = {
        "id": "target", "name": "Reviewed target", "geometry": {"x": 12, "y": 8},
        "properties": {"run_id": "run-one", "markup_candidate_id": "candidate",
                       "geometry": {"space": "frame_px", "bbox": {"x": 12}},
                       "review": {"decision_id": "A", "created_at": "review-time"}},
    }
    if kind == "element":
        payload["uuid_val"] = "11111111-1111-4111-8111-111111111111"
    else:
        payload.update(created_at="2026-09-20T01:00:00+00:00",
                       updated_at="2026-09-20T01:00:01+00:00")
    patch = {
        "schema_version": "uav-markup-promotion.v2", "cv_mode": "uav",
        "apply_contract_schema_version": "screph-canonical-markup-apply-plan.v2",
        "operations": [{"operation": "create", "target_kind": kind,
                        "target_ref": "target", "payload": payload}],
    }
    if linked:
        patch["markup_refs_ref"] = PACKAGE
        payload["properties"].update(markup_refs_ref=PACKAGE, mode_package_ref=PACKAGE)
    return patch


def _links(patch, ref):
    patch["markup_refs_ref"] = ref
    patch["operations"][0]["payload"]["properties"].update(
        markup_refs_ref=ref, mode_package_ref=ref,
    )


def _check(actual, expected, *, run_ref=RUN_REF, rejects=False):
    before = deepcopy((actual, expected))
    if rejects:
        with pytest.raises(ValueError, match="UAV canonical markup payload"):
            require_matching_uav_promotion_operations(actual, expected, run_ref=run_ref)
    else:
        require_matching_uav_promotion_operations(actual, expected, run_ref=run_ref)
    assert (actual, expected) == before


@pytest.mark.parametrize("kind", ["element", "feature"])
@pytest.mark.parametrize("ref", [PACKAGE, ROOT_PACKAGE, ROOT_PACKAGE.replace("/", "\\")])
def test_equivalent_package_links_and_fresh_allocation_metadata(kind, ref):
    expected = _patch(kind)
    actual = deepcopy(expected)
    payload = actual["operations"][0]["payload"]
    if kind == "element":
        payload["uuid_val"] = "22222222-2222-4222-8222-222222222222"
    else:
        payload.update(created_at="2025-01-01T00:00:00Z", updated_at="2025-01-01T00:00:01Z")
    actual["apply_preview"] = {"state": "display-only"}
    _links(actual, ref)
    _check(actual, expected)


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_unlinked_operation_has_no_invented_evidence(kind):
    _check(_patch(kind, linked=False), _patch(kind, linked=False), run_ref="")


@pytest.mark.parametrize("path,value", [
    (("payload", "geometry", "x"), 42),
    (("payload", "properties", "geometry", "bbox", "x"), 42),
    (("payload", "properties", "review", "decision_id"), "B"),
    (("payload", "properties", "review", "created_at"), "other-review-time"),
    (("payload", "properties", "run_id"), "run-two"),
    (("payload", "parent_id"), "unreviewed-parent"),
    (("payload", "type_id"), "BUILDING"),
    (("payload", "name"), "unreviewed-name"),
    (("operation",), "update"),
    (("target_ref",), "another-target"),
    (("expected_target_revision",), "another-revision"),
])
def test_significant_fields_and_unknown_fields_are_not_discarded(path, value):
    expected = _patch()
    actual = deepcopy(expected)
    target = actual["operations"][0]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    _check(actual, expected, rejects=True)


@pytest.mark.parametrize("bad", [
    "runs/run-two/artifacts/markup_refs.json", "other/markup_refs.json",
    "/artifacts/markup_refs.json", "C:\\artifacts\\markup_refs.json",
    "https://example.invalid/markup_refs.json", "../artifacts/markup_refs.json", "",
])
def test_package_links_must_name_the_exact_expected_package(bad):
    expected = _patch()
    actual = deepcopy(expected)
    _links(actual, bad)
    _check(actual, expected, rejects=True)


def test_no_trusted_run_ref_means_no_root_relative_alias():
    expected = _patch()
    actual = deepcopy(expected)
    _links(actual, ROOT_PACKAGE)
    _check(actual, expected, run_ref="", rejects=True)
    _check(expected, deepcopy(expected), run_ref="")


@pytest.mark.parametrize("slot", ["outer", "markup_refs_ref", "mode_package_ref"])
def test_missing_or_conflicting_link_slot_cannot_be_ignored(slot):
    expected = _patch()
    actual = deepcopy(expected)
    if slot == "outer":
        del actual["markup_refs_ref"]
    else:
        actual["operations"][0]["payload"]["properties"][slot] = "other/markup_refs.json"
    _check(actual, expected, rejects=True)


@pytest.mark.parametrize("operations", [None, [], [{}, {}], [None], [{"payload": {}}]])
def test_malformed_operations_fail_closed(operations):
    expected = _patch()
    actual = {**expected, "operations": operations}
    _check(actual, expected, rejects=True)


@pytest.mark.parametrize("kind,field,value", [
    ("element", "uuid_val", "target"), ("element", "uuid_val", None),
    ("feature", "created_at", "not-a-date"),
    ("feature", "updated_at", "2026-09-20T00:00:00"),
])
def test_allocated_fields_are_validated_before_exclusion(kind, field, value):
    expected = _patch(kind)
    actual = deepcopy(expected)
    actual["operations"][0]["payload"][field] = value
    _check(actual, expected, rejects=True)


def test_invalid_json_and_boolean_numeric_substitution_are_rejected():
    expected = _patch()
    expected["operations"][0]["payload"]["geometry"]["x"] = 1
    actual = deepcopy(expected)
    actual["operations"][0]["payload"]["geometry"]["x"] = True
    _check(actual, expected, rejects=True)
    actual["operations"][0]["payload"]["geometry"]["x"] = float("nan")
    _check(actual, expected, rejects=True)
