"""The person points at the pixels of the source, whatever the scale and the offset of the picture."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from ai_agent.chat.frame_read import AgentSpot
from ai_agent.ui.agent_spots import POINT, RECT, AgentSpotBar, SpotImageView, spot_text


@pytest.fixture
def view(qtbot):
    view = SpotImageView()
    qtbot.addWidget(view)
    view.resize(420, 320)
    view.show()
    image = QImage(80, 60, QImage.Format.Format_RGB32)
    image.fill(QColor("gray"))
    view.set_image(image)
    view.drawn, view.touches = [], []
    view.spot_drawn.connect(lambda *spot: view.drawn.append(spot))
    view.touched.connect(lambda: view.touches.append(True))
    return view


def _at(view, x, y) -> QPoint:
    return view.mapFromScene(QPointF(x, y))


def _drag(qtbot, view, start, end):
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)


def test_a_point_and_a_rectangle_have_the_address_of_the_source(view, qtbot):
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_at(view, 10.5, 20.5))
    assert not view.drawn and view.touches  # without a mode the picture is only dragged
    view.set_spot_mode(POINT)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_at(view, 10.5, 20.5))
    view.set_source_grid((1.0, 1.0), (100, 200))  # a part of the source
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_at(view, 10.5, 20.5))
    view.set_source_grid((4.0, 4.0), (0, 0))  # a reduced picture
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_at(view, 10.5, 20.5))
    first, second, third = (points[0] for _kind, points in view.drawn)
    assert first == (10, 20) and second == (110, 220)
    assert abs(third[0] - 42) <= 1 and abs(third[1] - 82) <= 1
    view.drawn.clear()
    view.set_source_grid((1.0, 1.0), (0, 0))
    view.set_spot_mode(RECT)
    _drag(qtbot, view, _at(view, 30.5, 40.5), _at(view, 10.5, 20.5))  # in any direction
    assert view.drawn == [(RECT, ((10, 20), (31, 41)))]
    _drag(qtbot, view, _at(view, 60.5, 40.5), QPoint(5000, 5000))  # past the edge
    assert view.drawn[-1] == (RECT, ((60, 40), (80, 60)))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_at(view, 5.5, 5.5))
    assert len(view.drawn) == 2


def test_places_are_painted_and_survive_another_picture(view):
    clean = view.grab().toImage()
    view.set_spots((AgentSpot(POINT, ((10, 20),)), AgentSpot(RECT, ((30, 10), (60, 40)), "exclude")))
    assert view.grab().toImage() != clean
    marked = view.grab().toImage()
    view.set_image(view.image)
    assert view.grab().toImage() == marked


def test_the_row_offers_an_intent_only_for_a_mask(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    bar = AgentSpotBar(host)
    modes = []
    bar.mode_changed.connect(modes.append)
    bar.offer("", mask=True)
    bar.buttons[POINT].click()
    bar.buttons[RECT].click()
    assert modes[-1] == RECT and not bar.buttons[POINT].isChecked()
    bar.intent.setCurrentIndex(2)
    spot = bar.spot(POINT, ((3, 4),))
    assert spot == AgentSpot(POINT, ((3, 4),), "exclude") and "исключить" in spot_text(spot)
    assert bar.spot(POINT, ((3, 4),), "mask").material == "mask"
    assert not bar.send_button.isEnabled()
    bar.set_spots((spot,))
    assert bar.send_button.isEnabled() and bar.note.text().startswith("1: x 3, y 4")
    bar.offer("Агент ушёл.", mask=False)
    assert not bar.send_button.isEnabled() and bar.mode() == "" and modes[-1] == ""
    assert bar.buttons[POINT].toolTip() == "Агент ушёл." and bar.spot(POINT, ((3, 4),)).intent == ""
