from types import SimpleNamespace

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelineMappingService
from screen_selector.selector.application.authoring.frame_scope import markup_frame_indices, parse_source_frame_ref
from screen_selector.selector.domain.models import ScreenElement, ImageAnnotationEntry


def _element(identifier, parent=None, ordinal=None, revision="revision"):
    return ScreenElement(0, 0, 1, 1, id=identifier, parent_id=parent, properties={
        "geometry_source_frame_ref": f"asset@{revision}:{ordinal}" if ordinal is not None else "",
    })


def _feature(identifier, owner, ordinal):
    return SimpleNamespace(id=identifier, owner_element_id=owner,
                           properties={"geometry_source_frame_ref": f"asset@revision:{ordinal}"})


@pytest.fixture
def mapping():
    return TimelineMappingService(timeline_id="timeline", timeline_revision=1, clips=[
        {"clip_id": "first", "asset_id": "asset", "asset_revision_id": "revision",
         "source_start_frame": 10, "start_frame": 0, "end_frame": 4, "frame_count": 5},
        {"clip_id": "repeat", "asset_id": "asset", "asset_revision_id": "revision",
         "source_start_frame": 12, "start_frame": 8, "end_frame": 9, "frame_count": 2},
    ])


def test_branch_includes_descendants_and_owned_features_but_not_context_ancestors(mapping):
    elements = {item.id: item for item in (
        _element("ancestor", ordinal=10), _element("branch", "ancestor", 11),
        _element("child", "branch", 12), _element("sibling", "ancestor", 14),
    )}
    features = {item.id: item for item in (
        _feature("own", "branch", 13), _feature("foreign", "sibling", 14),
    )}
    assert markup_frame_indices(elements, features, "branch", mapping) == (1, 2, 3, 8, 9)
    assert markup_frame_indices(elements, features, None, mapping) == (0, 1, 2, 3, 4, 8, 9)
    assert markup_frame_indices(elements, features, "own", mapping) == (3, 9)
    assert markup_frame_indices(elements, features, "missing", mapping) == ()


def test_duplicates_project_once_and_obsolete_or_unbound_materials_do_not_guess(mapping, monkeypatch):
    bound = _element("bound", ordinal=12)
    duplicate = _element("duplicate", ordinal=12)
    invalid = _element("wrong-revision", ordinal=13, revision="old")
    unbound = _element("unbound")
    unbound.properties.update(geometry_source_ref="capture_000003.png", geometry_source_sha256="same-pixels")
    unbound.image_series.append(ImageAnnotationEntry("capture_000003.png", cv_metadata={"frame_index": 3}))
    elements = {item.id: item for item in (bound, duplicate, invalid, unbound)}
    calls = []
    original = mapping.project_source_refs

    def project(refs):
        batch = tuple(refs)
        calls.append(batch)
        return original(batch)

    monkeypatch.setattr(mapping, "project_source_refs", project)
    assert markup_frame_indices(elements, {}, None, mapping) == (2, 8)
    assert len(calls) == 1
    assert sorted(row.asset_revision_id for row in calls[0]) == ["old", "revision"]
    assert calls[0].count(SourceFrameRef("asset", "revision", 12)) == 1
    assert markup_frame_indices(elements, {}, "unbound", mapping) == ()
    assert markup_frame_indices(elements, {}, None, None) == ()


def test_branch_cycles_are_finite_and_fresh_mapping_changes_placement(mapping):
    elements = {item.id: item for item in (_element("a", "b", 11), _element("b", "a", 12))}
    assert markup_frame_indices(elements, {}, "a", mapping) == (1, 2, 8)
    changed = TimelineMappingService(timeline_id="timeline", timeline_revision=2, clips=[
        {"clip_id": "moved", "asset_id": "asset", "asset_revision_id": "revision",
         "source_start_frame": 10, "start_frame": 1000000, "end_frame": 1000004, "frame_count": 5},
    ])
    assert markup_frame_indices(elements, {}, "a", changed) == (1000001, 1000002)
    elements["b"].properties["geometry_source_frame_ref"] = "asset@revision:14"
    assert markup_frame_indices(elements, {}, "a", changed) == (1000001, 1000004)


@pytest.mark.parametrize("value", [None, 3, "", "3", "asset:3", "asset@:3", "@revision:3",
                                   "asset@revision:-1", "asset@revision:1.5", "asset@revision:",
                                   " @ :1", {"asset_id": "asset"}])
def test_frame_parser_rejects_missing_or_unqualified_identity(value):
    assert parse_source_frame_ref(value) is None


def test_frame_parser_keeps_exact_source_ordinal():
    assert parse_source_frame_ref("asset@revision:120") == SourceFrameRef("asset", "revision", 120)
