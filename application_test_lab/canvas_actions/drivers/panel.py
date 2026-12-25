"""Drivers of the tools panel buttons around the Canvas: zoom, fit, magnifier, delete."""

from __future__ import annotations

from PySide6.QtCore import Qt

from ..harness import require
from ._menu_support import logged_product_error, then
from .header import MAP_RACE, check_point, click, plain_subject, unfitted_panes
from .registry import driver


def panel(h):
    return h.selector.tools_panel


@driver("panel.zoom_buttons")
def zoom_buttons(h):
    tools = panel(h)
    start = h.view.scale_factor

    def body():
        click(h, tools.zoom_plus_btn)
        yield h.ex.wait(lambda: h.view.scale_factor > start * 1.05, "«+» увеличил масштаб", 5)
        larger = h.view.scale_factor
        click(h, tools.zoom_plus_btn)
        yield h.ex.wait(lambda: h.view.scale_factor > larger * 1.05, "Второй «+» увеличил ещё", 5)
        click(h, tools.zoom_reset_btn)
        yield h.ex.wait(lambda: abs(h.view.scale_factor - 1.0) < 1e-6, "«100%» дал масштаб 1:1", 5)
        click(h, tools.zoom_minus_btn)
        yield h.ex.wait(lambda: h.view.scale_factor < 0.99, "«−» уменьшил масштаб", 5)

    def cleanup():
        h.selector.fit_zoom()
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


@driver("panel.fit_image")
def fit_image(h):
    tools = panel(h)
    start = h.view.scale_factor

    def body():
        for _ in range(2):
            click(h, tools.zoom_plus_btn)
        yield h.ex.wait(lambda: h.view.scale_factor > start * 1.2, "Масштаб увеличен", 5)
        click(h, tools.zoom_fit_btn)
        yield h.ex.wait(lambda: not unfitted_panes(h), "«Вписать изображение» вписало изображение", 5)

    def cleanup():
        h.selector.fit_zoom()
        yield h.ex.settle(0.1)

    yield from then(body(), cleanup)


@driver("panel.magnifier")
def magnifier(h):
    from screen_selector.selector.ui.image_inspection.magnifier_view import MAGNIFIER_MODES

    tools = panel(h)
    manager = h.selector.ui_manager
    view = h.selector.image_inspection_panel.magnifier_view
    visible, spoiler = manager.is_magnifier_visible(), tools._mag_spoiler_open
    settings = tools.magnifier_settings()
    checks = (("grid", tools._mag_grid_check, "_grid_enabled"),
              ("crosshair", tools._mag_cross_check, "_crosshair_enabled"),
              ("frames", tools._mag_frames_check, "_frames_enabled"))

    def body():
        for expected in (not visible, visible):
            click(h, tools.magnifier_btn)
            yield h.ex.wait(lambda e=expected: manager.is_magnifier_visible() is e,
                            "Лупа показана" if expected else "Лупа скрыта", 5)
        if not tools._mag_spoiler_open:
            click(h, tools._mag_spoiler_toggle)
        yield h.ex.wait(lambda: tools._mag_spoiler_body.isVisible(), "Настройки лупы раскрыты", 5)
        combo = tools._mag_mode_combo
        # Up twice reaches the first mode from any, Down twice the last one.
        for key, mode in ((Qt.Key.Key_Up, "context"), (Qt.Key.Key_Down, "values")):
            for _ in range(2):
                h.input.key(combo, key)
            require(combo.currentData() == mode, f"Клавиши выбрали режим лупы {combo.currentData()}, а не {mode}")
            yield h.ex.wait(lambda m=mode: view._mode is MAGNIFIER_MODES[m], f"Режим лупы: {mode}", 5)
        for name, check, attribute in checks:
            before = check.isChecked()
            for expected in (not before, before):
                click(h, check, check_point(check))
                yield h.ex.wait(lambda e=expected, a=attribute: getattr(view, a) is e and check.isChecked() is e,
                                f"Лупа: {name} = {expected}", 5)
        click(h, tools._mag_summary_btn)
        yield h.ex.wait(lambda: not tools._mag_spoiler_body.isVisible(), "Сводка лупы свернула настройки", 5)

    def cleanup():
        mode, grid, crosshair, frames = settings
        index = tools._mag_mode_combo.findData(mode)
        if tools._mag_mode_combo.currentIndex() != index:
            tools._mag_mode_combo.setCurrentIndex(index)
        for (_name, check, _attribute), value in zip(checks, (grid, crosshair, frames)):
            if check.isChecked() != value:
                check.setChecked(value)
        if tools._mag_spoiler_open != spoiler:
            tools._toggle_mag_spoiler()
        if manager.is_magnifier_visible() != visible:
            manager.toggle_magnifier(visible)
            tools.set_magnifier_button_checked(visible)
        yield h.ex.settle(0.05)

    yield from then(body(), cleanup)


@driver("panel.delete_selected")
def delete_selected(h):
    subject = plain_subject(h, "element2", "element3", "element")
    h.select(subject)
    button = panel(h).delete_btn
    with logged_product_error(h, MAP_RACE), h.answer_dialogs():
        click(h, button)
        yield h.ex.wait(lambda: subject.id not in h.canvas.elements_map, "«Удалить выбранное» удалило рамку", 8)
        yield h.ex.settle(0.3)  # the map indexes the removal inside the guard
