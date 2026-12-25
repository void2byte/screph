"""Bounded two-phase OCR orchestration over two existing engine ports."""

from collections import deque
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from hashlib import sha256
import math
import re
from threading import Condition
from time import monotonic
from types import MappingProxyType
from unicodedata import normalize

import numpy as np


class OCRMode(str, Enum):
    FAST_ONLY = "fast_only"
    VERIFIED = "verified"
    SPECULATIVE = "speculative"


class OCRReadStatus(str, Enum):
    TEXT = "text"
    EMPTY = "empty"
    FAILED = "failed"


class OCRState(str, Enum):
    PENDING = "pending"
    PRELIMINARY = "preliminary"
    FAST_ONLY = "fast_only"
    AGREEMENT = "agreement"
    NO_TEXT = "no_text"
    MISMATCH = "mismatch"
    FAST_FAILED = "fast_failed"
    VERIFICATION_FAILED = "verification_failed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"


_ACTIVE = (OCRState.PENDING, OCRState.PRELIMINARY)
_MAX_SAMPLES = 64_000_000


def _label(value):
    if type(value) is not str or not 0 < len(value) <= 256 or value != value.strip():
        raise ValueError("OCR identity requires a nonempty exact string")


def _duration(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 300:
        raise ValueError("OCR time budget must be finite and within 0–300 seconds")
    return float(value)


def _freeze(value):
    # Copy bounded JSON-like data, including nested native OCR records.
    budget = 1_000_000

    def visit(item, depth):
        nonlocal budget
        budget -= 16
        if depth > 12 or budget < 0:
            raise ValueError("OCR metadata exceeds its size or depth limit")
        if item is None or type(item) in (bool, int):
            if type(item) is int and item.bit_length() > 128:
                raise ValueError("OCR metadata integer exceeds its size limit")
            return item
        if type(item) is float and math.isfinite(item):
            return item
        if type(item) is str:
            budget -= len(item)
            if budget >= 0:
                return item
            raise ValueError("OCR metadata exceeds its size limit")
        if isinstance(item, Mapping):
            if not all(type(key) is str for key in item):
                raise ValueError("OCR metadata keys must be strings")
            return MappingProxyType({visit(key, depth + 1): visit(child, depth + 1)
                                     for key, child in item.items()})
        if isinstance(item, (list, tuple)):
            return tuple(visit(child, depth + 1) for child in item)
        raise ValueError("OCR metadata must contain finite JSON-like values")

    if not isinstance(value, Mapping):
        raise ValueError("OCR metadata must be a mapping")
    return visit(value, 0)


def _literal(text):
    return normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


@dataclass(frozen=True)
class OCRSource:
    source_id: str
    revision: int
    sequence: int
    frame_sha256: str
    width: int
    height: int

    def __post_init__(self):
        _label(self.source_id)
        if any(type(value) is not int or value < 0 for value in (self.revision, self.sequence)):
            raise ValueError("OCR source revision and sequence must be nonnegative integers")
        if type(self.frame_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.frame_sha256):
            raise ValueError("OCR source requires an exact SHA-256 pixel digest")
        if any(type(value) is not int or not 0 < value <= _MAX_SAMPLES for value in (self.width, self.height)):
            raise ValueError("Invalid OCR source dimensions")


@dataclass(frozen=True)
class OCRRecipe:
    name: str
    version: str
    timeout_s: float
    parameters: Mapping = field(default_factory=dict)

    def __post_init__(self):
        _label(self.name)
        _label(self.version)
        if _duration(self.timeout_s) == 0:
            raise ValueError("OCR recipe deadline must be positive")
        object.__setattr__(self, "parameters", _freeze(self.parameters))


@dataclass(frozen=True)
class OCRProfile:
    version: str
    mode: OCRMode
    fast: OCRRecipe
    accurate: OCRRecipe | None = None

    def __post_init__(self):
        _label(self.version)
        if not isinstance(self.mode, OCRMode) or not isinstance(self.fast, OCRRecipe):
            raise ValueError("OCR profile requires an explicit mode and fast recipe")
        if self.mode is OCRMode.FAST_ONLY:
            if self.accurate is not None:
                raise ValueError("Fast-only OCR cannot select an accurate recipe")
        elif not isinstance(self.accurate, OCRRecipe):
            raise ValueError("Two-phase OCR requires an explicit accurate reader recipe")


@dataclass(frozen=True)
class OCRReading:
    status: OCRReadStatus
    text: str = ""
    provenance: Mapping = field(default_factory=dict)
    payload: Mapping = field(default_factory=dict)
    error: str | None = None

    def __post_init__(self):
        if not isinstance(self.status, OCRReadStatus) or type(self.text) is not str or len(self.text) > 64_000:
            raise ValueError("OCR reader must return an explicit status and bounded literal text")
        if self.status is OCRReadStatus.TEXT:
            if not _literal(self.text) or self.error is not None:
                raise ValueError("A successful OCR reading needs complete literal text")
        elif self.status is OCRReadStatus.EMPTY:
            if self.text or self.error is not None:
                raise ValueError("An empty OCR reading cannot carry text or an error")
        elif self.text or type(self.error) is not str or not self.error.strip() or len(self.error) > 1000:
            raise ValueError("A failed OCR reading requires an explicit error")
        if self.status is not OCRReadStatus.FAILED and not self.provenance:
            raise ValueError("A successful OCR reading requires backend provenance")
        object.__setattr__(self, "provenance", _freeze(self.provenance))
        object.__setattr__(self, "payload", _freeze(self.payload))


@dataclass(frozen=True)
class OCRBinding:
    request_id: int
    channel: str
    source: OCRSource
    roi: tuple[int, int, int, int]
    crop_sha256: str
    profile: OCRProfile


@dataclass(frozen=True)
class OCRSnapshot:
    binding: OCRBinding
    state: OCRState
    fast: OCRReading | None = None
    accurate: OCRReading | None = None

    @property
    def terminal(self):
        return self.state not in _ACTIVE


def _final_state(fast, accurate):
    if fast.status is OCRReadStatus.FAILED:
        return OCRState.FAST_FAILED
    if accurate.status is OCRReadStatus.FAILED:
        return OCRState.VERIFICATION_FAILED
    if fast.status is accurate.status is OCRReadStatus.EMPTY:
        return OCRState.NO_TEXT
    if fast.status is not accurate.status or _literal(fast.text) != _literal(accurate.text):
        return OCRState.MISMATCH
    return OCRState.AGREEMENT


class OCRHandle:
    """One exact source request. Its terminal snapshot cannot be replaced."""

    def __init__(self, owner, binding, started):
        self._owner = owner
        self.binding = binding
        self._started = started
        self._snapshot = OCRSnapshot(binding, OCRState.PENDING)
        self._readings = {}
        self._remaining = 1 if binding.profile.mode is OCRMode.FAST_ONLY else 2
        self._events = deque()
        self._delivering = False
        self._sink_errors = []

    def snapshot(self):
        with self._owner._condition:
            return self._snapshot

    def wait_preliminary(self, timeout=0):
        """Wait only for fast output in modes that expose it."""
        if self.binding.profile.mode is OCRMode.VERIFIED:
            raise ValueError("Verified mode exposes only terminal OCR evidence")
        return self._wait(lambda snapshot: snapshot.fast is not None or snapshot.terminal, timeout)

    def wait_final(self, timeout=0):
        return self._wait(lambda snapshot: snapshot.terminal, timeout)

    def _wait(self, predicate, timeout):
        with self._owner._condition:
            if not self._owner._condition.wait_for(lambda: predicate(self._snapshot), _duration(timeout)):
                return None
            return self._snapshot

    def is_current(self):
        with self._owner._condition:
            return (not self._owner._closed
                    and self._owner._latest.get(self.binding.channel) is self
                    and self._snapshot.state is not OCRState.CANCELLED)

    def cancel(self):
        return self._owner._cancel(self)

    @property
    def sink_errors(self):
        with self._owner._condition:
            return tuple(self._sink_errors)


class TwoPhaseOCR:
    """Run two explicit reader ports without owning their native engine lifecycles."""

    def __init__(self, fast_reader, accurate_reader=None, *, max_in_flight=4, max_channels=16, event_sink=None):
        if not callable(fast_reader) or accurate_reader is not None and not callable(accurate_reader):
            raise TypeError("OCR readers must be callable ports")
        if event_sink is not None and not callable(event_sink):
            raise TypeError("OCR event sink must be callable")
        for limit in (max_in_flight, max_channels):
            if type(limit) is not int or not 1 <= limit <= 64:
                raise ValueError("OCR capacity limits must be between 1 and 64")
        self._fast = fast_reader
        self._accurate = accurate_reader
        self._limit = max_in_flight
        self._channel_limit = max_channels
        self._sink = event_sink
        self._condition = Condition()
        self._fast_lane = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-fast")
        self._accurate_lane = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-accurate")
        self._event_lane = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-events")
                            if event_sink is not None else None)
        self._latest = {}
        self._draining = set()
        self._closed = False
        self._next_id = 0

    def submit(self, frame, *, source, roi, profile, channel="default"):
        """Bind verified pixels and start both configured readers before returning."""
        _label(channel)
        if not isinstance(source, OCRSource) or not isinstance(profile, OCRProfile):
            raise TypeError("OCR source and profile must be explicit immutable descriptors")
        if profile.accurate is not None and self._accurate is None:
            raise ValueError("OCR profile requires an available accurate reader port")
        crop, roi, digest = self._bind_pixels(frame, source, roi)
        with self._condition:
            if self._closed:
                raise RuntimeError("Two-phase OCR is closed")
            previous = self._latest.get(channel)
            if previous is None and len(self._latest) >= self._channel_limit:
                raise RuntimeError("Two-phase OCR channel capacity is exhausted")
            if previous is not None:
                prior = previous.binding
                if (source.revision, source.sequence) < (prior.source.revision, prior.source.sequence):
                    raise ValueError("OCR source precedes the current channel revision or sequence")
                if (source.revision, source.sequence) == (prior.source.revision, prior.source.sequence):
                    if source != prior.source:
                        raise ValueError("OCR source identity changed within one channel revision and sequence")
                    if (roi, digest, profile) == (prior.roi, prior.crop_sha256, prior.profile) and not previous._snapshot.terminal:
                        return previous
            if len(self._draining) >= self._limit:
                raise RuntimeError("Two-phase OCR in-flight capacity is exhausted")
            if previous is not None and not previous._snapshot.terminal:
                self._transition(previous, OCRState.SUPERSEDED)
            self._next_id += 1
            binding = OCRBinding(self._next_id, channel, source, roi, digest, profile)
            handle = OCRHandle(self, binding, monotonic())
            self._latest[channel] = handle
            self._draining.add(handle)
            self._fast_lane.submit(self._run, handle, "fast", crop, profile.fast, self._fast)
            if profile.accurate is not None:
                self._accurate_lane.submit(self._run, handle, "accurate", crop, profile.accurate, self._accurate)
        return handle

    @staticmethod
    def _bind_pixels(frame, source, roi):
        if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
                or frame.ndim not in (2, 3) or frame.ndim == 3 and frame.shape[2] not in (3, 4)
                or frame.shape[:2] != (source.height, source.width) or frame.size > _MAX_SAMPLES):
            raise ValueError("OCR frame does not match the bound native uint8 dimensions")
        if not isinstance(roi, (tuple, list)) or len(roi) != 4 or any(type(value) is not int for value in roi):
            raise ValueError("OCR ROI requires integer source xywh")
        x, y, width, height = roi
        if (min(x, y) < 0 or min(width, height) <= 0
                or x + width > source.width or y + height > source.height):
            raise ValueError("OCR ROI is outside the source frame")
        frozen = frame.tobytes()
        if sha256(frozen).hexdigest() != source.frame_sha256:
            raise ValueError("OCR frame pixels differ from the bound source digest")
        region = np.frombuffer(frozen, dtype=np.uint8).reshape(frame.shape)[y:y+height, x:x+width]
        raw = region.tobytes()
        crop = np.frombuffer(raw, dtype=np.uint8).reshape(region.shape)
        return crop, tuple(roi), sha256(raw).hexdigest()

    def _transition(self, handle, state, fast=None, accurate=None):
        handle._snapshot = OCRSnapshot(handle.binding, state, fast, accurate)
        if self._event_lane is not None:
            handle._events.append(handle._snapshot)
            if not handle._delivering:
                handle._delivering = True
                self._event_lane.submit(self._deliver, handle)
        self._condition.notify_all()

    def _run(self, handle, role, crop, recipe, reader):
        with self._condition:
            if handle._snapshot.terminal:
                handle._remaining -= 1
                self._release_drained(handle)
                return
        deadline = handle._started + recipe.timeout_s
        try:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("OCR reader deadline elapsed before dispatch")
            reading = reader(crop, recipe, remaining)
            if monotonic() > deadline:
                raise TimeoutError("OCR reader deadline elapsed")
            if not isinstance(reading, OCRReading):
                raise TypeError("OCR reader returned no typed reading")
        except BaseException as error:
            # An exception raised inside a worker must settle its own request.
            reading = OCRReading(OCRReadStatus.FAILED, error=f"{type(error).__name__}: {error}"[:1000])
        with self._condition:
            try:
                if handle._snapshot.terminal:
                    return
                handle._readings[role] = reading
                fast = handle._readings.get("fast")
                accurate = handle._readings.get("accurate")
                if handle.binding.profile.mode is OCRMode.FAST_ONLY:
                    state = (OCRState.FAST_FAILED if fast.status is OCRReadStatus.FAILED else
                             OCRState.NO_TEXT if fast.status is OCRReadStatus.EMPTY else OCRState.FAST_ONLY)
                    self._transition(handle, state, fast)
                elif fast is not None and accurate is not None:
                    self._transition(handle, _final_state(fast, accurate), fast, accurate)
                elif (fast is not None and fast.status is not OCRReadStatus.FAILED
                      and handle.binding.profile.mode is OCRMode.SPECULATIVE):
                    self._transition(handle, OCRState.PRELIMINARY, fast)
            finally:
                handle._remaining -= 1
                self._release_drained(handle)

    def _release_drained(self, handle):
        if handle._remaining == 0 and not handle._delivering:
            handle._readings.clear()
            self._draining.remove(handle)
            self._condition.notify_all()

    def _deliver(self, handle):
        while True:
            with self._condition:
                if not handle._events:
                    handle._delivering = False
                    self._release_drained(handle)
                    return
                event = handle._events.popleft()
            try:
                self._sink(event)
            except BaseException as error:
                with self._condition:
                    handle._sink_errors.append(f"{type(error).__name__}: {error}"[:1000])

    def _cancel(self, handle):
        with self._condition:
            if handle._snapshot.terminal:
                return False
            self._transition(handle, OCRState.CANCELLED)
        return True

    def close(self, timeout=0):
        """Invalidate pending publication and drain our lanes within the wait budget."""
        deadline = monotonic() + _duration(timeout)
        with self._condition:
            if not self._closed:
                self._closed = True
                for handle in self._draining:
                    if not handle._snapshot.terminal:
                        self._transition(handle, OCRState.CANCELLED)
                self._fast_lane.shutdown(wait=False)
                self._accurate_lane.shutdown(wait=False)
                if self._event_lane is not None:
                    self._event_lane.shutdown(wait=False)
            return self._condition.wait_for(lambda: not self._draining, max(0, deadline - monotonic()))
