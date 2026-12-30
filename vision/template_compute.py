"""Template response maps on the processor and qualified OpenCL devices.

An unconfigured process uses cv2.matchTemplate. In auto mode the server
opens verified GPUs from this machine's calibration. Each map goes to the
fastest eligible executor with a meaningful predicted gain over the CPU.
Failed devices leave the pool until restart. A named device is strict on
failure and takes every supported map unless calibrated. CPU is explicit.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from statistics import median
import threading

import numpy as np

from vision import opencl_runtime

PROFILE_SCHEMA = 1
POLICY_CPU, POLICY_AUTO = "cpu", "auto"
PROCESSOR = "cpu"
# A device takes a request only for a predicted gain worth the hand-over.
MIN_GAIN_MS = 1.0
MIN_GAIN_SHARE = 0.15
PROBE_TOLERANCE = 0.005


class TemplateComputeError(RuntimeError):
    """The selected template device or the compute profile cannot be used as stored."""


def policy_name(value) -> str:
    """A valid policy or :class:`TemplateComputeError`."""
    if value in (POLICY_CPU, POLICY_AUTO):
        return value
    if (isinstance(value, str) and value.startswith(opencl_runtime.DEVICE_PREFIX)
            and 0 < len(value) - len(opencl_runtime.DEVICE_PREFIX) <= 200 and value.isprintable()):
        return value
    raise TemplateComputeError("Template device must be cpu, auto or opencl:<device name>")


@dataclass(frozen=True)
class CostModel:
    """Predicted milliseconds of one response map on one executor.

    ``megapixel_ms`` scales with the search area (transfer, transforms),
    ``gigawork_ms`` with positions x template pixels (direct correlation).
    """
    base_ms: float
    megapixel_ms: float
    gigawork_ms: float

    def predict(self, search_pixels: int, positions: int, template_pixels: int) -> float:
        return (self.base_ms + self.megapixel_ms * search_pixels / 1e6
                + self.gigawork_ms * positions * template_pixels / 1e9)

    def to_dict(self) -> dict:
        return {"base_ms": self.base_ms, "megapixel_ms": self.megapixel_ms, "gigawork_ms": self.gigawork_ms}

    @classmethod
    def from_dict(cls, value) -> "CostModel":
        try:
            numbers = [float(value[name]) for name in ("base_ms", "megapixel_ms", "gigawork_ms")]
        except (KeyError, TypeError, ValueError):
            raise TemplateComputeError("A cost model needs base_ms, megapixel_ms and gigawork_ms") from None
        if any(not np.isfinite(number) or number < 0 for number in numbers):
            raise TemplateComputeError("Cost model terms must be finite and not negative")
        return cls(*numbers)


def device_is_worth(processor_ms: float, device_ms: float) -> bool:
    """The hand-over rule shared by the runtime and the benchmark report."""
    return processor_ms - device_ms >= max(MIN_GAIN_MS, MIN_GAIN_SHARE * processor_ms)


def default_profile() -> dict:
    return {"schema": PROFILE_SCHEMA, "policy": POLICY_AUTO, "benchmark": None}


def read_profile(path) -> dict:
    """The stored profile, or the default one when the file does not exist yet."""
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default_profile()
    except OSError as error:
        raise TemplateComputeError(f"Compute profile cannot be read: {error}") from None
    try:
        profile = json.loads(raw)
        if type(profile) is not dict or profile.get("schema") != PROFILE_SCHEMA:
            raise ValueError("unknown schema")
        benchmark = profile.get("benchmark")
        if benchmark is not None and type(benchmark) is not dict:
            raise ValueError("benchmark must be an object")
        return {"schema": PROFILE_SCHEMA, "policy": policy_name(profile.get("policy")), "benchmark": benchmark}
    except (ValueError, TemplateComputeError) as error:
        raise TemplateComputeError(f"Compute profile {path.name} is not valid: {error}") from None


def write_profile(path, profile: dict) -> None:
    path = Path(path)
    document = {"schema": PROFILE_SCHEMA, "policy": policy_name(profile.get("policy")),
                "benchmark": profile.get("benchmark")}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def open_correlator(device: opencl_runtime.OpenCLDevice):
    """A started correlator that reproduced the processor result on a small known image."""
    import cv2
    from vision.cv_algorithms.template_opencl import OpenCLTemplateCorrelator

    correlator = OpenCLTemplateCorrelator(device)
    try:
        pixels = np.random.default_rng(20261217).integers(0, 256, (72, 120, 3), dtype=np.uint8)
        template = pixels[20:33, 40:61].copy()
        expected = cv2.matchTemplate(pixels, template, cv2.TM_CCOEFF_NORMED)
        actual = correlator.correlate(pixels, template)
        if (actual.shape != expected.shape or not np.isfinite(actual).all()
                or int(np.argmax(actual)) != int(np.argmax(expected))
                or float(np.max(np.abs(actual - expected))) > PROBE_TOLERANCE):
            raise TemplateComputeError(f"{device.key} did not reproduce the processor result on the probe image")
    except Exception:
        correlator.close()
        raise
    return correlator


class _DeviceLanes:
    """Independent command queues and scratch buffers on the same selected device.

    Use the original session first. Never allocate a second session until a map is
    already in flight. If a probe for extra capacity fails, keep the proven sessions.
    """

    def __init__(self, first, limit):
        self.device = first.device
        self.accepts = first.accepts
        self._guard = threading.Condition()
        self._idle = [first]
        self._limit = limit
        self._sessions = 1
        self._closed = False

    def _borrow(self):
        with self._guard:
            while not self._closed:
                if self._idle:
                    return self._idle.pop()
                if self._sessions < self._limit:
                    self._sessions += 1
                    break
                self._guard.wait()
            else:
                raise RuntimeError("The template device is closed")
        try:
            return open_correlator(self.device)
        except Exception as error:
            # Release the pending allocation even for an unexpected driver failure.
            # Otherwise close() would wait for a queue which never opened.
            with self._guard:
                self._sessions -= 1
                self._limit = self._sessions
                self._guard.notify_all()
            if not isinstance(error, (opencl_runtime.OpenCLError, OSError, RuntimeError, TemplateComputeError)):
                raise
            return self._borrow()

    def correlate(self, search, template):
        channel = self._borrow()
        try:
            return channel.correlate(search, template)
        finally:
            with self._guard:
                self._idle.append(channel)
                self._guard.notify_all()

    def close(self):
        with self._guard:
            if self._closed:
                return
            self._closed = True
            self._guard.notify_all()
            self._guard.wait_for(lambda: len(self._idle) == self._sessions)
            idle, self._idle = self._idle, []
        for channel in idle:
            channel.close()


def measured_times(cells):
    """Keep actual medians for identical geometry, including repeats across a project set."""
    samples = {}
    for cell in cells:
        shape = (*cell["area"], *cell["template"])
        times = samples.setdefault(shape, {})
        for key, ms in cell["ms"].items():
            if not np.isfinite(ms) or ms < 0:
                raise TemplateComputeError("Invalid benchmark time")
            times.setdefault(key, []).append(ms)
    return {shape: {key: median(series) for key, series in times.items()} for shape, times in samples.items()}


def ranked_devices(processor_ms, predictions, measured=None):
    """Fastest first, preserving the benchmark's preferred device on ties."""
    if measured:
        processor_ms = measured[PROCESSOR]
        predictions = [(key, measured[key]) for key, _ in predictions if key in measured]
    return [key for key, ms in sorted(predictions, key=lambda item: item[1])
            if device_is_worth(processor_ms, ms)]


@dataclass(frozen=True)
class _Route:
    correlator: object
    model: CostModel | None


class TemplateCompute:
    """Process-wide selection with independent buffers and counters per device."""

    def __init__(self, policy: str, *, correlator=None, processor_model: CostModel | None = None,
                 device_model: CostModel | None = None, measurements=None, note: str = ""):
        self.policy = policy_name(policy)
        self._processor = processor_model
        self._measurements = measurements or {}
        self._routes = {}
        self._maps = {}
        if correlator is not None:
            self._add(correlator, device_model)
        self.note = note
        self.count_maps = True
        self.device_maps = 0
        self.processor_maps = 0
        self._switch = threading.Lock()

    def _add(self, correlator, model):
        key = correlator.device.key
        self._routes[key] = _Route(correlator, model)
        self._maps[key] = 0

    @property
    def device_key(self) -> str:
        """Preferred active device. Individual requests may use any measured route."""
        return next(iter(self._routes), PROCESSOR)

    def share_device(self, lanes: int) -> None:
        """Before serving, allow up to one independent OpenCL queue per active CV worker."""
        if lanes > 1:
            with self._switch:
                for key, route in self._routes.items():
                    if not isinstance(route.correlator, _DeviceLanes):
                        self._routes[key] = _Route(_DeviceLanes(route.correlator, lanes), route.model)

    def _choices(self, routes, search, template):
        if search.dtype != np.uint8 or template.dtype != np.uint8:
            return ()
        eligible = [(key, route.model) for key, route in routes.items()
                    if route.correlator.accepts(search.shape, template.shape)]
        if not eligible or self._processor is None:
            return [key for key, _ in eligible]
        height, width = search.shape[:2]
        th, tw = template.shape[:2]
        sizes = (height * width, (height - th + 1) * (width - tw + 1), th * tw)
        return ranked_devices(self._processor.predict(*sizes),
                              ((key, model.predict(*sizes)) for key, model in eligible),
                              self._measurements.get((width, height, tw, th)))

    def scores(self, search: np.ndarray, template: np.ndarray):
        """Return a device map or None for the caller's processor implementation."""
        routes = self._routes
        if routes:
            for key in self._choices(routes, search, template):
                correlator = routes[key].correlator
                try:
                    result = correlator.correlate(search, template)
                except (OSError, RuntimeError) as error:
                    reason = f"{key} failed: {type(error).__name__}: {error}"[:300]
                    if self.policy != POLICY_AUTO:
                        raise TemplateComputeError(reason) from error
                    self._switch_off(key, reason)
                    continue
                if self.count_maps:
                    with self._switch:
                        self.device_maps += 1
                        self._maps[key] += 1
                watched = getattr(_watch, "devices", None)
                if watched is not None:
                    watched.add(key)
                return result
        if self.count_maps:
            with self._switch:
                self.processor_maps += 1
        return None

    def _switch_off(self, key, reason: str) -> None:
        with self._switch:
            routes = self._routes.copy()
            route = routes.pop(key, None)
            if route is None:
                return
            self._routes = routes
            self.note = reason + " (disabled until the process restarts)"
        try:
            route.correlator.close()
        except (OSError, RuntimeError):
            pass

    def status(self) -> dict:
        with self._switch:
            return {"policy": self.policy, "device": self.device_key, "note": self.note,
                    "devices": list(self._routes), "maps_by_device": self._maps.copy(),
                    "device_maps": self.device_maps, "processor_maps": self.processor_maps}

    def close(self) -> None:
        with self._switch:
            routes, self._routes = self._routes, {}
        for route in routes.values():
            route.correlator.close()


def resolve(profile: dict, *, facts: dict | None = None) -> TemplateCompute:
    """Start what the profile selects on this computer; see the module text for each policy."""
    policy = policy_name(profile.get("policy"))
    if policy == POLICY_CPU:
        return TemplateCompute(policy, note="the processor is selected")
    benchmark = profile.get("benchmark") or {}
    if facts is None:
        from vision import compute_inventory
        facts = compute_inventory.inventory()
    current = bool(benchmark) and benchmark.get("fingerprint") == facts["fingerprint"]
    measurements = measured_times(benchmark.get("cells", ())) if current else {}

    def models(key):
        try:
            executors = benchmark["executors"]
            return CostModel.from_dict(executors[PROCESSOR]["model"]), CostModel.from_dict(executors[key]["model"])
        except (KeyError, TypeError, TemplateComputeError):
            return None

    if policy != POLICY_AUTO:
        try:
            correlator = open_correlator(opencl_runtime.device(policy))
        except (opencl_runtime.OpenCLUnavailable, opencl_runtime.OpenCLError, OSError) as error:
            raise TemplateComputeError(f"Selected template device did not start: {error}") from None
        pair = models(policy) if current else None
        if pair is None:
            return TemplateCompute(policy, correlator=correlator, note="selected by name; no current benchmark "
                                   "of this device, so it takes every map its kernel holds")
        return TemplateCompute(policy, correlator=correlator, processor_model=pair[0], device_model=pair[1],
                               measurements=measurements,
                               note="selected by name; requests are chosen by the benchmark's cost models")
    if not benchmark:
        return TemplateCompute(policy, note="no hardware benchmark on this computer yet")
    if not current:
        return TemplateCompute(policy, note="the hardware benchmark belongs to another setup "
                                            "(processor, driver or OpenCV changed): run it again")
    selected = benchmark.get("selected")
    if not selected:
        return TemplateCompute(policy, note="the hardware benchmark found no device faster than the processor")
    compute = TemplateCompute(policy, measurements=measurements)
    failures = []
    executors = benchmark.get("executors", {})
    present = {row["key"] for row in facts["opencl_devices"] if row["kind"] == "gpu"}
    for key in dict.fromkeys((selected, *executors)):
        entry = executors.get(key, {})
        if key not in present or entry.get("verified") is not True or not entry.get("faster_cells"):
            continue
        pair = models(key)
        if pair is None:
            continue
        try:
            correlator = open_correlator(opencl_runtime.device(key))
        except (RuntimeError, OSError) as error:
            failures.append(f"{key} did not start: {error}"[:300])
            continue
        compute._processor = pair[0]
        compute._add(correlator, pair[1])
    compute.note = (" | ".join(failures) or ("selected by the hardware benchmark" if compute._routes
                                            else "no verified GPU with current cost models"))
    return compute


_active: TemplateCompute | None = None
_watch = threading.local()


def watch_devices() -> set:
    """A fresh set that receives the key of every device computing this thread's next response maps.

    A method calls it before its maps to name the device in its own report.
    """
    _watch.devices = devices = set()
    return devices


def configure(compute: TemplateCompute | None) -> TemplateCompute | None:
    """Make ``compute`` the selection of this process (None returns to the processor); the previous one is closed."""
    global _active
    previous, _active = _active, compute
    if previous is not None and previous is not compute:
        previous.close()
    return compute


def active() -> TemplateCompute | None:
    return _active
