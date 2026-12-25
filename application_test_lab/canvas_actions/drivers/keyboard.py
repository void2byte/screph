"""Drivers of Canvas keyboard commands."""

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QSpinBox

from screen_selector.selector.domain.selection_subject import SelectionSubject

from ...window_input import activate_inside_qt, keyboard_layout
from ..harness import ActionSkipped, require
from ._menu_support import (
    aim, answering, drag, is_current, item_of, logged_product_error, on_screen, set_intent, then,
)
from .menus import CV_SYNC_ERROR, MAP_RACE, _map_idle
from .registry import driver
from .tools import keep_creation_spec, rect_element_spec, region_draft

CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
ALT = Qt.KeyboardModifier.AltModifier


def _left(h, subject):
    return h.scene.bounds(subject)[0]


@driver("keyboard.nudge")
def nudge(h):
    subject = h.subject("element")
    h.select(subject)
    before = _left(h, subject)
    h.scene.key(Qt.Key.Key_Right)
    yield h.ex.settle(0.15)
    require(abs(_left(h, subject) - (before + 1)) < 1e-6, f"Стрелка: {before} → {_left(h, subject)}")
    # Every nudge is its own history entry: the plain arrow is a precondition, Shift+arrow the checked entry.
    h.rebase()
    h.scene.key(Qt.Key.Key_Right, SHIFT)
    yield h.ex.settle(0.15)
    require(abs(_left(h, subject) - (before + 11)) < 1e-6, f"Shift+стрелка: → {_left(h, subject)}")


@driver("keyboard.undo")
def undo(h):
    subject = h.subject("element")
    h.select(subject)
    before = _left(h, subject)
    h.scene.key(Qt.Key.Key_Right)
    yield h.ex.settle(0.15)
    h.scene.key(Qt.Key.Key_Z, CTRL)
    yield h.ex.settle(0.15)
    require(_left(h, subject) == before, "Ctrl+Z не отменил сдвиг")
    h.scene.key(Qt.Key.Key_Y, CTRL)
    yield h.ex.settle(0.15)
    require(_left(h, subject) == before + 1, "Ctrl+Y не повторил сдвиг")


@driver("keyboard.redo")
def redo(h):
    subject = h.subject("element")
    h.select(subject)
    before = _left(h, subject)
    h.scene.key(Qt.Key.Key_Right)
    yield h.ex.settle(0.15)
    h.scene.key(Qt.Key.Key_Z, CTRL)
    yield h.ex.settle(0.15)
    h.scene.key(Qt.Key.Key_Z, CTRL | SHIFT)
    yield h.ex.settle(0.15)
    require(_left(h, subject) == before + 1, "Ctrl+Shift+Z не повторил сдвиг")


@driver("keyboard.delete")
def delete(h):
    # element3 (2615 on the reference frame) is bound to CV: selecting it hits CV_SYNC_ERROR.
    subject = h.subjects.get("element2") or h.subject("element")
    with logged_product_error(h, MAP_RACE), logged_product_error(h, CV_SYNC_ERROR):
        yield _map_settled(h)
        h.select(subject)
        with h.answer_dialogs():
            h.scene.key(Qt.Key.Key_Delete)
            yield h.ex.wait(lambda: subject.id not in h.canvas.elements_map, "Delete удалил рамку", 5)
        yield _map_settled(h)


@driver("keyboard.copy_paste")
def copy_paste(h):
    subject = h.subject("element")
    h.select(subject)
    count = len(h.canvas.elements_map)
    h.scene.key(Qt.Key.Key_C, CTRL)
    yield h.ex.settle(0.1)
    with h.answer_dialogs():
        h.scene.key(Qt.Key.Key_V, CTRL)
        yield h.ex.wait(lambda: len(h.canvas.elements_map) > count, "Ctrl+V вставил рамку", 8)


@driver("keyboard.duplicate")
def duplicate(h):
    subject = h.subject("element")
    h.select(subject)
    count = len(h.canvas.elements_map)
    with h.answer_dialogs():
        h.scene.key(Qt.Key.Key_D, CTRL)
        yield h.ex.wait(lambda: len(h.canvas.elements_map) > count, "Ctrl+D дублировал рамку", 8)


@driver("keyboard.zoom")
def zoom(h):
    start = h.view.scale_factor
    h.scene.key(Qt.Key.Key_Equal, CTRL)
    yield h.ex.settle(0.15)
    require(h.view.scale_factor > start, "Ctrl+= не увеличил масштаб")
    larger = h.view.scale_factor
    h.scene.key(Qt.Key.Key_Minus, CTRL)
    yield h.ex.settle(0.15)
    require(h.view.scale_factor < larger, "Ctrl+- не уменьшил масштаб")
    h.scene.key(Qt.Key.Key_0, CTRL)
    yield h.ex.settle(0.15)
    require(abs(h.view.scale_factor - 1.0) < 1e-6, f"Ctrl+0 дал масштаб {h.view.scale_factor}")


@driver("keyboard.object_scope")
def object_scope(h):
    before = str(h.canvas.object_display_mode)
    h.scene.key(Qt.Key.Key_F6)
    yield h.ex.settle(0.15)
    after = str(h.canvas.object_display_mode)
    require(after != before, f"F6 не сменил показ объектов ({before})")
    h.scene.key(Qt.Key.Key_F6)
    yield h.ex.settle(0.15)
    h.scene.key(Qt.Key.Key_F6)
    yield h.ex.settle(0.15)
    require(str(h.canvas.object_display_mode) == before,
            f"Три нажатия F6 не вернули показ {before}: {h.canvas.object_display_mode}")
    before_dataset = str(h.canvas.dataset_object_display_mode)
    h.scene.key(Qt.Key.Key_F6, SHIFT)
    yield h.ex.settle(0.15)
    require(str(h.canvas.dataset_object_display_mode) != before_dataset, "Shift+F6 не сменил показ датасета")
    h.scene.key(Qt.Key.Key_F6, SHIFT)
    yield h.ex.settle(0.1)


@driver("keyboard.escape")
def escape(h):
    subject = h.subject("element")
    h.select(subject)
    before = h.scene.bounds(subject)
    x, y = h.inside(subject, 0.5, 0.5)
    h.scene.press(x, y)
    h.scene.move(x + 25, y + 15, held=True)
    yield h.ex.settle(0.1)
    h.scene.key(Qt.Key.Key_Escape)
    yield h.ex.settle(0.1)
    h.scene.release(x + 25, y + 15)
    yield h.ex.settle(0.15)
    require(h.scene.bounds(subject) == before, "Esc не прервал перетаскивание")


@driver("keyboard.magnifier")
def magnifier(h):
    manager = h.selector.ui_manager
    before = manager.is_magnifier_visible()
    h.ex.defer(manager.toggle_magnifier, before, persist=False)
    h.scene.key(Qt.Key.Key_M, CTRL)
    yield h.ex.settle(0.2)
    require(manager.is_magnifier_visible() != before, "Ctrl+M не переключил лупу")
    h.scene.key(Qt.Key.Key_M, CTRL)
    yield h.ex.settle(0.2)
    require(manager.is_magnifier_visible() == before, "Повторное Ctrl+M не вернуло лупу")


@driver("keyboard.fullscreen")
def fullscreen(h):
    before = h.selector.isFullScreen()

    def body():
        h.scene.key(Qt.Key.Key_F11)
        yield h.ex.wait(lambda: h.selector.isFullScreen() != before, "F11 переключил полный экран", 5)
        h.scene.key(Qt.Key.Key_F11)
        yield h.ex.wait(lambda: h.selector.isFullScreen() == before, "Повторное F11 вернуло окно", 5)

    def cleanup():
        # In full screen the tools are hidden and the harness cannot restore the view: leave it with Esc.
        if h.selector.isFullScreen() != before and getattr(h.selector, "is_true_fullscreen", False):
            h.scene.key(Qt.Key.Key_Escape)
            yield h.ex.wait(lambda: h.selector.isFullScreen() == before, "Esc вышел из полного экрана", 5)
        yield h.ex.settle(0.2)

    yield from then(body(), cleanup)


@driver("keyboard.next_attention")
def next_attention(h):
    from screen_selector.selector.ui.authoring.frames.attention import subjects_needing_attention

    targets = tuple(subjects_needing_attention(h.canvas))
    if not targets:
        raise ActionSkipped("На кадре нет областей, требующих внимания")
    asked = []

    def cancel_source_request(dialog):
        # A target on another image whose source file the project copy lacks: F7 asks
        # the user to locate that image (source_navigation.open_object_source); the user cancels.
        if not isinstance(dialog, QFileDialog):
            return False
        asked.append(dialog.windowTitle())
        _lease(h, dialog)
        box = dialog.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel) if box is not None else None
        if cancel is not None:
            h.input.click(cancel, cancel.rect().center())
        else:
            dialog.reject()
        return True

    with answering(h, cancel_source_request), logged_product_error(h, CV_SYNC_ERROR):
        h.scene.key(Qt.Key.Key_F7)
        yield h.ex.settle(0.3)
    if asked:
        h.note(asked_source=asked)
    require(h.canvas.selection_subject in targets or asked,
            "F7 не выбрал область, требующую внимания, и не спросил её исходное изображение")


def _lease(h, dialog, seconds=10):
    """The live session rejects a dialog left open over 400 ms; this one is being operated."""
    guard = getattr(h.ex.context, "dialog_guard", None)
    if guard is not None:
        guard.defer_dialog(dialog, seconds)


def _map_settled(h):
    """Frames are created or removed only after the Canvas map has indexed the project (MAP_RACE)."""
    return h.ex.wait(lambda: _map_idle(h), "Карта проекта закончила индексацию", 30)


def _focus_canvas(h):
    activate_inside_qt(h.selector)
    h.view.setFocus(Qt.FocusReason.OtherFocusReason)


@driver("keyboard.geometry_dialog")
def geometry_dialog(h):
    subject = h.subject("element")
    h.select(subject)
    before = h.scene.bounds(subject)
    values = []

    def fill(dialog):
        if dialog.objectName() != "frameGeometryDialog":
            return False
        _lease(h, dialog)  # five previews through window messages outlast the guard's 400 ms
        field = dialog.findChild(QSpinBox, "frameGeometry_x")
        box = dialog.findChild(QDialogButtonBox)
        ok = box.button(QDialogButtonBox.StandardButton.Ok) if box is not None else None
        if field is None or ok is None:  # reported after the dialog has closed
            values.append(None)
            dialog.reject()
            return True
        values.append(field.value())
        for _ in range(5):
            h.input.key(field, Qt.Key.Key_Up)
        values.append(field.value())
        h.input.click(ok, ok.rect().center())
        return True

    with answering(h, fill):
        h.scene.key(Qt.Key.Key_Return, ALT)
        yield h.ex.wait(lambda: values and QApplication.activeModalWidget() is None,
                        "Alt+Enter открыл окно «Геометрия областей», и оно закрылось", 5)
    require(None not in values, "В окне «Геометрия областей» нет поля X или кнопки OK")
    require(values[1] == values[0] + 5, f"Стрелка вверх в поле X: {values[0]} → {values[1]}")
    after = h.scene.bounds(subject)
    require(after[0] == values[1] and after[1] == before[1]
            and abs((after[2] - after[0]) - (before[2] - before[0])) <= 1,
            f"OK дал рамку {after} вместо {before}, сдвинутой к X={values[1]}")


def _hovered(h):
    if h.canvas.hover_element_id:
        return SelectionSubject.element(h.canvas.hover_element_id)
    if h.canvas.hover_feature_id:
        return SelectionSubject.feature(h.canvas.hover_feature_id)
    return None


def _overlap_point(h):
    """A visible point covered by two or more objects: nested frames first lie inside larger ones."""
    from screen_selector.selector.ui.canvas.interaction.frames.picking import subjects_at_point

    canvas, scale = h.canvas, h.view.scale_factor
    rows = []
    for key, item in list(canvas.elements_cache.items()):
        if key in canvas.hidden_element_ids or not is_current(h, item):
            continue
        subject = SelectionSubject.element(key)
        x1, y1, x2, y2 = h.scene.bounds(subject)
        if (x2 - x1) * scale >= 10 and (y2 - y1) * scale >= 10:
            rows.append(((x2 - x1) * (y2 - y1), subject))
    rows.sort(key=lambda row: row[0])
    for _area, subject in rows[:80]:
        for fx, fy in ((0.5, 0.5), (0.3, 0.3), (0.7, 0.7)):
            x, y = h.inside(subject, fx, fy)
            if not on_screen(h, x, y):
                continue
            found = tuple(subjects_at_point(canvas, QPointF(x, y), objects_only=True))
            if len(found) >= 2:
                return (x, y), found
    raise ActionSkipped("На кадре нет видимого места, где перекрываются объекты")


@driver("keyboard.cycle_overlapping")
def cycle_overlapping(h):
    point, found = _overlap_point(h)
    h.scene.tool("select")
    h.scene.move(*point)
    yield h.ex.settle(0.15)
    first = _hovered(h)
    h.scene.key(Qt.Key.Key_BracketRight)
    yield h.ex.settle(0.15)
    forward = _hovered(h)
    # Window messages are translated with the user's layout: under Russian the bracket keys type Х and Ъ.
    layout = keyboard_layout()
    require(forward in found and forward != first,
            f"] не перешёл к другому перекрытому объекту: {first} → {forward} среди {found}"
            + (f"; раскладка {layout}" if layout else ""))
    h.scene.key(Qt.Key.Key_BracketLeft)
    yield h.ex.settle(0.15)
    back = _hovered(h)
    require(back in found and back != forward, f"[ не вернулся к предыдущему объекту: {forward} → {back}")
    if first in found:
        require(back == first, f"[ после ] вернул {back}, а не {first}")
    # Leave the point: the chosen object stays pinned only while the pointer is near it.
    empty = h.subjects.get("empty_point")
    if empty is not None and on_screen(h, *empty):
        h.scene.move(*empty)
        yield h.ex.settle(0.05)


@driver("keyboard.space_pan")
def space_pan(h):
    h.scene.tool("select")
    for _ in range(2):
        h.scene.key(Qt.Key.Key_Equal, CTRL)
        yield h.ex.settle(0.15)
    area = h.scroll_area()
    require(area is not None, "Canvas не лежит в области прокрутки")
    viewport, hbar, vbar = area.viewport(), area.horizontalScrollBar(), area.verticalScrollBar()
    step = 60

    def room(bar):
        return step if bar.value() >= step else (-step if bar.maximum() - bar.value() >= step else 0)

    dx, dy = room(hbar), room(vbar)
    require(dx or dy, f"Увеличенный вид некуда сдвигать: {hbar.value()}/{hbar.maximum()}, {vbar.value()}/{vbar.maximum()}")
    start = (hbar.value(), vbar.value())
    centre = viewport.rect().center()

    def at(fraction):
        # The viewport stays put while the Canvas moves inside it: aim through the viewport.
        return h.view.mapFrom(viewport, centre + QPoint(round(dx * fraction), round(dy * fraction)))

    def hand():
        return getattr(h.view, "_input_cursor_override", None) == Qt.CursorShape.OpenHandCursor

    _focus_canvas(h)
    h.input.key_press(h.view, Qt.Key.Key_Space)
    try:
        yield h.ex.settle(0.05)
        # Without the armed hand the press below would select or move a frame.
        require(hand(), "Пробел не включил сдвиг вида: нет курсора-руки")
        h.input.press(h.view, at(0))
        for index in range(1, 7):
            h.input.move(h.view, at(index / 6), buttons=Qt.MouseButton.LeftButton)
        h.input.release(h.view, at(1))
    finally:
        h.input.key_release(h.view, Qt.Key.Key_Space)
    yield h.ex.settle(0.15)
    moved = (start[0] - hbar.value(), start[1] - vbar.value())
    require(abs(moved[0] - dx) <= 3 and abs(moved[1] - dy) <= 3, f"Вид сдвинулся на {moved} вместо {(dx, dy)}")
    require(not hand(), "Курсор-рука остался после отпускания пробела")


@driver("keyboard.hold_c_create_over")
def hold_c_create_over(h):
    subject = h.subject("element")
    with logged_product_error(h, MAP_RACE):
        yield _map_settled(h)
        restore = rect_element_spec(h)

        def body():
            h.scene.tool("select")
            yield h.ex.settle(0.05)
            bounds = h.scene.bounds(subject)
            start = aim(h, subject)
            end = (start[0] + 40, start[1] + 30)
            if not on_screen(h, *end):
                end = (start[0] - 40, start[1] - 30)
            before, index = set(h.canvas.elements_map), h.stack_index()
            _focus_canvas(h)
            h.input.key_press(h.view, Qt.Key.Key_C)
            try:
                with answering(h) as seen:
                    drag(h, start, end)
                    yield h.ex.wait(lambda: set(h.canvas.elements_map) - before,
                                    "Жест с удержанной C создал рамку поверх существующей", 5)
            finally:
                h.input.key_release(h.view, Qt.Key.Key_C)
            require(h.scene.bounds(subject) == bounds, f"Жест изменил существующую рамку: {bounds} → {h.scene.bounds(subject)}")
            (created,) = set(h.canvas.elements_map) - before
            x1, y1, x2, y2 = h.scene.bounds(SelectionSubject.element(created))
            require(x2 - x1 >= 20 and y2 - y1 >= 15, f"Новая рамка {created} мала: {(x1, y1, x2, y2)}; диалоги {seen}")
            h.scene.tool("select")
            yield _map_settled(h)
            # Evidence for the Undo invariant: the entries this creation added, oldest first.
            h.note(history=h.history_labels(index))

        def cleanup():
            restore()
            yield h.ex.settle(0.01)

        yield from then(body(), cleanup)


def _draw_polygon(h, intent="feature_region"):
    """Precondition: a four-vertex polygon drawn with the polygon tool on the empty place.

    The reference project has no polygons, so vertex editing needs a drawn one.
    A polygon feature region is drawn: an element would bring the history-order
    bug of element creation (see ``draft_finish``) into the Undo of this
    precondition. Returns the subject and its corners; the drawing is undone
    after the action.
    """
    from screen_selector.selector.application.authoring.availability import frame_geometry

    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для многоугольника")
    x, y = point
    corners = [(x, y), (x + 60, y), (x + 70, y + 40), (x, y + 45)]
    feature = intent.startswith("feature")
    store = h.canvas.features_map if feature else h.canvas.elements_map
    yield _map_settled(h)
    set_intent(h, intent)
    yield h.ex.settle(0.05)
    h.scene.tool("create_polygon")
    before = set(store)
    with answering(h) as seen:
        for corner in corners + corners[:1]:
            h.scene.click(*corner)
        yield h.ex.wait(lambda: set(store) - before, "Многоугольник нарисован", 5)
    h.scene.tool("select")
    (identity,) = set(store) - before
    subject = SelectionSubject.feature(identity) if feature else SelectionSubject.element(identity)
    points = frame_geometry(item_of(h, subject)).points
    require(len(points) == 4, f"У многоугольника {len(points)} вершин; диалоги {seen}")
    yield _map_settled(h)
    h.rebase()
    return subject, corners


def _polygon_points(h, subject):
    from screen_selector.selector.application.authoring.availability import frame_geometry

    return list(frame_geometry(item_of(h, subject)).points)


def _vertex_owner(h, subject):
    return h.canvas.feature_controller if subject.kind.value == "feature" else h.canvas.element_controller


def _contour_ready(h, subject):
    """Select the polygon, take the resize tool (R) and rest the pointer on the polygon."""
    point = h.center(subject)
    h.scene.tool("select")
    h.scene.click(*point)
    yield h.ex.settle(0.2)
    require(h.canvas.selection_subject == subject, f"Щелчок выбрал {h.canvas.selection_subject}, а не {subject}")
    h.scene.key(Qt.Key.Key_R)  # the resize tool edits the vertices of the selected polygon
    yield h.ex.settle(0.1)
    require(h.canvas.mode.value == "resize", f"R включил {h.canvas.mode.value}")
    h.scene.move(*point)
    yield h.ex.settle(0.15)


def _edge_point(points, inward=3.0):
    """A point just inside the polygon near the middle of its first edge."""
    (ax, ay), (bx, by) = points[0], points[1]
    mx, my = (ax + bx) / 2, (ay + by) / 2
    cx, cy = sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)
    length = max(1e-6, ((cx - mx) ** 2 + (cy - my) ** 2) ** 0.5)
    return mx + (cx - mx) * inward / length, my + (cy - my) * inward / length


def _vertex_driver(step):
    """A vertex key on a drawn polygon; ``step(h, subject, owner)`` presses it and checks the result.

    Each driver ends with one history entry, as the harness invariant expects;
    the drawing and any earlier keys are preconditions undone afterwards.
    """
    def drive(h):
        restore = keep_creation_spec(h)

        def body():
            subject, _corners = yield from _draw_polygon(h)
            h.note(polygon=f"{subject.kind.value} {subject.id}")
            yield from _contour_ready(h, subject)
            yield from step(h, subject, _vertex_owner(h, subject))
            h.scene.tool("select")

        def cleanup():
            restore()
            yield h.ex.settle(0.01)

        with logged_product_error(h, MAP_RACE):
            yield from then(body(), cleanup)
    return drive


def _vertex_insert(h, subject, owner):
    count = len(_polygon_points(h, subject))
    target = _edge_point(_polygon_points(h, subject))
    h.scene.move(*target)
    yield h.ex.settle(0.1)
    h.scene.key(Qt.Key.Key_Return)
    yield h.ex.settle(0.2)
    points = _polygon_points(h, subject)
    require(len(points) == count + 1, f"Enter: вершин {len(points)} вместо {count + 1}")
    px, py = points[owner.active_vertex_index]
    require(abs(px - target[0]) <= 4 and abs(py - target[1]) <= 4,
            f"Enter вставил вершину {(px, py)} не у указателя {target}")


def _vertex_delete(h, subject, owner):
    points = _polygon_points(h, subject)
    index = min(owner.active_vertex_index or 0, len(points) - 1)
    h.scene.key(Qt.Key.Key_Delete)
    yield h.ex.settle(0.2)
    store = h.canvas.features_map if subject.kind.value == "feature" else h.canvas.elements_map
    require(subject.id in store, "Delete удалил многоугольник, а не вершину")
    after = _polygon_points(h, subject)
    require(after == points[:index] + points[index + 1:], f"Delete: вершины {points} → {after}, удалялась {index}")


def _vertex_move(h, subject, owner):
    index = min(owner.active_vertex_index or 0, len(_polygon_points(h, subject)) - 1)
    x, y = _polygon_points(h, subject)[index]
    # Shift and Ctrl steps first, as preconditions; the plain arrow is the checked history entry.
    for modifiers, step in ((SHIFT, 5), (CTRL, 10), (Qt.KeyboardModifier.NoModifier, 1)):
        if step == 1:
            h.rebase()
        h.scene.key(Qt.Key.Key_Right, modifiers)
        yield h.ex.settle(0.15)
        nx, ny = _polygon_points(h, subject)[index]
        require(abs(nx - x - step) < 1e-6 and abs(ny - y) < 1e-6, f"Стрелка (шаг {step}): вершина {(x, y)} → {(nx, ny)}")
        x = nx


driver("keyboard.vertex_insert")(_vertex_driver(_vertex_insert))
driver("keyboard.vertex_delete")(_vertex_driver(_vertex_delete))
driver("keyboard.vertex_move")(_vertex_driver(_vertex_move))


@driver("keyboard.vertex_tab")
def vertex_tab(h):
    restore = keep_creation_spec(h)

    def body():
        subject, _corners = yield from _draw_polygon(h)
        yield from _contour_ready(h, subject)
        owner = _vertex_owner(h, subject)
        count = len(_polygon_points(h, subject))
        ready = h.view._input_adapter.contour_keyboard_enabled
        for key, step in ((Qt.Key.Key_Tab, 1), (Qt.Key.Key_Backtab, -1)):
            start = owner.active_vertex_index
            h.scene.key(key, SHIFT if key == Qt.Key.Key_Backtab else Qt.KeyboardModifier.NoModifier)
            yield h.ex.settle(0.1)
            focus = QApplication.focusWidget()
            require(focus is h.view,
                    f"{'Tab' if step > 0 else 'Shift+Tab'} увёл фокус из Canvas в {type(focus).__name__} "
                    f"«{getattr(focus, 'objectName', lambda: '')()}»; вершины с клавиатуры перед нажатием: {ready}")
            require(owner.active_vertex_index == ((start or 0) + step) % count,
                    f"Активная вершина {start} → {owner.active_vertex_index}")
        h.scene.tool("select")

    def cleanup():
        restore()
        yield h.ex.settle(0.01)

    with logged_product_error(h, MAP_RACE):
        yield from then(body(), cleanup)


def _polygon_draft(h):
    """Four clicks of the polygon tool on the empty place: a draft that is not closed yet."""
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для многоугольника")
    x, y = point
    corners = [(x, y), (x + 60, y), (x + 70, y + 40), (x, y + 45)]
    set_intent(h, "element")
    yield h.ex.settle(0.05)
    h.scene.tool("create_polygon")
    for corner in corners:
        h.scene.click(*corner)
    yield h.ex.settle(0.1)
    draft = region_draft(h)
    require(draft is not None and draft.shape == "polygon" and len(draft.points) >= 3,
            f"Щелчки не начали многоугольник: {draft}")
    return corners


@driver("keyboard.draft_finish")
def draft_finish(h):
    restore = keep_creation_spec(h)

    def body():
        yield _map_settled(h)
        before, index = set(h.canvas.elements_map), h.stack_index()
        with answering(h):
            yield from _polygon_draft(h)
            count = len(region_draft(h).points)
            h.scene.key(Qt.Key.Key_Return)
            yield h.ex.wait(lambda: set(h.canvas.elements_map) - before, "Enter завершил многоугольник", 5)
        require(region_draft(h) is None, "Черновик остался после Enter")
        (created,) = set(h.canvas.elements_map) - before
        points = item_of(h, SelectionSubject.element(created)).geometry_v1.points
        require(len(points) == count, f"У многоугольника {len(points)} вершин вместо {count}")
        h.scene.tool("select")
        yield _map_settled(h)
        h.note(history=h.history_labels(index))

    def cleanup():
        h.scene.reset_transient_interaction()
        restore()
        yield h.ex.settle(0.01)

    with logged_product_error(h, MAP_RACE):
        yield from then(body(), cleanup)


@driver("keyboard.draft_backspace")
def draft_backspace(h):
    restore = keep_creation_spec(h)
    signature = h.signature()

    def body():
        yield from _polygon_draft(h)
        count = len(region_draft(h).points)
        h.scene.key(Qt.Key.Key_Backspace)
        yield h.ex.settle(0.1)
        draft = region_draft(h)
        require(draft is not None and len(draft.points) == count - 1,
                f"Backspace: точек {count} → {len(draft.points) if draft is not None else 'черновик пропал'}")
        h.scene.key(Qt.Key.Key_Escape)
        yield h.ex.settle(0.1)
        require(region_draft(h) is None, "Esc не отменил черновик")
        require(h.signature() == signature, "Черновик многоугольника изменил проект")
        h.scene.tool("select")

    def cleanup():
        h.scene.reset_transient_interaction()
        restore()
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)
