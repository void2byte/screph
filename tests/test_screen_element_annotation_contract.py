import pytest

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict,
    screen_element_to_dict,
)


def test_screen_element_has_one_human_annotation_field():
    element = ScreenElement(0, 0, 10, 10, description_human="Save button")

    assert element.description_human == "Save button"
    assert not hasattr(element, "main_annotation")
    assert not hasattr(element, "voice_annotation_text")
    assert "voice_annotation_text" not in screen_element_to_dict(element)


def test_removed_voice_annotation_field_is_rejected():
    with pytest.raises(ValueError, match="voice_annotation_text"):
        screen_element_from_dict(
            {
                "id": "1",
                "bounding_box": {
                    "x1": 0,
                    "y1": 0,
                    "width": 10,
                    "height": 10,
                },
                "voice_annotation_text": "obsolete value",
            }
        )


def test_removed_voice_annotation_constructor_argument_is_rejected():
    with pytest.raises(TypeError, match="voice_annotation_text"):
        ScreenElement(  # type: ignore[call-arg]
            0,
            0,
            10,
            10,
            voice_annotation_text="obsolete value",
        )
