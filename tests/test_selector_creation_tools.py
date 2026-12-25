import pytest

from screen_selector.selector.application.creation_tools import (
    ALL_CREATION_INTERACTION_MODES,
    CREATION_INTENT_CATALOG,
    CREATION_MODE_BY_SPEC,
    FEATURE_KIND_BY_CREATION_MODE,
    CreationIntent,
    CreationSpec,
    creation_modes_for,
    creation_spec,
    creation_spec_for_mode,
    interaction_mode_for_creation,
    is_creation_interaction_mode,
    learning_handoff_for_creation_mode,
    learning_handoff_properties_for_creation_mode,
    learning_handoff_route_from_properties,
    validate_creation_catalog,
)
from screen_selector.shared.enums import InteractionMode


def test_creation_catalog_is_complete_and_bidirectional():
    validate_creation_catalog()

    expected_count = sum(
        len(descriptor.allowed_shapes)
        for descriptor in CREATION_INTENT_CATALOG
    )

    assert len(CREATION_MODE_BY_SPEC) == expected_count == 29
    assert len(ALL_CREATION_INTERACTION_MODES) == expected_count
    for (intent, shape), mode in CREATION_MODE_BY_SPEC.items():
        spec = creation_spec_for_mode(mode)
        assert spec is not None
        assert spec.intent is intent
        assert spec.shape == shape
        assert interaction_mode_for_creation(intent, shape) is mode


def test_creation_specs_normalize_shapes_without_invalid_combinations():
    assert creation_spec(CreationIntent.ELEMENT, "polygon").shape == "polygon"
    assert creation_spec(CreationIntent.FEATURE_REGION, "path").shape == "path"
    assert creation_spec(CreationIntent.FEATURE_PIXEL, "polygon").shape == "point"
    assert creation_spec(CreationIntent.FEATURE_PATTERN, "ellipse").shape == "rect"
    assert creation_spec(CreationIntent.FEATURE_TARGET, "rect").shape == "point"

    with pytest.raises(ValueError, match="invalid for creation intent"):
        CreationSpec(CreationIntent.FEATURE_PIXEL, "polygon")


def test_creation_mode_detection_accepts_enum_value_and_enum_name():
    for value in (
        InteractionMode.CREATE_FEATURE_POLYGON,
        "create_feature_polygon",
        "CREATE_FEATURE_POLYGON",
    ):
        assert is_creation_interaction_mode(value)
        assert creation_spec_for_mode(value).intent is CreationIntent.FEATURE_REGION

    assert not is_creation_interaction_mode(InteractionMode.SELECT)
    assert creation_spec_for_mode("unknown") is None


def test_feature_kind_mapping_is_derived_from_creation_specs():
    assert FEATURE_KIND_BY_CREATION_MODE[InteractionMode.PICK_PIXEL] == "pixel"
    assert FEATURE_KIND_BY_CREATION_MODE[
        InteractionMode.CREATE_FEATURE_ELLIPSE
    ] == "region"
    assert FEATURE_KIND_BY_CREATION_MODE[InteractionMode.CAPTURE_PATTERN] == "pattern"
    assert FEATURE_KIND_BY_CREATION_MODE[InteractionMode.CREATE_REGION_GRID] == (
        "region_grid"
    )
    assert FEATURE_KIND_BY_CREATION_MODE[InteractionMode.SET_FEATURE_TARGET] == (
        "target"
    )


def test_runtime_mode_groups_are_derived_by_intent_and_shape():
    assert creation_modes_for(
        intents=(CreationIntent.SELECTION_AREA,),
    ) == {
        InteractionMode.CREATE_SELECTION_AREA,
        InteractionMode.CREATE_SELECTION_AREA_ELLIPSE,
        InteractionMode.CREATE_SELECTION_AREA_POLYGON,
        InteractionMode.CREATE_SELECTION_AREA_LASSO,
        InteractionMode.CREATE_SELECTION_AREA_MAGNETIC_LASSO,
    }
    assert creation_modes_for(
        intents=(CreationIntent.ELEMENT, CreationIntent.FEATURE_REGION),
        shapes=("ellipse",),
    ) == {
        InteractionMode.CREATE_ELLIPSE,
        InteractionMode.CREATE_FEATURE_ELLIPSE,
    }


def test_dataset_area_modes_keep_geometry_and_route_downstream_intent():
    direct = interaction_mode_for_creation(CreationIntent.DATASET_AREA, "polygon")
    processed = interaction_mode_for_creation(
        CreationIntent.ROI_DATASET_AREA,
        "magnetic_path",
    )

    assert direct is InteractionMode.CREATE_DATASET_AREA_POLYGON
    assert processed is InteractionMode.CREATE_ROI_DATASET_AREA_MAGNETIC_LASSO
    assert learning_handoff_for_creation_mode(direct) == "dataset_direct"
    assert learning_handoff_for_creation_mode(processed) == "roi_result_to_dataset"
    assert learning_handoff_for_creation_mode(InteractionMode.CREATE) == ""
    assert learning_handoff_properties_for_creation_mode(processed) == {
        "learning_handoff": {
            "format": "screph.learning-canvas-handoff.v1",
            "route": "roi_result_to_dataset",
        }
    }
    assert (
        learning_handoff_route_from_properties(
            learning_handoff_properties_for_creation_mode(direct)
        )
        == "dataset_direct"
    )
    assert learning_handoff_route_from_properties(
        {"learning_handoff": {"format": "unknown", "route": "dataset_direct"}}
    ) == ""
