"""Empty source restoration excludes counters, populated state retains affinity."""

from types import SimpleNamespace

import pytest

from application_test_lab.state_audit import StateAudit, canvas_signature


@pytest.fixture
def canvas():
    revision = ["runtime-project:0@source:0"]
    value = SimpleNamespace(
        elements_map={}, features_map={}, edges_map={}, hidden_element_ids=set(), hidden_feature_ids=set(),
        hidden_edge_ids=set(), image_source=None, geometry_source_revision_token=lambda: revision[0],
    )
    return value, revision


def test_restored_empty_canvas_passes_after_monotonic_generation_changes(canvas):
    value, revision = canvas
    audit = StateAudit()
    audit.watch("canvas", lambda: canvas_signature(value))
    revision[0] = "runtime-project:1@source:2"
    assert canvas_signature(value)["source"] is None
    assert audit.verify()[0]["passed"]


def test_existing_image_still_requires_exact_source_identity(canvas):
    value, revision = canvas
    value.image_source = object()
    audit = StateAudit()
    audit.watch("canvas", lambda: canvas_signature(value))
    revision[0] = "different source"
    assert not audit.verify()[0]["passed"]
    value.image_source = None
    assert not audit.verify()[0]["passed"]


@pytest.mark.parametrize("kind", ["element", "feature", "edge"])
def test_geometry_without_image_still_requires_source_affinity(canvas, kind):
    value, revision = canvas
    if kind == "element":
        value.elements_map["one"] = SimpleNamespace(x1=1, y1=2, x2=3, y2=4, name="one", description_human="", properties={})
    elif kind == "feature":
        value.features_map["one"] = SimpleNamespace(geometry=SimpleNamespace(type="rect", x=1, y=2, w=3, h=4))
    else:
        value.edges_map["one"] = object()
    audit = StateAudit()
    audit.watch("canvas", lambda: canvas_signature(value))
    revision[0] = "different geometry source"
    assert not audit.verify()[0]["passed"]
