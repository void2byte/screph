"""Where template response maps are computed in this process.

Without a selection every map is computed by ``cv2.matchTemplate`` on the
processor. A composition root (the recognition server) may select one OpenCL
device from the computer's compute profile: a small document with the
operator's ``policy`` and the last hardware benchmark.

Policy:

* ``cpu`` - the processor only;
* ``auto`` - the device the benchmark verified and selected; the processor
  when there is no current benchmark or the device does not start. A device
  that fails later is switched off for the process;
* ``opencl:<device name>`` - exactly that device; a device that cannot start
  or fails is an error, never a silent processor run.

A selected device takes the requests the benchmark's cost models predict to be
faster there and leaves the rest (small areas, large templates) to the
processor. A device selected by name that the current benchmark did not
measure takes every map its kernel can hold.

:meth:`TemplateCompute.status` always names the device in use and why.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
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
        if (actual.shape != expected.shape or int(np.argmax(actual)) != int(np.argmax(expected))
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


class TemplateCompute:
    """The resolved selection of one process: at most one device and, under ``auto``, its cost models."""

    def __init__(self, policy: str, *, correlator=None, processor_model: CostModel | None = None,
                 device_model: CostModel | None = None, note: str = ""):
        self.policy = policy_name(policy)
        self._correlator = correlator
        self._models = (processor_model, device_model) if processor_model and device_model else None
        self.note = note
        self.device_maps = 0
        self.processor_maps = 0
        self._switch = threading.Lock()

    @property
    def device_key(self) -> str:
        correlator = self._correlator
        return PROCESSOR if correlator is None else correlator.device.key

    def share_device(self, lanes: int) -> None:
        """Before serving, allow up to one independent OpenCL queue per active CV worker."""
        with self._switch:
            if lanes > 1 and self._correlator is not None and not isinstance(self._correlator, _DeviceLanes):
                self._correlator = _DeviceLanes(self._correlator, lanes)

    def scores(self, search: np.ndarray, template: np.ndarray):
        """The device's response map, or None when the processor computes this request."""
        correlator = self._correlator
        if correlator is None:
            with self._switch:
                self.processor_maps += 1
            return None
        if (search.dtype != np.uint8 or template.dtype != np.uint8
                or not correlator.accepts(search.shape, template.shape)):
            with self._switch:
                self.processor_maps += 1
            return None
        if self._models is not None:
            height, width = search.shape[:2]
            th, tw = template.shape[:2]
            sizes = (height * width, (height - th + 1) * (width - tw + 1), th * tw)
            if not device_is_worth(self._models[0].predict(*sizes), self._models[1].predict(*sizes)):
                with self._switch:
                    self.processor_maps += 1
                return None
        try:
            result = correlator.correlate(search, template)
        except (opencl_runtime.OpenCLError, OSError, RuntimeError) as error:
            reason = f"{correlator.device.key} failed: {type(error).__name__}: {error}"[:300]
            if self.policy != POLICY_AUTO:
                raise TemplateComputeError(reason) from error
            self._switch_off(correlator, reason)
            with self._switch:
                self.processor_maps += 1
            return None
        with self._switch:
            self.device_maps += 1
        watched = getattr(_watch, "devices", None)
        if watched is not None:
            watched.add(correlator.device.key)
        return result

    def _switch_off(self, correlator, reason: str) -> None:
        with self._switch:
            if self._correlator is correlator:
                self._correlator = None
                self.note = reason + "; the processor computes until the process restarts"
        try:
            correlator.close()
        except Exception:
            pass

    def status(self) -> dict:
        return {"policy": self.policy, "device": self.device_key, "note": self.note,
                "device_maps": self.device_maps, "processor_maps": self.processor_maps}

    def close(self) -> None:
        with self._switch:
            correlator, self._correlator = self._correlator, None
        if correlator is not None:
            correlator.close()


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
                               note="selected by name; requests are chosen by the benchmark's cost models")
    if not benchmark:
        return TemplateCompute(policy, note="no hardware benchmark on this computer yet")
    if not current:
        return TemplateCompute(policy, note="the hardware benchmark belongs to another setup "
                                            "(processor, driver or OpenCV changed): run it again")
    selected = benchmark.get("selected")
    if not selected:
        return TemplateCompute(policy, note="the hardware benchmark found no device faster than the processor")
    pair = models(selected)
    if pair is None:
        return TemplateCompute(policy, note="the hardware benchmark holds no cost models: run it again")
    try:
        correlator = open_correlator(opencl_runtime.device(selected))
    except (opencl_runtime.OpenCLUnavailable, opencl_runtime.OpenCLError, TemplateComputeError, OSError) as error:
        return TemplateCompute(policy, note=f"{selected} did not start: {error}"[:300])
    return TemplateCompute(policy, correlator=correlator, processor_model=pair[0], device_model=pair[1],
                           note="selected by the hardware benchmark")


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
