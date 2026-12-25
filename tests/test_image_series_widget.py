from PySide6.QtCore import QPoint, Qt
import pytest
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.selector.ui.info_panel.views import image_series_widget as widget_module
from screen_selector.selector.ui.info_panel.views.image_series_widget import (
    ImageSeriesWidget,
    _OutputTile,
    _RunCard,
)


@pytest.fixture(scope="module", autouse=True)
def _application(qapp):
    return qapp


def test_mask_thumbnails_preserve_discrete_pixel_values():
    assert (
        widget_module._thumbnail_transformation_mode("mask")
        == Qt.TransformationMode.FastTransformation
    )
    assert (
        widget_module._thumbnail_transformation_mode("cutout")
        == Qt.TransformationMode.SmoothTransformation
    )

    image = QImage(2, 1, QImage.Format.Format_RGBA8888)
    image.setPixelColor(0, 0, QColor(0, 0, 0, 0))
    image.setPixelColor(1, 0, QColor(255, 255, 255, 255))
    prepared = widget_module._prepare_thumbnail_pixmap(
        QPixmap.fromImage(image),
        "mask",
    ).toImage()

    assert prepared.hasAlphaChannel() is False
    assert {prepared.pixelColor(x, 0).red() for x in range(prepared.width())} == {
        0,
        255,
    }


def test_image_series_widget_marks_entries_that_need_annotation_review():
    widget = ImageSeriesWidget()

    widget.update_list(
        [
            {
                "entry_ref": {"annotation_target_id": "imgseries_el_1_auto"},
                "annotation": "0",
                "annotation_needs_review": True,
                "outputs": [],
            },
            {
                "entry_ref": {"annotation_target_id": "imgseries_el_1_human"},
                "annotation": "Human note",
                "annotation_needs_review": False,
                "outputs": [],
            },
        ]
    )

    badges = widget.findChildren(QLabel, "InfoPanelAnnotationReviewBadge")

    assert [badge.text() for badge in badges] == ["!"]


def test_image_series_context_menus_use_non_blocking_popup(monkeypatch):
    popups = []
    accepted = []
    monkeypatch.setattr(
        widget_module,
        "popup_context_menu",
        lambda menu, pos: popups.append((menu, pos)),
    )

    class _Event:
        @staticmethod
        def pos():
            return QPoint(5, 6)

        @staticmethod
        def accept():
            accepted.append(True)

    run_card = _RunCard(
        {
            "entry_ref": {"cv_run_id": "run_1"},
            "annotation": "capture",
            "outputs": [],
        }
    )
    run_card.contextMenuEvent(_Event())

    output_tile = _OutputTile(
        {
            "image_path": "frame.png",
            "kind": "screenshot",
            "cv_run_id": "run_1",
        },
        {"annotation_target_id": "entry_1"},
    )
    output_tile.contextMenuEvent(_Event())

    assert len(popups) == 2
    assert accepted == [True, True]
