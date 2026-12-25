"""Check the composed Selector workspace at ordinary and narrow window sizes.

The scenario reads geometry of the live composition: which commands are
reachable without scrolling, which captions do not fit, how much room the
Canvas keeps, and that the panel switches give that room back. It changes
only the window size and dock visibility and restores both.
"""

from __future__ import annotations

import json

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QAbstractScrollArea, QApplication, QLabel, QWidget

SCENARIO_ID = "selector.workspace-layout"
WINDOW_SIZES = (("normal", 1600, 1000), ("medium", 1366, 768), ("narrow", 1100, 700))
# A caption is reported when its text needs more than this many extra pixels.
CAPTION_TOLERANCE = 2
# Commands of the everyday path that must not hide behind the panel scroll.
PINNED_COMMANDS = ("new_project", "open_project", "save", "project_name")
# How far the view is dragged by its empty field, in pixels.
MARGIN_DRAG = 80


def _rect_in(widget, ancestor):
    top_left = widget.mapTo(ancestor, QPoint(0, 0))
    return [top_left.x(), top_left.y(), widget.width(), widget.height()]


def _clip_rect(widget, window):
    """The part of a widget that its scroll ancestors actually show."""
    rect = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
    parent = widget.parentWidget()
    while parent is not None and parent is not window:
        area = parent.parentWidget()
        if isinstance(area, QAbstractScrollArea) and parent is area.viewport():
            rect = rect.intersected(QRect(parent.mapTo(window, QPoint(0, 0)), parent.size()))
        parent = parent.parentWidget()
    return rect.intersected(window.rect())


def _shown_fraction(widget, window):
    if not widget.isVisibleTo(window) or widget.width() <= 0 or widget.height() <= 0:
        return 0.0
    shown = _clip_rect(widget, window)
    return round(max(0, shown.width()) * max(0, shown.height()) / (widget.width() * widget.height()), 3)


def _caption_overflow(widget):
    """Pixels a single-line caption lacks; 0 when it fits or elides on purpose."""
    if isinstance(widget, QLabel):
        if widget.wordWrap() or widget.textFormat() == Qt.TextFormat.RichText or not widget.pixmap().isNull():
            return 0
        text = widget.text()
        if not text or "\n" in text or "<" in text or text.endswith("…"):
            return 0
        return max(0, widget.fontMetrics().horizontalAdvance(text) - widget.contentsRect().width())
    if isinstance(widget, QAbstractButton):
        text = widget.text().replace("&", "")
        if not text or "\n" in text:
            return 0
        # sizeHint contains the style's own padding, icon and menu indicator.
        return max(0, widget.sizeHint().width() - widget.width())
    return 0


def clipped_captions(root, window):
    rows = []
    for widget in root.findChildren(QWidget):
        if not isinstance(widget, (QLabel, QAbstractButton)) or not widget.isVisibleTo(window):
            continue
        overflow = _caption_overflow(widget)
        if overflow > CAPTION_TOLERANCE:
            rows.append({"object": widget.objectName(), "class": widget.metaObject().className(),
                         "text": widget.text(), "missing_px": int(overflow), "width": widget.width()})
    return rows


def _scroll_state(area):
    bar = area.verticalScrollBar()
    return {"viewport": [area.viewport().width(), area.viewport().height()],
            "content_height": area.widget().height() if area.widget() is not None else 0,
            "scroll_range": bar.maximum(), "scroll_value": bar.value()}


def workspace_facts(selector):
    """Geometry facts of the composed workspace; pure reads."""
    tools = selector.tools_panel
    viewport = selector.canvas_workspace.active_pane().scroll_area.viewport()
    status = selector.canvas_authoring_status
    commands = {
        "new_project": tools.new_project_btn, "open_project": tools.load_btn, "save": tools.save_btn,
        "project_name": tools.current_project_label, "tool_choice": tools.creation_intent_combo,
        "delete": tools.delete_btn, "agents": selector.agents_button, "magnifier": tools.magnifier_btn,
        "fit": tools.zoom_fit_btn, "send_to_code": tools.open_code_tool_btn,
        "open_result": tools.open_result_btn, "settings": tools.settings_btn,
    }
    title = selector.canvas_workspace.active_pane().title_label
    area = selector.width() * selector.height()
    focus = QApplication.focusWidget()
    return {
        "focus": None if focus is None else {
            "class": focus.metaObject().className(), "object": focus.objectName(),
            "in_canvas": selector.canvas_workspace.isAncestorOf(focus)},
        "window": [selector.width(), selector.height()],
        "window_minimum_hint": [selector.minimumSizeHint().width(), selector.minimumSizeHint().height()],
        "canvas_viewport": _rect_in(viewport, selector),
        "canvas_share": round(viewport.width() * viewport.height() / area, 3) if area else 0.0,
        "tools_dock": _rect_in(selector.tools_dock, selector),
        "info_dock": _rect_in(selector.info_dock, selector),
        "capture_dock": _rect_in(selector.capture_dock, selector),
        "docks_shown": {key: not dock.isHidden() for key, dock in (
            ("tools", selector.tools_dock), ("info", selector.info_dock), ("capture", selector.capture_dock))},
        "tools_scroll": _scroll_state(selector.tools_scroll),
        "info_scroll": _scroll_state(selector.info_panel_scroll),
        "commands_shown": {name: _shown_fraction(widget, selector) for name, widget in commands.items()},
        "status_hint": {"text": status.label.text(), "full_text": status.label.toolTip(),
                        "width": status.label.width(), "row_width": status.width()},
        "unsaved": {"window": bool(selector.unsaved_changes),
                    "save_mark": not tools.save_modified_badge.isHidden()},
        "pane_title": {"text": title.text(), "width": title.width(), "cursor": title.cursorPosition(),
                       "focused": title.hasFocus(),
                       "needed": title.fontMetrics().horizontalAdvance(title.text())},
        "clipped_captions": {
            "tools": clipped_captions(selector.tools_dock, selector),
            "info": clipped_captions(selector.info_dock, selector),
            "capture": clipped_captions(selector.capture_dock, selector),
        },
    }


def _check_state(ex, label, facts):
    shown = facts["commands_shown"]
    hidden = [name for name in PINNED_COMMANDS if shown[name] < 1.0]
    ex.check(f"{label}: file commands and project name need no scrolling", [], hidden, matches=not hidden)
    clipped = facts["clipped_captions"]["tools"]
    ex.check(f"{label}: tools panel captions fit", [], clipped, matches=not clipped)
    title = facts["pane_title"]
    fits = (title["focused"] or title["cursor"] == 0) and title["width"] >= min(title["needed"], 124)
    ex.check(f"{label}: Canvas pane name is readable from its start", True, fits, matches=fits)
    unsaved = facts["unsaved"]
    ex.check(f"{label}: Save button mark follows unsaved changes", unsaved["window"], unsaved["save_mark"],
             matches=unsaved["window"] == unsaved["save_mark"])
    tools_dock, capture_dock = facts["tools_dock"], facts["capture_dock"]
    if facts["docks_shown"]["tools"] and facts["docks_shown"]["capture"]:
        # The tools column runs beside the lower panel instead of ending above it.
        beside = (tools_dock[1] + tools_dock[3] >= capture_dock[1] + capture_dock[3] - 8
                  and capture_dock[0] >= tools_dock[0] + tools_dock[2] - 2)
        ex.check(f"{label}: tools dock keeps the window height beside the lower panel", True,
                 {"tools": tools_dock, "capture": capture_dock}, matches=beside)
    hint = facts["status_hint"]
    # The hint either shows everything or uses the row it was given.
    used = hint["text"] == hint["full_text"] or hint["width"] >= hint["row_width"] * 0.5
    ex.check(f"{label}: status hint uses the free width of its row", True, used, matches=used)


def _toggle_round_trip(ex, label, key):
    """Hide one dock with its switch, confirm the Canvas gained room, show it again."""
    selector = ex.selector
    button = selector.panel_toggles.buttons[key]
    dock = {"tools": selector.tools_dock, "info": selector.info_dock, "capture": selector.capture_dock}[key]
    viewport = selector.canvas_workspace.active_pane().scroll_area.viewport()
    before = (viewport.width(), viewport.height())
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: dock.isHidden() and not button.isChecked(), f"{label}: switch hides {key}", seconds=5)
    yield ex.settle(0.3)
    during = (viewport.width(), viewport.height())
    gained = during[0] > before[0] if key in ("tools", "info") else during[1] > before[1]
    ex.check(f"{label}: hiding {key} gives the Canvas its room", True,
             {"before": before, "during": during}, matches=gained)
    focus = QApplication.focusWidget()
    inside = focus is not None and (focus is dock or dock.isAncestorOf(focus))
    ex.check(f"{label}: keyboard focus does not stay in hidden {key}", False, inside, matches=not inside)
    if ex.parameters.get("screenshots", True) and key == "info":
        ex.screenshot(f"workspace-{label}-info-hidden")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: not dock.isHidden() and button.isChecked(), f"{label}: switch shows {key} again", seconds=5)
    yield ex.settle(0.3)
    after = (viewport.width(), viewport.height())
    ex.check(f"{label}: {key} returns with its previous size", before, after, matches=after == before)


def _margin_drag(ex, label):
    """A left drag on the empty field beside the image moves the view."""
    area = ex.selector.canvas_workspace.active_pane().scroll_area
    viewport, view = area.viewport(), area.widget()
    across, down = area.horizontalScrollBar(), area.verticalScrollBar()
    ex.defer(down.setValue, down.value())
    ex.defer(across.setValue, across.value())
    # The lowest scroll value leaves the field to the left of the image empty.
    across.setValue(across.minimum())
    yield ex.settle(0.3)
    field = view.geometry().left()
    start = QPoint(field - 12, viewport.height() // 2)
    shift = min(MARGIN_DRAG, start.x() - 4, across.maximum() - across.value())
    empty = field > 24 and shift > 8 and not view.geometry().contains(start)
    ex.check(f"{label}: the view can show an empty field beside the image", True, empty, matches=empty)
    if not empty:
        return
    elements = set(ex.canvas.elements_map)
    value = across.value()
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    grabbed = view.input_state().gesture.name
    for step in range(1, 5):
        QTest.mouseMove(viewport, start - QPoint(shift * step // 4, 0))
        yield ex.settle(0.05)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       start - QPoint(shift, 0))
    yield ex.settle(0.3)
    actual = {"gesture": grabbed, "scrolled": across.value() - value,
              "new_elements": len(set(ex.canvas.elements_map) - elements),
              "after": view.input_state().gesture.name}
    expected = {"gesture": "PANNING", "scrolled": shift, "new_elements": 0, "after": "IDLE"}
    ex.final_evidence["margin_drag"] = actual
    ex.check(f"{label}: a left drag on the empty field moves the image and starts no tool",
             expected, actual, matches=actual == expected)


def workspace_layout(ex):
    selector = ex.selector
    if ex.parameters["project_path"]:
        from .project_performance import open_project_copy
        yield from open_project_copy(ex)
    original = selector.size()
    ex.defer(selector.resize, original)
    for dock in (selector.tools_dock, selector.info_dock, selector.capture_dock):
        ex.defer(dock.setVisible, not dock.isHidden())
    states = ex.final_evidence.setdefault("states", [])

    def record(label):
        facts = workspace_facts(selector)
        facts["state"] = label
        if ex.parameters.get("screenshots", True):
            facts["screenshot"] = ex.screenshot("workspace-" + label)
        states.append(facts)
        return facts

    info = selector.info_panel_widget
    tabs = selector.capture_tabs
    ex.defer(tabs.setCurrentIndex, tabs.currentIndex())
    for label, width, height in WINDOW_SIZES:
        selector.resize(width, height)
        tabs.setCurrentIndex(0)
        yield ex.settle(0.6)
        _check_state(ex, label, record(label))
        if label == WINDOW_SIZES[0][0]:
            yield from _margin_drag(ex, label)
        # The everyday path: pick an object in the tree, then open processing.
        info.tabs.setCurrentWidget(info.elements_tab)
        info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
        yield ex.settle(0.3)
        tree = info.element_tree
        items = [item for item in tree._all_items() if tree._subject_id_for_item(item)]
        if items:
            tree.setCurrentItem(items[0])
            tree._request_item_selection(items[0], Qt.KeyboardModifier.NoModifier)
            yield ex.settle(0.5)
            _check_state(ex, label + "-selected", record(label + "-selected"))
        tabs.setCurrentWidget(selector.cv_panel_scroll)
        yield ex.settle(0.6)
        record(label + "-processing")
        for key in ("info", "capture", "tools"):
            yield from _toggle_round_trip(ex, label, key)
    (ex.output / "workspace-layout.json").write_text(
        json.dumps(states, ensure_ascii=False, indent=2), encoding="utf-8")


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    has_project = bool(parameters.get("project_path"))
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=workspace_layout, parent=parent,
                                prepare=not has_project, retain_project=has_project)
