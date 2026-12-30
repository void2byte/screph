"""Drivers of the whole map: it must stay as it is whatever frame is open and wherever the camera looks.

The map of the whole project is what the program shows by default. A person keeps
their bearings on it by the places of its nodes, so every driver remembers the
places first and compares them after each step a person takes. Only a change of
the project or of its filters, or a dragged node, may arrange the map again.
Pictures of the window are saved next to the report.
"""

from math import hypot

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage

from ..harness import require
from ._map_support import (
    click, click_layer, drag_layer, frame_ref, go_to_frame, home_close, key, layer, map_driver, near,
    neighbour_frames, neighbourhood, note, overview, owner, pick, screen_rect, settled, still, wheel,
)


def _places(h) -> dict:
    """Where the nodes stand on the map. Markup stands inside its frame and is not counted."""
    m = layer(h)
    return {ref: place for ref, place in m._target.items() if ref not in m._hosts}


def _moved(before, now) -> list:
    return [ref for ref, place in before.items()
            if ref in now and hypot(place[0] - now[ref][0], place[1] - now[ref][1]) > 1e-6]


def _shot(h, name):
    folder = h.ex.output / "whole_map"
    folder.mkdir(exist_ok=True)
    h.selector.grab().save(str(folder / f"{name}.png"))


def _look(h) -> QImage:
    return layer(h).parentWidget().grab().toImage().convertToFormat(QImage.Format.Format_RGB32)


def _difference(a: QImage, b: QImage) -> float:
    """Share of the points of a sparse grid that look different."""
    if a.size() != b.size():
        return 1.0
    points = [(x, y) for y in range(2, a.height(), 7) for x in range(2, a.width(), 7)]
    changed = sum(max(abs(p.red() - q.red()), abs(p.green() - q.green()), abs(p.blue() - q.blue())) > 24
                  for p, q in ((a.pixelColor(x, y), b.pixelColor(x, y)) for x, y in points))
    return changed / max(1, len(points))


def _same_map(h, before, step, *, whole=True):
    m, now = layer(h), _places(h)
    require(m._whole, f"{step}: вместо всей карты показана часть")
    lost, moved = [ref for ref in before if ref not in now], _moved(before, now)
    require(not lost, f"{step}: с карты пропало узлов: {len(lost)}, например {lost[:2]}")
    require(not moved, f"{step}: сдвинулось узлов: {len(moved)} из {len(before)}, дальше всего на "
                       f"{max((hypot(before[r][0] - now[r][0], before[r][1] - now[r][1]) for r in moved), default=0):.4f} "
                       f"ширины кадра, например {moved[:2]}")
    require(not any(stack.isVisible() for stack in m.stacks.values()), f"{step}: у края появилась стопка ветки")
    require(not m._paint_errors, f"{step}: ошибка рисования карты {m._paint_errors}")


def whole_driver(*identities):
    return map_driver(*identities, extent="whole")


def _laid_out(h, seconds=60):
    m, o = layer(h), owner(h)
    yield h.ex.wait(lambda: m._whole and o.index_state == "ready" and m._revision == o.revision
                    and not m._timer.isActive() and bool(m._target_list)
                    and all(place is not None for place in m._target_list), "Вся карта разложена", seconds)
    yield from settled(h)


def _wheel_out(h, before, step):
    """Turn the wheel back over the open image until the map takes the camera."""
    m = layer(h)
    shares = []
    for _ in range(14):
        wheel(h.view, QPointF(h.view.rect().center()), -120)
        yield h.ex.wait(lambda: still(h), "Шаг колеса закончился", 10)
        shares.append(round(m._share(), 3))
        if m._fade() > 0.0:
            _same_map(h, before, f"{step}, доля изображения {shares[-1]}")
        if m._free:
            return shares
    require(False, f"Колесо назад не открыло обзор карты: {shares}")


def _neighbour(h, single=False):
    """A frame beside the open one. Its places are far apart, so the camera steps back until one is in sight."""
    m = layer(h)
    for _ in range(6):
        rows = neighbour_frames(h, single=single)
        if rows:
            return rows[0]
        wheel(m, QPointF(m.width() / 2, m.height() / 2), -120)
        yield h.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса в обзоре закончился", 10)
        yield from settled(h)
    require(False, "Рядом с открытым кадром нет другого кадра")


@whole_driver("project_map.whole.zoom")
def zoom(h):
    m, o = layer(h), owner(h)
    yield from neighbourhood(h)
    yield from _laid_out(h)
    before, view, current = _places(h), o.view, o.current
    frames = {row.node.ref for row in o.whole_scene().nodes if row.node.ref.kind == "frame"}
    require(frames <= set(before), f"На карте нет кадров: {len(frames - set(before))}")
    h.selector.fit_zoom()
    yield h.ex.settle(0.3)
    _shot(h, "zoom-1-frame")
    shares = yield from _wheel_out(h, before, "Отдаление от кадра")
    yield from settled(h)
    _shot(h, "zoom-2-map-opens")
    scales, middle = [m._scale], QPointF(m.width() / 2, m.height() / 2)
    for _ in range(24):
        wheel(m, middle, -120)
        yield h.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса в обзоре закончился", 10)
        _same_map(h, before, "Отдаление обзора")
        if abs(m._scale - scales[-1]) < 1e-9:
            break
        scales.append(m._scale)
    yield from settled(h)
    _shot(h, "zoom-3-whole-project")
    for _ in range(30):
        if not m._free:
            break
        card = screen_rect(h, current)
        require(card is not None, "Открытый кадр пропал с карты")
        wheel(m, card.center(), 120)
        yield h.ex.wait(lambda: not m._free or not m._free_wheel.running, "Шаг колеса к кадру закончился", 10)
        _same_map(h, before, "Приближение к кадру")
    require(not m._free, "Приближение к открытому кадру не вернуло камеру холсту")
    require(o.current == current, f"Приближение открыло другой кадр: {o.current}")
    require(o.view == view, f"Масштаб изменил вид карты: {view} → {o.view}")
    _shot(h, "zoom-4-back-in-frame")
    note(h, "project_map.whole.zoom", nodes=len(before), frames=len(frames), shares=shares,
         scales=[round(value, 1) for value in scales], layout_ms=round(m.layout_ms), render_ms=round(m.render_ms))


@whole_driver("project_map.whole.frames")
def frames(h):
    m, o = layer(h), owner(h)
    index, ref = h.ex.final_evidence["frame"]["index"], h.ex.final_evidence["frame"]["frame_ref"]
    yield from overview(h)
    yield from _laid_out(h)
    before = _places(h)
    yield from home_close(h)
    target, point = yield from _neighbour(h, single=True)
    click_layer(h, point)
    yield h.ex.wait(lambda: o.current == target, "Щелчок открыл кадр на холсте", 30)
    yield h.ex.wait(lambda: not m._opening(), "Кадр встал на холст", 30)
    yield h.ex.settle(0.5)
    _same_map(h, before, "Переход щелчком по кадру")
    h.selector.fit_zoom()
    yield h.ex.settle(0.3)
    yield from _wheel_out(h, before, "Отдаление от другого кадра")
    yield from _laid_out(h)
    _same_map(h, before, "Обзор после другого кадра")
    _shot(h, "frames-1-after-click")
    # The timeline with the map around the image, then with the overview open.
    capture, seen = h.selector.screen_capture_widget, []
    for position in (index + 1, index + 7, max(0, index - 11)):
        yield from neighbourhood(h)
        earlier = frame_ref(h)
        capture.go_to_frame(position)
        yield h.ex.wait(lambda: frame_ref(h) != earlier, f"Кадр {position} открыт с таймлайна", 30)
        yield from neighbourhood(h)   # a wide frame at the zoom of the previous one hides the map
        yield from _laid_out(h)
        _same_map(h, before, f"Кадр {position} с таймлайна")
        seen.append(position)
    _shot(h, "frames-2-from-timeline")
    yield from go_to_frame(h, index, ref)
    yield from neighbourhood(h)
    yield from _laid_out(h)
    _same_map(h, before, "Возврат к первому кадру")
    note(h, "project_map.whole.frames", clicked=str(target)[:80], timeline=seen, added=len(set(_places(h)) - set(before)))


@whole_driver("project_map.whole.pan")
def pan(h):
    """What comes from behind the edge is already there, and what is in sight does not change."""
    m = layer(h)
    yield from overview(h)
    yield from _laid_out(h)
    before, rows, limits = _places(h), [], []
    yield from home_close(h)
    middle = QPointF(m.width() / 2, m.height() / 2)
    for step, notches, shot in (("вблизи", 0, "near"), ("на среднем масштабе", 2, "middle"), ("издалека", 3, "far")):
        for _ in range(notches):
            wheel(m, middle, -120)
            yield h.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса в обзоре закончился", 10)
        yield h.ex.settle(1.5)   # pictures of this zoom are read
        for number, (dx, dy) in enumerate(((-420, 0), (-420, 0), (0, -260), (420, 120), (420, 140))):
            centre, renders = QPointF(m._centre), m.renders
            # At the widest zoom two drags can exceed the width of the project.
            # Check the exact stop at the boundary and still test a real drag back.
            bounds = m._scene_bounds()
            for delta in (QPointF(dx, dy), QPointF(-dx, -dy)):
                start = middle - delta / 2
                drag_layer(h, start, start + delta, button=Qt.MouseButton.MiddleButton)
                goal = centre - delta / m._scale
                expected = QPointF(min(bounds.right(), max(bounds.left(), goal.x())),
                                   min(bounds.bottom(), max(bounds.top(), goal.y())))
                require(near(m._centre, expected, 1e-6),
                        f"Сдвиг {step} из {centre} на {delta}: ожидался центр {expected}, получен {m._centre}")
                if not near(m._centre, centre, 1e-6):
                    break
                limits.append((step, number, round(m._scale, 2), round(bounds.width() * m._scale)))
            require(not near(m._centre, centre, 1e-6), f"Сдвиг {step} не двигает карту")
            at_once = _look(h)
            _same_map(h, before, f"Сдвиг {step}")
            yield h.ex.settle(0.8)
            _same_map(h, before, f"После сдвига {step}")
            rows.append((step, round(_difference(at_once, _look(h)), 4), m.renders - renders))
            if number == 1:
                _shot(h, f"pan-{shot}")
    note(h, "project_map.whole.pan", changed_after_the_drag=rows, edge_stops=limits, render_ms=round(m.render_ms))
    late = [row for row in rows if row[1] > 0.03]
    require(not late, f"После сдвига карта ещё менялась (доля точек): {late}")


@whole_driver("project_map.whole.node_drag")
def node_drag(h):
    m = layer(h)
    yield from overview(h)
    yield from _laid_out(h)
    yield from _gear_arrange(h)   # frames opened earlier stand where there was room for them
    yield from _laid_out(h)
    yield from home_close(h)
    before = _places(h)
    ref, point = yield from _neighbour(h)
    shift = QPointF(70, 50)
    drag_layer(h, point, point + shift)
    yield from settled(h)
    now, scale = _places(h), m._scale
    moved = set(_moved(before, now))
    require(ref in moved, "Перетащенный кадр не сдвинулся")
    expected = (before[ref][0] + shift.x() / scale, before[ref][1] + shift.y() / scale)
    require(hypot(now[ref][0] - expected[0], now[ref][1] - expected[1]) < 1e-6,
            f"Кадр встал в {now[ref]}, ожидалось {expected}")
    strangers = [other for other in moved if other != ref and other.kind not in {"cv_binding", "cv_result"}]
    require(not strangers and len(moved) <= 12, f"Вместе с кадром сдвинулись чужие узлы: {strangers[:3]}, всего {len(moved)}")
    _shot(h, "drag")
    yield from _gear_arrange(h)
    yield h.ex.wait(lambda: not _moved({ref: before[ref]}, _places(h)), "«Упорядочить заново» вернуло кадр", 30)
    yield from settled(h)
    _same_map(h, before, "«Упорядочить заново»")
    note(h, "project_map.whole.node_drag", moved=len(moved))


def _gear_arrange(h):
    m = layer(h)
    click(m.settings_button)
    yield h.ex.wait(lambda: m.settings is not None and m.settings.isVisible(), "«Вид карты» открыт", 5)
    click(m.settings.arrange)
    yield h.ex.settle(0.1)
    m.settings.hide()


@whole_driver("project_map.whole.objects")
def objects(h):
    m, o = layer(h), owner(h)
    yield from overview(h)
    yield from _laid_out(h)
    before = _places(h)
    kinds = {ref.kind for ref in before}
    pick(h, m.button, "Объекты", "Компьютерное зрение")
    yield from _laid_out(h)
    hidden = kinds - {ref.kind for ref in _places(h)}
    require(hidden, "Скрытые объекты остались на карте")
    _same_map(h, {ref: place for ref, place in before.items() if ref.kind not in hidden}, "Скрытие объектов")
    _shot(h, "objects-hidden")
    pick(h, m.button, "Объекты", "Компьютерное зрение")
    yield from _laid_out(h)
    _same_map(h, before, "Возврат объектов")
    note(h, "project_map.whole.objects", hidden=sorted(hidden))


@whole_driver("project_map.whole.edit")
def edit(h):
    """Deleting a frame of markup changes its own nodes only; Undo brings them back to their places."""
    m = layer(h)
    subject = h.subject("element")
    yield from overview(h)
    yield from _laid_out(h)
    before, hosts = _places(h), len(m._hosts)
    h.selector.fit_zoom()
    yield h.ex.settle(0.3)
    h.select(subject)
    with h.answer_dialogs():
        h.scene.key(Qt.Key.Key_Delete)
        yield h.ex.wait(lambda: subject.id not in h.canvas.elements_map, "Delete удалил рамку", 10)
    yield from overview(h)
    yield h.ex.wait(lambda: not any(ref.kind == "element" and ref.id == subject.id for ref in m._refs),
                    "Удалённый элемент ушёл с карты", 60)
    yield from _laid_out(h)
    now = _places(h)
    gone = [ref for ref in before if ref not in now]
    require(not _moved(before, now), f"Удаление сдвинуло узлов: {len(_moved(before, now))}")
    require(all(ref.kind not in {"frame", "clip"} for ref in gone), f"Вместе с элементом пропали {gone[:3]}")
    _shot(h, "edit-deleted")
    h.undo()
    yield h.ex.wait(lambda: subject.id in h.canvas.elements_map, "Отмена вернула рамку", 10)
    yield from overview(h)
    yield h.ex.wait(lambda: any(ref.kind == "element" and ref.id == subject.id for ref in m._refs),
                    "Элемент вернулся на карту", 60)
    yield from _laid_out(h)
    _same_map(h, before, "Отмена удаления")
    h.redo()
    yield h.ex.settle(0.2)
    h.selector.fit_zoom()
    note(h, "project_map.whole.edit", markup=hosts, gone=[str(ref)[:80] for ref in gone])


@whole_driver("project_map.whole.keys")
def keys(h):
    """Arrows, F, Home and Esc move the camera and the selection over the same map."""
    m, o = layer(h), owner(h)
    yield from overview(h)
    yield from _laid_out(h)
    before, selected = _places(h), []
    for arrow in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Up):
        key(h, arrow)
        yield from settled(h)
        _same_map(h, before, "Стрелка")
        selected.append(m._selected)
    require(len({ref for ref in selected if ref is not None}) > 1, f"Стрелки выбрали {selected}")
    key(h, Qt.Key.Key_Home)
    yield from settled(h)
    _same_map(h, before, "Home")
    card = screen_rect(h, o.current)
    require(card is not None and QRectF(m.rect()).contains(card.center()), "Home не показала открытый кадр")
    _shot(h, "keys-home")
    key(h, Qt.Key.Key_F)
    yield from settled(h)
    _same_map(h, before, "F")
    key(h, Qt.Key.Key_Escape)
    yield h.ex.wait(lambda: not m._free, "Esc вернул камеру холсту", 5)
    _same_map(h, before, "Esc")
