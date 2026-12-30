"""Pictures of the stand. Each shows another task of the program and has frames worth looking into."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "application_test_lab" / "fixtures"


@dataclass(frozen=True)
class Picture:
    name: str
    label: str
    source: object  # a file or a function that draws the picture
    frames: tuple  # in shares of the picture, the first one is shown at the start
    reader: str = ""  # the recognition model when the picture has text

    def load(self):
        return self.source() if callable(self.source) else QPixmap(str(self.source))


def lake():
    """Water with real shading, so that the edges are found and not drawn by hand."""
    import numpy as np

    width, height, shore = 1200, 800, 250
    y, x = np.mgrid[0:height - shore, 0:width].astype(np.float32)
    depth = 1 / (.055 + y / (height - shore))  # perspective: far waves are close together
    wave = (np.sin(depth * 21 + 1.3 * np.sin(x / 140 + depth) + .6 * np.sin(x / 47))
            + .6 * np.sin(depth * 37 + x / 90 + 1.7 * np.sin(x / 210)) + .25 * np.sin(x / 31 + depth * 11))
    light = np.clip(.5 + .33 * wave, 0, 1) ** 1.6
    deep, bright = np.array([92, 58, 22], np.float32), np.array([236, 214, 176], np.float32)
    water = (deep + (bright - deep) * light[..., None]).astype(np.uint8)
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    sky = QLinearGradient(0, 0, 0, shore)
    sky.setColorAt(0, QColor("#8fb8d8"))
    sky.setColorAt(1, QColor("#f3e3cf"))
    painter.fillRect(0, 0, width, shore, sky)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#fff3d6"))
    painter.drawEllipse(QPointF(930, 120), 46, 46)
    for color, top, shift in (("#8aa3ae", 90, 0.), ("#5f7f86", 50, 2.)):
        hills = QPainterPath(QPointF(0, shore))
        for step in range(61):
            hills.lineTo(step * 20, shore - 18 - top * (.5 + .5 * math.sin(step / 6 + shift)) * (.6 + .4 * math.sin(step / 2.3 + shift)))
        hills.lineTo(width, shore)
        painter.setBrush(QColor(color))
        painter.drawPath(hills)
    painter.drawImage(0, shore, QImage(water.data, width, height - shore, 3 * width, QImage.Format.Format_BGR888))
    painter.end()
    return QPixmap.fromImage(image)


def blank_sheet():
    """Nothing to find: the frame of a sheet and paper that is almost even."""
    image = QImage(1200, 800, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    ground = QLinearGradient(0, 0, 1200, 800)
    ground.setColorAt(0, QColor("#e9dfcb"))
    ground.setColorAt(1, QColor("#dccfb6"))
    painter.fillRect(image.rect(), ground)
    painter.setPen(QPen(QColor("#d2c4a8"), 3))
    painter.drawLine(0, 640, 1200, 610)
    painter.end()
    return QPixmap.fromImage(image)


PICTURES = (
    Picture("tomatoes", QT_TRANSLATE_NOOP("AnimationPictures", "Помидоры: предметы и цвет"), FIXTURES / "applied_cv" / "tomatoes.png",
            ((.455, .54, .165, .25), (.565, .295, .182, .25))),
    Picture("coins", QT_TRANSLATE_NOOP("AnimationPictures", "Монеты: круги и подсчёт"), FIXTURES / "applied_cv" / "coins.png",
            ((.632, .25, .18, .26), (.632, .485, .18, .26), (.18, .02, .18, .26))),
    Picture("document", QT_TRANSLATE_NOOP("AnimationPictures", "Документ: распознавание текста"), FIXTURES / "applied_cv" / "document.png",
            ((.125, .325, .42, .3), (.125, .13, .44, .2)), "rapidocr_ppocrv6_small"),
    Picture("lake", QT_TRANSLATE_NOOP("AnimationPictures", "Озеро: рябь на воде"), lake,
            ((.42, .36, .3, .3),)),
    Picture("mountains", QT_TRANSLATE_NOOP("AnimationPictures", "Горы: линии и контуры"), FIXTURES / "sequence_scenes" / "frame_08.png",
            ((.2, .41, .5, .4),)),
    Picture("interface", QT_TRANSLATE_NOOP("AnimationPictures", "Интерфейс: кнопки и подписи"), ROOT / "docs" / "images" / "demo-canvas-cv-comparison.png",
            ((.315, .33, .175, .27), (.0, .1, .1, .5)), "rapidocr_ppocrv5_cyrillic"),
    Picture("blank", QT_TRANSLATE_NOOP("AnimationPictures", "Пустой лист: искать нечего"), blank_sheet,
            ((.45, .4, .25, .3),)),
)
BY_NAME = {picture.name: picture for picture in PICTURES}
# The picture and its frame that show a skit made for this kind of finding.
SAMPLES = {"words": ("document", 0), "circle": ("coins", 0), "ripples": ("lake", 0), "skyline": ("mountains", 0), "nothing": ("blank", 0)}
