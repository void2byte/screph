"""Drivers of mouse gestures on the Canvas.

Every press, move, wheel and key goes through ``h.input`` (window messages on
the real platform, Qt test events offscreen), so the user's cursor, keyboard
and focus stay theirs. Drivers that create objects wait until the Canvas map
has finished indexing before and after the change: drawing while it copies the
markup hits the known ``project_map/indexing.py`` race, which these gestures do
not test.
"""

import logging
from time import monotonic

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractButton, QApplication, QMenu, QToolButton

from screen_selector.selector.domain.selection_subject import SelectionSubject

from ..harness import ActionFailed, ActionSkipped, require
from .registry import driver

logger = logging.getLogger(__name__)

CTRL, SHIFT, ALT = (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier,
                    Qt.KeyboardModifier.AltModifier)
LEFT, RIGHT, MIDDLE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton
# Properties that bind a frame to the CV panel: selecting such a frame hits the
# known "SelectionCoordinator: failed to sync CV panel" product bug.
CV_KEYS = ("cv_compute_binding", "cv_compute_lifecycle")


# --- helpers ----------------------------------------------------------------------------------
def _double_click_pause():
    """Seconds after which a second click at the same point is not a double click."""
    return QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000 + 0.15


def _modified_click(h, point, modifiers):
    h.input.click(h.view, h.scene.point(*point), LEFT, modifiers)


def _drag(h, start, end, steps=6):
    h.scene.press(*start)
    for index in range(1, steps + 1):
        h.scene.move(start[0] + (end[0] - start[0]) * index / steps,
                     start[1] + (end[1] - start[1]) * index / steps, held=True)
    h.scene.release(*end)


def _wait(h, condition, label, seconds=5.0):
    """Wait for ``condition``; a miss fails this action, not the whole scenario.

    ``h.ex.wait`` past its deadline ends the scenario, so the wait here always
    completes and the outcome is checked with ``require``.
    """
    end = monotonic() + seconds
    yield h.ex.wait(lambda: condition() or monotonic() >= end, label, seconds + 10)
    require(condition(), f"{label}: нет за {seconds:g} с")


def _map_idle(h):
    jobs = getattr(getattr(h.canvas, "project_map", None), "_jobs", None)
    return jobs is None or (jobs._pending is None and jobs._running is None)


def _wait_map(h):
    yield from _wait(h, lambda: _map_idle(h), "Карта проекта закончила индексацию", 30)


def _hits(h, x, y):
    from screen_selector.selector.ui.canvas.interaction.frames.picking import subjects_at_point

    return tuple(subjects_at_point(h.canvas, QPointF(float(x), float(y))))


def _item(h, subject):
    store = h.canvas.features_cache if subject.kind.value == "feature" else h.canvas.elements_cache
    return store.get(subject.id)


def _cv_bound(h, subject):
    item = _item(h, subject)
    properties = getattr(item, "properties", None) or {}
    return any(key in properties for key in CV_KEYS)


def _on_screen(h, x, y):
    point = h.view.map_canvas_to_widget(QPointF(x, y)).toPoint()
    area = h.scroll_area()
    if not h.view.rect().contains(point):
        return False
    return area is None or area.viewport().rect().contains(h.view.mapTo(area.viewport(), point))


def _in_image(h, x, y, margin=2):
    image = h.canvas.image_source.image
    return margin <= x <= image.width() - margin and margin <= y <= image.height() - margin


def _empty(h, x, y):
    return _in_image(h, x, y) and _on_screen(h, x, y) and not _hits(h, x, y)


def _empty_point(h):
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для нового объекта")
    return point


def _new(before, now):
    return [key for key in now if key not in before]


def _history_since(h, index):
    """Labels of the history entries recorded since ``index``, oldest first (evidence in the log)."""
    stack = h.history.stack
    return [stack.text(i) for i in range(index, stack.index())]


def _geometry(item):
    from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_geometry

    return frame_geometry(item)


def _set_intent(h, intent_value):
    """Alt+digit, as the creation-intent shortcuts of the tools panel."""
    from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG

    position = [entry.intent.value for entry in CREATION_INTENT_CATALOG].index(intent_value) + 1
    h.scene.key(getattr(Qt.Key, f"Key_{position}"), ALT)


def _restore_tools(h):
    """The element intent with the rectangle shape: the state the other drivers expect."""
    h.scene.reset_transient_interaction()
    h.scene.tool("select")
    _set_intent(h, "element")
    h.scene.tool("create")
    h.scene.tool("select")


def _choose_tool(h, intent_value, mode):
    """Pick the creation intent by its key and the shape by its panel button."""
    from screen_selector.selector.application.creation_tools import creation_spec_for_mode

    h.scene.tool("select")
    _set_intent(h, intent_value)
    yield h.ex.settle(0.05)
    spec = creation_spec_for_mode(mode)
    shape_mode = {"rect": "create", "ellipse": "create_ellipse", "polygon": "create_polygon",
                  "path": "create_lasso"}.get(spec.shape if spec is not None else "")
    if shape_mode is not None:
        h.scene.tool(shape_mode)
        yield h.ex.settle(0.05)
    require(h.canvas.mode.value == mode, f"Инструмент {mode} не включился: {h.canvas.mode.value}")


def _poll_popup(h, choose, attempts=80):
    """Answer a menu that runs its own event loop (QMenu.exec) with ``h.input``."""
    left = [attempts]

    def poll():
        menu = QApplication.activePopupWidget()
        if isinstance(menu, QMenu) and menu.isVisible() and choose(menu):
            return
        if left[0] > 0:
            left[0] -= 1
            QTimer.singleShot(25, poll)

    QTimer.singleShot(25, poll)


def _close_popups(h):
    """Close what a right release may leave open, with Escape as a person would."""
    for _attempt in range(3):
        popup = QApplication.activePopupWidget()
        if popup is None:
            return
        h.input.key(popup, Qt.Key.Key_Escape)


def _set_click_create(h, enabled):
    """The universal tool's "Создание кликом" item of the interaction settings (gear) menu."""
    from screen_selector.selector.ui.tools.panel_components.interaction_settings import CLICK_CREATE_ACTION

    panel = h.selector.tools_panel
    if bool(panel.click_create) == bool(enabled):
        return
    gear = h.selector.findChild(QToolButton, "canvasInteractionSettings")
    require(gear is not None and gear.isVisible() and gear.isEnabled(), "Кнопка настроек взаимодействия недоступна")

    def choose(menu):
        for action in menu.actions():
            if action.objectName() == CLICK_CREATE_ACTION:
                h.input.click(menu, menu.actionGeometry(action).center())
                return True
        return False

    _poll_popup(h, choose)
    h.input.click(gear, gear.rect().center())


def _palette():
    for widget in QApplication.topLevelWidgets():
        if widget.objectName() == "canvasToolPalette" and widget.isVisible():
            return widget
    for widget in QApplication.allWidgets():
        if type(widget).__name__ == "CanvasToolPalette" and widget.isVisible():
            return widget
    return None


def _scroll(h):
    area = h.scroll_area()
    return area.horizontalScrollBar().value(), area.verticalScrollBar().value()


def _pan_offsets(h, distance=40):
    """A drag (in screen pixels) the scroll ranges allow in full: dragging right lowers the value."""
    area = h.scroll_area()
    result = []
    for bar in (area.horizontalScrollBar(), area.verticalScrollBar()):
        if bar.value() - distance >= bar.minimum():
            result.append(distance)
        elif bar.value() + distance <= bar.maximum():
            result.append(-distance)
        else:
            raise ActionSkipped("Полосы прокрутки не дают сдвинуть вид")
    return result


def _view_drag(h, start, offsets, button, *, steps=6, to_viewport=False):
    """A drag along a fixed screen path, as the user's hand moves the pointer.

    ``start`` is a viewport point. The view moves inside the viewport while it
    pans, so every step is mapped to the view anew (or sent to the viewport
    itself for the margin around the image).
    """
    viewport = h.scroll_area().viewport()

    def target(index):
        point = QPoint(round(start.x() + offsets[0] * index / steps), round(start.y() + offsets[1] * index / steps))
        return (viewport, point) if to_viewport else (h.view, h.view.mapFrom(viewport, point))

    widget, point = target(0)
    h.input.press(widget, point, button)
    for index in range(1, steps + 1):
        widget, point = target(index)
        h.input.move(widget, point, buttons=button)
    # Mapped again: the view has moved since the last step. A release elsewhere than
    # the last move makes Qt send a move to it first, and that move would pan again.
    widget, point = target(steps)
    h.input.release(widget, point, button)


def _require_pan(h, before, offsets, label):
    after = _scroll(h)
    moved = (before[0] - after[0], before[1] - after[1])
    require(all(abs(m - o) <= 2 for m, o in zip(moved, offsets)),
            f"{label}: вид сдвинулся на {moved} вместо {tuple(offsets)}")


def _frames(h, predicate=None, max_area=0.25):
    """Visible, aimable frames of the shown image without a CV binding: (subject, item)."""
    image = h.canvas.image_source.image
    limit = image.width() * image.height() * max_area
    scale = h.view.scale_factor
    for key, item in list(h.canvas.visible_elements_map().items()):
        subject = SelectionSubject.element(key)
        if _cv_bound(h, subject) or (predicate is not None and not predicate(item)):
            continue
        x1, y1, x2, y2 = h.scene.bounds(subject)
        if (x2 - x1) * scale < 14 or (y2 - y1) * scale < 14 or (x2 - x1) * (y2 - y1) > limit:
            continue
        yield subject, item


def _aim(h, subject):
    """A point of ``subject`` where it is the first frame under the pointer."""
    x1, y1, x2, y2 = h.scene.bounds(subject)
    for fx, fy in ((0.5, 0.5), (0.3, 0.3), (0.7, 0.7), (0.3, 0.7), (0.7, 0.3), (0.15, 0.5), (0.85, 0.5)):
        x, y = x1 + (x2 - x1) * fx, y1 + (y2 - y1) * fy
        if _on_screen(h, x, y) and _hits(h, x, y)[:1] == (subject,):
            return x, y
    raise ActionFailed(f"Нет точки, где щелчок попадает в {subject.id}")


def _two_frames(h, roles=("element", "element2"), exclude=()):
    """Two frames a click reaches first, without a CV binding (the frames of ``roles`` first)."""
    chosen = []
    for role in roles:
        subject = h.subjects.get(role)
        if subject is not None and subject not in exclude and not _cv_bound(h, subject):
            try:
                chosen.append((subject, _aim(h, subject)))
            except ActionFailed:
                pass
    for subject, _item_ in _frames(h):
        if len(chosen) >= 2:
            break
        if subject in exclude or subject in [s for s, _p in chosen]:
            continue
        try:
            chosen.append((subject, _aim(h, subject)))
        except ActionFailed:
            continue
    if len(chosen) < 2:
        raise ActionSkipped("На кадре нет двух рамок, доступных щелчку")
    return chosen[:2]


# --- selection -------------------------------------------------------------------------------
@driver("gestures.hover")
def hover(h):
    subject = h.subject("element")
    h.scene.tool("select")
    h.scene.move(*h.inside(subject, 0.5, 0.5))
    yield h.ex.settle(0.15)
    require(h.canvas.hover_element_id == subject.id, f"Наведение подсветило {h.canvas.hover_element_id}")


@driver("gestures.click_select")
def click_select(h):
    subject = h.subject("element")
    h.scene.tool("select")
    h.scene.click(*h.inside(subject, 0.5, 0.5))
    yield h.ex.settle(0.15)
    require(h.canvas.selection_subject == subject, f"Щелчок выбрал {h.canvas.selection_subject}")


@driver("gestures.click_cycle")
def click_cycle(h):
    """Two clicks at one point where frames overlap select the next one under the pointer."""
    h.scene.tool("select")
    found = None
    for subject, _item_ in sorted(_frames(h), key=lambda row: (row[1].x2 - row[1].x1) * (row[1].y2 - row[1].y1)):
        x1, y1, x2, y2 = h.scene.bounds(subject)
        for fx, fy in ((0.5, 0.5), (0.3, 0.3), (0.7, 0.7)):
            x, y = x1 + (x2 - x1) * fx, y1 + (y2 - y1) * fy
            candidates = _hits(h, x, y) if _on_screen(h, x, y) else ()
            if (len(candidates) >= 2 and all(c.kind.value in {"element", "feature"} for c in candidates)
                    and not any(_cv_bound(h, c) for c in candidates)):
                found = (x, y), candidates
                break
        if found:
            break
    if found is None:
        raise ActionSkipped("На кадре нет места, где перекрываются рамки без CV-привязки")
    point, candidates = found
    pause = _double_click_pause()
    h.scene.click(*point)
    yield h.ex.settle(pause)
    first = h.canvas.selection_subject
    require(first in candidates, f"Первый щелчок выбрал {first}, а под указателем {candidates}")
    h.scene.click(*point)
    yield h.ex.settle(pause)
    second = h.canvas.selection_subject
    require(second in candidates and second != first,
            f"Повторный щелчок не перешёл к следующей рамке: {first} → {second}; под указателем до щелчков "
            f"{[str(c.id) for c in candidates]}, после {[str(c.id) for c in _hits(h, *point)]}, "
            f"режим {h.canvas.mode.value}")


@driver("gestures.ctrl_click")
def ctrl_click(h):
    # A plain click only selects; the selection set holds what Ctrl+click toggles in.
    (first, p1), (second, p2) = _two_frames(h)
    h.scene.tool("select")
    _modified_click(h, p1, CTRL)
    _modified_click(h, p2, CTRL)
    yield h.ex.settle(0.15)
    require({first, second} <= set(h.canvas.selection_set),
            f"Ctrl+щелчки собрали набор {sorted(map(str, h.canvas.selection_set))}")
    # A second press at the same point within the double-click interval is a double click.
    yield h.ex.settle(_double_click_pause())
    _modified_click(h, p2, CTRL)
    yield h.ex.settle(0.15)
    require(second not in set(h.canvas.selection_set) and first in set(h.canvas.selection_set),
            "Повторный Ctrl+щелчок не убрал рамку из набора")


@driver("gestures.shift_click")
def shift_click(h):
    (first, p1), (second, p2) = _two_frames(h)
    h.scene.tool("select")
    _modified_click(h, p1, SHIFT)
    _modified_click(h, p2, SHIFT)
    yield h.ex.settle(0.15)
    require({first, second} <= set(h.canvas.selection_set),
            f"Shift+щелчки собрали набор {sorted(map(str, h.canvas.selection_set))}")
    yield h.ex.settle(_double_click_pause())
    _modified_click(h, p2, SHIFT)
    yield h.ex.settle(0.15)
    require({first, second} <= set(h.canvas.selection_set), "Повторный Shift+щелчок убрал рамку из набора")


def _enclosing(h, subject, margin=6):
    x1, y1, x2, y2 = h.scene.bounds(subject)
    return (x1 - margin, y1 - margin), (x2 + margin, y2 + margin)


def _marquee(h, start, end, modifiers):
    h.input.press(h.view, h.scene.point(*start), LEFT, modifiers)
    for index in range(1, 7):
        h.input.move(h.view, h.scene.point(start[0] + (end[0] - start[0]) * index / 6,
                                          start[1] + (end[1] - start[1]) * index / 6),
                     buttons=LEFT, modifiers=modifiers)
    h.input.release(h.view, h.scene.point(*end), LEFT, modifiers)


@driver("gestures.marquee")
def marquee(h):
    subject = h.subject("element")
    h.scene.tool("select")
    start, end = _enclosing(h, subject)
    _marquee(h, start, end, SHIFT)
    yield h.ex.settle(0.2)
    require(subject in set(h.canvas.selection_set) or h.canvas.selection_subject == subject,
            "Рамка выбора не выбрала охваченную рамку")


@driver("gestures.marquee_alt")
def marquee_alt(h):
    """Alt+drag from an empty place: frames inside the marquee leave the selection set."""
    (first, p1), (second, p2) = _two_frames(h)
    h.scene.tool("select")
    _modified_click(h, p1, CTRL)
    _modified_click(h, p2, CTRL)
    yield h.ex.settle(0.15)
    require({first, second} <= set(h.canvas.selection_set), "Ctrl+щелчки не собрали набор из двух рамок")
    x1, y1, x2, y2 = h.scene.bounds(first)
    # Alt+press on a frame selects it, so the marquee starts on an empty place by a corner.
    corners = ((x1, y1, x2, y2), (x2, y1, x1, y2), (x1, y2, x2, y1), (x2, y2, x1, y1))
    start = end = None
    for margin_px in (6, 12, 24):
        margin = margin_px / h.view.scale_factor
        for sx, sy, ex, ey in corners:
            dx = -margin if sx == x1 else margin
            dy = -margin if sy == y1 else margin
            if _empty(h, sx + dx, sy + dy) and _on_screen(h, ex - dx, ey - dy):
                start, end = (sx + dx, sy + dy), (ex - dx, ey - dy)
                break
        if start:
            break
    if start is None:
        raise ActionSkipped(f"У рамки {first.id} нет свободного угла для рамки выбора")
    _marquee(h, start, end, ALT)
    yield h.ex.settle(0.2)
    members = set(h.canvas.selection_set)
    require(first not in members, f"Alt+рамка не вычла охваченную рамку: {sorted(map(str, members))}")
    require(second in members, "Alt+рамка убрала из набора рамку вне её")


# --- moving and resizing -----------------------------------------------------------------------
@driver("gestures.drag_move")
def drag_move(h):
    subject = h.subject("element")
    h.scene.tool("select")
    x1, y1, _x2, _y2 = h.scene.bounds(subject)
    start = h.inside(subject, 0.5, 0.5)
    with h.scene.accept_geometry_change():
        _drag(h, start, (start[0] + 30, start[1] + 20))
        yield h.ex.settle(0.3)
    nx1, ny1, _nx2, _ny2 = h.scene.bounds(subject)
    require(abs(nx1 - x1 - 30) <= 2 and abs(ny1 - y1 - 20) <= 2,
            f"Рамка сдвинулась на {nx1 - x1:.1f}, {ny1 - y1:.1f} вместо 30, 20")


@driver("gestures.drag_axis_lock")
def drag_axis_lock(h):
    """A plain press, then Shift held while dragging: the frame moves along the dominant axis only."""
    subject = h.subject("element")
    h.scene.tool("select")
    x1, y1, _x2, _y2 = h.scene.bounds(subject)
    start = h.inside(subject, 0.5, 0.5)
    dx, dy = 50.0, 16.0
    with h.scene.accept_geometry_change():
        h.scene.press(*start)
        for index in range(1, 7):
            h.input.move(h.view, h.scene.point(start[0] + dx * index / 6, start[1] + dy * index / 6),
                         buttons=LEFT, modifiers=SHIFT)
        h.input.release(h.view, h.scene.point(start[0] + dx, start[1] + dy), LEFT, SHIFT)
        yield h.ex.settle(0.3)
    nx1, ny1, _nx2, _ny2 = h.scene.bounds(subject)
    tolerance = max(2.0, 7.0 / h.view.scale_factor)  # snapping to neighbours may shift the free axis
    require(ny1 == y1, f"Shift не удержал рамку на оси: сдвиг по вертикали {ny1 - y1:.1f}")
    require(abs(nx1 - x1 - dx) <= tolerance, f"Рамка сдвинулась по горизонтали на {nx1 - x1:.1f} вместо {dx:g}")


@driver("gestures.resize_handle")
def resize_handle(h):
    subject = h.subject("element")
    h.select(subject)
    x1, y1, x2, y2 = h.scene.bounds(subject)
    h.scene.tool("resize")
    with h.scene.accept_geometry_change():
        _drag(h, (x2, y2), (x2 + 24, y2 + 16))
        yield h.ex.settle(0.3)
    nx1, ny1, nx2, ny2 = h.scene.bounds(subject)
    require((nx1, ny1) == (x1, y1) and nx2 > x2 and ny2 > y2,
            f"Угол не растянул рамку: {(x1, y1, x2, y2)} → {(nx1, ny1, nx2, ny2)}")


@driver("gestures.resize_proportional")
def resize_proportional(h):
    """The corner handle dragged with Shift keeps the frame's proportions."""
    subject = h.subject("element")
    h.select(subject)
    x1, y1, x2, y2 = h.scene.bounds(subject)
    h.scene.tool("resize")
    # The press is plain (a modified press does not take a handle); Shift is held while dragging.
    end = (x2 + 30, y2 + 4)
    with h.scene.accept_geometry_change():
        h.scene.press(x2, y2)
        for index in range(1, 7):
            h.input.move(h.view, h.scene.point(x2 + (end[0] - x2) * index / 6, y2 + (end[1] - y2) * index / 6),
                         buttons=LEFT, modifiers=SHIFT)
        h.input.release(h.view, h.scene.point(*end), LEFT, SHIFT)
        yield h.ex.settle(0.3)
    nx1, ny1, nx2, ny2 = h.scene.bounds(subject)
    ratio, new_ratio = (x2 - x1) / (y2 - y1), (nx2 - nx1) / max(1e-6, ny2 - ny1)
    require((nx1, ny1) == (x1, y1) and nx2 > x2 and ny2 > y2,
            f"Угол с Shift не растянул рамку: {(x1, y1, x2, y2)} → {(nx1, ny1, nx2, ny2)}")
    require(abs(new_ratio / ratio - 1) <= 0.05,
            f"Shift не сохранил пропорции: {ratio:.3f} → {new_ratio:.3f} ({(nx1, ny1, nx2, ny2)})")


# --- creation ----------------------------------------------------------------------------------
def _create(h, intent_value, mode, gesture, *, kind="element", label=""):
    """Draw with ``intent_value`` and the tool of ``mode``; return the new object's id."""
    store = h.canvas.features_map if kind == "feature" else h.canvas.elements_map
    yield from _wait_map(h)
    before, index = set(store), h.stack_index()
    try:
        yield from _choose_tool(h, intent_value, mode)
        with h.answer_dialogs():
            yield from gesture()
            yield from _wait(h, lambda: _new(before, store), label or "Новый объект создан", 5)
    finally:
        _restore_tools(h)
    yield from _wait_map(h)
    created = _new(before, store)
    logger.info("Canvas gesture %s created %s; history: %s", mode, created, _history_since(h, index))
    require(len(created) == 1, f"Создано {len(created)} объектов вместо одного")
    return created[0]


def _require_kind(h, element_id, kinds, points=0):
    geometry = _geometry(h.canvas.elements_map[element_id])
    kind = getattr(getattr(geometry, "kind", None), "value", None)
    require(kind in kinds, f"Новая рамка имеет форму {kind}, ожидалась {'/'.join(kinds)}")
    if points:
        require(len(geometry.points) >= points, f"У новой рамки {len(geometry.points)} вершин")


@driver("gestures.create_rect")
def create_rect(h):
    x, y = _empty_point(h)

    def gesture():
        _drag(h, (x, y), (x + 40, y + 30))
        yield h.ex.settle(0.05)

    created = yield from _create(h, "element", "create", gesture, label="Новая рамка появилась")
    _require_kind(h, created, ("rect",))


@driver("gestures.create_ellipse")
def create_ellipse(h):
    x, y = _empty_point(h)

    def gesture():
        _drag(h, (x, y), (x + 46, y + 32))
        yield h.ex.settle(0.05)

    created = yield from _create(h, "element", "create_ellipse", gesture, label="Эллипс создан")
    _require_kind(h, created, ("ellipse",))


def _polygon_corners(h, size=1.0):
    x, y = _empty_point(h)
    image = h.canvas.image_source.image
    # Keep the contour inside the image.
    x, y = min(x, image.width() - 4 - 54 * size), min(y, image.height() - 4 - 40 * size)
    return [(x, y), (x + 48 * size, y + 2 * size), (x + 54 * size, y + 36 * size), (x + 4 * size, y + 40 * size)]


@driver("gestures.create_polygon")
def create_polygon(h):
    """Click the vertices, then the first one again: the contour closes."""
    corners = _polygon_corners(h)

    def gesture():
        for corner in corners + corners[:1]:
            h.scene.click(*corner)
            yield h.ex.settle(0.05)

    created = yield from _create(h, "element", "create_polygon", gesture, label="Многоугольник создан")
    _require_kind(h, created, ("polygon",), points=4)


@driver("gestures.create_lasso")
def create_lasso(h):
    """A drag around a loop back to its start: a closed free-form contour."""
    x, y = _empty_point(h)
    loop = [(x, y), (x + 25, y - 4), (x + 50, y + 4), (x + 54, y + 22), (x + 40, y + 38), (x + 14, y + 36),
            (x + 2, y + 18), (x + 1, y + 2)]

    def gesture():
        h.scene.press(*loop[0])
        for (ax, ay), (bx, by) in zip(loop, loop[1:]):
            for index in range(1, 4):
                h.scene.move(ax + (bx - ax) * index / 3, ay + (by - ay) * index / 3, held=True)
        h.scene.release(*loop[-1])
        yield h.ex.settle(0.05)

    if h.selector.tools_panel._last_lasso_shape != "path":
        _from_lasso_menu(h, "path")
        yield h.ex.settle(0.1)
    created = yield from _create(h, "element", "create_lasso", gesture, label="Контур лассо создан")
    _require_kind(h, created, ("polygon", "polyline"), points=3)


def _from_lasso_menu(h, shape):
    """Choose a lasso in the menu of the lasso button: ``path`` or ``magnetic_path``.

    The magnetic lasso has no button of its own, and the button repeats the lasso used last."""
    button = h.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_path")
    action = h.selector.tools_panel.shape_actions[shape]
    require(button is not None and button.isVisible(), "Кнопки лассо нет на панели")

    def choose(menu):
        if action not in menu.actions():
            return False
        h.input.click(menu, menu.actionGeometry(action).center())
        return True

    _poll_popup(h, choose)
    # The menu arrow is the strip along the bottom of the button; the menu runs its own loop.
    h.input.click(button, QPoint(button.width() // 2, button.height() - 4))


def _magnetic_candidates(h):
    """Corners of visible frames, smallest first: their borders usually lie on image edges the lasso snaps to."""
    scale = h.view.scale_factor
    rows = []
    for subject, _item_ in _frames(h):
        x1, y1, x2, y2 = h.scene.bounds(subject)
        corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        if (x2 - x1) * scale >= 24 and (y2 - y1) * scale >= 16 and all(
                _on_screen(h, x, y) and _in_image(h, x, y) for x, y in corners):
            rows.append(((x2 - x1) * (y2 - y1), subject, corners))
    rows.sort(key=lambda row: row[0])
    for _area, subject, corners in rows[:8]:
        yield subject, corners


def _perimeter(corners, spacing):
    """Points along the closed outline every ``spacing``, ending back at the first corner."""
    points = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1]):
        count = max(1, round(((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 / spacing))
        points.extend((ax + (bx - ax) * i / count, ay + (by - ay) * i / count) for i in range(1, count + 1))
    return points


@driver("gestures.create_magnetic")
def create_magnetic(h):
    """Clicks set anchors along image edges; a click on the start anchor closes the path and Enter applies it.

    The path goes around a visible frame whose whole border follows image
    edges (the lasso's own edge map tells, as the picture tells a person).
    Anchors are clicked close together on those edges and the pointer moves in
    short steps between them, as a person traces an outline: each path search
    runs from the last anchor within a time budget.

    The trace is one uninterrupted sequence. Offscreen, Qt activates the
    magnifier's tool window when the lasso shows it (Windows does not: it is
    shown without activation), and the Canvas focus loss resets the lasso.
    The other way to apply, a double click, is not used: with the draft's
    lease held the router raises "Canvas document gesture already has a
    recipient" (router.py:322), which ends the whole scenario.
    """
    from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
        MagneticLassoPathUnavailable, _snap_to_edge,
    )

    store = h.canvas.elements_map
    yield from _wait_map(h)
    before, index = set(store), h.stack_index()
    ec = h.canvas.element_controller
    scale = h.view.scale_factor
    tried, skipped = [], []

    def travel(start, end):
        steps = max(1, int(max(abs(end[0] - start[0]), abs(end[1] - start[1])) * scale / 6))
        for step in range(1, steps + 1):
            h.scene.move(start[0] + (end[0] - start[0]) * step / steps, start[1] + (end[1] - start[1]) * step / steps)

    def on_edge(session, point):
        try:
            snapped = _snap_to_edge(session.edge_strength, QPointF(*point), session.options)
        except MagneticLassoPathUnavailable:
            return None
        return snapped.x(), snapped.y()

    try:
        h.scene.tool("select")
        _set_intent(h, "element")
        yield h.ex.settle(0.05)
        h.scene.tool("create_lasso")
        _from_lasso_menu(h, "magnetic_path")
        yield h.ex.settle(0.1)
        require(h.canvas.mode.value == "create_magnetic_lasso",
                f"Меню лассо не включило магнитное лассо: {h.canvas.mode.value}")
        with h.answer_dialogs():
            corners = anchors = None
            for subject, candidate in _magnetic_candidates(h):
                h.scene.click(*candidate[0])
                session = getattr(ec, "magnetic_lasso_session", None)
                if session is None:
                    tried.append(f"{subject.id}: {h.selector.statusBar().currentMessage()}")
                    continue
                planned = [on_edge(session, point) for point in _perimeter(candidate, 16 / scale)[:-1]]
                if all(planned):
                    corners, anchors = candidate, planned
                    break
                tried.append(f"{subject.id}: край под {planned.count(None)} из {len(planned)} точек не найден")
                h.scene.key(Qt.Key.Key_Escape)
                require(ec.magnetic_lasso_session is None, "Esc не отменил магнитный контур")
            require(corners is not None, f"Нет рамки, вся граница которой лежит на краях изображения: {tried[:4]}")
            # Two clicks closer than the double-click distance become a double click, which
            # crashes on the draft's lease (router.py:322): a person does not click one spot twice.
            gap = (QGuiApplication.styleHints().mouseDoubleClickDistance() + 6) / scale
            start = (ec.magnetic_lasso_session.anchor_points[0].x(), ec.magnetic_lasso_session.anchor_points[0].y())
            kept = [corners[0]]
            for point in anchors:
                if max(abs(point[0] - kept[-1][0]), abs(point[1] - kept[-1][1])) > gap:
                    kept.append(point)
            while len(kept) > 1 and max(abs(kept[-1][0] - start[0]), abs(kept[-1][1] - start[1])) <= gap:
                kept.pop()
            anchors = kept[1:]
            previous = corners[0]
            for point in anchors:
                travel(previous, point)
                h.scene.click(*point)
                session = ec.magnetic_lasso_session
                require(session is not None, f"Магнитный контур отменился у {point}: "
                                             f"{h.selector.statusBar().currentMessage()!r}")
                if session.last_unavailable is not None:
                    # A path search over its budget: the next anchor continues from the last good one.
                    skipped.append(point)
                previous = point
            # The contour closes on the start anchor, where the lasso snapped the first click.
            travel(previous, start)
            h.scene.click(*start)
            session = ec.magnetic_lasso_session
            require(not _new(before, store), "Щелчок по началу применил магнитный контур без подтверждения")
            require(session is not None and session.close_requested and session.last_unavailable is None,
                    f"Щелчок по начальной опоре не замкнул контур (пропущено опор {len(skipped)}): "
                    f"{h.selector.statusBar().currentMessage()!r}")
            # What Enter will validate: a closed contour must not repeat a point
            # (RegionDraftIssueCode.DUPLICATE_POINT); the rejection is silent in the UI.
            path = [(round(q.x(), 3), round(q.y(), 3)) for q in session.points()]
            path = path[:-1] if len(path) > 1 and path[-1] == path[0] else path
            repeated = len(path) - len(set(path))
            h.scene.key(Qt.Key.Key_Return)
            yield from _wait(h, lambda: _new(before, store),
                             f"Магнитный контур применён по Enter (точек пути {len(path)}, повторов {repeated}; "
                             f"строка состояния: {h.selector.statusBar().currentMessage()!r})", 8)
    finally:
        _restore_tools(h)
    yield from _wait_map(h)
    created = _new(before, store)
    logger.info("Canvas gesture create_magnetic_lasso created %s (anchors %s, skipped %s); history: %s", created,
                len(anchors or ()), len(skipped), _history_since(h, index))
    require(len(created) == 1, f"Создано {len(created)} объектов вместо одного")
    _require_kind(h, created[0], ("polygon",), points=3)


@driver("gestures.create_feature_pixel")
def create_feature_pixel(h):
    x, y = _empty_point(h)

    def gesture():
        h.scene.click(x, y)
        yield h.ex.settle(0.05)

    created = yield from _create(h, "feature_pixel", "pick_pixel", gesture, kind="feature",
                                 label="Признак-пиксель создан")
    kind = str(getattr(getattr(h.canvas.features_map[created], "kind", None), "value", ""))
    require(kind == "pixel", f"Создан признак вида {kind}")


@driver("gestures.create_feature_region")
def create_feature_region(h):
    x, y = _empty_point(h)

    def gesture():
        _drag(h, (x, y), (x + 40, y + 30))
        yield h.ex.settle(0.05)

    created = yield from _create(h, "feature_region", "create_feature_region", gesture, kind="feature",
                                 label="Признак-область создан")
    kind = str(getattr(getattr(h.canvas.features_map[created], "kind", None), "value", ""))
    require(kind == "region", f"Создан признак вида {kind}")


@driver("gestures.create_selection_area")
def create_selection_area(h):
    x, y = _empty_point(h)

    def gesture():
        _drag(h, (x, y), (x + 44, y + 34))
        yield h.ex.settle(0.05)

    created = yield from _create(h, "selection_area", "create_selection_area", gesture,
                                 label="Область выбора создана")
    element_type = str(getattr(getattr(h.canvas.elements_map[created], "element_type", None), "value", ""))
    require(element_type == "selection_area", f"Создана рамка типа {element_type}")


@driver("gestures.click_create")
def click_create(h):
    """With "Создание кликом" on, the universal tool draws: click, move, click."""
    x, y = _empty_point(h)
    store = h.canvas.elements_map
    yield from _wait_map(h)
    before = set(store)
    try:
        yield from _choose_tool(h, "element", "create")
        h.scene.tool("universal")
        yield h.ex.settle(0.05)
        spec = getattr(h.canvas, "_universal_creation_spec", None)
        require(getattr(spec, "shape", "") == "rect", f"Универсальный инструмент рисует {spec}")
        _set_click_create(h, True)
        yield from _wait(h, lambda: h.selector.tools_panel.click_create, "Создание кликом включено", 3)
        h.view.setFocus(Qt.FocusReason.OtherFocusReason)
        with h.answer_dialogs():
            h.scene.click(x, y)
            yield h.ex.settle(0.1)
            require(h.canvas.element_controller.region_draft is not None, "Щелчок не начал рамку")
            for index in range(1, 5):
                h.scene.move(x + 44 * index / 4, y + 32 * index / 4)
            yield h.ex.settle(0.05)
            h.scene.click(x + 44, y + 32)
            yield from _wait(h, lambda: _new(before, store), "Рамка создана вторым щелчком", 5)
        _set_click_create(h, False)
        yield from _wait(h, lambda: not h.selector.tools_panel.click_create, "Создание кликом выключено", 3)
    finally:
        if h.selector.tools_panel.click_create:
            h.scene.reset_transient_interaction()
            h.selector.tools_panel.set_click_create(False)
        _restore_tools(h)
    yield from _wait_map(h)
    created = _new(before, store)
    require(len(created) == 1, f"Создано {len(created)} объектов вместо одного")
    x1, y1, x2, y2 = h.scene.bounds(SelectionSubject.element(created[0]))
    require(abs((x2 - x1) - 44) <= 3 and abs((y2 - y1) - 32) <= 3,
            f"Рамка создана размером {x2 - x1:.0f}×{y2 - y1:.0f} вместо 44×32")


# --- contour -----------------------------------------------------------------------------------
def _polygon_target(h, only=None):
    """A closed contour and the middle of a long side with no other frame under it.

    A double click is two presses: where frames overlap, the second press at
    the same point picks the next frame under the pointer. A point exactly on
    a polygon side may test as outside it (``GeometryV1.contains_point`` has no
    stroke tolerance for polygons): then the presses keep the selection.
    """
    for subject, item in _frames(h):
        if only is not None and subject.id != only:
            continue
        geometry = _geometry(item)
        points = list(getattr(geometry, "points", None) or ())
        if len(points) < 3 or not getattr(geometry, "closed", False):
            continue
        sides = sorted(zip(points, points[1:] + points[:1]),
                       key=lambda side: -((side[1][0] - side[0][0]) ** 2 + (side[1][1] - side[0][1]) ** 2))
        for (ax, ay), (bx, by) in sides[:3]:
            mx, my = (ax + bx) / 2, (ay + by) / 2
            if ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 * h.view.scale_factor < 24:
                continue  # the middle must be clear of the vertex handles
            if _on_screen(h, mx, my) and set(_hits(h, mx, my)) <= {subject}:
                return subject, (mx, my), len(points)
    return None


@driver("gestures.double_click_vertex")
def double_click_vertex(h):
    """A double click on a side of the selected contour adds a vertex there (resize tool)."""
    target = _polygon_target(h)
    if target is None:
        # A precondition drawn through the UI and undone with the action. It is a
        # selection-area polygon: a new ordinary element cannot be undone
        # (gestures.create_polygon reports that bug), a selection area can.
        corners = _polygon_corners(h, size=1.8)
        yield from _wait_map(h)
        before = set(h.canvas.elements_map)
        try:
            yield from _choose_tool(h, "selection_area", "create_selection_area_polygon")
            with h.answer_dialogs():
                for corner in corners + corners[:1]:
                    h.scene.click(*corner)
                    yield h.ex.settle(0.05)
                yield from _wait(h, lambda: _new(before, h.canvas.elements_map), "Многоугольник создан", 5)
        finally:
            _restore_tools(h)
        yield from _wait_map(h)
        h.rebase()
        drawn = _new(before, h.canvas.elements_map)[0]
        target = _polygon_target(h, only=drawn)
        require(target is not None, "У нарисованного многоугольника нет стороны, доступной двойному щелчку")
    subject, point, count = target
    candidates = _hits(h, *point)
    h.select(subject)
    h.scene.tool("resize")
    yield h.ex.settle(0.05)
    h.scene.double_click(*point)
    yield h.ex.settle(0.3)
    points = list(_geometry(_item(h, subject)).points)
    require(len(points) == count + 1,
            f"Двойной щелчок по стороне: вершин {count} → {len(points)}; выбран {h.canvas.selection_subject.id}, "
            f"под указателем {[c.id for c in candidates]}")
    tolerance = max(2.0, 7.0 / h.view.scale_factor)  # a vertex may snap to a neighbour's edge
    require(any(abs(px - point[0]) <= tolerance and abs(py - point[1]) <= tolerance for px, py in points),
            "Новая вершина не там, где был двойной щелчок")


# --- relations ---------------------------------------------------------------------------------
def _relation_ends(h, *, exclude=()):
    (source, _p1), (target, p2) = _two_frames(h, exclude=exclude)
    return source, target, p2


def _log_relation(h, name, source, target, parent, index):
    """Evidence in the log: a hierarchy relation also reparents its target."""
    logger.info("Canvas gesture %s: %s -> %s type=%s, target parent %s -> %s; history: %s", name, source.id, target.id,
                getattr(h.canvas.edge_controller.relation_type, "value", ""), parent,
                getattr(_item(h, target), "parent_id", None), _history_since(h, index))


def _new_edge(h, before, source, target):
    for key in _new(before, h.canvas.edges_map):
        edge = h.canvas.edges_map[key]
        ends = {str(getattr(getattr(edge, end, None), "id", "") or "") for end in ("source", "target")}
        if ends == {source.id, target.id}:
            return key
    return None


@driver("gestures.relation_handle")
def relation_handle(h):
    """Drag the ↗ handle of the selected frame (universal tool) onto another frame."""
    source, target, point = _relation_ends(h)
    before, index = set(h.canvas.edges_map), h.stack_index()
    parent = getattr(_item(h, target), "parent_id", None)
    h.select(source)
    h.scene.tool("universal")
    handle = h.view.frame_relation_handle
    handle.refresh(h.canvas)
    yield from _wait(h, handle.isVisible, "Ручка связи ↗ показана у выбранной рамки", 3)
    start = handle.rect().center()
    origin, goal = handle.mapTo(h.view, start), h.scene.point(*point)
    with h.answer_dialogs():
        # The handle keeps the pointer while the button is held: moves and the release go to it.
        h.input.press(handle, start)
        for step_no in range(1, 7):
            step = QPoint(round(origin.x() + (goal.x() - origin.x()) * step_no / 6),
                          round(origin.y() + (goal.y() - origin.y()) * step_no / 6))
            h.input.move(handle, handle.mapFrom(h.view, step), buttons=LEFT)
        h.input.release(handle, handle.mapFrom(h.view, goal))
        yield from _wait(h, lambda: _new_edge(h, before, source, target), "Связь создана ручкой", 5)
    _log_relation(h, "relation_handle", source, target, parent, index)


@driver("gestures.relation_mode_drag")
def relation_mode_drag(h):
    """The relation tool: drag from one frame onto another.

    Other frames than the handle driver's: a failed Undo there must not leave
    this pair already related.
    """
    source, target, point = _relation_ends(h, exclude=[s for s, _p in _two_frames(h)])
    start = _aim(h, source)
    before, index = set(h.canvas.edges_map), h.stack_index()
    parent = getattr(_item(h, target), "parent_id", None)
    h.scene.tool("relation")
    with h.answer_dialogs():
        _drag(h, start, point)
        yield from _wait(h, lambda: _new_edge(h, before, source, target), "Связь создана перетаскиванием", 5)
    _log_relation(h, "relation_mode_drag", source, target, parent, index)


# --- cancelling and the quick palette ------------------------------------------------------------
def _free_point(h, reach=(40, 30)):
    """An image point under no frame and no frame handle, with the drag ``reach`` on screen.

    The universal tool draws only there: a press by another frame's handle
    resizes (and selects) that frame instead.
    """
    from screen_selector.selector.ui.canvas.interaction.frames.resizing import target_at_point

    image = h.canvas.image_source.image
    step = 24 / h.view.scale_factor
    rows = int(image.height() / step)
    cols = int(image.width() / step)
    for row in range(1, rows):
        for col in range(1, cols):
            x, y = col * step, row * step
            if (_empty(h, x, y) and _on_screen(h, x + reach[0], y + reach[1])
                    and _in_image(h, x + reach[0], y + reach[1])
                    and target_at_point(h.canvas, QPointF(x, y)) is None):
                return x, y
    return None


def _right_click_during(h, point):
    """Right press and release while the left button is still held, then close what the release may open."""
    widget_point = h.scene.point(*point)
    h.input.press(h.view, widget_point, RIGHT)
    h.input.release(h.view, widget_point, RIGHT)


@driver("gestures.right_click_cancel_draw")
def right_click_cancel_draw(h):
    """The right button during a drawing drag of the universal tool cancels it: nothing is created."""
    found = _free_point(h)
    if found is None:
        raise ActionSkipped("На кадре нет места вне рамок, где универсальный инструмент начинает рисовать")
    x, y = found
    count = len(h.canvas.elements_map)
    h.scene.tool("universal")
    yield h.ex.settle(0.05)
    h.scene.press(x, y)
    for index in range(1, 5):
        h.scene.move(x + 40 * index / 4, y + 30 * index / 4, held=True)
    yield h.ex.settle(0.05)
    require(h.canvas.element_controller.region_draft is not None, "Перетаскивание по пустому месту не начало рамку")
    _right_click_during(h, (x + 40, y + 30))
    yield h.ex.settle(0.1)
    _close_popups(h)
    h.scene.release(x + 40, y + 30)
    yield h.ex.settle(0.2)
    require(h.canvas.element_controller.region_draft is None, "Правый щелчок не отменил черновик рамки")
    require(len(h.canvas.elements_map) == count, "После отмены правым щелчком рамка всё же создана")
    require(_palette() is None, "Правый щелчок во время жеста открыл палитру")


@driver("gestures.right_click_cancel_resize")
def right_click_cancel_resize(h):
    """The right button while a corner is dragged (universal tool) puts the frame back.

    The drag is one uninterrupted sequence, as a hand makes it: offscreen, Qt
    activates the magnifier's tool window when the drag shows it (Windows does
    not: it is shown without activation), and the Canvas focus loss that
    follows would end the drag before the right press.
    """
    subject = h.subject("element")
    h.select(subject)
    before, index = h.scene.bounds(subject), h.stack_index()
    x2, y2 = before[2], before[3]
    h.scene.tool("universal")
    yield h.ex.settle(0.05)
    h.scene.press(x2, y2)
    for step in range(1, 5):
        h.scene.move(x2 + 30 * step / 4, y2 + 20 * step / 4, held=True)
    resizing = h.canvas._universal_resize_target
    dragged = h.scene.bounds(subject)
    _right_click_during(h, (x2 + 30, y2 + 20))
    cancelled = h.canvas._universal_resize_target is None and h.scene.bounds(subject) == before
    h.scene.release(x2 + 30, y2 + 20)
    yield h.ex.settle(0.2)
    _close_popups(h)
    require(resizing is not None and resizing.subject == subject,
            f"Перетаскивание угла не начало изменение размера рамки: {resizing}")
    require(dragged != before, "Перетаскивание угла не меняло рамку")
    require(cancelled, f"Правый щелчок не прервал изменение размера: {before} → {h.scene.bounds(subject)}")
    require(h.scene.bounds(subject) == before, f"После отпускания рамка изменилась: {before} → {h.scene.bounds(subject)}")
    require(h.stack_index() == index, f"Отменённое изменение размера записано в историю: {_history_since(h, index)}")
    require(_palette() is None, "Правый щелчок во время жеста открыл палитру")


@driver("gestures.shift_right_click_palette")
def shift_right_click_palette(h):
    subject = h.subject("element")
    h.scene.tool("select")
    selected = h.canvas.selection_subject
    point = h.scene.point(*h.inside(subject, 0.5, 0.5))
    h.input.press(h.view, point, RIGHT, SHIFT)
    h.input.release(h.view, point, RIGHT, SHIFT)
    status = h.selector.statusBar().currentMessage()
    end = monotonic() + 3
    yield h.ex.wait(lambda: _palette() is not None or monotonic() >= end, "Shift+правый щелчок открыл палитру", 13)
    if _palette() is None and h.canvas.interaction_session.gesture_lease is not None:
        # A right release never ends the pointer gesture its press began (router.py:281); without
        # a popup taking the focus that gesture stays and blocks tool switching. A left click ends it.
        h.scene.click(*h.inside(subject, 0.5, 0.5))
        yield h.ex.settle(0.1)
    require(_palette() is not None, f"Shift+правый щелчок не открыл палитру; строка состояния: {status!r}")
    # Over a frame too: the palette opens instead of the frame's menu, and nothing is selected.
    require(h.canvas.selection_subject == selected, f"Shift+правый щелчок выбрал {h.canvas.selection_subject}")
    palette = _palette()
    h.input.key(palette, Qt.Key.Key_Escape)
    yield from _wait(h, lambda: _palette() is None, "Палитра закрылась по Esc", 3)


# --- view --------------------------------------------------------------------------------------
@driver("gestures.wheel_zoom")
def wheel_zoom(h):
    before = h.view.scale_factor
    h.input.wheel(h.view, QPoint(h.view.width() // 2, h.view.height() // 2), 120)
    yield h.ex.settle(0.4)
    require(h.view.scale_factor != before, "Колесо не изменило масштаб")


@driver("gestures.ctrl_wheel_scroll")
def ctrl_wheel_scroll(h):
    """Ctrl+wheel over the image scrolls instead of zooming.

    The Canvas ignores it and Qt passes the wheel on to the scroll area's
    viewport. Qt test events (offscreen) are not passed on, so they are sent to
    the viewport, where the platform delivers them after the Canvas.
    """
    area = h.scroll_area()
    viewport = area.viewport()
    bar = area.verticalScrollBar()
    if bar.maximum() == bar.minimum():
        raise ActionSkipped("Вертикальной прокрутки нет")
    delta = -120 if bar.value() < bar.maximum() else 120
    point = h.view.mapTo(viewport, h.scene.point(*h.center(h.subject("element"))))
    scale, before = h.view.scale_factor, bar.value()
    if h.input.name == "window-messages":
        h.input.wheel(h.view, h.view.mapFrom(viewport, point), delta, CTRL)
    else:
        h.input.wheel(viewport, point, delta, CTRL)
    yield h.ex.settle(0.3)
    require(h.view.scale_factor == scale, f"Ctrl+колесо изменило масштаб: {scale} → {h.view.scale_factor}")
    require(bar.value() != before and (bar.value() > before) == (delta < 0),
            f"Ctrl+колесо не прокрутило вид: {before} → {bar.value()}")


@driver("gestures.middle_pan")
def middle_pan(h):
    viewport = h.scroll_area().viewport()
    offsets = _pan_offsets(h)
    start = h.view.mapTo(viewport, h.scene.point(*h.center(h.subject("element"))))
    before = _scroll(h)
    _view_drag(h, start, offsets, MIDDLE)
    yield h.ex.settle(0.15)
    _require_pan(h, before, offsets, "Средняя кнопка")
    require(not h.view.input_state().is_panning, "Сдвиг средней кнопкой не завершился")


@driver("gestures.navigate_pan")
def navigate_pan(h):
    viewport = h.scroll_area().viewport()
    offsets = _pan_offsets(h)
    h.scene.tool("navigate")
    yield h.ex.settle(0.05)
    start = h.view.mapTo(viewport, h.scene.point(*h.center(h.subject("element"))))
    before = _scroll(h)
    count = len(h.canvas.elements_map)
    _view_drag(h, start, offsets, LEFT)
    yield h.ex.settle(0.15)
    _require_pan(h, before, offsets, "Рука")
    require(len(h.canvas.elements_map) == count and h.canvas.mode.value == "navigate",
            "Рука не только сдвинула вид")


def _margin_point(h):
    viewport = h.scroll_area().viewport()
    covered = h.view.geometry()
    rect = viewport.rect()
    for point in (QPoint(rect.center().x(), 6), QPoint(rect.center().x(), rect.bottom() - 6),
                  QPoint(6, rect.center().y()), QPoint(rect.right() - 6, rect.center().y()),
                  QPoint(6, 6), QPoint(rect.right() - 6, rect.bottom() - 6)):
        if not covered.contains(point) and viewport.childAt(point) is None:
            return point
    return None


@driver("gestures.margin_pan")
def margin_pan(h):
    """A left drag on the empty field around the image moves the view."""
    point = _margin_point(h)
    if point is None:
        # The fitted image fills the viewport: one wheel notch out shows the margin.
        h.input.wheel(h.view, QPoint(h.view.width() // 2, h.view.height() // 2), -120)
        yield h.ex.settle(0.5)
        point = _margin_point(h)
    if point is None:
        raise ActionSkipped("Вокруг изображения нет свободного поля")
    offsets = _pan_offsets(h)
    viewport = h.scroll_area().viewport()
    end = QPoint(point.x() + offsets[0], point.y() + offsets[1])
    require(viewport.rect().contains(end), "Перетаскивание поля вышло бы за панель")
    before = _scroll(h)
    count = len(h.canvas.elements_map)
    _view_drag(h, point, offsets, LEFT, to_viewport=True)
    yield h.ex.settle(0.15)
    _require_pan(h, before, offsets, "Поле вокруг изображения")
    require(len(h.canvas.elements_map) == count and not h.canvas.object_marquee_active,
            "Перетаскивание поля начало инструмент")
