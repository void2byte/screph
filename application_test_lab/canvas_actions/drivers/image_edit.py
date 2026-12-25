"""Drivers of the image edit block of the tools panel (a draft until «Новым кадром»).

Every step is a click on the block's buttons, keys in its value fields and a
drag on the Canvas for the edit area. A draft never changes the shown frame or
the markup; only «Новым кадром» adds a frame to the timeline and moves the
markup inside the result onto it (one undoable project change).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from ..harness import ActionSkipped, require
from ._menu_support import logged_product_error, then
from .header import MAP_RACE, click, frame_ref, frame_manager, go_to_frame, home, plain_subject
from .registry import driver

UP, DOWN = Qt.Key.Key_Up, Qt.Key.Key_Down
PAGE_UP, PAGE_DOWN = Qt.Key.Key_PageUp, Qt.Key.Key_PageDown


def block(h):
    return h.selector.tools_panel.image_edit_group


def controller(h):
    return h.selector.image_edit_controller


def summary(h):
    return controller(h).summary()


def steps(h):
    return int(summary(h).get("steps", 0) or 0)


def size(h):
    return tuple(summary(h).get("size") or (0, 0))


def operation(h, key):
    click(h, block(h)._buttons[key])


def open_block(h):
    edit = block(h)
    if not edit.expanded:
        click(h, edit.toggle)
    require(edit.expanded and edit.body.isVisible(), "Блок «Изображение» не раскрылся")


def apply(h, key, label, seconds=10):
    """A one-click step: the draft gains one step."""
    before = steps(h)
    operation(h, key)
    yield h.ex.wait(lambda: steps(h) == before + 1, label, seconds)


def with_values(h, key, label, *changes):
    """Open the values of ``key``, change them with keys, accept with ✓: one more step."""
    edit = block(h)
    before = steps(h)
    operation(h, key)
    yield h.ex.wait(lambda: edit.params.isVisible() and edit._param_kind == key, f"{label}: поля значений", 5)
    for row, key_code, times in changes:
        spin = edit._rows[row].spin
        start = spin.value()
        for _ in range(times):
            h.input.key(spin, key_code)
        require(spin.value() != start, f"{label}: клавиши не изменили значение {start}")
    yield h.ex.wait(lambda: summary(h).get("pending"), f"{label}: предпросмотр", 5)
    click(h, edit.confirm_button)
    yield h.ex.wait(lambda: steps(h) == before + 1 and not edit.params.isVisible(), label, 10)


def unchanged(h, source, signature, index):
    require(h.canvas.image_source is source, "Черновик сменил изображение Canvas")
    require(h.signature() == signature, "Черновик изменил разметку проекта")
    require(h.stack_index() == index, "Черновик добавил запись в историю проекта")


def close_draft(h, expanded):
    """Cleanup: the draft closed without changes, the block as it was."""
    edit = block(h)
    if controller(h).active:
        if edit.cancel_button.isVisible() and edit.cancel_button.isEnabled():
            click(h, edit.cancel_button)
        else:
            controller(h).cancel()
    yield h.ex.wait(lambda: not controller(h).active, "Черновик правки закрыт", 5)
    if edit.expanded != expanded:
        edit.set_expanded(expanded)
    yield h.ex.settle(0.05)


def draft_driver(identity):
    """A view action on the draft: the shown image, markup and history stay; «Отменить правку» closes it."""
    def register(function):
        @driver(identity)
        def drive(h):
            expanded = block(h).expanded
            source, signature, index = h.canvas.image_source, h.signature(), h.stack_index()

            def body():
                open_block(h)
                yield from function(h)
                unchanged(h, source, signature, index)
                click(h, block(h).cancel_button)
                yield h.ex.wait(lambda: not controller(h).active, "«Отменить правку» закрыла черновик", 5)
                unchanged(h, source, signature, index)

            yield from then(body(), lambda: close_draft(h, expanded))
        return function
    return register


def pixel(h, x, y):
    return controller(h).result_image().pixelColor(int(x), int(y))


@draft_driver("image_edit.transform")
def transform(h):
    width, height = h.canvas.image_source.width, h.canvas.image_source.height
    yield from apply(h, "rotate_right", "Поворот вправо")
    require(size(h) == (height, width), f"Поворот вправо: {size(h)}")
    yield from apply(h, "rotate_left", "Поворот влево")
    require(size(h) == (width, height), f"Поворот влево: {size(h)}")
    corner = pixel(h, 0, 0).rgba()
    yield from apply(h, "flip_h", "Отражение по горизонтали")
    require(pixel(h, width - 1, 0).rgba() == corner, "Отражение по горизонтали не перенесло угол")
    yield from apply(h, "flip_v", "Отражение по вертикали")
    require(pixel(h, width - 1, height - 1).rgba() == corner, "Отражение по вертикали не перенесло угол")
    yield from with_values(h, "resize", "Масштаб 50 %")
    half = size(h)
    require(abs(half[0] - width / 2) <= 1 and abs(half[1] - height / 2) <= 1, f"Масштаб 50 %: {half}")
    yield from with_values(h, "pad", "Поля", (0, UP, 4))
    require(size(h) == (half[0] + 40, half[1] + 40), f"Поля по 20 px: {half} → {size(h)}")
    require(pixel(h, 0, 0).alpha() == 0, "Поля не прозрачные")


@draft_driver("image_edit.adjust")
def adjust(h):
    yield from with_values(h, "brightness", "Яркость и контраст", (0, PAGE_UP, 2), (1, PAGE_UP, 1))
    yield from with_values(h, "gamma", "Гамма", (0, PAGE_UP, 1))
    yield from apply(h, "auto_contrast", "Автоконтраст")
    yield from apply(h, "equalize", "Выравнивание гистограммы")
    yield from apply(h, "grayscale", "Оттенки серого")
    require(controller(h).result_image().isGrayscale(), "После «Оттенки серого» изображение цветное")
    yield from apply(h, "invert", "Инвертировать")
    yield from with_values(h, "threshold", "Порог", (0, PAGE_DOWN, 1))
    image = controller(h).result_image()
    levels = {image.pixelColor(x, y).red() for x in range(0, image.width(), max(1, image.width() // 40))
              for y in range(0, image.height(), max(1, image.height() // 40))}
    require(levels <= {0, 255}, f"После порога остались полутона: {sorted(levels)[:6]}")
    require(steps(h) == 7, f"Шагов черновика {steps(h)}, а не 7")


@draft_driver("image_edit.alpha")
def alpha(h):
    edit, c = block(h), controller(h)
    subject = plain_subject(h, "element", "element2", "element3")
    h.select(subject)
    item = h.canvas.elements_cache[subject.id]
    yield from with_values(h, "opacity", "Непрозрачность", (0, PAGE_DOWN, 1))
    require(abs(pixel(h, item.x1 + 1, item.y1 + 1).alpha() - 102) <= 2,
            f"Непрозрачность 40 %: альфа {pixel(h, item.x1 + 1, item.y1 + 1).alpha()}")
    operation(h, "object")
    yield h.ex.wait(lambda: summary(h).get("rect") is not None, "«Рамка объекта» выделила область", 5)
    rect = summary(h)["rect"]
    require((rect.x, rect.y, rect.w, rect.h) == (int(item.x1), int(item.y1), int(item.width), int(item.height)),
            f"Область {rect} не совпала с рамкой {item.x1, item.y1, item.width, item.height}")
    operation(h, "color_alpha")
    yield h.ex.wait(lambda: edit._param_kind == "color_alpha" and edit.background_button.isVisible(),
                    "Цвет в прозрачность: поля", 5)
    click(h, edit.background_button)
    yield h.ex.wait(lambda: c.picked_color is not None and summary(h).get("pending"), "Взят цвет фона", 5)
    before = steps(h)
    click(h, edit.confirm_button)
    yield h.ex.wait(lambda: steps(h) == before + 1, "Цвет фона стал прозрачным", 10)
    yield from apply(h, "alpha_outside", "Прозрачно вне области")
    outside = (0, 0) if rect.x > 0 or rect.y > 0 else (c.session.size()[0] - 1, c.session.size()[1] - 1)
    require(pixel(h, *outside).alpha() == 0, "Вне области осталось непрозрачное")
    yield from apply(h, "alpha_inside", "Прозрачно в области")
    require(pixel(h, rect.x + rect.w // 2, rect.y + rect.h // 2).alpha() == 0, "В области осталось непрозрачное")
    yield from apply(h, "flatten", "Убрать прозрачность")
    require(pixel(h, *outside).alpha() == 255, "«Убрать прозрачность» оставила прозрачность")
    # «Выделить область»: a rectangle dragged on the Canvas.
    operation(h, "select")
    yield h.ex.wait(lambda: c.tool_mode == "rect", "Инструмент области на Canvas", 5)
    width, height = c.session.size()
    start, end = (width * 0.2, height * 0.25), (width * 0.45, height * 0.6)
    h.scene.press(*start)
    h.scene.move((start[0] + end[0]) / 2, (start[1] + end[1]) / 2, held=True)
    h.scene.move(*end, held=True)
    h.scene.release(*end)
    yield h.ex.settle(0.15)
    rect = summary(h).get("rect")
    require(rect is not None and abs(rect.x - start[0]) <= 2 and abs(rect.w - (end[0] - start[0])) <= 3
            and abs(rect.h - (end[1] - start[1])) <= 3, f"Протянутая область: {rect}")
    operation(h, "select")
    yield h.ex.wait(lambda: c.tool_mode == "", "Инструмент области выключен", 5)


@draft_driver("image_edit.draft_history")
def draft_history(h):
    edit = block(h)
    width, height = h.canvas.image_source.width, h.canvas.image_source.height
    yield from apply(h, "rotate_right", "Поворот вправо")
    yield from apply(h, "grayscale", "Оттенки серого")
    click(h, edit.undo_button)
    yield h.ex.wait(lambda: steps(h) == 1 and summary(h).get("can_redo") and size(h) == (height, width),
                    "«Отменить шаг»", 5)
    click(h, edit.undo_button)
    yield h.ex.wait(lambda: steps(h) == 0 and size(h) == (width, height), "Второе «Отменить шаг»", 5)
    click(h, edit.redo_button)
    yield h.ex.wait(lambda: steps(h) == 1 and size(h) == (height, width), "«Повторить шаг»", 5)
    click(h, edit.redo_button)
    yield h.ex.wait(lambda: steps(h) == 2 and not summary(h).get("can_redo"), "Второе «Повторить шаг»", 5)
    click(h, edit.reset_button)
    yield h.ex.wait(lambda: steps(h) == 0 and not summary(h).get("modified") and size(h) == (width, height),
                    "«Сбросить шаги» вернула исходное изображение", 5)
    require(controller(h).active, "«Сбросить шаги» закрыла черновик")


@draft_driver("image_edit.crop")
def crop(h):
    c = controller(h)
    subject = plain_subject(h, "element", "element2", "element3")
    h.select(subject)
    item = h.canvas.elements_cache[subject.id]
    bounds = (int(item.x1), int(item.y1), int(item.width), int(item.height))
    operation(h, "object")
    yield h.ex.wait(lambda: summary(h).get("rect") is not None, "«Рамка объекта» выделила область", 5)
    rect = summary(h)["rect"]
    require((rect.x, rect.y, rect.w, rect.h) == bounds, f"Область {rect} не совпала с рамкой {bounds}")
    yield from apply(h, "crop", "«Обрезать по области»")
    require(size(h) == bounds[2:], f"Обрезка: {size(h)}, рамка {bounds[2:]}")
    before = steps(h)
    operation(h, "trim")
    yield h.ex.settle(0.2)
    if steps(h) == before:  # nothing uniform at the edges: the user is told so
        message = h.selector.statusBar().currentMessage()
        require("полей" in message or "margins" in message.lower(), f"«Обрезать поля» без шага и без объяснения: {message!r}")
    else:
        require(size(h)[0] <= bounds[2] and size(h)[1] <= bounds[3], f"«Обрезать поля» увеличила изображение: {size(h)}")
    require(c.active, "Черновик закрылся")


def markup_dialog():
    for widget in QApplication.topLevelWidgets():
        if widget.objectName() == "imageEditMarkupDialog" and widget.isVisible():
            return widget
    return None


def timeline_refusal(h):
    """Why Capture does not take a new frame now; empty when it does."""
    capture = h.selector.screen_capture_widget
    manager = frame_manager(h)
    reasons = []
    if capture.is_acquiring_frames():
        reasons.append("идёт запись")
    if capture.controller.has_pending_media_import():
        reasons.append("идёт импорт")
    if manager.has_external_source():
        clips = manager.get_timeline_media_clips()
        reasons.append(f"таймлайн собран из файлов ({len(clips)} клипов)")
    return ", ".join(reasons)


@driver("image_edit.commit")
def commit(h):
    edit, c = block(h), controller(h)
    expanded = edit.expanded
    home_index, home_ref = home(h)
    manager = frame_manager(h)
    frames = manager.get_frame_count()
    subject = plain_subject(h, "element", "element2", "element3")
    item = h.canvas.elements_cache[subject.id]
    bounds = (int(item.x1), int(item.y1), int(item.width), int(item.height))

    def body():
        h.select(subject)
        open_block(h)
        operation(h, "object")
        yield h.ex.wait(lambda: summary(h).get("rect") is not None, "«Рамка объекта» выделила область", 5)
        yield from apply(h, "crop", "«Обрезать по области»")
        refusal = timeline_refusal(h)
        if refusal:
            # The user is told why and keeps the draft; this project cannot take the frame.
            click(h, edit.commit_button)
            yield h.ex.settle(0.3)
            message = h.selector.statusBar().currentMessage()
            require(c.active and steps(h) == 1 and manager.get_frame_count() == frames,
                    "Отказ «Новым кадром» изменил черновик или таймлайн")
            require("кадр" in message, f"«Новым кадром» отказал без объяснения: {message!r}")
            raise ActionSkipped(f"Таймлайн проекта не принимает новые кадры: {refusal}; "
                                f"«Новым кадром» отвечает «{message}»")
        click(h, edit.commit_button)
        yield h.ex.wait(lambda: markup_dialog() is not None or c.last_commit is not None and not c.active,
                        "«Новым кадром»: решение о разметке или новый кадр", 10)
        dialog = markup_dialog()
        if dialog is not None:
            click(h, dialog.findChild(QPushButton, "imageEditMarkupApply"))
        yield h.ex.wait(lambda: (c.last_commit or {}).get("accepted") and (c.last_commit or {}).get("markup")
                        in ("transferred", "none", "failed"), "Новый кадр добавлен в таймлайн", 30)
        receipt = c.last_commit
        require(receipt["markup"] == "transferred", f"Разметка не перенесена: {receipt}")
        require(manager.get_frame_count() == frames + 1, f"Кадров {manager.get_frame_count()}, было {frames}")
        moved = h.canvas.elements_cache.get(subject.id)
        require(moved is not None
                and str((moved.properties or {}).get("geometry_source_frame_ref")) == receipt["frame_ref"],
                "Рамка не перешла на новый кадр")
        require((int(moved.x1), int(moved.y1), int(moved.width), int(moved.height)) == (0, 0) + bounds[2:],
                f"Рамка на новом кадре: {moved.x1, moved.y1, moved.width, moved.height}")
        # The new frame stays until the end of the scenario: Undo moves the markup back only.
        h.ex.defer(_drop_frame, manager, frames)
        yield from go_to_frame(h, home_index, home_ref, "Возврат к кадру проверки")

    def cleanup():
        dialog = markup_dialog()
        if dialog is not None:
            dialog.reject()
        yield from close_draft(h, expanded)
        if frame_ref(h) != home_ref:
            yield from go_to_frame(h, home_index, home_ref, "Возврат к кадру проверки")

    with logged_product_error(h, MAP_RACE):
        yield from then(body(), cleanup)


def _drop_frame(manager, index):
    if manager.get_frame_count() > index:
        manager.delete_frame_ranges([(index, index)])
