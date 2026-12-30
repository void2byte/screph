"""Drivers of the map surface: the project map drawn over the Canvas.

Each driver acts through the map's own widgets (switch, map menu, gear, map
bar, mini-map, frame stacks) or with mouse, wheel and keys on the map layer,
asserts what the user would see and leaves the map as it found it (see
``_map_support``).
"""

from collections import Counter, defaultdict
from time import perf_counter

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtWidgets import QApplication, QMenu

from screen_selector.selector.domain.temporal_markup import (
    TemporalElementMembership, TemporalTrack, TemporalTrackObservation,
)
from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance
from screen_selector.selector.ui.canvas.project_map.presets import PRESETS, active_preset

from ..harness import ActionFailed, ActionSkipped, require
from ._map_support import (
    LEFT, MIDDLE, click, click_layer, context_menu, describe_frames, double_click_layer, drag_layer,
    element_markers, empty_point, go_to_frame, home_close, hit_point, key, layer, map_driver, markers_of,
    menu_texts, near, neighbour_frames, neighbourhood, note, overview, owner, pick, screen_rect, settled, still,
    wheel, zoom_share,
)

NO = Qt.KeyboardModifier.NoModifier


def _kinds(m):
    return Counter(ref.kind for ref in m._rows)


def _shown_frames(m):
    current = m.owner.current
    return {ref for i, ref in enumerate(m._refs)
            if ref.kind == "frame" and ref != current and m._shown_node[i]}


def _visible_stacks(m):
    return {side for side, stack in m.stacks.items() if stack.isVisible()}


def _facts(h):
    """What the map was doing when a wait ran out."""
    m, o = layer(h), owner(h)
    return (f"статус «{_status(h)}», индекс {o.index_state}, ревизия карты {m._revision} из {o.revision}, таймер {m._timer.isActive()}, "
            f"рисований {m.renders}, карта видна {m.isVisible()}, скрыто {sorted(o.view.hidden_nodes | o.view.hidden_links)}, "
            f"на карте {dict(_kinds(m))}")


def _refreshed(h, label, predicate=lambda: True, seconds=15):
    m, o = layer(h), owner(h)
    try:
        yield h.ex.wait(lambda: o.index_state == "ready" and m._revision == o.revision and not m._timer.isActive()
                        and predicate(), label, seconds)
    except Exception as error:
        raise ActionFailed(f"{label}: не дождались; {_facts(h)}") from error


def _options(h, *path):
    return pick(h, layer(h).button, *path)


def _status(h):
    bar = h.selector.statusBar() if hasattr(h.selector, "statusBar") else None
    return bar.currentMessage() if bar is not None else ""


def _frame_target(h, single=True):
    """The largest neighbour frame the user can aim at; a single placement when there is one."""
    rows = (neighbour_frames(h, single=True) if single else []) or neighbour_frames(h)
    require(rows, "Нет соседнего кадра, в который можно попасть: " + describe_frames(h))
    return rows[0]


def _choose_placement(h):
    """A repeated frame asks which placement to open: take the first, as a user would."""
    yield h.ex.settle(0.1)
    menu = QApplication.activePopupWidget()
    if isinstance(menu, QMenu) and menu.isVisible():
        action = next((a for a in menu.actions() if a.text().startswith("К кадру")), None)
        require(action is not None, f"Меню вхождений кадра без пунктов: {menu_texts(menu)}")
        h.trigger(menu, action)
        yield h.ex.settle(0.1)


def _camera(m):
    return QPointF(m._centre), m._scale


def _same_camera(m, camera, tolerance=1e-3):
    centre, scale = camera
    return near(m._centre, centre, tolerance) and abs(m._scale - scale) <= 1e-6 * scale


def _history(m):
    return [(str(focus)[:40], free, round(centre.x(), 3), round(centre.y(), 3), round(scale, 1), widening)
            for focus, free, centre, scale, widening in m._history]


# --- switch and map menu ----------------------------------------------------------------------

@map_driver("project_map.toggle")
def toggle(h):
    m, o = layer(h), owner(h)
    scene = o.scene()
    note(h, "project_map.toggle", rows=len(m._rows), kinds=dict(_kinds(m)), links=len(m._links),
         truncated=scene.truncated, next_offset=scene.next_offset,
         sides={side: len(members) for side, members in m._sides.items()}, minimap=m.minimap_enabled)
    require(m.toggle.isVisible() and m.toggle.isChecked(), "Выключатель карты не виден или выключен")
    yield from neighbourhood(h)
    click(m.toggle)
    yield h.ex.settle(0.3)
    require(not m.enabled and not m.toggle.isChecked(), "Выключатель не выключил карту")
    require(not m.isVisible() and not m.hud.isVisible() and not _visible_stacks(m),
            "Карта, её панель или стопки остались на холсте")
    require(not m.button.isVisible() and not m.settings_button.isVisible(), "Меню и шестерёнка карты остались")
    require(m._local_state.load_project_map_enabled() is False, "Выключение карты не запомнено")
    click(m.toggle)
    yield h.ex.wait(lambda: m.enabled and m.isVisible() and bool(m.drawing.cards), "Карта вернулась вокруг изображения", 30)
    require(m.button.isVisible() and m.settings_button.isVisible(), "Меню и шестерёнка карты не вернулись")
    require(m._local_state.load_project_map_enabled() is True, "Включение карты не запомнено")


@map_driver("project_map.menu.rebuild")
def menu_rebuild(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    revision = o.revision
    _options(h, "Перестроить карту")
    require(o.index_state in ("idle", "building"), f"Карта не начала перестройку: {o.index_state}")
    yield h.ex.wait(lambda: o.index_state == "ready", "Индекс карты перестроен", 90)
    yield from _refreshed(h, "Карта показала новую сцену", lambda: bool(m._rows))
    require(o.revision != revision, "Ревизия карты не сменилась")
    yield h.ex.wait(lambda: m.isVisible() and bool(m.drawing.cards), "Перестроенная карта снова видна", 15)


@map_driver("project_map.menu.show_mode")
def menu_show_mode(h):
    m, o = layer(h), owner(h)
    h.selector.fit_zoom()
    yield h.ex.settle(0.2)
    stacks = _visible_stacks(m)
    seen = _options(h, "Показать карту")
    require(seen[0]["При отдалении"][1], "«При отдалении» не отмечено по умолчанию")
    yield h.ex.wait(lambda: o.view.display == "show" and m._free and m.isVisible() and m.hud.isVisible(),
                    "«Показать карту» открыло карту в обзоре", 10)
    seen = _options(h, "Скрыть карту")
    require(seen[0]["Показать карту"][1], "«Показать карту» не отмечено")
    yield h.ex.wait(lambda: o.view.display == "hide" and not m.isVisible() and not _visible_stacks(m)
                    and not m.hud.isVisible(), "«Скрыть карту» убрало карту и стопки", 10)
    seen = _options(h, "При отдалении")
    require(seen[0]["Скрыть карту"][1], "«Скрыть карту» не отмечено")
    yield h.ex.wait(lambda: o.view.display == "auto" and not m._free, "«При отдалении» вернуло обычный режим", 10)
    h.selector.fit_zoom()
    yield h.ex.wait(lambda: _visible_stacks(m) == stacks and not m.isVisible(),
                    "Карта при масштабе разметки снова как прежде", 10)


@map_driver("project_map.menu.objects_links")
def menu_objects_links(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    markup = {"element", "feature", "group"}
    had = sum(_kinds(m)[kind] for kind in markup)
    seen = _options(h, "Объекты", "Разметка")
    require(seen[1]["Разметка"][1], "«Разметка» не была отмечена")
    yield from _refreshed(h, "Карта без разметки", lambda: not markup & set(_kinds(m)))
    require(markup <= o.view.hidden_nodes, f"Скрытые группы: {sorted(o.view.hidden_nodes)}")
    seen = _options(h, "Объекты", "Разметка")
    require(not seen[1]["Разметка"][1], "«Разметка» осталась отмеченной после скрытия")
    yield from _refreshed(h, "Разметка вернулась на карту",
                          lambda: not markup & o.view.hidden_nodes and (not had or markup & set(_kinds(m))))
    links = Counter(link.kind for link in m._links)
    _options(h, "Связи", "Соседние кадры")
    yield from _refreshed(h, "Карта без связей соседних кадров",
                          lambda: not any(link.kind == "next_frame" for link in m._links))
    require("next_frame" in o.view.hidden_links, "Связи соседних кадров не скрыты")
    _options(h, "Связи", "Соседние кадры")
    yield from _refreshed(h, "Связи соседних кадров вернулись", lambda: "next_frame" not in o.view.hidden_links
                          and (not links["next_frame"] or any(link.kind == "next_frame" for link in m._links)))


@map_driver("project_map.menu.expand_collapse")
def menu_expand_collapse(h):
    m = layer(h)
    yield from neighbourhood(h)
    frames = _shown_frames(m)
    require(frames, "В окрестности нет соседних кадров")
    _options(h, "Свернуть ветки в стопки")
    yield h.ex.wait(lambda: m._expanded == set() and bool(_visible_stacks(m)) and not _shown_frames(m),
                    "Ветки свернулись в стопки", 10)
    _options(h, "Развернуть все ветки")
    yield h.ex.wait(lambda: m._expanded is None and _shown_frames(m) == frames and m.isVisible(),
                    "Ветки снова развернулись на карте", 10)
    yield from settled(h)
    require(not _visible_stacks(m), f"Стопки остались рядом с развёрнутыми ветками: {_visible_stacks(m)}")


def _centre_on_frame(h):
    """Node menu «В центр карты» on a neighbour frame; returns the frame."""
    m, o = layer(h), owner(h)
    ref, point = _frame_target(h, single=False)
    menu = context_menu(h, point)
    h.trigger(menu, h.find_action(menu, text="В центр карты"))
    yield from _refreshed(h, "«В центр карты» сделало кадр центром", lambda: o.view.focus == ref and m._focus == ref)
    return ref


@map_driver("project_map.menu.current_frame")
def menu_current_frame(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    yield from _centre_on_frame(h)
    require("центр:" in m.hud._place_text, f"Панель места не показала центр: {m.hud._place_text}")
    _options(h, "Вернуться к текущему кадру")
    yield from _refreshed(h, "Карта вернулась к текущему кадру", lambda: o.view.focus is None and m._focus == o.current)
    require("центр:" not in m.hud._place_text, f"Панель места: {m.hud._place_text}")


@map_driver("project_map.link_pages")
def link_pages(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    first = o.scene().next_offset
    if first is None:
        raise ActionSkipped("Связи центра карты помещаются на одну страницу")
    require(m.hud.status_button.isVisible() and m.hud.status_button.text() == "Ещё",
            f"Панель карты: «{m.hud.status.text()}» / «{m.hud.status_button.text()}»")
    rows = set(m._rows)
    click(m.hud.status_button)
    yield from _refreshed(h, "«Ещё» показала следующие связи центра", lambda: o.view.offset == first)
    require(set(m._rows) != rows, "Следующие связи показали те же узлы")
    _options(h, "Первые связи")
    yield from _refreshed(h, "«Первые связи» вернули начало", lambda: o.view.offset == 0)
    _options(h, "Следующие связи")
    yield from _refreshed(h, "«Следующие связи» из меню карты", lambda: o.view.offset == first)


@map_driver("project_map.presets")
def presets(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    titles = m._preset_titles
    for name in ("frames", "markup", "timeline", "tracking", "cv", "learning", "all"):
        pick(h, m.hud.view_button, titles[name])
        shown = PRESETS[name][0]
        yield from _refreshed(h, f"Представление «{titles[name]}»",
                              lambda: active_preset(o.view) == name and set(_kinds(m)) <= shown)
        require(m.hud.view_button.text() == titles[name], f"Кнопка представлений: {m.hud.view_button.text()}")
        require(o.view.hops == PRESETS[name][1], f"Охват {o.view.hops} не тот, что у представления")
    seen = _options(h, titles["frames"])
    yield from _refreshed(h, "Представление из меню «Карта»", lambda: active_preset(o.view) == "frames")
    require(seen[0][titles["all"]][1], "В меню «Карта» не отмечено текущее представление")


# --- the gear ---------------------------------------------------------------------------------

def _stored(h):
    return MapAppearance.from_payload(layer(h)._local_state.load_project_map_appearance())


def _persisted(h, field, value):
    yield h.ex.wait(lambda: getattr(_stored(h), field) == value,
                    f"«{field}» = {value} запомнено на этой машине", 5)


def _gear(h, close=False):
    m = layer(h)
    if close:
        yield from neighbourhood(h)
    click(m.settings_button)
    yield h.ex.wait(lambda: m.settings is not None and m.settings.isVisible(), "Шестерёнка открыла «Вид карты»", 5)
    return m.settings


def _choose(h, widget, field, value):
    m = layer(h)
    choice = getattr(m.settings, widget)
    button = choice.buttons[choice.values.index(value)]
    renders = m.renders
    click(button)
    yield h.ex.wait(lambda: getattr(m.appearance, field) == value and m.renders > renders,
                    f"«{field}» = {value} применено и карта перерисована", 5)
    require(button.isChecked(), f"Кнопка «{button.text()}» не отмечена")
    yield from _persisted(h, field, value)


def _slide(h, widget, field, direction):
    """One keyboard step of the slider in the gear; returns the new value."""
    m = layer(h)
    percent = getattr(m.settings, widget)
    slider = percent.slider
    require(slider.isVisible() and slider.isEnabled(), f"Ползунок «{field}» недоступен")
    value = (slider.value() + direction * slider.singleStep()) / 100
    renders = m.renders
    slider.setFocus(Qt.FocusReason.OtherFocusReason)
    h.input.key(slider, Qt.Key.Key_Right if direction > 0 else Qt.Key.Key_Left)
    yield h.ex.wait(lambda: abs(getattr(m.appearance, field) - value) < 1e-9 and m.renders > renders,
                    f"«{field}» = {value} применено и карта перерисована", 5)
    require(percent.value.text() == f"{round(value * 100)} %", f"Подпись ползунка: {percent.value.text()}")
    yield from _persisted(h, field, value)
    return value


def _slider_driver(field, widget, probe=None, check=None):
    def drive(h):
        m = layer(h)
        yield from _gear(h, close=True)
        slider = getattr(m.settings, widget).slider
        before = getattr(m.appearance, field)
        direction = 1 if slider.value() + slider.singleStep() <= slider.maximum() else -1
        seen = probe(h) if probe else None
        value = yield from _slide(h, widget, field, direction)
        if check:
            yield from check(h, seen)
        yield from _slide(h, widget, field, -direction)
        require(abs(getattr(m.appearance, field) - before) < 1e-9, f"«{field}» не вернулся к {before}")
        note(h, "project_map.settings." + field, value=value, restored=before)
    drive.__name__ = f"settings_{field}"
    return drive


def _choice_driver(field, widget, target, probe=None, check=None):
    def drive(h):
        m = layer(h)
        yield from _gear(h, close=True)
        before = getattr(m.appearance, field)
        choice = getattr(m.settings, widget)
        value = target if target != before else next(v for v in choice.values if v != before)
        seen = probe(h) if probe else None
        yield from _choose(h, widget, field, value)
        if check:
            yield from check(h, seen)
        yield from _choose(h, widget, field, before)
        note(h, "project_map.settings." + field, value=value, restored=before)
    drive.__name__ = f"settings_{field}"
    return drive


def _straight_links(h, _seen):
    m = layer(h)
    require(not m.settings.curvature.isEnabled(), "Изгиб дуг остался доступен у прямых связей")
    yield from settled(h)
    require(any(path.elementCount() == 2 for path, _, _ in m.drawing.groups),
            f"Ни одна связь не нарисована прямой ({len(m.drawing.groups)} связей)")


def _link_shapes(h):
    return {pair: path.controlPointRect() for path, pair, _ in layer(h).drawing.groups}


def _curvature(h, before):
    yield from settled(h)
    after = _link_shapes(h)
    require(any(pair in after and after[pair] != rect for pair, rect in before.items()),
            f"Изгиб дуг не изменил ни одной из {len(before)} связей")


def _targets(h):
    return dict(layer(h)._target)


def _relaid(h, before):
    m = layer(h)
    yield h.ex.wait(lambda: any(ref in m._target and abs(m._target[ref][0] - xy[0]) + abs(m._target[ref][1] - xy[1])
                                > 1e-3 for ref, xy in before.items()), "Раскладка карты пересчитана", 15)


def _strategy(h, before):
    m = layer(h)
    require(m.strategy == m.appearance.strategy, f"Раскладка слоя {m.strategy}")
    require(m.settings.spread.isEnabled() == (m.strategy != "strata"), "Доступность «Между узлами» не та")
    yield from _relaid(h, before)


def _deep_widths(h):
    m = layer(h)
    rects = m._geometry()[0]
    return {m._refs[i]: rects[i].width() for i, depth in enumerate(m._node_depth)
            if rects[i] is not None and depth > 0.5 and m._node_kind[i] == "frame"}


def _depth(h, before):
    m = layer(h)
    require(m.depth_mode == m.appearance.depth_mode, f"Глубина слоя {m.depth_mode}")
    yield from settled(h)
    after = _deep_widths(h)
    require(any(ref in after and after[ref] > width * 1.02 for ref, width in before.items()),
            f"Плоская карта не увеличила ни один из {len(before)} дальних кадров")


def _title_count(h):
    return len(layer(h).drawing.title_hits)


def _whole_map(h, _seen):
    """The same map whatever frame is open: no stacks, every frame of the project has its place."""
    m, o = layer(h), owner(h)
    yield h.ex.wait(lambda: m._whole and all(place is not None for place in m._target_list), "Вся карта разложена", 30)
    require(not m.settings.hops.isEnabled(), "«Шагов от центра» осталось доступно на всей карте")
    frames = {row.node.ref for row in o.whole_scene().nodes if row.node.ref.kind == "frame"}
    require(frames <= set(m._target), "На всей карте нет части кадров")


def _frame_decks(h, _seen):
    m = layer(h)
    yield h.ex.wait(lambda: m._whole and m._decks.active and bool(m._decks.members)
                    and all(place is not None for place in m._target_list), "Стопки кадров разложены", 30)
    yield from settled(h)
    require(not m.settings.strategy.isEnabled(), "Раскладка графа осталась доступна в режиме стопок")
    require(any(m._refs[frame] in m.drawing.cards for frame in m._decks.deck_of), "В стопках не видно карточек кадров")


def _titles(h, before):
    m = layer(h)
    yield from settled(h)
    prominent = {m._hover, m._selected, m._focus, m._cur}
    extra = [ref for ref in m.drawing.title_hits if ref not in prominent]
    require(not extra, f"Подписи без наведения остались у {len(extra)} узлов (было {before})")


def _opacity(h, _seen):
    m = layer(h)
    require(abs(m._alpha() - m.appearance.map_opacity) < 1e-9, f"Заметность карты {m._alpha()}")
    yield h.ex.settle(0.05)


map_driver("project_map.settings.extent")(_choice_driver("extent", "extent", "whole", check=_whole_map))
map_driver("project_map.settings.clips", extent="whole")(_choice_driver("clips", "clips", "decks", check=_frame_decks))
map_driver("project_map.settings.link_shape")(_choice_driver("link_shape", "shape", "straight", check=_straight_links))
map_driver("project_map.settings.curvature")(_slider_driver("curvature", "curvature", _link_shapes, _curvature))
map_driver("project_map.settings.link_width")(_slider_driver("link_width", "thickness"))
map_driver("project_map.settings.strategy")(_choice_driver("strategy", "strategy", "strata", _targets, _strategy))
map_driver("project_map.settings.spread")(_slider_driver("spread", "spread", _targets, _relaid))
map_driver("project_map.settings.thumb_scale")(_slider_driver("thumb_scale", "thumbs"))
map_driver("project_map.settings.titles")(_choice_driver("titles", "titles", "none", _title_count, _titles))
map_driver("project_map.settings.depth_mode")(_choice_driver("depth_mode", "depth", "flat", _deep_widths, _depth))
map_driver("project_map.settings.map_opacity")(_slider_driver("map_opacity", "opacity", check=_opacity))


def _check_driver(field, widget, effect=None):
    def drive(h):
        m = layer(h)
        yield from _gear(h, close=True)
        box = getattr(m.settings, widget)
        before = getattr(m.appearance, field)
        require(box.isChecked() == before, "Флажок не совпадает с видом карты")
        for value in (not before, before):
            renders = m.renders
            click(box)
            label = f"«{field}» = {value} применено и карта перерисована"
            try:
                yield h.ex.wait(lambda: getattr(m.appearance, field) == value and m.renders > renders, label, 5)
            except Exception as error:
                raise ActionFailed(f"{label}: не дождались; флажок {box.isChecked()} в {box.geometry().getRect()}, "
                                   f"окно {m.settings.isVisible()}, {field}={getattr(m.appearance, field)}, "
                                   f"рисований было {renders}; {_facts(h)}") from error
            require(box.isChecked() == value, "Флажок не переключился")
            if effect:
                effect(h, value)
            yield from _persisted(h, field, value)
    drive.__name__ = f"settings_{field}"
    return drive


def _signals(h, value):
    m = layer(h)
    require(m.signals_enabled == value, f"Сигналы слоя: {m.signals_enabled}")
    if not value:
        require(not m._signal_timer.isActive(), "Сигналы продолжают двигаться")
    elif m.drawing.signals:
        require(m._signal_timer.isActive(), "Сигналы не возобновились")


map_driver("project_map.settings.signals")(_check_driver("signals", "signals", _signals))
map_driver("project_map.settings.halos")(_check_driver("halos", "halos"))


def _agent_views(h, value):
    """Stacks order frames by the Canvas image history, with or without what the agent opened."""
    m = layer(h)
    history = getattr(h.selector, "canvas_image_history", None) or getattr(m._main_window, "canvas_image_history", None)
    require(history is not None, "У Canvas нет истории изображений")
    expected = {ref.id for ref in m._viewed()}
    require(expected == set(history.last_shown(include_agent=value)),
            "Порядок стопок не следует истории изображений с этим флажком")


map_driver("project_map.settings.agent_views")(_check_driver("agent_views", "agent_views", _agent_views))


def _reach_driver(name, value):
    def drive(h):
        m, o = layer(h), owner(h)
        yield from _gear(h, close=True)
        choice = getattr(m.settings, name)
        before = getattr(o.user_view, name)
        require(choice.buttons[choice.values.index(before)].isChecked(), f"«{name}» в шестерёнке не {before}")
        click(choice.buttons[choice.values.index(value)])
        if name == "hops":
            check = lambda: max((row.hops for row in m._rows.values()), default=0) <= value
        else:
            check = lambda: len(m._rows) <= value
        yield from _refreshed(h, f"Карта с «{name}» = {value}",
                              lambda: getattr(o.user_view, name) == value and check())
        require(choice.buttons[choice.values.index(value)].isChecked(), "Кнопка охвата не отмечена")
        rows = len(m._rows)
        click(choice.buttons[choice.values.index(before)])
        yield from _refreshed(h, f"«{name}» вернулся к {before}", lambda: getattr(o.user_view, name) == before)
        note(h, "project_map.settings." + name, rows_at_value=rows, rows_restored=len(m._rows))
    drive.__name__ = f"settings_{name}"
    return drive


map_driver("project_map.settings.hops")(_reach_driver("hops", 2))
map_driver("project_map.settings.limit")(_reach_driver("limit", 16))


def _drag_frame(h, size):
    """Drag a neighbour frame card by ``size`` pixels towards the pane centre.

    Returns (ref, world before, world after, delta).
    """
    m = layer(h)
    ref, point = _frame_target(h, single=False)
    middle = QPointF(m.width() / 2, m.height() / 2)
    delta = QPointF(size.x() if middle.x() >= point.x() else -size.x(),
                    size.y() if middle.y() >= point.y() else -size.y())
    before = m._pos(ref)
    scale, _ = m._camera()
    drag_layer(h, point, point + delta)
    yield h.ex.settle(0.15)
    after = m._target.get(ref)
    expected = (before[0] + delta.x() / scale, before[1] + delta.y() / scale)
    require(after is not None and abs(after[0] - expected[0]) < 1e-6 and abs(after[1] - expected[1]) < 1e-6,
            f"Узел встал в {after}, ожидалось {expected}")
    require(m._memory.get(ref) == after, "Новое место узла не запомнено")
    return ref, before, after, delta


@map_driver("project_map.settings.arrange")
def settings_arrange(h):
    m = layer(h)
    yield from neighbourhood(h)
    ref, before, dragged, _delta = yield from _drag_frame(h, QPointF(70, 50))
    yield from settled(h)
    yield from _gear(h)
    click(m.settings.arrange)
    yield h.ex.wait(lambda: m._target.get(ref) is not None
                    and abs(m._target[ref][0] - dragged[0]) + abs(m._target[ref][1] - dragged[1]) > 0.05,
                    "«Упорядочить заново» вернуло перетащенный узел в раскладку", 15)
    note(h, "project_map.settings.arrange", before=before, dragged=dragged, arranged=m._target.get(ref))


@map_driver("project_map.settings.reset")
def settings_reset(h):
    m = layer(h)
    yield from _gear(h, close=True)
    yield from _choose(h, "shape", "link_shape", "straight")
    yield from _choose(h, "depth", "depth_mode", "flat")
    renders = m.renders
    click(m.settings.reset)
    yield h.ex.wait(lambda: m.appearance == MapAppearance() and m.renders > renders,
                    "«Сбросить» вернуло вид карты по умолчанию", 5)
    panel = m.settings
    require(panel.shape.buttons[panel.shape.values.index("arcs")].isChecked()
            and panel.depth.buttons[panel.depth.values.index("perspective")].isChecked(),
            "Панель не показала значения по умолчанию")
    yield h.ex.wait(lambda: _stored(h) == MapAppearance(), "Вид по умолчанию запомнен", 5)


# --- map bar ----------------------------------------------------------------------------------

def _all_on_screen(h):
    m = layer(h)
    rects = m._geometry()[0]
    pane = QRectF(m.rect()).adjusted(-2, -2, 2, 2)
    shown = [rect for i, rect in enumerate(rects) if rect is not None and m._shown_node[i]
             and m._node_host[i] < 0]
    return bool(shown) and all(pane.contains(rect.center()) for rect in shown)


def _current_centred(h):
    m = layer(h)
    rect = screen_rect(h, owner(h).current)
    return rect is not None and near(rect.center(), QPointF(m.width() / 2, m.height() / 2), 3)


@map_driver("project_map.hud.overview")
def hud_overview(h):
    m = layer(h)
    yield from neighbourhood(h)
    require(m.hud.isVisible() and not m.hud.overview_button.isChecked(), "Панель карты не видна или обзор включён")
    click(m.hud.overview_button)
    yield h.ex.wait(lambda: m._free, "«Обзор карты» передал камеру карте", 5)
    yield from settled(h)
    require(m.hud.overview_button.isChecked(), "Кнопка обзора не отмечена")
    require(_all_on_screen(h), "Обзор показал не всю сцену")
    require("Карта проекта" in m.hud._place_text, f"Панель места: {m.hud._place_text}")
    require(m.minimap.isVisible() == m.minimap_enabled, f"Мини-карта видна={m.minimap.isVisible()}")
    click(m.hud.overview_button)
    yield from settled(h, "Камера вернулась к текущему кадру")
    require(_current_centred(h), "Повторное нажатие не привело камеру к текущему кадру")


@map_driver("project_map.hud.fit")
def hud_fit(h):
    m = layer(h)
    yield from overview(h)  # the overview button opens with the whole scene
    whole = _camera(m)
    yield from home_close(h)
    require(not _same_camera(m, whole), "«К текущему кадру» не сдвинула камеру")
    click(m.hud.fit_button)
    yield from settled(h, "«Вся сцена» долетела")
    require(_same_camera(m, whole, 1e-6), f"«Вся сцена»: камера {m._centre}, ×{m._scale:.1f}, "
                                          f"ожидалось {whole[0]}, ×{whole[1]:.1f}")
    require(_all_on_screen(h), "«Вся сцена» показала не все узлы")
    require(m.hud.back_button.isEnabled(), "«Назад» недоступна после «Вся сцена»")


@map_driver("project_map.hud.back")
def hud_back(h):
    m, o = layer(h), owner(h)
    yield from overview(h)
    yield from home_close(h)
    before = _camera(m)
    ref, point = _frame_target(h, single=False)
    menu = context_menu(h, point)
    h.trigger(menu, h.find_action(menu, text="В центр карты"))
    yield from _refreshed(h, "Кадр стал центром карты", lambda: o.view.focus == ref)
    yield from settled(h)
    require(m.hud.back_button.isEnabled(), "«Назад» недоступна после смены центра")
    history = _history(m)
    click(m.hud.back_button)
    yield from _refreshed(h, "«Назад» вернула прежний центр карты", lambda: o.view.focus is None)
    yield from settled(h, "«Назад» вернула камеру")
    require(_same_camera(m, before), f"«Назад» после «В центр карты» вернула камеру {m._centre}, ×{m._scale:.1f}, "
                                     f"а не вид перед сменой центра {before[0]}, ×{before[1]:.1f}; "
                                     f"история перед «Назад»: {history}")


@map_driver("project_map.hud.home")
def hud_home(h):
    m, o = layer(h), owner(h)
    yield from overview(h)
    point = empty_point(h)
    require(point is not None, "В обзоре нет пустого места, чтобы сдвинуть карту")
    drag_layer(h, point, point + QPointF(-160, -40))
    yield from settled(h)
    require(not _current_centred(h), "Сдвиг карты не увёл текущий кадр из центра")
    click(m.hud.home_button)
    yield from settled(h, "«К текущему кадру» долетела")
    require(_current_centred(h), "Текущий кадр не в центре карты")
    rect = screen_rect(h, o.current)
    expected = h.view.base_image.width() * m._handoff_scale()
    require(rect.width() >= expected - 1, f"Кадр шириной {rect.width():.0f} px, ожидалось от {expected:.0f}")


@map_driver("project_map.hud.collapse")
def hud_collapse(h):
    m = layer(h)
    yield from neighbourhood(h)
    require(m.hud.collapse_button.isVisible(), "Кнопки «Свернуть ветки» нет при развёрнутых ветках")
    click(m.hud.collapse_button)
    yield h.ex.wait(lambda: m._expanded == set() and bool(_visible_stacks(m)) and not _shown_frames(m),
                    "Ветки сложились в стопки", 10)
    require(not m.hud.collapse_button.isVisible(), "Кнопка «Свернуть ветки» осталась")


@map_driver("project_map.hud.minimap")
def hud_minimap(h):
    m = layer(h)
    yield from overview(h)
    yield from home_close(h)
    require(m.minimap.isVisible(), f"Мини-карта не видна (включена: {m.minimap_enabled})")
    scale, offset = m.minimap._transform()
    world = max((QPointF(*m._target[ref]) for ref in m._rows if ref in m._target and ref not in m._hosts),
                key=lambda point: (point - m._centre).manhattanLength())
    point = (offset + world * scale).toPoint()
    require(m.minimap.rect().contains(point), "Дальний узел вне мини-карты")
    h.input.click(m.minimap, point, LEFT, NO)
    yield h.ex.settle(0.15)
    expected = m._bounded_centre((QPointF(point) - offset) / scale)
    require(near(m._centre, expected, 1e-6), f"Камера в {m._centre}, ожидалось {expected}")


# --- frame stacks -----------------------------------------------------------------------------

@map_driver("project_map.stacks")
def stacks(h):
    m, o = layer(h), owner(h)
    yield from zoom_share(h, 0.72)
    yield h.ex.wait(lambda: bool(_visible_stacks(m)) and not m.isVisible(),
                    "Стопки соседних кадров стоят у изображения", 10)
    side = sorted(_visible_stacks(m))[0]
    stack = m.stacks[side]
    members = set(m._sides.get(side, ()))
    h.input.click(stack, stack.rect().center(), LEFT, NO)
    yield h.ex.wait(lambda: stack.fanned and bool(stack._cells), "Нажатие раскрыло стопку веером", 5)
    yield h.ex.settle(0.5)  # the fan blooms for 420 ms
    expand = next(rect for rect, target in stack._cells if isinstance(target, str))
    h.input.click(stack, expand.center().toPoint(), LEFT, NO)
    yield h.ex.wait(lambda: side in m._open_sides() and m.isVisible(), "«Развернуть ветку» показала ветку на карте", 10)
    yield from settled(h)
    require(members <= _shown_frames(m), "Кадры ветки не показаны на карте")
    require(not stack.isVisible(), "Стопка развёрнутой ветки осталась")
    yield from zoom_share(h, 0.72)
    yield h.ex.wait(lambda: stack.isVisible() and not stack.fanned, "При масштабе разметки ветка снова стопка", 10)
    h.input.click(stack, stack.rect().center(), LEFT, NO)
    yield h.ex.wait(lambda: stack.fanned, "Стопка раскрылась снова", 5)
    yield h.ex.settle(0.5)
    cell, target = next((rect, t) for rect, t in stack._cells if not isinstance(t, str))
    h.input.click(stack, cell.center().toPoint(), LEFT, NO)
    yield from _choose_placement(h)
    yield h.ex.wait(lambda: o.current == target, "Превью в стопке открыло кадр", 30)


# --- mouse, wheel and keys on the map ---------------------------------------------------------

@map_driver("project_map.node_click.frame")
def node_click_frame(h):
    o = owner(h)
    yield from neighbourhood(h)
    target, point = _frame_target(h)
    click_layer(h, point)
    yield from _choose_placement(h)
    yield h.ex.wait(lambda: o.current == target, "Щелчок по кадру открыл его на холсте", 30)


@map_driver("project_map.node_click.element")
def node_click_element(h):
    m = layer(h)
    yield from overview(h)
    yield from home_close(h)
    markers = element_markers(h)
    require(markers, "На карте нет элементов текущего кадра, по которым можно щёлкнуть")
    shown = h.canvas.image_source.context.source_image_sha256.removeprefix("sha256:")

    def bound(ref):
        properties = h.canvas.elements_map[ref.id].properties or {}
        return str(properties.get("geometry_source_sha256") or "").removeprefix("sha256:") == shown

    matching = [row for row in markers if bound(row[0])]
    note(h, "project_map.node_click.element", markers=len(markers), bound_to_shown_identity=len(matching))
    ref, point = (matching or markers)[0]
    click_layer(h, point)
    yield h.ex.wait(lambda: h.canvas.selection_subject.id == ref.id or not m._free, "Щелчок по элементу на карте", 5)
    yield h.ex.settle(0.2)
    require(h.canvas.selection_subject.id == ref.id,
            f"Щелчок по элементу {ref.id} выбрал {h.canvas.selection_subject}; карта: обзор={m._free}, "
            f"выбран на карте={m._selected}, статус «{_status(h)}»; элементов кадра с отпечатком "
            f"показанного изображения: {len(matching)} из {len(markers)}")
    require(not m._free, "После выбора элемента камера не вернулась к холсту")


def _fitted_for_markup(h, label, before_size):
    """«Open for markup»: the newly opened frame fills the pane and the map has gone."""
    m = layer(h)
    yield h.ex.settle(1.5)
    image = h.view.base_image
    size = (image.width(), image.height()) if image is not None else None
    require(not m._free and m._share() > 0.62 and not m.isVisible(),
            f"{label}: кадр не вписан для разметки — доля изображения {m._share():.2f}, "
            f"масштаб {h.view.scale_factor:.3f}, кадр {size}, прежний кадр {before_size}, карта видна={m.isVisible()}")


@map_driver("project_map.node_open_frame")
def node_open_frame(h):
    o = owner(h)
    yield from neighbourhood(h)
    target, point = _frame_target(h)
    image = h.view.base_image
    before = (image.width(), image.height())
    double_click_layer(h, point)
    yield from _choose_placement(h)
    yield h.ex.wait(lambda: o.current == target, "Двойной щелчок открыл кадр", 30)
    yield from _fitted_for_markup(h, "Двойной щелчок", before)


@map_driver("project_map.node_drag")
def node_drag(h):
    m = layer(h)
    yield from neighbourhood(h)
    ref, before, _moved, shift = yield from _drag_frame(h, QPointF(60, 40))
    yield from settled(h)
    point = hit_point(h, ref, QRectF(h.view.geometry()))
    require(point is not None, "Перетащенный узел нельзя взять снова: " + describe_frames(h))
    drag_layer(h, point, point - shift)
    yield h.ex.settle(0.15)
    back = m._target.get(ref)
    require(back is not None and abs(back[0] - before[0]) < 1e-6 and abs(back[1] - before[1]) < 1e-6,
            f"Обратное перетаскивание вернуло узел в {back}, а не в {before}")


@map_driver("project_map.pan")
def pan(h):
    m = layer(h)
    yield from overview(h)
    yield from home_close(h)
    point = empty_point(h)
    require(point is not None, "На карте нет пустого места для сдвига")
    centre, scale = QPointF(m._centre), m._scale
    shift = QPointF(-80, -50)
    drag_layer(h, point, point + shift)
    yield h.ex.settle(0.1)
    expected = m._bounded_centre(centre - shift / scale)
    require(near(m._centre, expected, 1e-6) and not near(m._centre, centre, 1e-6),
            f"Сдвиг карты: центр {m._centre}, ожидалось {expected}")
    centre = QPointF(m._centre)
    point = empty_point(h) or QPointF(m.width() / 2, m.height() / 2)
    drag_layer(h, point, point - shift, button=MIDDLE)
    yield h.ex.settle(0.1)
    require(not near(m._centre, centre, 1e-6), "Средняя кнопка не сдвинула карту")


@map_driver("project_map.wheel")
def map_wheel(h):
    m, o = layer(h), owner(h)
    h.selector.fit_zoom()
    yield h.ex.settle(0.3)
    centre = QPointF(h.view.rect().center())
    notches, waits = 0, []
    for notches in range(1, 7):
        wheel(h.view, centre, -120)
        started = perf_counter()
        yield h.ex.wait(lambda: still(h), "Шаг колеса закончился", 60)   # the first one also draws the map
        waits.append(round(perf_counter() - started, 1))
        if m._free:
            break
    require(m._free, "Колесо назад не открыло обзор карты")
    yield from settled(h)
    scale = m._scale
    wheel(m, QPointF(m.width() / 2, m.height() / 2), -120)
    yield h.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса в обзоре закончился", 5)
    require(m._scale < scale, f"Колесо в обзоре не отдалило карту: {scale} → {m._scale}")
    yield from settled(h)
    rows = neighbour_frames(h)
    require(rows, "В обзоре нет соседнего кадра: " + describe_frames(h))
    middle = QPointF(m.width() / 2, m.height() / 2)
    target = min(rows, key=lambda row: (row[1] - middle).manhattanLength())[0]
    for _ in range(16):
        if o.current == target:
            break
        card = screen_rect(h, target)
        require(card is not None, "Кадр-цель пропал с карты")
        wheel(m, card.center(), 120)
        yield h.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса к кадру закончился", 5)
        yield h.ex.settle(0.05)
    yield h.ex.wait(lambda: o.current == target, "Колесо вошло в соседний кадр", 30)
    yield h.ex.wait(lambda: not m._free, "Камера вернулась к холсту с новым кадром", 30)
    note(h, "project_map.wheel", notches_to_overview=notches, notch_seconds=waits)


@map_driver("project_map.keys")
def keys(h):
    m, o = layer(h), owner(h)
    yield from overview(h)
    note(h, "project_map.keys", focused=m.hasFocus())
    yield from home_close(h)
    key(h, Qt.Key.Key_F)
    yield from settled(h, "F показала всю сцену")
    require(_all_on_screen(h), "F показала не всю сцену")
    selected = []
    for arrow in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left):
        key(h, arrow)
        yield from settled(h)
        selected.append(m._selected)
    require(selected[0] is not None and len(set(selected)) > 1, f"Стрелки выбрали {selected}")
    chosen = m._selected
    key(h, Qt.Key.Key_Space)
    yield from _refreshed(h, "Пробел сделал выбранный узел центром", lambda: o.view.focus == chosen)
    yield from settled(h)
    key(h, Qt.Key.Key_Backspace)
    yield from _refreshed(h, "Backspace вернул прежний центр", lambda: o.view.focus is None)
    yield from settled(h)  # the scene of the previous centre is laid out before Home aims at the frame
    key(h, Qt.Key.Key_Home)
    yield from settled(h, "Home долетела до текущего кадра")
    require(_current_centred(h), "Home не привела к текущему кадру")
    key(h, Qt.Key.Key_Escape)
    yield h.ex.wait(lambda: not m._free, "Esc вернул камеру холсту", 5)
    # Enter on a selected neighbour frame opens it, as a click would. Arrows step to the
    # nearest node in their direction, markup of the current frame included: steer them.
    yield from overview(h)
    target, _point = _frame_target(h)
    steps = []
    axes = [(Qt.Key.Key_Right, Qt.Key.Key_Left), (Qt.Key.Key_Down, Qt.Key.Key_Up)]
    for _ in range(40):
        if m._selected == target:
            break
        here = m._selected
        origin = (m.drawing.markers.get(here) or (m.drawing.cards[here].center() if here in m.drawing.cards else None)
                  or QPointF(m.width() / 2, m.height() / 2))
        goal = m.drawing.cards[target].center() if target in m.drawing.cards else screen_rect(h, target).center()
        delta = goal - origin
        order = [0, 1] if abs(delta.x()) >= abs(delta.y()) else [1, 0]
        if steps and steps[-1][1] == here:
            order.reverse()  # the last press did not move the selection: try the other axis
        axis = order[0]
        arrow = axes[axis][0] if (delta.x() if axis == 0 else delta.y()) > 0 else axes[axis][1]
        key(h, arrow)
        yield h.ex.settle(0.03)
        steps.append((arrow, here))
    note(h, "project_map.keys", arrow_steps=len(steps))
    require(m._selected == target, f"Стрелки за {len(steps)} нажатий не дошли до кадра {target.id[-6:]}: "
                                   f"выбран {m._selected}")
    yield from settled(h)
    key(h, Qt.Key.Key_Return)
    yield h.ex.wait(lambda: o.current == target, "Enter открыл выбранный кадр", 30)
    yield h.ex.wait(lambda: not m._free, "Камера вернулась к холсту с новым кадром", 30)
    # − and + in the overview of the whole scene: one step out, one step back in.
    yield from go_to_frame(h, h.ex.final_evidence["frame"]["index"], h.ex.final_evidence["frame"]["frame_ref"])
    yield from overview(h)
    key(h, Qt.Key.Key_F)
    yield from settled(h)
    whole = m._scale
    key(h, Qt.Key.Key_Minus)
    yield h.ex.settle(0.05)
    expected = max(whole * 0.8, min(m._min_free_scale(), whole))
    require(m._free and abs(m._scale - expected) < 1e-6 * whole,
            f"− дал ×{m._scale:.1f} от ×{whole:.1f}, ожидалось ×{expected:.1f}")
    key(h, Qt.Key.Key_Plus)
    yield h.ex.settle(0.05)
    require(m._free and abs(m._scale - expected * 1.25) < 1e-6 * whole,
            f"+ дал ×{m._scale:.1f} от ×{expected:.1f}")


@map_driver("project_map.node_menu")
def node_menu(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    ref, point = _frame_target(h, single=False)
    menu = context_menu(h, point)
    texts = menu_texts(menu)
    for text in ("В центр карты", "Открыть для разметки", "Свернуть ветку в стопку"):
        require(text in texts, f"В меню кадра нет «{text}»: {texts}")
    require(any(text.startswith("К кадру") for text in texts), f"В меню кадра нет вхождений: {texts}")
    h.trigger(menu, h.find_action(menu, text="В центр карты"))
    yield from _refreshed(h, "«В центр карты» сделало кадр центром", lambda: o.view.focus == ref and m._focus == ref)
    _options(h, "Вернуться к текущему кадру")
    yield from _refreshed(h, "Центр вернулся к текущему кадру", lambda: o.view.focus is None)
    yield from settled(h)
    ref, point = _frame_target(h, single=False)
    side = m._side_of.get(ref)
    menu = context_menu(h, point)
    h.trigger(menu, h.find_action(menu, text="Свернуть ветку в стопку"))
    yield h.ex.wait(lambda: side not in m._open_sides() and m.stacks[side].isVisible(),
                    "«Свернуть ветку в стопку» сложило ветку", 10)
    _options(h, "Развернуть все ветки")
    yield from settled(h)
    ref, point = _frame_target(h)
    image = h.view.base_image
    before = (image.width(), image.height())
    menu = context_menu(h, point)
    h.trigger(menu, h.find_action(menu, text="Открыть для разметки"))
    yield from _choose_placement(h)
    yield h.ex.wait(lambda: o.current == ref, "«Открыть для разметки» открыло кадр", 30)
    yield from _fitted_for_markup(h, "«Открыть для разметки»", before)
    note(h, "project_map.node_menu", items=texts)


@map_driver("project_map.link_drag")
def link_drag(h):
    yield from overview(h)
    yield from home_close(h)
    markers = element_markers(h)
    require(len(markers) >= 2, f"На карте меньше двух элементов текущего кадра ({len(markers)})")
    linked = {frozenset((str(getattr(e.source, "id", "")), str(getattr(e.target, "id", ""))))
              for e in h.canvas.edges_map.values()}
    pair = None
    for i, (first, start) in enumerate(markers):
        for second, end in markers[i + 1:]:
            if frozenset((first.id, second.id)) not in linked and (start - end).manhattanLength() > 30:
                pair = (first, start, second, end)
                break
        if pair:
            break
    require(pair is not None, "Нет двух несвязанных элементов на карте")
    first, start, second, end = pair
    count = len(h.canvas.edges_map)
    with h.answer_dialogs():
        drag_layer(h, start, end, steps=10)
        yield h.ex.wait(lambda: len(h.canvas.edges_map) > count, "Перетаскивание создало связь", 10)
    created = [e for e in h.canvas.edges_map.values()
               if {str(getattr(e.source, "id", "")), str(getattr(e.target, "id", ""))} == {first.id, second.id}]
    require(created, "Новая связь соединяет не те элементы")
    note(h, "project_map.link_drag", source=first.id, target=second.id)


# --- track membership -------------------------------------------------------------------------

TRACK_ID = "test-lab-map-track"


def _membership_frames(h):
    """Timeline frames with a few elements (the scene of 80 objects keeps the observation).

    Yields (index, frame ref, elements, targets): targets are elements that overlap no
    other element, so the map's hit test reaches them; frames with wider markup first.
    """
    from ...journeys.canvas_project_actions import _frame_index

    canvas = h.canvas
    manager = h.selector.screen_capture_widget.controller.model.frame_manager
    by_frame = defaultdict(list)
    for identity, item in canvas.elements_map.items():
        ref = str((item.properties or {}).get("geometry_source_frame_ref") or "")
        if ref and identity not in canvas.hidden_element_ids:
            by_frame[ref].append(item)

    def rect(item):
        return QRectF(item.x1, item.y1, item.x2 - item.x1, item.y2 - item.y1)

    rows = []
    for ref, items in by_frame.items():
        if not 2 <= len(items) <= 12:
            continue
        targets = [item for item in items if item.x2 - item.x1 >= 40 and item.y2 - item.y1 >= 24
                   and not any(other is not item and rect(other).intersects(rect(item)) for other in items)]
        if targets:
            rows.append((-max(item.x2 for item in items), ref, items, targets))
    rows.sort(key=lambda row: (row[0], row[1]))
    found = 0
    for _extent, ref, items, targets in rows:
        index = _frame_index(manager, ref)
        if index is not None:
            yield index, ref, items, targets
            found += 1
            if found == 6:
                return
    if not found:
        raise ActionSkipped("В проекте нет кадра таймлайна с 2–12 непересекающимися элементами для трека")


def _free_box(image_size, items, target, size=28):
    """A square of the frame for the observation: clear of the target element, of others if possible."""
    width, height = image_size
    rects = [QRectF(i.x1, i.y1, i.x2 - i.x1, i.y2 - i.y1) for i in items]
    goal = QRectF(target.x1, target.y1, target.x2 - target.x1, target.y2 - target.y1).adjusted(-16, -16, 16, 16)
    best = None
    step = size / 2
    y = step
    while y + size < height - step:
        x = step
        while x + size < width - step:
            box = QRectF(x, y, size, size)
            if not box.intersects(goal):
                crowd = sum(box.adjusted(-8, -8, 8, 8).intersects(rect) for rect in rects)
                if best is None or crowd < best[0]:
                    best = (crowd, box)
                if crowd == 0:
                    return box.x(), box.y(), box.width(), box.height()
            x += step
        y += step
    return None if best is None else (best[1].x(), best[1].y(), best[1].width(), best[1].height())


def _track_fixture(h, confirmed=False):
    """Precondition: a track with one observation on a frame with few elements (domain API).

    Returns (observation ref, element ref, element). The map shows the observation
    in its frame; ``h.rebase()`` makes the membership change the action under test.
    """
    from screen_selector.selector.application.canvas.project_map.model import Ref

    o = owner(h)
    chosen = None
    for index, frame, items, targets in _membership_frames(h):
        yield from go_to_frame(h, index, frame, "Открыт кадр для проверки участия в треке")
        image = h.canvas.image_source.image
        element = max(targets, key=lambda item: (item.x2 - item.x1) * (item.y2 - item.y1))
        box = _free_box((image.width(), image.height()), items, element)
        if box is not None:
            chosen = (index, element, box)
            break
    require(chosen is not None, "Ни на одном из кадров с треком нет места для отдельного наблюдения")
    index, element, box = chosen
    service = h.selector.temporal_markup_service_provider()
    source = o.frames.timeline_mapping_service().resolve_placement(index).source_frame_ref
    track = TemporalTrack(TRACK_ID, "Test Lab map track", (TemporalTrackObservation(source, box),))
    service.apply_track(track, expected_revision=service.snapshot().revision)
    if confirmed:
        service.confirm_element_membership(TRACK_ID, source, element_id=element.id, element_uuid=element.uuid_val,
                                           expected_revision=service.snapshot().revision)
    h.rebase()
    yield from _ready_again(h)
    observation = next((ref for ref in layer(h)._rows if ref.kind == "observation"), None)
    require(observation is not None, f"Наблюдение трека не попало на карту: {dict(_kinds(layer(h)))}")
    return observation, Ref("element", element.id), element


def _ready_again(h):
    m, o = layer(h), owner(h)

    def done():
        if o.index_state == "idle":
            o.scene()
            return False
        return o.index_state == "ready" and m._revision == o.revision and bool(m._rows) and not m._timer.isActive()

    yield h.ex.wait(done, "Карта перестроена с треком", 60)


def _membership(h):
    rows = [track for track in h.selector.temporal_markup_service_provider().snapshot().tracks
            if track.track_id == TRACK_ID]
    return rows[0].observations[0].element_membership if rows else "no-track"


@map_driver("project_map.membership.confirm")
def membership_confirm(h):
    observation, element, item = yield from _track_fixture(h)
    yield from overview(h)
    yield from home_close(h)
    current = owner(h).current
    start = dict(markers_of(h, "observation", current)).get(observation)
    end = dict(markers_of(h, "element", current)).get(element)
    require(start is not None and end is not None, f"На карте не найдены наблюдение ({start}) или элемент ({end})")
    drag_layer(h, start, end, steps=10)
    yield h.ex.wait(lambda: _membership(h) == TemporalElementMembership(item.id, item.uuid_val),
                    "Перетаскивание наблюдения на элемент подтвердило участие", 10)


@map_driver("project_map.membership.remove")
def membership_remove(h):
    observation, _element, _item = yield from _track_fixture(h, confirmed=True)
    yield from overview(h)
    yield from home_close(h)
    point = hit_point(h, observation)
    require(point is not None, "Наблюдение на карте закрыто другими узлами")
    menu = context_menu(h, point)
    h.trigger(menu, h.find_action(menu, text="Снять подтверждение элемента"))
    yield h.ex.wait(lambda: _membership(h) is None, "«Снять подтверждение элемента» убрало участие", 10)
