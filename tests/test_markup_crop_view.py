"""Images shown cropped to their markup: the rule, the previews and the Canvas."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QScrollArea, QWidget

from screen_selector.cv.timeline.presentation_toolbar import TimelinePresentationToolbar
from screen_selector.cv.timeline.stored_thumbnail_loader import read_thumbnail
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.markup_crop_view import (
    MAX_IMAGE_CHOICES, MIN_MARGIN_PX, MarkupCropChoices, clip_rect, markup_crop_rect, padded_rect,
)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.widgets.pasteboard import CanvasPasteboard
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from tests.test_image_edit_agent import _window


def test_the_shown_part_is_the_markup_with_a_margin_of_at_least_twenty_pixels():
    assert MIN_MARGIN_PX == 20
    # Small markup: the minimum margin on every side.
    assert markup_crop_rect([(100, 100, 300, 200)], (1920, 1080)) == (80, 80, 240, 140)
    # Several frames: the box around the outermost ones; larger markup gets 5 % of its larger side.
    assert markup_crop_rect([(200, 300, 400, 400), (600, 500, 1200, 900)], (1920, 1080)) == (
        150, 250, 1100, 700)
    # The margin stops at the image edge.
    assert markup_crop_rect([(5, 5, 60, 40)], (200, 100)) == (0, 0, 80, 60)
    # Nothing to crop: no markup, markup over the whole image, or markup outside the image.
    assert markup_crop_rect([], (200, 100)) is None
    assert markup_crop_rect([(0, 0, 200, 100)], (200, 100)) is None
    assert markup_crop_rect([(10, 10, 190, 90)], (200, 100)) is None  # the margin reaches every edge
    assert markup_crop_rect([(500, 500, 600, 600)], (200, 100)) is None
    assert markup_crop_rect([(float("nan"), 0, 1, 1), ("x", 0, 1, 1), (9, 9, 3, 3)], (200, 100)) is None
    # A single pixel (a pixel feature) is markup too.
    assert padded_rect((50, 50, 51, 51)) == (30, 30, 41, 41)
    assert clip_rect((30, 30, 41, 41), (0, 0)) is None


def test_an_image_pinned_on_canvas_keeps_its_choice_when_all_images_are_switched():
    choices = MarkupCropChoices()
    assert not choices.enabled_for("a") and choices.choice_for("a") is None
    everything = choices.with_all_images(True)
    assert everything.enabled_for("a") and everything.enabled_for("b")
    # The user shows one image whole on Canvas ...
    pinned = everything.with_image("a", False)
    assert not pinned.enabled_for("a") and pinned.enabled_for("b") and pinned.choice_for("a") is False
    # ... and switching all images off and on again does not touch it.
    assert not pinned.with_all_images(False).with_all_images(True).enabled_for("a")
    # A pin equal to the common choice is still a pin.
    same = MarkupCropChoices().with_image("a", False).with_all_images(True)
    assert not same.enabled_for("a")
    # Removing the pin makes the image follow all images again.
    assert pinned.with_image("a", None).enabled_for("a") and pinned.without_images().enabled_for("a")
    assert pinned.with_image("", True) is pinned
    assert MarkupCropChoices.from_payload(pinned.to_payload()) == pinned
    assert MarkupCropChoices.from_payload({"all_images": "yes", "images": [["a", 1], ["b"], "c"]}) == (
        MarkupCropChoices())
    crowded = MarkupCropChoices()
    for index in range(MAX_IMAGE_CHOICES + 5):
        crowded = crowded.with_image(f"image{index}", True)
    assert len(crowded.images) == MAX_IMAGE_CHOICES and crowded.choice_for("image0") is None
    assert crowded.choice_for(f"image{MAX_IMAGE_CHOICES + 4}") is True


def _picture(width=400, height=200):
    """Grey image with a red block at (100, 50, 100, 60)."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#808080"))
    painter = QPainter(image)
    painter.fillRect(100, 50, 100, 60, QColor("#ff0000"))
    painter.end()
    return image


def test_a_preview_is_cut_from_the_full_image_before_it_is_scaled(tmp_path):
    image = _picture()
    region = QRect(90, 40, 120, 80)
    file = tmp_path / "frame.png"
    assert image.save(str(file))
    for source in (image, file):
        whole = read_thumbnail(source, QSize(192, 108))
        assert (whole.width(), whole.height()) == (192, 96)
        cut = read_thumbnail(source, QSize(192, 108), region)
        # The region keeps its pixels and its own shape; a preview is never enlarged.
        assert (cut.width(), cut.height()) == (120, 80)
        assert cut.pixelColor(60, 40).name() == "#ff0000" and cut.pixelColor(3, 3).name() == "#808080"
        # A region larger than the target is scaled down by its own shape.
        wide = read_thumbnail(source, QSize(96, 54), QRect(0, 20, 300, 150))
        assert (wide.width(), wide.height()) == (96, 48)
        # A region over the edge is clipped; one outside the image is ignored.
        small = read_thumbnail(source, QSize(192, 108), QRect(100, 50, 40, 30))
        assert (small.width(), small.height()) == (40, 30) and small.pixelColor(0, 0).name() == "#ff0000"
        edge = read_thumbnail(source, QSize(192, 108), QRect(380, 180, 100, 100))
        assert (edge.width(), edge.height()) == (20, 20)
        assert read_thumbnail(source, QSize(192, 108), QRect(900, 900, 10, 10)).size() == whole.size()


class _View(QWidget):
    scale_factor = 1.0


def _scrolled(qtbot, size=(1000, 800), viewport=(300, 200)):
    area = QScrollArea()
    qtbot.addWidget(area)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view = _View()
    view.resize(*size)
    area.setWidget(view)
    area.resize(*viewport)
    area.show()
    qtbot.waitExposed(area)
    return area, view


def test_the_shown_part_scrolls_like_the_whole_image(qtbot):
    area, view = _scrolled(qtbot)
    horizontal, vertical = area.horizontalScrollBar(), area.verticalScrollBar()
    assert (horizontal.minimum(), horizontal.maximum(), vertical.maximum()) == (0, 700, 600)
    pasteboard = CanvasPasteboard(view)
    # A shown part larger than the viewport leaves at most a quarter of the
    # viewport empty beyond an edge, the same margin as around a whole image.
    pasteboard.set_shown_rect(QRectF(200, 100, 500, 400))
    width, height = area.viewport().width(), area.viewport().height()  # scroll bars always shown
    assert (horizontal.minimum(), horizontal.maximum()) == (200 - width // 4, 700 - width + width // 4)
    assert (vertical.minimum(), vertical.maximum()) == (100 - height // 4, 500 - height + height // 4)
    horizontal.setValue(0)
    vertical.setValue(9999)
    assert (horizontal.value(), vertical.value()) == (200 - width // 4, 500 - height + height // 4)
    assert view.pos().x() == -horizontal.value() and view.pos().y() == -vertical.value()

    # The scroll area recomputes its ranges on every resize; the margin follows the scale.
    view.scale_factor = 2.0
    view.resize(2000, 1600)
    assert (horizontal.minimum(), horizontal.maximum()) == (400 - width // 4, 1400 - width + width // 4)
    assert (vertical.minimum(), vertical.maximum()) == (200 - height // 4, 1000 - height + height // 4)
    area.resize(500, 300)
    width, height = area.viewport().width(), area.viewport().height()
    assert (horizontal.minimum(), horizontal.maximum()) == (400 - width // 4, 1400 - width + width // 4)

    # A shown part smaller than the viewport may leave it by a quarter of the
    # viewport, never by more than three quarters of itself, even past the
    # widget's edge: here 200 x 100 at the scale 2.
    pasteboard.set_shown_rect(QRectF(0, 0, 100, 50))
    hidden_x, hidden_y = min(width // 4, 150), min(height // 4, 75)
    assert (horizontal.minimum(), horizontal.maximum()) == (200 - width - hidden_x, hidden_x)
    assert (vertical.minimum(), vertical.maximum()) == (100 - height - hidden_y, hidden_y)
    horizontal.setValue(horizontal.minimum())
    assert view.pos().x() == width - 200 + hidden_x

    # Without a crop the margin is around the whole image.
    pasteboard.set_shown_rect(None)
    assert (horizontal.minimum(), horizontal.maximum()) == (-(width // 4), 2000 - width + width // 4)
    assert (vertical.minimum(), vertical.maximum()) == (-(height // 4), 1600 - height + height // 4)
    view.resize(1000, 800)
    assert (horizontal.minimum(), horizontal.maximum()) == (-(width // 4), 1000 - width + width // 4)


def test_the_timeline_switch_appears_only_when_a_host_offers_it(qtbot):
    toolbar = TimelinePresentationToolbar()
    qtbot.addWidget(toolbar)
    toolbar.show()
    button = toolbar.markup_crop_button
    assert button.isHidden() and not button.isChecked()
    toggled, resets = [], []
    toolbar.markup_crop_toggled.connect(toggled.append)
    toolbar.markup_crop_reset_requested.connect(lambda: resets.append(True))
    toolbar.set_markup_crop(visible=True, checked=True, image_choices=2)
    assert button.isVisible() and button.isChecked() and button.text() == ""
    assert "не меньше 20 пикселей" in button.toolTip() and "отдельным выбором на Canvas: 2" in button.toolTip()
    assert toolbar.markup_crop_reset_action.isEnabled()
    button.click()
    toolbar.markup_crop_reset_action.trigger()
    assert toggled == [False] and resets == [True]
    toolbar.set_markup_crop(visible=True, checked=False)
    assert not toolbar.markup_crop_reset_action.isEnabled() and "отдельным выбором" not in button.toolTip()


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    item = _window(qtbot, monkeypatch, tmp_path)
    yield item
    item._closing_for_update = True
    item.close()


def _frame(window, qtbot, color, size=(400, 200)):
    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    receipt = window.screen_snip_controller.placement.place(image)
    canvas = window.canvas_controller
    qtbot.waitUntil(lambda: canvas.image_source is not None
                    and str(canvas.image_source.frame_ref or "") == receipt["frame_ref"]
                    and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
    return receipt


def _element(window, bounds, name):
    canvas = window.canvas_controller
    element = ScreenElement(*bounds, name=name, properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)
    return element


def _go(window, qtbot, receipt):
    canvas = window.canvas_controller
    window.screen_capture_widget.go_to_frame(receipt["frame_index"])
    qtbot.waitUntil(lambda: str(canvas.image_source.frame_ref or "") == receipt["frame_ref"], timeout=10000)


def test_two_switches_crop_the_canvas_and_the_previews_and_a_pinned_image_stays(window, qtbot):
    crop, view = window.markup_crop_view, window.canvas_view
    button, host = window.canvas_markup_crop_button, window.screen_capture_widget.get_timeline_presentation_host()
    toolbar = host.header_bar.presentation_toolbar
    controls = window.canvas_workspace.controls_widget.layout()
    assert controls.indexOf(button) == controls.indexOf(window.canvas_workspace.fit_all_button) + 1
    # The header places the view group of the toolbar among its own groups.
    assert toolbar.markup_crop_button.isVisibleTo(host.header_bar) and not crop.all_images
    assert not button.isEnabled()  # no image yet

    marked = _frame(window, qtbot, "#aa0000")
    _element(window, (100, 50, 200, 110), "left")
    _element(window, (180, 90, 260, 130), "right")
    empty = _frame(window, qtbot, "#00aa00")
    other = _frame(window, qtbot, "#0000aa")
    _element(window, (300, 100, 380, 180), "corner")
    qtbot.wait(crop.REFRESH_INTERVAL_MS + 60)
    assert view.image_crop_rect() is None and crop.thumbnail_region(0) is None

    # The timeline switch: every image with markup is shown cropped.
    toolbar.markup_crop_button.click()
    assert crop.all_images and toolbar.markup_crop_button.isChecked()
    assert crop.thumbnail_region(0) == (80, 30, 200, 120)
    assert crop.thumbnail_region(1) is None  # an image without markup stays whole
    assert crop.thumbnail_region(2) == (280, 80, 120, 120)  # clipped to the image by the loader
    assert view.image_crop_rect() == QRectF(280, 80, 120, 120)  # frame 3 is on Canvas
    assert button.isChecked() and crop.current_image_choice() is None

    # Fit shows what is shown, centred; scrolling keeps a quarter of it in view.
    qtbot.wait(40)
    scale = ZoomManager().fit_to_viewport(view, window.scroll_area)
    viewport = window.scroll_area.viewport()
    assert scale == pytest.approx(min(viewport.width() / 120, viewport.height() / 120), rel=0.02)
    centre = view.mapTo(viewport, view.map_canvas_to_widget(QPointF(340, 140)).toPoint())
    assert abs(centre.x() - viewport.width() / 2) <= 1 and abs(centre.y() - viewport.height() / 2) <= 1
    bar = window.scroll_area.horizontalScrollBar()
    assert bar.minimum() <= bar.value() <= bar.maximum()
    assert int(400 * scale) + 1 - bar.maximum() >= int(120 * scale) // 4

    # Other frames follow; the one without markup is whole and says why.
    _go(window, qtbot, empty)
    assert view.image_crop_rect() is None and button.isChecked()
    assert "нет разметки" in button.toolTip() and not crop.current_image_has_markup()
    _go(window, qtbot, marked)
    assert view.image_crop_rect() == QRectF(80, 30, 200, 120)

    # The Canvas switch pins this image whole ...
    button.click()
    assert not button.isChecked() and crop.current_image_choice() is False
    assert view.image_crop_rect() is None and crop.thumbnail_region(0) is None
    assert crop.thumbnail_region(2) == (280, 80, 120, 120) and crop.image_choice_count == 1
    assert "отдельно" in button.toolTip() and "Canvas: 1" in toolbar.markup_crop_button.toolTip()
    # ... and the timeline switch does not change it, off or on.
    toolbar.markup_crop_button.click()
    assert not crop.all_images and crop.thumbnail_region(2) is None and view.image_crop_rect() is None
    toolbar.markup_crop_button.click()
    assert crop.all_images and crop.thumbnail_region(0) is None and view.image_crop_rect() is None
    assert crop.thumbnail_region(2) == (280, 80, 120, 120)
    # The pin holds while other images are shown and after a return.
    _go(window, qtbot, other)
    assert view.image_crop_rect() == QRectF(280, 80, 120, 120) and button.isChecked()
    _go(window, qtbot, marked)
    assert view.image_crop_rect() is None and not button.isChecked()

    # "As all images" removes the pin; the reset of the timeline removes all pins.
    button.follow_all_action.trigger()
    assert crop.current_image_choice() is None and view.image_crop_rect() == QRectF(80, 30, 200, 120)
    button.click()
    assert crop.image_choice_count == 1
    toolbar.markup_crop_reset_action.trigger()
    assert crop.image_choice_count == 0 and button.isChecked()

    # Markup that moves changes the shown part without another fit.
    _element(window, (10, 150, 40, 190), "far")
    qtbot.wait(crop.REFRESH_INTERVAL_MS + 60)
    assert view.image_crop_rect() == QRectF(0, 30, 280, 170)
    assert crop.thumbnail_region(0) == (-10, 30, 290, 180)

    # The choice is kept for the next session.
    stored = MarkupCropChoices.from_payload(crop._local_state.load_markup_crop_view())
    assert stored.all_images and not stored.images


def test_the_image_layers_are_painted_inside_the_shown_part(window, qtbot):
    _frame(window, qtbot, "#aa0000")
    _element(window, (100, 50, 200, 110), "block")
    view, crop = window.canvas_view, window.markup_crop_view
    qtbot.wait(crop.REFRESH_INTERVAL_MS + 60)
    view.set_scale_factor(1.0)
    whole = view.grab().toImage()
    assert whole.pixelColor(10, 10).name() == "#aa0000" == whole.pixelColor(390, 190).name()
    crop.set_all_images(True)
    assert view.image_crop_rect() == QRectF(80, 30, 140, 100)
    view.set_scale_factor(1.0)
    assert (view.width(), view.height()) == (400, 200)  # the widget and its coordinates are unchanged
    shown = view.grab().toImage()
    assert shown.pixelColor(90, 40).name() == "#aa0000" == shown.pixelColor(215, 125).name()
    assert shown.pixelColor(10, 10).name() != "#aa0000" != shown.pixelColor(390, 190).name()
    assert view.map_widget_to_canvas(view.map_canvas_to_widget(view.image_crop_rect().topLeft())) == (
        view.image_crop_rect().topLeft())
    crop.set_all_images(False)
    assert view.image_crop_rect() is None
    assert view.grab().toImage().pixelColor(10, 10).name() == "#aa0000"


def test_both_switches_are_translated_in_the_contexts_the_code_uses(qtbot, qapp):
    from pathlib import Path
    from types import SimpleNamespace

    from PySide6.QtCore import QObject, QTranslator, Signal

    from screen_selector.selector.ui.canvas.workspace.markup_crop_button import CanvasMarkupCropButton

    class Port(QObject):
        changed = Signal()
        state = SimpleNamespace(key="frame", choice=None, cropped=True, markup=True)

        def current_image_key(self):
            return self.state.key

        def current_image_choice(self):
            return self.state.choice

        def current_image_cropped(self):
            return self.state.cropped

        def current_image_has_markup(self):
            return self.state.markup

        def set_current_image(self, _enabled):
            pass

    def cyrillic(text):
        return any("а" <= letter.lower() <= "я" for letter in text)

    root = Path(__file__).resolve().parents[1] / "i18n"
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(root / f"{locale}_auto.qm"))
        qapp.installTranslator(translator)
        try:
            toolbar = TimelinePresentationToolbar()
            qtbot.addWidget(toolbar)
            toolbar.set_markup_crop(visible=True, checked=True, image_choices=3)
            port = Port()
            button = CanvasMarkupCropButton(port, toolbar)
            shown = [toolbar.markup_crop_button.toolTip(), toolbar.markup_crop_reset_action.text(),
                     button.toolTip(), button.follow_all_action.text()]
            port.state = SimpleNamespace(key="frame", choice=False, cropped=False, markup=False)
            port.changed.emit()
            shown.append(button.toolTip())
            assert all(shown) and not any(cyrillic(text) for text in shown), (locale, shown)
            assert "20" in shown[0] and "3" in shown[0] and "3" in shown[1] and shown[2] != shown[4]
        finally:
            qapp.removeTranslator(translator)
