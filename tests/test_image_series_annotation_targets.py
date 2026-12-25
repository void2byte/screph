from types import SimpleNamespace

from screen_selector.cv.results.cv_saver import append_image_to_element_series
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_IMAGE_SERIES_ENTRY_CREATED,
    TARGET_KIND_IMAGE_SERIES_ENTRY,
)
from screen_selector.selector.application.image_series_annotation_targets import (
    ANNOTATION_STATE_AUTO,
    ANNOTATION_STATE_HUMAN,
    ensure_image_series_annotation_target_id,
    image_series_annotation_target,
    refresh_image_series_annotation_state,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.persistence.serializers import (
    image_annotation_entry_from_dict,
    image_annotation_entry_to_dict,
)


def test_image_series_annotation_target_proxies_entry_annotation():
    element = ScreenElement(x1=0, y1=0, x2=10, y2=10, id="el_1")
    entry = ImageAnnotationEntry(image_path="view.png", annotation="old")

    target = image_series_annotation_target(element, entry)
    target.description_human = "new note"

    assert target.id == entry.annotation_target_id
    assert target.description_human == "new note"
    assert entry.annotation == "new note"
    assert entry.annotation_state == ANNOTATION_STATE_HUMAN
    assert entry.annotation_origin == "manual"
    assert entry.annotation_needs_review is False


def test_image_series_annotation_target_status_is_serialized():
    entry = ImageAnnotationEntry(image_path="view.png", annotation="0")
    ensure_image_series_annotation_target_id("el_1", entry)
    refresh_image_series_annotation_state(entry)

    payload = image_annotation_entry_to_dict(entry)
    loaded = image_annotation_entry_from_dict(payload)

    assert payload["annotation_target_id"].startswith("imgseries_el_1_")
    assert payload["annotation_state"] == ANNOTATION_STATE_AUTO
    assert payload["annotation_origin"] == "numeric_auto"
    assert payload["annotation_needs_review"] is True
    assert loaded.annotation_target_id == payload["annotation_target_id"]
    assert loaded.annotation_state == ANNOTATION_STATE_AUTO
    assert loaded.annotation_origin == "numeric_auto"
    assert loaded.annotation_needs_review is True


def test_append_image_to_element_series_can_request_voice_annotation():
    calls = []
    element = SimpleNamespace(id="el_1", image_series=[], properties={})
    canvas = SimpleNamespace(
        request_voice_annotation_for_action=lambda **kwargs: calls.append(kwargs)
        or True
    )
    main_window = SimpleNamespace(
        canvas_controller=canvas,
        info_panel_controller=SimpleNamespace(refresh_element_tree=lambda *_args: None),
        mark_dirty=lambda: None,
    )

    entry = append_image_to_element_series(
        main_window,
        element,
        "view.png",
        "auto label",
        "element_series_view",
        request_voice_annotation=True,
        voice_annotation_action=ACTION_IMAGE_SERIES_ENTRY_CREATED,
    )

    assert entry is element.image_series[0]
    assert entry.annotation_target_id.startswith("imgseries_el_1_")
    assert entry.annotation_state == ANNOTATION_STATE_AUTO
    assert entry.annotation_origin == "auto"
    assert entry.annotation_needs_review is True
    assert entry.annotation_request_action == ACTION_IMAGE_SERIES_ENTRY_CREATED
    assert entry.annotation_request_target_kind == TARGET_KIND_IMAGE_SERIES_ENTRY
    assert calls[0]["target_id"] == entry.annotation_target_id
    assert calls[0]["target_kind"] == TARGET_KIND_IMAGE_SERIES_ENTRY
    assert calls[0]["action"] == ACTION_IMAGE_SERIES_ENTRY_CREATED

    payload = image_annotation_entry_to_dict(entry)
    loaded = image_annotation_entry_from_dict(payload)
    assert payload["annotation_request_action"] == ACTION_IMAGE_SERIES_ENTRY_CREATED
    assert payload["annotation_request_target_kind"] == TARGET_KIND_IMAGE_SERIES_ENTRY
    assert loaded.annotation_request_action == ACTION_IMAGE_SERIES_ENTRY_CREATED
    assert loaded.annotation_request_target_kind == TARGET_KIND_IMAGE_SERIES_ENTRY
