"""Bounded, one-thread call aggregates for an explicitly requested experiment.

No Qt hooks, production wrappers, per-call trace or background sampler.
"""
from __future__ import annotations

from dataclasses import dataclass
import sys
from threading import get_ident
from time import perf_counter_ns, thread_time_ns


@dataclass
class _Call:
    token: tuple
    key: object
    wall: int
    cpu: int
    child_wall: int = 0
    child_cpu: int = 0


class NavigationProfile:
    MAX_EVENTS = 2_000_000
    MAX_FUNCTIONS = 4096
    MAX_DEPTH = 256

    def __init__(self, *, mouse_press, mouse_release, gesture_code):
        self._mouse_press, self._mouse_release = mouse_press, mouse_release
        self._gesture_code = gesture_code
        self._hook = self._observe
        self._previous = None
        self._thread = None
        self.active = self.started = False
        self.reason = "not_started"
        self.error = ""
        self.events = self.unmatched_returns = 0
        self.discarded_open_calls = 0
        self.hook_wall = self.hook_cpu = 0
        self.start_wall = self.end_wall = self.start_cpu = self.end_cpu = 0
        self.functions = {}
        self.stack = []
        self.boundaries = []

    def start(self):
        if self.started:
            raise RuntimeError("Logging navigation profile is single-use")
        self._previous = sys.getprofile()
        # An occupied slot is never suspended, chained, or replaced. cProfile
        # on Python 3.12 uses sys.monitoring independently of this slot.
        if self._previous is not None:
            self.reason = "profile_slot_occupied"
            raise RuntimeError("Logging navigation profile: sys.setprofile slot is occupied")
        self._thread = get_ident()
        self.start_wall, self.start_cpu = perf_counter_ns(), thread_time_ns()
        self.started = self.active = True
        self.reason = "running"
        sys.setprofile(self._hook)

    def stop(self, reason, *, wall=None, cpu=None):
        if not self.active:
            return
        if get_ident() != self._thread:
            raise RuntimeError("Navigation profile must stop on its owning GUI thread")
        self.active = False
        # Restore before aggregation, serialization, or other cleanup. If some
        # other tool took ownership meanwhile, never erase its replacement.
        if sys.getprofile() is self._hook:
            sys.setprofile(self._previous)
        else:
            self.error = "Profile hook replaced externally; replacement left intact"
        self.reason = reason
        self.end_wall = perf_counter_ns() if wall is None else wall
        self.end_cpu = thread_time_ns() if cpu is None else cpu
        try:
            while self.stack:
                self._pop(self.end_wall, self.end_cpu, complete=False)
        except BaseException as exc:
            self.error += ("; " if self.error else "") + "Cutoff aggregation failed: " + type(exc).__name__
            self.discarded_open_calls += len(self.stack)
            self.stack.clear()

    def _function(self, frame, event, arg):
        if event == "call":
            code = frame.f_code
            key = code
            metadata = {"kind": "python", "module": str(frame.f_globals.get("__name__", ""))[:200],
                        "file": code.co_filename[-500:], "line": code.co_firstlineno,
                        "name": code.co_qualname[:300]}
            token = ("python", id(frame))
        else:
            name = getattr(arg, "__qualname__", getattr(arg, "__name__", "<native>"))
            module = getattr(arg, "__module__", None) or ""
            owner = getattr(arg, "__self__", None)
            owner_type = owner if isinstance(owner, type) else type(owner)
            owner_name = owner_type.__module__ + "." + owner_type.__qualname__
            key = ("native", module, owner_name, name)
            metadata = {"kind": "native", "module": str(module)[:200],
                        "owner": owner_name[:300], "name": str(name)[:300]}
            token = ("native", id(frame), key)
        return key, token, metadata

    def _pop(self, wall, cpu, *, complete):
        call = self.stack.pop()
        elapsed_wall, elapsed_cpu = wall-call.wall, cpu-call.cpu
        item = self.functions[call.key]
        suffix = "" if complete else "partial_"
        item["completed" if complete else "incomplete"] += 1
        for name, value in (("cumulative_wall_ns", elapsed_wall), ("cumulative_cpu_ns", elapsed_cpu),
                            ("own_wall_ns", max(0, elapsed_wall-call.child_wall)),
                            ("own_cpu_ns", max(0, elapsed_cpu-call.child_cpu))):
            item[suffix+name] += value
        if self.stack:
            self.stack[-1].child_wall += elapsed_wall
            self.stack[-1].child_cpu += elapsed_cpu

    def _event(self, frame, event, arg, wall, cpu):
        self.events += 1
        if self.events > self.MAX_EVENTS:
            self.stop("event_limit", wall=wall, cpu=cpu)
            return
        boundary = None
        if event.startswith("c_") and frame.f_code is self._gesture_code:
            if arg is self._mouse_press:
                boundary = "mousePress"
            elif arg is self._mouse_release:
                boundary = "mouseRelease"
        if boundary and len(self.boundaries) < 4:
            self.boundaries.append({"name": boundary, "event": event,
                                    "wall_ns": wall-self.start_wall,
                                    "gui_cpu_ns": cpu-self.start_cpu})

        if event in {"call", "c_call"}:
            key, token, metadata = self._function(frame, event, arg)
            if key not in self.functions:
                if len(self.functions) >= self.MAX_FUNCTIONS:
                    self.stop("function_limit", wall=wall, cpu=cpu)
                    return
                self.functions[key] = {**metadata, "calls": 0, "completed": 0, "incomplete": 0,
                    **{prefix+name: 0 for prefix in ("", "partial_") for name in (
                        "cumulative_wall_ns", "own_wall_ns", "cumulative_cpu_ns", "own_cpu_ns")}}
            if len(self.stack) >= self.MAX_DEPTH:
                self.stop("depth_limit", wall=wall, cpu=cpu)
                return
            self.functions[key]["calls"] += 1
            self.stack.append(_Call(token, key, wall, cpu))
        elif event in {"return", "c_return", "c_exception"}:
            token = (("python", id(frame)) if event == "return"
                     else self._function(frame, "c_call", arg)[1])
            index = next((i for i in range(len(self.stack)-1, -1, -1)
                          if self.stack[i].token == token), None)
            if index is None:
                self.unmatched_returns += 1
            else:
                while len(self.stack)-1 > index:
                    self._pop(wall, cpu, complete=False)
                self._pop(wall, cpu, complete=True)
        if boundary == "mouseRelease" and event in {"c_return", "c_exception"}:
            self.stop("release_return" if event == "c_return" else "release_exception", wall=wall, cpu=cpu)
        elif boundary == "mousePress" and event == "c_exception":
            self.stop("press_exception", wall=wall, cpu=cpu)

    def _observe(self, frame, event, arg):
        if not self.active:
            return
        wall, cpu = perf_counter_ns(), thread_time_ns()
        try:
            self._event(frame, event, arg, wall, cpu)
        except BaseException as exc:
            # Observer failures must never propagate through Qt input/paint.
            self.error = type(exc).__name__ + ": " + str(exc)[:500]
            self.stop("observer_error", wall=wall, cpu=cpu)
        finally:
            self.hook_wall += perf_counter_ns()-wall
            self.hook_cpu += thread_time_ns()-cpu

    def report(self):
        if self.active:
            raise RuntimeError("Disable navigation profiler before reporting")
        return {"format": "screph.robot-navigation-profile.v1", "reason": self.reason,
                "error": self.error, "started": self.started, "events": self.events,
                "complete_interval": self.reason == "release_return" and not self.error,
                "previous_profiler_policy": "reject_occupied_slot_without_modification",
                "discarded_open_calls": self.discarded_open_calls,
                "limits": {"events": self.MAX_EVENTS, "functions": self.MAX_FUNCTIONS, "depth": self.MAX_DEPTH},
                "unmatched_returns": self.unmatched_returns,
                "wall_ns": self.end_wall-self.start_wall if self.started else 0,
                "gui_cpu_ns": self.end_cpu-self.start_cpu if self.started else 0,
                "observer_wall_ns": self.hook_wall, "observer_gui_cpu_ns": self.hook_cpu,
                "mouse_calls": list(self.boundaries),
                "functions": sorted(self.functions.values(), key=lambda row: row["cumulative_wall_ns"], reverse=True),
                "interpretation": [
                    "Diagnostic run only; its FPS is not a baseline or a corrected baseline.",
                    "Wall includes waits, profiler overhead and calls on this thread only.",
                    "CPU is GUI-thread CPU; recorder phase CPU is whole-process CPU.",
                    "Cumulative timings overlap: do not sum them as elapsed time.",
                    "Own timings exclude traced children; untraced native work remains in its C caller.",
                    "Observer counters measure hook body, not full profiler dispatch overhead; do not subtract to infer baseline.",
                    "Calls count entry/resume segments; generator yield/return ends a segment.",
                    "Incomplete segments have separate partial timings, not completed-call timings."]}
