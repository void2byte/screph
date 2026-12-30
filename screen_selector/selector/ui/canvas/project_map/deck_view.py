"""Frames in decks on the Canvas project map: which deck is open, its cards and the way to a frame.

The layer keeps the camera, the scene and the drawing of single nodes. Here is what is different
when every frame is a node: the deck under the pointer opens, the wheel leads its card into the
working area, and the open deck is drawn over the picture of the map.
"""

from __future__ import annotations

from dataclasses import replace
from math import exp, log
from time import perf_counter

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRadialGradient

from screen_selector.selector.ui.zoom.smooth_wheel import is_notch

from .decks import clamp, deck_plan, deck_size, fitted, mix, smooth

_TALLEST = 1.1       # height of a frame that lies apart, in frame widths
_OPEN_SECONDS = 0.22
_AIM = 6             # px the pointer may tremble by while the wheel is turned


class DeckView:
    WORK_SNAP = 0.86   # of the working size: from here the wheel brings a frame all the way
    NAMED = 0.94       # how far a deck is open when its cards get names
    FADED = 0.72       # how much the rest of the map gives way to an open deck
    SETTLING = 1.0     # s in which Canvas places an image that has just come

    def __init__(self, layer, handoff: float):
        """``handoff``: the share of the pane an open frame takes when the map gets the camera."""
        self.layer, self._handoff = layer, handoff
        self.active = False
        self.totals: dict = {}   # deck -> frames on the timeline, the map may show a part of them
        self.members: dict[int, tuple[int, ...]] = {}   # deck -> its frames in the order of time
        self.deck_of: dict[int, int] = {}               # frame -> its deck
        self.tucked: dict[int, int] = {}                # frame in a deck and its markup -> the deck
        self.links: dict[int, list[int]] = {}           # deck -> link rows of what lies in it
        self.markers: dict = {}                         # markup on the cards of the open deck
        self.plans: dict[int, object] = {}
        self.still = False       # the picture of the whole map is drawn: every deck is folded there
        self.focus = None        # the deck that opens as the camera comes closer
        self.aim = None          # the frame the wheel leads to
        self.landing = None      # the frame the camera flies to
        self._picture: tuple | None = None   # the open deck as last drawn with a still camera
        self._still_key = None
        self._rank: dict[int, int] = {}
        self._share: dict = {}   # deck -> how far it has opened since it was pointed at, 0..1
        self._order: tuple = ()  # clips in the order of time
        self._aimed_at: QPointF | None = None
        self._snap = True
        self._last = 0.0
        self._clock = QTimer(layer)
        self._clock.setInterval(16)
        self._clock.timeout.connect(self._step)

    def stop(self):
        self._clock.stop()

    def invalidate_picture(self):
        self._picture = None

    @property
    def moving(self) -> bool:
        return self._clock.isActive()

    # --- scene ------------------------------------------------------------

    def apply(self, scene, active: bool):
        """Take over the decks of a scene. The layer has its nodes and their hosts already."""
        layer, ix = self.layer, self.layer._ix
        self.active = active
        self.plans, self.links, self.markers, self._picture = {}, {}, {}, None
        decks = scene.decks if active else ()
        self.totals = {deck.ref: deck.total for deck in decks}
        self.members = {ix[deck.ref]: tuple(ix[frame] for frame in deck.frames) for deck in decks}
        self.deck_of = {frame: deck for deck, frames in self.members.items() for frame in frames}
        self._rank = {frame: k for frames in self.members.values() for k, frame in enumerate(frames)}
        self.tucked = dict(self.deck_of)
        for ref, host in layer._hosts.items():
            if ix[host] in self.deck_of:
                self.tucked[ix[ref]] = self.deck_of[ix[host]]
        self._share = {ref: share for ref, share in self._share.items() if ix.get(ref) in self.members}
        self.focus = self.focus if ix.get(self.focus) in self.members else None
        self.aim = self.aim if self.aim in ix else None

    def take_links(self, rows):
        """Rows of the links of everything that lies in each deck."""
        self.links = {}
        for r, (*_, a, b) in enumerate(rows):
            for deck in {self.tucked.get(a), self.tucked.get(b)} - {None}:
                self.links.setdefault(deck, []).append(r)

    def keeps_order(self, scene) -> bool:
        """New clips at the end leave the map as it is. A clip that is gone or moved changes the order."""
        order = tuple(clip for clip, _ in scene.clips)
        kept, self._order = order[:len(self._order)] == self._order, order
        return kept

    def size(self, i: int, aspect: float) -> tuple[float, float]:
        if i in self.members:
            return deck_size(len(self.members[i]))
        return fitted(aspect, 1.0, _TALLEST)

    def plan(self):
        """Choose how the decks open in this pane and put their frames in the places they open to."""
        layer = self.layer
        bounds = layer._scene_bounds()
        if not self.members or bounds.isEmpty():
            return
        pane, room = QSizeF(layer.parentWidget().size()), self._room().size()
        whole = min(room.width() / (bounds.width() + 0.8), room.height() / (bounds.height() + 0.8))
        for i, frames in self.members.items():
            middle = layer._target_list[i]
            if middle is None:
                continue
            aspects = [layer._aspect(layer._refs[frame]) for frame in frames]
            plan = self.plans[i] = deck_plan(aspects, pane, room, max(100.0, 1.1 * whole), self._handoff)
            for frame, (x, y), size in zip(frames, plan.spots, plan.sizes):
                layer._put(frame, (middle[0] + x, middle[1] + y), size)
        layer._geometry_epoch += 1

    def _room(self) -> QRectF:
        """The pane without the bar above the map and a line for names below."""
        layer = self.layer
        return QRectF(layer.parentWidget().rect()).adjusted(35, layer.hud.sizeHint().height() + 34, -35, -30)

    # --- which deck is open -------------------------------------------------

    def _current_deck(self) -> int | None:
        return self.deck_of.get(self.layer._ix.get(self.layer.owner.current))

    def share(self, i: int, scale: float) -> float:
        """How far a deck is open. Around the image the deck of the open frame always is."""
        if self.still or i not in self.plans:
            return 0.0
        if not self.layer._free:
            return float(i == self._current_deck())
        opening = self._share.get(self.layer._refs[i], 0.0)
        return self.plans[i].spread(scale) * smooth(opening) if opening else 0.0

    def stamp(self) -> tuple:
        return (self.still, self._current_deck(), *self._share.items()) if self.active else ()

    def open(self) -> list[tuple[int, float]]:
        """Decks that are not folded at the camera of the free map, the one pointed at last."""
        if not self.active or not self.layer._free:
            return []
        scale = self.layer._scale
        found = [(i, self.share(i, scale)) for i in map(self.layer._ix.get, self._share) if i is not None]
        return sorted((row for row in found if row[1] > 0.0), key=lambda row: self.layer._refs[row[0]] == self.focus)

    def lying_open(self) -> frozenset:
        """Decks that are not folded where the map is drawn now, with everything in them."""
        spread = self.layer.drawing.pile_spread
        opened = {i for i in self.members if spread.get(i, 0.0) > 0.0}
        return frozenset(opened | {i for i, deck in self.tucked.items() if deck in opened}) if opened else frozenset()

    def folded_ends(self) -> dict[int, int]:
        """What is out of sight in a folded deck -> the deck its links lead to."""
        spread = self.layer.drawing.pile_spread
        if not any(spread.get(i, 0.0) > 0.5 for i in self.members):
            return self.tucked
        return {i: deck for i, deck in self.tucked.items() if spread.get(deck, 0.0) <= 0.5}

    def head_for(self, centre: QPointF, scale: float):
        """The camera flies there: the deck in the middle of the view opens on the way."""
        self.release_aim()
        best, least = None, 0.0
        for i, plan in self.plans.items():
            middle = self.layer._p[i]
            if middle is None or scale <= plan.closed:
                continue
            dx, dy = abs(middle[0] - centre.x()) / plan.width, abs(middle[1] - centre.y()) / plan.reach
            if max(dx, dy) <= 0.55 and (best is None or dx + dy < least):
                best, least = i, dx + dy
        self.look_at(None if best is None else self.layer._refs[best])

    def look_at(self, ref):
        """The deck of this frame opens with the zoom, every other one folds."""
        layer = self.layer
        i = layer._ix.get(ref, -1)
        deck = self.deck_of.get(i, i)
        focus = layer._refs[deck] if deck in self.members else None
        if focus == self.focus:
            return
        far = not self.open() and (focus is None or deck not in self.plans or layer._scale <= self.plans[deck].closed)
        self.focus = focus
        if far or not layer._free:
            self._share = {focus: 1.0} if focus else {}
            return
        self._last = perf_counter()
        self._clock.start()

    def _step(self):
        now = perf_counter()
        step, self._last = clamp((now - self._last) / _OPEN_SECONDS, 0.0, 0.2), now
        for ref in {*self._share, self.focus} - {None}:
            share = self._share.get(ref, 0.0)
            self._share[ref] = min(1.0, share + step) if ref == self.focus else max(0.0, share - step)
            if not self._share[ref]:
                del self._share[ref]
        if all(share == 1.0 and ref == self.focus for ref, share in self._share.items()):
            self._clock.stop()
        self.layer._repaint()

    # --- places on screen ---------------------------------------------------

    def place(self, rects: list, scale: float):
        """Lay the cards of every deck where it is open by now. ``rects`` has the middles of the decks."""
        layer = self.layer
        layer.drawing.pile_spread, layer.drawing.pile_turn = {}, {}
        for i, frames in self.members.items():
            plan = self.plans.get(i)
            if rects[i] is None or plan is None:
                for frame in frames:
                    rects[frame] = None
                continue
            centre, t = rects[i].center(), self.share(i, scale)
            for k, frame in enumerate(frames):
                rects[frame], turn, alpha = plan.place(k, centre, scale, t)
                layer.drawing.pile_turn[frame] = turn, alpha
            layer.drawing.pile_spread[i] = t
            rects[i] = plan.folded(centre, scale)

    def _card(self, i: int, scale: float, origin: QPointF) -> QRectF | None:
        """Where a frame is drawn at any camera."""
        layer, deck = self.layer, self.deck_of.get(i, i)
        if layer._p[deck] is None or deck in self.members and deck not in self.plans:
            return None
        centre = origin + QPointF(*layer._p[deck]) * scale
        if deck != i:
            return self.plans[deck].place(self._rank[i], centre, scale, self.share(deck, scale))[0]
        w, h = layer._node_size[i]
        return QRectF(centre.x() - w * scale / 2, centre.y() - h * scale / 2, w * scale, h * scale)

    def plate(self, i: int, rects: list) -> QRectF:
        """The tray under an open deck. Nothing below it shows or can be reached."""
        pile, t = rects[i], self.layer.drawing.pile_spread.get(i, 0.0)
        if t <= 0.0:
            return pile
        plan = self.plans[i]
        height = max(mix(pile.height(), plan.reach * pile.width() / plan.width, t), pile.height())
        turned = 0.05 * pile.width()   # a turned card sticks out
        return pile.united(QRectF(pile.left(), pile.center().y() - height / 2, pile.width(), height)).adjusted(
            -10, -8 - turned * (1 - t), 10, 8 + turned * (1 - t))

    def bounds(self) -> QRectF:
        """The open deck in the world, which can reach past the edge of the map."""
        i = self.layer._ix.get(self.focus)
        middle = self.layer._p[i] if i in self.plans else None
        if middle is None:
            return QRectF()
        plan = self.plans[i]
        return QRectF(middle[0] - plan.width / 2, middle[1] - plan.reach / 2, plan.width, plan.reach)

    # --- the pointer ----------------------------------------------------------

    def node_at(self, point: QPointF) -> tuple[bool, object]:
        """(an open deck lies under the point, the frame or the markup of it there)."""
        layer = self.layer
        opened = self.open()
        if not opened:
            return False, None
        rects, _, _ = layer._geometry()
        for i, _ in reversed(opened):
            if not self.plate(i, rects).contains(point):
                continue
            for frame in reversed(self.members[i]):
                card = rects[frame]
                if layer.drawing.pile_turn[frame][1] <= 0.5 or not card.contains(point):
                    continue
                for m in reversed(layer._inside.get(frame, ())):   # the smallest box first
                    marker = self.markers.get(layer._refs[m])
                    if marker is not None and layer._marker_box(layer._refs[m], marker, card, 12.0).contains(point):
                        return True, layer._refs[m]
                return True, layer._refs[frame]
            return True, None
        return False, None

    def handle(self, ref):
        """What a drag from this node moves: a folded deck as one, nothing from an open one."""
        i = self.layer._ix.get(self.layer._hosts.get(ref, ref), -1)
        deck = self.deck_of.get(i, i)
        if deck not in self.members:
            return ref
        return None if self.layer.drawing.pile_spread.get(deck, 0.0) > 0.0 else self.layer._refs[deck]

    def frame_at(self, point: QPointF, ref):
        """The frame meant by a point: the one under it, or the nearest card of the deck there."""
        layer = self.layer
        ref = layer._hosts.get(ref, ref)
        if ref is not None and ref.kind == "frame":
            return ref
        if not self.members:
            return None
        rects, _, _ = layer._geometry()
        opened = {i for i, _ in self.open()}
        best, least = None, 1e9
        for i, frames in self.members.items():
            if rects[i] is None or not self.plate(i, rects).adjusted(-24, -24, 24, 24).contains(point):
                continue
            for frame in frames:
                card = rects[frame]
                if layer.drawing.pile_turn[frame][1] <= 0.5:
                    continue
                dx = max(card.left() - point.x(), 0.0, point.x() - card.right())
                dy = max(card.top() - point.y(), 0.0, point.y() - card.bottom())
                away = (dx * dx + dy * dy) ** 0.5
                if away < min(least, max(24.0, 0.35 * card.width())) or i not in opened and away < least:
                    best, least = layer._refs[frame], away
        return best

    def point_at(self, point: QPointF, hover):
        """The pointer has moved over the free map: open the deck it is at."""
        if self._aimed_at is not None and (point - self._aimed_at).manhattanLength() > _AIM:
            self.aim = self._aimed_at = None
        ref = self.frame_at(point, hover)
        if ref is not None and self._aimed_at is None:
            self.look_at(ref)
        return ref

    # --- the way to a frame ---------------------------------------------------

    def _work_scale(self, i: int) -> float:
        """The frame fits the pane, as Canvas shows an image it has just been asked to fit."""
        (w, h), pane = self.layer._node_size[i], self.layer.parentWidget()
        return min(pane.width() / w, pane.height() / h)

    def clamp(self, scale: float) -> float:
        """The wheel stops at the working size of the frame it leads to: from there Canvas goes on."""
        layer = self.layer
        now, i = layer._scale, layer._ix.get(self.aim)
        top = self._work_scale(i) if i is not None else 1.6 * max(1.0, float(layer.width()))
        if i is not None and self._snap and scale > now * 1.0001 and scale > self.WORK_SNAP * top:
            scale = top
        return min(max(scale, min(layer._min_free_scale(), now)), max(top, now))

    def hold(self, ref):
        """The free map starts from the open frame: the wheel leads from it and back to it."""
        self.aim, self._aimed_at, self.landing = ref, None, None
        self.focus, self._share = None, {}
        self.look_at(ref)
        if self.focus:
            self._share = {self.focus: 1.0}

    def leave(self):
        """The camera goes back to the whole project."""
        self.release_aim()
        self.look_at(None)

    def release_aim(self):
        """After a pan the next turn belongs to whatever is now under the pointer."""
        self.aim = self._aimed_at = self.landing = None

    def take_aim(self, anchor: QPointF):
        """The frame under the pointer stays the one the wheel leads to until the pointer moves."""
        # Only lock an actual target. A turn can start over a gap and end on
        # a picture, or start on a neighbour right after Canvas gave us the camera.
        if self.aim is None or self._aimed_at is None or (anchor - self._aimed_at).manhattanLength() > _AIM:
            self.aim = self.frame_at(anchor, self.layer._node_at(anchor))
            self._aimed_at = QPointF(anchor) if self.aim is not None else None
            self.look_at(self.aim or self.focus)

    def wheel(self, event, anchor: QPointF):
        layer = self.layer
        pixel = event.pixelDelta().y()
        delta = event.angleDelta().y() or pixel
        if self.landing is not None and delta > 0:
            return   # already on the way into the frame
        self.landing = None
        layer._flight.stop()
        self.take_aim(anchor)
        self._snap = is_notch(delta, pixel)
        layer._free_wheel.turn(layer._scale, delta, anchor, layer._scale_free, pixel_delta=pixel, clamp=self.clamp)

    def turn(self, factor: float, anchor: QPointF):
        """The keys: a step of zoom at once, like a notch of the wheel."""
        layer = self.layer
        layer._free_wheel.stop()
        layer._flight.stop()
        self.landing, self._snap = None, True
        self.take_aim(anchor)
        self.zoom(self.clamp(layer._scale * factor), anchor)
        if factor > 1.0:
            self.settle(anchor)

    def zoom(self, scale: float, anchor: QPointF):
        """Zoom at the pointer. The card it leads to slides into the working area as it grows."""
        layer = self.layer
        before, origin = layer._camera()
        step, closer = abs(log(scale / before)), scale > before
        i = layer._ix.get(self.aim)
        card = self._card(i, before, origin) if i is not None else None
        pane = QRectF(layer.rect())
        if card is None or card.isEmpty():
            origin = anchor - (anchor - origin) * (scale / before)
        else:
            across, down = (anchor.x() - card.left()) / card.width(), (anchor.y() - card.top()) / card.height()
            moved = self._card(i, scale, origin)
            shift = anchor - moved.topLeft() - QPointF(across * moved.width(), down * moved.height())
            share = scale / self._work_scale(i) if moved.width() else 0.0
            if closer:
                pull = 1 - exp(-9 * smooth((share - 0.22) / 0.6) * step)
                shift += (pane.center() - moved.center() - shift) * pull
            origin += shift
            if closer:
                origin += self._kept_inside(i, scale, origin)
        bounds = layer._scene_bounds()
        far = 1.3 * max((plan.closed for plan in self.plans.values()), default=100.0)
        if not closer and scale < far and not bounds.isEmpty():
            pull = 1 - exp(-5 * step)
            origin += (self._room().center() - origin - bounds.center() * scale) * pull
        layer._scale = scale
        layer._centre = layer._bounded_centre((pane.center() - origin) / scale)
        layer._repaint()

    def _kept_inside(self, i: int, scale: float, origin: QPointF) -> QPointF:
        """While an opening deck fits the pane, all of it stays in sight."""
        plan = self.plans.get(self.deck_of.get(i))
        if plan is None or scale <= plan.closed:
            return QPointF()
        room, centre = self._room(), origin + QPointF(*self.layer._p[self.deck_of[i]]) * scale
        w, h = plan.width * scale, plan.reach * scale
        x = (max(room.left() - centre.x() + w / 2, 0.0) + min(room.right() - centre.x() - w / 2, 0.0)
             if w <= room.width() else 0.0)
        y = (max(room.top() - centre.y() + h / 2, 0.0) + min(room.bottom() - centre.y() - h / 2, 0.0)
             if h <= room.height() else 0.0)
        return QPointF(x, y) * smooth(plan.spread(scale) * 3)

    def settle(self, anchor: QPointF):
        """The wheel has rested. A frame at its working size opens there."""
        self.take_aim(anchor)
        layer = self.layer
        i = layer._ix.get(self.aim)
        if i is not None:
            if layer._scale >= self.WORK_SNAP * self._work_scale(i):
                self.enter(self.aim)
            return
        # Labels, gaps and a stretched last paint can miss the card the camera
        # has reached. Use the final projection, never a hidden card in a pile.
        centre = QPointF(layer.rect().center())
        over, ref = self.node_at(centre)
        if over:
            i = layer._ix.get(layer._hosts.get(ref, ref))
        else:
            rects = layer._geometry()[0]
            i = next((i for i, rect in enumerate(rects) if rect is not None and layer._node_kind[i] == "frame"
                      and i not in self.deck_of and rect.contains(centre)), None)
        if i is not None and layer._scale >= self.WORK_SNAP * self._work_scale(i):
            self.enter(layer._refs[i])

    def near_work(self, ref) -> bool:
        i = self.layer._ix.get(ref)
        return i is not None and self.layer._scale >= 0.6 * self._work_scale(i)

    def enter(self, ref):
        """Bring a frame into the working area and open it there."""
        self.layer._open(ref, edit=True, nearest=True)

    def fly_into(self, ref):
        """Bring the camera to where the frame fills the working area."""
        layer, i = self.layer, self.layer._ix.get(ref)
        self.landing = None
        if i is None or layer._p[i] is None:
            return
        spot, scale = QPointF(*layer._p[i]), self._work_scale(i)
        if abs(scale / layer._scale - 1) < 0.004 and (spot - layer._centre).manhattanLength() * scale < 2:
            return
        layer._remember()
        layer._fly(spot, scale)
        self.landing = self.aim = ref
        self._aimed_at = None
        self.look_at(ref)

    def landed(self):
        """The camera has arrived. The frame opens as soon as Canvas has it."""
        ref, self.landing = self.landing, None
        if ref is not None and ref == self.layer.owner.current:
            self.arrived(ref)

    def arrived(self, ref):
        """Canvas has the frame: show it once the camera is there, or leave the map if the user went on."""
        layer = self.layer
        if self.landing is not None:
            return
        entry, layer._entering = layer._entering, None
        if self.near_work(ref):
            layer._show_for_markup()
        elif entry is not None:
            # Canvas still gives the new image a zoom of its own, which is nobody's command.
            layer._entering = replace(entry, frame=None, started=perf_counter() - layer.ENTER_TIMEOUT + self.SETTLING)

    def approach(self, i: int):
        """Come close enough to see every frame of a deck."""
        layer = self.layer
        if i not in self.plans or layer._p[i] is None:
            return
        layer._remember()
        layer._fly(QPointF(*layer._p[i]), 1.02 * self.plans[i].opened)
        self.look_at(layer._refs[i])

    # --- drawing ----------------------------------------------------------------

    def order(self, nodes: list[int]) -> list[int]:
        """What comes later lies higher: a deck, its cards in time, the open deck over its neighbours."""
        spread = self.layer.drawing.pile_spread

        def height(i):
            deck = self.deck_of.get(i, i if i in self.members else -1)
            return spread.get(deck, 0.0) > 0.0, deck, i != deck, self._rank.get(i, 0)

        return sorted(nodes, key=height)

    def pictured(self, order: list[int], rects: list) -> tuple[set, list]:
        """Nodes that show their picture and what stands in the way of names."""
        layer = self.layer
        pictures, occupied = set(self.members).intersection(order), []
        for i in order:
            if i in self.deck_of:
                if layer.drawing.pile_turn[i][1] > 0.5:
                    pictures.add(i)
            elif i in self.members:
                if layer.drawing.pile_spread.get(i, 0.0) > 0.0:
                    occupied.append(self.plate(i, rects))
            elif layer._node_kind[i] == "frame" and rects[i].width() >= layer.WHOLE_PICTURES:
                pictures.add(i)
        return pictures, occupied

    def paint_open(self, painter: QPainter):
        """The open deck over the picture of the map, at the camera of this moment."""
        layer = self.layer
        if not self.open():
            self.markers, self._picture, self._still_key = {}, None, None
            return
        rects = layer._geometry()[0]
        # Signals on the links repaint a still map many times a second: from the second time it is a picture.
        key = None if layer._moving() else (layer.drawing.geometry_cache[0], layer._content_key(), layer._accents())
        if key is not None and self._picture is not None and self._picture[0] == key:
            painter.drawPixmap(0, 0, self._picture[1])
            return
        self._picture = None
        if key is None or key != self._still_key:
            self._still_key = key
            self._paint_opened(painter, rects)
            return
        ratio = layer.devicePixelRatioF()
        pixmap = QPixmap(round(layer.width() * ratio), round(layer.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        inner = QPainter(pixmap)
        try:
            self._paint_opened(inner, rects)
        finally:
            inner.end()
        self._picture = key, pixmap
        painter.drawPixmap(0, 0, pixmap)

    def _paint_opened(self, painter: QPainter, rects: list):
        layer, points = self.layer, self.layer._geometry()[2]
        self.markers = {}
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, t in self.open():
            if layer.appearance.halos:
                self._glow(painter, i, rects, t)
            self.paint(painter, i, rects, points, QRectF(layer.rect()))
        painter.restore()

    def paint_lights(self, painter: QPainter, order: list[int], rects: list):
        """The light of every deck, below everything else on the map."""
        if self.layer.appearance.halos:
            for n, i in enumerate(order):
                if n % 24 == 0:
                    yield
                if i in self.plans:
                    self._glow(painter, i, rects, self.layer.drawing.pile_spread.get(i, 0.0))

    def paint(self, painter: QPainter, i: int, rects: list, points: list, area: QRectF):
        """A deck with everything in it: folded for the picture of the map, or open."""
        layer, plan = self.layer, self.plans.get(i)
        pile, t = rects[i], layer.drawing.pile_spread.get(i, 0.0)
        if plan is None or pile is None:
            return
        plate, color = self.plate(i, rects), self._color(i)
        painter.save()
        base = painter.opacity()
        if t > 0.0:   # the folded deck in the picture of the map and its neighbours are under it
            painter.setOpacity(base * min(1.0, 5 * t))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(layer.palette().mid())
            painter.drawRoundedRect(plate, 8, 8)
            tint = QColor(color)
            tint.setAlphaF(0.34)
            painter.setBrush(tint if layer.appearance.halos else Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(plate, 8, 8)
            if layer._refs[i] in layer._chosen:
                layer._outline_chosen(painter, plate, 3.0)
            if t > 0.5 and self.links.get(i):
                painter.setOpacity(base * (2 * t - 1))
                layer._paint_links(painter, rects, points, [
                    rect is not None or point is not None for rect, point in zip(rects, points)],
                    overlay=True, chosen=self.links[i], chosen_only=True)
            painter.setOpacity(base)
        edge = QColor(layer._palette.text if layer._palette.dark else layer._palette.base)
        edge.setAlphaF(0.9)
        named = []
        current = layer._ix.get(layer.owner.current)
        accents = {layer._ix.get(ref) for ref in (layer.owner.current, layer._hover, layer._selected)}
        for frame in self.members[i]:
            turn, alpha = layer.drawing.pile_turn[frame]
            card = rects[frame]
            if frame == current and not layer._free:
                layer._paint_current_outline(painter, card)
                layer.drawing.markers.update((layer._refs[m], points[m]) for m in layer._inside.get(frame, ())
                                      if points[m] is not None)
                continue
            if alpha <= 0.02 or not card.adjusted(-0.1 * card.width(), -20, 0.1 * card.width(), 20).intersects(area):
                continue
            painter.save()
            painter.setOpacity(base * alpha)
            self._turn(painter, card, turn)
            self._paint_card(painter, frame, card, points, edge if t < self.NAMED and frame not in accents else None)
            if t > 0.0 and layer._chosen:
                self._paint_chosen(painter, frame, card)
            painter.restore()
            if t >= self.NAMED and card.width() >= 54:
                named.append((frame, card))
        for frame, card in named:
            self._name(painter, frame, card, plan)
        if t >= 0.5:
            painter.setOpacity(base * clamp(5 * (t - 0.5)))
            text, size = layer._titles[i]
            title = QRectF(QPointF(plate.center().x() - size.width() / 2, plate.top() - size.height() - 1), size)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(layer._palette.window)   # names of the map may lie there
            painter.drawRoundedRect(title.adjusted(-4, 0, 4, 0), 4, 4)
            layer._draw_title(painter, title, text, layer._title_color(layer._refs[i]))
        elif t <= 0.0 and len(self.members[i]) > len(plan.shown) and pile.width() >= 90:
            layer._paint_rest(painter, rects[self.members[i][-1]], self.totals[layer._refs[i]] - len(plan.shown))
        painter.restore()

    @staticmethod
    def _turn(painter, card: QRectF, turn: float):
        if turn:
            painter.translate(card.center())
            painter.rotate(turn)
            painter.translate(-card.center())

    def _color(self, i: int) -> QColor:
        return self.layer._clip_colors.get(self.layer._refs[i]) or self.layer._palette.kind("clip")

    def _glow(self, painter, i: int, rects: list, t: float):
        """One light of the clip's colour under all of its cards."""
        plate, scale = self.plate(i, rects), rects[i].width() / self.plans[i].width
        painter.save()
        painter.translate(plate.center())
        painter.scale(plate.width() / 2 + 0.34 * scale + 8, plate.height() / 2 + min(0.3 * scale, 120.0) + 8)
        light = QRadialGradient(0, 0, 1)
        tint = QColor(self._color(i))
        for stop, alpha in ((0.0, 0.95), (0.62, 0.6), (1.0, 0.0)):
            tint.setAlphaF(alpha * mix(1.0, 0.55, t))
            light.setColorAt(stop, tint)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillRect(QRectF(-1, -1, 2, 2), light)
        painter.restore()

    def _paint_card(self, painter, frame: int, card: QRectF, points: list, edge: QColor | None):
        layer, ref = self.layer, self.layer._refs[frame]
        layer._paint_frame(painter, ref, card, 0.0, edge=edge)
        w, h = layer._node_size[frame]
        if card.width() < 48 or abs(card.height() / card.width() * w / h - 1) > 0.02:
            return   # too small, or the picture is cut to the shape of the deck
        self.paint_pieces(painter, ref, card)
        kept, layer.drawing.markers = layer.drawing.markers, {}
        layer._paint_markup(painter, frame, card, points, True, 1.0)
        found, layer.drawing.markers = layer.drawing.markers, kept
        (self.markers if layer._free and not self.still else layer.drawing.markers).update(found)

    def _paint_chosen(self, painter, frame: int, card: QRectF):
        """The set of Ctrl and Shift on a card of an open deck."""
        layer = self.layer
        if layer._refs[frame] in layer._chosen:
            layer._outline_chosen(painter, card, 3.0)
        markers = self.markers if layer._free and not self.still else layer.drawing.markers
        for ref in (layer._refs[m] for m in layer._inside.get(frame, ())):
            if ref in layer._chosen and ref in markers:
                layer._outline_chosen(painter, layer._marker_box(ref, markers[ref], card))

    def paint_pieces(self, painter, ref, card: QRectF):
        """The images a composite frame consists of."""
        pieces = self.layer._rows[ref].node.pieces
        if not pieces or card.width() < 60:
            return
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(self.layer._palette.highlight, 2.0 if card.width() > 300 else 1.2))
        for x, y, w, h in pieces:
            painter.drawRect(QRectF(card.left() + x * card.width(), card.top() + y * card.height(),
                                    w * card.width(), h * card.height()))
        painter.restore()

    def _name(self, painter, frame: int, card: QRectF, plan):
        layer, metrics = self.layer, painter.fontMetrics()
        ref = layer._refs[frame]
        room = 1.06 * card.width()
        text = metrics.elidedText(layer._label(ref, short=card.width() < 150), Qt.TextElideMode.ElideRight, int(room))
        painter.setOpacity(1.0)
        layer._draw_title(painter, QRectF(card.center().x() - room / 2, card.bottom() + 2, room, metrics.height()),
                          text, layer._title_color(ref))

    def paint_raised(self, painter, frame: int, card: QRectF):
        """A card pointed at in a folded deck comes out over the others, to be seen as a whole."""
        turn, alpha = self.layer.drawing.pile_turn.get(frame, (0.0, 0.0))
        if alpha <= 0.5:
            return
        painter.save()
        self._turn(painter, card, turn)
        self.layer._paint_frame(painter, self.layer._refs[frame], card, 0.0, edge=self.layer._palette.highlight)
        painter.restore()
