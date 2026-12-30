"""Short-lived, local comparisons for the Selector's independent frame window."""

from __future__ import annotations

from dataclasses import dataclass, replace
import logging
from threading import Event

import numpy as np
from PySide6.QtCore import QObject, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, qRgb

from ai_agent.adapters.cv_result_regions import published_roi
from ai_agent.chat.frame_read import AgentPlace

logger = logging.getLogger(__name__)

# At most two masks and one RGBA pair per Selector. Never resample measurement data.
MAX_PIXELS = 4096 * 2160


@dataclass(frozen=True, slots=True)
class PixelComparison:
    before: QImage | None
    after: QImage
    difference: QImage | None = None
    offset: tuple[int, int] | None = None
    changed: int | None = None
    added: int | None = None
    removed: int | None = None
    before_method: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True, eq=False)
class _Pair:
    place: AgentPlace
    before: np.ndarray | None
    after: np.ndarray
    offset: tuple[int, int] | None
    before_method: str = ""
    reason: str = ""


def _image(pixels, palette):
    height, width = pixels.shape[:2]
    fmt = QImage.Format.Format_Indexed8 if palette else QImage.Format.Format_RGBA8888
    image = QImage(pixels.data, width, height, pixels.strides[0], fmt).copy()
    if palette:
        image.setColorTable(palette)
    return image


def _compare(pair: _Pair, stop: Event) -> PixelComparison | None:
    if stop.is_set():
        return None
    before, after = pair.before, pair.after
    mask = after.ndim == 2
    palette = []
    if mask:
        # A binary 0/1 mask must be legible. pixelIndex() keeps the exact levels for inspection.
        maximum = max(int(after.max()), int(before.max()) if before is not None else 0, 1)
        levels = [0] + [min(255, 48 + round(index * 207 / maximum)) for index in range(1, 256)]
        palette = [qRgb(level, level, level) for level in levels]
    comparison = PixelComparison(None if before is None else _image(before, palette), _image(after, palette),
                                 offset=pair.offset, before_method=pair.before_method, reason=pair.reason)
    if before is None or pair.reason:
        return comparison
    height, width = after.shape[:2]
    difference = QImage(width, height, QImage.Format.Format_RGBA8888)
    rgba = np.ndarray((height, width, 4), dtype=np.uint8, buffer=difference.bits())
    changed = added = removed = 0
    # Bound temporary boolean arrays and cancellation latency even for a 4K image.
    for top in range(0, height, 128):
        if stop.is_set():
            return None
        rows = slice(top, top + 128)
        a, b, layer = before[rows], after[rows], rgba[rows]
        layer.fill(0)
        delta = a != b if mask else np.any(a != b, axis=2)
        changed += int(np.count_nonzero(delta))
        layer[delta] = (191, 112, 255, 255)
        if mask:
            plus, minus = delta & (a == 0), delta & (b == 0)
            added += int(np.count_nonzero(plus))
            removed += int(np.count_nonzero(minus))
            layer[plus] = (0, 182, 160, 255)
            layer[minus] = (255, 153, 64, 255)
    return replace(comparison, difference=difference, changed=changed,
                   added=added if mask else None, removed=removed if mask else None)


class _Delivery(QObject):
    ready = Signal(object, object)


def _calculate(pair, cancelled, delivery):
    try:
        result = _compare(pair, cancelled)
    except (ValueError, BufferError, MemoryError, RuntimeError):
        logger.exception("agent.places.pixel_comparison_failed")
        result = None
    if not cancelled.is_set():
        delivery.ready.emit(cancelled, result)


def _freeze(array):
    pixels = array.copy(order="C")
    pixels.setflags(write=False)
    return pixels


def _same_grid(previous, place, offset, shape):
    if previous is None:
        return False
    old = previous.place
    return (old.agent_key == place.agent_key and old.session_id == place.session_id
            and old.target == place.target and old.source_size == place.source_size
            and old.cv_inputs is not None and place.cv_inputs is not None
            and old.cv_inputs.subject == place.cv_inputs.subject and bool(old.cv_inputs.source)
            and old.cv_inputs.source == place.cv_inputs.source and previous.offset == offset
            and previous.after.shape == shape)


class AgentPixels(QObject):
    changed = Signal()

    def __init__(self, places):
        super().__init__(places)
        self._pairs: dict[str, _Pair] = {}
        self._draft = None
        self._pending = None
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._receive)

    def clear(self):
        for kind in tuple(self._pairs):
            self._drop(kind)

    def prune(self, visible):
        for kind, pair in tuple(self._pairs.items()):
            if pair.place.agent_key not in visible:
                self._drop(kind)

    def _drop(self, kind):
        if self._pairs.pop(kind, None) is None:
            return
        if kind == "draft":
            QObject.disconnect(self._draft[0])
            self._draft = None
        if self._pending and self._pending[1].pixel_kind == kind:
            self.cancel()
        self.changed.emit()

    def mask(self, place, request, frame, canvas) -> AgentPlace:
        mask = frame.mask
        declared = (frame.data or {}).get("declared_result_kinds")
        if mask is None or (declared is not None and "mask" not in declared):
            return place
        try:
            x, y, width, height = published_roi(request, request.roi_input_token(), frame, canvas)
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            return replace(place, reason=self.tr("Сетка маски не совпадает с исходным изображением."))
        if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
                or mask.shape != (height, width) or mask.size > MAX_PIXELS):
            return replace(place, reason=self.tr("Формат или размер маски не подходит для сравнения."))
        source = canvas.image_source
        place = replace(place, pixel_kind="mask", source_size=(source.width, source.height))
        previous = self._pairs.get("mask")
        matched = _same_grid(previous, place, (x, y), mask.shape)
        pair = _Pair(place, previous.after if matched else None, _freeze(mask), (x, y),
                     previous.place.method if matched else "",
                     "" if matched else self.tr("Для этой области пока нет предыдущей маски агента."))
        self._drop("mask")
        self._pairs["mask"] = pair
        return place

    def draft(self, place, controller, before) -> AgentPlace:
        session = controller.session
        after = session.working
        if max(before.nbytes, after.nbytes) > MAX_PIXELS * 4:
            return replace(place, reason=self.tr("Черновик слишком большой для сравнения пикселей."))
        operation = session.recipe.operations[-1]
        comparable = (before.shape == after.shape and operation.preserves_translation
                      and operation.translate((0, 0)) == (0, 0))
        offset = session.recipe.translation() if comparable else None
        if offset is not None:
            x, y = offset
            width, height = place.source_size
            if x < 0 or y < 0 or x + after.shape[1] > width or y + after.shape[0] > height:
                offset = None
        place = replace(place, pixel_kind="draft")
        pair = _Pair(place, _freeze(before), _freeze(after), offset, reason="" if comparable else
                     self.tr("Сетка изображения изменилась. Доступны снимки до и после шага."))
        self._drop("draft")
        connection = controller.state_changed.connect(self._draft_changed)
        self._draft = connection, session.session_id, session.recipe
        self._pairs["draft"] = pair
        return place

    @Slot()
    def _draft_changed(self):
        session = self.sender().session
        if session is None or session.session_id != self._draft[1] or session.recipe is not self._draft[2]:
            self._drop("draft")

    def available(self, place):
        pair = self._pairs.get(place.pixel_kind)
        if (pair is not None and place.agent_key == pair.place.agent_key
                and place.session_id == pair.place.session_id and place.operation_id == pair.place.operation_id):
            return True, ""
        return False, self.tr("Снимки этого шага больше не хранятся.")

    def source_bounds(self, place):
        """Half-open rectangle of the published result in the original frame."""
        if not self.available(place)[0]:
            return None
        pair = self._pairs[place.pixel_kind]
        if pair.offset is None:
            return None
        x, y = pair.offset
        height, width = pair.after.shape[:2]
        return x, y, x + width, y + height

    def open(self, place, callback):
        self.cancel()
        ok, reason = self.available(place)
        if not ok:
            callback(None, reason)
            return
        pair = self._pairs[place.pixel_kind]
        stop, delivery = Event(), self._delivery
        self._pending = stop, place, callback
        self.destroyed.connect(stop.set)
        QThreadPool.globalInstance().start(lambda: _calculate(pair, stop, delivery))

    def cancel(self):
        if self._pending:
            stop = self._pending[0]
            self._pending = None
            stop.set()
            self.destroyed.disconnect(stop.set)

    @Slot(object, object)
    def _receive(self, stop, result):
        if self._pending is None or self._pending[0] is not stop:
            return
        _, place, callback = self._pending
        self.cancel()
        ok, reason = self.available(place)
        if not ok or result is None:
            callback(None, reason or self.tr("Не удалось сравнить пиксели."))
        else:
            callback(result, "")
