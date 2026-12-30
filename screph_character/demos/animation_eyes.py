"""Real findings for the skits: the Canny edges, circles, outline and words inside one frame of a picture.

The character package itself has no computer vision. In the program the findings come from the methods
of Screph, in the stand they come from here.
"""
from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPolygonF

from screph_character.skits.sight import Sight, Word
from vision.cv_algorithms.frame_operations import canny

SIDE = 300  # the frame is examined at this size, so that thresholds mean the same for every picture
MOST_POINTS = 900


def _pixels(image):
    image = image.convertToFormat(QImage.Format.Format_BGR888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).copy()


def look(pixmap, part, words=()):
    """``part`` is the frame in shares of the picture, ``words`` are the lines read from the whole picture."""
    frame = QRectF(part.x() * pixmap.width(), part.y() * pixmap.height(),
                   part.width() * pixmap.width(), part.height() * pixmap.height())
    crop = pixmap.copy(frame.toAlignedRect().intersected(pixmap.rect()))
    if crop.isNull() or min(crop.width(), crop.height()) < 8:
        return Sight()
    image = _pixels(crop.scaled(SIDE, SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation).toImage())
    height, width = image.shape[:2]
    mask = canny(image, dict(blur=5))["mask"]
    share = lambda x, y: QPointF(float(x) / width, float(y) / height)  # noqa: E731
    lines = _lines(mask)
    return Sight(edges=tuple(QPolygonF([share(x, y) for x, y in line]) for line in lines),
                 circle=_circle(image, mask, width, height), ripples=_ripples(lines, width, height),
                 skyline=tuple(share(x, y) for x, y in _skyline(mask)), words=_words(pixmap, frame, words))


def _lines(mask):
    found, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    lines = [cv2.approxPolyDP(line, 1., False).reshape(-1, 2) for line in sorted(found, key=len, reverse=True) if len(line) > 14]
    kept, points = [], 0
    for line in lines:
        points += len(line)
        if points > MOST_POINTS:
            break
        kept.append(line)
    return kept


def _circle(image, mask, width, height):
    """One clear circle that fills a good part of the frame, not a dozen of small ones."""
    gray = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (9, 9), 2)
    side = min(width, height)
    found = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1.5, side, param1=110, param2=42,
                             minRadius=int(side * .24), maxRadius=int(side * .56))
    if found is None:
        return None
    x, y, radius = found[0][0]
    if not (.25 * width < x < .75 * width and .25 * height < y < .75 * height):
        return None
    # Hough votes also come from a grid of straight lines. A circle has its own edge almost all the way round.
    near = cv2.dilate(mask, np.ones((7, 7), np.uint8))
    turn = np.linspace(0, 2 * np.pi, 72, endpoint=False)
    columns, rows = np.rint(x + radius * np.cos(turn)).astype(int), np.rint(y + radius * np.sin(turn)).astype(int)
    inside = (columns >= 0) & (columns < width) & (rows >= 0) & (rows < height)
    if near[rows[inside], columns[inside]].astype(bool).sum() < .6 * len(turn):
        return None
    return QRectF((x - radius) / width, (y - radius) / height, 2 * radius / width, 2 * radius / height)


def _ripples(lines, width, height):
    """Many separate lines that lie flat and are spread over the whole height."""
    flat, rows = 0, set()
    for line in lines:
        size = line.max(0) - line.min(0)
        if size[0] > 1.7 * size[1] and size[0] > .05 * width:
            flat += 1
            rows.add(int(line[:, 1].mean() * 8 / height))
    return min(1., flat / 12) * (len(rows) >= 4) * (flat > .5 * len(lines))


def _skyline(mask):
    """The first edge from the top in every column, without single specks."""
    height, width = mask.shape
    columns = 48
    points = []
    for index in range(columns):
        band = mask[:, index * width // columns:(index + 1) * width // columns].any(1)
        rows = np.flatnonzero(band)
        if len(rows):
            points.append(((index + .5) * width / columns, float(rows[0])))
    if len(points) < .6 * columns:
        return ()
    rows = [point[1] for point in points]
    middle = [float(np.median(rows[max(0, i - 1):i + 2])) for i in range(len(rows))]
    return tuple((point[0], row) for point, row in zip(points, middle))


def _words(pixmap, frame, lines):
    result = []
    for text, score, quad in lines:
        xs, ys = [point[0] for point in quad], [point[1] for point in quad]
        box = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(-3, -2, 3, 2)
        if score < .6 or not text.strip() or not frame.contains(box.center()):
            continue
        area = QRectF((box.x() - frame.x()) / frame.width(), (box.y() - frame.y()) / frame.height(),
                      box.width() / frame.width(), box.height() / frame.height())
        result.append(Word(text.strip(), score, area, pixmap.copy(QRect(box.toAlignedRect()))))
    return tuple(result)
