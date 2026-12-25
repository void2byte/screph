import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.markup_types import (
    catalog_for_mode,
    quick_create_markup_type_ref,
    validate_markup_type_ref,
)
from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict,
    screen_element_to_dict,
)


def test_catalog_for_mode_switches_visible_type_set_without_fallback():
    general = catalog_for_mode(AppMode.GENERAL)
    uav = catalog_for_mode("uav")
    gui = catalog_for_mode(AppMode.GUI_AUTOMATION)

    assert general.catalog_id == "general_image"
    assert "OBJECT" in general.type_ids
    assert uav.catalog_id == "uav"
    assert "TRACK_GROUP" in uav.type_ids
    assert gui.catalog_id == "gui_automation"
    # Only structural kinds; what an element is for goes to its description.
    assert gui.type_ids == ("REGION", "SELECTION_AREA", "IMAGE", "CONTAINER")

    with pytest.raises(ValueError, match="Unknown markup catalog mode"):
        catalog_for_mode("unknown_mode")


def test_removed_gui_label_types_migrate_to_a_plain_region():
    from screen_selector.cv.markup_types import migrate_removed_gui_markup_type
    assert migrate_removed_gui_markup_type("button", "gui_automation", "BUTTON") == (
        "generic", "gui_automation", "REGION")
    assert migrate_removed_gui_markup_type("icon", "", "") == ("generic", "", "")
    assert migrate_removed_gui_markup_type("", "gui_automation", "TABLE_CELL") == (
        "generic", "gui_automation", "REGION")
    kept = ("selection_area", "gui_automation", "SELECTION_AREA")
    assert migrate_removed_gui_markup_type(*kept) == kept
    # Other catalogs keep their own kinds, even with the same name.
    assert migrate_removed_gui_markup_type("generic", "general_image", "TEXT") == (
        "generic", "general_image", "TEXT")


def test_loading_an_old_element_drops_its_gui_label_type():
    from screen_selector.selector.domain.models import ElementType
    from screen_selector.selector.persistence.serializers import screen_element_from_dict
    element = screen_element_from_dict({
        "id": "7", "uuid_val": "u7", "name": "Save", "description_human": "Save button",
        "element_type": "button", "type_namespace": "screph.gui_automation",
        "type_catalog_id": "gui_automation", "type_id": "BUTTON",
        "bounding_box": {"x1": 1, "y1": 2, "width": 3, "height": 4},
        "geometry": {"schema_version": "screph.geometry.v1", "type": "rect", "space": "screenshot_raw_px",
                     "units": "px", "origin": "top_left", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4},
                     "closed": True, "geometry_revision": 0,
                     "source": {"revision": "r", "size_px": {"w": 10, "h": 10}}},
    })
    assert element.element_type is ElementType.GENERIC
    assert (element.type_catalog_id, element.type_id) == ("gui_automation", "REGION")
    assert element.description_human == "Save button"


def test_validate_markup_type_ref_rejects_cross_catalog_silent_remap():
    assert validate_markup_type_ref(catalog_id="uav", type_id="vehicle") == {
        "type_namespace": "screph.uav",
        "type_catalog_id": "uav",
        "type_id": "VEHICLE",
    }

    with pytest.raises(ValueError, match="Unknown markup type"):
        validate_markup_type_ref(catalog_id="uav", type_id="BUTTON")


def test_quick_create_selection_area_type_switches_by_catalog():
    assert quick_create_markup_type_ref(
        catalog_id="gui_automation",
        purpose="selection_area",
    ).to_dict() == {
        "type_namespace": "screph.gui_automation",
        "type_catalog_id": "gui_automation",
        "type_id": "SELECTION_AREA",
    }
    assert quick_create_markup_type_ref(
        catalog_id="uav",
        purpose="selection_area",
    ).to_dict() == {
        "type_namespace": "screph.uav",
        "type_catalog_id": "uav",
        "type_id": "AOI",
    }
    assert quick_create_markup_type_ref(
        catalog_id="industrial",
        purpose="selection_area",
    ).type_id == "MEASUREMENT_ZONE"
    assert quick_create_markup_type_ref(
        catalog_id="ground_robotics",
        purpose="selection_area",
    ).type_id == "MAP_REGION"

    with pytest.raises(ValueError, match="No quick-create markup type"):
        quick_create_markup_type_ref(catalog_id="uav", purpose="button")


def test_screen_element_serializes_mode_specific_markup_type_fields():
    element = ScreenElement(
        10,
        20,
        40,
        60,
        id="el_1",
        element_type=ElementType.GENERIC,
        type_namespace="screph.uav",
        type_catalog_id="uav",
        type_id="VEHICLE",
    )

    payload = screen_element_to_dict(element)
    loaded = screen_element_from_dict(payload)

    assert payload["type_namespace"] == "screph.uav"
    assert payload["type_catalog_id"] == "uav"
    assert payload["type_id"] == "VEHICLE"
    assert loaded.type_namespace == "screph.uav"
    assert loaded.type_catalog_id == "uav"
    assert loaded.type_id == "VEHICLE"
