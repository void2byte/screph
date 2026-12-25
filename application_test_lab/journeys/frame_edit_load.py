"""Cost of moving and resizing one frame of a large project, per pointer move.

Each move of a drag or a resize is a real ``QMouseEvent`` followed until the
event loop is idle, so its cost includes the render projection, the paint of
every pane and every slot that answers the move. Presses and plain pointer
moves are measured the same way; release (the commit), Undo, selection and the
idle ``ambient.*`` phases are observed for a fixed window, because a large
project never stays idle long after a commit. The scenario edits the
frames named in ``element_ids`` (each on its own timeline frame) and undoes
every edit, so the working copy ends as it was loaded.

Results go to ``frame-edit-load.json``: per phase the handler time, the flush
until idle, owner timers and the GUI-thread stack samples. ``profile`` adds a
cProfile file per phase. In Python 3.12 cProfile observes every thread, so the
GUI-thread sampler is the reference for what blocks the interface.
"""

from __future__ import annotations

import cProfile
from collections import Counter, defaultdict
from contextlib import ExitStack
from importlib import import_module
import json
import pstats
from pathlib import Path
import statistics
import sys
from threading import get_ident
from time import perf_counter, sleep
from unittest.mock import patch

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from .base import PrerequisiteUnavailable

SCENARIO_ID = "selector.frame-edit-load"
# A pointer move is finished when the loop stays idle this long.
IDLE_MS = 30
# A commit starts work that returns to the GUI later, while the application
# keeps ambient activity (pulses, heartbeats); it is observed for a fixed window.
COMMIT_WINDOW_MS = 1500
# A pause of the loop this long is noticeable during an edit.
STALL_MS = 8.0
BUSY_TURN_MS = 1.5
FLUSH_LIMIT_S = 60

# (module, class or None, attribute, metric); a missing owner is reported, not fatal.
OWNER_TIMERS = (
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "handle_mouse_move", "handler.move"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "handle_mouse_press", "handler.press"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "handle_mouse_release", "handler.release"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "update_view", "update_view"),
    ("screen_selector.selector.ui.canvas.rendering.projection_builder", None,
     "build_canvas_render_snapshot", "projection.build"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "visible_frame_maps", "visible_frame_maps"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "visible_elements_map",
     "visible_elements_map"),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "visible_features_map",
     "visible_features_map"),
    ("screen_selector.selector.ui.canvas.rendering.edge_layout", "EdgeLayoutEngine", "compute", "edge_layout"),
    ("screen_selector.selector.ui.canvas.rendering.paint_pipeline", "CanvasPaintPipeline", "paint", "paint"),
    ("screen_selector.selector.application.authoring.geometry_transaction", "FrameGeometryTransaction",
     "current", "tx.current"),
    ("screen_selector.selector.application.authoring.geometry_transaction", "FrameGeometryTransaction",
     "allowed", "tx.allowed"),
    ("screen_selector.selector.application.authoring.geometry_transaction", "FrameGeometryTransaction",
     "finish", "tx.finish"),
    ("screen_selector.selector.ui.canvas.interaction.frames.constraints", None, "snap_axes", "snap_axes"),
    ("screen_selector.selector.ui.canvas.interaction.frames.resizing", None, "target_at_point", "resize_target"),
    ("screen_selector.selector.persistence.data_manager", "DataManager", "trigger_auto_save", "autosave.trigger"),
    ("screen_selector.selector.persistence.data_manager", "DataManager", "capture_auto_save_snapshot",
     "autosave.snapshot"),
)


def _summary(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median": round(statistics.median(ordered), 3),
        "p90": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 3),
        "max": round(ordered[-1], 3),
        "mean": round(statistics.fmean(ordered), 3),
    }


class Recorder:
    """Turns, owner timers and optional cProfile spans, grouped by phase."""

    def __init__(self, ex, sampler, *, profile, trace_updates=False):
        self.ex = ex
        self.trace_updates = trace_updates
        # phase -> Counter of (caller, full|rect) and list of painted area shares.
        self.update_calls = defaultdict(Counter)
        self.paint_areas = defaultdict(list)
        # phase -> Counter of (event, widget class/objectName) for every widget.
        self.widget_events = defaultdict(Counter)
        self.sampler = sampler
        self.phase = None
        self.gui = get_ident()
        self.turns = defaultdict(list)
        self.owner = defaultdict(lambda: defaultdict(list))
        self.missing = []
        self.profile = profile
        self.profiles = {}

    def install(self, scope):
        for module_name, class_name, attribute, name in OWNER_TIMERS:
            try:
                owner = import_module(module_name)
                if class_name is not None:
                    owner = getattr(owner, class_name)
                original = getattr(owner, attribute)
            except (ImportError, AttributeError):
                self.missing.append(f"{module_name}:{class_name}.{attribute}")
                continue
            scope.enter_context(patch.object(owner, attribute, self._measured(original, name)))
        if self.trace_updates:
            self._install_update_trace(scope)

    def _install_update_trace(self, scope):
        """Who asks the Canvas for a repaint, and how much of it gets painted."""
        from screen_selector.selector.ui.canvas.rendering.paint_pipeline import CanvasPaintPipeline
        from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

        recorder = self
        native_update = CanvasWidgetView.update
        native_paint = CanvasPaintPipeline.paint

        def update(view, *args):
            if recorder.phase is not None:
                frame = sys._getframe(1)
                caller = f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno} {frame.f_code.co_name}"
                recorder.update_calls[recorder.phase][(caller, "rect" if args else "full")] += 1
            return native_update(view, *args)

        def paint(pipeline, view, event):
            if recorder.phase is not None:
                rect, whole = event.rect(), view.visibleRegion().boundingRect()
                share = (rect.width() * rect.height()) / max(1, whole.width() * whole.height())
                recorder.paint_areas[recorder.phase].append(round(share, 3))
            return native_paint(pipeline, view, event)

        scope.enter_context(patch.object(CanvasWidgetView, "update", update))
        scope.enter_context(patch.object(CanvasPaintPipeline, "paint", paint))

        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QWidget

        kinds = {QEvent.Type.Paint: "paint", QEvent.Type.LayoutRequest: "layout",
                 QEvent.Type.Resize: "resize", QEvent.Type.Move: "move"}

        class WidgetEvents(QObject):
            def eventFilter(self, receiver, event):
                if recorder.phase is not None and isinstance(receiver, QWidget):
                    kind = kinds.get(event.type())
                    if kind is not None:
                        name = type(receiver).__name__
                        label = receiver.objectName()
                        recorder.widget_events[recorder.phase][
                            f"{kind} {name}" + (f"#{label}" if label else "")] += 1
                return False

        watcher = WidgetEvents()
        application = QApplication.instance()
        application.installEventFilter(watcher)
        scope.callback(application.removeEventFilter, watcher)

    def _measured(self, operation, name):
        def call(*args, **kwargs):
            started = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                if self.phase is not None and get_ident() == self.gui:
                    self.owner[self.phase][name].append((perf_counter() - started) * 1000)
        return call

    def turn(self, phase, action, *, window_ms=None):
        """Deliver one user input and follow the event loop.

        Without ``window_ms`` the turn ends when the loop is idle for
        ``IDLE_MS``; with it the loop is observed for that fixed window and the
        flush ends at the last noticeable pause (``STALL_MS``).
        """
        app = QApplication.instance()
        calls_before = {name: len(values) for name, values in self.owner[phase].items()}
        profiler = None
        if self.profile:
            profiler = self.profiles.setdefault(phase, cProfile.Profile())
        self.phase = phase
        self.sampler.watch(phase)
        if profiler is not None:
            profiler.enable()
        started = perf_counter()
        try:
            action()
            handled = perf_counter()
            self.sampler.watch(phase + "~flush")
            last_busy = handled
            longest = 0.0
            busy = 0.0
            while True:
                turn_started = perf_counter()
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents)
                now = perf_counter()
                spent = now - turn_started
                longest = max(longest, spent)
                if spent * 1000 >= BUSY_TURN_MS:
                    busy += spent
                if window_ms is None:
                    if spent * 1000 >= BUSY_TURN_MS:
                        last_busy = now
                    elif (now - last_busy) * 1000 >= IDLE_MS:
                        break
                else:
                    if spent * 1000 >= STALL_MS:
                        last_busy = now
                    if (now - handled) * 1000 >= window_ms:
                        break
                if now - started > FLUSH_LIMIT_S:
                    raise TimeoutError(f"{phase}: the GUI did not become idle")
                if spent < 0.0005:
                    sleep(0.0005)
        finally:
            if profiler is not None:
                profiler.disable()
            self.sampler.watch(None)
            self.phase = None
        calls = {name: len(values) - calls_before.get(name, 0)
                 for name, values in self.owner[phase].items()}
        record = {
            "handler_ms": (handled - started) * 1000,
            "flush_ms": max(0.0, (last_busy - handled) * 1000),
            "total_ms": max(handled, last_busy) * 1000 - started * 1000,
            "longest_turn_ms": longest * 1000,
            "busy_after_ms": busy * 1000,
            "paints": calls.get("paint", 0),
            "projections": calls.get("projection.build", 0),
        }
        self.turns[phase].append(record)
        return record

    def report(self):
        phases = {}
        for phase, records in self.turns.items():
            owners = {}
            for name, values in self.owner[phase].items():
                owners[name] = {
                    "calls_per_turn": round(len(values) / max(1, len(records)), 2),
                    "per_call": _summary(values),
                    "ms_per_turn": round(sum(values) / max(1, len(records)), 3),
                }
            phases[phase] = {
                "update_callers": {f"{caller} [{kind}]": count for (caller, kind), count
                                   in self.update_calls[phase].most_common(12)},
                "paint_area_share": _summary(self.paint_areas[phase]),
                "widget_events_per_turn": {
                    key: round(count / max(1, len(records)), 2)
                    for key, count in self.widget_events[phase].most_common(25)
                },
                "turns": len(records),
                "handler_ms": _summary([item["handler_ms"] for item in records]),
                "flush_ms": _summary([item["flush_ms"] for item in records]),
                "total_ms": _summary([item["total_ms"] for item in records]),
                "longest_turn_ms": _summary([item["longest_turn_ms"] for item in records]),
                "busy_after_ms": _summary([item["busy_after_ms"] for item in records]),
                "paints_per_turn": round(sum(item["paints"] for item in records) / max(1, len(records)), 2),
                "owners": dict(sorted(owners.items(), key=lambda kv: -kv[1]["ms_per_turn"])),
                "raw_total_ms": [round(item["total_ms"], 2) for item in records],
            }
        return phases

    def dump_profiles(self, output):
        paths = {}
        for name, profiler in self.profiles.items():
            path = output / f"profile-{name}.prof"
            profiler.dump_stats(str(path))
            with (output / f"profile-{name}.txt").open("w", encoding="utf-8") as stream:
                stats = pstats.Stats(profiler, stream=stream)
                stats.sort_stats("cumulative").print_stats(60)
                stats.sort_stats("tottime").print_stats(40)
            paths[name] = str(path)
        return paths


def _accept_geometry_dialog():
    """Answer the optional geometry decision outside the measured turn.

    The dialog is off by default; a polling timer inside the turn would keep the
    event loop busy and hide the idle point the measurement waits for.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton

    for widget in QApplication.topLevelWidgets():
        if widget.objectName() == "canvasGeometryChangeDialog" and widget.isVisible():
            button = widget.findChild(QAbstractButton, "canvasGeometryCommitButton")
            if button is not None:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                QApplication.processEvents()


def _box(canvas, element_id):
    item = canvas.elements_cache[element_id]
    return float(item.x1), float(item.y1), float(item.x2), float(item.y2)


def _frame_facts(canvas, view):
    frames = canvas.visible_frame_maps()
    hub = getattr(canvas, "projection_hub", None)
    pane_ids = getattr(hub, "pane_ids", None)
    region = view.visibleRegion().boundingRect()
    return {
        "visible_elements": len(frames.elements),
        "visible_features": len(frames.features),
        "edges_drawn": len(getattr(view, "edges_to_draw", ()) or ()),
        "scale": round(float(view.scale_factor), 4),
        "viewport": [region.width(), region.height()],
        "panes": len(pane_ids()) if callable(pane_ids) else None,
        "device_pixel_ratio": float(view.devicePixelRatioF()),
    }


def frame_edit_load(ex):
    from .project_performance import open_project_copy
    from .project_responsiveness import GuiSampler

    try:
        yield from open_project_copy(ex)
    except RuntimeError:
        # The load transaction keeps its reason in the report, not in the log.
        report = getattr(ex.canvas.data_manager, "current_load_report", None)
        ex.final_evidence["load_report"] = json.loads(json.dumps(report, default=str))
        raise
    selector, canvas, scene = ex.selector, ex.canvas, ex.scene
    view = scene.view
    steps = int(ex.parameters["steps"])
    repeats = int(ex.parameters["repeats"])
    element_ids = [item.strip() for item in str(ex.parameters["element_ids"]).split(",") if item.strip()]
    missing = [item for item in element_ids if item not in canvas.elements_cache]
    if not element_ids or missing:
        raise PrerequisiteUnavailable("Укажите существующие ID рамок: " + ", ".join(missing))

    sampler = GuiSampler()
    ex.defer(sampler.close)
    recorder = Recorder(ex, sampler, profile=bool(ex.parameters["profile"]),
                        trace_updates=bool(ex.parameters.get("trace_updates")))
    scope = ExitStack()
    ex.defer(scope.close)
    recorder.install(scope)
    facts = {
        "project": {
            "elements": len(canvas.elements_cache),
            "features": len(canvas.features_cache),
            "edges": len(getattr(canvas, "edges_map", {}) or {}),
            "timeline_frames": ex.final_evidence.get("timeline_frame_count"),
        },
        "owner_timers_missing": recorder.missing,
        "autosave_dir_configured": bool(getattr(canvas.data_manager, "auto_save_base_dir", "")),
        "frames": {},
    }

    def write_report():
        sampler.close()
        payload = {"facts": facts, "phases": recorder.report(), "hotspots": sampler.report(top=40)}
        if recorder.profiles:
            payload["profiles"] = recorder.dump_profiles(ex.output)
        path = ex.output / "frame-edit-load.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        ex.final_evidence["frame_edit_load_path"] = str(path)
        for phase, data in payload["phases"].items():
            if data["total_ms"]:
                ex.performance.observe("edit." + phase + ".total", data["total_ms"]["median"])

    ex.defer(write_report)

    selector.ensure_capture_ui(show=True)
    frame_manager = selector.screen_capture_widget.controller.model.frame_manager
    expected = ex.final_evidence.get("timeline_frame_count", 0)
    if expected:
        yield ex.wait(lambda: frame_manager.get_frame_count() == expected, "Capture timeline loaded", seconds=60)
    bridge = selector.capture_bridge
    history = selector.project_undo_service
    yield ex.settle(1.0)

    for element_id in element_ids:
        canvas.update_view_for_selection(element_id)
        yield ex.wait(
            lambda element_id=element_id: element_id in canvas.visible_frame_maps().elements
            and getattr(bridge, "_loading_frame", None) is None,
            f"Frame of {element_id} is shown", seconds=90)
        selector.fit_zoom()
        yield ex.settle(0.5)
        scene.tool("universal")
        # Neighbour frames are prepared during a stay; measure after it.
        yield ex.settle(3.0)
        facts["frames"][element_id] = _frame_facts(canvas, view)

    for repeat in range(repeats):
        for element_id in element_ids:
            if element_id not in canvas.visible_frame_maps().elements:
                canvas.update_view_for_selection(element_id)
                yield ex.wait(
                    lambda element_id=element_id: element_id in canvas.visible_frame_maps().elements
                    and getattr(bridge, "_loading_frame", None) is None,
                    f"Frame of {element_id} is shown again", seconds=90)
                selector.fit_zoom()
                yield ex.settle(3.0)
            x1, y1, x2, y2 = before = _box(canvas, element_id)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            # The loop's own activity without input, before this frame is edited.
            recorder.turn("ambient.before", lambda: None, window_ms=3000)
            recorder.turn("select.click", lambda: scene.click(cx, cy), window_ms=COMMIT_WINDOW_MS)
            # Plain pointer moves: inside the frame, then across the image.
            for step in range(steps):
                recorder.turn("hover.inside", lambda step=step: scene.move(cx + step % 5 - 2, cy + step % 3 - 1))
            width = float(canvas.image_source.image.width())
            left, right = max(4.0, cx - 300.0), min(width - 4.0, cx + 300.0)
            for step in range(steps):
                recorder.turn("hover.sweep", lambda step=step: scene.move(
                    left + (right - left) * step / max(1, steps - 1), cy))

            # Drag the frame by its middle.
            recorder.turn("select.click", lambda: scene.click(cx, cy), window_ms=COMMIT_WINDOW_MS)
            baseline = history.stack.index()
            recorder.turn("drag.press", lambda: scene.press(cx, cy))
            for step in range(1, steps + 1):
                recorder.turn("drag.move", lambda step=step: scene.move(cx + 2 * step, cy + step, held=True))
            dragging = canvas._selection_translation is not None
            ex.check(f"Drag of {element_id} became a translation", True, dragging, matches=dragging)
            recorder.turn("drag.commit", lambda: scene.release(cx + 2 * steps, cy + steps),
                          window_ms=COMMIT_WINDOW_MS)
            _accept_geometry_dialog()
            moved = history.stack.index() == baseline + 1
            ex.check(f"Drag of {element_id} created one undo command", True, moved, matches=moved)
            if moved:
                recorder.turn("drag.undo", lambda: scene.action("selectorUndoAction"), window_ms=COMMIT_WINDOW_MS)
            restored = _box(canvas, element_id) == before
            ex.check(f"Undo restored {element_id} after the drag", True, restored, matches=restored)

            # Resize by the bottom-right handle of the selected frame.
            recorder.turn("select.click", lambda: scene.click(cx, cy), window_ms=COMMIT_WINDOW_MS)
            baseline = history.stack.index()
            recorder.turn("resize.hover", lambda: scene.move(x2, y2))
            recorder.turn("resize.press", lambda: scene.press(x2, y2))
            resizing = getattr(canvas, "_universal_resize_target", None) is not None
            ex.check(f"Press on the corner of {element_id} began a resize", True, resizing, matches=resizing)
            for step in range(1, steps + 1):
                recorder.turn("resize.move", lambda step=step: scene.move(x2 + 2 * step, y2 + step, held=True))
            recorder.turn("resize.commit", lambda: scene.release(x2 + 2 * steps, y2 + steps),
                          window_ms=COMMIT_WINDOW_MS)
            _accept_geometry_dialog()
            resized = history.stack.index() == baseline + 1
            ex.check(f"Resize of {element_id} created one undo command", True, resized, matches=resized)
            if resized:
                recorder.turn("resize.undo", lambda: scene.action("selectorUndoAction"), window_ms=COMMIT_WINDOW_MS)
            restored = _box(canvas, element_id) == before
            ex.check(f"Undo restored {element_id} after the resize", True, restored, matches=restored)
            recorder.turn("ambient.after", lambda: None, window_ms=3000)
            yield ex.settle(0.3)

    # The copy must not be left dirty: a dirty project is saved synchronously on close.
    save_now = getattr(canvas.data_manager, "save_auto_save_now", None)
    if callable(save_now):
        save_now()
        yield ex.wait(lambda: not canvas.data_manager.autosave_in_progress, "Autosave finished", seconds=120)
    ex.screenshot("frame-edit-load")


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=frame_edit_load, parent=parent, prepare=False,
                                retain_project=True)
