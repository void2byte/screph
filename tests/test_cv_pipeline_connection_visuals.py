from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage, QPainter

from screen_selector.cv.pipeline.models import StepSpec
from screen_selector.cv.pipeline.ui.step_card import _LinearFlowLink, StepCardWidget


def test_linear_flow_link_paints_direction_and_payload_badge(qtbot):
    link = _LinearFlowLink("mask")
    qtbot.addWidget(link)
    link.resize(180, 26)

    image = QImage(180, 26, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    try:
        link.render(painter, QPoint(0, 0))
    finally:
        painter.end()

    assert link.height() == 26
    assert link.accessibleName() == "Поток данных: MASK"


def test_step_card_shows_its_runtime_image_when_gallery_mode_is_enabled(qtbot):
    class Editor:
        get_spec = staticmethod(lambda: type("Spec", (), {"cv_mode": "general"})())

        def _select_step_id(self, _step_id):
            pass

        def toggle_step_settings_window(self, _step_id):
            pass

        def _on_step_enabled_changed(self, _step_id, _enabled):
            pass

    card = StepCardWidget(Editor(), StepSpec(id="step", type="canny"), False)
    qtbot.addWidget(card)
    card.resize(280, 320)
    preview = QImage(64, 32, QImage.Format.Format_ARGB32)
    preview.fill(0xFF557799)

    card.set_runtime_preview({"qimg": preview}, visible=True)

    assert not card.preview_label.isHidden()
    assert card.preview_label.pixmap() is not None
    assert not card.preview_label.pixmap().isNull()
