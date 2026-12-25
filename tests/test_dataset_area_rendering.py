from __future__ import annotations

import os
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPainter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.dataset_annotations import (
    DATASET_ANNOTATION_FORMAT,
)
from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.rendering.dataset_presentation import (dataset_presentation)
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import (ElementRendererView)
from ui_common.dataset_colors import dataset_color

_APP = QApplication.instance() or QApplication([])


class _RecordingRenderer(ElementRendererView):
    def __init__(self):
        super().__init__()
        self.shape_colors: list[str] = []
        self.shape_styles = []
        self.badges: list[tuple[str, str]] = []

    def _draw_element_shape(self, painter, element, rect, gtype):
        self.shape_colors.append(painter.pen().color().name())
        self.shape_styles.append(painter.pen().style())

    def _draw_dataset_badge(self, painter, element, caption, color, *, scale_factor):
        self.badges.append((caption, color.name()))


def _element(*, bound=True, annotated=True, route="dataset_direct"):
    properties = {
        "learning_handoff": {
            "format": "screph.learning-canvas-handoff.v1",
            "route": route,
        }
    }
    if bound:
        properties["learning_dataset"] = {
            "format": DATASET_BINDING_FORMAT,
            "dataset_id": "dataset:parts",
            "task_ref": "classification.single_label.v1",
            "name": "Parts",
        }
    if annotated:
        properties["learning_annotation"] = {
            "format": DATASET_ANNOTATION_FORMAT,
            "dataset_id": "dataset:parts",
            "class_id": "class:bolt",
            "class_name": "Bolt",
        }
    return ScreenElement(
        10, 20, 80, 70, id="area", uuid_val="area", properties=properties
    )


def _paint(renderer, element, **kwargs):
    image = QImage(160, 120, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    renderer.draw_elements(painter, {element.id: element}, **kwargs)
    painter.end()


def test_dataset_color_is_stable_and_name_independent():
    assert (
        dataset_color("dataset:parts").name() == dataset_color("dataset:parts").name()
    )
    assert (
        dataset_color("dataset:parts").name() != dataset_color("dataset:other").name()
    )


def test_imported_dataset_area_has_identity_caption_and_stable_frame_color():
    element = _element()
    assert dataset_presentation(element).caption == "Датасет: Parts\nКласс: Bolt"
    renderer = _RecordingRenderer()
    _paint(renderer, element)

    assert renderer.badges == [
        ("Датасет: Parts\nКласс: Bolt", dataset_color("dataset:parts").name())
    ]
    assert dataset_color("dataset:parts").name() in renderer.shape_colors


def test_route_only_dataset_area_gets_pending_caption_and_distinct_frame():
    element = _element(bound=False, annotated=False)
    assert dataset_presentation(element).caption == "Датасет · ожидает импорта"
    renderer = _RecordingRenderer()
    _paint(renderer, element)

    assert renderer.badges == [("Датасет · ожидает импорта", "#a855f7")]
    assert "#a855f7" in renderer.shape_colors


def test_dataset_frame_keeps_hue_when_selected_and_blue_multi_selection_cue():
    element = _element()
    renderer = _RecordingRenderer()
    _paint(
        renderer,
        element,
        selected_element_id=element.id,
        multi_selected_element_ids={element.id},
    )

    hue = dataset_color("dataset:parts").name()
    assert hue in renderer.shape_colors
    assert "#38bdf8" in renderer.shape_colors


@pytest.mark.parametrize(
    "state",
    (
        {},
        {"selected_element_id": "area"},
        {"highlighted_element_ids": {"area"}},
        {"multi_selected_element_ids": {"area"}},
    ),
)
def test_dataset_pattern_survives_selection_and_hover(state):
    renderer = _RecordingRenderer()
    _paint(renderer, _element(), **state)
    assert Qt.PenStyle.DashDotLine in renderer.shape_styles
