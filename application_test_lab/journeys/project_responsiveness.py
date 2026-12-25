"""Direct timers for the everyday path of a large project.

Every interaction reports three things, none of them through a profiler:

- ``.block``  how long the GUI thread stayed inside the user's own action;
- ``.ready``  until the owner reported the result (where there is one);
- ``.total``  until the event loop went quiet again, with ``.gap`` as the
  longest single pause of the loop on the way.

A sampler thread reads the stack of the GUI thread only, so the hot spots it
lists never contain work of the autosave or preview workers.
"""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from importlib import import_module
import json
from pathlib import Path
import sys
from threading import Event, Thread, get_ident
from time import perf_counter, sleep
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QPointF, Qt
from PySide6.QtWidgets import QApplication

from .base import PrerequisiteUnavailable

SCENARIO_ID = "selector.project-responsiveness"
SOURCE_ROOT = Path(__file__).resolve().parents[2].as_posix() + "/"
# The loop is quiet after this long without a slow turn.
QUIET_MS = 120
SLOW_TURN_MS = 4
SETTLE_LIMIT_S = 30


# Owner operations timed directly on the GUI thread: (module, class, attribute, metric).
OWNER_TIMERS = (
    ("utils.crash_diagnostics", None, "write_text_atomic", "breadcrumb"),
    ("screen_selector.selector.ui.image_inspection.histogram_widget", "HistogramDisplayWidget",
     "_update_histogram_image", "histogram"),
    ("mode_plugins.qt_host", None, "refresh_panel_extensions", "plugin_refresh"),
    ("settings_modules.settings_manager", "SettingsManager", "set_setting", "set_setting"),
    # One durable publication of the settings file; several keys may share it.
    ("settings_modules.change_history", "CentralSettingsHistoryStore", "save", "settings_commit"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "visible_frame_maps", "visible_maps"),
    ("screen_selector.selector.ui.canvas.rendering.edge_renderer_view", "EdgeRendererView",
     "_draw_edges_uncached", "edges_uncached"),
    ("screen_selector.selector.ui.canvas.rendering.edge_renderer_view", "EdgeRendererView",
     "get_marker_at_pos", "edge_hit_test"),
    ("screen_selector.selector.ui.canvas.rendering.paint_pipeline", "CanvasPaintPipeline", "paint", "canvas_paint"),
    ("screen_selector.selector.ui.cv_panel", "CVPanel", "sync_to_selected_element", "cv_sync"),
    # Stages of one render projection (Canvas ``update_view``).
    ("screen_selector.selector.ui.canvas.rendering.projection_builder", None, "update_view", "projection"),
    ("screen_selector.selector.ui.canvas.rendering.projection_builder", None,
     "visible_edges_for_frames", "projection.edges"),
    ("screen_selector.selector.ui.canvas.rendering.edge_layout", "EdgeLayoutEngine", "compute", "projection.edge_layout"),
    ("screen_selector.selector.ui.canvas.rendering.projection_builder", None,
     "build_canvas_render_snapshot", "projection.snapshot"),
    ("screen_selector.selector.ui.info_panel.controllers.info_panel_controller", "InfoPanelController",
     "update_for_new_selection", "select.info_panel"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "update_view", "update_view"),
    # One pointer move.
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "handle_mouse_move", "move"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "_update_cursor_shape", "move.cursor_shape"),
    ("screen_selector.selector.ui.canvas.interaction.events", None, "_update_hover_cursor", "move.hover_cursor"),
    ("screen_selector.selector.ui.canvas.interaction.events", None, "_update_edge_hover", "move.edge_hover"),
    ("screen_selector.selector.ui.canvas.interaction.events", None, "_update_element_hover", "move.element_hover"),
    # One selection.
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "set_selection_subject", "select"),
    ("screen_selector.selector.application.selection_coordinator", "SelectionCoordinator",
     "on_subject_selected", "select.coordinator.subject"),
    ("screen_selector.selector.application.selection_coordinator", "SelectionCoordinator",
     "on_element_selected", "select.coordinator.element"),
    ("screen_selector.selector.application.selection_coordinator", "SelectionCoordinator",
     "_refresh_cv_auto_tune_ui", "select.cv_auto_tune"),
    ("screen_selector.selector.application.image_analysis_controller", "ImageAnalysisController",
     "bind_canvas_view", "select.bind_analysis"),
    ("screen_selector.selector.application.canvas.interaction.session", "CanvasInteractionSession",
     "activate", "select.activate_pane"),
    # Parts of the processing panel's answer to a selection.
    ("screen_selector.cv.extension_policy", None, "panel_policy", "cv_sync.part.policy"),
    ("screen_selector.cv.panel.method_catalog", None, "available_single_method_entries",
     "cv_sync.part.method_entries"),
    ("screen_selector.cv.panel.method_catalog", None, "populate_single_method_box", "cv_sync.part.method_box"),
    ("screen_selector.cv.panel.depth_result", None, "refresh_depth_result", "cv_sync.part.depth_result"),
    ("screen_selector.cv.programmable.library", "ProgrammableOperationLibrary", "list_presets",
     "cv_sync.part.presets"),
    ("screen_selector.cv.panel.point_prompt_controls", None, "_point_prompt_inventory",
     "cv_sync.part.point_prompt_inventory"),
    ("screen_selector.cv.panel.mode", None, "update_visible_groups_for_mode", "cv_sync.part.visible_groups"),
    ("mode_plugins.surfaces", None, "apply_surface_policy", "cv_sync.part.surface_policy"),
)


def install_owner_timers(ex):
    """Time selected owner operations by direct timers; restored with the scenario.

    Returns the facts gathered beside the timings: which settings keys each
    interaction committed and how many scoped ports every contribution holds.
    """
    gui_thread = get_ident()
    scope = ExitStack()
    ex.defer(scope.close)
    facts = {"interaction": None, "settings_writes": Counter(), "ports": {}}

    def measured(operation, name, note=None):
        def call(*args, **kwargs):
            started = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                if get_ident() == gui_thread:
                    ex.performance.observe("owner." + name, (perf_counter() - started) * 1000)
                    if note is not None:
                        note(args)
        return call

    def settings_key(args):
        # Key names only; values never leave the application.
        facts["settings_writes"][f"{facts['interaction'] or 'between'}: {args[1]}"] += 1

    for module_name, class_name, attribute, name in OWNER_TIMERS:
        owner = import_module(module_name)
        if class_name is not None:
            owner = getattr(owner, class_name)
        scope.enter_context(patch.object(owner, attribute, measured(
            getattr(owner, attribute), name, settings_key if name == "set_setting" else None)))
    # The panel refreshers are held in a tuple, so each entry is wrapped in place.
    refresh = import_module("screen_selector.cv.panel.workspace_refresh")
    scope.enter_context(patch.object(refresh, "CV_MODE_WORKSPACE_REFRESHERS", tuple(
        (key, measured(function, "cv_sync." + key.removeprefix("refresh_")))
        for key, function in refresh.CV_MODE_WORKSPACE_REFRESHERS)))
    # Every mounted contribution answers the same refresh; time each one.
    host = getattr(getattr(ex.selector, "cv_panel_widget", None), "extension_host", None)
    mounts = dict(getattr(host, "mounts", None) or {})
    for identity, mount in mounts.items():
        scope.enter_context(patch.object(
            mount.handle, "refresh", measured(mount.handle.refresh, "cv_sync.plugin." + str(identity))))
    facts["ports"] = lambda: {str(identity): len(mount.ports) for identity, mount in mounts.items()}
    return facts


class GuiSampler:
    """Wall-clock samples of the GUI thread's Python stack, by interaction."""

    INTERVAL_S = 0.003

    def __init__(self):
        self._thread_id = get_ident()
        self._label = None
        self._stop = Event()
        self._leaf = {}
        self._inclusive = {}
        self._samples = Counter()
        self._thread = Thread(target=self._run, name="lab-gui-sampler", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.wait(self.INTERVAL_S):
            label = self._label
            if label is None:
                continue
            frame = sys._current_frames().get(self._thread_id)
            if frame is None:
                continue
            self._samples[label] += 1
            seen = set()
            leaf = None
            depth = 0
            while frame is not None and depth < 80:
                code = frame.f_code
                key = (code.co_filename, code.co_name, code.co_firstlineno)
                if "application_test_lab" not in code.co_filename:
                    if leaf is None:
                        leaf = key
                    if key not in seen:
                        seen.add(key)
                        self._inclusive.setdefault(label, Counter())[key] += 1
                frame = frame.f_back
                depth += 1
            if leaf is not None:
                self._leaf.setdefault(label, Counter())[leaf] += 1

    def watch(self, label):
        self._label = label

    def close(self):
        self._label = None
        self._stop.set()
        self._thread.join(2)

    def report(self, top=45):
        def rows(counter, total):
            return [{"function": name, "file": filename.replace("\\", "/").removeprefix(SOURCE_ROOT),
                     "line": line, "samples": count, "share": round(count / total, 3)}
                    for (filename, name, line), count in counter.most_common(top)]
        return {label: {"samples": total, "interval_ms": self.INTERVAL_S * 1000,
                        "inclusive": rows(self._inclusive.get(label, Counter()), total),
                        "leaf": rows(self._leaf.get(label, Counter()), total)}
                for label, total in self._samples.items() if total}


class Probe:
    def __init__(self, ex, facts):
        self.ex = ex
        self.facts = facts
        self.sampler = GuiSampler()
        self.autosave_overlap = Counter()
        ex.defer(self.sampler.close)

    def _observe(self, name, seconds):
        self.ex.performance.observe("resp." + name, seconds * 1000)

    def run(self, name, action, *, ready=None):
        """Perform one user action and follow the GUI until it is quiet."""
        app = QApplication.instance()
        manager = self.ex.canvas.data_manager
        self.sampler.watch(name)
        self.facts["interaction"] = name
        started = perf_counter()
        try:
            action()
            blocked = perf_counter() - started
            # The work that follows the user's action is attributed separately.
            self.sampler.watch(name + "~after")
            ready_at = None if ready is not None else blocked
            last_slow = perf_counter()
            longest = 0.0
            saving = bool(manager._autosave_running)
            while True:
                turn = perf_counter()
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents)
                now = perf_counter()
                spent = now - turn
                longest = max(longest, spent)
                saving = saving or bool(manager._autosave_running)
                if ready_at is None and ready():
                    ready_at = now - started
                if spent * 1000 >= SLOW_TURN_MS:
                    last_slow = now
                elif ready_at is not None and (now - last_slow) * 1000 >= QUIET_MS:
                    break
                if now - started > SETTLE_LIMIT_S:
                    raise TimeoutError(f"{name}: the GUI did not become quiet")
                if spent < 0.001:
                    sleep(0.002)  # let workers run instead of spinning on the GIL
        finally:
            self.sampler.watch(None)
            self.facts["interaction"] = None
        self._observe(name + ".block", blocked)
        if ready is not None:
            self._observe(name + ".ready", ready_at)
        self._observe(name + ".total", last_slow - started)
        self._observe(name + ".gap", longest)
        if saving:
            self.autosave_overlap[name] += 1
        return blocked

    def timed(self, name, action):
        """A synchronous step that is repeated many times, e.g. one pointer move."""
        self.sampler.watch(name)
        started = perf_counter()
        try:
            action()
        finally:
            self.sampler.watch(None)
        self._observe(name, perf_counter() - started)


def _frame_plan(count, samples):
    """Distinct far frames (cold), their successors (prepared) and returns."""
    first = max(4, count // 10)
    step = max(3, (count - first - 3) // max(1, samples))
    cold = [index for index in range(first, count - 2, step)][:samples]
    return cold


def _leaf_elements(canvas, view, limit):
    """Visible elements that are large enough to click and have nothing inside."""
    frames = [item for item in canvas.visible_frame_maps().elements.values()
              if (item.x2 - item.x1) * view.scale_factor >= 14 and (item.y2 - item.y1) * view.scale_factor >= 10]

    def contains(outer, inner):
        return (outer is not inner and outer.x1 <= inner.x1 and outer.y1 <= inner.y1
                and outer.x2 >= inner.x2 and outer.y2 >= inner.y2)

    leaves = [item for item in frames if not any(contains(item, other) for other in frames)]
    leaves.sort(key=lambda item: (item.y1, item.x1))
    step = max(1, len(leaves) // max(1, limit))
    return leaves[::step][:limit]


def project_responsiveness(ex):
    from .project_performance import _measure_background_autosave, open_project_copy

    yield from open_project_copy(ex)
    facts = install_owner_timers(ex)
    selector, canvas, scene = ex.selector, ex.canvas, ex.scene
    samples = ex.parameters["samples"]
    probe = Probe(ex, facts)
    ports_at_start = facts["ports"]()

    def write_hotspots():
        # Kept for a failed run as well: the samples explain where it stopped.
        probe.sampler.close()
        path = ex.output / "responsiveness-hotspots.json"
        path.write_text(json.dumps(probe.sampler.report(), ensure_ascii=False, indent=1), encoding="utf-8")
        ex.final_evidence["hotspots_path"] = str(path)
        ex.final_evidence["autosave_overlap"] = dict(probe.autosave_overlap)
        ex.final_evidence["settings_writes"] = dict(sorted(facts["settings_writes"].items()))
        ex.final_evidence["plugin_ports"] = {
            identity: [ports_at_start.get(identity), count] for identity, count in facts["ports"]().items()}

    ex.defer(write_hotspots)
    info = selector.info_panel_widget
    view = scene.view

    selector.ensure_capture_ui(show=True)
    frame_manager = selector.screen_capture_widget.controller.model.frame_manager
    expected = ex.final_evidence.get("timeline_frame_count", 0)
    if expected < 12:
        raise PrerequisiteUnavailable("Для замера нужен проект с таймлайном не менее чем из 12 кадров")
    yield ex.wait(lambda: frame_manager.get_frame_count() == expected, "Capture timeline loaded", seconds=30)
    timeline = selector.screen_capture_widget.get_timeline_presentation_host()
    graph = selector.info_panel_controller.view.element_graph
    ex.defer(graph.set_show_all, bool(graph.graph_view.show_all))
    graph.set_show_all(True)
    yield ex.wait(lambda: not timeline.frame_projection.is_filtered, "Timeline shows all project frames", seconds=5)
    frame_control = timeline.frame_badge.frame_spin
    bridge = selector.capture_bridge
    yield ex.settle(1.0)

    def shown(index):
        return lambda: frame_manager.current_frame == index and bridge._loading_frame is None

    # --- Frames: a far jump, the next frames after a short stay, a return ---
    cold = _frame_plan(expected, samples)
    if ex.parameters["quick"]:
        # Skip first visits (seconds each, owned by the frame identity) and
        # measure everything else on one known frame.
        cold = cold[:1]
    ex.final_evidence["frames_cold"] = cold
    for index in cold:
        probe.run("frame.jump", lambda index=index: frame_control.setValue(index + 1), ready=shown(index))
        yield ex.settle(0.7)  # the stay during which neighbours are prepared
        probe.run("frame.next", lambda index=index: frame_control.setValue(index + 2), ready=shown(index + 1))
        yield ex.settle(0.1)
    for index in cold:
        probe.run("frame.return", lambda index=index: frame_control.setValue(index + 1), ready=shown(index))
        yield ex.settle(0.1)

    # --- Selection and editing on the frame with the most markup ---
    candidates = cold if ex.parameters["quick"] else cold + [0, 1, 2]
    busiest = max(candidates, key=lambda index: _markup_count(ex, frame_control, frame_manager, bridge, index))
    probe.run("frame.return", lambda: frame_control.setValue(busiest + 1), ready=shown(busiest))
    selector.fit_zoom()
    yield ex.settle(0.4)
    scene.tool("select")
    yield ex.settle(0.2)
    leaves = _leaf_elements(canvas, view, samples)
    ex.final_evidence["selection_frame"] = busiest
    ex.final_evidence["selection_frame_content"] = {
        "elements": len(view.elements_to_draw), "features": len(view.features_to_draw),
        "edges": len(view.edges_to_draw), "scale": round(float(view.scale_factor), 3),
        "viewport": [view.visibleRegion().boundingRect().width(), view.visibleRegion().boundingRect().height()],
    }
    ex.final_evidence["selection_targets"] = len(leaves)
    if len(leaves) < 2:
        raise PrerequisiteUnavailable("На кадрах проекта нет рамок, пригодных для выбора указателем")
    for item in leaves:
        centre = ((item.x1 + item.x2) / 2, (item.y1 + item.y2) / 2)
        probe.run("select.canvas", lambda centre=centre: scene.click(*centre))
        yield ex.settle(0.05)

    info.tabs.setCurrentWidget(info.elements_tab)
    info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
    yield ex.settle(0.4)
    tree = info.element_tree

    def tree_rows(count=None):
        """Rows of the measured frames; a tree refresh replaces its items."""
        by_id = {tree._subject_id_for_item(row): row for row in tree._all_items() if tree._subject_id_for_item(row)}
        rows = [by_id[item.id] for item in leaves if item.id in by_id]
        return rows if count is None else rows[:count]

    def select_row(row):
        tree.setCurrentItem(row)
        tree._request_item_selection(row, Qt.KeyboardModifier.NoModifier)

    for row in tree_rows():
        probe.run("select.tree", lambda row=row: select_row(row))
        yield ex.settle(0.05)
    ex.final_evidence["tree_targets"] = len(tree_rows())

    # Hover and repaint of the same frame, as during ordinary pointing.
    visible = view.visibleRegion().boundingRect()
    for index in range(samples * 3):
        item = leaves[index % len(leaves)]
        point = QPointF((item.x1 + item.x2) / 2, (item.y1 + item.y2) / 2)
        # Entering another frame changes the highlight; moving inside it does not.
        probe.timed("canvas.hover.enter", lambda point=point: scene.move(point.x(), point.y()))
        probe.timed("canvas.hover.inside", lambda point=point: scene.move(point.x() + 1, point.y() + 1))
        probe.timed("canvas.repaint", lambda: view.repaint(visible))

    # Move a frame with the pointer, commit, undo.
    history = selector.project_undo_service
    for item in leaves[:max(2, samples // 2)]:
        start = ((item.x1 + item.x2) / 2, (item.y1 + item.y2) / 2)
        before = (item.x1, item.y1, item.x2, item.y2)
        probe.run("edit.select", lambda start=start: scene.click(*start))
        baseline = history.stack.index()
        probe.run("edit.press", lambda start=start: scene.press(*start))
        for step in range(1, 13):
            probe.timed("edit.drag", lambda start=start, step=step: scene.move(start[0] + step, start[1] + step, held=True))
        with scene.accept_geometry_change():
            probe.run("edit.commit", lambda start=start: scene.release(start[0] + 12, start[1] + 12))
        moved = history.stack.index() == baseline + 1
        ex.check("Pointer move created one undo command", True, moved, matches=moved)
        probe.run("edit.undo", lambda: scene.action("selectorUndoAction"))
        current = canvas.elements_cache[item.id]
        restored = (current.x1, current.y1, current.x2, current.y2) == before
        ex.check("Undo restored the moved frame", True, restored, matches=restored)
        yield ex.settle(0.05)

    # --- Inspector projections ---
    for _ in range(max(2, samples // 2)):
        probe.run("inspector.refresh", selector.info_panel_controller.refresh_element_tree)
        yield ex.settle(0.05)
    info.element_tree_tabs.setCurrentWidget(info.graph_block)
    yield ex.wait(lambda: graph.graph_view._page_ready, "Element graph became ready", seconds=30)
    for row in tree_rows(max(2, samples // 2)):
        probe.run("select.tree.graph-open", lambda row=row: select_row(row),
                  ready=lambda: graph.graph_view._graph_update_in_flight is None)
        yield ex.settle(0.05)

    # --- Processing panel ---
    from screen_selector.cv.panel.constants import (
        MODE_KEY_ROLE, get_current_algo_ui_mode, restore_algo_mode_selection,
    )
    panel = selector.cv_panel_widget
    tabs = selector.capture_tabs
    original = {"ui_mode": get_current_algo_ui_mode(panel),
                "single_method": panel.single_method_box.currentData(MODE_KEY_ROLE)}
    ex.defer(tabs.setCurrentIndex, tabs.currentIndex())
    ex.defer(restore_algo_mode_selection, panel, original)
    probe.run("cv.open", lambda: tabs.setCurrentWidget(selector.cv_panel_scroll))
    yield ex.settle(0.1)
    for mode in ("single_method", "pipeline_linear", "pipeline_graph", "single_method"):
        probe.run("cv.mode", lambda mode=mode: restore_algo_mode_selection(
            panel, {"ui_mode": mode, "single_method": "Edges"}))
        yield ex.settle(0.05)
    methods = [panel.single_method_box.itemData(index, MODE_KEY_ROLE)
               for index in range(panel.single_method_box.count())]
    methods = [method for method in methods if method][:samples]
    ex.final_evidence["cv_methods"] = methods
    for method in methods:
        probe.run("cv.method", lambda method=method: restore_algo_mode_selection(
            panel, {"ui_mode": "single_method", "single_method": method}))
        yield ex.settle(0.05)
    # Selecting another object with the panel open is the common processing loop.
    info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
    yield ex.settle(0.3)
    for row in tree_rows(max(2, samples // 2)):
        probe.run("select.tree.cv-open", lambda row=row: select_row(row))
        yield ex.settle(0.05)

    yield from _measure_background_autosave(ex)
    ex.screenshot("project-responsiveness")


def _markup_count(ex, frame_control, frame_manager, bridge, index):
    """Number of visible frames after showing ``index``; used only to pick a busy frame."""
    app = QApplication.instance()
    frame_control.setValue(index + 1)
    deadline = perf_counter() + 20
    while not (frame_manager.current_frame == index and bridge._loading_frame is None):
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents)
        sleep(0.002)
        if perf_counter() > deadline:
            raise TimeoutError("Timeline preview did not finish")
    return len(ex.canvas.visible_frame_maps().elements)


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=project_responsiveness, parent=parent, prepare=False,
                                retain_project=True)
