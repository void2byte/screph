"""Sequential observation stages on one source and one ProgramSession, without an executor."""

from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite
from threading import Lock
import time
from typing import Callable

from .commands import Decision
from .history import RunHistory
from .session import Observation


@dataclass(frozen=True, slots=True)
class ObservationStage:
    name: str
    recognize: Callable
    fields: tuple[str, ...]


def sample_series(acquire, *, seconds, interval, checkpoint=None, clock=time):
    """Schedule passive reads. Only the reader can interpret source time.

    Intervals start after processing a sample. The deadline bounds the start
    of a new read. A started read retains its own capture timeout.
    """
    if (any(type(v) not in (int, float) or not isfinite(v) for v in (seconds, interval))
            or seconds < 0 or interval <= 0):
        raise ValueError("observation.invalid_period")
    deadline = clock.monotonic() + seconds
    while clock.monotonic() < deadline:
        yield acquire()
        resume = min(deadline, clock.monotonic() + interval)
        while (remaining := resume - clock.monotonic()) > 0:
            if checkpoint is not None:
                checkpoint()
            clock.sleep(min(.05, remaining))


class ObservationSequence:
    """The application chooses when to advance. No reset or second binding between stages."""

    def __init__(self, placement, source, *, stages, history_path, versions, context, checkpoint, completed=0):
        self._stages = tuple(stages)
        if placement.resource is not None or not self._stages:
            raise ValueError("observation.invalid_assignment")
        fields = {"stage", "transfer"}
        for stage in self._stages:
            if not isinstance(stage, ObservationStage) or not stage.name or not callable(stage.recognize):
                raise ValueError("observation.invalid_stage")
            fields.update(stage.fields)
        self._checkpoint = checkpoint
        self._lock = Lock()
        if type(completed) is not int or not 0 <= completed < len(self._stages):
            raise ValueError("observation.invalid_order")
        self._index = self._completed = completed
        self._previous = None
        self._blocked = False
        history = RunHistory(history_path, run_id=source.run_id, versions=versions, fields=tuple(fields))
        self._history = history
        try:
            self._program = placement.bind(
                source, run_id=source.run_id, history=history, recognize=self._recognize,
                context=dict(context, stages=[stage.name for stage in self._stages]))
        except BaseException:
            history.close()
            raise

    def close(self):
        """Release the writer unless seal() transferred it to a transition."""
        self._blocked = True
        if self._history is not None:
            self._history.close()

    def seal(self, step):
        """End reads and return the single writer for a transition on the last observed frame."""
        with self._reading():
            if (self._previous is None or step.frame != self._previous or step.run_id != self._history.run_id
                    or step.status != "skipped" or step.reason != "observed" or step.command_id):
                raise ValueError("observation.wrong_frame")
            self._blocked = True
            history, self._history = self._history, None
            return history

    def _recognize(self, packet):
        ref = packet.frame_ref
        stage = self._stages[self._index - 1]
        observation = stage.recognize(packet)
        if not isinstance(observation, Observation) or observation.frame != ref:
            raise ValueError("observation.wrong_frame")
        # A field allowed by one reader must not expose another reader's private data.
        values = {k: v for k, v in observation.values.items() if k in stage.fields}
        request = {k: v for k, v in observation.request.items() if k in stage.fields}
        request["stage"] = self._index
        return Observation(ref, values, request)

    @contextmanager
    def _reading(self):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("observation.busy")
        try:
            if self._blocked:
                raise RuntimeError("observation.blocked")
            yield
        except Exception:
            self._blocked = True
            raise
        finally:
            self._lock.release()

    def _sample(self, index, timeout, after):
        if (type(index) is not int or not self._completed < index <= len(self._stages)
                or index not in (self._index, self._index + 1)):
            raise ValueError("observation.invalid_order")
        self._checkpoint()
        self._index = index
        result = self._program.step(lambda _: Decision("observed"), timeout=timeout,
                                    after=self._previous if after is None else after)
        if result.status == "skipped" and result.reason == "observed" and not result.command_id:
            self._previous = result.frame
        else:
            self._blocked = True
        return result

    def sample(self, index, *, timeout, after=None):
        """One-based order. Repeated samples within a stage always acquire a new frame."""
        with self._reading():
            return self._sample(index, timeout, after)

    def watch(self, index, *, seconds, interval, timeout, after=None):
        """Own the reader through the series, including processing and STOP between reads."""
        with self._reading():
            def read():
                return self._sample(index, timeout, after)

            for step in sample_series(read, seconds=seconds, interval=interval, checkpoint=self._checkpoint):
                yield step
                if self._blocked:
                    return
                after = step.frame
