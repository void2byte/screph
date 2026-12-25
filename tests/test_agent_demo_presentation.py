from dataclasses import dataclass

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QPushButton, QWidget
from visual_authoring import GeometryBounds

from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from ui_common.image_region_review import ImageRegionReview


@dataclass(frozen=True)
class _Region:
    bounds: GeometryBounds
    shape: str = "rect"
    points: tuple = ()


def _paths(review):
    return [item for item in review.scene().items() if hasattr(item, "path")]


def test_staged_regions_start_hidden_and_reveal_progress_preserves_source(qtbot):
    review = ImageRegionReview()
    qtbot.addWidget(review)
    review.resize(240, 180)
    image = QImage(800, 600, QImage.Format.Format_RGBA8888)
    regions = (
        _Region(GeometryBounds.from_xywh(100, 120, 200, 160)),
        _Region(GeometryBounds.from_xywh(420, 300, 120, 90)),
    )
    review.set_staged_regions(True)
    review.show_image(image, regions)
    assert review.regions == regions
    assert _paths(review) == []
    review.reveal_region(0, 0.5, label="bolt")
    partial = _paths(review)
    assert len(partial) == 1
    assert partial[0].path().boundingRect().width() == 100
    assert partial[0].path().boundingRect().height() == 80
    assert review.regions == regions
    review.reveal_region(0, 1.0, label="bolt")
    review.reveal_region(1, 1.0, label="nut")
    assert len(_paths(review)) == 2
    bounds = sorted(item.path().boundingRect().getRect() for item in _paths(review))
    assert bounds == [(100.0, 120.0, 200.0, 160.0), (420.0, 300.0, 120.0, 90.0)]
    assert review.regions == regions


def test_unstaged_review_keeps_existing_full_geometry(qtbot):
    review = ImageRegionReview()
    qtbot.addWidget(review)
    image = QImage(800, 600, QImage.Format.Format_RGBA8888)
    region = _Region(GeometryBounds.from_xywh(16, 24, 80, 60))
    review.show_image(image, (region,))
    assert review.regions == (region,)
    assert _paths(review)[0].path().boundingRect().getRect() == (16.0, 24.0, 80.0, 60.0)


class _Execution:
    parameters = {"animation_steps": 10, "animation_ms": 100}

    def __init__(self):
        self.cleanups = []
        self.cancelled = False

    def defer(self, callback, *args, **kwargs):
        self.cleanups.append((callback, args, kwargs))

    def cancel(self):
        self.cancelled = True

    def settle(self, _seconds):
        return None

    def wait(self, predicate, _label, _seconds):
        return predicate


def test_demo_presentation_progresses_cursor_and_clicks_real_button(qtbot):
    host = QWidget()
    host.resize(600, 500)
    host.show()
    qtbot.addWidget(host)
    button = QPushButton("Apply", host)
    button.move(20, 20)
    button.show()
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    execution = _Execution()
    presentation = DemoPresentation(execution, host)
    review = ImageRegionReview(host)
    review.setGeometry(20, 80, 500, 350)
    review.set_staged_regions(True)
    review.show_image(
        QImage(400, 300, QImage.Format.Format_RGBA8888),
        (_Region(GeometryBounds.from_xywh(40, 50, 200, 120)),),
    )
    review.show()

    reveal = presentation.reveal(review, 0, label="bolt")
    centers = []
    presentation.cursor.position_changed.connect(lambda point: centers.append(point))
    for condition in reveal:
        if condition is not None:
            qtbot.waitUntil(condition, timeout=2000)
    assert len(centers) >= 4
    assert centers[0].x() < centers[-1].x()
    assert centers[0].y() < centers[-1].y()
    with pytest.raises(StopIteration):
        while True:
            next(reveal)

    click = presentation.click(button)
    for _ in click:
        pass
    assert clicked == [True]
    presentation.close()


def test_presentation_click_has_visible_hold_and_cancel_releases_without_click(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(600, 500)
    observed = []

    class ObservedButton(QPushButton):
        def mousePressEvent(self, event):
            observed.append(event.position().toPoint())
            super().mousePressEvent(event)

    button = ObservedButton('Apply', host)
    button.move(20, 20)
    host.show()
    button.show()
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    execution = _Execution()
    execution.parameters = {**execution.parameters, "reduced_motion": True}
    presentation = DemoPresentation(execution, host)
    click_point = QPoint(8, 8)
    flow = presentation.click(button, position=lambda: click_point)
    assert next(flow) is None  # pointer movement
    destination = button.mapTo(host, click_point)
    assert presentation.cursor.position.x() == destination.x()
    assert presentation.cursor.position.y() == destination.y()
    assert next(flow) is None  # attention before press
    assert next(flow) is None  # held press
    assert observed == [click_point]
    assert button.isDown()
    assert clicked == []
    execution.cancelled = True
    flow.close()
    assert not button.isDown()
    assert clicked == []
    presentation.close()


def test_cursor_releases_a_control_deleted_by_the_action(qtbot):
    from shiboken6 import delete

    host = QWidget()
    host.resize(600, 500)
    qtbot.addWidget(host)
    button = QPushButton("Apply", host)
    host.show()
    presentation = DemoPresentation(_Execution(), host)
    for _ in presentation.point(button):
        pass
    assert presentation.cursor.isVisible()
    delete(button)
    presentation.cursor._refresh()
    assert not presentation.cursor.isVisible()
    presentation.close()


def test_annotation_caption_stays_outside_the_image(qtbot):
    host = QWidget()
    host.resize(1280, 800)
    qtbot.addWidget(host)
    review = ImageRegionReview(host)
    review.setGeometry(440, 100, 820, 600)
    review.set_staged_regions(True)
    review.show_image(QImage(400, 300, QImage.Format.Format_RGBA8888),
                      (_Region(GeometryBounds.from_xywh(40, 50, 200, 120)),))
    host.show()
    presentation = DemoPresentation(_Execution(), host)
    presentation.present("Объект 1", "велосипед")
    for _ in presentation.reveal(review, 0, "велосипед"):
        if _ is not None:
            qtbot.waitUntil(_, timeout=2000)
        assert not presentation.overlay.geometry().intersects(review.geometry())
    presentation.close()


def test_usage_caption_keeps_all_statistics_visible(qtbot):
    from llm.ui.usage import UsageDetailsDialog, UsageSnapshot

    dialog = UsageDetailsDialog(UsageSnapshot(total_tokens=96321, usage_complete=True), title="Usage")
    qtbot.addWidget(dialog)
    dialog.resize(640, 480)
    dialog.show()
    qtbot.waitExposed(dialog)
    presentation = DemoPresentation(_Execution(), dialog)
    presentation.present("Подробная статистика", "Вход, выход и кэш; неизвестная стоимость не заменяется нулём.")
    presentation.avoid(dialog.details_label)
    assert not presentation.overlay.geometry().intersects(dialog.details_label.geometry())
    assert "96 321" in dialog.details_label.text()
    presentation.close()
