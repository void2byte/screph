"""Drivers of the Canvas header: workspace controls, pane headers, overlays and the status row.

Every step goes through what the user sees: the workspace buttons above the
Canvas (fit, layouts, reset, minimap, object display, markup crop, companion),
the image history arrows and list of a pane, the pane header buttons and the
pane settings window, the authoring status row. Menus run their own loop, so
a timer clicks their items with the same test input (window messages on the
Windows platform). Layouts, frames, switches and the view are returned to the
state the action found.
"""

from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QCoreApplication, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QContextMenuEvent
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QMenu, QScrollArea, QStyle, QStyleOptionButton, QStyleOptionToolButton,
    QToolButton,
)

from ..harness import ActionFailed, ActionSkipped, require
from ._menu_support import find, logged_product_error, then
from .registry import driver

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
# The Canvas map re-indexes elements in timer steps over the live dict
# (project_map/indexing.py:97): a frame added or removed meanwhile logs this product error.
MAP_RACE = "Canvas map snapshot failed"
CTRL = Qt.KeyboardModifier.ControlModifier
PRIMARY = "primary"
SOURCE = "source"


def product_text(context, text):
    return QCoreApplication.translate(context, text)


# --- widgets and input -----------------------------------------------------------------------

def _name(widget):
    return (widget.objectName() or type(widget).__name__) if widget is not None else "пустое место"


def reveal(widget):
    """Scroll the scroll areas around ``widget`` (the tools panel scrolls) so that it is on screen."""
    parent = widget.parentWidget()
    while parent is not None:
        inner = parent.widget() if isinstance(parent, QScrollArea) else None
        if inner is not None and inner.isAncestorOf(widget):
            parent.ensureWidgetVisible(widget, 4, 4)
        parent = parent.parentWidget()


def click(h, widget, point=None, button=LEFT):
    """The user's click on ``widget``; refuses a hidden, disabled or covered control."""
    reveal(widget)
    require(widget.isVisible(), f"{_name(widget)} не видна")
    require(widget.isEnabled(), f"{_name(widget)} недоступна")
    point = widget.rect().center() if point is None else QPoint(point)
    window = widget.window()
    if widget is not window:
        target = window.childAt(widget.mapTo(window, point))
        require(target is widget or (target is not None and widget.isAncestorOf(target)),
                f"Щелчок по {_name(widget)} попал бы в {_name(target)}")
    h.input.click(widget, point, button)


def right_click(h, widget, point=None):
    point = widget.rect().center() if point is None else QPoint(point)
    click(h, widget, point, RIGHT)
    if not h.input.synthesizes_context_menu:
        # Qt test events reach the widget directly; on a platform the context menu event follows the click.
        QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                                         widget.mapToGlobal(point)))


def menu_arrow(button):
    """The menu arrow of a split tool button (the rest of the button runs its default action)."""
    option = QStyleOptionToolButton()
    try:
        button.initStyleOption(option)
        rect = button.style().subControlRect(QStyle.ComplexControl.CC_ToolButton, option,
                                             QStyle.SubControl.SC_ToolButtonMenu, button)
        if rect.isValid() and not rect.isEmpty():
            return rect.center()
    except (AttributeError, TypeError, RuntimeError):
        pass
    return QPoint(button.width() - 5, button.height() // 2)


def check_point(box):
    """The indicator of a check box: a wide box toggles only on its indicator and text."""
    option = QStyleOptionButton()
    try:
        box.initStyleOption(option)
        rect = box.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, box)
        if rect.isValid() and not rect.isEmpty():
            return rect.center()
    except (AttributeError, TypeError, RuntimeError):
        pass
    return QPoint(8, box.height() // 2)


def close_popups():
    for _ in range(6):
        popup = QApplication.activePopupWidget()
        if popup is None:
            break
        popup.close()
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMenu) and widget.isVisible():
            widget.close()


def in_popup(h, opener, handle, seconds=8.0):
    """Run ``opener()``, an input that opens a popup with its own loop; ``handle(popup)`` acts in it.

    ``handle`` returns True once it acted on a popup; a submenu is a new popup.
    """
    errors, handled, shown, busy = [], [], {}, []
    started = monotonic()
    timer = QTimer(h.selector)
    timer.setInterval(25)

    def poll():
        if busy:  # an input of ``handle`` is still being delivered
            return
        if monotonic() - started > seconds:
            timer.stop()
            errors.append("всплывающее меню не закрылось вовремя")
            close_popups()
            return
        popup = QApplication.activePopupWidget()
        if popup is None or not popup.isVisible() or any(popup is seen for seen in handled):
            return
        # A submenu opened by a click acts after that click has been delivered and the menu has settled.
        if monotonic() - shown.setdefault(id(popup), monotonic()) < 0.08:
            return
        busy.append(True)
        try:
            if handle(popup):
                handled.append(popup)
        except Exception as error:  # reported after the menu loop has ended
            timer.stop()
            errors.append(str(error))
            close_popups()
        finally:
            busy.clear()

    timer.timeout.connect(poll)
    timer.start()
    try:
        opener()
    finally:
        timer.stop()
        timer.deleteLater()
    close_popups()
    require(not errors, "; ".join(errors))
    require(handled, "Меню не открылось")


def _text(action):
    return action.text().replace("&", "").split("\t")[0].strip()


def _matches(action, step):
    if isinstance(step, QAction):
        return action is step
    if callable(step):
        return bool(step(action))
    return action.objectName() == step or _text(action) == step


def highlight(h, popup, action, actions):
    """Make ``action`` the active item with the arrow keys, from the nearer end of the menu."""
    forward = actions.index(action) >= len(actions) // 2
    h.input.key(popup, Qt.Key.Key_End if forward else Qt.Key.Key_Home)
    for _ in range(len(actions) + 2):
        if popup.activeAction() is action:
            return
        h.input.key(popup, Qt.Key.Key_Up if forward else Qt.Key.Key_Down)
    active = popup.activeAction()
    raise ActionFailed(f"Клавиши не дошли до пункта «{_text(action)}»: выбран {_text(active) if active else None}")


def choose(h, opener, *steps, seconds=8.0):
    """Open a menu with ``opener`` and choose ``steps`` (item, submenu item, ...).

    An item of the opened menu is clicked. Submenus are opened, and their items
    chosen, from the keyboard (arrows, Right, Enter): a click inside a nested
    menu delivered as a window message does not trigger its item. A menu taller
    than the screen is also walked with the keys. A step is an action, its
    objectName, its text or a predicate; without steps the menu is only looked
    at. Returns ``{text: (enabled, checked)}`` per level.
    """
    pending, seen, fired, last = list(steps), [], [], []

    def handle(popup):
        require(isinstance(popup, QMenu), f"Открылось не меню: {type(popup).__name__}")
        actions = [a for a in popup.actions() if not a.isSeparator() and a.isVisible()]
        items = {_text(a): (a.isEnabled(), a.isChecked()) for a in actions}
        if not pending:  # only looked: the whole menu chain closes, as Esc would close it
            seen.append(items)
            close_popups()
            return True
        action = next((a for a in actions if _matches(a, pending[0])), None)
        require(action is not None, f"В меню нет пункта {pending[0]!r} среди {list(items)}")
        require(action.isEnabled(), f"Пункт «{_text(action)}» недоступен")
        geometry = popup.actionGeometry(action)
        if geometry.isEmpty():
            return False  # still being laid out: the next poll aims
        top = not seen
        seen.append(items)
        pending.pop(0)
        if action.menu() is None:
            last[:] = [action]
            action.triggered.connect(record)
            if top and popup.rect().contains(geometry.center()):
                h.input.click(popup, geometry.center())
                return True
        highlight(h, popup, action, actions)
        h.input.key(popup, Qt.Key.Key_Return if action.menu() is None else Qt.Key.Key_Right)
        return True

    def record(*_args):
        fired.append(True)

    try:
        in_popup(h, opener, handle, seconds)
    finally:
        for action in last:
            try:
                action.triggered.disconnect(record)
            except (RuntimeError, TypeError):  # a rebuilt submenu deleted its actions
                pass
    require(not pending, f"Меню не дошло до пунктов {pending}")
    require(not last or fired, f"Пункт «{_text(last[0]) if last else ''}» не сработал")
    return seen


# --- shared state ------------------------------------------------------------------------------

def workspace(h):
    return h.selector.canvas_workspace


def presentations(h):
    return h.selector.canvas_presentation_controller


def frame_ref(h):
    return str(getattr(h.canvas.image_source, "frame_ref", "") or "")


def frame_manager(h):
    return h.selector.screen_capture_widget.controller.model.frame_manager


def plain_subject(h, *roles):
    """A visible frame without a CV binding (selecting a bound one logs a product error)."""
    return find(h, lambda item: not (item.properties or {}).get("cv_compute_binding"),
                prefer=roles, reason="рамки без привязки CV")[0]


def zoom_in(h, times=2):
    panel = h.selector.tools_panel
    for _ in range(times):
        click(h, panel.zoom_plus_btn)


def layout_ready(h, mode, count):
    ws = workspace(h)
    return ws.layout_mode == mode and len(ws.panes()) == count


def choose_layout(h, mode):
    ws = workspace(h)
    return choose(h, lambda: click(h, ws.layout_button), f"canvasWorkspaceLayout_{mode}")


def show_layout(h, mode, count):
    choose_layout(h, mode)
    yield h.ex.wait(lambda: layout_ready(h, mode, count), f"Раскладка {mode}: областей {count}", 15)


def settings_dialog(h, pane_id):
    return h.selector.canvas_duplicate_settings_controller.dialog_for(pane_id)


def restore_workspace(h, created=()):
    """One source pane A, as «Сбросить виды» leaves it; pane settings closed."""
    close_popups()
    ws = workspace(h)
    for pane in ws.panes():
        dialog = settings_dialog(h, pane.pane_id)
        if dialog is not None and dialog.isVisible():
            dialog.close()
    if (ws.layout_mode != ws.SINGLE_LAYOUT or len(ws.panes()) != 1
            or ws.active_pane().pane_id != PRIMARY or presentations(h).assignment(PRIMARY) != SOURCE):
        presentations(h).reset_to_source()
    for presentation_id in created:
        if presentations(h).spec(presentation_id) is not None:
            presentations(h).remove(presentation_id)
    yield h.ex.wait(lambda: layout_ready(h, ws.SINGLE_LAYOUT, 1), "Одна исходная область изображения", 15)
    h.selector.fit_zoom()
    yield h.ex.settle(0.1)


def go_to_frame(h, index, ref, label):
    if frame_ref(h) != ref:
        h.selector.screen_capture_widget.go_to_frame(index)
        yield h.ex.wait(lambda: frame_ref(h) == ref, label, 60)
    h.selector.fit_zoom()
    yield h.ex.settle(0.1)


def home(h):
    """The frame of the scenario: its index and reference."""
    frame = h.ex.final_evidence.get("frame") or {}
    return frame.get("index"), frame.get("frame_ref") or frame_ref(h)


# --- workspace controls ------------------------------------------------------------------------

@driver("header.fit_all")
def fit_all(h):
    ws = workspace(h)
    scale = h.view.scale_factor

    def body():
        zoom_in(h, 2)
        yield h.ex.wait(lambda: h.view.scale_factor > scale * 1.2, "Масштаб увеличен перед «Вписать всё»", 5)
        click(h, ws.fit_all_button)
        yield h.ex.wait(lambda: not unfitted_panes(h), "«Вписать всё» вписало изображение", 5)
        # Two views: one press fits both.
        yield from show_layout(h, ws.SPLIT_VERTICAL_LAYOUT, 2)
        zoom_in(h, 2)
        yield h.ex.settle(0.2)
        click(h, ws.fit_all_button)
        yield h.ex.wait(lambda: not unfitted_panes(h), "«Вписать всё» вписало обе области", 5)

    yield from then(body(), lambda: restore_workspace(h))


def fit_scale(pane):
    from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM

    view, viewport = pane.canvas_view, pane.scroll_area.viewport()
    state, crop = view.raster_surface_state(), view.image_crop_rect()
    width, height = (crop.width(), crop.height()) if crop is not None else (state.width, state.height)
    return CANVAS_ZOOM.fit_scale(content_width=max(1, width), content_height=max(1, height),
                                 viewport_width=max(1, viewport.width()), viewport_height=max(1, viewport.height()))


def unfitted_panes(h):
    """Panes whose scale is not the fitted one: ``{pane: (scale, fitted)}``."""
    rows = {}
    for pane in workspace(h).panes():
        expected, actual = fit_scale(pane), pane.canvas_view.scale_factor
        if abs(actual / expected - 1.0) > 0.04:  # scroll bars come and go with the zoom
            rows[pane.pane_id] = (round(actual, 4), round(expected, 4))
    return rows


@driver("header.layout")
def layout(h):
    ws = workspace(h)

    def body():
        for mode, count in ((ws.SPLIT_VERTICAL_LAYOUT, 2), (ws.SPLIT_HORIZONTAL_LAYOUT, 2),
                            (ws.THREE_PANE_LAYOUT, 3), (ws.GRID_LAYOUT, 4), (ws.SINGLE_LAYOUT, 1)):
            yield from show_layout(h, mode, count)
            require(ws.layout_actions[mode].isChecked(), f"Пункт раскладки {mode} не отмечен")
            shown = [pane.pane_id for pane in ws.panes() if pane.isVisible()]
            require(len(shown) == count, f"Раскладка {mode}: видны области {shown}")
            splitters = ws.splitters()
            require((count > 1) == bool(splitters), f"Раскладка {mode}: разделителей {len(splitters)}")

    yield from then(body(), lambda: restore_workspace(h))


@driver("header.reset_views")
def reset_views(h):
    ws = workspace(h)

    def body():
        yield from show_layout(h, ws.GRID_LAYOUT, 4)
        other = ws.pane("view_c")
        click(h, other.activate_button)
        yield h.ex.wait(lambda: ws.active_pane().pane_id == "view_c", "Область C стала активной", 5)
        click(h, ws.reset_button)
        yield h.ex.wait(lambda: layout_ready(h, ws.SINGLE_LAYOUT, 1) and ws.active_pane().pane_id == PRIMARY
                        and presentations(h).assignment(PRIMARY) == SOURCE,
                        "«Сбросить виды»: одна исходная область A", 15)

    yield from then(body(), lambda: restore_workspace(h))


@driver("header.minimap")
def minimap(h):
    ws = workspace(h)
    navigator = h.selector.navigator_controller
    overlay = h.selector._navigator_overlay
    before = navigator.is_enabled()

    def body():
        if not navigator.is_enabled():
            click(h, ws.navigator_button)
            yield h.ex.wait(navigator.is_enabled, "Миникарта включена", 5)
        zoom_in(h, 3)
        yield h.ex.wait(overlay.isVisible, "Миникарта видна над увеличенным изображением", 5)
        click(h, ws.navigator_button)
        yield h.ex.wait(lambda: not navigator.is_enabled() and not overlay.isVisible(), "Кнопка скрыла миникарту", 5)
        require(not ws.navigator_button.isChecked(), "Кнопка миникарты осталась нажатой")
        click(h, ws.navigator_button)
        yield h.ex.wait(lambda: navigator.is_enabled() and overlay.isVisible(), "Кнопка вернула миникарту", 5)

    def cleanup():
        if navigator.is_enabled() != before:
            navigator.set_enabled(before)
        h.selector.fit_zoom()
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


# --- object display menu -----------------------------------------------------------------------

def display_button(h):
    button = h.selector.findChild(QToolButton, "canvasWorkspaceObjectDisplayToggle")
    require(button is not None, "Нет кнопки показа объектов")
    return button


def display_menu(h, *steps):
    button = display_button(h)
    return choose(h, lambda: click(h, button, menu_arrow(button)), *steps)


def visible_count(h):
    return len(h.canvas.visible_elements_map())


@driver("header.object_display")
def object_display(h):
    canvas = h.canvas
    button = display_button(h)
    dataset = str(canvas.dataset_object_display_mode)

    def mode():
        return str(canvas.object_display_mode)

    def body():
        require(mode() == "current_image", f"Показ объектов перед проверкой: {mode()}")
        current = visible_count(h)
        # The button itself steps to the next scope, like F6.
        click(h, button, QPoint(6, button.height() // 2))
        yield h.ex.wait(lambda: mode() == "selected_images", "Кнопка: элементы выбранных изображений", 10)
        for scope in ("all", "selected_images", "current_image"):
            display_menu(h, f"canvasObjectScope_{scope}")
            yield h.ex.wait(lambda s=scope: mode() == s, f"Меню показа: {scope}", 20)
            require(button.scope_actions[canvas.object_display_mode].isChecked(), f"Пункт {scope} не отмечен")
            if scope == "all":
                require(visible_count(h) >= current, f"Все изображения: видно {visible_count(h)} < {current}")
        require(visible_count(h) == current, f"Текущее изображение: видно {visible_count(h)}, было {current}")
        display_menu(h, "canvasDatasetObjectDisplayAction")
        yield h.ex.wait(lambda: str(canvas.dataset_object_display_mode) != dataset, "Датасеты: другие изображения", 10)
        display_menu(h, "canvasDatasetObjectDisplayAction")
        yield h.ex.wait(lambda: str(canvas.dataset_object_display_mode) == dataset, "Датасеты: показ вернулся", 10)

    def cleanup():
        canvas.set_object_display_mode("current_image")
        canvas.set_dataset_object_display_mode(dataset)
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


@driver("header.area_filters")
def area_filters(h):
    from screen_selector.selector.ui.canvas.interaction.visibility import ObjectFilter, set_filter

    canvas = h.canvas
    before = getattr(canvas, "object_filter", ObjectFilter())
    t = lambda text: product_text("CanvasAuthoring", text)  # noqa: E731
    filters = t("Фильтры областей")

    def policy():
        return getattr(canvas, "object_filter", ObjectFilter())

    def body():
        require(policy() == ObjectFilter(), f"Фильтры уже заданы: {policy()}")
        shown = visible_count(h)
        display_menu(h, filters, t("Назначение"), t("Элементы"))
        yield h.ex.wait(lambda: policy().role == "element", "Фильтр: назначение «Элементы»", 5)
        elements = visible_count(h)
        require(elements <= shown, f"Фильтр «Элементы» показал больше: {elements} > {shown}")
        display_menu(h, filters, t("Состояние CV"), t("Ошибка"))
        yield h.ex.wait(lambda: policy().cv_state == "error" and policy().role == "element",
                        "Фильтр: состояние CV «Ошибка»", 5)
        require(visible_count(h) < shown, f"Фильтры не скрыли ни одной области ({shown})")
        for field, title in (("dataset_id", t("Датасет")), ("class_id", t("Класс"))):
            levels = display_menu(h, filters, title)
            values = [text for text in levels[-1] if text != t("Все")]
            if values:  # the project's datasets and classes
                display_menu(h, filters, title, values[0])
                yield h.ex.wait(lambda f=field: bool(getattr(policy(), f)), f"Фильтр: {title} «{values[0]}»", 5)
        display_menu(h, filters, t("Сбросить фильтры"))
        yield h.ex.wait(lambda: policy() == ObjectFilter(), "Фильтры сброшены", 5)
        require(visible_count(h) == shown, f"После сброса видно {visible_count(h)}, было {shown}")

    def cleanup():
        if policy() != before:
            set_filter(canvas, role=before.role, dataset_id=before.dataset_id, class_id=before.class_id,
                       cv_state=before.cv_state)
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


@driver("header.area_options")
def area_options(h):
    canvas = h.canvas
    options = (("select_region_outlines", product_text("CanvasAuthoring", "Выбирать области по контуру")),
               ("move_selection_contents", product_text("CanvasAuthoring", "Перемещать содержимое и зависимые признаки")))
    before = {name: bool(getattr(canvas, name, False)) for name, _text in options}

    def body():
        for name, title in options:
            levels = display_menu(h, title)
            require(levels[0][title][1] == before[name], f"«{title}»: отметка {levels[0][title][1]}, а не {before[name]}")
            yield h.ex.wait(lambda n=name: bool(getattr(canvas, n)) != before[n], f"«{title}» переключено", 5)
            levels = display_menu(h, title)
            require(levels[0][title][1] != before[name], f"«{title}»: отметка не изменилась")
            yield h.ex.wait(lambda n=name: bool(getattr(canvas, n)) == before[n], f"«{title}» возвращено", 5)

    def cleanup():
        for name, value in before.items():
            setattr(canvas, name, value)
        yield h.ex.settle(0.05)

    yield from then(body(), cleanup)


# --- markup crop, image history, companion -----------------------------------------------------

@driver("header.markup_crop")
def markup_crop(h):
    crop = h.selector.markup_crop_view
    button = h.selector.canvas_markup_crop_button
    require(crop.current_image_key(), "У изображения Canvas нет ссылки на кадр")
    require(crop.current_image_has_markup(), "У кадра проверки нет разметки")
    choice, everything = crop.current_image_choice(), crop.all_images
    image = h.canvas.image_source.image

    def shown_rect():
        return h.view.image_crop_rect()

    def body():
        first = not crop.current_image_cropped()
        click(h, button)
        yield h.ex.wait(lambda: crop.current_image_choice() is first and button.isChecked() is first
                        and (shown_rect() is not None) is first, "Переключатель задал показ этого кадра", 10)
        if first:
            rect = shown_rect()
            require(rect.width() < image.width() or rect.height() < image.height(),
                    f"Обрезка не уменьшила изображение: {rect.width():.0f}×{rect.height():.0f}")
        yield h.ex.wait(lambda: not unfitted_panes(h), "Вид вписан по показанной части", 5)
        click(h, button)
        yield h.ex.wait(lambda: crop.current_image_choice() is (not first) and button.isChecked() is (not first)
                        and (shown_rect() is not None) is (not first), "Переключатель вернул показ", 10)
        yield h.ex.wait(lambda: not unfitted_panes(h), "Вид снова вписан", 5)
        choose(h, lambda: right_click(h, button), "canvasMarkupCropFollowAllImages")
        yield h.ex.wait(lambda: crop.current_image_choice() is None and button.isChecked() is everything,
                        "«Как у всех изображений» снял выбор кадра", 10)

    def cleanup():
        if crop.current_image_choice() != choice:
            crop.set_current_image(choice)
        if crop.all_images != everything:
            crop.set_all_images(everything)
        h.selector.fit_zoom()
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


def _history_entry(history, ref):
    for entry in reversed(history.entries):
        if entry.display.frame_ref == ref:
            return entry
    return None


def choose_history_entry(h, bar, entry_id):
    from screen_selector.selector.ui.canvas.workspace.image_history_bar import ENTRY_ID_ROLE

    def handle(popup):
        require(popup is bar.history_menu, f"Открылось не меню истории: {_name(popup)}")
        view = bar.history_list
        rows = [view.item(row) for row in range(view.count())]
        item = next((row for row in rows if row.data(ENTRY_ID_ROLE) == entry_id), None)
        require(item is not None, f"В списке истории нет записи {entry_id}: {[row.text() for row in rows]}")
        view.scrollToItem(item)
        h.input.click(view.viewport(), view.visualItemRect(item).center())
        return True

    in_popup(h, lambda: click(h, bar.history_button), handle)


@driver("header.image_history")
def image_history(h):
    owner = h.selector.canvas_image_history
    bar, history = owner.bar(PRIMARY), owner.history(PRIMARY)
    require(bar is not None and history is not None, "У области A нет истории изображений")
    manager = frame_manager(h)
    count = manager.get_frame_count()
    if count < 2:
        raise ActionSkipped("В таймлайне один кадр")
    home_index, home_ref = home(h)
    require(frame_ref(h) == home_ref, "Действие началось не на кадре проверки")
    other_index = home_index + 1 if home_index + 1 < count else home_index - 1
    subject = plain_subject(h, "element", "element2", "element3")

    def shows(ref):
        current = history.current
        return frame_ref(h) == ref and current is not None and current.display.frame_ref == ref

    def caption():
        return bar.history_button.text()

    def body():
        # Something done on an image makes it a target of the bold arrows: a nudge and its Undo.
        h.select(subject)
        h.scene.key(Qt.Key.Key_Right)
        yield h.ex.settle(0.15)
        h.undo()
        yield h.ex.settle(0.15)
        require(history.current.acted, "Изменение и отмена не отметили кадр как изменённый")
        # Precondition: the pane shows another frame of the timeline.
        h.selector.screen_capture_widget.go_to_frame(other_index)
        yield h.ex.wait(lambda: frame_ref(h) not in ("", home_ref), "Показан соседний кадр", 60)
        other_ref = frame_ref(h)
        yield h.ex.wait(lambda: shows(other_ref) and bar.step_back_button.isEnabled(), "История запомнила кадр", 10)
        h.redo()  # the redo and its Undo mark this image too
        yield h.ex.settle(0.15)
        h.undo()
        yield h.ex.settle(0.15)
        last = len(history.entries)
        require(caption() == f"{last}/{last}", f"История показывает {caption()!r}, ожидалось {last}/{last}")
        click(h, bar.step_back_button)
        yield h.ex.wait(lambda: shows(home_ref), "‹ вернула предыдущий кадр", 60)
        require(caption() == f"{last - 1}/{last}", f"После ‹ история показывает {caption()!r}")
        click(h, bar.step_forward_button)
        yield h.ex.wait(lambda: shows(other_ref), "› показала следующий кадр", 60)
        click(h, bar.jump_back_button)
        yield h.ex.wait(lambda: shows(home_ref), "« перешла к кадру с действиями", 60)
        click(h, bar.jump_forward_button)
        yield h.ex.wait(lambda: shows(other_ref), "» перешла к следующему кадру с действиями", 60)
        entry = _history_entry(history, home_ref)
        require(entry is not None, "В истории нет кадра проверки")
        choose_history_entry(h, bar, entry.entry_id)
        yield h.ex.wait(lambda: shows(home_ref), "Список истории вернул кадр проверки", 60)
        require(len(history.entries) == last, f"Переходы по истории добавили записи: {len(history.entries)}")

    def cleanup():
        yield from go_to_frame(h, home_index, home_ref, "Возврат к кадру проверки")

    yield from then(body(), cleanup)


@driver("header.companion")
def companion(h):
    owner = h.selector.canvas_companion
    before = owner.button.isChecked()

    def present():
        actor = owner.actor
        return actor is not None and actor.isVisible()

    def body():
        for expected in (not before, before):
            click(h, owner.button)
            yield h.ex.wait(lambda e=expected: owner.button.isChecked() is e and present() is e,
                            "Скреп появился у холста" if expected else "Скреп улетел", 10)

    def cleanup():
        if owner.button.isChecked() != before:
            owner.button.setChecked(before)
        yield h.ex.settle(0.05)

    yield from then(body(), cleanup)


# --- panes -------------------------------------------------------------------------------------

OUTSIDE_CLICK_BUG = (
    "Окно настроек области закрылось от щелчка внутри себя: ui_common/close_on_outside_click.py:31-32 "
    "ищет цель нажатия по QCursor.pos() (настоящий курсор пользователя), когда нажатие приходит окну "
    "Qt, а не по позиции события; ввод без курсора (оконные сообщения) закрывает окно")


def open_settings(h, pane):
    click(h, pane.settings_button)
    yield h.ex.wait(lambda: settings_dialog(h, pane.pane_id) is not None and settings_dialog(h, pane.pane_id).isVisible(),
                    f"Открылись настройки области {pane.pane_id}", 5)
    return settings_dialog(h, pane.pane_id)


def click_in_dialog(h, dialog, widget, point=None):
    """A click inside the pane settings window; the window must stay open."""
    from PySide6.QtGui import QCursor

    under = QApplication.widgetAt(QCursor.pos())  # read only: where the user's own pointer is
    inside = under is not None and (under is dialog or dialog.isAncestorOf(under))
    click(h, widget, point)
    yield h.ex.settle(0.15)
    require(dialog.isVisible(), f"{OUTSIDE_CLICK_BUG} (курсор пользователя над {_name(under)}, "
                                f"{'внутри' if inside else 'вне'} окна)")


@driver("header.pane_controls")
def pane_controls(h):
    ws = workspace(h)

    def body():
        yield from show_layout(h, ws.SPLIT_VERTICAL_LAYOUT, 2)
        pane, first = ws.pane("view_b"), ws.primary_pane()
        yield h.ex.wait(lambda: pane.header.isVisible(), "Заголовок области B виден", 5)
        require(not first.close_button.isEnabled(), "Основную область A можно закрыть")
        click(h, pane.activate_button)
        yield h.ex.wait(lambda: ws.active_pane() is pane, "Кнопка сделала B активной", 5)
        click(h, first.activate_button)
        yield h.ex.wait(lambda: ws.active_pane() is first, "Кнопка вернула активную A", 5)
        click(h, pane.close_button)
        yield h.ex.wait(lambda: ws.pane("view_b") is None and len(ws.panes()) == 1, "Кнопка закрыла область B", 10)
        # Settings of a new B: the link of its navigation, then «Закрыть».
        yield from show_layout(h, ws.SPLIT_VERTICAL_LAYOUT, 2)
        pane = ws.pane("view_b")
        dialog = yield from open_settings(h, pane)
        linked = pane.linked
        require(dialog.linked_check.isChecked() == linked, "Настройки показывают другую связь области")
        for expected in (not linked, linked):
            yield from click_in_dialog(h, dialog, dialog.linked_check, check_point(dialog.linked_check))
            yield h.ex.wait(lambda e=expected: pane.linked is e, "Область B связана" if expected else "Область B отвязана", 5)
        buttons = dialog.findChild(QDialogButtonBox)
        click(h, buttons.button(QDialogButtonBox.StandardButton.Close))
        yield h.ex.wait(lambda: not dialog.isVisible(), "«Закрыть» закрыла настройки", 5)

    yield from then(body(), lambda: restore_workspace(h))


@driver("header.pane_display_mode")
def pane_display_mode(h):
    from screen_selector.selector.domain.canvas_presentation import CanvasPresentationKind

    ws = workspace(h)
    created = []

    def processed():
        spec = presentations(h).spec(presentations(h).assignment("view_b"))
        return spec is not None and spec.kind is CanvasPresentationKind.PROCESSED_RASTER

    def body():
        yield from show_layout(h, ws.SPLIT_VERTICAL_LAYOUT, 2)
        pane = ws.pane("view_b")
        dialog = yield from open_settings(h, pane)
        # The window is driven from the keyboard: a mouse press inside it closes it (OUTSIDE_CLICK_BUG,
        # checked by header.pane_controls).
        tabs = dialog.tabs.tabBar()
        h.input.key(tabs, Qt.Key.Key_Right)
        yield h.ex.wait(lambda: dialog.tabs.currentIndex() == dialog.processing_tab_index, "Вкладка «Обработка»", 5)
        if not dialog.processing_create_button.isVisible():
            frame = presentations(h).frame(presentations(h).assignment("view_b"))
            raise ActionFailed(
                f"Обработка недоступна: «{dialog.processing_status_label.text()}»; кадр представления: "
                f"{getattr(getattr(frame, 'status', None), 'value', None)}, "
                f"{getattr(getattr(frame, 'sampleability', None), 'value', None)}")
        h.input.key(dialog.processing_create_button, Qt.Key.Key_Space)
        yield h.ex.wait(processed, "«Создать обработку»: область B показывает рабочую обработку", 20)
        created.append(presentations(h).assignment("view_b"))
        require(dialog.isVisible(), "Настройки закрылись после «Создать обработку»")
        h.input.key(tabs, Qt.Key.Key_Left)
        yield h.ex.wait(lambda: dialog.tabs.currentIndex() == 0 and dialog.display_combo.isEnabled(),
                        "Способ показа доступен", 20)
        surface = pane.canvas_view._presentation_surface
        steps = (("grayscale", Qt.Key.Key_Down), ("inverted", Qt.Key.Key_Down), ("false_color", Qt.Key.Key_Down),
                 ("inverted", Qt.Key.Key_Up), ("grayscale", Qt.Key.Key_Up), ("result", Qt.Key.Key_Up))
        for mode, key in steps:
            h.input.key(dialog.display_combo, key)
            yield h.ex.wait(lambda m=mode: pane.presentation_display_mode == m and str(surface.display_mode) == m,
                            f"Показ области B: {mode}", 5)

    yield from then(body(), lambda: restore_workspace(h, created))


# --- status row and CV callout -----------------------------------------------------------------

@driver("header.status_bar")
def status_bar(h):
    status = h.selector.canvas_authoring_status
    message = "Test Lab: замечание о команде Canvas"
    t = lambda text: product_text("CanvasAuthoring", text)  # noqa: E731

    def full_text():
        return str(getattr(status.label, "_full_text", "") or "")

    def body():
        # Precondition: a refused Canvas command left its note in the status row.
        status.show_command_issue(message)
        yield h.ex.wait(lambda: status.dismiss_issue_action.isVisible() and message in full_text(),
                        "Замечание показано в строке состояния", 5)
        click(h, status.dismiss_issue_button)
        yield h.ex.wait(lambda: not status.dismiss_issue_action.isVisible() and message not in full_text(),
                        "«×» скрыло замечание", 5)
        adapter = h.selector.deferred_cv_binding
        bound = sum(1 for key in list(h.canvas.elements_cache) if adapter.state_for(key) is not None)
        levels = choose(h, lambda: click(h, status.cv_button), t("Отменить очередь расчётов CV"))
        items = levels[0]
        run = t("Рассчитать отмеченные последовательно")
        require(run in items, f"В меню расчётов нет «{run}»: {list(items)}")
        require(items[run][0] == bool(bound), f"«{run}» доступен={items[run][0]} при {bound} областях с CV")
        require(len(items) - 2 == bound, f"Меню расчётов перечисляет {len(items) - 2} областей, с CV {bound}")

    def cleanup():
        if status.dismiss_issue_action.isVisible():
            status.clear_command_issue()
        yield h.ex.settle(0.05)

    yield from then(body(), cleanup)


CV_SYNC_ERROR = "SelectionCoordinator: failed to sync CV panel"
# No cost estimate exists for this operation, so an automatic run waits for the user's choice.
CALLOUT_METHOD = "Intensity-Statistics"


def cv_prompt(h):
    widget = h.selector.canvas_cv_compute_prompt.widget
    return widget if widget is not None and widget.isVisible() else None


def cv_settings(h):
    panel = h.selector.cv_panel_widget
    return (panel.auto_compute_cost_chk.isChecked(), panel.auto_recalculate_result_chk.isChecked(),
            panel.mode_box.currentIndex(), panel.single_method_box.currentIndex())


def cv_prepare(h):
    """Precondition: automatic CV for a new frame with an operation whose cost is not known."""
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD, get_current_algo_mode_key

    panel = h.selector.cv_panel_widget

    def row(box, key):
        index = next((i for i in range(box.count()) if box.itemData(i, MODE_KEY_ROLE) == key), -1)
        require(index >= 0, f"В списке CV нет {key}")
        return index

    panel.auto_compute_cost_chk.setChecked(True)
    panel.auto_recalculate_result_chk.setChecked(True)
    panel.mode_box.setCurrentIndex(row(panel.mode_box, UI_MODE_SINGLE_METHOD))
    panel.single_method_box.setCurrentIndex(row(panel.single_method_box, CALLOUT_METHOD))
    require(get_current_algo_mode_key(panel) == CALLOUT_METHOD,
            f"Операция CV панели: {get_current_algo_mode_key(panel)}, а не {CALLOUT_METHOD}")


def cv_restore(h, saved):
    panel = h.selector.cv_panel_widget
    cost, recalculate, mode, method = saved
    panel.single_method_box.setCurrentIndex(method)
    panel.mode_box.setCurrentIndex(mode)
    panel.auto_recalculate_result_chk.setChecked(recalculate)
    panel.auto_compute_cost_chk.setChecked(cost)
    panel.automatic_compute.invalidate()


def new_frame(h, shift):
    """A new frame dragged with the rectangle tool on a free place; its identifier."""
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для новой рамки")
    before = set(h.canvas.elements_map)
    start = (point[0] + shift, point[1] - 20)
    end = (start[0] + 60, start[1] + 40)
    h.scene.tool("create")
    with h.answer_dialogs():
        h.scene.press(*start)
        for step in range(1, 5):
            h.scene.move(start[0] + (end[0] - start[0]) * step / 4, start[1] + (end[1] - start[1]) * step / 4, held=True)
        h.scene.release(*end)
        yield h.ex.wait(lambda: set(h.canvas.elements_map) - before, "Новая рамка нарисована", 5)
    created = sorted(set(h.canvas.elements_map) - before)
    return created[0]


def callout_for_new_frame(h, shift):
    """Precondition: a new frame whose automatic CV run waits for the user; the callout beside it."""
    policy = h.selector.cv_panel_widget.automatic_compute
    frame = yield from new_frame(h, shift)
    yield h.ex.wait(lambda: cv_prompt(h) is not None, "Кнопка «Рассчитать сейчас» у новой рамки", 10)
    require(policy.pending is not None and policy.pending.element_id == frame,
            f"Отложен расчёт не новой рамки: {policy.pending}")
    unknown = product_text("CVComputeCallout", "Стоимость этого расчёта пока неизвестна.")
    require(cv_prompt(h).run_button.toolTip().startswith(unknown),
            f"Подсказка кнопки не называет причину: {cv_prompt(h).run_button.toolTip()!r}")
    return frame


def cv_driver(identity):
    """Automatic CV with a cost-unknown operation; the new frames are undone and the settings restored.

    The frames are undone inside the driver, where the known product errors of
    a new or removed frame (CV_SYNC_ERROR, MAP_RACE) fail this action instead
    of ending the scenario.
    """
    def register(function):
        @driver(identity)
        def drive(h):
            saved, origin = cv_settings(h), h.stack_index()

            def body():
                cv_prepare(h)
                yield from function(h, h.selector.cv_panel_widget.automatic_compute)

            def cleanup():
                cv_restore(h, saved)
                h.rewind(origin)
                yield h.ex.settle(0.3)

            with logged_product_error(h, CV_SYNC_ERROR), logged_product_error(h, MAP_RACE):
                yield from then(body(), cleanup)
        return function
    return register


@cv_driver("header.cv_callout.defer")
def cv_callout_defer(h, policy):
    started = []

    def submitted(request):
        started.append(request)

    policy.submitted.connect(submitted)
    try:
        yield from callout_for_new_frame(h, 0)
        click(h, cv_prompt(h).dismiss_button)
        yield h.ex.wait(lambda: cv_prompt(h) is None and policy.pending is None, "«Отложить расчёт» убрала кнопку", 5)
        yield h.ex.settle(0.5)
        require(not started, "«Отложить расчёт» запустила расчёт")
    finally:
        policy.submitted.disconnect(submitted)


@cv_driver("header.cv_callout.run")
def cv_callout_run(h, policy):
    finished = []

    def completed(_request, outcome, saved):
        finished.append((str(outcome), bool(saved)))

    policy.completed.connect(completed)
    try:
        yield from callout_for_new_frame(h, 90)
        click(h, cv_prompt(h).run_button)
        yield h.ex.wait(lambda: cv_prompt(h) is None and policy.pending is None, "«Рассчитать сейчас» убрала кнопку", 5)
        yield h.ex.wait(lambda: bool(finished), "Расчёт CV новой рамки завершился", 30)
        require(finished[-1][0] == "ready", f"Расчёт CV завершился так: {finished}")
    finally:
        policy.completed.disconnect(completed)
