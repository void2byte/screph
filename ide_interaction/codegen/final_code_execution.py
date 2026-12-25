"""Qt-free lifecycle service for one exact Final Code launch specification."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum

from runtime.process_host import (
    ControlledProcessHost,
    ControlledProcessSession,
    ProcessLaunchSpec,
    ProcessProtocolMessage,
    ProcessStream,
    ProcessTerminalReceipt,
    ProcessTerminalState,
)

logger = logging.getLogger("ide_interaction.codegen.final_code_execution")

FINAL_CODE_TEXT_TAIL_BYTES = 64 * 1024


class FinalCodeExecutionError(RuntimeError):
    """The exact Final Code execution lifecycle cannot accept an operation."""


class FinalCodeExecutionEventKind(str, Enum):
    STATE = "state"
    OUTPUT = "output"
    PROTOCOL = "protocol"


@dataclass(frozen=True, slots=True)
class FinalCodeTextTail:
    stream: ProcessStream
    tail: str
    total_bytes: int
    truncated: bool

    def to_document(self) -> dict[str, object]:
        return {
            "stream": self.stream.value,
            "tail": self.tail,
            "total_bytes": self.total_bytes,
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class FinalCodeExecutionSnapshot:
    state: str
    run_generation: int
    event_sequence: int
    error: str
    receipt: ProcessTerminalReceipt | None
    stdout: FinalCodeTextTail
    stderr: FinalCodeTextTail
    protocol_event_count: int
    active: bool


@dataclass(frozen=True, slots=True)
class FinalCodeExecutionEvent:
    kind: FinalCodeExecutionEventKind
    sequence: int
    snapshot: FinalCodeExecutionSnapshot
    stream: ProcessStream | None = None
    text: str = ""
    protocol_message: ProcessProtocolMessage | None = None


class _TextTail:
    def __init__(self, stream: ProcessStream, limit: int) -> None:
        self._stream = stream
        self._limit = int(limit)
        self._tail = bytearray()
        self._total = 0

    def clear(self) -> None:
        self._tail.clear()
        self._total = 0

    def append(self, text: str) -> None:
        value = str(text or "").encode("utf-8", errors="replace")
        self._total += len(value)
        self._tail.extend(value)
        overflow = len(self._tail) - self._limit
        if overflow > 0:
            del self._tail[:overflow]

    def replace_exact(self, text: str, total_bytes: int) -> None:
        value = str(text or "").encode("utf-8", errors="replace")
        self._tail = bytearray(value[-self._limit :])
        self._total = max(int(total_bytes), len(value))

    def snapshot(self) -> FinalCodeTextTail:
        return FinalCodeTextTail(
            stream=self._stream,
            tail=bytes(self._tail).decode("utf-8", errors="replace"),
            total_bytes=self._total,
            truncated=self._total > self._limit,
        )


class _ExecutionSubscription:
    def __init__(self, service: "FinalCodeExecutionService", token: str) -> None:
        self._service = service
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._service._unsubscribe(self._token)


_START_STATES = frozenset(
    {
        "idle",
        ProcessTerminalState.COMPLETED.value,
        ProcessTerminalState.FAILED.value,
        ProcessTerminalState.CANCELLED.value,
        ProcessTerminalState.TIMED_OUT.value,
        ProcessTerminalState.PROTOCOL_ERROR.value,
    }
)
_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})


class FinalCodeExecutionService:
    """Own execution, streams and cleanup for one immutable launch spec."""

    def __init__(
        self,
        launch_spec: ProcessLaunchSpec,
        *,
        process_host: ControlledProcessHost | None = None,
        text_tail_bytes: int = FINAL_CODE_TEXT_TAIL_BYTES,
    ) -> None:
        if not isinstance(launch_spec, ProcessLaunchSpec):
            raise TypeError("launch_spec must be a ProcessLaunchSpec")
        if isinstance(text_tail_bytes, bool) or int(text_tail_bytes) <= 0:
            raise ValueError("text_tail_bytes must be positive")
        self._launch_spec = launch_spec
        self._host = process_host or ControlledProcessHost()
        self._state = "idle"
        self._run_generation = 0
        self._event_sequence = 0
        self._error = ""
        self._receipt: ProcessTerminalReceipt | None = None
        self._stdout = _TextTail(ProcessStream.STDOUT, int(text_tail_bytes))
        self._stderr = _TextTail(ProcessStream.STDERR, int(text_tail_bytes))
        self._protocol_event_count = 0
        self._session: ControlledProcessSession | None = None
        self._launch_thread: threading.Thread | None = None
        self._stop_requested = False
        self._observers: dict[
            str,
            Callable[[FinalCodeExecutionEvent], None],
        ] = {}
        self._terminal = threading.Event()
        self._lock = threading.RLock()
        self._closed = False

    @property
    def launch_spec(self) -> ProcessLaunchSpec:
        return self._launch_spec

    def snapshot(self) -> FinalCodeExecutionSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def subscribe(
        self,
        observer: Callable[[FinalCodeExecutionEvent], None],
    ) -> _ExecutionSubscription:
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            self._ensure_open_locked()
            token = uuid.uuid4().hex
            self._observers[token] = observer
        return _ExecutionSubscription(self, token)

    def start(self) -> FinalCodeExecutionSnapshot:
        with self._lock:
            self._ensure_open_locked()
            if (
                self._state not in _START_STATES
                or self._session is not None
                or self._launch_thread is not None
            ):
                raise FinalCodeExecutionError(
                    f"start is unavailable while Final Code is {self._state}"
                )
            self._run_generation += 1
            generation = self._run_generation
            self._state = "starting"
            self._error = ""
            self._receipt = None
            self._stdout.clear()
            self._stderr.clear()
            self._protocol_event_count = 0
            self._stop_requested = False
            self._terminal.clear()
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.STATE
            )
            thread = threading.Thread(
                target=self._start_process,
                args=(generation,),
                name=f"final-code-execution-{generation}",
                daemon=True,
            )
            self._launch_thread = thread
            snapshot = event.snapshot
        self._dispatch(event, observers)
        thread.start()
        return snapshot

    def stop(self, reason: str = "stop requested") -> bool:
        normalized = str(reason or "").strip() or "stop requested"
        with self._lock:
            if self._state not in {"starting", "running"}:
                return False
            self._state = "stopping"
            self._stop_requested = True
            session = self._session
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.STATE
            )
        self._dispatch(event, observers)
        if session is not None:
            session.request_stop(normalized)
        return True

    def wait_terminal(
        self,
        timeout: float | None = None,
    ) -> FinalCodeExecutionSnapshot:
        if not self._terminal.wait(timeout):
            raise TimeoutError("Final Code execution is still active")
        return self.snapshot()

    def close(self, *, timeout_seconds: float = 30.0) -> None:
        deadline = time.monotonic() + max(0.1, float(timeout_seconds))
        with self._lock:
            if self._closed:
                return
        self.stop("Final Code execution service is closing")
        while True:
            with self._lock:
                active = self._state in _ACTIVE_STATES
                session = self._session
                launch_thread = self._launch_thread
            if not active:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    "Final Code execution did not stop before service close"
                )
            if session is not None:
                session.request_stop("Final Code execution service is closing")
                session.wait(timeout=remaining)
                continue
            if launch_thread is not None and launch_thread.is_alive():
                if launch_thread is threading.current_thread():
                    raise FinalCodeExecutionError(
                        "execution service cannot close from its launch thread"
                    )
                launch_thread.join(timeout=min(remaining, 0.1))
                continue
            time.sleep(min(remaining, 0.01))
        with self._lock:
            self._closed = True
            self._observers.clear()

    def _start_process(self, generation: int) -> None:
        run_spec = replace(
            self._launch_spec,
            launch_id=f"{self._launch_spec.launch_id}:run:{generation}",
        )
        try:
            session = self._host.start(
                run_spec,
                on_output=lambda stream, text: self._on_output(
                    generation,
                    stream,
                    text,
                ),
                on_protocol_event=lambda message: self._on_protocol(
                    generation,
                    message,
                ),
                on_terminal=lambda receipt: self._on_terminal(
                    generation,
                    receipt,
                ),
            )
        except Exception as exc:
            self._on_launch_failed(generation, exc)
            return

        request_stop = False
        event = None
        observers = ()
        with self._lock:
            if generation != self._run_generation or self._closed:
                request_stop = True
            elif self._receipt is None and self._state in _ACTIVE_STATES:
                self._session = session
                request_stop = self._stop_requested
                self._state = "stopping" if request_stop else "running"
                event, observers = self._new_event_locked(
                    FinalCodeExecutionEventKind.STATE
                )
            self._launch_thread = None
        if request_stop:
            session.request_stop("stop requested during Final Code start")
        if event is not None:
            self._dispatch(event, observers)

    def _on_output(
        self,
        generation: int,
        stream: ProcessStream,
        text: str,
    ) -> None:
        with self._lock:
            if generation != self._run_generation:
                return
            tail = self._stdout if stream is ProcessStream.STDOUT else self._stderr
            tail.append(text)
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.OUTPUT,
                stream=stream,
                text=text,
            )
        self._dispatch(event, observers)

    def _on_protocol(
        self,
        generation: int,
        message: ProcessProtocolMessage,
    ) -> None:
        with self._lock:
            if generation != self._run_generation:
                return
            self._protocol_event_count += 1
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.PROTOCOL,
                protocol_message=message,
            )
        self._dispatch(event, observers)

    def _on_terminal(
        self,
        generation: int,
        receipt: ProcessTerminalReceipt,
    ) -> None:
        with self._lock:
            if generation != self._run_generation:
                return
            self._receipt = receipt
            self._session = None
            self._stdout.replace_exact(
                receipt.stdout_tail,
                receipt.stdout_total_bytes,
            )
            self._stderr.replace_exact(
                receipt.stderr_tail,
                receipt.stderr_total_bytes,
            )
            self._state = receipt.state.value
            self._error = final_code_receipt_error(receipt)
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.STATE
            )
            self._terminal.set()
        self._dispatch(event, observers)

    def _on_launch_failed(self, generation: int, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"
        with self._lock:
            if generation != self._run_generation:
                return
            self._launch_thread = None
            self._session = None
            self._state = ProcessTerminalState.FAILED.value
            self._error = message
            event, observers = self._new_event_locked(
                FinalCodeExecutionEventKind.STATE
            )
            self._terminal.set()
        self._dispatch(event, observers)

    def _snapshot_locked(self) -> FinalCodeExecutionSnapshot:
        return FinalCodeExecutionSnapshot(
            state=self._state,
            run_generation=self._run_generation,
            event_sequence=self._event_sequence,
            error=self._error,
            receipt=self._receipt,
            stdout=self._stdout.snapshot(),
            stderr=self._stderr.snapshot(),
            protocol_event_count=self._protocol_event_count,
            active=self._state in _ACTIVE_STATES,
        )

    def _new_event_locked(
        self,
        kind: FinalCodeExecutionEventKind,
        *,
        stream: ProcessStream | None = None,
        text: str = "",
        protocol_message: ProcessProtocolMessage | None = None,
    ) -> tuple[
        FinalCodeExecutionEvent,
        tuple[Callable[[FinalCodeExecutionEvent], None], ...],
    ]:
        self._event_sequence += 1
        event = FinalCodeExecutionEvent(
            kind=kind,
            sequence=self._event_sequence,
            snapshot=self._snapshot_locked(),
            stream=stream,
            text=text,
            protocol_message=protocol_message,
        )
        return event, tuple(self._observers.values())

    @staticmethod
    def _dispatch(
        event: FinalCodeExecutionEvent,
        observers: tuple[Callable[[FinalCodeExecutionEvent], None], ...],
    ) -> None:
        for observer in observers:
            try:
                observer(event)
            except Exception:
                logger.exception("Final Code execution observer failed")

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise FinalCodeExecutionError("Final Code execution service is closed")


def final_code_receipt_error(receipt: ProcessTerminalReceipt) -> str:
    if receipt.protocol_error:
        return receipt.protocol_error
    if receipt.process_tree_cleanup_error:
        return "Process-tree cleanup failed: " + receipt.process_tree_cleanup_error
    if receipt.state is ProcessTerminalState.FAILED:
        if receipt.protocol_terminal_summary:
            return receipt.protocol_terminal_summary
        return f"Process exited with code {receipt.exit_code}"
    if receipt.state is ProcessTerminalState.TIMED_OUT:
        return "Process exceeded its exact timeout"
    if receipt.state is ProcessTerminalState.CANCELLED:
        return receipt.stop_reason or receipt.protocol_terminal_summary
    return ""


__all__ = [
    "FINAL_CODE_TEXT_TAIL_BYTES",
    "FinalCodeExecutionError",
    "FinalCodeExecutionEvent",
    "FinalCodeExecutionEventKind",
    "FinalCodeExecutionService",
    "FinalCodeExecutionSnapshot",
    "FinalCodeTextTail",
    "final_code_receipt_error",
]
