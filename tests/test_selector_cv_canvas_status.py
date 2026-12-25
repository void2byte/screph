import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.ui.canvas.rendering.projection_builder import (_cv_context_annotations)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import (ElementRendererView)
from screen_selector.selector.ui.cv_panel import CVPanel
from screen_selector.shared.selection_context import SelectionContextToken


_APP = QApplication.instance() or QApplication([])


class _RecordingElementRenderer(ElementRendererView):
    def __init__(self):
        super().__init__()
        self.shape_pen_colors = []

    def _draw_element_shape(self, painter, element, rect, gtype):
        self.shape_pen_colors.append(painter.pen().color().name())


def _element(element_id: str) -> ScreenElement:
    return ScreenElement(10, 20, 80, 50, id=element_id, uuid_val=f"u-{element_id}")


def test_selected_structural_area_uses_neutral_teal_instead_of_cv_red():
    area = mark_as_selection_area(_element("area"))
    renderer = _RecordingElementRenderer()
    image = QImage(120, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)

    renderer.draw_elements(painter, {area.id: area}, selected_element_id=area.id)
    painter.end()

    assert "#2dd4bf" in renderer.shape_pen_colors
    assert "#ff0000" not in renderer.shape_pen_colors


def test_multi_selection_blue_dash_is_drawn_over_red_active_frame():
    first = _element("first")
    second = _element("second")
    renderer = _RecordingElementRenderer()
    image = QImage(120, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)

    renderer.draw_elements(
        painter,
        {first.id: first, second.id: second},
        selected_element_id=second.id,
        multi_selected_element_ids={first.id, second.id},
    )
    painter.end()

    assert renderer.shape_pen_colors == [
        "#38bdf8",
        "#000000",
        "#ff0000",
        "#38bdf8",
    ]


def test_canvas_cv_annotation_projection_excludes_geometry_only_container():
    area = mark_as_selection_area(_element("area"))
    roi = _element("roi")
    panel = SimpleNamespace(
        canvas_cv_context_annotations=lambda: {
            area.id: "invalid",
            roi.id: "Current CV ROI",
        }
    )
    controller = SimpleNamespace(
        main_window_logic=SimpleNamespace(cv_panel_widget=panel)
    )

    annotations = _cv_context_annotations(
        controller,
        {area.id: area, roi.id: roi},
    )

    assert annotations == {roi.id: "Current CV ROI"}


def test_cv_panel_reports_only_image_backed_active_roi_context():
    area = mark_as_selection_area(_element("area"))
    roi = _element("roi")
    elements = {area.id: area, roi.id: roi}
    fake_panel = SimpleNamespace(
        panel_role=CVPanelRole.MAIN_ROI,
        _history_manager=SimpleNamespace(
            active_context=SelectionContextToken(element_id=roi.id)
        ),
        mw=SimpleNamespace(
            selection_manager=SimpleNamespace(
                get_element_by_id=lambda element_id: elements.get(element_id)
            )
        ),
    )

    assert CVPanel.active_cv_roi_element_id(fake_panel) == roi.id

    fake_panel._history_manager.active_context = SelectionContextToken(
        element_id=area.id
    )
    assert CVPanel.active_cv_roi_element_id(fake_panel) == ""


def test_cv_badge_tooltip_hit_box_tracks_canvas_scale():
    roi = _element("roi")
    view = CanvasWidgetView()
    view.elements_to_draw = {roi.id: roi}
    view.cv_context_annotations = {roi.id: "Current CV ROI"}
    view.scale_factor = 2.0
    badge = view.element_renderer.cv_badge_rect(roi, scale_factor=2.0)
    center = badge.center()

    tooltip = view._tooltip_presenter._cv_context_tooltip_at(view,
        QPointF(center.x() * 2.0, center.y() * 2.0)
    )

    assert tooltip == "Current CV ROI"


def test_cv_badge_is_half_size_and_sits_above_frame():
    roi = _element("roi")

    badge = ElementRendererView.cv_badge_rect(roi)

    assert badge.width() == 12.0
    assert badge.height() == 7.5
    assert badge.right() == float(roi.x2)
    assert badge.bottom() == float(roi.y1) - 2.0


def test_cv_badge_draws_roi_text_without_background_plate():
    roi = _element("roi")
    renderer = ElementRendererView()
    painter = MagicMock()

    renderer._draw_cv_badge(painter, roi, scale_factor=1.0)

    painter.setBrush.assert_not_called()
    painter.drawRoundedRect.assert_not_called()
    painter.drawText.assert_called_once()
    assert painter.drawText.call_args.args[2] == "ROI"
    assert painter.setPen.call_args.args[0].name() == renderer.selected_color.name()
