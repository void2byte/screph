"""Exercise the shared Timeline in the fully composed Selector dock."""

from __future__ import annotations

from dataclasses import asdict
import json

import cv2
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .base import LiveJourneyExecution, PrerequisiteUnavailable


def _rect_in(widget, ancestor):
    top_left = widget.mapTo(ancestor, QPoint(0, 0))
    return [top_left.x(), top_left.y(), widget.width(), widget.height()]


def _contained(child, parent):
    top_left = child.mapTo(parent, QPoint(0, 0))
    return (top_left.x() >= 0 and top_left.y() >= 0
            and top_left.x() + child.width() <= parent.width() + 1
            and top_left.y() + child.height() <= parent.height() + 1)


def _layout_diagnostics(selector):
    def size(value):
        return [value.width(), value.height()]

    def rect(value):
        return [value.x(), value.y(), value.width(), value.height()]

    def widget_state(widget):
        if widget is None:
            return None
        policy = widget.sizePolicy()
        return {
            "class": widget.metaObject().className(),
            "geometry": rect(widget.geometry()),
            "minimum": size(widget.minimumSize()),
            "minimum_hint": size(widget.minimumSizeHint()),
            "hint": size(widget.sizeHint()),
            "maximum": size(widget.maximumSize()),
            "policy": [policy.horizontalPolicy().name, policy.verticalPolicy().name],
        }

    def layout_state(layout):
        # QTabWidget owns native tab/page geometry without exposing a QWidget
        # layout. Its widget geometry remains part of the diagnostics above.
        if layout is None:
            return None
        return {
            "geometry": rect(layout.geometry()),
            "minimum": size(layout.minimumSize()),
            "hint": size(layout.sizeHint()),
        }

    tabs = selector.capture_tabs
    host = selector.capture_timeline_host
    return {
        "container": widget_state(selector.capture_container),
        "container_layout": layout_state(selector.capture_layout),
        "host": widget_state(host),
        "host_layout": layout_state(host.layout()),
        "tabs": widget_state(tabs),
        "tabs_layout": layout_state(tabs.layout()),
        "active_page": widget_state(tabs.currentWidget()),
    }


def _geometry(ex, name, *, expanded=None, host_visible=True):
    selector = ex.selector
    host = selector.capture_timeline_host
    timeline = ex.timeline
    tabs = selector.capture_tabs
    header = timeline.header_bar
    strip = timeline.timeline_canvas
    # The status item exists only while there is something to say.
    controls = tuple(control for control in (
        timeline.frame_badge, timeline.zoom_controls,
        timeline.selection_toolbar, timeline.status_bar) if not control.isHidden())
    children = {
        "header": header,
        "frame_badge": timeline.frame_badge,
        "zoom_controls": timeline.zoom_controls,
        "selection_toolbar": timeline.selection_toolbar,
        "status_bar": timeline.status_bar,
        "navigation": strip,
        "tracks": timeline.track_layer,
        "selection_summary": timeline.selection_summary,
        "selection_list_editor": timeline.selection_list_editor,
        "range_scrollbar": timeline.timeline_range_scrollbar,
    }
    row = {
        "state": name,
        "window": [selector.width(), selector.height()],
        "dock": _rect_in(selector.capture_dock, selector),
        "host": _rect_in(host, selector),
        "timeline_parent_is_host": timeline.parentWidget() is host,
        "host_items": [{"class": host.layout().itemAt(i).widget().metaObject().className(),
                        "is_timeline": host.layout().itemAt(i).widget() is timeline,
                        "height": host.layout().itemAt(i).widget().height(),
                        "hint": host.layout().itemAt(i).sizeHint().height()}
                       for i in range(host.layout().count()) if host.layout().itemAt(i).widget()],
        "host_minimum_height": host.minimumHeight(),
        "host_maximum_height": host.maximumHeight(),
        "host_size_hint_height": host.sizeHint().height(),
        "host_layout_height": host.layout().totalHeightForWidth(host.width()),
        "timeline": _rect_in(timeline, selector),
        "header": _rect_in(header, selector),
        "navigation": _rect_in(strip, selector),
        "tabs": _rect_in(tabs, selector),
        "timeline_minimum_height": timeline.minimumHeight(),
        "timeline_maximum_height": timeline.maximumHeight(),
        "timeline_size_hint_height": timeline.sizeHint().height(),
        "timeline_content_height": timeline.layout().totalHeightForWidth(timeline.width()),
        "navigation_size_hint_height": strip.sizeHint().height(),
        "hover_expanded": bool(timeline._hover_expanded),
        "host_visible": host.isVisible(),
        "active_tab": tabs.currentIndex(),
        "children": {
            label: {
                "rect": _rect_in(widget, timeline),
                "visible": widget.isVisible(),
                "size_hint_height": widget.sizeHint().height(),
                "minimum_height": widget.minimumHeight(),
                "maximum_height": widget.maximumHeight(),
            }
            for label, widget in children.items()
        },
    }
    if ex.parameters.get("screenshots", True):
        row["screenshot"] = ex.screenshot("timeline-layout-" + name)
    ex.final_evidence.setdefault("states", []).append(row)

    if not host_visible:
        good = not host.isVisible() and not timeline.isVisible()
    else:
        # A visible timeline must occupy only its content and remain entirely
        # above the active tab. Check every control rather than trusting pixels.
        required_height = row["timeline_content_height"]
        if required_height < 0:
            required_height = row["timeline_size_hint_height"]
        good = (host.isVisible() and timeline.isVisible()
                and _contained(timeline, host)
                and _contained(header, timeline)
                and _contained(strip, timeline)
                and all(_contained(control, header) for control in controls)
                and all(_contained(child, timeline) for child in
                        (timeline.track_layer, timeline.selection_summary,
                         timeline.selection_list_editor, timeline.timeline_range_scrollbar)
                        if child.isVisible())
                and host.height() <= timeline.height() + 2
                and required_height - 1 <= timeline.height() <= required_height + 8
                and host.geometry().bottom() < tabs.geometry().top())
        if expanded is not None:
            good = (good and timeline._hover_expanded is expanded
                    and strip.height() >= strip.sizeHint().height() - 1)
    ex.check("Timeline geometry: " + name, True, row, matches=good)


def _host_geometry_ready(ex):
    """A tab/hover change is complete only after Qt lays out the resized strip."""
    host = ex.selector.capture_timeline_host
    timeline = ex.timeline
    tabs = ex.selector.capture_tabs
    return (host.isVisible() and timeline.isVisible()
            and _contained(timeline, host)
            and host.height() <= timeline.height() + 2
            and host.geometry().bottom() < tabs.geometry().top())


def _click_tab(tabs, page):
    index = tabs.indexOf(page)
    if index < 0:
        raise AssertionError("Expected Capture tab is absent")
    QTest.mouseClick(tabs.tabBar(), Qt.MouseButton.LeftButton,
                     pos=tabs.tabBar().tabRect(index).center())
    if tabs.currentWidget() is not page:
        raise AssertionError("Capture tab did not activate")


def _move_desktop_pointer(widget, point):
    """Deliver hover and move the cursor the Timeline timer actually reads."""
    QCursor.setPos(widget.mapToGlobal(point))
    QTest.mouseMove(widget, point)
    if not widget.rect().contains(widget.mapFromGlobal(QCursor.pos())):
        raise PrerequisiteUnavailable(
            'Управляемый рабочий стол не принял положение курсора для проверки Timeline'
        )


def timeline_layout(ex):
    selector = ex.selector
    # Hover uses the real desktop cursor; the test panel or another application
    # must not cover the Selector when Qt is expected to deliver Enter events.
    selector.raise_()
    selector.activateWindow()
    yield ex.wait(selector.isActiveWindow, "Selector owns the desktop hover test", 4)
    original_cursor = QCursor.pos()
    ex.defer(QCursor.setPos, original_cursor)
    dock_was_visible = selector.capture_dock.isVisible()
    selector.ensure_capture_ui(show=True)
    ex.defer(selector.capture_dock.setVisible, dock_was_visible)
    tabs = selector.capture_tabs
    original_tab = tabs.currentWidget()
    ex.defer(tabs.setCurrentWidget, original_tab)
    title_button = selector.capture_dock_title_bar._timeline_button
    timeline_was_visible = title_button.isChecked()
    ex.defer(selector.capture_timeline_host.setVisible, timeline_was_visible)
    ex.defer(selector.capture_dock_title_bar.set_timeline_visible, timeline_was_visible)
    if not title_button.isChecked():
        QTest.mouseClick(title_button, Qt.MouseButton.LeftButton)
    _click_tab(tabs, selector.screen_capture_widget)

    timeline = ex.timeline = selector.screen_capture_widget.get_timeline_presentation_host()
    if not all(hasattr(timeline, name) for name in
               ("header_bar", "timeline_canvas", "_hover_expanded")):
        raise AssertionError("The composed Capture dock lacks the advanced Timeline")
    yield ex.settle(0.25)
    _geometry(ex, "startup")

    _move_desktop_pointer(tabs.tabBar(), tabs.tabBar().rect().center())
    yield ex.wait(lambda: not timeline._hover_expanded,
                  "Timeline collapsed outside the pointer", 4)
    yield ex.settle(0.1)
    _geometry(ex, "collapsed", expanded=False)

    _move_desktop_pointer(timeline.timeline_canvas, QPoint(30, 3))
    yield ex.wait(lambda: timeline._hover_expanded,
                  "Timeline expanded on hover", 4)
    yield ex.settle(0.1)
    _geometry(ex, "hover-expanded", expanded=True)

    for cycle in range(2):
        QTest.mouseClick(title_button, Qt.MouseButton.LeftButton)
        yield ex.wait(lambda: not selector.capture_timeline_host.isVisible(),
                      "Timeline hidden from dock title", 4)
        _geometry(ex, f"title-hidden-{cycle}", host_visible=False)
        QTest.mouseClick(title_button, Qt.MouseButton.LeftButton)
        yield ex.wait(selector.capture_timeline_host.isVisible,
                      "Timeline shown from dock title", 4)
        yield ex.settle(0.1)
        _geometry(ex, f"title-shown-{cycle}")

    for name, page in (("processing", selector.cv_panel_scroll),
                       ("capture", selector.screen_capture_widget)):
        before = _layout_diagnostics(selector)
        _click_tab(tabs, page)
        after_click = _layout_diagnostics(selector)
        yield ex.wait(lambda: _host_geometry_ready(ex),
                      "Tab and Timeline completed their queued layout", 4)
        ex.final_evidence.setdefault("tab_layout_transitions", []).append({
            "tab": name,
            "before": before,
            "after_click": after_click,
            "after_queued_pass": _layout_diagnostics(selector),
        })
        _geometry(ex, "tab-" + name)

    original_geometry = selector.saveGeometry()
    ex.defer(selector.restoreGeometry, original_geometry)
    original_width = selector.width()
    selector.resize(950, 820)
    yield ex.settle(0.25)
    ex.check("Selector reaches narrow layout", True,
             {"original_width": original_width, "narrow_width": selector.width()},
             matches=selector.width() <= original_width - 200)
    _move_desktop_pointer(tabs.tabBar(), tabs.tabBar().rect().center())
    yield ex.wait(lambda: not timeline._hover_expanded,
                  "Narrow Timeline collapsed outside the pointer", 4)
    yield ex.settle(0.1)
    _geometry(ex, "narrow-collapsed", expanded=False)
    _move_desktop_pointer(timeline.timeline_canvas, QPoint(30, 3))
    yield ex.wait(lambda: timeline._hover_expanded,
                  "Narrow Timeline expanded on hover", 4)
    yield ex.settle(0.1)
    _geometry(ex, "narrow-hover-expanded", expanded=True)
    QTest.mouseClick(title_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: not selector.capture_timeline_host.isVisible(),
                  "Narrow Timeline hidden from dock title", 4)
    _geometry(ex, "narrow-title-hidden", host_visible=False)
    QTest.mouseClick(title_button, Qt.MouseButton.LeftButton)
    yield ex.wait(selector.capture_timeline_host.isVisible,
                  "Narrow Timeline shown from dock title", 4)
    yield ex.settle(0.1)
    _geometry(ex, "narrow-title-shown")

    yield from _frame_scope_and_hover_preview(ex)

    evidence_path = ex.output / "timeline-layout-evidence.json"
    evidence_path.write_text(json.dumps(ex.final_evidence["states"],
                                        ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["evidence_path"] = str(evidence_path)


# Solid BGR colours make the popup pixels identify the exact source frame.
_HOVER_FRAME_COLOURS = ((40, 40, 220), (40, 200, 40), (220, 90, 30))


def _hover_fixture(ex):
    directory = ex.output / "timeline-hover-input"
    directory.mkdir()
    paths = []
    for index, colour in enumerate(_HOVER_FRAME_COLOURS):
        image = np.full((360, 640, 3), colour, dtype=np.uint8)
        path = directory / f"frame-{index:02d}.png"
        if not cv2.imwrite(str(path), image):
            raise AssertionError("Could not write the owned Timeline hover fixture")
        paths.append(path)
    return paths


def _marker_point(timeline, frame):
    rectangle = timeline.timeline_canvas.frame_marker_rect(frame)
    if rectangle.isEmpty():
        raise AssertionError(f"Timeline frame {frame + 1} has no visible marker")
    return rectangle.center().toPoint()


def _popup_state(timeline):
    popup = timeline._hover_preview.popup
    pixmap = popup.image_label.pixmap()
    centre = None
    if pixmap is not None and not pixmap.isNull():
        image = pixmap.toImage()
        colour = image.pixelColor(image.width() // 2, image.height() // 2)
        centre = [colour.blue(), colour.green(), colour.red()]
    strip_top = timeline.timeline_canvas.mapToGlobal(QPoint(0, 0)).y()
    screen = timeline.timeline_canvas.screen().availableGeometry()
    geometry = popup.frameGeometry()
    return {
        "visible": popup.isVisible(),
        "caption": popup.caption.text(),
        "centre_bgr": centre,
        "pixmap_size": None if centre is None else [pixmap.width(), pixmap.height()],
        "label_size": [popup.image_label.width(), popup.image_label.height()],
        "geometry": [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
        "above_strip": geometry.bottom() < strip_top,
        "inside_screen": screen.contains(geometry),
        "active_window": popup.isActiveWindow(),
        "accepts_focus": popup.focusPolicy() != Qt.FocusPolicy.NoFocus,
    }


def _shows_frame(timeline, frame):
    state = _popup_state(timeline)
    expected = list(_HOVER_FRAME_COLOURS[frame])
    return (state["visible"] and state["caption"].endswith(str(frame + 1))
            and state["centre_bgr"] is not None
            and all(abs(a - b) <= 6 for a, b in zip(state["centre_bgr"], expected)))


def _set_popup_preference(toolbar, enabled):
    action = toolbar.hover_popup_preview_action
    if action.isChecked() != bool(enabled):
        action.trigger()


def _frame_scope_and_hover_preview(ex):
    """Owned frames: branch filter, explicit full view and the hover popup."""
    from .cv_frame_trials import _TrialCaptureScope

    selector, timeline = ex.selector, ex.timeline
    widget = selector.screen_capture_widget
    toolbar = timeline.header_bar.presentation_toolbar
    graph = selector.info_panel_controller.view.element_graph
    # ExitStack is LIFO: the scope restores the empty Capture last.
    ex.scope = _TrialCaptureScope(ex)
    ex.defer(graph.set_show_all, bool(graph.graph_view.show_all))
    ex.defer(_set_popup_preference, toolbar, toolbar.hover_popup_preview_action.isChecked())
    if graph.graph_view.show_all:
        graph.set_show_all(False)
    ex.scope.import_images(_hover_fixture(ex))
    yield ex.wait(lambda: widget.get_frame_count() == 3 and timeline._state.frame_count == 3,
                  "Owned Capture Timeline contains three image frames", 6)
    yield ex.settle(0.15)

    # New frames carry no Canvas markup: the branch view is empty, the
    # playhead stays on frame 1 and says why it has no cell on the strip.
    projection = timeline.frame_projection
    scope = {"filtered": projection.is_filtered, "shown": projection.display_count,
             "total": timeline._state.frame_count,
             "count_text": toolbar.frame_scope_count_label.text(),
             "hidden_playhead_visible": toolbar.hidden_playhead_button.isVisible(),
             "hidden_playhead_text": toolbar.hidden_playhead_button.text(),
             "show_all_visible": toolbar.full_timeline_button.isVisible()}
    ex.check("Markup view hides unannotated frames and names the hidden playhead", True, scope,
             matches=(scope["filtered"] and scope["shown"] == 0 and scope["total"] == 3
                      and scope["count_text"].replace(" ", "") == "0/3"
                      and scope["hidden_playhead_visible"] and "1" in scope["hidden_playhead_text"]
                      and scope["show_all_visible"]))
    current_before = timeline._state.current_frame

    QTest.mouseClick(toolbar.full_timeline_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: not timeline.frame_projection.is_filtered
                  and timeline.frame_projection.display_count == 3,
                  "Show all frames restored the complete Timeline", 4)
    yield ex.settle(0.15)
    scope = {"count_text": toolbar.frame_scope_count_label.text(),
             "button_checked": toolbar.full_timeline_button.isChecked(),
             "graph_show_all": bool(graph.graph_view.show_all),
             "graph_button_checked": graph.full_graph_button.isChecked(),
             "hidden_playhead_visible": toolbar.hidden_playhead_button.isVisible(),
             "current_frame": timeline._state.current_frame}
    ex.check("Show all frames is one Timeline/graph mode and keeps the playhead", True, scope,
             matches=(scope["count_text"].replace(" ", "") == "3/3" and scope["button_checked"]
                      and scope["graph_show_all"] and scope["graph_button_checked"]
                      and not scope["hidden_playhead_visible"]
                      and scope["current_frame"] == current_before))

    _set_popup_preference(toolbar, True)
    strip = timeline.timeline_canvas
    # Enter first: hover expansion resizes the strip before markers are read.
    _move_desktop_pointer(strip, QPoint(30, 3))
    yield ex.wait(lambda: timeline._hover_expanded, "Timeline expanded before frame hover", 4)
    yield ex.settle(0.15)
    selection_before = asdict(widget.get_timeline_selection_snapshot())
    focus_before = QApplication.focusWidget()
    ex.final_evidence["hover_preview"] = rows = []
    for frame in (1, 2):
        _move_desktop_pointer(strip, _marker_point(timeline, frame))
        yield ex.wait(lambda frame=frame: _shows_frame(timeline, frame),
                      f"Hover popup shows the exact image of frame {frame + 1}", 6)
        state = {"frame": frame, **_popup_state(timeline),
                 "current_frame": timeline._state.current_frame,
                 "selection_unchanged": asdict(widget.get_timeline_selection_snapshot()) == selection_before,
                 "focus_unchanged": QApplication.focusWidget() is focus_before}
        rows.append(state)
        ex.check(f"Hover popup for frame {frame + 1} is read-only and placed above the strip",
                 True, state,
                 matches=(state["above_strip"] and state["inside_screen"]
                          and not state["active_window"] and not state["accepts_focus"]
                          and state["current_frame"] == current_before
                          and state["selection_unchanged"] and state["focus_unchanged"]))

    popup = timeline._hover_preview.popup
    _set_popup_preference(toolbar, False)
    disabled = {"popup_visible": popup.isVisible(),
                "persisted": bool(timeline._settings.hover_popup_preview)}
    _move_desktop_pointer(strip, _marker_point(timeline, 0))
    yield ex.settle(0.35)
    disabled["popup_visible_after_hover"] = popup.isVisible()
    ex.check("Disabling the popup closes it and suppresses new hover requests", True, disabled,
             matches=not any(disabled.values()))
    _set_popup_preference(toolbar, True)
    _move_desktop_pointer(strip, _marker_point(timeline, 0) + QPoint(1, 0))
    yield ex.wait(lambda: _shows_frame(timeline, 0),
                  "Re-enabled popup shows frame 1 under the pointer", 6)
    _move_desktop_pointer(selector.capture_tabs.tabBar(),
                          selector.capture_tabs.tabBar().rect().center())
    yield ex.wait(lambda: not popup.isVisible(), "Leaving the strip dismisses the popup", 4)
    ex.check("Hover preview left Capture navigation untouched", True,
             {"current_frame": timeline._state.current_frame},
             matches=timeline._state.current_frame == current_before)
    yield from _frame_markup_and_presentation_modes(ex)


def _click_marker(ex, timeline, frame):
    """One ordinary click: Capture navigates, no tab or selection changes."""
    strip = timeline.timeline_canvas
    point = _marker_point(timeline, frame)
    _move_desktop_pointer(strip, point)
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point)
    frames = ex.selector.screen_capture_widget.controller.model.frame_manager
    yield ex.wait(lambda: frames.get_current_frame_number() == frame
                  and _canvas_frame(ex) == frame
                  and getattr(ex.selector.capture_bridge, "_loading_frame", None) is None,
                  f"Timeline click shows frame {frame + 1} on Canvas", 8)


def _ref_frames(ex, token):
    from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
    ref = parse_source_frame_ref(token)
    if ref is None:
        return ()
    mapping = ex.selector.screen_capture_widget.controller.model.frame_manager.timeline_mapping_service()
    return tuple(sorted(item.timeline_frame_index for item in mapping.project_source_ref(ref)))


def _canvas_frame(ex):
    # Canvas loads the clicked frame asynchronously; its source lineage, not
    # the Capture playhead, proves which frame new regions will reference.
    frames = _ref_frames(ex, str(getattr(ex.canvas.image_source, "frame_ref", "") or ""))
    return frames[0] if len(frames) == 1 else None


def _frame_markup_state(ex):
    selector = ex.selector
    highlight = selector.frame_markup_highlight
    view = selector.info_panel_controller.view
    return {
        "frame": selector.screen_capture_widget.controller.model.frame_manager.get_current_frame_number(),
        "presenter": list(highlight.element_ids),
        "canvas": sorted(ex.canvas.view.frame_markup_highlight_ids),
        "tree": sorted(view.element_tree.frame_markup_ids),
        "graph": list(view.element_graph.graph_view.frame_markup_node_ids),
        "capture_tab": selector.capture_tabs.currentIndex(),
        "selection": str(getattr(ex.canvas.selection_subject, "id", "") or ""),
    }


def _frame_markup_and_presentation_modes(ex):
    """Frame clicks mark that frame's regions in Canvas, tree and graph."""
    from screen_selector.selector.application.canvas.source_identity import source_properties

    selector, timeline = ex.selector, ex.timeline
    view = selector.info_panel_controller.view
    tree, graph = view.element_tree, view.element_graph.graph_view
    regions = {}
    for frame, bounds in ((1, (40, 40, 220, 180)), (2, (300, 120, 520, 300))):
        yield from _click_marker(ex, timeline, frame)
        subject = ex.scene.add("ordinary", bounds, name=f"Frame {frame + 1} region", publish=False)
        element = ex.scene.frame(subject)
        # The production lineage of programmatic regions binds the shown frame.
        element.properties.update(source_properties(ex.canvas))
        ex.scene.publish()
        regions[frame] = subject.id
    ex.final_evidence["frame_markup_regions"] = {str(k + 1): v for k, v in regions.items()}
    placements = {frame: _ref_frames(ex, ex.scene.frame(ex.scene.subject("ordinary", value))
                                     .properties.get("geometry_source_frame_ref"))
                  for frame, value in regions.items()}
    ex.check("Created regions carry the exact source frame of their Timeline frame",
             {str(frame): [frame] for frame in regions}, {str(k): list(v) for k, v in placements.items()},
             matches=all(placements[frame] == (frame,) for frame in regions))

    tab_before = selector.capture_tabs.currentIndex()
    view.show_element_tree_tab()
    rows = ex.final_evidence["frame_markup"] = []
    for frame in (1, 2, 0, 1):
        yield from _click_marker(ex, timeline, frame)
        expected = [regions[frame]] if frame in regions else []
        yield ex.wait(lambda expected=expected: _frame_markup_state(ex)["presenter"] == expected
                      and _frame_markup_state(ex)["canvas"] == expected,
                      f"Frame {frame + 1} markup is highlighted", 4)
        state = _frame_markup_state(ex)
        item_marked = {
            identifier: tree.element_item_map[identifier].background(0).color() == tree.FRAME_MARKUP_BACKGROUND
            for identifier in regions.values() if identifier in tree.element_item_map}
        state["tree_rows_marked"] = item_marked
        rows.append(state)
        ex.check(f"Frame {frame + 1}: Canvas, tree and graph mark exactly its regions", True, state,
                 matches=(state["tree"] == expected and state["graph"] == expected
                          and all(marked == (identifier in expected) for identifier, marked in item_marked.items())
                          and state["capture_tab"] == tab_before))

    # The graph displays the same mark in its page, not only in Python state.
    view.show_element_graph()
    yield ex.wait(lambda: graph._web is None or graph._page_ready, "Element graph page is ready", 20)
    if graph._web is not None:
        from .project_performance import _javascript
        yield ex.settle(0.3)
        marked = yield from _javascript(ex, graph, "JSON.stringify(Array.from(document.querySelectorAll('.node.frame-markup')).map(n => n.dataset.id))")
        ex.check("Graph page marks the current frame's node", [regions[1]], json.loads(marked),
                 matches=json.loads(marked) == [regions[1]])
    else:
        ex.final_evidence["graph_page"] = "Qt WebEngine is unavailable; Python graph state checked"

    # Navigating from the marked tree row selects that region; Timeline stays.
    view.show_element_tree_tab()
    yield ex.settle(0.15)
    item = tree.element_item_map[regions[1]]
    tree.scrollToItem(item)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=tree.visualItemRect(item).center())
    yield ex.wait(lambda: _frame_markup_state(ex)["selection"] == regions[1],
                  "Tree row navigation selects the frame's region on Canvas", 4)
    state = _frame_markup_state(ex)
    ex.check("Tree navigation keeps the frame, its highlight and the Capture tab", True, state,
             matches=(state["frame"] == 1 and state["canvas"] == [regions[1]]
                      and state["capture_tab"] == tab_before))

    yield from _presentation_modes(ex, regions)


def _presentation_modes(ex, regions):
    timeline = ex.timeline
    toolbar = timeline.header_bar.presentation_toolbar
    modes = toolbar.presentation_mode_actions
    strip = timeline.timeline_canvas
    original = toolbar.presentation_mode()
    ex.defer(lambda: modes[original].trigger())
    away = ex.selector.capture_tabs.tabBar()
    def state():
        return {"compact": bool(timeline._compact_mode), "expanded": bool(timeline._hover_expanded)}

    for mode in ("expanded", "compact", "on_hover"):
        modes[mode].trigger()
        yield ex.settle(0.2)
        expected = {
            "expanded": ({"compact": False, "expanded": True}, {"compact": False, "expanded": True}),
            "compact": ({"compact": True, "expanded": False}, {"compact": True, "expanded": False}),
            "on_hover": ({"compact": True, "expanded": False}, {"compact": True, "expanded": True}),
        }[mode]
        _move_desktop_pointer(away, away.rect().center())
        yield ex.wait(lambda: state() == expected[0], f"{mode}: state away from the strip", 3)
        away_state = state()
        _move_desktop_pointer(strip, QPoint(30, 3))
        if expected[1]["expanded"] != expected[0]["expanded"]:
            yield ex.wait(lambda: state() == expected[1], f"{mode}: hover changes the strip", 3)
        else:
            # Longer than the 500 ms hover-expansion delay: no change may follow.
            yield ex.settle(0.8)
        hover_state = state()
        row = {"mode": mode, "away": away_state, "hover": hover_state,
               "setting": timeline.presentation_controller.settings.presentation_mode
               if getattr(timeline, "presentation_controller", None) else None}
        ex.final_evidence.setdefault("presentation_modes", []).append(row)
        ex.check(f"Timeline presentation mode {mode}", expected, (away_state, hover_state),
                 matches=(away_state, hover_state) == expected)
        if mode != "compact":
            yield from _click_marker(ex, timeline, 2)
            yield ex.wait(lambda: list(ex.selector.frame_markup_highlight.element_ids) == [regions[2]],
                          f"Frame markup still follows clicks in {mode} mode", 4)
        if ex.parameters.get("screenshots", True):
            ex.final_evidence.setdefault("presentation_mode_screenshots", []).append(
                ex.screenshot("timeline-mode-" + mode))


def create_execution(context, *, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id="capture.timeline-layout",
                                parameters=parameters, journey=timeline_layout,
                                parent=parent, prepare=False)
