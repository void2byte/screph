"""How the interface answers the user while an external agent works over MCP.

A "user" thread posts interface actions at random moments, the way input
arrives: change the width of a dock, zoom the Canvas with the wheel, scroll it.
Each action is a queued event, so it waits behind whatever the GUI thread is
doing. Its response time runs from the post to the first paint of the widget
it changed. The same actions are measured first with no agent, then while an
"agent" thread opens a controlled external task through the application broker
and keeps calling task tools over the task's own MCP connection (the read mix
of a real markup agent: competence, element queries, object pages, CV
workflow and the task context).

Results go to ``mcp-ui-load.json``: response, queue wait and handler time per
action and phase, event-loop stalls, GUI time per agent tool, agent call
times and GUI-thread stack samples per phase.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import ExitStack
from importlib import import_module
import json
import random
import statistics
from threading import Event, Thread, get_ident
from time import perf_counter, sleep
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QDockWidget, QWidget

from .base import PrerequisiteUnavailable

SCENARIO_ID = "agent.mcp-ui-load"
HEARTBEAT_MS = 10
STALL_BUCKETS_MS = (50, 100, 250, 500, 1000)
ACTION_TIMEOUT_S = 20.0
DOCK_STEP_PX = 24
WIDGET_EVENTS = {QEvent.Type.Paint: "paint", QEvent.Type.LayoutRequest: "layout",
                 QEvent.Type.Resize: "resize", QEvent.Type.Move: "move"}

# (module, class, attribute, metric, key) measured on the GUI thread; key names
# the tool when the call object carries one.
GUI_TIMERS = (
    ("ai_agent.external.bootstrap", "ApplicationControl", "_dispatch", "broker", "name"),
    ("ai_agent.chat.tool_dispatcher", "AgentToolDispatcher", "_perform", "task_tool", "kind"),
    ("ai_agent.external.session", "ExternalAgentSession", "_read_status", "task_status", None),
    ("screen_selector.selector.ui.canvas.rendering.paint_pipeline", "CanvasPaintPipeline", "paint",
     "canvas.paint", None),
    ("screen_selector.selector.ui.canvas.rendering.element_renderer_view", "ElementRendererView",
     "draw_elements", "canvas.elements", None),
    ("screen_selector.selector.ui.canvas.rendering.edge_renderer_view", "EdgeRendererView", "draw_edges",
     "canvas.edges", None),
    ("screen_selector.selector.ui.canvas.rendering.base_image_renderer", "BaseImageRenderer", "draw",
     "canvas.base_image", None),
    ("screen_selector.selector.ui.image_inspection.magnifier_view", "MagnifierView", "paintEvent",
     "magnifier.paint", None),
    ("screen_selector.selector.ui.zoom.zoom_manager", "ZoomManager", "wheel_zoom_at", "zoom.wheel", None),
    ("screen_selector.selector.ui.canvas.widgets.canvas", "CanvasWidgetView", "set_scale_factor",
     "zoom.set_scale", None),
    ("screen_selector.selector.main_window", "MainWindow", "update_status_bar", "status_bar", None),
    ("screen_selector.selector.ui.canvas.controller", "CanvasController", "update_view", "update_view", None),
    ("screen_selector.selector.ui.canvas.rendering.raster_layer", None, "draw_rescaled", "layer.rescaled", None),
    ("screen_selector.selector.ui.canvas.rendering.edge_renderer_view", "EdgeRendererView", "_render_layer",
     "edges.render_layer", None),
    ("screen_selector.selector.ui.canvas.rendering.element_renderer_view", "ElementRendererView", "_render_layer",
     "elements.render_layer", None),
    ("screen_selector.selector.ui.canvas.rendering.element_renderer_view", "ElementRendererView",
     "_draw_elements_direct", "elements.direct", None),
)


def _summary(values):
    if not values:
        return None
    ordered = sorted(values)
    return {"n": len(ordered), "median": round(statistics.median(ordered), 2),
            "p90": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 2),
            "max": round(ordered[-1], 2), "mean": round(statistics.fmean(ordered), 2)}


class _ActionEvent(QEvent):
    TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, record):
        super().__init__(self.TYPE)
        self.record = record


class UserActions(QObject):
    """Runs a posted action on the GUI thread and waits for its paint."""

    def __init__(self, recorder, actions):
        super().__init__()
        self.recorder = recorder
        self.actions = actions
        self.pending = None
        QApplication.instance().installEventFilter(self)

    def close(self):
        QApplication.instance().removeEventFilter(self)

    def event(self, event):
        if event.type() != _ActionEvent.TYPE:
            return super().event(event)
        record = event.record
        if record["phase"] is not None:
            # Stacks and widget events between the action and its paint.
            self.recorder.sampler.watch(record["phase"] + ":" + record["action"])
            self.recorder.action_label = record["action"]
        record["started"] = perf_counter()
        action, target = self.actions[record["action"]]
        try:
            action()
        except Exception as exc:  # a failed action is a result, not a crash
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["handled"] = perf_counter()
        record["target"] = target
        self.pending = record
        if "error" in record:
            self._finish(record["handled"])
        return True

    def eventFilter(self, receiver, event):
        record = self.pending
        if record is not None and isinstance(receiver, QWidget):
            kind = WIDGET_EVENTS.get(event.type())
            if kind is not None and self.recorder.trace_widgets:
                label = receiver.objectName()
                self.recorder.widget_events[record["phase"] + ":" + record["action"]][
                    f"{kind} {type(receiver).__name__}" + (f"#{label}" if label else "")] += 1
            if (event.type() == QEvent.Type.Paint
                    and (receiver is record["target"] or record["target"].isAncestorOf(receiver))):
                self._finish(perf_counter())
        return False

    def _finish(self, painted):
        record, self.pending = self.pending, None
        if record["phase"] is not None and self.recorder.phase is not None:
            self.recorder.sampler.watch(self.recorder.phase)
        self.recorder.action_label = None
        record["painted"] = painted
        record["done"].set()


class UserThread(Thread):
    """Posts actions at random moments, one at a time, like a person."""

    def __init__(self, receiver, order, interval_ms, recorder):
        super().__init__(name="lab-user-input", daemon=True)
        self.receiver = receiver
        self.order = order
        self.interval_ms = interval_ms
        self.recorder = recorder
        self.stop = Event()
        self.random = random.Random(7)

    def run(self):
        index = 0
        while not self.stop.is_set():
            name = self.order[index % len(self.order)]
            index += 1
            record = {"action": name, "phase": self.recorder.phase, "done": Event()}
            record["posted"] = perf_counter()
            QApplication.postEvent(self.receiver, _ActionEvent(record))
            if not record["done"].wait(ACTION_TIMEOUT_S):
                record["timeout"] = True
            self.recorder.add_action(record)
            low, high = self.interval_ms
            self.stop.wait(self.random.uniform(low, high) / 1000)


class AgentThread(Thread):
    """Calls task tools through the broker like an external MCP client."""

    def __init__(self, control, task_id, pause_ms, recorder):
        super().__init__(name="lab-agent-calls", daemon=True)
        self.control = control
        self.task_id = task_id
        self.pause_ms = pause_ms
        self.recorder = recorder
        self.stop = Event()

    def task(self, tool, arguments=None):
        started = perf_counter()
        error = ""
        try:
            result = self.control.call("screph_app_task_tool", {
                "task_id": self.task_id, "tool": tool, "arguments": arguments or {}})
        except Exception as exc:
            result, error = None, f"{type(exc).__name__}: {exc}"
        elapsed = (perf_counter() - started) * 1000
        status = _status(result) if not error else "exception"
        label = tool if tool != "screph_call" else (arguments or {}).get("name", tool)
        self.recorder.add_call(label, elapsed, status, error)
        return result

    def run(self):
        sequence = (
            ("screph_call", {"name": "agent.use_competence", "arguments": {"competence": "canvas"}}),
            ("screph_call", {"name": "canvas.query_elements", "arguments": {
                "conditions": [{"metric": "diagonal", "operator": "gt", "value": 10}]}}),
            ("screph_call", {"name": "canvas.inspect_objects", "arguments": {}}),
            ("screph_call", {"name": "agent.use_competence", "arguments": {"competence": "cv"}}),
            ("screph_call", {"name": "cv.inspect_workflow", "arguments": {}}),
            ("screph_call", {"name": "agent.use_competence", "arguments": {"competence": "capture"}}),
            ("screph_call", {"name": "capture.inspect_timeline", "arguments": {}}),
        )
        index = 0
        while not self.stop.is_set():
            if index % (len(sequence) * 2) == 0:
                self.task("screph_context")
            tool, arguments = sequence[index % len(sequence)]
            index += 1
            self.task(tool, arguments)
            self.stop.wait(self.pause_ms / 1000)


def _status(result):
    if isinstance(result, dict):
        return str(result.get("status") or result.get("error_code") or "dict")
    content = getattr(result, "content", None)
    if content:
        try:
            body = json.loads(content[0].get("text", "{}"))
            if isinstance(body, dict):
                return str(body.get("status") or body.get("error_code") or "content")
        except (ValueError, AttributeError, TypeError):
            return "content"
        return "content"
    return type(result).__name__


class Recorder:
    def __init__(self, sampler, *, trace_widgets=False):
        self.sampler = sampler
        self.trace_widgets = trace_widgets
        self.widget_events = defaultdict(Counter)
        self.action_label = None
        self.phase = None
        self.gui = get_ident()
        self.actions = defaultdict(list)
        self.calls = defaultdict(lambda: defaultdict(list))
        self.call_status = defaultdict(Counter)
        self.call_errors = Counter()
        self.gui_time = defaultdict(lambda: defaultdict(list))
        self.gaps = defaultdict(list)
        self.phase_seconds = {}
        self.missing = []
        self._last_beat = None
        self._beat = QTimer()
        self._beat.setTimerType(Qt.TimerType.PreciseTimer)
        self._beat.setInterval(HEARTBEAT_MS)
        self._beat.timeout.connect(self._heartbeat)

    def install(self, scope):
        for module_name, class_name, attribute, metric, key in GUI_TIMERS:
            try:
                owner = import_module(module_name)
                if class_name is not None:
                    owner = getattr(owner, class_name)
                original = getattr(owner, attribute)
            except (ImportError, AttributeError):
                self.missing.append(f"{module_name}:{class_name}.{attribute}")
                continue
            scope.enter_context(patch.object(owner, attribute, self._timed(original, metric, key)))

    def _timed(self, operation, metric, key):
        recorder = self

        def call(*args, **kwargs):
            started = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                if recorder.phase is not None and get_ident() == recorder.gui:
                    name = metric
                    if key and len(args) > 1:
                        name += ":" + str(getattr(args[1], key, "") or "-")
                    bucket = recorder.phase + (":" + recorder.action_label if recorder.action_label else "")
                    recorder.gui_time[bucket][name].append((perf_counter() - started) * 1000)
        return call

    def start(self, phase):
        self.phase = phase
        self.sampler.watch(phase)
        self._phase_started = perf_counter()
        self._last_beat = perf_counter()
        self._beat.start()

    def stop(self):
        self._beat.stop()
        if self.phase is not None:
            self.phase_seconds[self.phase] = perf_counter() - self._phase_started
        self.sampler.watch(None)
        self.phase = None

    def _heartbeat(self):
        now = perf_counter()
        if self.phase is not None and self._last_beat is not None:
            self.gaps[self.phase].append((now - self._last_beat) * 1000 - HEARTBEAT_MS)
        self._last_beat = now

    def add_action(self, record):
        self.actions[record["phase"]].append(record)

    def add_call(self, tool, elapsed, status, error):
        phase = self.phase or "between"
        self.calls[phase][tool].append(elapsed)
        self.call_status[tool][status] += 1
        if error:
            self.call_errors[error[:200]] += 1

    def report(self):
        phases = {}
        for phase in sorted(set(self.actions) | set(self.gaps) | set(self.calls) | set(self.gui_time)):
            by_action = defaultdict(lambda: defaultdict(list))
            timeouts = Counter()
            errors = Counter()
            for record in self.actions.get(phase, ()):
                name = record["action"]
                if record.get("timeout") or "painted" not in record:
                    timeouts[name] += 1
                    continue
                if "error" in record:
                    errors[record["error"][:160]] += 1
                by_action[name]["response_ms"].append((record["painted"] - record["posted"]) * 1000)
                by_action[name]["queue_wait_ms"].append((record["started"] - record["posted"]) * 1000)
                by_action[name]["handler_ms"].append((record["handled"] - record["started"]) * 1000)
                by_action[name]["paint_wait_ms"].append((record["painted"] - record["handled"]) * 1000)
            all_response = [value for item in by_action.values() for value in item["response_ms"]]
            gaps = [gap for gap in self.gaps.get(phase, ()) if gap > 0]
            seconds = self.phase_seconds.get(phase, 0) or 1
            stalls = {f">{limit}ms": sum(1 for gap in gaps if gap > limit) for limit in STALL_BUCKETS_MS}
            gui = {name: {"calls": len(values), "per_call": _summary(values),
                          "share_of_phase": round(sum(values) / 1000 / seconds, 3)}
                   for name, values in self.gui_time.get(phase, {}).items()}
            phases[phase] = {
                "seconds": round(seconds, 1),
                "response_ms_all": _summary(all_response),
                "actions": {name: {key: _summary(values) for key, values in item.items()}
                            for name, item in sorted(by_action.items())},
                "action_timeouts": dict(timeouts),
                "action_errors": dict(errors),
                "stalls": {**stalls, "longest_ms": round(max(gaps), 1) if gaps else 0,
                           "stalled_share": round(sum(gap for gap in gaps if gap > 16) / 1000 / seconds, 3)},
                "gui_time": dict(sorted(gui.items(), key=lambda kv: -kv[1]["share_of_phase"])),
                "agent_calls": {tool: _summary(values) for tool, values in self.calls.get(phase, {}).items()},
            }
        counts = Counter(f"{record['phase']}:{record['action']}"
                         for records in self.actions.values() for record in records)
        widgets = {label: {key: round(count / max(1, counts[label]), 2) for key, count in counter.most_common(30)}
                   for label, counter in self.widget_events.items()}
        return {"phases": phases, "widget_events_per_action": widgets,
                "call_status": {tool: dict(counter) for tool, counter in self.call_status.items()},
                "call_errors": dict(self.call_errors.most_common(10)), "timers_missing": self.missing}


class WheelBursts:
    """Fast wheel spins: events posted at a fixed pace without waiting.

    A person spinning the wheel does not wait for the picture. If one step
    costs more than the gap between notches, steps queue up and the zoom keeps
    going after the wheel stopped. Per burst: handled events, Canvas paints,
    their cost, the longest gap between two finished paints and the lag of the
    last paint after the last notch.
    """

    def __init__(self, view):
        from screen_selector.selector.ui.canvas.rendering.paint_pipeline import CanvasPaintPipeline
        from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

        self.view = view
        self.active = False
        self.paints = []
        self.wheels = []
        bursts = self
        native_paint = CanvasPaintPipeline.paint
        native_wheel = CanvasWidgetView.wheelEvent

        def paint(pipeline, target, event):
            started = perf_counter()
            try:
                return native_paint(pipeline, target, event)
            finally:
                if bursts.active and target is bursts.view:
                    bursts.paints.append((started, perf_counter()))

        def wheel(target, event):
            started = perf_counter()
            try:
                return native_wheel(target, event)
            finally:
                if bursts.active and target is bursts.view:
                    bursts.wheels.append((started, perf_counter()))

        self._patches = (patch.object(CanvasPaintPipeline, "paint", paint),
                         patch.object(CanvasWidgetView, "wheelEvent", wheel))

    def install(self, scope):
        for item in self._patches:
            scope.enter_context(item)

    def burst(self, ex, delta, count, gap_ms, label, results):
        view = self.view
        point = view.mapFrom(view.parentWidget(), view.parentWidget().rect().center()) \
            if view.parentWidget() is not None else view.rect().center()
        global_point = view.mapToGlobal(point)
        self.paints, self.wheels = [], []
        posted = []
        self.active = True

        def spin():
            for _ in range(count):
                event = QWheelEvent(QPointF(point), QPointF(global_point), QPoint(), QPoint(0, delta),
                                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                    Qt.ScrollPhase.NoScrollPhase, False)
                posted.append(perf_counter())
                QApplication.postEvent(view, event)
                sleep(gap_ms / 1000)

        thread = Thread(target=spin, name="lab-wheel-spin", daemon=True)
        started = perf_counter()
        thread.start()
        yield ex.wait(lambda: not thread.is_alive() and len(self.wheels) >= count, label + " wheel handled",
                      seconds=30)
        # Quiet: no Canvas paint for 300 ms after the last handled notch.
        yield ex.wait(lambda: perf_counter() - max([end for _, end in self.paints] or [started]) > 0.3,
                      label + " painted", seconds=30)
        self.active = False
        ends = [end for _, end in self.paints if end >= posted[0]]
        gaps = [b - a for a, b in zip([posted[0]] + ends, ends)]
        # Each notch is shown by the first paint that ends after it was handled.
        latencies = []
        for at, (_, handled) in zip(posted, self.wheels):
            shown = next((end for begin, end in self.paints if begin >= handled), None)
            if shown is not None:
                latencies.append((shown - at) * 1000)
        last_handled = self.wheels[-1][1] if self.wheels else posted[-1]
        spin_paints = [(b, e) for b, e in self.paints if b <= last_handled + 0.1]
        settle = [(b, e) for b, e in self.paints if b > last_handled + 0.1]
        spin_ends = [e for _, e in spin_paints]
        spin_gaps = [b - a for a, b in zip([posted[0]] + spin_ends, spin_ends)]
        results.setdefault(label, []).append({
            "notch_latency_ms": [round(value, 1) for value in latencies],
            "spin_frame_gap_ms": round(max(spin_gaps) * 1000, 1) if spin_gaps else None,
            "spin_paint_ms": [round((e - b) * 1000, 2) for b, e in spin_paints],
            "settle_paint_ms": [round((e - b) * 1000, 2) for b, e in settle],
            "notches": count, "handled": len(self.wheels), "paints": len(self.paints),
            "wheel_ms": [round((end - begin) * 1000, 2) for begin, end in self.wheels],
            "paint_ms": [round((end - begin) * 1000, 2) for begin, end in self.paints],
            "first_paint_after_first_notch_ms": round((ends[0] - posted[0]) * 1000, 1) if ends else None,
            "lag_after_last_notch_ms": round((max(ends) - posted[-1]) * 1000, 1) if ends else None,
            "longest_frame_gap_ms": round(max(gaps) * 1000, 1) if gaps else None,
            "spin_ms": round((posted[-1] - posted[0]) * 1000, 1),
            # Milliseconds from the first notch: when each was posted, handled, painted.
            "timeline": {
                "posted": [round((at - posted[0]) * 1000, 1) for at in posted],
                "wheel": [[round((a - posted[0]) * 1000, 1), round((b - posted[0]) * 1000, 1)]
                          for a, b in self.wheels],
                "paint": [[round((a - posted[0]) * 1000, 1), round((b - posted[0]) * 1000, 1)]
                          for a, b in self.paints],
            },
            "scale": round(float(view.scale_factor), 4),
        })


def _burst_summary(results):
    summary = {}
    for label, runs in results.items():
        def collect(key):
            return [value for run in runs for value in (run[key] if isinstance(run[key], list) else [run[key]])
                    if value is not None]
        summary[label] = {
            "runs": len(runs),
            "paints_per_notch": round(sum(run["paints"] for run in runs) / max(1, sum(run["notches"] for run in runs)), 2),
            "wheel_ms": _summary(collect("wheel_ms")),
            "paint_ms": _summary(collect("paint_ms")),
            "first_paint_ms": _summary(collect("first_paint_after_first_notch_ms")),
            "lag_after_last_notch_ms": _summary(collect("lag_after_last_notch_ms")),
            "longest_frame_gap_ms": _summary(collect("longest_frame_gap_ms")),
            "notch_latency_ms": _summary(collect("notch_latency_ms")),
            "spin_frame_gap_ms": _summary(collect("spin_frame_gap_ms")),
            "spin_paint_ms": _summary(collect("spin_paint_ms")),
            "settle_paint_ms": _summary(collect("settle_paint_ms")),
        }
    return {"summary": summary, "runs": results}


def _user_actions(selector, view):
    """Named actions: (callable, widget whose paint shows the response)."""
    docks = [dock for dock in selector.findChildren(QDockWidget)
             if dock.isVisible() and not dock.isFloating()
             and selector.dockWidgetArea(dock) in (Qt.DockWidgetArea.LeftDockWidgetArea,
                                                   Qt.DockWidgetArea.RightDockWidgetArea)]
    if not docks:
        raise PrerequisiteUnavailable("В окне Selector нет видимого бокового дока")
    dock = max(docks, key=lambda item: item.width() * item.height())
    state = {"grow": True}

    def resize_dock():
        width = dock.width() + (DOCK_STEP_PX if state["grow"] else -DOCK_STEP_PX)
        state["grow"] = not state["grow"]
        selector.resizeDocks([dock], [width], Qt.Orientation.Horizontal)

    def wheel(delta, modifiers=Qt.KeyboardModifier.NoModifier):
        def run():
            point = view.visibleRegion().boundingRect().center()
            event = QWheelEvent(QPointF(point), QPointF(view.mapToGlobal(point)), QPoint(), QPoint(0, delta),
                                Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(view, event)
        return run

    scroll_area = None
    parent = view.parentWidget()
    while parent is not None and scroll_area is None:
        if hasattr(parent, "verticalScrollBar") and hasattr(parent, "horizontalScrollBar"):
            scroll_area = parent
        parent = parent.parentWidget()
    scroll_state = {"down": True}

    def scroll():
        if scroll_area is None:
            wheel(-120, Qt.KeyboardModifier.ControlModifier)()
            return
        bar = scroll_area.verticalScrollBar()
        if bar.maximum() <= 0:
            bar = scroll_area.horizontalScrollBar()
        step = max(10, bar.pageStep() // 6)
        if bar.value() + step > bar.maximum():
            scroll_state["down"] = False
        elif bar.value() - step < bar.minimum():
            scroll_state["down"] = True
        bar.setValue(bar.value() + (step if scroll_state["down"] else -step))

    paint_target = scroll_area or view
    return {
        "dock.resize": (resize_dock, dock),
        "canvas.zoom_in": (wheel(120), paint_target),
        "canvas.zoom_out": (wheel(-120), paint_target),
        "canvas.scroll": (scroll, paint_target),
    }, {"dock": dock.objectName() or type(dock.widget()).__name__, "dock_width": dock.width(),
        "scroll_area": type(scroll_area).__name__ if scroll_area is not None else None}


def mcp_ui_load(ex):
    from .project_performance import open_project_copy
    from .project_responsiveness import GuiSampler

    try:
        yield from open_project_copy(ex)
    except RuntimeError:
        report = getattr(ex.canvas.data_manager, "current_load_report", None)
        ex.final_evidence["load_report"] = json.loads(json.dumps(report, default=str))
        raise
    selector, canvas, scene = ex.selector, ex.canvas, ex.scene
    view = scene.view
    application = ex.context.application
    control = getattr(application, "agent_control", None)
    if control is None or control.closed.is_set():
        raise PrerequisiteUnavailable("Брокер MCP приложения недоступен")

    sampler = GuiSampler()
    ex.defer(sampler.close)
    recorder = Recorder(sampler, trace_widgets=bool(ex.parameters["trace_widgets"]))
    scope = ExitStack()
    ex.defer(scope.close)
    recorder.install(scope)
    facts = {"project": {"elements": len(canvas.elements_cache), "features": len(canvas.features_cache),
                         "timeline_frames": ex.final_evidence.get("timeline_frame_count")}}
    paint_profile = None
    if ex.parameters["profile_paint"]:
        # cProfile inside every Canvas element pass: what one pass does per frame.
        import cProfile
        from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView

        paint_profile = cProfile.Profile()
        traced = ElementRendererView.draw_elements
        arguments = facts.setdefault("draw_elements_arguments", [])

        def draw_elements(renderer, painter, elements_map, *args, **kwargs):
            if len(arguments) < 3:
                device = painter.device()
                arguments.append({
                    "elements": len(elements_map), "positional": len(args),
                    "keywords": {key: (len(value) if hasattr(value, "__len__") else
                                       type(value).__name__ if value is not None else None)
                                 for key, value in kwargs.items()},
                    "device": [device.width(), device.height(), device.devicePixelRatioF()],
                })
            paint_profile.enable()
            try:
                return traced(renderer, painter, elements_map, *args, **kwargs)
            finally:
                paint_profile.disable()

        scope.enter_context(patch.object(ElementRendererView, "draw_elements", draw_elements))

    def write_report():
        sampler.close()
        payload = {"facts": facts, **recorder.report(), "hotspots": sampler.report(top=45)}
        if paint_profile is not None:
            import io
            import pstats
            stream = io.StringIO()
            stats = pstats.Stats(paint_profile, stream=stream)
            stats.sort_stats("tottime").print_stats(30)
            stats.sort_stats("cumulative").print_stats(30)
            payload["paint_profile"] = stream.getvalue()
        path = ex.output / "mcp-ui-load.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        ex.final_evidence["mcp_ui_load_path"] = str(path)
        for phase, data in payload["phases"].items():
            if data["response_ms_all"]:
                ex.performance.observe("ui." + phase + ".response", data["response_ms_all"]["median"])

    ex.defer(write_report)

    selector.ensure_capture_ui(show=True)
    frame_manager = selector.screen_capture_widget.controller.model.frame_manager
    expected = ex.final_evidence.get("timeline_frame_count", 0)
    if expected:
        yield ex.wait(lambda: frame_manager.get_frame_count() == expected, "Capture timeline loaded", seconds=60)
    bridge = selector.capture_bridge
    element_ids = [item.strip() for item in str(ex.parameters["element_ids"]).split(",") if item.strip()]
    if element_ids:
        element_id = element_ids[0]
        if element_id not in canvas.elements_cache:
            raise PrerequisiteUnavailable("Нет рамки " + element_id)
        canvas.update_view_for_selection(element_id)
        yield ex.wait(lambda: element_id in canvas.visible_frame_maps().elements
                      and getattr(bridge, "_loading_frame", None) is None, "Frame is shown", seconds=90)
    selector.fit_zoom()
    yield ex.settle(3.0)

    actions, facts["user"] = _user_actions(selector, view)
    receiver = UserActions(recorder, actions)
    ex.defer(receiver.close)
    # Series, as a person does it: a separator drag, a few wheel steps, a scroll.
    order = (("dock.resize",) * 8 + ("canvas.zoom_in",) * 3 + ("canvas.scroll",) * 6
             + ("dock.resize",) * 8 + ("canvas.zoom_out",) * 3 + ("canvas.scroll",) * 6)
    chosen = {item.strip() for item in str(ex.parameters["actions"]).split(",") if item.strip()}
    if chosen:
        order = tuple(name for name in order if name in chosen) or order
    interval = (int(ex.parameters["user_interval_ms"]) * 0.5, int(ex.parameters["user_interval_ms"]) * 1.5)

    def user_phase(phase, seconds):
        recorder.start(phase)
        user = UserThread(receiver, order, interval, recorder)
        user.start()
        try:
            yield ex.settle(seconds)
        finally:
            user.stop.set()
        yield ex.wait(lambda: not user.is_alive(), "User input thread stopped", seconds=ACTION_TIMEOUT_S + 5)
        recorder.stop()

    yield from user_phase("idle", float(ex.parameters["idle_seconds"]))
    if int(ex.parameters["wheel_bursts"]):
        bursts = WheelBursts(view)
        bursts.install(scope)
        results = {}
        recorder.start("wheel")
        for _ in range(int(ex.parameters["wheel_bursts"])):
            for delta, label in ((120, "zoom_in"), (-120, "zoom_out")):
                yield from bursts.burst(ex, delta, 8, float(ex.parameters["wheel_gap_ms"]), label, results)
                yield ex.settle(0.4)
        recorder.stop()
        facts["wheel_bursts"] = _burst_summary(results)
    if not ex.parameters["with_agent"]:
        ex.screenshot("mcp-ui-load")
        return

    # The agent as a markup user has it: enabled, actions shown in the default mode.
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.action_display_mode", str(ex.parameters["action_display_mode"]))
    yield ex.settle(0.5)

    # Open the controlled external task from a worker, like the broker's HTTP thread.
    opened = {}

    def open_task():
        try:
            opened["result"] = control.call("screph_app_open_task", {
                "idempotency_key": "lab-mcp-ui-load-" + ex.output.name, "objective":
                "Inspect the markup of the shown frame and its CV workflow.",
                "execution": "external", "mode": str(ex.parameters["mode"]), "artifact_consent": False})
        except Exception as exc:
            opened["error"] = f"{type(exc).__name__}: {exc}"

    sampler.watch("task.open")
    Thread(target=open_task, name="lab-open-task", daemon=True).start()
    yield ex.wait(lambda: opened, "Controlled task opened", seconds=60)
    sampler.watch(None)
    result = opened.get("result")
    facts["open_task"] = result if isinstance(result, dict) else {"error": opened.get("error", repr(result))}
    if not isinstance(result, dict) or not result.get("control_task_id"):
        raise AssertionError("Controlled task did not open: " + json.dumps(facts["open_task"], default=str)[:600])
    task_id = result["control_task_id"]
    window = control._tasks[task_id].window
    session = window._chat_execution.external
    if session is None:
        raise AssertionError("Controlled task has no external session: " + json.dumps(facts["open_task"], default=str)[:600])
    yield ex.wait(lambda: session.bundle is not None and session.server is not None,
                  "Task connection ready", seconds=60)
    yield ex.settle(1.0)

    agent = AgentThread(control, task_id, int(ex.parameters["agent_pause_ms"]), recorder)
    recorder.phase = "agent.warmup"
    agent.start()
    yield ex.settle(float(ex.parameters["warmup_seconds"]))
    try:
        yield from user_phase("agent", float(ex.parameters["agent_seconds"]))
        # The agent alone: the GUI time it takes without user input.
        recorder.start("agent.only")
        yield ex.settle(10.0)
        recorder.stop()
    finally:
        agent.stop.set()
    yield ex.wait(lambda: not agent.is_alive(), "Agent calls stopped", seconds=60)
    facts["agent_window_visible"] = window.isVisible()
    canceller = {}
    Thread(target=lambda: canceller.update(result=control.call(
        "screph_app_cancel_task", {"task_id": task_id})), daemon=True).start()
    yield ex.wait(lambda: canceller, "Task cancelled", seconds=30)
    yield ex.settle(2.0)
    yield from user_phase("after", float(ex.parameters["idle_seconds"]))
    ex.screenshot("mcp-ui-load")


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=mcp_ui_load, parent=parent, prepare=False,
                                retain_project=True)
