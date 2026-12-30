"""Shared steps of the project map drivers.

The map is reached the way a user reaches it: Ctrl+- on the Canvas until the
neighbourhood of the frame shows, the overview button of the map bar, the map
menu (``canvasProjectMapOptions``) and the gear (``canvasProjectMapSettings``).
Points on the map come from the geometry the layer draws at its current camera
and are checked with the layer's own hit test and with the widget that really
lies under them before a press. Every map driver restores what it changed: the
map view of the owner, the look of the gear, the switch and the frame on Canvas.

The drivers of ``map.py`` work on the part of the map around a frame: its branches, stacks
and reach do not exist on the whole map, which the program shows by default. The whole
map has its own drivers in ``whole_map.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import hypot
from time import monotonic

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QMenu, QStyle

from ...window_input import test_input
from ..harness import ActionFailed, require
from .registry import driver

CTRL = Qt.KeyboardModifier.ControlModifier
LEFT, RIGHT, MIDDLE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton


def layer(h):
    return h.selector.canvas_map_layer


def owner(h):
    return h.canvas.project_map


def note(h, identity, **values):
    """Evidence for the report of one action."""
    record = h.results.get(identity)
    if record is not None:
        record.setdefault("evidence", {}).update(values)


# --- state -----------------------------------------------------------------------------------

@dataclass
class MapState:
    view: object
    appearance: object
    enabled: bool
    frame_ref: str
    frame_index: int | None
    history: list


def frame_ref(h) -> str:
    return str(getattr(h.canvas.image_source, "frame_ref", "") or "")


def capture_state(h) -> MapState:
    m, o = layer(h), owner(h)
    frame = h.ex.final_evidence.get("frame") or {}
    return MapState(o.user_view, m.appearance, bool(m.enabled), frame.get("frame_ref") or frame_ref(h),
                    frame.get("index"), list(m._history))


def close_popups():
    for _ in range(6):
        popup = QApplication.activePopupWidget()
        if popup is None:
            break
        popup.hide()
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMenu) and widget.isVisible():
            widget.hide()


def go_to_frame(h, index, ref, label="Возврат к кадру проверки"):
    if frame_ref(h) == ref or index is None:
        return
    h.selector.screen_capture_widget.go_to_frame(index)
    yield h.ex.wait(lambda: frame_ref(h) == ref, label, 60)
    h.selector.fit_zoom()
    yield h.ex.settle(0.2)


def restore(h, state: MapState):
    """Put the map back as the action found it; return what could not be restored."""
    m, o = layer(h), owner(h)
    problems = []

    def step(label, function):
        try:
            function()
        except Exception as error:  # every other step still runs
            problems.append(f"{label}: {error}")

    step("меню", close_popups)
    if m.settings is not None:
        step("шестерёнка", m.settings.hide)
    if m.toggle.isChecked() != state.enabled:
        step("выключатель карты", lambda: m.toggle.setChecked(state.enabled))
    if m.appearance != state.appearance:
        step("вид карты", lambda: m.set_appearance(state.appearance))
    if o.pending_source is not None:
        step("начатая связь", lambda: o.start_connection(None, o.revision))
    if frame_ref(h) != state.frame_ref:
        try:
            yield from go_to_frame(h, state.frame_index, state.frame_ref)
        except Exception as error:
            problems.append(f"кадр: {error}")
    if o.presenting:
        step("показ агента", lambda: o.restore_user_view(o.revision))
    if o.user_view != state.view:
        step("представление карты", lambda: o.present(state.view, o.revision))
    step("обзор", m._leave_free)
    if m._expanded is not None:
        step("ветки", m.expand_all)
    if m._history != state.history:  # the next action starts with the same «Назад»
        m._history[:] = state.history
        step("панель карты", m._update_hud)
    h.selector.fit_zoom()
    yield h.ex.settle(0.15)
    if frame_ref(h) != state.frame_ref:
        problems.append("кадр проверки не вернулся")
    if o.user_view != state.view:
        problems.append(f"представление карты осталось {o.user_view}")
    if m.appearance != state.appearance:
        problems.append("вид карты не вернулся")
    return problems


def map_driver(*identities, extent="part"):
    """Register a map driver: show this extent, wait for the map, run it, restore the map state.

    The drivers act on nodes of clips and their links, so the whole map is shown with them.
    """
    def register(function):
        def drive(h):
            state = capture_state(h)
            failed = True
            try:
                layer(h).set_appearance(replace(layer(h).appearance, extent=extent, clips="nodes"))
                yield from ready(h)
                yield from function(h)
                failed = False
            finally:
                problems = yield from restore(h, state)
                if problems:
                    for identity in identities:
                        note(h, identity, restore_problems=problems)
                    if not failed:
                        raise ActionFailed("Состояние карты не восстановлено: " + "; ".join(problems))
        drive.__name__ = function.__name__
        driver(*identities)(drive)
        return function
    return register


# --- waits -----------------------------------------------------------------------------------

def ready(h, seconds=90):
    """The index is built and the layer shows the newest scene with laid out nodes."""
    m, o = layer(h), owner(h)

    def done():
        state = o.index_state
        if state == "failed":
            raise ActionFailed("Карта не построена (index_state=failed)")
        if state == "idle":
            o.scene()  # the layer asks for the scene only while the map can be shown
            return False
        # Under an image that fills the pane the whole map waits with a change until it is seen.
        return (state == "ready" and (m._revision == o.revision or m._late) and bool(m._rows)
                and any(target is not None for target in m._target_list))

    yield h.ex.wait(done, "Карта проекта построена и разложена", seconds)


def still(h):
    m = layer(h)
    return (not m._moving() and not m._free_wheel.running
            and not m._view_transform.smooth_wheel.running
            and m._flight.state() != QVariantAnimation.State.Running and not m._timer.isActive())


def settled(h, label="Карта остановилась", seconds=60):  # a busy machine draws the map slowly
    m, o = layer(h), owner(h)
    yield h.ex.wait(lambda: still(h) and m._revision == o.revision, label, seconds)
    yield h.ex.settle(0.1)


def zoom_share(h, share):
    """Precondition: the Canvas zoomed so that the image takes ``share`` of the pane.

    The zoom is not the action under test (Canvas zoom keys are covered by
    ``keyboard.zoom``): one step of the view transform instead of many re-renders
    of a large Canvas.
    """
    m = layer(h)
    h.selector.fit_zoom()
    yield h.ex.settle(0.1)
    for _ in range(3):
        if abs(m._share() - share) <= 0.005:
            break
        h.selector.view_transform.apply_zoom_at_viewport_center(h.view.scale_factor * share / m._share())
        yield h.ex.settle(0.1)
    require(abs(m._share() - share) <= 0.01, f"Холст не встал на долю {share}: {m._share():.3f}")
    require(not m._free, "Масштаб холста передал камеру карте")


def neighbourhood(h, share=0.42):
    """The frame's neighbourhood fully shown around the image (the map is opaque below 0.48)."""
    m = layer(h)
    yield from zoom_share(h, share)
    yield h.ex.wait(lambda: m.isVisible() and m._alpha() > 0.99 and bool(m.drawing.cards),
                    "Окрестность кадра показана на карте", 15)
    yield from settled(h)


def overview(h):
    """The overview of the whole scene through the map bar's «Обзор карты» button."""
    m = layer(h)
    yield from neighbourhood(h)
    click(m.hud.overview_button)
    yield h.ex.wait(lambda: m._free, "Кнопка «Обзор карты» включила обзор", 5)
    yield from settled(h)
    require(m.hud.overview_button.isChecked(), "Кнопка «Обзор карты» не отмечена в обзоре")


def home_close(h):
    """In the overview: the current frame large enough to show its markup (button «К текущему кадру»)."""
    m = layer(h)
    click(m.hud.home_button)
    yield from settled(h, "Камера долетела до текущего кадра")
    rect = screen_rect(h, owner(h).current)
    require(rect is not None and rect.width() >= 48, f"Текущий кадр на карте мал: {rect}")
    yield h.ex.wait(lambda: bool(m.drawing.markers), "Разметка текущего кадра видна на карте", 5)
    yield from settled(h)


# --- input -----------------------------------------------------------------------------------

def click(button):
    require(button.isVisible() and button.isEnabled(), f"Кнопка {button.objectName()} недоступна")
    point = button.rect().center()
    if isinstance(button, QCheckBox):  # the row is wider than its box and text, and only those react
        point.setX(button.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth) // 2)
    test_input().click(button, point, LEFT)


def _pt(point) -> QPoint:
    """Mouse positions are whole pixels: a press and the moves after it use the same grid."""
    return QPointF(point).toPoint()


def under(h, point) -> object:
    m = layer(h)
    return m.parentWidget().childAt(_pt(point))


def press_layer(h, point, button=LEFT):
    m = layer(h)
    target = under(h, point)
    require(target is m, f"Под точкой {point.x():.0f},{point.y():.0f} не карта, а "
                         f"{target.objectName() if target is not None else None}")
    test_input().press(m, _pt(point), button)


def move_layer(h, point, button=LEFT):
    m = layer(h)
    test_input().move(m, _pt(point), buttons=button)


def drag_layer(h, start, end, button=LEFT, steps=8):
    """Press, move in steps with the button held, release: one gesture on the map."""
    m = layer(h)
    start, end = QPointF(_pt(start)), QPointF(_pt(end))
    press_layer(h, start, button)
    for index in range(1, steps + 1):
        move_layer(h, start + (end - start) * (index / steps), button)
    test_input().release(m, _pt(end), button)


def click_layer(h, point, button=LEFT):
    m = layer(h)
    press_layer(h, point, button)
    test_input().release(m, _pt(point), button)


def double_click_layer(h, point):
    m = layer(h)
    require(under(h, point) is m, "Под точкой двойного щелчка не карта")
    test_input().double_click(m, _pt(point))
    test_input().release(m, _pt(point))


def context_menu(h, point) -> QMenu:
    """Right button on the map: the press and the context menu event Qt sends after it."""
    m = layer(h)
    point = _pt(point)
    press_layer(h, QPointF(point), RIGHT)
    test_input().release(m, point, RIGHT)
    if not test_input().synthesizes_context_menu:
        QApplication.sendEvent(m, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, m.mapToGlobal(point)))
    menu = QApplication.activePopupWidget()
    require(isinstance(menu, QMenu) and menu.isVisible(), "Меню узла не открылось")
    return menu


def menu_texts(menu) -> list[str]:
    return [action.text().replace("&", "") for action in menu.actions() if not action.isSeparator()]


def wheel(widget, point, delta, modifiers=Qt.KeyboardModifier.NoModifier):
    test_input().wheel(widget, QPointF(point).toPoint(), delta, modifiers)


def key(h, key, modifiers=Qt.KeyboardModifier.NoModifier):
    """A key typed on the map: it owns the keyboard in the overview."""
    m = layer(h)
    test_input().key(m, key, modifiers)


def pick(h, button, *path, seconds=6.0):
    """Click a button whose menu opens modally, then the item at ``path`` (texts, submenus first).

    Returns, per menu level, ``{text: (enabled, checked)}`` as the user saw it.
    """
    require(button.isVisible() and button.isEnabled(), f"Кнопка {button.objectName()} недоступна")
    steps, seen, errors = list(path), [], []
    started = monotonic()
    timer = QTimer(h.selector)
    timer.setInterval(25)

    def poll():
        if monotonic() - started > seconds:
            errors.append("меню не закрылось вовремя")
            timer.stop()
            close_popups()
            return
        popup = QApplication.activePopupWidget()
        if not isinstance(popup, QMenu) or not popup.isVisible() or not steps:
            return
        if seen and seen[-1][0] is popup:
            return  # a submenu opens after a short delay
        items = {action.text().replace("&", ""): action for action in popup.actions() if not action.isSeparator()}
        seen.append((popup, {text: (action.isEnabled(), action.isChecked()) for text, action in items.items()}))
        action = items.get(steps[0])
        if action is None or not action.isEnabled():
            errors.append(f"нет доступного пункта «{steps[0]}» среди {list(items)}")
            close_popups()
            return
        steps.pop(0)
        test_input().click(popup, popup.actionGeometry(action).center(), LEFT)

    timer.timeout.connect(poll)
    timer.start()
    try:
        test_input().click(button, button.rect().center(), LEFT)
    finally:
        timer.stop()
        timer.deleteLater()
    close_popups()
    require(not errors, "Меню карты: " + "; ".join(errors))
    require(not steps, f"Меню не дошло до пунктов {steps}")
    return [items for _menu, items in seen]


# --- geometry --------------------------------------------------------------------------------

def screen_rect(h, ref) -> QRectF | None:
    """Where the layer draws the card of ``ref`` at its current camera."""
    m = layer(h)
    i = m._ix.get(ref, -1)
    if i < 0:
        return None
    rects = m._geometry()[0]
    return QRectF(rects[i]) if rects[i] is not None else None


def marker_point(h, ref) -> QPointF | None:
    m = layer(h)
    i = m._ix.get(ref, -1)
    if i < 0:
        return None
    point = m._geometry()[2][i]
    return QPointF(point) if point is not None else None


def hits(h, point, ref) -> bool:
    m = layer(h)
    return m._node_at(QPointF(_pt(point))) == ref and under(h, point) is m


def inside_pane(h, point, margin=30) -> bool:
    return QRectF(layer(h).rect()).adjusted(margin, margin, -margin, -margin).contains(point)


def _grid(rect, steps=5):
    yield rect.center()
    for gy in range(steps):
        for gx in range(steps):
            yield QPointF(rect.left() + rect.width() * (gx + 0.5) / steps,
                          rect.top() + rect.height() * (gy + 0.5) / steps)


def marker_rect(h, ref) -> QRectF | None:
    """The hit region of hosted markup, as ``_node_at`` measures it."""
    m = layer(h)
    point = marker_point(h, ref)
    host = screen_rect(h, m._hosts.get(ref))
    if point is None or host is None:
        return None
    return m._marker_box(ref, point, host, 12.0)


def hit_point(h, ref, avoid=QRectF()):
    """A whole-pixel point where the map's own hit test returns ``ref`` and nothing covers the map."""
    rect = marker_rect(h, ref) if ref in layer(h)._hosts else screen_rect(h, ref)
    if rect is None:
        return None
    for point in _grid(rect):
        point = QPointF(_pt(point))
        if inside_pane(h, point) and not avoid.contains(point) and hits(h, point, ref):
            return point
    return None


def describe_frames(h) -> str:
    """Why each frame card can or cannot be aimed at: for failure messages."""
    m, o = layer(h), owner(h)
    image = QRectF(h.view.geometry())
    rows = []
    for i, ref in enumerate(m._refs):
        if ref.kind != "frame":
            continue
        rect = screen_rect(h, ref)
        centre = rect.center() if rect is not None else None
        hub = m._pile_of.get(i, i if i in m._piles else -1)
        target = under(h, centre) if centre is not None else None
        rows.append(
            f"{ref.id[-6:]}{' cur' if ref == o.current else ''} shown={m._shown_node[i]} "
            f"places={len(m._indices.get(ref, ()))} rect={None if rect is None else tuple(round(v) for v in rect.getRect())} "
            f"in_image={bool(centre is not None and image.contains(centre))} pile={hub}:{m.drawing.pile_spread.get(hub)} "
            f"alpha={m.drawing.picture_alpha.get(ref)} hit={m._node_at(centre) if centre is not None else None} "
            f"under={target.objectName() if target is not None else None}")
    return f"free={m._free} pane={m.width()}x{m.height()} image={tuple(round(v) for v in image.getRect())}; " + " | ".join(rows)


def neighbour_frames(h, single=False):
    """Frame cards the user can aim at: drawn, not the current frame, not under the image or a widget."""
    m, o = layer(h), owner(h)
    current = o.current
    image = QRectF(h.view.geometry()) if not m._free else QRectF()
    current_card = screen_rect(h, current) if m._free else None
    rows = []
    for i, ref in enumerate(m._refs):
        if ref.kind != "frame" or ref == current or not m._shown_node[i]:
            continue
        if single and len(m._indices.get(ref, ())) != 1:
            continue
        rect = screen_rect(h, ref)
        if rect is None or rect.width() < 24:
            continue
        hub = m._pile_of.get(i, i if i in m._piles else -1)
        if hub >= 0 and m.drawing.pile_spread.get(hub, 1.0) < 0.6:
            continue
        point = hit_point(h, ref, image.united(current_card) if current_card is not None else image)
        if point is None:
            continue
        rows.append((rect.width(), ref, point))
    rows.sort(key=lambda row: -row[0])
    return [(ref, point) for _width, ref, point in rows]


def element_markers(h):
    """Element markers of the current frame with a point that the map's own hit test returns."""
    m, o = layer(h), owner(h)
    current = o.current
    found = []
    for ref, host in m._hosts.items():
        if ref.kind != "element" or host != current or ref not in m.drawing.markers:
            continue
        point = hit_point(h, ref)
        if point is not None:
            found.append((ref, point))
    return found


def markers_of(h, kind, host):
    m = layer(h)
    return [(ref, point) for ref, point in ((ref, hit_point(h, ref)) for ref, owner_ref in m._hosts.items()
                                           if ref.kind == kind and owner_ref == host and ref in m.drawing.markers)
            if point is not None]


def empty_point(h, avoid_image=True):
    """A point of the map with no node, title, link or widget under it."""
    m = layer(h)
    image = QRectF(h.view.geometry()) if avoid_image and not m._free else QRectF()
    rects = [rect.adjusted(-12, -12, 12, 12) for rect in m._geometry()[0] if rect is not None]
    width, height = m.width(), m.height()
    for gy in (0.5, 0.35, 0.65, 0.2, 0.8):
        for gx in (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9):
            point = QPointF(width * gx, height * gy)
            if image.contains(point) or any(rect.contains(point) for rect in rects):
                continue
            if m._node_at(point) is not None or m._links_at(point) or under(h, point) is not m:
                continue
            return point
    return None


def near(a: QPointF, b: QPointF, tolerance: float) -> bool:
    return hypot(a.x() - b.x(), a.y() - b.y()) <= tolerance
