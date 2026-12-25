"""Drivers of the element, feature, relation, background menus and frame commands.

Each driver right clicks the subject on the Canvas, clicks the menu item
(opening submenus by clicking their items), answers dialogs through their
widgets and checks what the user sees. Preconditions that are themselves
document changes are made through the same menus before ``h.rebase()``.
"""

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog

from screen_selector.selector.domain.selection_subject import SelectionSubject

from ..harness import ActionFailed, ActionSkipped, require
from ._menu_support import (
    aim, answering, build_set, choose, choose_combo, clean, click, close_notices, drag, edge_point,
    find as _find_any, frames as _frames_any, hits, is_current, item_of, logged_product_error, on_screen,
    notices, open_menu_on, pick, press_key, press_ok, then,
    right_click, set_intent, set_spin, set_text, show_frame, show_main_frame, submenu, timeline_index, why,
)
from .registry import driver as _register

# The Canvas map re-indexes the project in timer steps over the live elements dict
# (project_map/indexing.py capture_rows): a frame added or removed meanwhile raises
# "dictionary changed size during iteration", logged as MAP_RACE. A product race:
# it fails the action it hits instead of ending the whole scenario.
MAP_RACE = "Canvas map snapshot failed"


def driver(*identities):
    def register(function):
        def guarded(h):
            with logged_product_error(h, MAP_RACE):
                result = yield from function(h)
            return result
        _register(*identities)(guarded)
        return function
    return register

FRAME_MENU = "Действия с областями"
SCAN = 12  # children of a parent tried as a nested target
CV_SYNC_ERROR = "SelectionCoordinator: failed to sync CV panel"


def _cv_free(value):
    # Selecting a frame with a CV binding on the reference frame logs CV_SYNC_ERROR
    # (a product bug, see the CV drivers); other drivers keep away from such frames.
    return value is not None and not (value.properties or {}).get("cv_compute_binding")


def _same_identity(h, value):
    """The frame was authored on the image identity Canvas shows now (not only the same frame ref)."""
    token = str(h.canvas.geometry_source_revision_token() or "").removeprefix("sha256:")
    stored = str((value.properties or {}).get("geometry_source_sha256") or "").removeprefix("sha256:")
    return bool(token) and stored == token


def _with_cv_free(predicate):
    return lambda value: _cv_free(value) and (predicate is None or predicate(value))


def find(h, predicate=None, **kwargs):
    return _find_any(h, _with_cv_free(predicate), **kwargs)


def frames(h, kind="element", predicate=None, exclude=()):
    return _frames_any(h, kind, _with_cv_free(predicate) if kind == "element" else predicate, exclude)


def _bounds(h, subject):
    return h.scene.bounds(subject)


def _near(a, b, tolerance=1.01):
    return abs(float(a) - float(b)) <= tolerance


def _new_ids(before, store):
    return [key for key in store if key not in before]


def _children(h):
    children = {}
    for key, value in h.canvas.elements_map.items():
        parent = str(getattr(value, "parent_id", "") or "")
        if parent:
            children.setdefault(parent, []).append(key)
    return children


def _descendants(h, root_id, children=None):
    children = _children(h) if children is None else children
    found, stack = [], [root_id]
    while stack:
        for child in children.get(stack.pop(), ()):
            found.append(child)
            stack.append(child)
    return found


def _select(h, subject):
    """Select a frame by clicking it, or by the harness fallback under child frames."""
    try:
        click(h, subject)
    except ActionFailed:
        pass
    if h.canvas.selection_subject != subject:
        h.canvas.set_selection_subject(subject)
        require(h.canvas.selection_subject == subject, f"Не удалось выбрать {subject}")


def _menu(h, subject):
    if h.canvas.selection_subject != subject:
        _select(h, subject)
    return open_menu_on(h, subject)


def _locked(h, subject):
    return h.canvas.is_object_locked(subject.kind.value, subject.id)


def _plain(item_value):
    from screen_selector.selector.domain.selection_area import is_selection_area, selection_area_has_image_payload

    blocked = ("cv_compute_binding", "learning_handoff", "learning_dataset_receipt", "learning_dataset")
    return (not is_selection_area(item_value) and not selection_area_has_image_payload(item_value)
            and not any(item_value.properties.get(key) for key in blocked))


def _edges_of(h, subject):
    return [key for key, edge in h.canvas.edges_map.items()
            if any(end.kind.value == subject.kind.value and end.id == subject.id for end in (edge.source, edge.target))]


def _children_shown(h, parent, children=None):
    hidden = h.canvas.hidden_element_ids
    rows = []
    for key in _descendants(h, parent.id, children):
        value = h.canvas.elements_cache.get(key)
        if value is not None and key not in hidden and is_current(h, value) and _cv_free(value):
            rows.append(SelectionSubject.element(key))
    return rows


# --- element menu ------------------------------------------------------------------------------
@driver("element_menu.select")
def element_select(h):
    subject = h.subject("element")
    menu = open_menu_on(h, subject)
    yield h.ex.settle(0.1)
    pick(h, menu, name="subjectMenuSelect")
    yield h.ex.settle(0.1)
    require(h.canvas.selection_subject == subject, "Пункт «Выбрать» не выбрал рамку")


@driver("element_menu.hide_tree")
def element_hide_tree(h):
    children = _children(h)
    subject, _point = find(h, lambda value: value.id in children, prefer=("parent",),
                           reason="рамки с вложенными рамками")
    subtree = _descendants(h, subject.id, children)
    menu = _menu(h, subject)
    pick(h, menu, "Скрыть дерево")
    yield h.ex.settle(0.2)
    hidden = h.canvas.hidden_element_ids
    require(subject.id in hidden, "«Скрыть дерево» не скрыло рамку")
    shown = [key for key in subtree if key not in hidden]
    require(not shown, f"Вложенные рамки остались видимыми: {shown[:5]}")
    require(subject not in hits(h, *h.center(subject)), "Скрытая рамка по-прежнему ловит щелчок")


@driver("element_menu.show_tree")
def element_show_tree(h):
    children = _children(h)
    parent, _point = find(h, lambda value: bool(_children_shown(h, SelectionSubject.element(value.id), children)),
                          prefer=("parent",), reason="видимой рамки с видимыми вложенными")
    child = None
    for candidate in _children_shown(h, parent, children)[:SCAN]:
        try:
            aim(h, candidate)
            child = candidate
            break
        except ActionFailed:
            continue
    if child is None:
        raise ActionSkipped("Ни одна вложенная рамка не ловит щелчок")
    menu = _menu(h, child)
    pick(h, menu, "Скрыть дерево")
    yield h.ex.settle(0.2)
    require(child.id in h.canvas.hidden_element_ids, "Подготовка: «Скрыть дерево» не скрыло вложенную рамку")
    h.rebase()
    menu = _menu(h, parent)
    pick(h, menu, "Показать дерево")
    yield h.ex.settle(0.2)
    require(child.id not in h.canvas.hidden_element_ids, "«Показать дерево» родителя не показало вложенную рамку")


def _lock_through_menu(h, subject):
    menu = _menu(h, subject)
    pick(h, menu, "Заблокировать")
    yield h.ex.settle(0.15)
    require(_locked(h, subject), f"«Заблокировать» не заблокировало: {why(h)}")


@driver("element_menu.lock")
def element_lock(h):
    subject, point = find(h, prefer=("element",))
    yield from _lock_through_menu(h, subject)
    before, index = _bounds(h, subject), h.stack_index()
    h.scene.tool("select")
    with h.scene.accept_geometry_change(), answering(h):
        drag(h, point, (point[0] + 30, point[1] + 20))
        yield h.ex.settle(0.3)
    require(_bounds(h, subject) == before, f"Заблокированная рамка сдвинулась: {before} → {_bounds(h, subject)}")
    require(h.stack_index() == index, "Перетаскивание заблокированной рамки добавило запись в историю")
    close_notices()


@driver("element_menu.unlock")
def element_unlock(h):
    subject, _point = find(h, prefer=("element",))
    yield from _lock_through_menu(h, subject)
    h.rebase()
    menu = _menu(h, subject)
    pick(h, menu, "Разблокировать")
    yield h.ex.settle(0.15)
    require(not _locked(h, subject), f"«Разблокировать» не сняло блокировку: {why(h)}")


@driver("element_menu.to_selection_area")
def element_to_area(h):
    from screen_selector.selector.domain.selection_area import is_selection_area

    subject, _point = find(h, _plain, prefer=("element", "element3", "element2"), reason="рамки без данных CV")
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Сделать областью")
        yield h.ex.settle(0.2)
    require(is_selection_area(item_of(h, subject)), f"Рамка не стала областью: {why(h, seen)}")


@driver("element_menu.create_relation")
def element_create_relation(h):
    from screen_selector.selector.ui.relation_creation_dialog import RelationCreationDialog

    source = h.subject("element")
    target = h.subject("element2")
    label = h.canvas.subject_menu.relations._relation_endpoint_label(target)
    before = set(h.canvas.edges_map)

    def answer(dialog):
        if isinstance(dialog, QInputDialog):
            choose_combo(dialog, label)
            press_ok(dialog)
            return True
        if isinstance(dialog, RelationCreationDialog):
            press_ok(dialog)
            return True
        return False

    menu = _menu(h, source)
    with answering(h, answer) as seen:
        pick(h, menu, name="subjectMenuCreateRelation")
        yield h.ex.settle(0.2)
    created = _new_ids(before, h.canvas.edges_map)
    require(len(created) == 1, f"Новых связей: {len(created)}; {why(h, seen)}")
    edge = h.canvas.edges_map[created[0]]
    require({edge.source.id, edge.target.id} == {source.id, target.id},
            f"Связь соединяет {edge.source.id} и {edge.target.id}")


def _locks(h):
    locked = sorted(f"{getattr(kind, 'value', kind)} {key[:8]}" for kind, key in h.canvas.locked_canvas_objects)
    return f"заблокировано {len(locked)}: {locked[:8]}"


def _free_edges(h, subject=None):
    """Relations that neither they nor an end of them is locked (the lock drivers' last
    Undo leaves their frame locked), of ``subject`` when given."""
    rows = []
    for key, edge in h.canvas.edges_map.items():
        ends = (edge.source, edge.target)
        if subject is not None and not any(_is(end, subject) for end in ends):
            continue
        if h.canvas.is_object_locked("edge", key) or any(
                h.canvas.is_object_locked(end.kind.value, end.id) for end in ends):
            continue
        rows.append(key)
    return rows


def _is(end, subject):
    return end.kind.value == subject.kind.value and end.id == subject.id


def _edge_owner(h, minimum=1, *, whole=False):
    """A visible element with at least ``minimum`` unlocked relations and a point to right
    click; with ``whole`` none of its relations is locked."""
    counts = {}
    for key in _free_edges(h):
        edge = h.canvas.edges_map[key]
        for end in (edge.source, edge.target):
            if end.kind.value == "element":
                counts[end.id] = counts.get(end.id, 0) + 1
    role = h.subjects.get("edge")
    preferred = []
    if role in h.canvas.edges_map:
        edge = h.canvas.edges_map[role]
        preferred = [end.id for end in (edge.source, edge.target) if end.kind.value == "element"]
    for key in preferred + sorted(counts, key=lambda k: -counts[k]):
        if counts.get(key, 0) < minimum:
            continue
        if whole and counts[key] != len(_edges_of(h, SelectionSubject.element(key))):
            continue
        value = h.canvas.elements_cache.get(key)
        if value is None or key in h.canvas.hidden_element_ids or not is_current(h, value) or not _cv_free(value):
            continue
        subject = SelectionSubject.element(key)
        x1, y1, x2, y2 = _bounds(h, subject)
        if (x2 - x1) * h.view.scale_factor < 10 or (y2 - y1) * h.view.scale_factor < 10:
            continue
        try:
            return subject, aim(h, subject)
        except ActionFailed:
            continue
    raise ActionSkipped(f"На кадре нет видимой рамки с {minimum}+ связями")


@driver("element_menu.delete_relation")
def element_delete_relation(h):
    subject, point = _edge_owner(h)
    edge_id = _free_edges(h, subject)[0]
    menu = open_menu_on(h, subject, point)
    with answering(h) as seen:
        pick(h, menu, name="subjectMenuDeleteRelation", data=edge_id)
        yield h.ex.settle(0.2)
    require(edge_id not in h.canvas.edges_map, f"Связь {edge_id[:8]} не удалена: {why(h, seen)}; {_locks(h)}")


@driver("element_menu.delete_relations_all")
def element_delete_relations_all(h):
    subject, point = _edge_owner(h, minimum=2, whole=True)
    edges = _edges_of(h, subject)
    menu = open_menu_on(h, subject, point)
    with answering(h) as seen:
        pick(h, menu, name="subjectMenuDeleteAllRelations")
        yield h.ex.settle(0.3)
    left = [key for key in edges if key in h.canvas.edges_map]
    require(not left, f"Остались связи {left[:5]} из {len(edges)}: {why(h, seen)}; {_locks(h)}")


@driver("element_menu.delete")
def element_delete(h):
    subject, _point = find(h, lambda value: not value.properties.get("learning_dataset_receipt"),
                           prefer=("element3", "element"))
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Удалить")
        yield h.ex.wait(lambda: subject.id not in h.canvas.elements_map, "Рамка удалена", 5)
    require(any("Удалить" in text for text in seen), f"Удаление прошло без подтверждения: {seen}")


@driver("element_menu.expand_tree")
def element_expand_tree(h):
    children = _children(h)
    subject, _point = find(h, lambda value: value.id in children, prefer=("parent",),
                           reason="рамки с вложенными рамками")
    tree = h.selector.info_panel_controller.view.element_tree
    for title, expanded in (("Развернуть поддерево", True), ("Свернуть поддерево", False),
                            ("Развернуть поддерево", True)):
        menu = _menu(h, subject)
        pick(h, menu, title)
        yield h.ex.settle(0.15)
        node = tree.element_item_map.get(subject.id)
        require(node is not None, f"В дереве инспектора нет узла {subject.id}")
        require(node.childCount() > 0, f"У узла {subject.id} в дереве нет дочерних")
        require(node.isExpanded() == expanded, f"«{title}»: узел {'не ' if expanded else ''}развёрнут")


@driver("element_menu.pick_under_cursor")
def element_pick_under_cursor(h):
    chosen = None
    parent = h.subjects.get("parent")
    nested = []
    if parent is not None:
        for child in _children_shown(h, parent)[:SCAN]:
            try:
                nested.append((child, aim(h, child)))
            except ActionFailed:
                continue
    for child, point in nested or frames(h, predicate=lambda value: bool(str(getattr(value, "parent_id", "") or ""))):
        found = hits(h, *point)
        frames_here = [s for s in found if s.kind.value in {"element", "feature"} and _cv_free(item_of(h, s))]
        if len(frames_here) >= 2 and found[0] == child:
            chosen = (child, point, found, frames_here[1])
            break
    if chosen is None:
        raise ActionSkipped("На кадре нет точки с двумя рамками друг над другом")
    child, point, found, other = chosen
    menu = right_click(h, point)
    require(h.canvas.selection_subject == child, f"Правый щелчок выбрал {h.canvas.selection_subject}")
    branch = submenu(menu, "Выбрать под курсором")
    actions = [a for a in branch.actions() if not a.isSeparator()]
    require(len(actions) == len(found), f"В «Выбрать под курсором» {len(actions)} пунктов, под курсором {len(found)}")
    choose(h, menu, actions[found.index(other)])
    yield h.ex.settle(0.15)
    require(h.canvas.selection_subject == other, f"Выбран {h.canvas.selection_subject}, а не {other}")


def _wheel(h, steps):
    center = QPointF(h.view.width() / 2, h.view.height() / 2)
    for _ in range(steps):
        event = QWheelEvent(center, h.view.mapToGlobal(center.toPoint()), QPoint(0, 0), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(h.view, event)


@driver("element_menu.open_source")
def element_open_source(h):
    subject, _point = find(h, prefer=("element",))
    area = h.scroll_area()
    require(area is not None, "Canvas без области прокрутки")
    fitted = h.view.scale_factor
    _wheel(h, 4)
    yield h.ex.wait(lambda: h.view.scale_factor > fitted * 1.5, f"Колесо увеличило масштаб {fitted:.3f} в 1,5 раза", 15)
    yield h.ex.settle(0.4)
    viewport = area.viewport()
    x1, y1, x2, y2 = _bounds(h, subject)

    def in_viewport(x, y):
        return h.view.mapTo(viewport, h.view.map_canvas_to_widget(QPointF(x, y)).toPoint())

    # Scroll as the user would: a quarter of the frame stays at the right edge.
    shown = in_viewport(x1 + (x2 - x1) * 0.25, (y1 + y2) / 2)
    bar_x, bar_y = area.horizontalScrollBar(), area.verticalScrollBar()
    bar_x.setValue(bar_x.value() + shown.x() - viewport.width() + 2)
    bar_y.setValue(bar_y.value() + shown.y() - viewport.height() // 2)
    yield h.ex.settle(0.3)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    if on_screen(h, cx, cy):
        raise ActionSkipped("Прокрутка не увела центр рамки за край: изображение меньше окна")
    point, probes = None, []
    for fy in (0.5, 0.35, 0.65, 0.2, 0.8):
        for fx in (0.04, 0.1, 0.16, 0.22):
            x, y = x1 + (x2 - x1) * fx, y1 + (y2 - y1) * fy
            found = hits(h, x, y) if on_screen(h, x, y) else ("за краем",)
            probes.append(f"{fx},{fy}:{[getattr(f, 'id', f) for f in found[:2]]}")
            if found[:1] == (subject,):
                point = (x, y)
                break
        if point is not None:
            break
    require(point is not None, f"Видимая часть рамки не ловит щелчок: масштаб {h.view.scale_factor:.2f}, "
                               f"прокрутка {bar_x.value()}/{bar_x.maximum()}, {bar_y.value()}/{bar_y.maximum()}; "
                               f"{'; '.join(probes[:6])}")
    scroll = (bar_x.value(), bar_y.value())
    menu = open_menu_on(h, subject, point)
    pick(h, menu, "Открыть исходное изображение и показать элемент")
    yield h.ex.settle(0.3)
    require((bar_x.value(), bar_y.value()) != scroll, "Вид не прокрутился к рамке")
    require(on_screen(h, cx, cy), "Центр рамки так и не виден после «Открыть исходное изображение…»")


@driver("element_menu.feature_from_element")
def element_feature_from_element(h):
    subject, _point = find(h, prefer=("element",))
    before = set(h.canvas.features_map)
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Создать признак из элемента")
        yield h.ex.settle(0.2)
    created = _new_ids(before, h.canvas.features_map)
    require(len(created) == 1, f"Новых признаков: {len(created)}; {why(h, seen)}")
    feature = SelectionSubject.feature(created[0])
    require(all(_near(a, b) for a, b in zip(_bounds(h, feature), _bounds(h, subject))),
            f"Признак {_bounds(h, feature)} не повторяет рамку {_bounds(h, subject)}")


@driver("element_menu.container_around")
def element_container_around(h):
    from screen_selector.selector.domain.selection_area import is_structural_selection_area

    subject, _point = find(h, prefer=("element",))
    before = set(h.canvas.elements_map)
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Создать контейнер вокруг элемента")
        yield h.ex.settle(0.2)
    created = _new_ids(before, h.canvas.elements_map)
    require(len(created) == 1, f"Новых рамок: {len(created)}; {why(h, seen)}")
    area = h.canvas.elements_map[created[0]]
    require(is_structural_selection_area(area), "Новая рамка не структурная область")
    ax1, ay1, ax2, ay2 = _bounds(h, SelectionSubject.element(area.id))
    x1, y1, x2, y2 = _bounds(h, subject)
    require(ax1 <= x1 and ay1 <= y1 and ax2 >= x2 and ay2 >= y2, "Контейнер не охватывает рамку")


def _areas(h):
    from screen_selector.selector.domain.selection_area import is_structural_selection_area

    return list(frames(h, predicate=is_structural_selection_area))


@driver("element_menu.area_refresh")
def element_area_refresh(h):
    from screen_selector.selector.domain.selection_area import is_structural_selection_area

    # The largest structural area of the frame (its preview costs ~20 s here, so no probing).
    subject, point = find(h, is_structural_selection_area, prefer=("parent",), reason="структурной области")
    before = h.signature()
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Обновить состав")
        yield h.ex.settle(0.3)
    if h.signature() == before and any("уже актуален" in text for text in notices() + seen):
        raise ActionSkipped("Состав области уже актуален: обновлять нечего")
    require(any("Предпросмотр состава области" in text for text in seen), f"Нет предпросмотра состава: {why(h, seen)}")
    require(h.signature() != before, f"Состав области не обновлён: {why(h, seen)}")


@driver("element_menu.area_attach_all")
def element_area_attach_all(h):
    service = h.canvas.selection_area_service
    rows = [(len(service.manual_attach_candidates(subject.id)), subject, point) for subject, point in _areas(h)]
    if not rows:
        raise ActionSkipped("На кадре нет структурной области")
    rows.sort(key=lambda row: -row[0])
    count, subject, point = rows[0]
    if not count:
        raise ActionSkipped(f"Во всех {len(rows)} областях кадра нечего привязывать")
    menu = open_menu_on(h, subject, point)
    with answering(h) as seen:
        pick(h, menu, "Привязать всё внутри")
        yield h.ex.settle(0.3)
    left = service.manual_attach_candidates(subject.id)
    require(not left, f"Не привязано {len(left)} из {count}: {why(h, seen)}")


@driver("element_menu.area_to_frame")
def element_area_to_frame(h):
    from screen_selector.selector.domain.selection_area import is_structural_selection_area

    rows = _areas(h)
    if not rows:
        raise ActionSkipped("На кадре нет структурной области")
    subject, point = rows[-1]
    menu = open_menu_on(h, subject, point)
    with answering(h) as seen:
        pick(h, menu, "Преобразовать в рамку изображения")
        yield h.ex.settle(0.2)
    require(not is_structural_selection_area(item_of(h, subject)), f"Область осталась областью: {why(h, seen)}")


# --- Learning datasets ---------------------------------------------------------------------------
def _fixture_dataset(h):
    """An empty classification dataset made by the canonical store owner (the wizard's own path).

    Fixture only: the actions under test are the Canvas menu items that use it.
    """
    from learning_data.image_draft import CLASSIFICATION_TASK_REF
    from learning_workspace.workflows.datasets import create_empty_dataset

    workspace = h.selector.learning_workspace
    if not tuple(getattr(workspace, "_dataset_choices", ()) or ()):
        workspace._ensure_project_scope(open_canvas_sample=False)
        database, _store, _a, _b = create_empty_dataset(
            workspace, name="Test Lab Canvas", task_ref=CLASSIFICATION_TASK_REF, class_names=("lab object", "lab other"))
        workspace._refresh_dataset_choices(preferred_path=database, open_canvas_sample=False)
    choices = tuple(getattr(workspace, "_dataset_choices", ()) or ())
    require(choices, "Подготовка: датасет Learning не появился в списке")
    return workspace, choices[0]


@driver("element_menu.link_future_model")
def element_link_future_model(h):
    from screen_selector.selector.domain.models import EdgeType

    _workspace, choice = _fixture_dataset(h)
    subject, point = find(h, _plain, prefer=("element",))
    label = f"{choice.name} · {choice.draft_id[:8]}"
    before = set(h.canvas.edges_map)

    def answer(dialog):
        if isinstance(dialog, QInputDialog):
            choose_combo(dialog, label)
            press_ok(dialog)
            return True
        return False

    menu = open_menu_on(h, subject, point)
    with answering(h, answer) as seen:
        pick(h, menu, "Связать с будущей моделью датасета…")
        yield h.ex.settle(0.3)
    created = _new_ids(before, h.canvas.edges_map)
    require(len(created) == 1, f"Новых связей: {len(created)}; {why(h, seen)}")
    edge = h.canvas.edges_map[created[0]]
    require(edge.edge_type == EdgeType.DATASET_MODEL and edge.source.id == subject.id
            and edge.target.id == choice.draft_id, f"Связь {edge.edge_type} {edge.source.id} → {edge.target.id}")


@driver("element_menu.import_to_dataset")
def element_import_to_dataset(h):
    workspace, _choice = _fixture_dataset(h)
    store = workspace._store
    require(store is not None and store.list_classes(), "Подготовка: датасет не открыт или без классов")
    # The class the user picked earlier for this dataset (Learning keeps it per dataset).
    workspace._set_handoff_class(store.list_classes()[0].class_id)
    # Frames stored with the frame's former identity are refused by Learning (reported
    # separately); a frame drawn now carries the identity Canvas shows.
    subject = yield from _draw_frame(h, "element")
    h.rebase()
    menu = open_menu_on(h, subject)
    try:
        with logged_product_error(h, "Selector Canvas import failed"), answering(h) as seen:
            pick(h, menu, "Импортировать элемент в датасет")
            yield h.ex.wait(lambda: (item_of(h, subject).properties or {}).get("learning_dataset_receipt")
                            or notices(), "Рамка импортирована в датасет", 30)
        props = item_of(h, subject).properties
        require(props.get("learning_dataset_receipt"),
                f"Рамка не импортирована: {why(h, seen)}; изменение датасета доступно="
                f"{workspace._dataset_mutation_available()}, данные заблокированы={workspace._training_data_locked()}, "
                f"цель заморожена={workspace.canvas_dataset_receipts.intent_for(subject.id) is not None}")
    finally:
        close_notices()


def _map_idle(h):
    jobs = getattr(getattr(h.canvas, "project_map", None), "_jobs", None)
    return jobs is None or (jobs._pending is None and jobs._running is None)


def _draw_frame(h, intent):
    """A precondition: draw a rectangle on the empty place with the given creation intent.

    It waits until the Canvas map has finished indexing: drawing during indexing hits
    the MAP_RACE product bug, which this precondition is not meant to test.
    """
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для новой рамки")
    yield h.ex.wait(lambda: _map_idle(h), "Карта проекта закончила индексацию", 30)
    set_intent(h, intent)
    yield h.ex.settle(0.05)
    h.scene.tool("create")
    before = set(h.canvas.elements_map)
    with answering(h):
        drag(h, point, (point[0] + 40, point[1] + 30))
        yield h.ex.wait(lambda: _new_ids(before, h.canvas.elements_map), "Новая рамка создана", 5)
    set_intent(h, "element")
    h.scene.tool("select")
    yield h.ex.settle(0.05)
    return SelectionSubject.element(_new_ids(before, h.canvas.elements_map)[0])


@driver("element_menu.assign_dataset_class")
def element_assign_dataset_class(h):
    workspace, _choice = _fixture_dataset(h)
    store = workspace._store
    classes = store.list_classes() if store is not None else ()
    require(len(classes) >= 2, "Подготовка: в датасете меньше двух классов")
    # Precondition through the tools: an ROI dataset area waits for a CV result, so its
    # import target stays pending (learning_handoff without a receipt).
    workspace._set_handoff_class(classes[0].class_id)
    subject = yield from _draw_frame(h, "roi_dataset_area")
    seen = []
    props = item_of(h, subject).properties
    if not props.get("learning_handoff") or props.get("learning_dataset_receipt"):
        raise ActionSkipped(f"Новая область не ждёт импорта: {sorted(props)}; {seen}")
    receipts = workspace.canvas_dataset_receipts
    before = receipts.intent_for(subject.id)
    # The user picks another class for the next areas (Learning keeps it per dataset).
    workspace._set_handoff_class(classes[1].class_id)
    menu = open_menu_on(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Назначить текущий датасет и класс этого элемента")
        yield h.ex.settle(0.3)
    after = receipts.intent_for(subject.id)
    require(after is not None and after.class_id == classes[1].class_id,
            f"Ожидающая цель импорта: {getattr(before, 'class_id', None)} → {getattr(after, 'class_id', None)}, "
            f"ожидался класс «{classes[1].name}»; {why(h, seen)}")


# --- selection set ("Весь набор") ------------------------------------------------------------
def _set_members(h, count=2):
    found = []
    for role in ("element", "element3", "element2"):
        subject = h.subjects.get(role)
        if subject is not None and _plain(item_of(h, subject)) and _cv_free(item_of(h, subject)):
            try:
                aim(h, subject)
                found.append(subject)
            except ActionFailed:
                pass
    for subject, _point in frames(h, _plain, exclude=tuple(found)):
        if len(found) >= count:
            break
        found.append(subject)
    if len(found) < count:
        raise ActionSkipped(f"На кадре меньше {count} подходящих рамок")
    return found[:count]


def _set_menu(h, members):
    build_set(h, members, active=members[0])
    menu = open_menu_on(h, members[0])
    branch = submenu(menu, "Весь набор")
    require(clean(branch.title()).endswith(f"({len(members)})"), f"Подменю набора: «{clean(branch.title())}»")
    return menu


@driver("element_menu.selection_set_hide")
def selection_set_hide(h):
    members = _set_members(h)
    menu = _set_menu(h, members)
    pick(h, menu, "Скрыть весь набор")
    yield h.ex.settle(0.2)
    shown = [s.id for s in members if s.id not in h.canvas.hidden_element_ids]
    require(not shown, f"Остались видимыми: {shown}")


def _lock_set(h, members):
    menu = _set_menu(h, members)
    pick(h, menu, "Заблокировать весь набор")
    yield h.ex.settle(0.2)
    free = [s.id for s in members if not _locked(h, s)]
    require(not free, f"Не заблокированы: {free}; {why(h)}")


@driver("element_menu.selection_set_lock")
def selection_set_lock(h):
    yield from _lock_set(h, _set_members(h))


@driver("element_menu.selection_set_unlock")
def selection_set_unlock(h):
    members = _set_members(h)
    yield from _lock_set(h, members)
    h.rebase()
    menu = _set_menu(h, members)
    pick(h, menu, "Разблокировать весь набор")
    yield h.ex.settle(0.2)
    locked = [s.id for s in members if _locked(h, s)]
    require(not locked, f"Остались заблокированными: {locked}")


@driver("element_menu.selection_set_parent")
def selection_set_parent(h):
    members = _set_members(h)
    menu = _set_menu(h, members)
    chosen = {}

    def answer(dialog):
        if isinstance(dialog, QInputDialog):
            combo = choose_combo(dialog, data=None, text=dialog.comboBoxItems()[0])
            chosen["label"] = combo.currentText()
            press_ok(dialog)
            return True
        return False

    candidates = dict((str(label), str(key)) for key, label in h.canvas.selection_set_parent_candidates())
    with answering(h, answer) as seen:
        pick(h, menu, "Назначить родителя…")
        yield h.ex.settle(0.3)
    require("label" in chosen, f"Диалог выбора родителя не появился: {seen}")
    parent = candidates[chosen["label"]]
    wrong = [s.id for s in members if str(getattr(item_of(h, s), "parent_id", "") or "") != parent]
    require(not wrong, f"Родитель {parent} не назначен: {wrong}; {why(h, seen)}")


@driver("element_menu.selection_set_area")
def selection_set_area(h):
    from screen_selector.selector.domain.selection_area import is_structural_selection_area

    members = _set_members(h)
    before = set(h.canvas.elements_map)
    menu = _set_menu(h, members)
    with answering(h) as seen:
        pick(h, menu, "Создать структурную область вокруг набора")
        yield h.ex.settle(0.3)
    created = [key for key in _new_ids(before, h.canvas.elements_map)
               if is_structural_selection_area(h.canvas.elements_map[key])]
    require(len(created) == 1, f"Новых структурных областей: {len(created)}; {why(h, seen)}")
    ax1, ay1, ax2, ay2 = _bounds(h, SelectionSubject.element(created[0]))
    for subject in members:
        x1, y1, x2, y2 = _bounds(h, subject)
        require(ax1 <= x1 and ay1 <= y1 and ax2 >= x2 and ay2 >= y2, f"Область не охватывает {subject.id}")


@driver("element_menu.selection_set_delete")
def selection_set_delete(h):
    members = _set_members(h)
    menu = _set_menu(h, members)
    with answering(h) as seen:
        pick(h, menu, "Удалить весь набор")
        yield h.ex.wait(lambda: all(s.id not in h.canvas.elements_map for s in members), "Набор удалён", 5)
    require(any("Удаление набора" in text for text in seen), f"Удаление набора без подтверждения: {seen}")


@driver("element_menu.selection_set_clear")
def selection_set_clear(h):
    members = _set_members(h)
    menu = _set_menu(h, members)
    pick(h, menu, "Очистить набор")
    yield h.ex.settle(0.15)
    require(not h.canvas.selection_set, f"Набор не очищен: {sorted(map(str, h.canvas.selection_set))}")


# --- CV on a frame -----------------------------------------------------------------------------
def _cv_subject(h):
    binding = h.selector.deferred_cv_binding
    token = str(h.canvas.geometry_source_revision_token() or "").removeprefix("sha256:")

    def bound_here(value):
        # A binding made on the identity Canvas shows now; the others hit CV_SYNC_ERROR (reported).
        source = str(((value.properties or {}).get("cv_compute_binding") or {}).get("source_sha256") or "")
        return binding.has_binding(value.id) and source.removeprefix("sha256:") == token

    reason = "рамки с методом CV, настроенным на этом изображении"
    try:
        return _find_any(h, bound_here, prefer=("element3",), reason=reason)
    except ActionSkipped as skipped:
        # The bound frames can be a few pixels wide in the fitted view, with a relation over
        # them: zoom in on one with the wheel, as a person would.
        for key, value in list(h.canvas.elements_cache.items()):
            if not is_current(h, value) or not bound_here(value):
                continue
            subject = SelectionSubject.element(key)
            x1, y1, x2, y2 = h.scene.bounds(subject)
            for _ in range(20):
                if min(x2 - x1, y2 - y1) * h.view.scale_factor >= 60 or not on_screen(h, (x1 + x2) / 2, (y1 + y2) / 2):
                    break
                h.input.wheel(h.view, h.scene.point((x1 + x2) / 2, (y1 + y2) / 2), 120)
                yield h.ex.settle(0.1)
            yield h.ex.settle(0.3)
            try:
                return subject, aim(h, subject)
            except ActionFailed:
                h.selector.fit_zoom()
                yield h.ex.settle(0.2)
        raise skipped


def _cv_identity(h, subject):
    """What the CV panel and the frame think the image is: for the failure report."""
    try:
        token = h.selector.cv_panel_widget.roi_source_router.refresh().token
        panel = getattr(token, "canonical_source_sha256", None)
    except Exception as error:  # diagnostic only
        panel = f"<{error}>"
    binding = (item_of(h, subject).properties.get("cv_compute_binding") or {}).get("source_sha256")
    return f"CV-панель видит {panel}, привязка {binding}, Canvas {h.canvas.geometry_source_revision_token()}"


@driver("element_menu.cv_open_panel")
def element_cv_open_panel(h):
    subject, point = yield from _cv_subject(h)
    tabs = h.selector.capture_tabs
    index = tabs.currentIndex()
    try:
        with logged_product_error(h, CV_SYNC_ERROR):
            menu = open_menu_on(h, subject, point)
            pick(h, menu, name="openDeferredCVInPanel")
            yield h.ex.settle(0.3)
            require(tabs.currentWidget() is h.selector.cv_panel_scroll, "Вкладка обработки CV не открыта")
            require(h.canvas.selection_subject == subject, f"Выбрана {h.canvas.selection_subject}")
    except ActionFailed as error:
        raise ActionFailed(f"{error}; {_cv_identity(h, subject)}") from error
    finally:
        tabs.setCurrentIndex(index)


@driver("element_menu.cv_compute")
def element_cv_compute(h):
    subject, point = yield from _cv_subject(h)
    binding = h.selector.deferred_cv_binding
    tabs = h.selector.capture_tabs
    index = tabs.currentIndex()

    def state():
        return str(getattr(getattr(binding.state_for(subject.id), "state", None), "value",
                           getattr(binding.state_for(subject.id), "state", "")))

    try:
        with logged_product_error(h, CV_SYNC_ERROR):
            before, other = state(), binding.other_mode(subject.id)
            menu = open_menu_on(h, subject, point)
            with answering(h) as seen:
                pick(h, menu, name="calculateAndApplyDeferredCV")
                yield h.ex.settle(0.5)
                if other:
                    # The frame belongs to another CV mode: Screph refuses and says what to do.
                    said = h.selector.statusBar().currentMessage()
                    refusal = QCoreApplication.translate(
                        "DeferredCVBinding", "Переключите CV в режим, в котором настроена эта рамка.")
                    require(said == refusal and state() == before,
                            f"Рамка настроена в режиме CV {other}; состояние {before} → {state()}, "
                            f"строка состояния: {said!r}")
                    raise ActionSkipped(f"Рамки этого кадра настроены в режиме CV {other}; Screph отказал и объяснил это")
                yield h.ex.wait(lambda: state() not in {"running", "pending"}, "Расчёт CV завершился", 90)
            require(state() == "ready", f"Расчёт CV: {before} → {state()}; {why(h, seen)}")
    except ActionFailed as error:
        raise ActionFailed(f"{error}; {_cv_identity(h, subject)}") from error
    finally:
        tabs.setCurrentIndex(index)


# --- feature menu -------------------------------------------------------------------------------
def _feature_frame(h, minimum):
    """Move to a timeline frame showing ``minimum`` clickable features; return them, region first."""
    rows = {}
    for key, value in h.canvas.features_cache.items():
        ref = str((value.properties or {}).get("geometry_source_frame_ref") or "")
        if ref and key not in h.canvas.hidden_feature_ids:
            rows.setdefault(ref, []).append(value)
    ranked = sorted(rows.items(), key=lambda row: (-len(row[1]), -sum(str(v.kind.value) == "region" for v in row[1])))
    for ref, values in ranked:
        if len(values) < minimum:
            continue
        index = timeline_index(h, ref)
        if index is None:
            continue
        yield from show_frame(h, index, ref)
        found = [subject for subject, _point in frames(h, "feature")]
        found.sort(key=lambda s: str(item_of(h, s).kind.value) != "region")
        if len(found) >= minimum:
            return found
    raise ActionSkipped(f"Ни на одном кадре таймлайна нет {minimum} видимых признаков")


def _on_feature_frame(body, minimum=1):
    def drive(h):
        def steps():
            features = yield from _feature_frame(h, minimum)
            yield from body(h, features)
        yield from then(steps(), lambda: show_main_frame(h))
    return drive


def _feature(body, *identities, minimum=1):
    driver(*identities)(_on_feature_frame(body, minimum))
    return body


def _feature_select(h, features):
    subject = features[0]
    menu = _menu(h, subject)
    pick(h, menu, name="subjectMenuSelect")
    yield h.ex.settle(0.1)
    require(h.canvas.selection_subject == subject and h.canvas.selected_feature_id == subject.id,
            f"«Выбрать» выбрал {h.canvas.selection_subject}")


def _feature_hide(h, features):
    subject = features[0]
    menu = _menu(h, subject)
    pick(h, menu, "Скрыть")
    yield h.ex.settle(0.15)
    require(subject.id in h.canvas.hidden_feature_ids, "Признак не скрыт")
    require(subject not in hits(h, *h.center(subject)), "Скрытый признак ловит щелчок")


def _feature_lock(h, features):
    subject = features[0]
    yield from _lock_through_menu(h, subject)


def _feature_unlock(h, features):
    subject = features[0]
    yield from _lock_through_menu(h, subject)
    h.rebase()
    menu = _menu(h, subject)
    pick(h, menu, "Разблокировать")
    yield h.ex.settle(0.15)
    require(not _locked(h, subject), "Блокировка признака не снята")


def _feature_detach_owner(h, features):
    subject = features[0]
    value = item_of(h, subject)
    if not str(value.owner_element_id or ""):
        # Precondition through the same menu: a structural area around the feature owns it.
        build_set(h, [subject])
        menu = open_menu_on(h, subject)
        with answering(h):
            pick(h, menu, "Создать структурную область вокруг набора")
            yield h.ex.settle(0.3)
        if not str(item_of(h, subject).owner_element_id or ""):
            raise ActionSkipped("Ни один признак не привязан к владельцу, а область вокруг признака его не привязала")
        h.rebase()
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Отсоединить от владельца")
        yield h.ex.settle(0.2)
    require(not str(item_of(h, subject).owner_element_id or ""), f"Владелец не отсоединён: {why(h, seen)}")


def _feature_delete(h, features):
    subject = features[0]
    menu = _menu(h, subject)
    with answering(h) as seen:
        pick(h, menu, "Удалить")
        yield h.ex.wait(lambda: subject.id not in h.canvas.features_map, "Признак удалён", 5)
    require(any("Удаление признака" in text for text in seen), f"Удаление без подтверждения: {seen}")


def _derived(h, subject, title, kind, handler=None):
    before = set(h.canvas.features_map)
    menu = _menu(h, subject)
    with answering(h, handler) as seen:
        pick(h, menu, title)
        yield h.ex.settle(0.3)
    created = _new_ids(before, h.canvas.features_map)
    require(len(created) == 1, f"Новых признаков: {len(created)}; {why(h, seen)}")
    value = h.canvas.features_map[created[0]]
    require(str(value.kind.value) == kind, f"Новый признак вида {value.kind.value}, ожидался {kind}")
    return value


def _feature_template(h, features):
    yield from _derived(h, features[0], "Сделать шаблоном", "pattern")


def _feature_grid(h, features):
    yield from _derived(h, features[0], "Создать сетку из области", "region_grid")


DERIVED = {"grow": "Расширить...", "inset": "Сжать внутрь...", "left": "Слева...", "right": "Справа...",
           "above": "Выше...", "below": "Ниже..."}
AMOUNT = 8
# feature_commands.py calls FeatureController._create_derived_region_with_prompt, which lives in
# FeatureController.derivations: every "Производная область" item raises in its Qt slot.
DERIVED_ERROR = "has no attribute '_create_derived_region_with_prompt'"


def _derived_driver(operation):
    def body(h, features):
        subject = features[0]
        sx, sy, sx2, sy2 = _bounds(h, subject)

        def answer(dialog):
            if isinstance(dialog, QInputDialog):
                set_spin(dialog, AMOUNT)
                press_ok(dialog)
                return True
            return False

        with logged_product_error(h, DERIVED_ERROR, kind="python.exception"):
            value = yield from _derived(h, subject, DERIVED[operation], "region", answer)
        props = value.properties or {}
        require(props.get("derived_from_feature_id") == subject.id and props.get("derived_operation") == operation
                and props.get("derived_amount_px") == AMOUNT, f"Свойства производной области: {props}")
        g = value.geometry
        x, y, x2, y2 = g.x, g.y, g.x + g.w, g.y + g.h
        expected = {
            "grow": lambda: (x, y, x2, y2) == (max(0, sx - AMOUNT), max(0, sy - AMOUNT), sx2 + AMOUNT, sy2 + AMOUNT),
            "inset": lambda: (x, y, x2, y2) == (sx + AMOUNT, sy + AMOUNT, sx2 - AMOUNT, sy2 - AMOUNT),
            "left": lambda: x2 <= sx + 1 and x < sx,
            "right": lambda: x >= sx2 - 1 and x2 > sx2,
            "above": lambda: y2 <= sy + 1 and y < sy,
            "below": lambda: y >= sy2 - 1 and y2 > sy2,
        }[operation]
        require(expected(), f"{operation}: {(x, y, x2, y2)} от {(sx, sy, sx2, sy2)}")
    return body


def _feature_static_diff(h, features):
    first, second = features[0], features[1]
    build_set(h, [first, second], active=first)
    before = set(h.canvas.features_map)
    menu = open_menu_on(h, first)
    with answering(h) as seen:
        pick(h, menu, "Static diff с выбранным")
        yield h.ex.settle(0.3)
    created = _new_ids(before, h.canvas.features_map)
    require(len(created) == 1, f"Новых признаков: {len(created)}; {why(h, seen)}")
    value = h.canvas.features_map[created[0]]
    require(str(value.kind.value) == "static_diff" and {value.base_feature_id, value.compare_feature_id}
            == {first.id, second.id}, f"Static diff: {value.kind.value} {value.base_feature_id} {value.compare_feature_id}")


_feature(_feature_select, "feature_menu.select")
_feature(_feature_hide, "feature_menu.hide")
_feature(_feature_lock, "feature_menu.lock")
_feature(_feature_unlock, "feature_menu.unlock")
_feature(_feature_detach_owner, "feature_menu.detach_owner")
_feature(_feature_delete, "feature_menu.delete")
_feature(_feature_template, "feature_menu.make_template")
_feature(_feature_grid, "feature_menu.grid")
for _operation in DERIVED:
    _feature(_derived_driver(_operation), f"feature_menu.derived_{_operation}")
_feature(_feature_static_diff, "feature_menu.static_diff", minimum=2)


# --- frame commands ("Действия с областями") -------------------------------------------------------
def _frame_menu(h, subjects, active=None):
    active = active or subjects[0]
    if len(subjects) > 1:
        # A right click keeps the Ctrl-built set; a plain click first would replace it.
        build_set(h, subjects, active=active)
        menu = open_menu_on(h, active)
    else:
        menu = _menu(h, active)
    branch = submenu(menu, FRAME_MENU)
    require(clean(branch.title()).endswith(f"({len(subjects)})"), f"Меню команд относится к «{clean(branch.title())}»")
    return menu


def _editable(value):
    return not value.properties.get("learning_dataset_receipt")


@driver("frame_commands.isolate")
def isolate(h):
    subject = h.subject("element")
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_isolate")
    yield h.ex.settle(0.15)
    require(h.canvas.frame_action_state.isolated == frozenset({("element", subject.id)}),
            f"Изолированы {sorted(h.canvas.frame_action_state.isolated)[:5]}")
    other = h.subject("element2")
    require(other not in hits(h, *h.center(other)), "Другая рамка осталась доступна щелчку")


@driver("frame_commands.isolate_related")
def isolate_related(h):
    subject, point = _edge_owner(h)
    expected = {("element", subject.id)}
    for key in _edges_of(h, subject):
        edge = h.canvas.edges_map[key]
        expected |= {(edge.source.kind.value, edge.source.id), (edge.target.kind.value, edge.target.id)}
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_isolate_related")
    yield h.ex.settle(0.15)
    isolated = set(h.canvas.frame_action_state.isolated)
    require(expected <= isolated, f"Не изолированы связанные: {sorted(expected - isolated)[:5]}")


@driver("frame_commands.restore_visibility")
def restore_visibility(h):
    subject = h.subject("element")
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_isolate")
    yield h.ex.settle(0.15)
    require(h.canvas.frame_action_state.isolated, "Подготовка: изоляция не включилась")
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_restore_visibility")
    yield h.ex.settle(0.15)
    require(not h.canvas.frame_action_state.isolated, "Изоляция не завершена")
    other = h.subject("element2")
    require(other in hits(h, *h.center(other)), "Другие рамки не вернулись")


def _attention(h):
    from screen_selector.selector.ui.authoring.frames.attention import subjects_needing_attention

    return subjects_needing_attention(h.canvas)


@driver("frame_commands.next_attention")
def next_attention(h):
    subjects = _attention(h)
    if not subjects:
        raise ActionSkipped("В проекте нет областей, требующих внимания")
    subject, _point = find(h, lambda value: SelectionSubject.element(value.id) not in subjects, prefer=("element",))

    pickers = []

    def answer(dialog):
        # Cancel a file picker as the user would; it means the source image was not found.
        if isinstance(dialog, QFileDialog):
            pickers.append(dialog.windowTitle())
            dialog.reject()
            return True
        return False

    def steps():
        menu = _frame_menu(h, [subject])
        # The areas that need attention are CV-bound frames; selecting one logs CV_SYNC_ERROR.
        with logged_product_error(h, CV_SYNC_ERROR), answering(h, answer) as seen:
            pick(h, menu, name="frameAction_next_attention")
            yield h.ex.settle(0.5)
        expected = subjects[0]
        require(not pickers, f"Вместо перехода к области {expected.id} открылся выбор файла «{pickers[0] if pickers else ''}»:"
                             " относительный путь источника не разрешён (source_navigation.py читает"
                             " main_window_logic.current_project_path, которого нет)")
        require(h.canvas.selection_subject == expected,
                f"Выбрано {h.canvas.selection_subject}, ожидалась {expected}; {why(h, seen)}")
        require(is_current(h, item_of(h, expected)), "Canvas не показывает изображение выбранной области")

    yield from then(steps(), lambda: show_main_frame(h))


@driver("frame_commands.attention")
def attention(h):
    subjects = _attention(h)
    if not subjects:
        raise ActionSkipped("В проекте нет областей, требующих внимания")
    subject = h.subject("element")
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_attention")
    yield h.ex.settle(0.15)
    expected = {(s.kind.value, s.id) for s in subjects}
    require(set(h.canvas.frame_action_state.isolated) == expected,
            f"Изолировано {len(h.canvas.frame_action_state.isolated)}, требуют внимания {len(expected)}")


@driver("frame_commands.geometry")
def geometry(h):
    subject, _point = find(h, _editable, prefer=("element",))
    x1, y1, x2, y2 = _bounds(h, subject)

    def answer(dialog):
        if dialog.objectName() == "frameGeometryDialog":
            set_spin(dialog, int(round(x1)) + 10, "frameGeometry_x")
            press_ok(dialog)
            return True
        return False

    menu = _frame_menu(h, [subject])
    with answering(h, answer) as seen:
        pick(h, menu, name="frameAction_geometry")
        yield h.ex.settle(0.3)
    nx1, ny1, nx2, ny2 = _bounds(h, subject)
    require(_near(nx1, x1 + 10) and _near(nx2 - nx1, x2 - x1) and _near(ny1, y1) and _near(ny2, y2),
            f"Геометрия {(x1, y1, x2, y2)} → {(nx1, ny1, nx2, ny2)}, ожидался сдвиг X на 10; {seen}")


def _copies(h, before, subject):
    created = _new_ids(before, h.canvas.elements_map)
    require(len(created) == 1, f"Новых рамок: {len(created)}; {why(h)}")
    copy = SelectionSubject.element(created[0])
    x1, y1, x2, y2 = _bounds(h, subject)
    cx1, cy1, cx2, cy2 = _bounds(h, copy)
    require(_near(cx2 - cx1, x2 - x1) and _near(cy2 - cy1, y2 - y1), "Размер копии отличается от исходной")
    require(item_of(h, copy).name.endswith("копия"), f"Имя копии: {item_of(h, copy).name}")
    return copy


@driver("frame_commands.duplicate")
def duplicate(h):
    subject, _point = find(h, _editable, prefer=("element",))
    before = set(h.canvas.elements_map)

    def answer(dialog):
        if dialog.objectName() == "framePasteDialog":
            press_ok(dialog)
            return True
        return False

    menu = _frame_menu(h, [subject])
    with answering(h, answer) as seen:
        pick(h, menu, name="frameAction_duplicate")
        yield h.ex.settle(0.3)
    require(any("framePasteDialog" in text for text in seen), f"Диалог копирования не появился: {seen}")
    _copies(h, before, subject)


def _copy(h, subject):
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_copy")
    yield h.ex.settle(0.1)
    clipboard = h.canvas.frame_action_state.clipboard
    require(clipboard is not None and [s for s, _i, _g in clipboard.items] == [subject],
            f"Буфер рамок: {getattr(clipboard, 'items', None)}")


@driver("frame_commands.copy")
def copy_frames(h):
    subject, _point = find(h, _editable, prefer=("element",))
    yield from _copy(h, subject)


@driver("frame_commands.paste_here")
def paste_here(h):
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места")
    subject, _p = find(h, _editable, prefer=("element",))
    yield from _copy(h, subject)
    before = set(h.canvas.elements_map)
    palette = right_click(h, point)
    pick(h, palette, name="frameAction_paste_here")
    yield h.ex.settle(0.3)
    # "Here" is QCursor.pos() when the menu is built (frames/clipboard.py pointer_anchor);
    # live runs never move the user's cursor, so only the paste itself is checked.
    _copies(h, before, subject)


@driver("frame_commands.paste")
def paste(h):
    subject, _p = find(h, _editable, prefer=("element",))
    yield from _copy(h, subject)
    before = set(h.canvas.elements_map)

    def answer(dialog):
        if dialog.objectName() == "framePasteDialog":
            press_ok(dialog)
            return True
        return False

    menu = _frame_menu(h, [subject])
    with answering(h, answer) as seen:
        pick(h, menu, name="frameAction_paste")
        yield h.ex.settle(0.3)
    require(any("framePasteDialog" in text for text in seen), f"Диалог вставки не появился: {seen}")
    _copies(h, before, subject)


def _arrange_members(h, count):
    members = []
    for role in ("element", "element2", "element3"):
        subject = h.subjects.get(role)
        if subject is not None and _cv_free(item_of(h, subject)):
            members.append(subject)
    for subject, _point in frames(h, _editable, exclude=tuple(members)):
        if len(members) >= count:
            break
        members.append(subject)
    if len(members) < count:
        raise ActionSkipped(f"На кадре меньше {count} рамок")
    return members[:count]


ARRANGE = {
    "left": lambda a, b: _near(b[0], a[0]),
    "right": lambda a, b: _near(b[2], a[2]),
    "top": lambda a, b: _near(b[1], a[1]),
    "bottom": lambda a, b: _near(b[3], a[3]),
    "center_x": lambda a, b: _near(b[0] + b[2], a[0] + a[2], 2.01),
    "center_y": lambda a, b: _near(b[1] + b[3], a[1] + a[3], 2.01),
    "width": lambda a, b: _near(b[2] - b[0], a[2] - a[0]),
    "height": lambda a, b: _near(b[3] - b[1], a[3] - a[1]),
    "size": lambda a, b: _near(b[2] - b[0], a[2] - a[0]) and _near(b[3] - b[1], a[3] - a[1]),
}
ARRANGE_IDS = {"left": "align_left", "right": "align_right", "top": "align_top", "bottom": "align_bottom",
               "center_x": "align_center_x", "center_y": "align_center_y", "width": "match_width",
               "height": "match_height", "size": "match_size"}


def _arrange_driver(operation):
    def drive(h):
        anchor, other = _arrange_members(h, 2)
        before = _bounds(h, other)
        require(not ARRANGE[operation](_bounds(h, anchor), before), f"Рамки уже выровнены ({operation})")
        menu = _frame_menu(h, [anchor, other], active=anchor)
        pick(h, menu, name="frameAction_" + operation)
        yield h.ex.settle(0.3)
        require(ARRANGE[operation](_bounds(h, anchor), _bounds(h, other)),
                f"{operation}: образец {_bounds(h, anchor)}, вторая {before} → {_bounds(h, other)}; {why(h)}")
    return drive


for _operation, _identity in ARRANGE_IDS.items():
    driver(f"frame_commands.{_identity}")(_arrange_driver(_operation))


def _distribute_driver(axis):
    def drive(h):
        members = _arrange_members(h, 3)
        lo, hi = (0, 2) if axis == "x" else (1, 3)
        # The command keeps the order the frames had along the axis (gaps may be negative).
        order = sorted(members, key=lambda s: _bounds(h, s)[lo])
        before = [_bounds(h, s) for s in order]
        menu = _frame_menu(h, members, active=members[0])
        pick(h, menu, name="frameAction_distribute_" + axis)
        yield h.ex.settle(0.3)
        rows = [_bounds(h, s) for s in order]
        gaps = [rows[i + 1][lo] - rows[i][hi] for i in range(len(rows) - 1)]
        require(rows != before, f"Рамки не сдвинулись; {why(h)}")
        require(_near(gaps[0], gaps[1], 1.5), f"Интервалы {gaps} не равны; {why(h)}")
    return drive


driver("frame_commands.distribute_x")(_distribute_driver("x"))
driver("frame_commands.distribute_y")(_distribute_driver("y"))


def _polygon(h):
    """Draw a four-vertex polygon with the polygon tool on the empty place (a precondition)."""
    point = h.subjects.get("empty_point")
    if point is None:
        raise ActionSkipped("На кадре нет свободного места для многоугольника")
    x, y = point
    corners = [(x, y), (x + 60, y), (x + 70, y + 40), (x, y + 45)]
    yield h.ex.wait(lambda: _map_idle(h), "Карта проекта закончила индексацию", 30)
    set_intent(h, "element")
    yield h.ex.settle(0.05)
    h.scene.tool("create_polygon")
    before = set(h.canvas.elements_map)
    with answering(h):
        for corner in corners + corners[:1]:
            h.scene.click(*corner)
        yield h.ex.wait(lambda: _new_ids(before, h.canvas.elements_map), "Многоугольник создан", 5)
    h.scene.tool("select")
    created = _new_ids(before, h.canvas.elements_map)
    subject = SelectionSubject.element(created[0])
    points = item_of(h, subject).geometry_v1.points
    require(len(points) == 4, f"У многоугольника {len(points)} вершин")
    h.rebase()
    return subject, corners


def _contour_menu(h, subject, point=None):
    _select(h, subject)
    menu = open_menu_on(h, subject, point)
    submenu(menu, "Редактировать контур")
    return menu


def _vertex_next(h):
    subject, _corners = yield from _polygon(h)
    owner = h.canvas.element_controller
    before = getattr(owner, "active_vertex_index", None)
    menu = _contour_menu(h, subject)
    pick(h, menu, name="frameAction_vertex_next")
    yield h.ex.settle(0.1)
    require(owner.active_vertex_index == ((before or 0) + 1) % 4, f"Активная вершина {before} → {owner.active_vertex_index}")


def _vertex_insert(h):
    subject, corners = yield from _polygon(h)
    (ax, ay), (bx, _) = corners[0], corners[1]
    point = ((ax + bx) / 2, ay + 3)
    require(subject in hits(h, *point), "Точка у ребра не попадает в многоугольник")
    menu = _contour_menu(h, subject, point)
    pick(h, menu, name="frameAction_vertex_insert")
    yield h.ex.settle(0.2)
    points = item_of(h, subject).geometry_v1.points
    require(len(points) == 5, f"После вставки вершин {len(points)}")
    require(any(_near(px, point[0], 1.5) and _near(py, ay, 1.5) for px, py in points),
            f"Новой вершины у {point[0], ay} нет: {points}")


def _vertex_delete(h):
    subject, _corners = yield from _polygon(h)
    menu = _contour_menu(h, subject)
    pick(h, menu, name="frameAction_vertex_delete")
    yield h.ex.settle(0.2)
    points = item_of(h, subject).geometry_v1.points
    require(len(points) == 3, f"После удаления вершин {len(points)}")


driver("frame_commands.vertex_next")(_vertex_next)
driver("frame_commands.vertex_insert")(_vertex_insert)
driver("frame_commands.vertex_delete")(_vertex_delete)


@driver("frame_commands.hide_frames")
def hide_frames(h):
    tree = _children(h)
    subject, _point = find(h, lambda value: bool(_children_shown(h, SelectionSubject.element(value.id), tree)),
                           prefer=("parent",), reason="рамки с видимыми вложенными")
    children = _children_shown(h, subject, tree)
    menu = _frame_menu(h, [subject])
    pick(h, menu, name="frameAction_hide")
    yield h.ex.settle(0.2)
    require(subject.id in h.canvas.hidden_element_ids, "Рамка не скрыта")
    hidden = [s.id for s in children if s.id in h.canvas.hidden_element_ids]
    require(not hidden, f"Скрыты и вложенные рамки (команда «без содержимого»): {hidden[:5]}")


@driver("frame_commands.relation_chain")
def relation_chain(h):
    source = h.subject("element")
    target = h.subject("element2")
    before = set(h.canvas.edges_map)
    menu = _frame_menu(h, [source])
    pick(h, menu, name="frameAction_relation_chain")
    yield h.ex.settle(0.1)
    edges = h.canvas.edge_controller
    require(edges.relation_pending, "Режим связей подряд не начался")

    def link():
        with answering(h) as seen:
            h.scene.click(*aim(h, target))
            yield h.ex.settle(0.3)
        created = _new_ids(before, h.canvas.edges_map)
        require(len(created) == 1, f"Новых связей: {len(created)}; {why(h, seen)}")
        edge = h.canvas.edges_map[created[0]]
        require((edge.source.id, edge.target.id) == (source.id, target.id), f"Связь {edge.source.id} → {edge.target.id}")
        require(edges.relation_pending, "После первой связи режим «подряд» закончился")

    def finish():
        press_key(h, Qt.Key.Key_Escape)
        yield h.ex.settle(0.1)

    yield from then(link(), finish)
    require(not edges.relation_pending, "Esc не закончил режим связей")


# --- relation menu --------------------------------------------------------------------------------
def _edge(h, predicate=None):
    from screen_selector.selector.domain.models import EdgeType

    drawn = [m.get("edge_id") for m in h.view.edge_renderer._last_drawn_markers if m.get("type") == "mid"]
    if not drawn:
        h.view.repaint()
        QApplication.processEvents()
        drawn = [m.get("edge_id") for m in h.view.edge_renderer._last_drawn_markers if m.get("type") == "mid"]
    role = h.subjects.get("edge")
    # Ordinary relations first, then hierarchy ones; the relation of the role first of all.
    order = sorted((key for key in dict.fromkeys(drawn) if key in h.canvas.edges_map),
                   key=lambda key: (key != role, h.canvas.edges_map[key].edge_type == EdgeType.HIERARCHY))
    for key in order:
        edge = h.canvas.edges_map[key]
        if predicate is not None and not predicate(edge):
            continue
        if any(end.kind.value not in {"element", "feature"} for end in (edge.source, edge.target)):
            continue
        point = edge_point(h, key)
        if point is not None:
            return key, point
    raise ActionSkipped(f"На кадре нет связи, середину которой можно щёлкнуть: отрисовано середин {len(drawn)}, "
                        f"подходящих {len(order)}")


def _edge_menu(h, edge_id, point):
    menu = right_click(h, point)
    require(h.canvas.selection_subject == SelectionSubject.edge(edge_id),
            f"Правый щелчок по связи выбрал {h.canvas.selection_subject}")
    return menu


@driver("relation_menu.move_endpoint")
def relation_move_endpoint(h):
    edge_id, point = _edge(h, lambda edge: edge.target.kind.value == "element")
    edge = h.canvas.edges_map[edge_id]
    ends = tuple(SelectionSubject(end.kind, end.id) for end in (edge.source, edge.target))
    target, target_point = find(h, exclude=ends, prefer=("element3", "element2", "element"))
    menu = _edge_menu(h, edge_id, point)
    pick(h, menu, name="frameAction_repoint_target")
    yield h.ex.settle(0.1)
    with answering(h) as seen:
        h.scene.click(*target_point)
        yield h.ex.settle(0.3)
    moved = h.canvas.edges_map.get(edge_id)
    require(moved is not None and moved.target.id == target.id,
            f"Цель связи {getattr(getattr(moved, 'target', None), 'id', None)}, ожидалась {target.id}; {why(h, seen)}")


@driver("relation_menu.type")
def relation_type(h):
    from screen_selector.selector.ui.relation_type_presenter import relation_type_label

    edge_id, point = _edge(h)
    before = h.canvas.edges_map[edge_id].edge_type
    menu = _edge_menu(h, edge_id, point)
    branch = submenu(menu, "Тип связи", prefix=False)
    options = [a for a in branch.actions() if a.isCheckable() and not a.isChecked() and a.isEnabled()]
    require(options, "В «Тип связи» нет другого типа")
    title = clean(options[0].text())  # the menu is deleted once it closes
    with answering(h) as seen:
        choose(h, menu, options[0])
        yield h.ex.settle(0.2)
    after = h.canvas.edges_map[edge_id].edge_type
    require(after != before and relation_type_label(after) == title,
            f"Тип {before} → {after}, выбран «{title}»; {why(h, seen)}")


@driver("relation_menu.description")
def relation_description(h):
    edge_id, point = _edge(h)
    text = "Test Lab: описание связи"

    def answer(dialog):
        if isinstance(dialog, QDialog) and dialog.windowTitle() == "Описание связи":
            set_text(dialog, text)
            press_ok(dialog)
            return True
        return False

    menu = _edge_menu(h, edge_id, point)
    with answering(h, answer) as seen:
        pick(h, menu, "Описание")
        yield h.ex.settle(0.2)
    require(h.canvas.edges_map[edge_id].description == text,
            f"Описание: {h.canvas.edges_map[edge_id].description!r}; {seen}")


@driver("relation_menu.delete")
def relation_delete(h):
    edge_id, point = _edge(h)
    menu = _edge_menu(h, edge_id, point)
    with answering(h) as seen:
        pick(h, menu, "Удалить связь")
        yield h.ex.settle(0.2)
    require(edge_id not in h.canvas.edges_map, f"Связь {edge_id[:8]} не удалена: {why(h, seen)}; {_locks(h)}")


# --- background -----------------------------------------------------------------------------------
def _empty_point(h):
    """A point of the image where no object is: the role, or the first free grid point."""
    point = h.subjects.get("empty_point")
    if point is not None and not hits(h, *point):
        return point
    image = h.canvas.image_source.image
    for gy in range(1, 8):
        for gx in range(1, 8):
            x, y = image.width() * gx / 8, image.height() * gy / 8
            if on_screen(h, x, y) and not hits(h, x, y):
                return x, y
    raise ActionSkipped("На кадре нет свободного места")


@driver("background_menu.palette")
def background_palette(h):
    point = _empty_point(h)
    palette = right_click(h, point)
    require(palette.objectName() == "CanvasToolPalette", f"Открылось «{palette.objectName()}», а не палитра")
    names = {a.objectName() for a in palette.actions()}
    expected = {"frameAction_paste_here", "frameAction_paste", "frameAction_restore_visibility",
                "frameAction_next_attention", "frameAction_attention"}
    require(expected <= names, f"В палитре нет команд фона: {sorted(expected - names)}")
    buttons = [(name, b) for name, b in palette.buttons.items()
               if b.isVisible() and b.isEnabled() and not b.isChecked()]
    require(buttons, "В палитре нет доступных инструментов")
    before = h.tool_state()
    name, button = buttons[0]
    clicked = []
    button.clicked.connect(lambda *_: clicked.append(name))
    rect = button.geometry().getRect()
    session = h.canvas.interaction_session
    # What the product's own guard (quick_tools.can_switch_tool) sees while the palette is open.
    guard = {"жест открыт": h.canvas.input_binding.gesture_active,
             "владелец жеста": repr(getattr(session, "gesture_lease", None)) if session is not None else None}
    h.input.click(button, button.rect().center())
    yield h.ex.settle(0.2)
    require(h.tool_state() != before,
            f"Инструмент «{name}» из палитры не выбран: {before}; кнопка {rect} нажата: {bool(clicked)}; {guard}; {why(h)}")
    from shiboken6 import isValid

    require(not isValid(palette) or not palette.isVisible(), "Палитра не закрылась после выбора")



# --- assembled frames: pieces attached to a frame image ------------------------------------------
def _pieces(h):
    return h.selector.frame_pieces_controller


def _shape(layout):
    if layout is None:
        return None
    return tuple(layout.size), tuple((p.id, p.rect.x, p.rect.y, p.rect.w, p.rect.h) for p in layout.pieces)


def _free_point(h, rect):
    """A point of an image rectangle where no frame is: a right click there opens the palette."""
    for fy in (0.5, 0.3, 0.7, 0.15, 0.85):
        for fx in (0.5, 0.3, 0.7, 0.15, 0.85):
            x, y = rect.x + rect.w * fx, rect.y + rect.h * fy
            if on_screen(h, x, y) and not hits(h, x, y):
                return x, y
    return None


def _accepted(h, index, edit):
    """The owner's own preview of a layout edit (read only), or None when it refuses it."""
    from screen_selector.selector.application.snip_placement import SnipPlacementError

    try:
        check = _pieces(h).snip.placement.check_layout_edit(index, edit)
    except (SnipPlacementError, ValueError, RuntimeError):
        return None
    # Markup on the frame follows the new image revision: the project then changes too.
    return check if check.get("markup_objects") else None


def _composite(h, plan, limit=17):
    """Show an assembled timeline frame for which ``plan(index, layout)`` finds an accepted edit."""
    import json
    from pathlib import Path

    from ._menu_support import capture

    manager = capture(h).controller.model.frame_manager
    tried = 0
    for clip in manager.get_timeline_media_clips():
        if int(clip.get("frame_count") or 0) != 1:
            continue
        source = Path(str(clip.get("source_path") or ""))
        if not source.is_absolute():
            project = Path(str(getattr(h.canvas, "current_project_file_path", "")
                               or getattr(h.selector, "current_project_path", "") or ""))
            source = (project if project.is_dir() else project.parent) / source
        note = source.with_suffix(".json")
        try:
            record = json.loads(note.read_text(encoding="utf-8")).get("frame_layout") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if not record.get("pieces"):
            continue
        index = int(clip["start_frame"])
        ref = "{}@{}:{}".format(clip["asset_id"], clip["asset_revision_id"], int(clip["source_start_frame"]))
        yield from show_frame(h, index, ref)
        layout = _pieces(h).layout
        if layout is not None and layout.pieces and _pieces(h).frame_index == index:
            found = plan(index, layout)
            if found is not None:
                return index, layout, found
        tried += 1
        if tried >= limit:
            break
    raise ActionSkipped(f"Ни на одном из {tried} сборных кадров правка не применима к кадру с разметкой")


def _layout_edit(h, before, act):
    """Run the menu command, wait for the new frame image, then check Undo/Redo of the image itself."""
    from ._menu_support import shown_ref

    ref, snip = shown_ref(h), _pieces(h).snip
    with answering(h) as seen:
        try:
            yield from act()
        except RuntimeError as error:  # keep the innermost frames: the harness keeps the outer ones
            import traceback
            raise ActionFailed(f"{error}: {traceback.format_exc()[-900:]}") from error
        yield h.ex.wait(lambda: shown_ref(h) != ref and not snip.active, "Сборный кадр перестроен", 30)
    after = _pieces(h).layout
    require(_shape(after) != _shape(before), f"Раскладка не изменилась; {why(h, seen)}")
    # The harness checks the markup; the frame image is the timeline's, so check it here too.
    h.undo()
    yield h.ex.wait(lambda: _shape(_pieces(h).layout) == _shape(before), "Отмена вернула раскладку", 15)
    h.redo()
    yield h.ex.wait(lambda: _shape(_pieces(h).layout) == _shape(after), "Повтор вернул новую раскладку", 15)
    return after


def _composite_driver(body):
    def drive(h):
        yield from then(body(h), lambda: show_main_frame(h))
    return drive


def _piece_move(h):
    from screen_selector.selector.application.frame_layout import LayoutEditError, move_piece

    def plan(index, layout):
        width, height = layout.size
        for piece in layout.pieces:
            point = _free_point(h, piece.rect)
            if point is None:
                continue
            for y in range(0, height - piece.rect.h + 1, 24):
                for x in range(0, width - piece.rect.w + 1, 24):
                    if (x, y) == (piece.rect.x, piece.rect.y):
                        continue
                    try:
                        move_piece(layout, piece.id, x, y)
                    except LayoutEditError:
                        continue
                    edit = {"kind": "move", "piece_id": piece.id, "x": x, "y": y}
                    if _accepted(h, index, edit) is not None:
                        return piece, point, (x, y)
                    break
        return None

    index, before, (piece, point, (x, y)) = yield from _composite(h, plan)
    target = (x + piece.rect.w / 2, y + piece.rect.h / 2)

    def act():
        palette = right_click(h, point)
        pick(h, palette, name="framePieceMove")
        yield h.ex.settle(0.1)
        require(_pieces(h).moving == piece.id, "Вырезка не перешла в режим перемещения")
        h.scene.move(*target)
        yield h.ex.settle(0.05)
        h.scene.click(*target)

    after = yield from _layout_edit(h, before, act)
    moved = after.piece(piece.id)
    require(moved is not None and (moved.rect.x, moved.rect.y) == (x, y),
            f"Вырезка {piece.id} в {getattr(moved, 'rect', None)}, ожидалась в {(x, y)}")


def _piece_remove(h):
    def plan(index, layout):
        for piece in layout.pieces:
            point = _free_point(h, piece.rect)
            if point is not None and _accepted(h, index, {"kind": "remove", "piece_id": piece.id}) is not None:
                return piece, point
        return None

    index, before, (piece, point) = yield from _composite(h, plan)

    def act():
        palette = right_click(h, point)
        pick(h, palette, name="framePieceRemove")
        yield h.ex.settle(0.1)

    after = yield from _layout_edit(h, before, act)
    require(after.piece(piece.id) is None, f"Вырезка {piece.id} осталась в кадре")


def _layout_whole(kind, name):
    def body(h):
        from screen_selector.selector.application.frame_layout import repack, trim

        def plan(index, layout):
            if _accepted(h, index, {"kind": kind}) is None:
                return None
            for rect in [layout.base, *(p.rect for p in layout.pieces)]:
                point = _free_point(h, rect)
                if point is not None:
                    return point
            return None

        index, before, point = yield from _composite(h, plan)

        def act():
            palette = right_click(h, point)
            pick(h, palette, name=name)
            yield h.ex.settle(0.1)

        after = yield from _layout_edit(h, before, act)
        expected = (repack if kind == "repack" else trim)(before)
        require(_shape(after) == _shape(expected), f"{kind}: {_shape(after)} вместо {_shape(expected)}")
    return body


driver("background_menu.frame_piece_move")(_composite_driver(_piece_move))
driver("background_menu.frame_piece_remove")(_composite_driver(_piece_remove))
driver("background_menu.frame_layout_repack")(_composite_driver(_layout_whole("repack", "frameLayoutRepack")))
driver("background_menu.frame_layout_trim")(_composite_driver(_layout_whole("trim", "frameLayoutTrim")))
