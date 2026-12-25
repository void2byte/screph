"""Retained original training resources and bounded, retryable cleanup steps."""

from dataclasses import dataclass
import math
import time


@dataclass(slots=True)
class WorkerReaderCompletion:
    close_complete: bool = False
    close_error: Exception | None = None


@dataclass(slots=True)
class _StreamRelease:
    stream: object
    complete: bool = False
    uncertain: bool = False


class TrainingWorkerCleanup:
    """A timeout keeps ownership; only actual resource proof completes cleanup."""

    def __init__(self, worker, output, stopped, reader_completion):
        self.worker = worker
        self.output = output
        self.stopped = stopped
        self.reader_completion = reader_completion
        self.reader = None
        self.stdin = self.stdout = self.stderr_stream = self.event_projection = None
        self.primary_error = None
        self.cancel_command_id = None
        self.tree_complete = False
        self.reader_stopped = True
        self.first_cleanup_error = None
        self._streams = {}
        self._stdout_observed = False
        self._capture_pending = set()

    def _release(self, stream):
        if stream is None:
            return None
        return self._streams.setdefault(id(stream), _StreamRelease(stream))

    def _close(self, stream):
        state = self._release(stream)
        if state is None or state.complete:
            return True
        if state.uncertain:
            return False
        try:
            stream.close()
            state.complete = stream.closed is True
        except Exception as error:
            if self.first_cleanup_error is None:
                self.first_cleanup_error = error
            # A later no-op close of an already-closed wrapper cannot prove
            # whether the failed native descriptor release actually happened.
            try:
                state.uncertain = stream.closed is True
            except Exception:
                state.uncertain = True
            return False
        return state.complete

    def close_activation_pipe(self):
        if not self._close(self.stdin):
            raise self.first_cleanup_error or OSError("Training activation pipe did not close")

    def advance(self, *, timeout):
        """Try the same tree, reader and open streams within one bounded budget."""
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("A finite positive cleanup timeout is required")
        deadline = time.monotonic() + timeout
        self.stopped.set()
        # Native start can fail after acquiring pipes but before returning.
        for name in ("stdin", "stdout"):
            if getattr(self, name) is None:
                try:
                    setattr(self, name, getattr(self.worker, name))
                    self._capture_pending.discard(name)
                except Exception as error:
                    self._capture_pending.add(name)
                    if self.first_cleanup_error is None:
                        self.first_cleanup_error = error
        if not self.tree_complete:
            try:
                self.tree_complete = self.worker.finish(
                    timeout=max(0.001, deadline - time.monotonic()),
                ) is True
            except Exception as error:
                if self.first_cleanup_error is None:
                    self.first_cleanup_error = error
        try:
            if self.reader is not None and self.reader.ident is not None:
                self.reader.join(timeout=max(0.0, deadline - time.monotonic()))
                self.reader_stopped = not self.reader.is_alive()
            else:
                self.reader_stopped = True
        except Exception as error:
            self.reader_stopped = False
            if self.first_cleanup_error is None:
                self.first_cleanup_error = error
        if self.reader_stopped:
            state = self._release(self.stdout)
            if state is not None and self.reader is not None and not self._stdout_observed:
                completion = self.reader_completion
                if completion.close_error is not None:
                    if self.first_cleanup_error is None:
                        self.first_cleanup_error = completion.close_error
                    try:
                        state.uncertain = self.stdout.closed is True
                    except Exception:
                        state.uncertain = True
                elif completion.close_complete:
                    state.complete = True
                self._stdout_observed = True
            self._close(self.stdout)
        for stream in (self.stdin, self.stderr_stream, self.event_projection):
            self._close(stream)
        return self.complete

    @property
    def complete(self):
        return (self.tree_complete and self.reader_stopped and not self._capture_pending
                and all(state.complete for state in self._streams.values()))

    @property
    def pending_reasons(self):
        reasons = []
        if not self.tree_complete:
            reasons.append("tree_pending")
        if not self.reader_stopped:
            reasons.append("reader_pending")
        if any(state.uncertain for state in self._streams.values()):
            reasons.append("stdio_close_unconfirmed")
        elif self._capture_pending or any(not state.complete for state in self._streams.values()):
            reasons.append("stdio_pending")
        return tuple(sorted(reasons))
