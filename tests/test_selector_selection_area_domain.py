import pytest

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import (
    ElementType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.selection_area import (
    SOURCE_MODE_GEOMETRY_ONLY,
    is_geometry_only_selection_area,
    is_selection_area,
    mark_as_selection_area,
    SelectionAreaMembershipPolicy,
    selection_area_contains_element,
    selection_area_contains_feature,
    selection_area_source_mode,
    unmark_selection_area,
)


def test_selection_area_marker_sets_semantic_contract():
    element = ScreenElement(0, 0, 100, 80, id="1")

    mark_as_selection_area(element)

    assert element.element_type == ElementType.SELECTION_AREA
    assert is_selection_area(element)
    assert is_geometry_only_selection_area(element)
    assert selection_area_source_mode(element) == SOURCE_MODE_GEOMETRY_ONLY
    assert element.properties["entity_kind"] == "selection_area"
    assert element.properties["selection_area"]["schema_version"] == 1
    assert SelectionAreaMembershipPolicy.from_element(element).collect_elements is True


def test_selection_area_can_be_converted_back_to_plain_element():
    element = mark_as_selection_area(ScreenElement(0, 0, 100, 80, id="1"))

    unmark_selection_area(element)

    assert element.element_type == ElementType.GENERIC
    assert not is_selection_area(element)
    assert "selection_area" not in element.properties
    assert "source_mode" not in element.properties


def test_selection_area_rejects_element_with_image_payload():
    element = ScreenElement(
        0,
        0,
        100,
        80,
        id="1",
        image_series=[ImageAnnotationEntry(image_path="frame.png")],
    )

    with pytest.raises(ValueError, match="image-bearing"):
        mark_as_selection_area(element)

    assert element.element_type == ElementType.GENERIC
    assert not is_selection_area(element)


def test_selection_area_can_be_detected_from_properties():
    element = ScreenElement(
        0,
        0,
        100,
        80,
        id="1",
        properties={"entity_kind": "selection_area"},
    )

    assert is_selection_area(element)


def test_selection_area_containment_supports_elements_and_features():
    lineage = {"geometry_source_revision": "test-source@1"}
    area = mark_as_selection_area(
        ScreenElement(0, 0, 100, 100, id="1", properties=lineage)
    )
    child = ScreenElement(10, 10, 30, 30, id="2", properties=lineage)
    outside = ScreenElement(90, 90, 130, 130, id="3", properties=lineage)
    region_feature = ImagePrimitiveFeature(
        id="feat_region",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 20, "y": 20, "w": 10, "h": 10},
            source_revision="test-source@1",
        ),
    )
    point_feature = ImagePrimitiveFeature(
        id="feat_point",
        kind=FeatureKind.PIXEL,
        point=FeaturePoint(5, 5),
        properties=lineage,
    )

    assert selection_area_contains_element(area, child)
    assert not selection_area_contains_element(area, outside)
    assert selection_area_contains_feature(area, region_feature)
    assert selection_area_contains_feature(area, point_feature)
