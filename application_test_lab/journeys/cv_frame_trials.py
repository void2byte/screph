"""Selected-frame trials through the composed Selector and native Qt menus.

Fixture import and draft restoration use owner APIs. Trial execution, result
navigation, save, clear and reopen use the actual controls; no CV runner is
replaced. Expected pixels come from independent OpenCV operations.
"""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QMenu
from shiboken6 import isValid

from .base import LiveJourneyExecution, PrerequisiteUnavailable
from ..program_overview.capture_scope import ProjectCaptureScope
from ..state_audit import canvas_signature


SCENARIO_ID = "cv.timeline-frame-trials"
PARAMS = {"threshold1": 45, "threshold2": 135, "blur": 3,
          "aperture_size": 3, "l2gradient": False, "output_mode": ["binary"]}


def _pixels(image):
    if image is None or image.isNull():
        raise AssertionError("Expected an actual computed preview image")
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
        image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(
            image.height(), image.width(), 4).copy()


def _digest(array):
    if array is None:
        return None
    array = np.ascontiguousarray(array)
    return {"shape": list(array.shape), "dtype": str(array.dtype),
            "sha256": sha256(array.tobytes()).hexdigest()}


def _preview_matches(ex, expected):
    image = ex.panel.preview_selection.image
    return (isinstance(image, QImage) and not image.isNull()
            and np.array_equal(_pixels(image), expected))


def _expected(image, *, pipeline, blur=3):
    # Intentionally independent of vision.frame_operations and the trial runner.
    if pipeline:
        image = cv2.medianBlur(image, 3)
    if blur:
        image = cv2.GaussianBlur(image, (blur, blur), 0)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = cv2.Canny(gray, 45, 135, apertureSize=3, L2gradient=False)
    return np.dstack((mask, mask, mask, np.full_like(mask, 255)))


def _draft_config(ex):
    from screen_selector.cv.panel.constants import snapshot_algo_mode_selection
    from screen_selector.cv.pipeline.models import serialize_pipeline_spec
    from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
    return {"mode": snapshot_algo_mode_selection(ex.panel),
            "params": deepcopy(ex.panel.method_params_editor.get_params()),
            "full_image": ex.panel.apply_to_full_image_chk.isChecked(),
            "pipeline": serialize_pipeline_spec(ex.panel.pipeline_editor.get_spec()),
            "graph": serialize_graph_spec(ex.panel.pipeline_editor.get_graph_spec())}


def _begin_scene(ex, key, target=None):
    method = getattr(ex, "begin_visual_scene", None)
    if method is not None:
        yield from method(key, target)


def _end_scene(ex):
    method = getattr(ex, "end_visual_scene", None)
    if method is not None:
        yield from method()


def _standard_choice(ex, combo, value, *, accepted=None):
    """Use the standard combo arrow after pending layout/preset saves settle."""
    from ..demo_choices import _choice_index
    if hasattr(ex, "presentation"):
        from ..demo_choices import choose_combo
        yield from choose_combo(ex.presentation, combo, value, move=ex.presentation.point, accepted=accepted)
        return
    ex.actions.reveal(combo)
    yield ex.wait(lambda: combo.isVisible() and not combo.visibleRegion().isEmpty(),
                  "Combo geometry is available for native input")
    _choice_index(combo, value, Qt.ItemDataRole.UserRole)
    combo.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton,
                     pos=QPoint(combo.width() - 8, combo.height() // 2))
    view = combo.view()
    activated, pressed = [], []
    def activation(index):
        activated.append(index)
    def item_press(index):
        pressed.append(index.row())
    combo.activated.connect(activation)
    view.pressed.connect(item_press)
    try:
        yield ex.wait(view.isVisible, "Native combo popup is visible", 5)
        _index, model_index = _choice_index(combo, value, Qt.ItemDataRole.UserRole)
        view.doItemsLayout()
        view.scrollTo(model_index)
        rectangle = view.visualRect(model_index).intersected(view.viewport().rect())
        if rectangle.isEmpty():
            raise AssertionError("Native combo item is outside the popup")
        # QComboBox suppresses the first immediate mouse release after opening
        # on Windows. Commit the visible row with its native keyboard path.
        QTest.keyClick(view, Qt.Key.Key_Home)
        for _row in range(_index):
            QTest.keyClick(view, Qt.Key.Key_Down)
        QTest.keyClick(view, Qt.Key.Key_Return)
    finally:
        combo.hidePopup()
        combo.activated.disconnect(activation)
        view.pressed.disconnect(item_press)
    matches = accepted() if accepted is not None else combo.currentData() == value
    ex.check("Native combo triggered and accepted its semantic choice", value,
             {"current": combo.currentData(), "activated": activated, "pressed_rows": pressed,
              "semantic_postcondition": bool(matches)},
             matches=bool(activated or pressed) and matches)


def _fixture(ex):
    directory = ex.output / "trial-input"
    directory.mkdir()
    images, paths = [], []
    for index in range(3):
        image = np.full((360, 640, 3), (23, 31, 39), dtype=np.uint8)
        cv2.rectangle(image, (65 + index * 55, 55), (250 + index * 45, 220),
                      (210, 170, 55), -1)
        cv2.circle(image, (470 - index * 38, 180 + index * 15), 38 + index * 7,
                   (70, 220, 245), -1)
        cv2.line(image, (40, 300 - index * 20), (580, 275), (240, 240, 240), 5)
        path = directory / f"frame-{index:02d}.png"
        if not cv2.imwrite(str(path), image):
            raise AssertionError("Could not write the owned frame fixture")
        images.append(image)
        paths.append(path)
    ex.final_evidence["input"] = [{"index": index, "path": str(path), **_digest(image)}
                                  for index, (path, image) in enumerate(zip(paths, images))]
    return paths, images


class _TrialCaptureScope(ProjectCaptureScope):
    """Synchronous finite image-file imports with exact Capture ownership."""

    def import_images(self, paths):
        if self.closed or self._owned_binding is not None:
            raise RuntimeError("Trial Capture scope was already used")
        self._require_idle()
        self._require_empty()
        for path in paths:
            path.resolve(strict=True).relative_to(self.ex.output.resolve())
        try:
            accepted = self.source.replace_media_sources([str(path) for path in paths])
        finally:
            self._owned_binding = self._binding()
            self._owned_settings = self._settings_binding()
        if not accepted or self.widget.get_frame_count() != len(paths):
            raise AssertionError("Capture did not synchronously import the three image files")
        self._require_idle()


def _point(timeline, index):
    strip = timeline.timeline_canvas
    rectangle = strip.frame_marker_rect(index)
    if rectangle.isEmpty():
        raise AssertionError("The requested fixture frame is outside the visible Timeline")
    point = rectangle.center().toPoint()
    if not strip.rect().contains(point):
        raise AssertionError("The requested frame has no clickable Timeline marker")
    return point


def _select_frames(ex, first=0, last=2):
    timeline, strip = ex.timeline, ex.timeline.timeline_canvas
    tool = timeline.header_bar.presentation_toolbar.selection_tool
    if not tool.isChecked():
        yield from ex.actions.click(tool)
    if hasattr(ex, "presentation"):
        yield from ex.presentation.point(strip, position=lambda: _point(timeline, first))
    # Revealing the dock can resize the timeline. Resolve after that barrier,
    # and use the same current projection for both native input and the cursor.
    start, end = _point(timeline, first), _point(timeline, last)
    evidence = {"first": first, "last": last, "start": list(start.toTuple()),
                "end": list(end.toTuple()), "started": [], "finished": []}
    ex.final_evidence.setdefault("timeline_selection_gestures", []).append(evidence)
    def started(anchor, additive):
        evidence["started"].append([anchor, additive])
    def finished(anchor, current, additive):
        evidence["finished"].append([anchor, current, additive])
    strip.interval_selection_started.connect(started)
    strip.interval_selection_finished.connect(finished)
    def position(progress):
        start, end = _point(timeline, first), _point(timeline, last)
        point = QPointF(start) + (QPointF(end) - QPointF(start)) * progress
        return point
    def send(kind, point, button, buttons):
        event = QMouseEvent(kind, point, QPointF(strip.mapToGlobal(QPoint())) + point,
                           button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(strip, event)
    def move(progress):
        send(QEvent.Type.MouseMove, position(progress), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    try:
        send(QEvent.Type.MouseButtonPress, QPointF(start), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        if hasattr(ex, "presentation"):
            from ..guided_tour.visibility import PositionedTarget, VisibleTarget
            # Admit the real drag before yielding to refresh/recording timers.
            # A pending click is not yet an owner-managed interval gesture.
            distance = max(abs(end.x() - start.x()), abs(end.y() - start.y()), 1)
            launch = min(1., 4. / distance)
            move(launch)
            if not evidence["started"]:
                raise AssertionError("Native Timeline did not accept the interval-selection drag")
            def fraction(progress):
                return launch + (1. - launch) * progress
            ex.presentation.cursor.trace(
                lambda progress: VisibleTarget(PositionedTarget(strip,
                    lambda: position(fraction(progress)).toPoint()), ex.presentation.host),
                round(ex.presentation.timing.drag * 1000), on_progress=lambda progress: move(fraction(progress)),
                reduced_motion=ex.parameters.get("reduced_motion", False))
            yield ex.wait(lambda: not ex.presentation.cursor.tracing, "Native Timeline selection drag completed", 8)
            if ex.presentation.cursor.trace_error:
                raise RuntimeError(ex.presentation.cursor.trace_error)
        else:
            move(1.)
        evidence["mode_before_release"] = strip.interaction_mode
    finally:
        if hasattr(ex, "presentation") and ex.presentation.cursor.tracing:
            ex.presentation.cursor.stop(keep_position=True)
        send(QEvent.Type.MouseButtonRelease, QPointF(_point(timeline, last)),
             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        strip.interval_selection_started.disconnect(started)
        strip.interval_selection_finished.disconnect(finished)
    selected = ex.selector.screen_capture_widget.get_selected_timeline_frame_ranges()
    evidence.update(selected=[list(row) for row in selected], mode_after_release=strip.interaction_mode)
    ex.check("Timeline drag selects exactly the requested real frame subset", [[first, last]],
             [list(row) for row in selected], matches=selected == ((first, last),))


def _menu_path(menu, name):
    for action in menu.actions():
        if action.objectName() == name:
            return [(menu, action)]
        if action.menu() is not None:
            child = _menu_path(action.menu(), name)
            if child:
                return [(menu, action), *child]
    return []


def _menu_click(ex, name, *, gear=False):
    """Choose a real QAction through QMenu's native keyboard navigation."""
    # Timeline and parameter demonstrations resize/scroll the same lower dock.
    # Reveal the actual opener again after those actions, then start the menu
    # timer: a previously visible gear can now be outside its scroll viewport.
    control = ex.panel.frame_trial_controls.settings if gear else ex.timeline.timeline_canvas
    if hasattr(ex, "presentation"):
        yield from ex.presentation.point(control)
    else:
        ex.actions.reveal(control)
    state = {"triggered": False, "error": "", "root": None, "target": None,
             "selecting": False, "before_action": None, "visible_menu": None,
             "opened_at": None, "selected_at": None, "holds": []}
    timing = getattr(ex, "menu_timing", None)
    reading_hold = timing.region_dwell if timing is not None else 0.
    selection_hold = timing.before_click if timing is not None else 0.
    timer = QTimer(ex)
    timer.setInterval(25)
    deadline = monotonic() + 5 + 6 * (reading_hold + selection_hold)

    def triggered(_checked=False):
        state["triggered"] = True

    def readiness():
        owner = getattr(ex, "trials", None)
        jobs = getattr(getattr(ex.panel, "context_ports", None), "jobs", None)
        return {"owner_running": bool(owner and owner.is_running),
                "cv_lane_running": bool(jobs and jobs.is_running)}

    def click_visible():
        if state["selecting"]:
            return
        state["selecting"] = True
        try:
            if ex.cancel_requested:
                raise RuntimeError("Frame-trial menu selection cancelled")
            popup = QApplication.activePopupWidget()
            if monotonic() > deadline:
                raise AssertionError("Timeline menu action did not become visible: " + name)
            if not isinstance(popup, QMenu):
                return
            if state["root"] is None:
                state["root"] = popup
            if state["visible_menu"] is not popup:
                state.update(visible_menu=popup, opened_at=monotonic(), selected_at=None)
            if monotonic() - state["opened_at"] < reading_hold:
                return
            path = _menu_path(popup, name)
            if not path:
                raise AssertionError("Timeline context menu lacks " + name)
            menu, action = path[0]
            if state["target"] is None:
                state["target"] = path[-1][1]
                state["target"].triggered.connect(triggered)
            if not action.isEnabled() or not action.isVisible():
                raise AssertionError("Timeline action is unavailable: " + name)
            rectangle = menu.actionGeometry(action).intersected(menu.rect())
            if rectangle.isEmpty():
                raise AssertionError("Timeline action has no clickable geometry: " + name)
            # Mouse release on a nested Windows QMenu can dismiss its popup
            # without activating the selected item. Walk the actual menu with
            # Qt keys and verify its active action before committing Return.
            if state["selected_at"] is None:
                QTest.keyClick(menu, Qt.Key.Key_Home)
                for _ in range(len(menu.actions()) + 1):
                    if menu.activeAction() is action:
                        break
                    QTest.keyClick(menu, Qt.Key.Key_Down)
                state["selected_at"] = monotonic()
            if menu.activeAction() is not action:
                raise AssertionError("Native menu navigation did not select " + name)
            if monotonic() - state["selected_at"] < selection_hold:
                return
            state["holds"].append({"menu": menu.objectName(), "action": action.objectName(),
                "visible_s": monotonic() - state["opened_at"],
                "selected_s": monotonic() - state["selected_at"]})
            if len(path) > 1:
                QTest.keyClick(menu, Qt.Key.Key_Right)
                return
            state["before_action"] = readiness()
            if name.startswith("cvTrialOpen_") and any(state["before_action"].values()):
                raise AssertionError("Saved result action reached a busy CV owner/lane: " + str(state["before_action"]))
            timer.stop()
            QTest.keyClick(menu, Qt.Key.Key_Return)
        except Exception as error:
            state["error"] = str(error)
            timer.stop()
            popup = QApplication.activePopupWidget()
            if isinstance(popup, QMenu):
                popup.close()
            if state["root"] is not None:
                state["root"].close()
        finally:
            state["selecting"] = False

    timer.timeout.connect(click_visible)
    timer.start()
    try:
        if gear:
            QTest.mouseClick(control, Qt.MouseButton.LeftButton, pos=control.rect().center())
        else:
            QTest.mouseClick(ex.timeline.timeline_canvas, Qt.MouseButton.RightButton,
                             pos=_point(ex.timeline, 1))
    finally:
        timer.stop()
        timer.deleteLater()
        if state["target"] is not None and isValid(state["target"]):
            state["target"].triggered.disconnect(triggered)
        ex.final_evidence.setdefault("native_menu_actions", []).append({
            "action": name, "triggered": state["triggered"], "before_action": state["before_action"],
            "after_action": readiness(), "error": state["error"], "holds": state["holds"],
            "reading_hold_s": reading_hold, "selection_hold_s": selection_hold})
    if state["error"] or not state["triggered"]:
        raise AssertionError(state["error"] or "Native frame-trial menu did not open: " + name)


def _graph_stage_viewer(ex, selected):
    """Inspect the existing expanded graph and its actual trial node rasters."""
    from screen_selector.cv.pipeline.runtime_preview import runtime_preview_image
    workspace, host = ex.panel.pipeline_editor, ex.panel.pipeline_editor.graph_host
    graph = host.graph_view
    parent, draft, count = host.parentWidget(), _draft_config(ex), len(ex.completed_runs)
    yield from ex.actions.click(workspace.graph_stage_gallery_btn)
    yield ex.wait(lambda: getattr(ex.panel, "_pipeline_stage_gallery_window", None) is not None
                  and ex.panel._pipeline_stage_gallery_window.isVisible(), "Existing expanded graph editor opened")
    window = ex.panel._pipeline_stage_gallery_window
    ex.defer(lambda: window.close() if isValid(window) else None)
    original_host = getattr(ex, "host", None)

    def restore_host():
        if hasattr(ex, "presentation"):
            ex.host = original_host
            ex.presentation.set_host(original_host)

    if hasattr(ex, "presentation"):
        ex.host = window
        ex.presentation.set_host(window)
    try:
        window.showMaximized()
        yield ex.wait(lambda: window.isMaximized() and graph.view.viewport().isVisible(),
                      "Expanded native graph has its final viewport")
        yield from ex.actions.click(host.zoom_fit_btn)
        yield ex.wait(lambda: all(stage_id in graph._node_items
                      and graph._node_items[stage_id]._has_runtime_preview()
                      for stage_id, _expected in selected), "Actual trial node rasters reached the native graph")
        ex.check("Expanded graph hosts the same editable native graph owner", True,
                 {"owner": type(window._attached_editor).__name__, "node_previews": graph._show_node_previews},
                 matches=window._attached_editor is host and graph._show_node_previews)
        viewport = graph.view.viewport()
        rows = []
        for stage_id, pixels in selected:
            node = graph._node_items.get(stage_id)
            image = runtime_preview_image(node._runtime_entry) if node is not None else None
            ex.check("Native graph node displays exact trial intermediate " + stage_id,
                     _digest(pixels), _digest(_pixels(image)) if image is not None else None,
                     matches=node is not None and node._has_runtime_preview() and image is not None
                     and np.array_equal(_pixels(image), pixels))
            bounds = graph.view.mapFromScene(node.sceneBoundingRect()).boundingRect()
            ex.check("Trial graph node is fully visible in the expanded editor " + stage_id, True,
                     {"node_bounds": list(bounds.getRect()), "viewport": list(viewport.rect().getRect())},
                     matches=viewport.visibleRegion().contains(bounds) and bounds.width() >= 100)
            rows.append({"id": stage_id, "node_preview": True, "bounds": list(bounds.getRect()), **_digest(pixels)})
        ex.final_evidence["graph_stage_viewer"] = {"real_editor": True, "trial_run": ex.trials.run_id,
            "frame_index": ex.trials.frame_index, "nodes": rows}
        # Show the graph before describing it and keep it until the entire clip
        # completes. The common image popup is deliberately not this surface.
        yield from _begin_scene(ex, "viewer_graph", viewport)
        for stage_id, _pixels_expected in selected:
            if hasattr(ex, "presentation"):
                node = graph._node_items[stage_id]
                point = graph.view.mapFromScene(node.sceneBoundingRect().center())
                yield from ex.presentation.point(viewport, position=lambda point=point: point)
                yield ex.settle(ex.inspection_timing.region_dwell)
        yield from _end_scene(ex)
        ex.check("Graph inspection keeps the same draft and does not execute CV", True,
                 {"runs": len(ex.completed_runs), "draft_unchanged": _draft_config(ex) == draft},
                 matches=len(ex.completed_runs) == count and _draft_config(ex) == draft)
        yield from ex.actions.click(window.close_button, after_click=restore_host)
    finally:
        restore_host()
    yield ex.wait(lambda: not window.isVisible() and host.parentWidget() is parent and host.isVisible()
                  and not graph._show_node_previews, "Native graph returned to its original panel")
    return rows


def _ordinary(ex):
    panel, canvas = ex.panel, ex.canvas
    source = canvas.image_source
    source_image = source.image if source is not None else None
    return {"canvas": canvas_signature(canvas),
            "source_pixels": _digest(_pixels(source_image)) if source_image is not None else None,
            "image_series": {str(key): [(entry.cv_run_id, entry.image_path)
                                        for entry in value.image_series]
                             for key, value in canvas.elements_map.items()},
            "saved_artifact_bytes": {entry.image_path: sha256(Path(entry.image_path).read_bytes()).hexdigest()
                                     for value in canvas.elements_map.values() for entry in value.image_series
                                     if entry.cv_run_id and entry.image_path},
            "last_mask": _digest(panel.last_mask),
            "recipe": getattr(panel, "_last_execution_recipe_hash", ""),
            "pipeline_trace": id(getattr(panel, "_pipeline_step_previews", None)),
            "undo_index": ex.scene.history.stack.index()}


def _durable_ordinary(ex):
    from screen_selector.selector.persistence.serialization.elements import screen_element_to_dict
    ordinary = _ordinary(ex)
    ordinary.pop("source_pixels")
    ordinary.pop("canvas")
    ordinary["elements"] = {str(key): screen_element_to_dict(value)
                            for key, value in ex.canvas.elements_map.items()}
    ordinary["cv_history"] = [{"id": state.id, "context": deepcopy(state.context_token),
                               "parameters": deepcopy(state.parameters),
                               "recipe": state.execution_recipe_hash, "mask": _digest(state.mask)}
                              for state in ex.panel._history_manager._history]
    return ordinary


def _check_durable(ex, baseline, label, *, after_source_handoff=False):
    actual = _durable_ordinary(ex)
    if after_source_handoff:
        # Ordinary history rebinds to the current visit on unpin. Runtime
        # projections from the old context must not masquerade as fresh output;
        # saved objects, history and artifact bytes remain strictly invariant.
        baseline = dict(baseline)
        for key in ("last_mask", "recipe", "pipeline_trace"):
            baseline.pop(key)
            actual.pop(key)
    ex.check(label, baseline, actual, matches=actual == baseline)


def _pane_state(ex):
    workspace = ex.selector.canvas_workspace
    registry = ex.selector.canvas_presentation_controller
    return {"layout": workspace.layout_mode,
            "panes": [(pane.pane_id, registry.assignment(pane.pane_id)) for pane in workspace.panes()],
            "presentations": sorted(spec.presentation_id for spec in registry.specs())}


def _comparison_rows(ex):
    workspace = ex.selector.canvas_workspace
    registry = ex.selector.canvas_presentation_controller
    rows = []
    for pane in workspace.panes():
        spec = registry.spec(registry.assignment(pane.pane_id))
        if spec is None or spec.provenance.get("purpose") != "frame_trial_review":
            continue
        material = registry.artifact_material(spec.artifact_ref)
        rows.append({"pane": pane.pane_id, "kind": spec.kind.value, "run_id": spec.run_ref,
                     "stale": spec.provenance.get("recipe_stale"),
                     "promotion_allowed": spec.provenance.get("promotion_allowed"),
                     "pixels": _digest(material.payload) if material is not None else None})
    return rows


def _failure_snapshot(ex):
    """Bounded read-only owner evidence, captured before any cleanup signals."""
    owner = ex.trials
    session = owner.pin_session
    source = ex.canvas.image_source
    manifest = owner.manifest or {}
    result = owner.selected_result
    frames = []
    for entry in manifest.get("frames", ())[:8]:
        provenance = entry.get("source") or {}
        recipe = provenance.get("execution_recipe") or {}
        trial = (recipe.get("execution_settings") or {}).get("frame_trial") or {}
        frames.append({
            "index": entry.get("frame_index"), "status": entry.get("status"),
            "error": str(entry.get("error") or "")[:500],
            "recipe_hash": recipe.get("recipe_hash"),
            "source": {key: str(provenance[key])[:320] for key in (
                "canonical_source_ref", "source_frame_ordinal", "asset_id", "asset_revision_id",
                "source_revision", "context_revision") if key in provenance},
            "input": {key: trial[key] for key in (
                "input_sha256", "raw_input_sha256", "source_content_sha256", "roi_rect",
                "source_shape", "frame_index") if key in trial},
        })
    selected = next((row for row in frames if row["index"] == owner.frame_index), None)
    cache = list(session.cache.items())[:8]
    token = getattr(session, "_source_token", None)
    return {
        "owner": {"pinned": owner.pinned, "editable": owner.editable, "viewing": owner.viewing,
                  "run_id": owner.run_id, "is_running": owner.is_running, "frame_index": owner.frame_index,
                  "draft_generation": owner._draft_generation, "run_generation": owner._run_generation,
                  "cv_worker_running": ex.panel.context_ports.jobs.is_running,
                  "preview_worker_running": owner._preview_jobs.is_running,
                  "identity": list(owner._source_identity()),
                  "metrics_text": ex.panel.metrics_label.text()[:500]},
        "pin": {"pending": session.pending, "force_pending": getattr(session, "force_pending", None),
                "pending_batch": getattr(session, "pending_batch", None), "automatic": session.automatic,
                "timer_active": session.timer.isActive(), "generation": session.generation,
                "current_key": str(session.current_key)[:320], "current_frame_ref": session.current_frame_ref[:320],
                "current_rect": list(session.current_rect) if session.current_rect is not None else None,
                "source_token": [value if isinstance(value, (int, float, bool)) else str(value)[:320]
                                 for value in token] if isinstance(token, tuple) else None,
                "cache_count": len(session.cache), "cache_runs": [
                    {"source_key": str(key[0])[:320], "draft_generation": key[1],
                     "roi": list(key[2]) if key[2] is not None else None, "run_id": value[0]}
                    for key, value in cache],
                "batch_cache_count": len(session.batch_cache),
                "batch_run_ids": list(dict.fromkeys(value[0] for value in session.batch_cache.values()))[:8]},
        "actual_canvas": None if source is None else {
            "source_ref": source.source_ref[:320], "frame_ref": source.frame_ref[:320],
            "pixels": _digest(_pixels(source.image))},
        "selected_result": None if result is None else {
            "mode": result.mode, "ui_mode": result.ui_mode, "recipe_hash": result.recipe_hash,
            "mask": _digest(result.frame.mask),
            "preview": _digest(_pixels(result.frame.preview_qimg)) if result.frame.preview_qimg is not None else None,
            "input": selected["input"] if selected is not None else None},
        "manifest": {"state": manifest.get("state"), "saved": manifest.get("saved"),
                     "metadata": {key: manifest.get("metadata", {}).get(key) for key in (
                         "indices", "mode", "ui_mode", "roi_rect", "pinned", "source_key", "draft_generation")},
                     "frame_count": len(manifest.get("frames", ())), "frames": frames},
    }


def _preserve_processing(ex):
    from screen_selector.cv.panel.constants import (MODE_KEY_ROLE,
        get_current_algo_ui_mode, set_current_algo_ui_mode)
    from .cv import choose
    panel, workspace = ex.panel, ex.panel.pipeline_editor
    store = panel.context_ports.settings.parameter_store
    saved = {"mode": get_current_algo_ui_mode(panel),
             "method": panel.single_method_box.currentData(MODE_KEY_ROLE),
             "params": deepcopy(panel.method_params_editor.get_params()),
             "spec": deepcopy(workspace.get_spec()), "graph": deepcopy(workspace.get_graph_spec()),
             "cv_panel": deepcopy(store.get_setting("cv_panel", {}, expected_type=dict)),
             "repository": panel.pipeline_artifact_repository,
             "cache": deepcopy(getattr(panel, "_method_params_by_mode", None)),
             "presets_expanded": workspace.linear_editor.presets_group.isExpanded()}

    def restore():
        restoring = panel._restoring_selection_analysis_state
        panel._restoring_selection_analysis_state = True
        try:
            workspace.hydrate_spec(deepcopy(saved["spec"]), silent=True)
            workspace.set_graph_spec(deepcopy(saved["graph"]))
            choose(panel.single_method_box, saved["method"], MODE_KEY_ROLE)
            set_current_algo_ui_mode(panel, saved["mode"])
            panel.method_params_editor.apply_external_params(saved["params"])
            panel._method_params_by_mode = deepcopy(saved["cache"])
            panel.pipeline_artifact_repository = saved["repository"]
            editor = workspace.linear_editor
            editor._reload_presets()
            editor.presets_group.setExpanded(saved["presets_expanded"])
            editor._flush_pending_pipeline_save()
            workspace._flush_pending_method_flow_save()
            store.set_setting("cv_panel", deepcopy(saved["cv_panel"]))
        finally:
            panel._restoring_selection_analysis_state = restoring
            panel.automatic_compute.invalidate()
    ex.defer(restore)


def _configure_pipeline(ex):
    from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    editor, workspace = ex.panel.pipeline_editor.linear_editor, ex.panel.pipeline_editor
    repository = NamedPipelineRepository(ex.output / "trial-preset-library")
    spec = PipelineSpec(cv_mode=workspace.get_spec().cv_mode, steps=[
        StepSpec("trial-median", "preprocess_median_blur", params={"kernel": 3}),
        StepSpec("trial-canny", "canny", params=deepcopy(PARAMS))])
    name = "Test Lab: frame trial Median+Canny"
    repository.save(name, spec, overwrite=False)
    ex.panel.pipeline_artifact_repository = repository
    editor._reload_presets()
    yield from ex.actions.processing_view(ex.panel, "pipeline_linear")
    if not editor.presets_group.isExpanded():
        yield from ex.actions.click(editor.presets_group._toggle)
    yield ex.wait(lambda: not editor._pipeline_save_pending
                  and not workspace._method_flow_save_pending,
                  "Chain transition and preset controls settled before opening popup")
    def applied_spec():
        actual = workspace.get_spec()
        return (len(actual.steps) == 2 and actual.steps[0].type == "preprocess_median_blur"
                and actual.steps[0].params == {"kernel": 3} and actual.steps[1].type == "canny"
                and all(actual.steps[1].params.get(key) == value for key, value in PARAMS.items()))
    yield from _standard_choice(ex, editor.preset_box, {"name": name, "builtin": False}, accepted=applied_spec)
    actual = workspace.get_spec()
    ex.check("Native preset supplies Median(3) and exact Canny recipe", True,
             {"types": [step.type for step in actual.steps], "params": [step.params for step in actual.steps]},
             matches=len(actual.steps) == 2 and actual.steps[0].type == "preprocess_median_blur"
             and actual.steps[0].params == {"kernel": 3} and actual.steps[1].type == "canny"
             and all(actual.steps[1].params.get(key) == value for key, value in PARAMS.items()))


def _verify_images(ex, run_id, expected, label, *, indices=(0, 1, 2), rects=None):
    manifest = ex.trials.store.read_run(run_id)
    rows = manifest["frames"]
    indices = list(indices)
    ex.check(label + " publishes each selected frame once", indices,
             [{"index": row["frame_index"], "status": row["status"], "error": row["error"]} for row in rows],
             matches=manifest["state"] == "completed" and manifest["metadata"]["indices"] == indices
             and sorted(row["frame_index"] for row in rows) == indices
             and all(row["status"] == "completed" and not row["error"] for row in rows))
    pixels = []
    for index in indices:
        actual = _pixels(ex.trials.store.read_image(run_id, index))
        ex.check(label + f" frame {index} equals independent OpenCV pixels", _digest(expected[index]),
                 _digest(actual), matches=np.array_equal(actual, expected[index]))
        pixels.append(_digest(actual))
        if rects is not None:
            entry = next(row for row in rows if row["frame_index"] == index)
            trial = entry["source"]["execution_recipe"]["execution_settings"]["frame_trial"]
            ex.check(label + f" frame {index} keeps its own source-pixel ROI", list(rects[index]),
                     trial.get("roi_rect"), matches=trial.get("roi_rect") == list(rects[index]))
    return {"run_id": run_id, "metadata": manifest["metadata"], "pixels": pixels}


def _independent_contour_preview(reference_bgr, binary_mask):
    """OpenCV oracle for the declared linear-stage contour presentation.

    Canny publishes both mask and contours. Its linear diagnostic card retains
    contours on a dimmed input; the final result separately retains the mask.
    Recreate that presentation from independent contours, without using the
    method, runner or production contour presenter to calculate the oracle.
    """
    contours, _hierarchy = cv2.findContours(binary_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = [contour for contour in contours if 10 <= cv2.contourArea(contour) <= 1e9]
    canvas = cv2.convertScaleAbs(reference_bgr, alpha=0.48, beta=0)
    height, width = canvas.shape[:2]
    thickness = max(1, round(min(height, width) / 260))
    color = (0, 184, 255)
    cv2.drawContours(canvas, contours, -1, (0, 0, 0), thickness + 2, lineType=cv2.LINE_AA)
    font_scale = max(0.4, min(height, width) / 600)
    for identifier, contour in enumerate(contours[:200], start=1):
        x, y, contour_width, contour_height = cv2.boundingRect(contour)
        label = str(identifier)
        (label_width, label_height), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
        origin = (max(0, min(width - label_width - 1, x + contour_width // 2)),
                  max(label_height, min(height - baseline - 1, y + contour_height // 2)))
        cv2.putText(canvas, label, origin, cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                    (0, 0, 0), thickness + 3, cv2.LINE_AA)
        cv2.putText(canvas, label, origin, cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                    color, thickness, cv2.LINE_AA)
    cv2.drawContours(canvas, contours, -1, color, thickness, lineType=cv2.LINE_AA)
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    return QImage(rgb.data, width, height, rgb.strides[0], QImage.Format.Format_RGB888).copy()


def _stage_material_diagnostics(stages):
    """Keep failures actionable without embedding raster bytes in the report."""
    rows = []
    for stage in stages[:12]:
        for material in stage.materials[:8]:
            image = material.image
            if image is not None:
                rows.append({"stage": stage.stage_id, "direction": material.direction,
                             "port": material.port_key, "kind": material.kind,
                             "size": [image.width(), image.height()], "format": str(image.format()),
                             "projection": material.projection, "pixels": _digest(_pixels(image))})
    return rows


def _stage_viewer(ex, images, expected, mode):
    from screen_selector.cv.pipeline.ui.step_result_model import collect_step_results
    from screen_selector.cv.pipeline.trace_preview_budget import (
        TRACE_PREVIEW_MAX_WIDTH, TRACE_PREVIEW_MAX_HEIGHT,
    )
    result = ex.trials.selected_result
    if result is None or result.mode != "Pipeline" or result.ui_mode != mode:
        raise AssertionError("Trial has no typed result for the selected pipeline frame")
    stages = collect_step_results(result.pipeline_trace)
    index = ex.trials.frame_index
    median_rgb = cv2.cvtColor(cv2.medianBlur(images[index], 3), cv2.COLOR_BGR2RGB)
    height, width = median_rgb.shape[:2]
    median_image = QImage(median_rgb.data, width, height, median_rgb.strides[0],
                          QImage.Format.Format_RGB888).copy()
    canny_rgba = np.ascontiguousarray(expected[index])
    canny_image = QImage(canny_rgba.data, width, height, canny_rgba.strides[0],
                         QImage.Format.Format_RGBA8888).copy()
    if mode == "pipeline_linear":
        canny_image = _independent_contour_preview(cv2.medianBlur(images[index], 3),
                                                  np.ascontiguousarray(canny_rgba[:, :, 0]))
    # Computational outputs and the final image remain full size. Stage images
    # follow the owner's bounded diagnostic projection; apply that documented
    # Qt projection to independently calculated OpenCV pixels, without running
    # the production trace-budget implementation as the expected-value oracle.
    intended = []
    for label, full_image in (("median", median_image), ("canny", canny_image)):
        stored_image = full_image.scaled(
            min(width, TRACE_PREVIEW_MAX_WIDTH), min(height, TRACE_PREVIEW_MAX_HEIGHT),
            Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
        )
        intended.append((label, _pixels(stored_image), {
            "source_size": [width, height],
            "stored_size": [stored_image.width(), stored_image.height()],
            "kind": "thumbnail",
        }))
    selected = []
    for label, pixels, projection in intended:
        matched = next(((stage, material) for stage in stages for material in stage.materials
            if stage.stage_type == ("preprocess_median_blur" if label == "median" else "canny")
            and material.direction != "input" and material.available and material.image is not None
            and np.array_equal(_pixels(material.image), pixels)), None)
        stage = matched[0] if matched else None
        ex.check("Typed trial trace retains independent " + label + " stage pixels", True,
                 {"stage_ids": [stage.stage_id for stage in stages], "matched": stage.stage_id if stage else None,
                  "expected_projection": projection, "expected_pixels": _digest(pixels),
                  **({"actual_materials": _stage_material_diagnostics(stages)} if matched is None else {})},
                 matches=stage is not None and bool(stage.stage_id))
        ex.check("Stored " + label + " stage declares its bounded preview projection", projection,
                 matched[1].projection, matches=matched[1].projection == projection)
        if label == "canny":
            expected_port = "contours" if mode == "pipeline_linear" else "mask"
            material = matched[1]
            ex.check("Canny stage viewer retains its declared selectable output", expected_port,
                     {"port": material.port_key, "kind": material.kind, "format": str(material.image.format())},
                     matches=material.port_key == expected_port and material.kind == expected_port)
        selected.append((stage.stage_id, pixels))
    if mode == "pipeline_graph":
        return (yield from _graph_stage_viewer(ex, selected))
    opener = ex.panel.findChild(QAbstractButton, "cvPreviewPopupButton")
    yield from ex.actions.click(opener)
    yield ex.wait(lambda: ex.panel.preview._preview_popup is not None
                  and ex.panel.preview._preview_popup.isVisible(), "Interactive processing viewer opened")
    popup = ex.panel.preview._preview_popup
    ex.defer(lambda: popup.close() if isValid(popup) else None)
    ex.check("Trial uses the existing editable processing viewer", "cvProcessingPreviewWindow",
             popup.objectName(), matches=popup.objectName() == "cvProcessingPreviewWindow")
    original_host = getattr(ex, "host", None)
    if hasattr(ex, "presentation"):
        ex.host = popup
        ex.presentation.set_host(popup)
    def restore_host():
        if hasattr(ex, "presentation"):
            ex.host = original_host
            ex.presentation.set_host(original_host)
    try:
        for stage_id, pixels in selected:
            yield from _standard_choice(ex, popup.selection_controls.combo, stage_id)
            yield ex.wait(lambda: popup.viewer.image is not None
                          and np.array_equal(_pixels(popup.viewer.image), pixels),
                          "Large viewer displays exact stored stage " + stage_id)
            if hasattr(ex, "presentation"):
                yield from ex.presentation.point(popup.viewer)
        yield from _standard_choice(ex, popup.selection_controls.combo, "final")
        yield ex.wait(lambda: popup.viewer.image is not None
                      and np.array_equal(_pixels(popup.viewer.image), expected[index]),
                      "Large viewer returns to the final frame result")
        if hasattr(ex, "presentation"):
            yield from ex.presentation.point(popup.viewer)
        yield from _end_scene(ex)
        # Return capture/cursor ownership in the click callback, before its
        # feedback yield permits another recording tick on the closed window.
        yield from ex.actions.click(popup.close_button, after_click=restore_host)
    finally:
        restore_host()
    yield ex.wait(lambda: not isValid(popup) or not popup.isVisible(), "Processing viewer released its editors")
    return [{"id": stage_id, **_digest(pixels)} for stage_id, pixels in selected]


def _navigate_pinned(ex, images, expected, index, *, draft, ordinary, cached_run=None):
    if hasattr(ex, "presentation"):
        yield from ex.presentation.point(ex.timeline.timeline_canvas,
                                         position=lambda: _point(ex.timeline, index))
    QTest.mouseClick(ex.timeline.timeline_canvas, Qt.MouseButton.LeftButton,
                     pos=_point(ex.timeline, index))
    source_pixels = cv2.cvtColor(images[index], cv2.COLOR_BGR2RGBA)
    yield ex.wait(lambda: ex.canvas.image_source is not None
                  and np.array_equal(_pixels(ex.canvas.image_source.image), source_pixels),
                  f"Ordinary Timeline navigation displays source image {index} on Canvas")
    ex.check("Pinned processing draft survives ordinary image navigation", draft,
             _draft_config(ex), matches=_draft_config(ex) == draft)
    if expected is None:
        yield ex.wait(lambda: not ex.trials.pin_session.pending
                      and not ex.trials.pin_session.timer.isActive()
                      and ex.trials.selected_result is None,
                      "New input waits for explicit Preview with automatic processing disabled")
        yield from ex.actions.click(ex.panel.apply_now_btn)
    yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running
                  and ex.trials.selected_result is not None
                  and (expected is None or _preview_matches(ex, expected)),
                  f"Pinned typed result loaded for actual input {index}", 45)
    if cached_run is not None:
        ex.check("Revisiting input reuses its exact cached run", cached_run, ex.trials.run_id,
                 matches=ex.trials.run_id == cached_run)
    _check_durable(ex, ordinary, "Input navigation preserves each ordinary annotation and publication")
    return ex.trials.run_id


def _drag_roi(ex, start, end):
    """Fractional native Qt input, with one source-pixel path for demo/test.

    CanvasScene.point rounds to a widget QPoint. At a fractional zoom that
    changes the intended source-pixel displacement; retain QPointF throughout
    dispatch instead. The ordinary Canvas event filter still owns the gesture.
    """
    view = ex.trials.canvas_roi.view
    ex.scene.view = view
    def dispatch(kind, point, button, held):
        local = view.map_canvas_to_widget(QPointF(*point))
        if not view.rect().contains(local.toPoint()):
            raise AssertionError("The planned ROI gesture point is outside the visible Canvas")
        global_position = QPointF(view.mapToGlobal(QPoint())) + local
        event = QMouseEvent(kind, local, global_position, button, held, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(view, event)
        return local
    if hasattr(ex, "presentation"):
        yield from ex.presentation.point(view, position=lambda: ex.scene.point(*start))
    from ui_common.presentation_input import present_mouse_press, release_presented_input
    press_point = dispatch(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    receipt = present_mouse_press(view, position=press_point.toPoint())
    released = False
    try:
        if hasattr(ex, "presentation"):
            from ..guided_tour.overlay import CanvasTarget
            def move(progress):
                point = tuple(a + (b - a) * progress for a, b in zip(start, end))
                dispatch(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
            ex.presentation.cursor.trace(
                lambda progress: CanvasTarget(ex.scene, *(a + (b - a) * progress for a, b in zip(start, end))),
                round(ex.presentation.timing.drag * 1000), on_progress=move,
                reduced_motion=ex.parameters.get("reduced_motion", False))
            yield ex.wait(lambda: not ex.presentation.cursor.tracing, "Native ROI drag animation completed", 8)
            if ex.presentation.cursor.trace_error:
                raise RuntimeError(ex.presentation.cursor.trace_error)
        else:
            dispatch(QEvent.Type.MouseMove, end, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        release_point = dispatch(QEvent.Type.MouseButtonRelease, end,
                                 Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        released = True
        ex.final_evidence.setdefault("roi_gestures", []).append({
            "source_start": list(start), "source_end": list(end),
            "widget_start": [press_point.x(), press_point.y()],
            "widget_end": [release_point.x(), release_point.y()],
            "scale": view.scale_factor, "fractional_native_events": True})
    finally:
        release_presented_input(receipt)
        if not released:
            ex.scene.key(Qt.Key.Key_Escape)
            dispatch(QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)


def _per_frame_roi(ex, images, expected, runs, ordinary, draft):
    yield from _navigate_pinned(ex, images, expected[1], 1, draft=draft, ordinary=ordinary, cached_run=runs[1])
    yield from _begin_scene(ex, "roi", ex.scene.view)
    if not hasattr(ex, "presentation"):
        yield from ex.panel_focus.restore()
    adapter, view = ex.trials.canvas_roi, ex.trials.canvas_roi.view
    scale = view.scale_factor
    ex.defer(view.set_scale_factor, scale)
    view.set_scale_factor(min(1., (view.width() - 48) / 640, (view.height() - 48) / 360))
    yield ex.wait(lambda: adapter.active and adapter.overlay.isVisible()
                  and view.rect().contains(ex.scene.point(639, 359)),
                  "Pinned rectangle and resize handle are visible on the primary Canvas")
    original_rect = tuple(adapter.current_rect)
    ex.check("Initial image owns the original full fixture rectangle", [0, 0, 640, 360], list(original_rect),
             matches=original_rect == (0, 0, 640, 360))
    count = len(ex.completed_runs)
    yield from _drag_roi(ex, (639, 359), (559, 279))
    yield from _drag_roi(ex, (280, 140), (310, 165))
    rect = tuple(adapter.current_rect)
    ex.check("Real resize and move change only this input's transient rectangle", [30, 25, 560, 280], list(rect),
             matches=rect == (30, 25, 560, 280) and tuple(ex.trials.pin_session.current_rect) == rect
             and ex.trials.selected_result is None and len(ex.completed_runs) == count)
    _check_durable(ex, ordinary, "Native trial ROI gestures leave canonical annotations and history unchanged")
    yield from ex.actions.click(ex.panel.apply_now_btn)
    cropped = _expected(images[1][25:305, 30:590], pipeline=False, blur=0)
    yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running
                  and _preview_matches(ex, cropped), "Current image recomputed with independent cropped ROI pixels", 45)
    crop_run = ex.trials.run_id
    count = len(ex.completed_runs)
    yield from _navigate_pinned(ex, images, expected[0], 0, draft=draft, ordinary=ordinary, cached_run=runs[0])
    ex.check("Another input retains its independent original rectangle", list(original_rect),
             list(adapter.current_rect), matches=tuple(adapter.current_rect) == original_rect)
    yield from _navigate_pinned(ex, images, cropped, 1, draft=draft, ordinary=ordinary, cached_run=crop_run)
    ex.check("Returning input restores its moved rectangle and cached result", list(rect),
             list(adapter.current_rect), matches=tuple(adapter.current_rect) == rect and len(ex.completed_runs) == count)
    ex.final_evidence["per_frame_roi"] = {"input": 1, "original": list(original_rect), "moved": list(rect),
                                          "cropped_run": crop_run, "pixels": _digest(cropped),
                                          "canonical_history_preserved": True, "independent_cache_verified": True}
    yield from _end_scene(ex)
    return {index: rect if index == 1 else original_rect for index in range(len(images))}


def _roi_expected(images, rects, *, pipeline=False, blur=0):
    result = []
    for index, image in enumerate(images):
        x, y, width, height = map(int, rects[index])
        result.append(_expected(image[y:y + height, x:x + width], pipeline=pipeline, blur=blur))
    return result


def _switch_trial_subject(ex, images, rects, ordinary, subject):
    """Real creation cannot join a trial; only its original subject can resume it."""
    owner, session = ex.trials, ex.trials.pin_session
    draft = _draft_config(ex)
    retained_rects, retained_frames = dict(session.rects), dict(session.frame_rects)
    options = (session.automatic, session.auto_scope, owner.comparison.enabled)
    completed = len(ex.completed_runs)
    yield from _begin_scene(ex, "other_region", ex.scene.view)
    if not hasattr(ex, "presentation"):
        yield from ex.panel_focus.restore()
    before_ids = set(ex.canvas.elements_map)
    intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    if intent.currentData() != "element":
        yield from _standard_choice(ex, intent, "element")
    ex.scene.tool("create")
    yield from _drag_roi(ex, (110, 110), (210, 175))
    yield ex.wait(lambda: len(set(ex.canvas.elements_map) - before_ids) == 1
                  and not owner.pinned and not owner.editable and not owner.viewing
                  and not ex.panel.context_ports.jobs.is_running,
                  "Creating a different ordinary region exits the previous trial before CV binding")
    new_id = next(iter(set(ex.canvas.elements_map) - before_ids))
    ex.scene.ids.append(("ordinary", new_id))
    new_element = ex.canvas.elements_map[new_id]
    ex.check("New region is selected without inheriting the trial overlay or results", True,
             {"selected": ex.canvas.selection_subject.id, "trial_active": owner.pinned,
              "overlay": owner.canvas_roi.active, "new_runs": [entry.cv_run_id for entry in new_element.image_series]},
             matches=ex.canvas.selection_subject.id == new_id and not owner.canvas_roi.active
             and not ex.panel.frame_trial_controls.pin.isChecked()
             and all(not entry.cv_run_id for entry in new_element.image_series)
             and len(ex.completed_runs) == completed)
    current = _durable_ordinary(ex)
    ex.check("New-region creation preserves every earlier annotation and saved result", True, True,
             matches=all(current["elements"][key] == value for key, value in ordinary["elements"].items())
             and current["saved_artifact_bytes"] == ordinary["saved_artifact_bytes"]
             and current["cv_history"] == ordinary["cv_history"])
    yield from _end_scene(ex)
    yield from _begin_scene(ex, "resume", ex.scene.view)
    ex.scene.tool("select")
    ex.scene.click(620, 330)
    yield ex.wait(lambda: ex.canvas.selection_subject == subject, "Original trial region selected on Canvas")
    ex.check("Returning to the original region leaves frame testing disabled", False, owner.pinned,
             matches=not owner.pinned and not owner.canvas_roi.active
             and not ex.panel.frame_trial_controls.pin.isChecked())
    QTest.mouseClick(ex.timeline.timeline_canvas, Qt.MouseButton.LeftButton, pos=_point(ex.timeline, 2))
    yield ex.wait(lambda: np.array_equal(_pixels(ex.canvas.image_source.image), cv2.cvtColor(images[2], cv2.COLOR_BGR2RGBA)),
                  "Ordinary frame navigation remains available with trial mode disabled")
    ex.check("Disabled trial draws no processing rectangle on another image", False, owner.canvas_roi.active,
             matches=not owner.pinned and not owner.canvas_roi.active and not owner.viewing)
    baseline = _durable_ordinary(ex)
    yield from ex.actions.click(ex.panel.frame_trial_controls.pin)
    yield ex.wait(lambda: owner.pinned and owner.editable and not session.pending and not session.timer.isActive(),
                  "Explicit button resumes the original subject's retained trial")
    ex.check("Resume restores exactly the processing draft and all remembered ROI positions", True,
             {"draft": _draft_config(ex), "rects": dict(session.rects)},
             matches=_draft_config(ex) == draft and session.rects == retained_rects
             and all(session.frame_rects.get(key) == value for key, value in retained_frames.items())
             and (session.automatic, session.auto_scope, owner.comparison.enabled) == options)
    expected = _roi_expected(images, rects)
    for index in (0, 1):
        yield from _navigate_pinned(ex, images, None, index, draft=draft, ordinary=baseline)
        ex.check("Resumed trial uses the remembered region and real input pixels", _digest(expected[index]),
                 _digest(_pixels(ex.panel.preview_selection.image)),
                 matches=_preview_matches(ex, expected[index]) and tuple(owner.canvas_roi.current_rect) == rects[index])
    ex.final_evidence["subject_lifecycle"] = {
        "creation_deactivates": True, "other_subject_isolated": True,
        "return_stays_disabled": True, "disabled_navigation_has_no_overlay": True,
        "explicit_resume_restores_draft_and_rects": True, "resumed_input_pixels_verified": True,
    }
    yield from _end_scene(ex)
    return baseline


def _edit_blur(ex, value):
    control = ex.panel.method_params_editor.parameter_widget("blur")
    yield from ex.actions.key(control, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(control, str(value))
    QTest.keyClick(control, Qt.Key.Key_Enter)
    ex.check("Native parameter edit accepted the shared blur", value,
             ex.panel.method_params_editor.get_params().get("blur"),
             matches=ex.panel.method_params_editor.get_params().get("blur") == value)


def _full_image(ex, images, rects, ordinary):
    checkbox = ex.panel.apply_to_full_image_chk
    yield from _begin_scene(ex, "full_image", checkbox)
    retained = tuple(ex.trials.canvas_roi.current_rect)
    evidence = []
    for full in (True, False):
        yield from ex.actions.click(checkbox)
        ex.check("Native full-image toggle accepted its requested state", full, checkbox.isChecked(),
                 matches=checkbox.isChecked() is full)
        yield from ex.actions.click(ex.panel.apply_now_btn)
        expected = (_expected(images[1], pipeline=False, blur=0) if full else
                    _roi_expected(images, rects)[1])
        yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running
                      and _preview_matches(ex, expected), "Full image or individual ROI published exact pixels", 45)
        manifest = ex.trials.store.read_run(ex.trials.run_id)
        trial = manifest["frames"][0]["source"]["execution_recipe"]["execution_settings"]["frame_trial"]
        rect = [0., 0., 640., 360.] if full else list(retained)
        ex.check("Full-image processing preserves the remembered individual rectangle", list(retained),
                 {"remembered": list(ex.trials.canvas_roi.current_rect), "executed": trial.get("roi_rect")},
                 matches=tuple(ex.trials.canvas_roi.current_rect) == retained and trial.get("roi_rect") == rect)
        evidence.append({"full_image": full, "run_id": ex.trials.run_id,
                         "roi": trial.get("roi_rect"), "pixels": _digest(expected)})
    _check_durable(ex, ordinary, "Full-image toggle preserves ordinary authored and published data")
    ex.final_evidence["full_image_trial"] = evidence
    yield from _end_scene(ex)


def _automatic_scopes(ex, images, rects, ordinary):
    yield from _begin_scene(ex, "automatic_scope", ex.panel.frame_trial_controls.settings)
    yield from _select_frames(ex, 0, 1)
    # Scope controls choose the next authored change; enabling automation may
    # reuse the current exact cache, so wait for that transition before editing.
    yield from _menu_click(ex, "cvTrialAutoScope_current", gear=True)
    yield from _menu_click(ex, "cvTrialAutomatic", gear=True)
    yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running
                  and not ex.trials.pin_session.pending and not ex.trials.pin_session.timer.isActive(),
                  "Automatic current-image processing is ready before shared edit", 45)
    for scope, blur in (("current", 3), ("selected", 0), ("all", 3)):
        if scope != "current":
            yield from _menu_click(ex, "cvTrialAutoScope_" + scope, gear=True)
        ex.check("Native gear accepted automatic recalculation scope", scope, ex.trials.pin_session.auto_scope,
                 matches=ex.trials.pin_session.auto_scope == scope and ex.trials.pin_session.automatic)
        before = len(ex.completed_runs)
        yield from _edit_blur(ex, blur)
        yield ex.wait(lambda: len(ex.completed_runs) > before and not ex.trials.is_running
                      and not ex.panel.context_ports.jobs.is_running and not ex.trials.pin_session.pending
                      and not ex.trials.pin_session.timer.isActive() and ex.trials.selected_result is not None,
                      "Shared edit completed automatic " + scope + " recalculation", 45)
        expected = _roi_expected(images, rects, blur=blur)
        if scope == "current":
            manifest = ex.trials.store.read_run(ex.trials.run_id)
            source = ex.trials.canvas_roi.view.canonical_image()
            current = next(index for index, image in enumerate(images)
                           if np.array_equal(_pixels(source), cv2.cvtColor(image, cv2.COLOR_BGR2RGBA)))
            ex.check("Automatic current scope executes one exact actual input", True,
                     {"source_index": current, "metadata": manifest["metadata"],
                      "pixels": _digest(_pixels(ex.panel.preview_selection.image))},
                     matches=manifest["state"] == "completed" and manifest["metadata"]["indices"] == [0]
                     and len(manifest["frames"]) == 1 and _preview_matches(ex, expected[current]))
            record = {"run_id": ex.trials.run_id, "source_index": current,
                      "pixels": _digest(expected[current])}
        else:
            record = _verify_images(ex, ex.trials.run_id, expected, "automatic " + scope,
                                    indices=(0, 1) if scope == "selected" else (0, 1, 2), rects=rects)
        record.update(scope=scope, blur=blur)
        ex.final_evidence.setdefault("automatic_scope_runs", []).append(record)
        _check_durable(ex, ordinary, "Automatic scoped recalculation preserves ordinary data")
    yield from _menu_click(ex, "cvTrialAutomatic", gear=True)
    yield from _menu_click(ex, "cvTrialAutoScope_current", gear=True)
    yield from _edit_blur(ex, 0)
    yield ex.wait(lambda: not ex.trials.pin_session.pending and not ex.trials.pin_session.timer.isActive(),
                  "Explicit batch calculations begin with automatic processing disabled")
    yield from _end_scene(ex)


def _explicit_batch(ex, images, expected, rects, *, mode, all_frames):
    action = "cvTrialRunAllFrames" if all_frames else "cvTrialRunSelectedFrames"
    before = len(ex.completed_runs)
    yield from _menu_click(ex, action, gear=True)
    yield ex.wait(lambda: len(ex.completed_runs) > before and not ex.trials.is_running
                  and not ex.panel.context_ports.jobs.is_running,
                  "Native gear completed " + ("all-frame " if all_frames else "selected-frame ") + mode, 45)
    combo = ex.panel.findChild(QComboBox, "cvPreviewStep")
    if combo.findData("final") >= 0:
        yield from _standard_choice(ex, combo, "final")
    index = ex.timeline._state.current_frame
    yield ex.wait(lambda: ex.trials.selected_result is not None and _preview_matches(ex, expected[index]),
                  "Batch typed current-frame result reached normal preview", 45)
    return _verify_images(ex, ex.trials.run_id, expected, mode,
                          indices=(0, 1, 2) if all_frames else (0, 1), rects=rects)


def _show_all_frames(ex):
    """Selector shows only marked-up frames by default; trials need all three."""
    graph = ex.selector.info_panel_controller.view.element_graph
    ex.defer(graph.set_show_all, bool(graph.graph_view.show_all))
    if ex.timeline.frame_projection.is_filtered:
        yield from ex.actions.click(ex.timeline.header_bar.presentation_toolbar.full_timeline_button)
    yield ex.wait(lambda: not ex.timeline.frame_projection.is_filtered
                  and ex.timeline.frame_projection.display_count == 3,
                  "Show all frames lists the three trial frames")


def frame_trials(ex):
    from .cv import run_ids
    from .timeline_layout import _click_tab
    from ..ros_film.workflow_actions import NativeQtActions, NativePanelFocus
    ex.trials = ex.panel.frame_trials
    if ex.trials.is_running or ex.trials.run_id or ex.trials.viewing:
        raise PrerequisiteUnavailable("Frame-trial scenario requires no foreign active trial")
    ex.audit.watch("frame_trial.active", lambda: [ex.trials.run_id, ex.trials.viewing, ex.trials.is_running])
    ex.audit.watch("capture_selection", lambda: asdict(ex.selector.screen_capture_widget.get_timeline_selection_snapshot()))
    ex.scope = _TrialCaptureScope(ex)
    paths, images = _fixture(ex)
    ex.scope.import_images(paths)
    yield ex.wait(lambda: ex.selector.screen_capture_widget.get_frame_count() == 3,
                  "Owned Capture timeline contains three real image files")
    ex.timeline = ex.selector.screen_capture_widget.get_timeline_presentation_host()
    ex.check("Composed Capture Timeline owns the production trial controller", True,
             ex.trials.host is ex.timeline, matches=ex.trials.host is ex.timeline)
    capture_visible = ex.selector.capture_dock.isVisible()
    ex.defer(ex.selector.capture_dock.setVisible, capture_visible)
    ex.selector.ensure_capture_ui(show=True)
    old_tab = ex.selector.capture_tabs.currentWidget()
    ex.defer(ex.selector.capture_tabs.setCurrentWidget, old_tab)
    title = ex.selector.capture_dock_title_bar
    timeline_visible = title._timeline_button.isChecked()
    ex.defer(ex.selector.capture_timeline_host.setVisible, timeline_visible)
    ex.defer(title.set_timeline_visible, timeline_visible)
    if not timeline_visible:
        QTest.mouseClick(title._timeline_button, Qt.MouseButton.LeftButton)
    _click_tab(ex.selector.capture_tabs, ex.selector.cv_panel_scroll)
    ex.panel_focus = NativePanelFocus(ex)
    ex.actions = NativeQtActions(ex)
    _preserve_processing(ex)
    for name in ("auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk", "auto_tune_new_regions_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    # Seed one ordinary result through native Apply. Trial pixels then prove
    # they do not overwrite a meaningful existing publication or its series.
    ex.scene.add("ordinary", (0, 0, 640, 360), name="Trial fixture ROI")
    ex.scene.click(320, 180)
    yield ex.settle()
    subject = ex.canvas.selection_subject
    yield from ex.actions.processing_method(ex.panel, "Edges")
    ex.panel.method_params_editor.apply_external_params(deepcopy(PARAMS))
    yield ex.wait(lambda: not ex.panel.context_ports.jobs.is_running and ex.panel.apply_now_btn.isEnabled(),
                  "Ordinary Canny is available for explicit Apply")
    before = run_ids(ex, subject)
    yield from ex.actions.click(ex.panel.apply_now_btn)
    yield ex.wait(lambda: bool(run_ids(ex, subject) - before), "Ordinary production Canny publication exists")
    yield ex.wait(lambda: not ex.panel.context_ports.jobs.is_running, "Ordinary worker drained")
    yield from _show_all_frames(ex)
    yield ex.wait(lambda: ex.timeline.timeline_canvas.isVisible()
                  and not ex.timeline.timeline_canvas.frame_marker_rect(2).isEmpty(),
                  "All three Timeline markers are visibly available")
    if hasattr(ex, "presentation"):
        yield from ex.panel_focus.restore()
        ex.actions = ex.presentation
    yield from _begin_scene(ex, "frames", ex.scene.view)
    ex.scene.click(320, 180)
    yield from _end_scene(ex)
    ex.frame_events, ex.completed_runs = [], []
    def frame_event(*args):
        ex.frame_events.append(list(args[:4]))
    def completed(manifest):
        ex.completed_runs.append(manifest["run_id"])
    ex.trials.frame_finished.connect(frame_event)
    ex.trials.completed.connect(completed)
    ex.defer(ex.trials.frame_finished.disconnect, frame_event)
    ex.defer(ex.trials.completed.disconnect, completed)
    ordinary, original_draft = _durable_ordinary(ex), _draft_config(ex)
    automatic = ex.trials.pin_session.automatic
    ex.audit.watch("pinned_automatic", lambda: ex.trials.pin_session.automatic)
    ex.defer(setattr, ex.trials.pin_session, "automatic", automatic)
    auto_scope = ex.trials.pin_session.auto_scope
    ex.audit.watch("pinned_automatic_scope", lambda: ex.trials.pin_session.auto_scope)
    ex.defer(setattr, ex.trials.pin_session, "auto_scope", auto_scope)
    # Start from a known scope through the actual gear, preserving the user's
    # original choice for cleanup rather than assigning the trial state.
    yield from _menu_click(ex, "cvTrialAutoScope_current", gear=True)
    if not automatic:
        yield from _menu_click(ex, "cvTrialAutomatic", gear=True)
    ex.check("Primary pin route requires no Timeline selection", [],
             ex.selector.screen_capture_widget.get_selected_timeline_frame_ranges(),
             matches=not ex.selector.screen_capture_widget.get_selected_timeline_frame_ranges())
    yield from _begin_scene(ex, "pin", ex.panel.frame_trial_controls.pin)
    yield from ex.actions.click(ex.panel.frame_trial_controls.pin)
    yield ex.wait(lambda: ex.trials.pinned and ex.trials.editable
                  and not ex.trials.is_running and ex.trials.selected_result is not None,
                  "Native pin starts processing the current actual input", 45)
    expected = [_expected(image, pipeline=False) for image in images]
    ex.check("Pinned current input matches independent Canny pixels", _digest(expected[0]),
             _digest(_pixels(ex.panel.preview_selection.image)), matches=_preview_matches(ex, expected[0]))
    runs = {0: ex.trials.run_id}
    yield from _end_scene(ex)
    yield from _begin_scene(ex, "compare", ex.panel.preview)
    for index in (1, 2):
        runs[index] = yield from _navigate_pinned(ex, images, expected[index], index,
                                                 draft=original_draft, ordinary=ordinary)
    count = len(ex.completed_runs)
    for index in (0, 1):
        yield from _navigate_pinned(ex, images, expected[index], index,
                                   draft=original_draft, ordinary=ordinary, cached_run=runs[index])
    ex.check("Cached input navigation performs no new processing", count, len(ex.completed_runs),
             matches=len(ex.completed_runs) == count)
    yield from _end_scene(ex)
    yield from _begin_scene(ex, "canvas_compare", ex.panel.frame_trial_controls.settings)
    comparison_state = _pane_state(ex)
    ex.audit.watch("trial_comparison_canvas", lambda: _pane_state(ex))
    yield from _menu_click(ex, "cvTrialCanvasComparison", gear=True)
    yield ex.wait(lambda: ex.trials.comparison.enabled and len(_comparison_rows(ex)) == 1,
                  "Native gear displays current result on the existing split Canvas")
    yield from _menu_click(ex, "cvTrialRetainReference", gear=True)
    yield ex.wait(lambda: len(_comparison_rows(ex)) == 2,
                  "Native gear retains reference beside the current result")
    rows = _comparison_rows(ex)
    ex.check("Current and reference panes contain exact read-only frozen results", True, rows,
             matches=all(row["kind"] == "frozen_inspection" and row["promotion_allowed"] is False
                         and row["stale"] is False and row["pixels"] == _digest(expected[1]) for row in rows))
    ex.final_evidence["canvas_comparison"] = {"original": comparison_state, "retained": rows}
    if hasattr(ex, "presentation"):
        yield from ex.panel_focus.restore()
        for pane in ex.selector.canvas_workspace.panes():
            if pane is not ex.selector.canvas_workspace.primary_pane():
                yield from ex.presentation.point(pane)
    yield from _end_scene(ex)
    yield from _begin_scene(ex, "edit", ex.panel.method_params_editor)
    yield from _menu_click(ex, "cvTrialAutomatic", gear=True)
    ex.check("Native settings gear disables automatic processing", False, ex.trials.pin_session.automatic,
             matches=ex.trials.pin_session.automatic is False)
    yield from _edit_blur(ex, 0)
    changed_draft = _draft_config(ex)
    ex.check("Native edit invalidates every input cache without calculation", True,
             {"blur": changed_draft["params"].get("blur"), "cache_count": len(ex.trials.pin_session.cache),
              "typed_result_empty": ex.trials.selected_result is None},
             matches=changed_draft["params"].get("blur") == 0 and not ex.trials.pin_session.cache
             and ex.trials.selected_result is None and len(ex.completed_runs) == count)
    if comparison_state is not None:
        yield ex.wait(lambda: any(row["stale"] for row in _comparison_rows(ex)),
                      "Reference visibly records stale settings after shared edit")
        rows = _comparison_rows(ex)
        ex.check("Stale reference retains its original exact pixels", True, rows,
                 matches=any(row["stale"] and row["pixels"] == _digest(expected[1])
                             and row["promotion_allowed"] is False for row in rows))
        ex.final_evidence["canvas_comparison"]["after_edit"] = rows
    yield from ex.actions.click(ex.panel.apply_now_btn)
    changed_expected = [_expected(image, pipeline=False, blur=0) for image in images]
    yield ex.wait(lambda: ex.trials.run_id != runs[1] and not ex.trials.is_running
                  and not ex.panel.context_ports.jobs.is_running and _preview_matches(ex, changed_expected[1]),
                  "Explicit Preview calculates edited settings for current input", 45)
    changed_runs = {1: ex.trials.run_id}
    for index in (0, 2):
        changed_runs[index] = yield from _navigate_pinned(ex, images, None, index,
                                                         draft=changed_draft, ordinary=ordinary)
        ex.check("Explicit input result matches edited independent Canny pixels", _digest(changed_expected[index]),
                 _digest(_pixels(ex.panel.preview_selection.image)),
                 matches=_preview_matches(ex, changed_expected[index]))
    ex.check("Shared edit changed output pixels on all source images", True,
             [not np.array_equal(a, b) for a, b in zip(expected, changed_expected)],
             matches=all(not np.array_equal(a, b) for a, b in zip(expected, changed_expected)))
    _check_durable(ex, ordinary, "Shared edit and explicit calculations preserve ordinary data")
    if comparison_state is not None:
        yield from _menu_click(ex, "cvTrialCanvasComparison", gear=True)
        yield ex.wait(lambda: not ex.trials.comparison.enabled and _pane_state(ex) == comparison_state,
                      "Comparison disabled through gear restores exact original Canvas layout")
        ex.final_evidence["canvas_comparison"]["restored"] = _pane_state(ex)
    yield from _end_scene(ex)
    rects = yield from _per_frame_roi(ex, images, changed_expected, changed_runs, ordinary, changed_draft)
    ordinary = yield from _switch_trial_subject(ex, images, rects, ordinary, subject)
    yield from _full_image(ex, images, rects, ordinary)
    yield from _automatic_scopes(ex, images, rects, ordinary)
    yield from _begin_scene(ex, "selected_run", ex.panel.frame_trial_controls.settings)
    selected_expected = _roi_expected(images, rects)
    selected = yield from _explicit_batch(ex, images, selected_expected, rects,
                                         mode="selected single_method", all_frames=False)
    ex.final_evidence["selected_batch"] = selected
    _check_durable(ex, ordinary, "Explicit selected subset preserves ordinary data")
    yield from _end_scene(ex)
    modes = getattr(ex, "trial_modes", ("single_method", "pipeline_linear", "pipeline_graph"))
    ex.final_evidence["processing_modes"] = list(modes)
    for mode in modes:
        scene = "run" if mode == "single_method" else mode
        yield from _begin_scene(ex, scene, ex.panel.frame_trial_controls.settings)
        if mode == "pipeline_linear":
            yield from _configure_pipeline(ex)
        elif mode == "pipeline_graph":
            yield from ex.actions.processing_view(ex.panel, mode)
        yield ex.wait(lambda: not ex.panel.context_ports.jobs.is_running
                      and not ex.panel.pipeline_editor.linear_editor._pipeline_save_pending
                      and not ex.panel.pipeline_editor._method_flow_save_pending,
                      "Shared processing editor settled before explicit all-frame batch")
        batch_expected = _roi_expected(images, rects, pipeline=mode != "single_method",
                                       blur=0 if mode == "single_method" else 3)
        QTest.mouseClick(ex.timeline.timeline_canvas, Qt.MouseButton.LeftButton, pos=_point(ex.timeline, 0))
        yield ex.wait(lambda: np.array_equal(_pixels(ex.canvas.image_source.image), cv2.cvtColor(images[0], cv2.COLOR_BGR2RGBA))
                      and not ex.trials.pin_session.timer.isActive() and not ex.trials.pin_session.pending,
                      "All-frame batch begins from ordinary source frame zero")
        record = yield from _explicit_batch(ex, images, batch_expected, rects, mode=mode, all_frames=True)
        batch_run = ex.trials.run_id
        draft, count = _draft_config(ex), len(ex.completed_runs)
        for index in (1, 0):
            yield from _navigate_pinned(ex, images, batch_expected[index], index,
                                       draft=draft, ordinary=ordinary, cached_run=batch_run)
        ex.check("All-frame results follow each input's own ROI without recalculation", count,
                 len(ex.completed_runs), matches=len(ex.completed_runs) == count)
        yield from _end_scene(ex)
        if mode != "single_method":
            if mode == "pipeline_linear":
                yield from _begin_scene(ex, "viewer_linear", ex.panel.preview)
            record["stage_viewer"] = yield from _stage_viewer(ex, images, batch_expected, mode)
            yield from _end_scene(ex)
        _check_durable(ex, ordinary, "Batch and stage inspection preserve ordinary data")
        ex.final_evidence.setdefault("trials", []).append(record)
    final_run = ex.trials.run_id
    yield from _begin_scene(ex, "adopt", ex.panel.frame_trial_controls.settings)
    adopted_draft = _draft_config(ex)
    before = len(ex.completed_runs)
    yield from _menu_click(ex, "cvTrialUseConfiguration", gear=True)
    yield ex.wait(lambda: not ex.trials.pinned and not ex.trials.editable and not ex.trials.viewing
                  and not ex.panel.context_ports.jobs.is_running,
                  "Explicit use adopts the inspected processing draft and leaves trial viewing")
    ex.check("Adopting the trial preserves its exact shared configuration without execution", adopted_draft,
             _draft_config(ex), matches=_draft_config(ex) == adopted_draft and len(ex.completed_runs) == before)
    _check_durable(ex, ordinary, "Adopting configuration preserves ordinary saved results", after_source_handoff=True)
    ex.final_evidence["adopted_configuration"] = {"draft": adopted_draft, "new_cv_executions": 0}
    yield from _end_scene(ex)
    yield from _begin_scene(ex, "save", ex.panel.frame_trial_controls.settings)
    yield from _menu_click(ex, "cvTrialSaveResults", gear=True)
    yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running
                  and ex.trials.manifest["saved"], "Explicit save completed for the inspected immutable results")
    yield from _menu_click(ex, "cvTrialClearResults", gear=True)
    ex.check("Clear preserves the explicitly adopted processing draft", adopted_draft,
             _draft_config(ex), matches=not ex.trials.pinned and not ex.trials.editable
             and _draft_config(ex) == adopted_draft)
    _check_durable(ex, ordinary, "Unpin and clear preserve original per-image data", after_source_handoff=True)
    ex.check("Ordinary source handoff clears stale runtime without publishing trial pixels", True,
             {"last_mask": _digest(ex.panel.last_mask),
              "recipe": getattr(ex.panel, "_last_execution_recipe_hash", ""),
              "trace_count": len(getattr(ex.panel, "_pipeline_step_previews", ()) or ())},
             matches=ex.panel.last_mask is None and not getattr(ex.panel, "_last_execution_recipe_hash", "")
             and not getattr(ex.panel, "_pipeline_step_previews", None))
    before = len(ex.completed_runs)
    yield ex.wait(lambda: not ex.trials.is_running and not ex.panel.context_ports.jobs.is_running,
                  "CV owner and lane are idle before opening saved results")
    yield from _menu_click(ex, "cvTrialOpen_" + final_run, gear=True)
    yield ex.wait(lambda: ex.trials.run_id == final_run and not ex.trials.is_running
                  and not ex.panel.context_ports.jobs.is_running and _preview_matches(ex, batch_expected[0]),
                  "Saved results reopened with their exact original pixels")
    _verify_images(ex, final_run, batch_expected, "saved final batch", rects=rects)
    ex.check("Opening saved results performs no CV execution", before, len(ex.completed_runs),
             matches=len(ex.completed_runs) == before)
    yield from _menu_click(ex, "cvTrialClearResults", gear=True)
    yield from _end_scene(ex)
    ex.final_evidence.update(model_requests=0, runner="production execute_cv_apply_request",
                             oracle="independent cv2 Median/Gaussian/Canny",
                             frame_events=ex.frame_events, completed_runs=ex.completed_runs,
                             saved_results_retained=True, initial_pinned_runs=runs,
                             edited_pinned_runs=changed_runs, pin_requires_timeline_selection=False)


class FrameTrialsExecution(LiveJourneyExecution):
    """Drain trial jobs before source release, even after failure or cancellation."""

    def __init__(self, context, *, parameters, parent=None, scenario_id=SCENARIO_ID, journey=frame_trials):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         journey=journey, parent=parent)
        self.trial_modes = (("single_method",) if parameters.get("processing_scope") == "single_method"
                            else ("single_method", "pipeline_linear", "pipeline_graph"))
        self.scope = self.trials = None
        self._trial_finish = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        trials = self.trials
        if trials is not None:
            if error and "failure_owner_snapshot" not in self.final_evidence:
                try:
                    snapshot = _failure_snapshot(self)
                    self.final_evidence["failure_owner_snapshot"] = snapshot
                    path = self.output / "failure-owner-snapshot.json"
                    data = json.dumps(snapshot, ensure_ascii=False, indent=2)
                    if len(data.encode("utf-8")) > 64 * 1024:
                        raise ValueError("Failure owner snapshot exceeds its 64 KiB evidence bound")
                    path.write_text(data, encoding="utf-8")
                    self.final_evidence["failure_owner_snapshot_path"] = str(path)
                except Exception as diagnostic_error:
                    self.final_evidence["failure_owner_snapshot_error"] = str(diagnostic_error)[:500]
            if self._trial_finish is None:
                self._trial_finish = (error, details, blocked)
                self._trial_cleanup_deadline = monotonic() + 8
            error, details, blocked = self._trial_finish
            jobs = self.panel.context_ports.jobs
            self.panel.automatic_compute.invalidate()
            if trials.is_running or jobs.is_running:
                self.timer.stop()
                trials.cancel()
                if jobs.is_running:
                    jobs.cancel("Test Lab frame-trial cleanup")
                if monotonic() < self._trial_cleanup_deadline:
                    QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                    return
                self.context.session_tainted = True
                error = (error + "; Frame-trial worker did not drain before cleanup").lstrip("; ")
                blocked = False
            else:
                trials.leave_preview()
                if trials._preview_jobs.is_running:
                    self.timer.stop()
                    if monotonic() < self._trial_cleanup_deadline:
                        QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                        return
                    self.context.session_tainted = True
                    error = (error + "; Trial preview worker did not drain before cleanup").lstrip("; ")
                    blocked = False
                trials.clear_current()
                self.final_evidence["trial_cleanup"] = {
                    "active_trial": trials.run_id, "viewing": trials.viewing,
                    "running": trials.is_running, "cv_worker_running": jobs.is_running,
                    "preview_worker_running": trials._preview_jobs.is_running}
        if self.scope is not None:
            try:
                self.scope.close()
            except Exception as failure:
                self.context.session_tainted = True
                error = (error + "; Trial Capture cleanup failed: " + str(failure)).lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)


def create_execution(context, *, parameters, parent=None):
    return FrameTrialsExecution(context, parameters=parameters, parent=parent)
