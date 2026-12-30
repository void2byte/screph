"""The light of the character stays in the area that the overlay repaints."""

from dataclasses import replace
import os

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QTransform

from screph_character.agent_effect_paint import paint_agent_effect
from screph_character.agent_effects import AgentEffectFrame


def _frame(kind, **facts):
    area = QRectF(250, 60, 90, 90)
    trace = QPainterPath(area.topLeft())
    if kind == "laser":
        trace.lineTo(area.topRight())
        trace.lineTo(area.right(), 110)
    tip = {"laser": trace.currentPosition(), "analyze": QPointF(area.center().x(), 100)}.get(kind, area.center())
    return replace(AgentEffectFrame(kind, (QPointF(70, 190), QPointF(98, 188)), area, tip, trace, .45, .8, False),
                   **facts)


def _paint(frame, background="transparent"):
    image = QImage(400, 260, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(background))
    painter = QPainter(image)
    paint_agent_effect(painter, frame)
    painter.end()
    return image


@pytest.mark.parametrize("kind", ("scan", "laser", "analyze", "pulse"))
@pytest.mark.parametrize("board", (None, QRectF(236, 28, 118, 132)))
def test_no_light_is_left_outside_the_repainted_area(qapp, kind, board):
    for progress, elapsed in ((0., 0.), (.45, .8), (1., 1.7)):
        frame = _frame(kind, board=board, label="Кадр 128", progress=progress, elapsed=elapsed)
        image = _paint(frame)
        painter = QPainter(image)
        assert image.pixelColor(frame.target.topLeft().toPoint()).alpha() > 0
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setClipRegion(frame.damage(QTransform()))
        painter.fillRect(image.rect(), QColor("black"))
        painter.end()
        painted = [(x, y) for x in range(image.width()) for y in range(image.height()) if image.pixel(x, y)]
        assert not painted


def test_a_proposal_is_dashed_and_the_picture_stays_readable(qapp):
    solid, dashed = _paint(_frame("laser")), _paint(_frame("laser", proposed=True))
    row = [(solid.pixelColor(x, 60).alpha(), dashed.pixelColor(x, 60).alpha()) for x in range(262, 326)]
    assert min(alpha for alpha, _ in row) > 200 and min(alpha for _, alpha in row) < 120
    assert _paint(_frame("scan")).pixelColor(295, 105).alpha() < 70
    assert _paint(_frame("scan")).pixelColor(180, 145).red() > 0  # the beam reaches from the eyes


def test_pictures_for_a_look(qapp):
    folder = os.environ.get("SCREPH_EFFECT_PICTURES")
    if not folder:
        pytest.skip("only for a look at the drawing")
    sheet = QImage(1600, 780, QImage.Format.Format_RGB32)
    painter = QPainter(sheet)
    for row, (background, board) in enumerate((("#f4f5f6", None), ("#20262b", None),
                                               ("#8a9a86", QRectF(236, 28, 118, 132)))):
        for column, kind in enumerate(("scan", "laser", "analyze", "pulse")):
            painter.drawImage(column * 400, row * 260, _paint(
                _frame(kind, board=board, label="Кадр 128", proposed=row == 1), background))
    painter.end()
    assert sheet.save(os.path.join(folder, "effects.png"))
