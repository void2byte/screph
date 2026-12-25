"""Shared steps of the menu drivers: aiming, menus and submenus, dialogs, frames.

Everything the user does goes through real input: right clicks on the Canvas,
clicks on menu items (submenus are opened by clicking their item), Ctrl+clicks
for a selection set and the widgets of each dialog. Product queries are used
only to choose a subject and a point to aim at, never to perform the action.
"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QMessageBox, QSpinBox, QTextEdit

from screen_selector.selector.domain.selection_subject import SelectionSubject

from ..harness import ActionFailed, ActionSkipped, require

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
CTRL, ALT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier
FRACTIONS = (0.5, 0.3, 0.7, 0.12, 0.88)
# The centre first, then a coarse grid, then a finer one: most frames are reached at the centre.
POINTS = tuple(dict.fromkeys([(0.5, 0.5)] + [(fx, fy) for fy in (0.25, 0.5, 0.75) for fx in (0.25, 0.5, 0.75)]
                             + [(fx, fy) for fy in FRACTIONS for fx in FRACTIONS]))
SCAN_LIMIT = 40  # frames a search aims at before it gives up
MIN_PX = 14


# --- what lies where -------------------------------------------------------------------------
def hits(h, x, y):
    from screen_selector.selector.ui.canvas.interaction.frames.picking import subjects_at_point

    return tuple(subjects_at_point(h.canvas, QPointF(float(x), float(y))))


def item_of(h, subject):
    store = h.canvas.features_cache if subject.kind.value == "feature" else h.canvas.elements_cache
    return store.get(subject.id)


def is_current(h, item):
    from screen_selector.selector.application.authoring.availability import canvas_source_affinity

    return canvas_source_affinity(h.canvas, item) == "current"


def on_screen(h, x, y):
    point = h.view.map_canvas_to_widget(QPointF(x, y)).toPoint()
    if not h.view.rect().contains(point):
        return False
    area = h.scroll_area()
    if area is None:
        return True
    return area.viewport().rect().contains(h.view.mapTo(area.viewport(), point))


def aim(h, subject, *, first=True):
    """A point of ``subject`` where it is the first frame under the pointer.

    With ``first=False`` it is enough that the subject is under the pointer and
    no relation is on top: a right click then keeps an already selected subject.
    """
    x1, y1, x2, y2 = h.scene.bounds(subject)
    for fx, fy in POINTS:
        x, y = x1 + (x2 - x1) * fx, y1 + (y2 - y1) * fy
        if on_screen(h, x, y) and reaches(h, subject, x, y, first=first):
            return x, y
    raise ActionFailed(f"Нет точки, где щелчок попадает в {subject.kind.value} {subject.id}")


def reaches(h, subject, x, y, *, first=True):
    found = hits(h, x, y)
    return found[:1] == (subject,) or (not first and subject in found and found[0].kind.value != "edge")


def frames(h, kind="element", predicate=None, exclude=(), max_area=0.25):
    """Visible frames of the shown image a click reaches first, largest first: (subject, point)."""
    image = h.canvas.image_source.image
    limit = image.width() * image.height() * max_area
    scale = h.view.scale_factor
    store = h.canvas.features_cache if kind == "feature" else h.canvas.elements_cache
    hidden = h.canvas.hidden_feature_ids if kind == "feature" else h.canvas.hidden_element_ids
    rows = []
    for key, item in list(store.items()):
        subject = SelectionSubject.feature(key) if kind == "feature" else SelectionSubject.element(key)
        if key in hidden or subject in exclude or not is_current(h, item):
            continue
        if predicate is not None and not predicate(item):
            continue
        x1, y1, x2, y2 = h.scene.bounds(subject)
        area = (x2 - x1) * (y2 - y1)
        least = MIN_PX if kind == "element" else 8  # small templates: aimed at their centre
        if (x2 - x1) * scale < least or (y2 - y1) * scale < least or area > limit:
            continue
        rows.append((area, subject))
    rows.sort(key=lambda row: -row[0])
    for _area, subject in rows[:SCAN_LIMIT]:
        try:
            yield subject, aim(h, subject)
        except ActionFailed:
            continue


def find(h, predicate=None, *, kind="element", exclude=(), prefer=(), reason="подходящей рамки"):
    """The first preferred role that fits, else any visible frame that fits."""
    unreachable = []
    for role in prefer:
        subject = h.subjects.get(role)
        if subject is None or subject in exclude:
            continue
        item = item_of(h, subject)
        if item is not None and (predicate is None or predicate(item)):
            try:
                return subject, aim(h, subject)
            except ActionFailed as error:
                unreachable.append(str(error))
    for row in frames(h, kind, predicate, exclude):
        return row
    raise ActionSkipped(f"На кадре нет {reason}" + "".join(f"; {text}" for text in unreachable)
                        + _why_unfit(h, kind, predicate, exclude))


def _why_unfit(h, kind, predicate, exclude, limit=4):
    """Objects of the frame that satisfy the condition, with what kept a click from them."""
    store = h.canvas.features_cache if kind == "feature" else h.canvas.elements_cache
    scale, rows = h.view.scale_factor, []
    for key, item in list(store.items()):
        subject = SelectionSubject.feature(key) if kind == "feature" else SelectionSubject.element(key)
        if subject in exclude or not is_current(h, item) or (predicate is not None and not predicate(item)):
            continue
        x1, y1, x2, y2 = h.scene.bounds(subject)
        x, y = (x1 + x2) / 2, (y1 + y2) / 2
        rows.append(f"{key}: {(x2 - x1) * scale:.0f}×{(y2 - y1) * scale:.0f} px, центр виден: {on_screen(h, x, y)}, "
                    f"под щелчком {_names(hits(h, x, y))}")
    return f"; условию отвечают {len(rows)}: " + "; ".join(rows[:limit]) if rows else ""


# --- input -----------------------------------------------------------------------------------
def right_click(h, point):
    """A right click at an image point. The platform cursor is never moved: live runs
    must not take the user's pointer, so commands that read QCursor see it unchanged."""
    h.scene.tool("select")
    h.scene.move(*point)
    return h.open_menu(point=point)


def _names(subjects):
    return [f"{s.kind.value} {s.id[:8]}" for s in subjects][:6]


def open_menu_on(h, subject, point=None):
    """Right click a frame and check that the menu belongs to it.

    A selected frame shows its relations once the Canvas has painted, and one
    of them may then cover the point aimed at before: the point is checked
    again after the paint and the pointer move, and aimed anew if covered.
    """
    first = h.canvas.selection_subject != subject
    if point is None:
        point = aim(h, subject, first=first)
    h.scene.tool("select")
    h.scene.move(*point)
    h.view.repaint()
    QApplication.processEvents()
    if not reaches(h, subject, *point, first=first):
        point = aim(h, subject, first=first)
    under = _names(hits(h, *point))
    menu = right_click(h, point)
    require(h.canvas.selection_subject == subject,
            f"Правый щелчок в {tuple(round(v, 1) for v in point)} выбрал {_names([h.canvas.selection_subject])}, "
            f"а не {_names([subject])}; под точкой до щелчка {under}, после {_names(hits(h, *point))}")
    return menu


def click(h, subject, point=None, modifiers=Qt.KeyboardModifier.NoModifier):
    h.scene.tool("select")
    if point is None:
        point = aim(h, subject)
    QTest.mouseClick(h.view, LEFT, modifiers, h.scene.point(*point))


def build_set(h, subjects, *, active=None):
    """Ctrl+click every frame into an empty selection set; ``active`` is clicked last.

    A plain click only selects: the set holds what was Ctrl+clicked.
    """
    order = [s for s in subjects if s != active] + ([active] if active is not None else [])
    h.canvas.clear_selection_set(reason="test_lab_menu_set")
    h.canvas.set_selection_subject(SelectionSubject.none())
    for subject in order:
        click(h, subject, modifiers=CTRL)
    members = set(h.canvas.selection_set)
    require(set(subjects) <= members, f"Ctrl+щелчки собрали набор {sorted(map(str, members))}")


# --- menus -----------------------------------------------------------------------------------
def clean(text):
    return text.replace("&", "").split("\t", 1)[0].strip()


def items(menu):
    """Every (menu, action) pair, depth first; objects already deleted by their owner are skipped."""
    for action in menu.actions():
        try:
            child = action.menu()
            action.isSeparator()
        except RuntimeError:
            continue
        yield menu, action
        if child is not None:
            try:
                child.actions()
            except RuntimeError:
                continue
            yield from items(child)


def item(menu, title=None, *, name="", data=None, prefix=False, enabled=True, pairs=None):
    """The menu item with this exact title (or prefix), objectName or data, in any submenu.

    ``pairs`` (from ``items``) keeps the Python wrappers of the walked submenus alive:
    a submenu made with ``QMenu.addMenu(title)`` dies with the last wrapper the walk made.
    """
    for owner, action in (pairs if pairs is not None else items(menu)):
        if action.isSeparator():
            continue
        text = clean(action.text())
        if title is not None and not (text.startswith(title) if prefix else text == title):
            continue
        if name and action.objectName() != name:
            continue
        if data is not None and action.data() != data:
            continue
        if enabled and not action.isEnabled():
            raise ActionFailed(f"Пункт «{text}» недоступен: {action.toolTip()}")
        return action
    titles = [clean(a.text()) for _o, a in items(menu) if not a.isSeparator()]
    raise ActionFailed(f"В меню нет пункта title={title!r} name={name!r}; есть: {titles[:60]}")


def submenu(menu, title, *, prefix=True):
    return item(menu, title, prefix=prefix).menu()


def _chain(menu, action):
    if action in menu.actions():
        return [menu]
    for candidate in menu.actions():
        child = candidate.menu()
        if child is not None:
            found = _chain(child, action)
            if found:
                return [menu] + found
    return []


def _shown(menu, polls):
    for _ in range(polls):
        if menu.isVisible():
            return True
        QTest.qWait(25)
    return menu.isVisible()


def choose(h, menu, action):
    """Open the submenus on the way by clicking their items, then click the item."""
    chain = _chain(menu, action)
    require(chain, f"Пункт «{clean(action.text())}» не принадлежит меню")
    if len(chain) > 1 and menu.objectName() == "CanvasToolPalette":
        # The tool palette is deleted while a nested menu of it opens offscreen;
        # its nested items are triggered as h.trigger does for any nested item.
        h.trigger(menu, action)
        return
    for parent, child in zip(chain, chain[1:]):
        # The pointer rests on the item; the offscreen platform does not open a submenu on
        # hover, so the item is highlighted and opened with Right, as from the keyboard.
        rect = parent.actionGeometry(child.menuAction())
        QTest.mouseMove(parent, rect.center())
        if not _shown(child, 4):
            parent.setActiveAction(child.menuAction())
            if not _shown(child, 4):
                QTest.keyClick(parent, Qt.Key.Key_Right)
        require(_shown(child, 20), f"Подменю «{clean(child.title())}» не открылось")
    last = chain[-1]
    rect = last.actionGeometry(action)
    require(rect.isValid() and not rect.isEmpty(), f"Пункт «{clean(action.text())}» не виден")
    QTest.mouseMove(last, rect.center())
    QTest.mouseClick(last, LEFT, pos=rect.center())
    h.close_menus()


def pick(h, menu, title=None, **kwargs):
    pairs = list(items(menu))  # alive until the click is done
    choose(h, menu, item(menu, title, pairs=pairs, **kwargs))
    del pairs


# --- dialogs and notices -------------------------------------------------------------------------
def describe(dialog):
    text = dialog.text() if isinstance(dialog, QMessageBox) else ""
    return f"{type(dialog).__name__}[{dialog.objectName()}] «{dialog.windowTitle()}» {text}".strip()


@contextmanager
def answering(h, handler=None):
    """Answer the modal dialogs of an action; ``handler(dialog)`` returns True if it answered."""
    seen = []

    def handle(dialog):
        seen.append(describe(dialog))
        return bool(handler is not None and handler(dialog))

    with h.answer_dialogs(handle):
        yield seen


def press_ok(dialog):
    box = dialog.findChild(QDialogButtonBox)
    button = box.button(QDialogButtonBox.StandardButton.Ok) if box is not None else None
    if button is None:
        dialog.accept()
        return
    require(button.isEnabled(), f"OK недоступна в «{dialog.windowTitle()}»")
    QTest.mouseClick(button, LEFT)


def choose_combo(dialog, text=None, data=None):
    combo = dialog.findChild(QComboBox)
    require(combo is not None, f"В «{dialog.windowTitle()}» нет списка")
    index = combo.findData(data) if data is not None else combo.findText(text)
    require(index >= 0, f"В списке «{dialog.windowTitle()}» нет {text or data!r}")
    combo.setCurrentIndex(index)
    return combo


def set_spin(dialog, value, name=None):
    spin = dialog.findChild(QSpinBox, name) if name else dialog.findChild(QSpinBox)
    require(spin is not None, f"В «{dialog.windowTitle()}» нет поля {name or 'числа'}")
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, str(value))
    if spin.value() != value:
        spin.setValue(value)
    return spin


def set_text(dialog, text):
    edit = dialog.findChild(QTextEdit)
    require(edit is not None, f"В «{dialog.windowTitle()}» нет текстового поля")
    edit.setFocus()
    edit.selectAll()
    # QTest.keyClicks asserts on non-ASCII text (qasciikey.cpp): enter it as typed text instead.
    edit.insertPlainText(text)
    return edit


NOTICE_NAMES = ("screphCountedNotification", "screphNotification")


def notices():
    """Texts of the visible notifications (warnings report refusals)."""
    return [w.text() for w in QApplication.topLevelWidgets()
            if w.objectName() in NOTICE_NAMES and w.isVisible() and hasattr(w, "text")]


def close_notices():
    for widget in QApplication.topLevelWidgets():
        if widget.objectName() in NOTICE_NAMES and widget.isVisible():
            widget.close()


def why(h, seen=()):
    """What the user was told when nothing happened: notices, dialogs and the status line."""
    parts = notices() + list(seen)
    reason = str(getattr(h.canvas, "last_authoring_block_reason", "") or "")
    if reason:
        parts.append("статус: " + reason)
    return "; ".join(parts)[:500]


def then(body, cleanup):
    """Run the generator ``body``, then the generator ``cleanup`` also after a failure.

    Unlike ``finally``, nothing is yielded when the scenario closes the driver.
    """
    try:
        result = yield from body
    except GeneratorExit:
        raise
    except BaseException:
        yield from cleanup()
        raise
    yield from cleanup()
    return result


@contextmanager
def logged_product_error(h, message, limit=20, kind="logging.exception"):
    """Let a known logged product error not end the whole scenario; the action still fails on it.

    The Test Lab ends a scenario on any unexpected ``logging.exception``. A
    driver that must touch an object which triggers a known product error
    wraps that step: the error is counted and reported as this action's
    failure, and the remaining actions still run.
    """
    expectations = h.ex.context.diagnostics.expectations
    error = None
    with expectations.expect(kind, message, count=limit) as item:
        try:
            yield item
        except Exception as raised:  # the product error explains it better than the step that noticed it
            error = raised
        finally:
            observed = item["observed"]
            item["observed"] = limit
    if observed:
        raise ActionFailed(f"Ошибка продукта ({kind}, {observed}×): {message}") from error
    if error is not None:
        raise error


def press_key(h, key, modifiers=Qt.KeyboardModifier.NoModifier):
    h.scene.key(key, modifiers)


def set_intent(h, intent_value):
    """Alt+digit of the creation intent, as the tools drivers do."""
    from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG

    position = [entry.intent.value for entry in CREATION_INTENT_CATALOG].index(intent_value) + 1
    h.scene.key(getattr(Qt.Key, f"Key_{position}"), ALT)


# --- timeline frames -----------------------------------------------------------------------------
def capture(h):
    return h.selector.screen_capture_widget


def shown_ref(h):
    return str(getattr(h.canvas.image_source, "frame_ref", "") or "")


def main_frame(h):
    frame = h.ex.final_evidence.get("frame") or {}
    return frame.get("index"), frame.get("frame_ref")


def timeline_index(h, frame_ref):
    from ...journeys.canvas_project_actions import _frame_index

    manager = capture(h).controller.model.frame_manager
    return _frame_index(manager, frame_ref)


def show_frame(h, index, frame_ref):
    """Move Capture to a timeline frame and wait until Canvas shows it, fitted."""
    capture(h).go_to_frame(index)
    yield h.ex.wait(lambda: shown_ref(h) == frame_ref, f"Кадр {index} открыт на Canvas", 60)
    h.selector.fit_zoom()
    yield h.ex.settle(0.4)


def show_main_frame(h):
    index, frame_ref = main_frame(h)
    if shown_ref(h) == frame_ref:
        return
    manager = capture(h).controller.model.frame_manager
    if int(manager.get_current_frame_number()) == int(index):
        # Canvas shows another image of the same timeline frame: leave and come back.
        other = index + 1 if index + 1 < manager.get_frame_count() else index - 1
        capture(h).go_to_frame(other)
        yield h.ex.settle(0.5)
    yield from show_frame(h, index, frame_ref)


def edge_point(h, edge_id):
    """The middle marker of a drawn relation: where the user right clicks it."""
    renderer = h.view.edge_renderer
    for attempt in range(2):
        for marker in list(renderer._last_drawn_markers):
            if marker.get("type") == "mid" and marker.get("edge_id") == edge_id:
                position = marker["pos"]
                x, y = float(position.x()), float(position.y())
                if on_screen(h, x, y) and hits(h, x, y)[:1] == (SelectionSubject.edge(edge_id),):
                    return x, y
        h.view.repaint()
        QApplication.processEvents()
    return None


def drag(h, start, end, steps=6):
    h.scene.press(*start)
    for index in range(1, steps + 1):
        h.scene.move(start[0] + (end[0] - start[0]) * index / steps,
                     start[1] + (end[1] - start[1]) * index / steps, held=True)
    h.scene.release(*end)


