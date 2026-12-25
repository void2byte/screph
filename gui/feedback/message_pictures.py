"""Pictures of a message to an agent: frames with the numbers of the objects, then the objects one by one.

Runs in a worker thread. What a picture shows never gets into the log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Iterator, Mapping, Sequence

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen

from feedback.media_contract import MediaDescriptor
from ui_common.context_picker.objects import ObjectPicture

logger = logging.getLogger(__name__)

MAX_PICTURES = 8
MAX_BYTES = 3 * 1024 * 1024
FRAME_SIDE, CROP_SIDE = 1280, 768
SMALL_PIXELS = 256 * 256  # up to this size a PNG is light, and small text stays exact
JPEG_QUALITY = 88
THUMBNAIL = QSize(160, 108)  # twice the size on the screen, for a dense one
MARK = QColor("#d6006c")


@dataclass(frozen=True)
class PictureSource:
    """An attached object as its owner shows it now, read in the GUI thread."""

    number: int
    is_set: bool = False
    pictures: tuple[ObjectPicture, ...] = ()
    approved: MediaDescriptor | None = None  # a region of a window, stored when the person approved it

    @property
    def seen(self) -> tuple:
        """Differs when the pictures may differ. An owner may also give the same pixels under a new key."""
        return self.number, self.is_set, self.approved, tuple(
            (item.image if isinstance(item.image, Path) else item.image.cacheKey(), item.bounds, _key(item.frame))
            for picture in self.pictures for item in (picture, picture.sample) if item is not None)


@dataclass(frozen=True)
class MessagePicture:
    key: tuple
    kind: str  # overview: a frame with contours and numbers; object: nothing is drawn on it
    objects: tuple[int, ...]
    frame: Mapping[str, Any]
    data: bytes = field(repr=False)
    mime_type: str
    width: int
    height: int
    thumbnail: QImage = field(repr=False, compare=False)


@dataclass(frozen=True)
class PreparedPictures:
    pictures: tuple[MessagePicture, ...] = ()
    left: int = 0  # did not fit into the message
    failed: int = 0
    removed: int = 0  # by the person


def message_pictures(sources: Sequence[PictureSource], removed: Collection[tuple] = (),
                     outdated: Callable[[], bool] = lambda: False) -> PreparedPictures:
    """Without the pictures the person has removed; the next ones take their place."""
    everything = list(_wanted(sources))
    wanted = [item for item in everything if item[0] not in removed]
    pictures, size, failed = [], 0, 0
    for key, kind, objects, frame, draw in wanted:
        if len(pictures) == MAX_PICTURES or outdated():
            break
        try:
            image = draw()
            data, mime_type = _encoded(image)
        except Exception as error:
            logger.warning("message_pictures.failed kind=%s error=%s", kind, type(error).__name__)
            failed += 1
            continue
        if size + len(data) > MAX_BYTES:
            break
        size += len(data)
        pictures.append(MessagePicture(key, kind, objects, frame, data, mime_type, image.width(), image.height(),
                                       _smaller(image, THUMBNAIL)))
    return PreparedPictures(tuple(pictures), len(wanted) - len(pictures) - failed, failed, len(everything) - len(wanted))


def _wanted(sources: Iterable[PictureSource]) -> Iterator[tuple]:
    """Whole frames first: they show where every object is, whatever else fits."""
    frames: dict[str, list[tuple[int, ObjectPicture]]] = {}
    for source in sources:
        for picture in source.pictures:
            frames.setdefault(_key(picture.frame), []).append((source.number, picture))
    for key, items in frames.items():
        marks = [(number, item.bounds) for number, item in items if item.bounds is not None]
        yield (("frame", key), "overview" if marks else "object", tuple(dict.fromkeys(number for number, _ in items)),
               items[0][1].frame, lambda image=items[0][1].image, marks=marks: _overview(image, marks))
    for source in sources:
        if source.approved is not None:
            yield (("object", source.number), "object", (source.number,), {},
                   lambda descriptor=source.approved: _plain(_smaller(_stored(descriptor), QSize(FRAME_SIDE, FRAME_SIDE))))
    for source in sources:
        for picture in () if source.is_set else source.pictures:
            for name, item in (("object", picture), ("sample", picture.sample)):
                if item is not None and item.bounds is not None and not (area := _crop_area(item)).isEmpty():
                    yield ((name, source.number), "object", (source.number,), item.frame,
                           lambda image=item.image, area=area:
                           _plain(_smaller(image.copy(area), QSize(CROP_SIDE, CROP_SIDE))))


def _key(frame: Mapping[str, Any]) -> str:
    return json.dumps(frame, sort_keys=True, ensure_ascii=False)


def _crop_area(picture: ObjectPicture) -> QRect:
    x, y, width, height = picture.bounds
    least = 100 if (width, height) == (1, 1) else 8  # of a point only what is around it can be seen
    across, down = max(least, width / 10), max(least, height / 10)
    area = QRectF(x - across, y - down, width + 2 * across, height + 2 * down).toAlignedRect()
    whole = picture.image.rect()
    return area.intersected(whole) if QRectF(x, y, width, height).intersects(QRectF(whole)) else QRect()


def _overview(source: QImage | Path, marks: Sequence[tuple[int, tuple]]) -> QImage:
    if isinstance(source, Path):
        from screen_selector.cv.image_artifacts.qt import load_qimage

        source = load_qimage(source)
    image = _plain(_smaller(source, QSize(FRAME_SIDE, FRAME_SIDE)))
    if not marks:
        return image
    across, down = image.width() / source.width(), image.height() / source.height()
    areas = [(number, QRectF(x * across, y * down, width * across, height * down).toAlignedRect())
             for number, (x, y, width, height) in marks]
    line = 2 if max(image.width(), image.height()) > FRAME_SIDE // 2 else 1
    font = QFont()
    font.setBold(True)
    font.setPixelSize(max(11, max(image.width(), image.height()) // 80))
    metrics = QFontMetrics(font)
    painter = QPainter(image)
    try:
        painter.setFont(font)
        for color, width in ((QColor(Qt.GlobalColor.white), line + 2), (MARK, line)):
            painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin))
            for _number, area in areas:
                painter.drawRect(area)
        for number, area in areas:  # above all contours: a contour never crosses a number
            badge = QRect(area.topLeft(), QSize(metrics.horizontalAdvance(str(number)) + 6, metrics.height()))
            badge.moveBottom(area.top())
            if badge.top() < 0:
                badge.moveTop(max(0, area.top()))
            badge.moveLeft(max(0, min(badge.left(), image.width() - badge.width())))
            painter.fillRect(badge, MARK)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
    finally:
        painter.end()
    return image


def _stored(descriptor: MediaDescriptor) -> QImage:
    from feedback.media_store import MediaBlobStore

    return QImage.fromData(MediaBlobStore().read(descriptor), "PNG")


def _smaller(image: QImage, size: QSize) -> QImage:
    if image.width() <= size.width() and image.height() <= size.height():
        return image
    return image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _plain(image: QImage) -> QImage:
    """Our own opaque pixels: the owner's image stays as it is, a transparent place becomes white."""
    if image.isNull():
        raise ValueError("No image")
    result = QImage(image.size(), QImage.Format.Format_RGB32)
    result.fill(Qt.GlobalColor.white)
    painter = QPainter(result)
    try:
        painter.drawImage(result.rect(), image)
    finally:
        painter.end()
    return result


def _encoded(image: QImage) -> tuple[bytes, str]:
    if image.width() * image.height() > SMALL_PIXELS:
        from screen_selector.capture.domain.image_output import encode_capture_jpeg

        return encode_capture_jpeg(image, JPEG_QUALITY), "image/jpeg"
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise ValueError("The picture was not encoded")
    buffer.close()
    return bytes(data), "image/png"
