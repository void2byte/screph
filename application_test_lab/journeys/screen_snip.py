"""Live: a screen snip goes onto the timeline where the cursor points.

``capture.screen-snip`` drives the Agent/MCP tools of the running Selector, so
the desktop is frozen by the real capture backend with Screph's windows hidden
and no overlay is shown. It takes a region as the first frame, puts a second
one before it through the timeline cursor on a boundary, then selects a frame
and widens it with a third snip while the markup drawn on it stays in place.

``capture.screen-snip-overlay`` is the user's pick itself: the surfaces over
every screen, a dragged region, a window, a screen, Esc, the right button and
a repeated hotkey. Pointer and key events go to the surfaces directly; the
real pointer is not moved. The surfaces cover the real screens for a second
or two per pick.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QEnterEvent, QGuiApplication, QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QToolButton

from .base import PrerequisiteUnavailable
from .persistence import clear

SCENARIO_ID = "capture.screen-snip"
OVERLAY_SCENARIO_ID = "capture.screen-snip-overlay"
INSPECT, SNIP, STATUS = "capture.inspect_screen", "capture.snip_screen", "capture.snip_status"


def screen_snip(ex):
    if QApplication.instance().property("screph.test_mode") is not True:
        raise PrerequisiteUnavailable("A managed Application Test Lab session is required")
    from ai_agent.adapters.screen_snip import ScreenSnipAgentAdapter, screen_snip_specs
    from ai_agent.contracts import ActionRequest, ActionStatus
    from screen_selector.selector.application.canvas.source_identity import source_properties
    from screen_selector.selector.domain.models import ScreenElement

    selector, canvas = ex.selector, ex.canvas
    capture = selector.screen_capture_widget
    yield ex.wait(lambda: not selector.frame_service.startup_pending
                  and not capture.is_media_import_pending(), "Normal startup completed")
    yield from clear(ex, False)
    manager = capture.controller.model.frame_manager
    adapter = ScreenSnipAgentAdapter(selector)
    specs = {spec.kind: spec for spec in screen_snip_specs()}
    placement = selector.screen_snip_controller.placement

    def read():
        result = adapter.apply(ActionRequest(INSPECT, {}), specs[INSPECT])
        if result.status != ActionStatus.APPLIED:
            raise AssertionError(f"Screen was not read: {result.error_code} {result.message}")
        return result.output_payload

    def snip(label, target, where=None):
        seen = read()
        payload = {"expected_revision": seen["revision"], "target": target}
        if where is not None:
            payload["placement"] = where
        action = ActionRequest(SNIP, payload)
        prepared = adapter.preview(action, specs[SNIP])
        ex.check(f"{label}: preview names the target and the place", "preview", prepared.status.value,
                 matches=prepared.status == ActionStatus.PREVIEW)
        if prepared.status != ActionStatus.PREVIEW:
            raise AssertionError(f"{label}: {prepared.error_code} {prepared.message}")
        before = manager.get_frame_count()
        applied = adapter.apply(replace(action, confirmed=True, preview_token=prepared.preview_token), specs[SNIP])
        if applied.status != ActionStatus.APPLIED:
            raise AssertionError(f"{label}: {applied.error_code} {applied.message}")
        job = applied.output_payload["job_id"]

        def state():
            return adapter.apply(ActionRequest(STATUS, {"job_id": job}), specs[STATUS]).output_payload

        yield ex.wait(lambda: state().get("state") != "pending", f"{label}: the snip job is finished", seconds=60)
        done = state()
        ex.check(f"{label}: the snip is placed and shown", ("completed", True),
                 (done.get("state"), done.get("shown_on_canvas")),
                 matches=done.get("state") == "completed" and done.get("shown_on_canvas") is True)
        if done.get("state") != "completed":
            raise AssertionError(f"{label}: {done}")
        return prepared.preview_payload, done["receipt"], before

    seen = read()
    desktop, screens = seen["desktop"], seen["screens"]
    ex.final_evidence["desktop"] = {"desktop": desktop, "screens": screens,
                                    "windows": len(seen["windows"]), "timeline": seen["timeline"]}
    ex.check("Empty timeline takes the first snip as its first frame",
             {"kind": "new_frame", "frame_gap": 0},
             {key: seen["default_placement"][key] for key in ("kind", "frame_gap")},
             matches=seen["default_placement"]["kind"] == "new_frame" and seen["default_placement"]["frame_gap"] == 0)
    width, height = min(320, desktop["w"]), min(200, desktop["h"])

    def region(dx, dy, w=width, h=height):
        return {"kind": "region", "rect": {"x": desktop["x"] + dx, "y": desktop["y"] + dy, "w": w, "h": h}}

    # 1. The first frame: a region in native pixels, not rescaled.
    plan, first, _count = yield from snip("First snip", region(0, 0))
    source = canvas.image_source
    ex.check("Frame has the pixel size of the region", [width, height], [source.width, source.height],
             matches=(source.width, source.height) == (width, height) and first["size"] == [width, height])
    ex.check("First snip starts an image-file timeline", ("image_files", 1),
             (first["timeline"], manager.get_frame_count()),
             matches=first["timeline"] == "image_files" and manager.get_frame_count() == 1)
    ex.final_evidence["first"] = {"target": plan["target"], "receipt": first,
                                  "screenshot": ex.screenshot("01-first-snip")}

    # 2. The cursor on the boundary before the first frame: the snip becomes a new frame there.
    timeline = placement.timeline()
    if timeline is not None:
        timeline.set_insertion_cursor(0, accent="gap")
        yield ex.settle(0.2)
        cursor = read()["timeline"]["cursor"]
        ex.check("Cursor is on the boundary before the first frame and Canvas keeps the first frame",
                 {"gap": 0, "accent": "gap", "frame": 0}, cursor,
                 matches=cursor == {"gap": 0, "accent": "gap", "frame": 0})
        where = None  # follow the cursor like the user's hotkey
    else:
        where = {"kind": "new_frame", "frame_gap": 0}
    plan, second, count = yield from snip("Snip at the boundary", region(40, 30, 200, 120), where)
    order = [clip["clip_id"] for clip in manager.get_timeline_media_clips()]
    ex.check("Snip became a new frame before the first one", (0, count + 1, [second["clip_id"], first["clip_id"]]),
             (second["frame_index"], manager.get_frame_count(), order),
             matches=second["frame_index"] == 0 and manager.get_frame_count() == count + 1
             and order == [second["clip_id"], first["clip_id"]])
    ex.final_evidence["second"] = {"placement": plan["placement"], "receipt": second}

    # 3. A selected frame with markup: the snip is packed under it, the markup stays.
    capture.controller.go_to_frame(1)
    yield ex.wait(lambda: canvas.image_source is not None
                  and str(canvas.image_source.frame_ref or "") == first["frame_ref"]
                  and bool(canvas.image_source.context.source_image_sha256), "The first snip is shown again")
    element = ScreenElement(20, 30, 140, 110, name="snip-anchor", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)
    if timeline is not None:
        timeline.set_insertion_cursor(2, accent="frame")
        yield ex.settle(0.2)
        cursor = read()["timeline"]["cursor"]
        ex.check("Cursor accent is on the selected frame", ("frame", 1), (cursor["accent"], cursor["frame"]),
                 matches=cursor["accent"] == "frame" and cursor["frame"] == 1)
        where = None
    else:
        where = {"kind": "extend_frame", "frame_index": 1}
    history = selector.project_undo_service.stack.count()
    plan, wide, count = yield from snip("Snip onto the selected frame", region(60, 50, 180, height + 40), where)
    yield ex.wait(lambda: (placement.last_receipt or {}).get("markup") != "pending", "Markup followed the frame")
    from screen_selector.selector.application.frame_layout import GAP

    expected = [max(width, 180), height + GAP + min(height + 40, desktop["h"] - 50)]
    source = canvas.image_source
    moved = canvas.elements_cache[element.id]
    ex.check("Frame took the snip under its own image and kept its place", (expected, count, first["clip_id"]),
             ([source.width, source.height], manager.get_frame_count(), wide["clip_id"]),
             matches=[source.width, source.height] == expected and manager.get_frame_count() == count
             and wide["clip_id"] == first["clip_id"] and wide["attached_at"] == {"x": 0, "y": height + GAP})
    ex.check("Markup kept its ID and coordinates on the wider frame",
             ((20, 30, 140, 110), wide["frame_ref"], "transferred"),
             ((moved.x1, moved.y1, moved.x2, moved.y2), moved.properties.get("geometry_source_frame_ref"),
              wide["markup"]),
             matches=(moved.x1, moved.y1, moved.x2, moved.y2) == (20, 30, 140, 110)
             and moved.properties.get("geometry_source_frame_ref") == wide["frame_ref"]
             and wide["markup"] == "transferred")
    canvas.update_view()
    ex.check("Element is drawn on the wider frame", True, element.id in set(ex.scene.view.elements_to_draw),
             matches=element.id in set(ex.scene.view.elements_to_draw))
    ex.final_evidence["extended"] = {"placement": plan["placement"], "receipt": wide,
                                     "screenshot": ex.screenshot("02-extended-frame")}

    # 4. Undo: the markup returns first, then the frame gets its image back.
    steps = selector.project_undo_service.stack.count() - history
    ex.check("Widening is the image step and the markup step", 2, steps, matches=steps == 2)
    selector.project_undo_service.undo()
    selector.project_undo_service.undo()
    yield ex.wait(lambda: canvas.image_source is not None
                  and str(canvas.image_source.frame_ref or "") == first["frame_ref"], "Undo restored the frame image")
    restored = canvas.elements_cache[element.id]
    ex.check("Undo returned the frame and its markup", ([width, height], first["frame_ref"]),
             ([canvas.image_source.width, canvas.image_source.height],
              restored.properties.get("geometry_source_frame_ref")),
             matches=(canvas.image_source.width, canvas.image_source.height) == (width, height)
             and restored.properties.get("geometry_source_frame_ref") == first["frame_ref"])


def _send_mouse(surface, kind, point, button=Qt.MouseButton.LeftButton):
    """A pointer event for the surface itself: the real pointer stays where the user left it."""
    position = QPointF(point)
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    QApplication.sendEvent(surface, QMouseEvent(kind, position, surface.mapToGlobal(position), button, held,
                                                Qt.KeyboardModifier.NoModifier))


def _send_key(surface, key):
    QApplication.sendEvent(surface, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


def _grab_screens(ex, name):
    """What the screens really show now, one image per screen."""
    grabs = []
    for index, screen in enumerate(QGuiApplication.screens()):
        pixmap = screen.grabWindow(0)
        target = ex.output / f"{name}-screen{index + 1}.png"
        if not pixmap.isNull() and pixmap.save(str(target)):
            grabs.append((screen.name(), pixmap.toImage(), str(target)))
    return grabs


def _still_match(surface, shown, frozen, skip_above):
    """Share of sampled points where the screen shows the dimmed still, pixel for pixel."""
    screen = surface.screen_info.physical
    if (shown.width(), shown.height()) != (screen.width, screen.height):
        return 0.0
    still = frozen.crop(screen)
    keep = 145 / 255  # the surface darkens the still by alpha 110
    same = total = 0
    for row in range(1, 12):
        y = int(screen.height * row / 12)
        if y <= skip_above:
            continue
        for column in range(1, 20):
            x = int(screen.width * column / 20)
            expected, actual = QColor(still.pixel(x, y)), QColor(shown.pixel(x, y))
            total += 1
            same += all(abs(channel * keep - seen) <= 8 for channel, seen in (
                (expected.red(), actual.red()), (expected.green(), actual.green()),
                (expected.blue(), actual.blue())))
    return round(same / max(1, total), 3)


def screen_snip_overlay(ex):
    """The pick over the real screens: region, window, screen, cancel and a repeated hotkey."""
    if QApplication.instance().property("screph.test_mode") is not True:
        raise PrerequisiteUnavailable("A managed Application Test Lab session is required")
    from screen_selector.capture.application.screen_snip import intersect
    from screen_selector.selector.app import _start_screen_snip

    selector, canvas = ex.selector, ex.canvas
    capture = selector.screen_capture_widget
    yield ex.wait(lambda: not selector.frame_service.startup_pending
                  and not capture.is_media_import_pending(), "Normal startup completed")
    yield from clear(ex, False)
    manager = capture.controller.model.frame_manager
    controller = selector.screen_snip_controller
    finished, presented = [], []
    record = finished.append
    controller.finished.connect(record)
    ex.defer(controller.finished.disconnect, record)
    ex.defer(controller.cancel)  # never leave the surfaces over the screens
    live = QGuiApplication.platformName() == "windows"

    def begin(label):
        done = len(finished)
        if not controller.start(present=presented.append):
            raise AssertionError(f"{label}: {controller.last_error}")
        yield ex.wait(lambda: controller.overlay is not None or len(finished) > done,
                      f"{label}: the desktop is frozen", seconds=30)
        if controller.overlay is None:
            raise AssertionError(f"{label}: {controller.last_error}")
        yield ex.settle(0.4)
        return controller.overlay

    def placed(label, done, expected_size, frozen, rect):
        yield ex.wait(lambda: len(finished) > done, f"{label}: the pick is placed", seconds=60)
        receipt = finished[-1]
        if receipt is None:
            raise AssertionError(f"{label}: {controller.last_error or 'the pick was cancelled'}")
        yield ex.wait(lambda: canvas.image_source is not None
                      and str(canvas.image_source.frame_ref or "") == receipt["frame_ref"]
                      and bool(canvas.image_source.context.source_image_sha256),
                      f"{label}: the frame is shown on Canvas", seconds=60)
        ex.check(f"{label}: the frame has the native pixel size of the pick", list(expected_size),
                 receipt["size"], matches=receipt["size"] == list(expected_size))
        wanted = frozen.crop(rect).convertToFormat(QImage.Format.Format_RGB32)
        stored = QImage(receipt["file"]).convertToFormat(QImage.Format.Format_RGB32)
        ex.check(f"{label}: the frame holds exactly the picked pixels of the still", True, wanted == stored,
                 matches=wanted == stored)
        ex.check(f"{label}: Screph windows are back and the pick is reported as placed", (True, True),
                 (selector.isVisible(), presented[-1]), matches=selector.isVisible() and presented[-1] is True)
        return receipt

    evidence = ex.final_evidence
    evidence["platform"] = QGuiApplication.platformName()

    # 1. Region: the surfaces, the bar, a dragged rectangle.
    overlay = yield from begin("Region")
    frozen, surfaces = overlay.frozen, list(overlay.surfaces)
    ex.check("Screph windows are hidden while the desktop is picked", False, selector.isVisible(),
             matches=not selector.isVisible())
    geometry = [surface.geometry().getRect() for surface in surfaces]
    ex.check("One surface covers every screen", [screen.logical.getRect() for screen in frozen.screens],
             geometry, matches=geometry == [screen.logical.getRect() for screen in frozen.screens]
             and all(surface.isVisible() for surface in surfaces))
    carriers = [surface for surface in surfaces if surface.bar is not None]
    bar = overlay.bar
    ex.check("One screen carries the mode bar inside its bounds", (1, True),
             (len(carriers), bool(carriers) and carriers[0].rect().contains(bar.geometry())),
             matches=len(carriers) == 1 and carriers[0].rect().contains(bar.geometry()))
    words = [button.text() for button in bar.findChildren(QToolButton)] + [
        label.text() for label in bar.findChildren(QLabel)]
    ex.check("The bar is a narrow row of icons", ([""] * 4, True), (words, bar.height() <= 44),
             matches=words == [""] * 4 and bar.height() <= 44 and bar.width() <= 200)
    grabs = _grab_screens(ex, "01-overlay")
    evidence["overlay"] = {
        "screens": [{"name": screen.name, "device_name": screen.device_name,
                     "logical": list(screen.logical.getRect()),
                     "physical": [screen.physical.left, screen.physical.top, screen.physical.width,
                                  screen.physical.height], "scale": max(screen.scale)}
                    for screen in frozen.screens],
        "windows": len(frozen.windows), "modes": list(overlay.available_modes),
        "bar": {"geometry": list(bar.geometry().getRect()), "size_hint": [bar.sizeHint().width(),
                                                                         bar.sizeHint().height()]},
        "keyboard_focus_on_bar_screen": QApplication.activeWindow() is carriers[0] if carriers else False,
        "grabs": [item[2] for item in grabs]}
    if live and len(grabs) == len(surfaces):
        by_name = {name: image for name, image, _path in grabs}
        match = {surface.screen_info.name: _still_match(
            surface, by_name[surface.screen_info.name], frozen,
            bar.geometry().bottom() * max(surface.screen_info.scale) + 8 if surface.bar is not None else 0)
            for surface in surfaces if surface.screen_info.name in by_name}
        evidence["overlay"]["still_match"] = match
        ex.check("Every screen shows its own part of the still at its own place and scale",
                 "at least 0.9 of sampled points per screen", match,
                 matches=len(match) == len(surfaces) and all(value >= 0.9 for value in match.values()))
    surface = carriers[0] if carriers else surfaces[0]
    # The pointer on the handle: the menu with the destination, the hint and every action.
    menu = bar.menu
    position = QPointF(4, 4)
    QApplication.sendEvent(bar.more_button, QEnterEvent(position, position, position))
    yield ex.settle(0.3)
    ex.check("The handle opens the menu inside the screen", (True, True),
             (menu.isVisible(), surface.rect().contains(menu.geometry())),
             matches=menu.isVisible() and surface.rect().contains(menu.geometry()))
    ex.check("The menu says where the snip goes", "Снимок станет первым кадром таймлайна.",
             menu.destination_label.text(),
             matches=menu.destination_label.text() == controller.placement.describe())
    ex.check("The menu names every action", ["Область", "Окно", "Экран", "Отмена"],
             [action.text() for action in menu.actions.values()],
             matches=[action.text() for action in menu.actions.values()] == ["Область", "Окно", "Экран", "Отмена"])
    evidence["overlay"]["menu"] = {"geometry": list(menu.geometry().getRect()),
                                   "grabs": [item[2] for item in _grab_screens(ex, "01-menu")]}
    QApplication.sendEvent(bar.more_button, QEvent(QEvent.Type.Leave))
    yield ex.wait(lambda: not menu.isVisible(), "The menu closes when the pointer leaves it")
    start = QPointF(surface.width() * 0.25, surface.height() * 0.45)
    end = QPointF(surface.width() * 0.50, surface.height() * 0.75)
    _send_mouse(surface, QEvent.Type.MouseButtonPress, start)
    _send_mouse(surface, QEvent.Type.MouseMove, (start + end) / 2)
    _send_mouse(surface, QEvent.Type.MouseMove, end)
    yield ex.settle(0.3)
    lit = surface.highlight()
    screen = surface.screen_info
    left, top = screen.to_physical(screen.logical.x() + start.x(), screen.logical.y() + start.y())
    right, bottom = screen.to_physical(screen.logical.x() + end.x(), screen.logical.y() + end.y())
    ex.check("The dragged rectangle is lit and measured in native pixels", [right - left, bottom - top],
             None if lit is None else [lit[1].width, lit[1].height],
             matches=lit is not None and (lit[1].width, lit[1].height) == (right - left, bottom - top))
    evidence["region"] = {"grabs": [item[2] for item in _grab_screens(ex, "02-region-drag")]}
    done = len(finished)
    _send_mouse(surface, QEvent.Type.MouseButtonRelease, end)
    region = yield from placed("Region", done, (right - left, bottom - top), frozen, lit[1])
    evidence["region"]["receipt"] = region

    # 2. Window: the window under the pointer is lit and taken whole.
    overlay = yield from begin("Window")
    frozen = overlay.frozen
    target = None
    for candidate in overlay.surfaces:
        area = candidate.screen_info.physical
        for window in frozen.windows:
            visible = intersect(window.rect, area)
            if visible is None or visible.width < 80 or visible.height < 80:
                continue
            x, y = visible.left + visible.width // 2, visible.top + visible.height // 2
            local = candidate.screen_info.to_logical(type(visible)(x, y, 1, 1)).topLeft()
            point = QPointF(local.x() - candidate.screen_info.logical.x(),
                            local.y() - candidate.screen_info.logical.y())
            under_bar = candidate.bar is not None and candidate.bar.geometry().adjusted(-8, -8, 8, 8).contains(
                point.toPoint())
            if frozen.window_at(x, y) is window and not under_bar:
                target = (candidate, window, point)
                break
        if target is not None:
            break
    if "window" not in overlay.available_modes or target is None:
        evidence["window"] = {"skipped": "no window can be pointed at on this desktop"}
        _send_key(overlay.surfaces[0], Qt.Key.Key_Escape)
    else:
        surface, window, point = target
        overlay.bar.buttons["window"].click()
        ex.check("The bar switches to the window mode", "window", overlay.mode, matches=overlay.mode == "window")
        _send_mouse(surface, QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton)
        yield ex.settle(0.3)
        selection = frozen.select_window(window)
        lit = surface.highlight()
        ex.check("The window under the pointer is lit",
                 [selection.rect.left, selection.rect.top, selection.rect.width, selection.rect.height],
                 None if lit is None else [lit[1].left, lit[1].top, lit[1].width, lit[1].height],
                 matches=lit is not None and lit[1] == selection.rect)
        evidence["window"] = {"title_length": len(window.title), "class_name": window.class_name,
                              "rect": [window.rect.left, window.rect.top, window.rect.width, window.rect.height],
                              "grabs": [item[2] for item in _grab_screens(ex, "03-window-hover")]}
        done = len(finished)
        _send_mouse(surface, QEvent.Type.MouseButtonPress, point)
        receipt = yield from placed("Window", done, (selection.rect.width, selection.rect.height),
                                    frozen, selection.rect)
        ex.check("The window snip follows the first one on the timeline", (1, 2),
                 (receipt["frame_index"], manager.get_frame_count()),
                 matches=receipt["frame_index"] == 1 and manager.get_frame_count() == 2)
        evidence["window"]["receipt"] = receipt

    # 3. Screen: key 3, then a click on a screen takes that screen.
    count = manager.get_frame_count()
    overlay = yield from begin("Screen")
    frozen = overlay.frozen
    surface = overlay.surfaces[-1]
    _send_key(surface, Qt.Key.Key_3)
    ex.check("Key 3 switches to the screen mode", "screen", overlay.mode, matches=overlay.mode == "screen")
    _send_mouse(surface, QEvent.Type.MouseMove, QPointF(surface.width() / 2, surface.height() / 2),
                Qt.MouseButton.NoButton)
    yield ex.settle(0.3)
    evidence["screen"] = {"grabs": [item[2] for item in _grab_screens(ex, "04-screen-hover")]}
    area = surface.screen_info.physical
    done = len(finished)
    _send_mouse(surface, QEvent.Type.MouseButtonPress, QPointF(surface.width() / 2, surface.height() / 2))
    receipt = yield from placed("Screen", done, (area.width, area.height), frozen, area)
    ex.check("The screen snip is the next frame", count + 1, manager.get_frame_count(),
             matches=manager.get_frame_count() == count + 1)
    evidence["screen"]["receipt"] = receipt

    # 4. Esc and the right button leave the timeline and the window as they were.
    count = manager.get_frame_count()
    for label, cancel in (("Esc", lambda item: _send_key(item, Qt.Key.Key_Escape)),
                          ("Right button", lambda item: _send_mouse(
                              item, QEvent.Type.MouseButtonPress, QPointF(40, 200), Qt.MouseButton.RightButton))):
        overlay = yield from begin(label)
        done = len(finished)
        cancel(overlay.surfaces[0])
        yield ex.wait(lambda: len(finished) > done and selector.isVisible(), f"{label}: the pick is closed")
        ex.check(f"{label} cancels the pick without a frame", (None, False, count, "cancelled"),
                 (finished[-1], presented[-1], manager.get_frame_count(), controller.last_result["state"]),
                 matches=finished[-1] is None and presented[-1] is False
                 and manager.get_frame_count() == count and controller.last_result["state"] == "cancelled"
                 and controller.overlay is None)

    # 5. The hotkey pressed again during a pick returns to the pick.
    overlay = yield from begin("Repeated hotkey")
    number, calls = controller.snip_id, len(presented)
    handled = _start_screen_snip(selector, presented.append)
    ex.check("A second hotkey press keeps the same pick", (True, number, True, calls),
             (handled, controller.snip_id, controller.overlay is overlay, len(presented)),
             matches=handled and controller.snip_id == number and controller.overlay is overlay
             and len(presented) == calls)
    done = len(finished)
    _send_key(overlay.surfaces[0], Qt.Key.Key_Escape)
    yield ex.wait(lambda: len(finished) > done and selector.isVisible(), "The last pick is closed")
    evidence["frames"] = manager.get_frame_count()
    evidence["screenshot"] = ex.screenshot("05-selector-after-picks")


def create_execution(context, parameters, parent=None, *, overlay=False):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=OVERLAY_SCENARIO_ID if overlay else SCENARIO_ID,
                                parameters=parameters, journey=screen_snip_overlay if overlay else screen_snip,
                                parent=parent, prepare=False)
