"""The person compares the pixels an agent changed. The pictures are asked for and dropped again."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, qRgb
from PySide6.QtWidgets import QWidget

from ai_agent.ui.agent_pixels import PixelComparison
from ai_agent.ui.agent_pixel_view import AFTER, BEFORE, DIFFERENCE, AgentPixelView


def _mask(level):
    image = QImage(80, 60, QImage.Format.Format_Indexed8)
    image.setColorTable([qRgb(0, 0, 0), qRgb(255, 255, 255)])
    image.fill(level)
    return image


def _data(**facts):
    difference = QImage(80, 60, QImage.Format.Format_RGBA8888)
    difference.fill(Qt.GlobalColor.transparent)
    difference.setPixelColor(5, 5, QColor("#00b6a0"))
    return PixelComparison(**{**dict(before=_mask(0), after=_mask(1), difference=difference, offset=(100, 200),
                                     changed=1, added=1, removed=0, before_method="Порог"), **facts})


def test_the_three_pictures_keep_the_place_and_the_scale(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    pixels, cancelled = AgentPixelView(host), []
    pixels.resize(400, 300)
    pixels.open(lambda receive: receive(_data(), ""), lambda: cancelled.append(True))
    assert pixels.buttons[DIFFERENCE].isChecked() and pixels.note.text() == "Добавлено 1 px"
    assert pixels.view.image.pixelColor(5, 5) == QColor("#00b6a0")
    assert 0 < pixels.view.image.pixelColor(9, 9).red() < 255  # the result is pale under the changes
    pixels.view.pixel_hovered.emit((5, 6, 0, 0, 0, 255))
    assert pixels.levels.text() == "x 105, y 206 · 0 → 1"
    pixels.view.zoom_by(3)
    scale = pixels.view.transform().m11()
    pixels.buttons[BEFORE].click()
    assert pixels.view.transform().m11() == scale and "Было: Порог" in pixels.note.text()
    assert pixels.view.image.pixelColor(9, 9).red() == 0
    pixels.buttons[AFTER].click()
    assert pixels.view.image.pixelColor(9, 9).red() == 255 and "Было" not in pixels.note.text()
    pixels.close_pixels("Прежняя маска больше не хранится.")
    assert pixels.view.image is None and pixels._data is None and not cancelled
    assert not any(button.isEnabled() for button in pixels.buttons.values())


def test_without_a_comparable_picture_and_after_a_cancel(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    pixels, answers, cancelled = AgentPixelView(host), [], []
    first = _data(before=None, difference=None, changed=None, added=None, removed=None, reason="Это первая маска.")
    pixels.open(lambda receive: receive(first, ""), lambda: None)
    assert pixels.buttons[AFTER].isChecked() and pixels.note.text() == "Это первая маска."
    assert not pixels.buttons[BEFORE].isEnabled() and not pixels.buttons[DIFFERENCE].isEnabled()
    pixels.open(lambda receive: receive(_data(added=0, changed=0), ""), lambda: None)
    assert pixels.note.text() == "Пиксели не изменились"
    wide = QImage(200, 60, QImage.Format.Format_RGBA8888)
    wide.fill(QColor(1, 2, 3))
    cropped = _data(before=wide, difference=None, offset=None, changed=None, added=None, removed=None)
    pixels.open(lambda receive: receive(cropped, ""), lambda: None)
    pixels.buttons[BEFORE].click()
    pixels.view.pixel_hovered.emit((150, 6, 1, 2, 3, 255))  # outside the other picture
    assert pixels.levels.text() == "x 150, y 6 на снимке · 1, 2, 3"
    pixels.open(lambda *args: answers.append(args[0]), lambda: cancelled.append(True))
    assert pixels.view.image is None
    pixels.close_pixels()
    answers[0](_data(), "")
    assert cancelled == [True] and pixels.view.image is None  # too late
