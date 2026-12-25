"""Single-owner voice session lifecycle service.

The service is intentionally independent from Qt, settings persistence,
provider SDKs and concrete microphone implementations.
"""

from __future__ import annotations

from array import array
import logging
import math
import os
import sys
import tempfile
import threading
import time
import uuid
import weakref
from collections import deque
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable, Iterable

from .contracts import (
    AudioFrame,
    AudioLevel,
    DiagnosticNotice,
    PartialTranscript,
    RecognitionFinal,
    SegmentFinal,
    SessionReady,
    SessionStateChanged,
    SessionTerminal,
    StableTranscript,
    TranscriptSnapshot,
    VoiceEventMetadata,
    VoiceFailure,
    VoiceFailureCode,
    VoiceSessionEvent,
    VoiceSessionMode,
    VoiceSessionRequest,
    VoiceSessionState,
    VoiceTerminalStatus,
)
from .ports import (
    AudioCaptureFactory,
    AudioCaptureSession,
    DiagnosticSink,
    ProviderCallbacks,
    ProviderFinalResult,
    VoiceProviderFactory,
    VoiceProviderSession,
)

logger = logging.getLogger(__name__)
_AUDIO_LEVEL_EVENT_MIN_INTERVAL_SECONDS = 0.04


@dataclass(slots=True)
class _Subscriber:
    callback: Callable[[VoiceSessionEvent], None]
    pending: deque[VoiceSessionEvent] = field(default_factory=deque)
    delivering: bool = False


class VoiceSessionSubscription:
    """Idempotent subscription token."""

    def __init__(self, cancel_callback: Callable[[], None]) -> None:
        self._cancel_callback = cancel_callback
        self._lock = threading.Lock()
        self._cancelled = False

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
        self._cancel_callback()


class VoiceSessionHandle:
    """Consumer-facing handle for one immutable session request."""

    _HISTORY_LIMIT = 512

    def __init__(
        self,
        *,
        session_id: str,
        request: VoiceSessionRequest,
        finish_callback: Callable[[str], bool],
        pause_callback: Callable[[str], bool],
        resume_callback: Callable[[str], bool],
        cancel_callback: Callable[[str], bool],
    ) -> None:
        self.session_id = session_id
        self.request = request
        self._finish_callback = finish_callback
        self._pause_callback = pause_callback
        self._resume_callback = resume_callback
        self._cancel_callback = cancel_callback
        self._lock = threading.RLock()
        self._terminal_condition = threading.Condition(self._lock)
        self._events: deque[VoiceSessionEvent] = deque(maxlen=self._HISTORY_LIMIT)
        self._subscribers: dict[int, _Subscriber] = {}
        self._next_subscriber_id = 1
        self._terminal: SessionTerminal | None = None
        self._state = VoiceSessionState.CREATED
        self._is_paused = False

    @property
    def state(self) -> VoiceSessionState:
        with self._lock:
            return self._state

    @property
    def terminal(self) -> SessionTerminal | None:
        with self._lock:
            return self._terminal

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._is_paused

    @property
    def events(self) -> tuple[VoiceSessionEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def subscribe(
        self,
        callback: Callable[[VoiceSessionEvent], None],
        *,
        replay: bool = True,
    ) -> VoiceSessionSubscription:
        if not callable(callback):
            raise TypeError("callback must be callable")
        with self._lock:
            token = self._next_subscriber_id
            self._next_subscriber_id += 1
            subscriber = _Subscriber(callback=callback)
            if replay:
                subscriber.pending.extend(self._events)
            subscriber.delivering = bool(subscriber.pending)
            self._subscribers[token] = subscriber
        if subscriber.delivering:
            self._drain_subscriber(token)
        return VoiceSessionSubscription(lambda: self._unsubscribe(token))

    def finish_input(self) -> bool:
        return bool(self._finish_callback(self.session_id))

    def pause_input(self) -> bool:
        return bool(self._pause_callback(self.session_id))

    def resume_input(self) -> bool:
        return bool(self._resume_callback(self.session_id))

    def cancel(self) -> bool:
        return bool(self._cancel_callback(self.session_id))

    def wait_terminal(self, timeout: float | None = None) -> SessionTerminal | None:
        with self._terminal_condition:
            if self._terminal is None:
                self._terminal_condition.wait_for(
                    lambda: self._terminal is not None,
                    timeout=timeout,
                )
            return self._terminal

    def _unsubscribe(self, token: int) -> None:
        with self._lock:
            self._subscribers.pop(token, None)

    def _set_paused(self, paused: bool) -> None:
        with self._lock:
            self._is_paused = bool(paused)

    def _publish(self, event: VoiceSessionEvent) -> bool:
        drain_tokens: list[int] = []
        with self._terminal_condition:
            if self._terminal is not None:
                return False
            if not isinstance(event, AudioLevel):
                self._events.append(event)
            if isinstance(event, SessionStateChanged):
                self._state = event.state
                if event.state is not VoiceSessionState.LISTENING:
                    self._is_paused = False
            elif isinstance(event, SessionTerminal):
                self._terminal = event
                self._state = _terminal_state(event.status)
                self._is_paused = False
                self._terminal_condition.notify_all()
            for token, subscriber in self._subscribers.items():
                subscriber.pending.append(event)
                if not subscriber.delivering:
                    subscriber.delivering = True
                    drain_tokens.append(token)
        for token in drain_tokens:
            self._drain_subscriber(token)
        return True

    def _drain_subscriber(self, token: int) -> None:
        while True:
            with self._lock:
                subscriber = self._subscribers.get(token)
                if subscriber is None:
                    return
                if not subscriber.pending:
                    subscriber.delivering = False
                    return
                event = subscriber.pending.popleft()
                callback = subscriber.callback
            try:
                callback(event)
            except Exception:
                logger.exception(
                    "Voice session subscriber failed: session_id=%s",
                    self.session_id,
                )


class MicrophoneLeaseManager:
    """One active microphone owner per service composition."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owner_session_id: str | None = None

    @property
    def owner_session_id(self) -> str | None:
        with self._lock:
            return self._owner_session_id

    def acquire(self, session_id: str) -> bool:
        with self._lock:
            if self._owner_session_id is not None:
                return self._owner_session_id == session_id
            self._owner_session_id = session_id
            return True

    def release(self, session_id: str) -> bool:
        with self._lock:
            if self._owner_session_id != session_id:
                return False
            self._owner_session_id = None
            return True


@dataclass(slots=True)
class _SessionContext:
    request: VoiceSessionRequest
    handle: VoiceSessionHandle
    state: VoiceSessionState = VoiceSessionState.CREATED
    provider: VoiceProviderSession | None = None
    capture: AudioCaptureSession | None = None
    batch_audio: BinaryIO | None = None
    batch_bytes: int = 0
    audio_sequence: int = 0
    audio_offset_frames: int = 0
    event_sequence: int = 0
    last_audio_level_event_at: float | None = None
    last_partial_event_at: float | None = None
    transcript_revision: int = 0
    transcript_segment_index: int = 0
    transcript_stable_prefix: str = ""
    diagnostics_emitted: set[tuple[str, str]] = field(default_factory=set)
    ready_published: bool = False
    input_paused: bool = False
    finish_requested: bool = False
    finish_started: bool = False
    cancel_requested: bool = False
    cancel_started: bool = False
    failure_started: bool = False
    terminal_started: bool = False
    resources_closed: bool = False
    data_lock: threading.RLock = field(default_factory=threading.RLock)
    event_lock: threading.RLock = field(default_factory=threading.RLock)
    lifecycle_lock: threading.RLock = field(default_factory=threading.RLock)


class VoiceSessionService:
    """Owns the active microphone/provider session for one host process."""

    def __init__(
        self,
        *,
        capture_factory: AudioCaptureFactory,
        provider_factories: Iterable[VoiceProviderFactory],
        executor: Executor | None = None,
        clock: Callable[[], float] = time.monotonic,
        session_id_factory: Callable[[], str] | None = None,
        diagnostic_sink: DiagnosticSink | None = None,
        batch_spool_directory: str | os.PathLike[str] | None = None,
        batch_memory_limit_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        if diagnostic_sink is not None and not callable(
            getattr(diagnostic_sink, "emit", None)
        ):
            raise TypeError("diagnostic_sink must provide emit(notice)")
        self._capture_factory = capture_factory
        self._provider_factories: dict[str, VoiceProviderFactory] = {}
        for factory in provider_factories:
            provider_id = str(factory.provider_id or "").strip().lower()
            if not provider_id:
                raise ValueError("Provider factory id must not be empty")
            if provider_id in self._provider_factories:
                raise ValueError(f"Duplicate voice provider factory: {provider_id}")
            self._provider_factories[provider_id] = factory
        self._clock = clock
        self._diagnostic_sink = diagnostic_sink
        if batch_memory_limit_bytes <= 0:
            raise ValueError("batch_memory_limit_bytes must be positive")
        self._batch_memory_limit_bytes = int(batch_memory_limit_bytes)
        self._batch_spool_directory = (
            None
            if batch_spool_directory is None
            else Path(batch_spool_directory).expanduser().resolve()
        )
        self._session_id_factory = session_id_factory or (
            lambda: str(uuid.uuid4())
        )
        self._executor = executor or ThreadPoolExecutor(
            max_workers=3,
            thread_name_prefix="VoiceSession",
        )
        self._owns_executor = executor is None
        self._lease = MicrophoneLeaseManager()
        self._lock = threading.RLock()
        self._active: _SessionContext | None = None
        self._closed = False
        self._closed_factory_ids: set[int] = set()

    @property
    def active_session_id(self) -> str | None:
        with self._lock:
            return self._active.handle.session_id if self._active else None

    @property
    def microphone_owner_session_id(self) -> str | None:
        return self._lease.owner_session_id

    def start_session(self, request: VoiceSessionRequest) -> VoiceSessionHandle:
        if not isinstance(request, VoiceSessionRequest):
            raise TypeError("request must be VoiceSessionRequest")

        session_id = str(self._session_id_factory())
        service_ref = weakref.ref(self)
        handle = VoiceSessionHandle(
            session_id=session_id,
            request=request,
            finish_callback=lambda value: bool(
                (service := service_ref()) and service.finish_input(value)
            ),
            pause_callback=lambda value: bool(
                (service := service_ref()) and service.pause_input(value)
            ),
            resume_callback=lambda value: bool(
                (service := service_ref()) and service.resume_input(value)
            ),
            cancel_callback=lambda value: bool(
                (service := service_ref()) and service.cancel(value)
            ),
        )
        context = _SessionContext(request=request, handle=handle)

        factory = self._provider_factories.get(request.provider_id)
        with self._lock:
            closed = self._closed
            busy = self._active is not None
            if not closed and not busy and factory is not None:
                if self._lease.acquire(session_id):
                    self._active = context
                else:
                    busy = True

        if closed:
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.SERVICE_CLOSED,
                    "Voice session service is closed",
                ),
            )
            return handle
        if factory is None:
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.UNSUPPORTED_PROVIDER,
                    f"Unsupported voice provider: {request.provider_id}",
                ),
            )
            return handle
        try:
            supports_mode = bool(factory.supports_mode(request.mode))
        except Exception as exc:
            self._release_context(context)
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.PROVIDER_UNAVAILABLE,
                    f"Voice provider capability check failed: {exc}",
                    retryable=True,
                ),
            )
            return handle
        if not supports_mode:
            self._release_context(context)
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.UNSUPPORTED_MODE,
                    (
                        f"Provider {request.provider_id} does not support "
                        f"{request.mode.value} mode"
                    ),
                ),
            )
            return handle
        if busy or self._active is not context:
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.MICROPHONE_BUSY,
                    "Microphone is owned by another voice session",
                    retryable=True,
                ),
            )
            return handle

        self._transition(context, VoiceSessionState.STARTING)
        try:
            self._executor.submit(self._start_context, context, factory)
        except Exception as exc:
            self._schedule_failure(
                context,
                VoiceFailure(
                    VoiceFailureCode.INTERNAL_ERROR,
                    f"Could not schedule voice session start: {exc}",
                    retryable=True,
                ),
            )
        return handle

    def finish_input(self, session_id: str) -> bool:
        context = self._get_active(session_id)
        if context is None:
            return False
        should_schedule = False
        with context.data_lock:
            if (
                context.state.is_terminal
                or context.cancel_requested
                or context.failure_started
            ):
                return False
            if (
                context.state is VoiceSessionState.STARTING
                or (
                    context.state is VoiceSessionState.LISTENING
                    and not context.ready_published
                )
            ):
                context.finish_requested = True
                return True
            if context.state in {
                VoiceSessionState.FINISHING,
                VoiceSessionState.DRAINING,
            }:
                return True
            if context.state is not VoiceSessionState.LISTENING:
                return False
            if not context.finish_started:
                context.finish_started = True
                should_schedule = True
        if should_schedule:
            self._transition(context, VoiceSessionState.FINISHING)
            try:
                self._executor.submit(self._finish_context, context)
            except Exception as exc:
                self._schedule_failure(
                    context,
                    VoiceFailure(
                        VoiceFailureCode.INTERNAL_ERROR,
                        f"Could not schedule voice session finish: {exc}",
                        retryable=True,
                    ),
                )
        return True

    def pause_input(self, session_id: str) -> bool:
        """Pause microphone input while preserving provider/session state."""

        context = self._get_active(session_id)
        if context is None:
            return False
        with context.data_lock:
            if (
                context.state is not VoiceSessionState.LISTENING
                or not context.ready_published
                or context.finish_started
                or context.cancel_requested
                or context.failure_started
                or context.terminal_started
                or context.capture is None
            ):
                return False
            if context.input_paused:
                return True
            context.input_paused = True
            capture = context.capture
        try:
            paused = capture.pause()
        except Exception:
            logger.warning(
                "Voice microphone pause failed: session_id=%s",
                session_id,
                exc_info=True,
            )
            paused = False
        if not paused:
            with context.data_lock:
                context.input_paused = False
            return False
        with context.data_lock:
            # Finish, cancel or failure may have started during capture.pause().
            if (
                context.state is not VoiceSessionState.LISTENING
                or context.finish_started
                or context.cancel_requested
                or context.failure_started
                or context.terminal_started
            ):
                return False
        context.handle._set_paused(True)
        return True

    def resume_input(self, session_id: str) -> bool:
        """Resume microphone input in the existing provider/session state."""

        context = self._get_active(session_id)
        if context is None:
            return False
        with context.data_lock:
            if (
                context.state is not VoiceSessionState.LISTENING
                or context.finish_started
                or context.cancel_requested
                or context.failure_started
                or context.terminal_started
                or context.capture is None
            ):
                return False
            if not context.input_paused:
                return True
            capture = context.capture
            context.input_paused = False
        try:
            resumed = capture.resume()
        except Exception:
            logger.warning(
                "Voice microphone resume failed: session_id=%s",
                session_id,
                exc_info=True,
            )
            resumed = False
        if not resumed:
            with context.data_lock:
                context.input_paused = True
            return False
        with context.data_lock:
            if (
                context.state is not VoiceSessionState.LISTENING
                or context.finish_started
                or context.cancel_requested
                or context.failure_started
                or context.terminal_started
            ):
                return False
        context.handle._set_paused(False)
        return True

    def cancel(self, session_id: str) -> bool:
        context = self._get_active(session_id)
        if context is None:
            return False
        provider = None
        with context.data_lock:
            if context.state.is_terminal:
                return False
            if context.cancel_requested:
                return True
            context.cancel_requested = True
            provider = context.provider
            if context.cancel_started:
                return True
            context.cancel_started = True
        request_cancel = getattr(provider, "request_cancel", None)
        if callable(request_cancel):
            try:
                request_cancel()
            except Exception:
                logger.warning(
                    "Voice provider cancel notification failed: "
                    "session_id=%s provider=%s",
                    context.handle.session_id,
                    context.request.provider_id,
                    exc_info=True,
                )
        self._transition(context, VoiceSessionState.CANCELLING)
        try:
            self._executor.submit(self._cancel_context, context)
        except Exception:
            with context.lifecycle_lock:
                self._cancel_locked(context)
        return True

    def close(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._closed = True
            active = self._active
        cleanup_errors: list[Exception] = []
        terminal = None
        if active is not None:
            if not active.handle.state.is_terminal:
                self.cancel(active.handle.session_id)
                terminal = active.handle.wait_terminal(timeout=max(0.0, timeout))
            else:
                terminal = active.handle.terminal
            if terminal is not None and self._is_current(active):
                with active.lifecycle_lock:
                    cleanup_errors = self._close_resources(active, cancel=True)
                    if not cleanup_errors:
                        self._release_context(active)
        with self._lock:
            resources_released = self._active is None
        if not resources_released:
            if cleanup_errors:
                raise ExceptionGroup("Voice session cleanup is incomplete", cleanup_errors)
            raise RuntimeError("Voice session is still active; cleanup is incomplete")
        if self._owns_executor:
            self._executor.shutdown(wait=True)
        factory_close_errors: list[Exception] = []
        for factory in (self._capture_factory, *self._provider_factories.values()):
            if id(factory) in self._closed_factory_ids:
                continue
            try:
                factory.close()
            except Exception as exc:
                factory_close_errors.append(exc)
            else:
                self._closed_factory_ids.add(id(factory))
        if factory_close_errors:
            raise factory_close_errors[0]

    def _start_context(
        self,
        context: _SessionContext,
        factory: VoiceProviderFactory,
    ) -> None:
        with context.lifecycle_lock:
            if self._should_cancel(context):
                self._cancel_locked(context)
                return
            phase = "provider_create"
            try:
                provider = factory.create(context.request)
                with context.data_lock:
                    context.provider = provider
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if self._has_pending_failure(context):
                    return

                phase = "provider_start"
                callbacks = ProviderCallbacks(
                    on_partial=lambda text: self._on_partial(context, text),
                    on_stable=lambda text: self._on_stable(context, text),
                    on_segment_final=lambda text: self._on_segment_final(
                        context, text
                    ),
                    on_error=lambda error: self._on_runtime_error(context, error),
                )
                context.provider.start(callbacks)
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if self._has_pending_failure(context):
                    return

                phase = "capture_create"
                context.capture = self._capture_factory.create(
                    session_id=context.handle.session_id,
                    audio_format=context.request.audio_format,
                    device_id=context.request.device_id,
                )
                phase = "capture_start"
                context.capture.start(
                    lambda payload: self._on_audio(context, payload),
                    lambda error: self._on_capture_error(context, error),
                )
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if self._has_pending_failure(context):
                    return
            except Exception as exc:
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if phase.startswith("capture"):
                    code = VoiceFailureCode.CAPTURE_START_FAILED
                elif phase == "provider_create":
                    code = VoiceFailureCode.PROVIDER_UNAVAILABLE
                else:
                    code = VoiceFailureCode.PROVIDER_START_FAILED
                self._fail_locked(
                    context,
                    VoiceFailure(
                        code,
                        f"Voice session start failed during {phase}: {exc}",
                        retryable=code
                        in {
                            VoiceFailureCode.CAPTURE_START_FAILED,
                            VoiceFailureCode.PROVIDER_UNAVAILABLE,
                        },
                    ),
                )
                return

            if not self._is_current(context):
                self._cancel_locked(context)
                return
            if not self._enter_listening(context):
                if self._should_cancel(context):
                    self._cancel_locked(context)
                return
            with context.data_lock:
                should_schedule_finish = (
                    context.finish_requested
                    and not context.finish_started
                )
                if should_schedule_finish:
                    context.finish_started = True
            if should_schedule_finish:
                self._transition(context, VoiceSessionState.FINISHING)
                try:
                    self._executor.submit(self._finish_context, context)
                except Exception as exc:
                    self._schedule_failure(
                        context,
                        VoiceFailure(
                            VoiceFailureCode.INTERNAL_ERROR,
                            (
                                "Could not schedule deferred voice session "
                                f"finish: {exc}"
                            ),
                            retryable=True,
                        ),
                    )

    def _finish_context(self, context: _SessionContext) -> None:
        with context.lifecycle_lock:
            if self._should_cancel(context):
                self._cancel_locked(context)
                return
            if self._has_pending_failure(context):
                return
            try:
                if context.capture is not None:
                    context.capture.stop()
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if self._has_pending_failure(context):
                    return
                self._transition(context, VoiceSessionState.DRAINING)
                captured_audio: BinaryIO | None = None
                if context.request.mode is VoiceSessionMode.BATCH:
                    with context.data_lock:
                        captured_audio = context.batch_audio
                        if captured_audio is not None:
                            captured_audio.flush()
                            captured_audio.seek(0)
                if context.provider is None:
                    raise RuntimeError("Voice provider session is missing")
                result = context.provider.finish_input(
                    captured_audio=captured_audio,
                    audio_format=context.request.audio_format,
                )
                if not isinstance(result, ProviderFinalResult):
                    raise TypeError("Provider returned an invalid final result")
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                if self._has_pending_failure(context):
                    return
                final_text = str(result.text or "").strip()
                if len(final_text) > context.request.max_transcript_chars:
                    self._fail_locked(
                        context,
                        VoiceFailure(
                            VoiceFailureCode.TRANSCRIPT_LIMIT,
                            "Voice transcript reached its configured size limit",
                        ),
                    )
                    return
            except Exception as exc:
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                self._fail_locked(
                    context,
                    VoiceFailure(
                        VoiceFailureCode.RECOGNITION_FAILED,
                        f"Voice recognition failed: {exc}",
                        retryable=True,
                    ),
                )
                return

            if final_text:
                if self._should_cancel(context):
                    self._cancel_locked(context)
                    return
                final_snapshot = self._next_transcript_snapshot(
                    context,
                    final_text,
                    update_kind="recognition_final",
                )
                if final_snapshot is None:
                    self._fail_locked(
                        context,
                        VoiceFailure(
                            VoiceFailureCode.INTERNAL_ERROR,
                            "Final transcript snapshot could not be created",
                        ),
                    )
                    return
                self._publish(
                    context,
                    lambda metadata: RecognitionFinal(
                        metadata=metadata,
                        snapshot=final_snapshot,
                    ),
                )
            if self._should_cancel(context):
                self._cancel_locked(context)
                return
            cleanup_errors = self._close_resources(context, cancel=False)
            if cleanup_errors:
                self._publish_terminal(
                    context,
                    status=VoiceTerminalStatus.FAILED,
                    failure=VoiceFailure(
                        VoiceFailureCode.RESOURCE_CLEANUP_FAILED,
                        "Voice resources did not close cleanly",
                        retryable=False,
                    ),
                    release_context=False,
                )
                return
            self._publish_terminal(
                context,
                status=(
                    VoiceTerminalStatus.COMPLETED
                    if final_text
                    else VoiceTerminalStatus.COMPLETED_EMPTY
                ),
                final_text=final_text,
            )

    def _cancel_context(self, context: _SessionContext) -> None:
        with context.lifecycle_lock:
            self._cancel_locked(context)

    def _cancel_locked(self, context: _SessionContext) -> None:
        cleanup_errors = self._close_resources(context, cancel=True)
        if cleanup_errors:
            self._publish_terminal(
                context,
                status=VoiceTerminalStatus.FAILED,
                failure=VoiceFailure(
                    VoiceFailureCode.RESOURCE_CLEANUP_FAILED,
                    "Voice resources did not close cleanly during cancellation",
                    retryable=False,
                ),
                release_context=False,
            )
            return
        self._publish_terminal(
            context,
            status=VoiceTerminalStatus.CANCELLED,
        )

    def _schedule_failure(
        self,
        context: _SessionContext,
        failure: VoiceFailure,
    ) -> None:
        with context.data_lock:
            if (
                context.state.is_terminal
                or context.terminal_started
                or context.failure_started
                or context.cancel_requested
            ):
                return
            context.failure_started = True
        try:
            self._executor.submit(self._fail_context, context, failure)
        except Exception:
            with context.lifecycle_lock:
                self._fail_locked(context, failure)

    def _fail_context(
        self,
        context: _SessionContext,
        failure: VoiceFailure,
    ) -> None:
        with context.lifecycle_lock:
            if self._should_cancel(context):
                self._cancel_locked(context)
                return
            self._fail_locked(context, failure)

    def _fail_locked(
        self,
        context: _SessionContext,
        failure: VoiceFailure,
    ) -> None:
        with context.data_lock:
            context.failure_started = True
        cleanup_errors = self._close_resources(context, cancel=True)
        if cleanup_errors:
            failure = VoiceFailure(
                VoiceFailureCode.RESOURCE_CLEANUP_FAILED,
                (
                    f"{failure.message}; voice resources did not close cleanly"
                ),
                retryable=False,
            )
        self._publish_terminal(
            context,
            status=VoiceTerminalStatus.FAILED,
            failure=failure,
            release_context=not cleanup_errors,
        )

    def _close_resources(
        self,
        context: _SessionContext,
        *,
        cancel: bool,
    ) -> list[Exception]:
        with context.data_lock:
            if context.resources_closed:
                return []
            capture = context.capture
            provider = context.provider
            batch_audio = context.batch_audio
            context.batch_bytes = 0
            context.transcript_stable_prefix = ""
        close_errors: list[Exception] = []

        def close_resource(name: str, resource) -> bool:
            if resource is None:
                return True
            if cancel:
                cancel_resource = getattr(resource, "cancel", None)
                if callable(cancel_resource):
                    try:
                        cancel_resource()
                    except Exception as exc:
                        logger.warning(
                            (
                                "Voice resource cancellation failed: "
                                "session_id=%s resource=%s error=%s"
                            ),
                            context.handle.session_id,
                            name,
                            type(exc).__name__,
                        )
            try:
                resource.close()
            except Exception as exc:
                close_errors.append(exc)
                return False
            return True

        capture_closed = close_resource("capture", capture)
        provider_closed = close_resource("provider", provider)
        batch_audio_closed = close_resource("batch_audio", batch_audio)
        with context.data_lock:
            if capture_closed and context.capture is capture:
                context.capture = None
            if provider_closed and context.provider is provider:
                context.provider = None
            if batch_audio_closed and context.batch_audio is batch_audio:
                context.batch_audio = None
            context.resources_closed = (
                context.capture is None
                and context.provider is None
                and context.batch_audio is None
            )
        for error in close_errors:
            logger.warning(
                "Voice resource cleanup failed: session_id=%s error=%s",
                context.handle.session_id,
                type(error).__name__,
            )
        return close_errors

    def _on_audio(self, context: _SessionContext, payload: bytes) -> None:
        if not payload:
            return
        if not self._is_current(context):
            self._diagnose_rejected_callback(
                context,
                phase="audio",
                current=False,
            )
            return
        try:
            payload = bytes(payload)
            frame_size = context.request.audio_format.frame_size_bytes
            if len(payload) % frame_size:
                raise ValueError("Capture returned a non-aligned PCM frame")
            rejected_state = False
            publish_audio_level = False
            provider = None
            is_batch = False
            with context.data_lock:
                if context.input_paused:
                    return
                accepts_starting_audio = (
                    context.state is VoiceSessionState.STARTING
                    and context.capture is not None
                )
                if (
                    context.cancel_requested
                    or context.failure_started
                    or context.terminal_started
                    or (
                        context.state
                        not in {
                            VoiceSessionState.LISTENING,
                            VoiceSessionState.FINISHING,
                        }
                        and not accepts_starting_audio
                    )
                ):
                    rejected_state = True
                else:
                    frame_count = len(payload) // frame_size
                    new_audio_bytes = (
                        context.audio_offset_frames + frame_count
                    ) * frame_size
                    if new_audio_bytes > context.request.max_audio_bytes:
                        raise BufferError(
                            "Configured voice audio limit was reached"
                        )
                    frame = AudioFrame(
                        session_id=context.handle.session_id,
                        sequence=context.audio_sequence,
                        offset_frames=context.audio_offset_frames,
                        payload=payload,
                        audio_format=context.request.audio_format,
                    )
                    context.audio_sequence += 1
                    context.audio_offset_frames += frame.frame_count
                    now = float(self._clock())
                    previous_level_at = context.last_audio_level_event_at
                    if (
                        previous_level_at is None
                        or now - previous_level_at
                        >= _AUDIO_LEVEL_EVENT_MIN_INTERVAL_SECONDS
                    ):
                        context.last_audio_level_event_at = now
                        publish_audio_level = True
                    is_batch = context.request.mode is VoiceSessionMode.BATCH
                    if is_batch:
                        new_size = context.batch_bytes + len(payload)
                        if context.batch_audio is None:
                            spool_directory = self._batch_spool_directory
                            if spool_directory is not None:
                                spool_directory.mkdir(
                                    parents=True,
                                    exist_ok=True,
                                )
                            context.batch_audio = tempfile.SpooledTemporaryFile(
                                max_size=self._batch_memory_limit_bytes,
                                mode="w+b",
                                dir=spool_directory,
                            )
                        context.batch_audio.write(payload)
                        context.batch_bytes = new_size
                    else:
                        provider = context.provider
            if rejected_state:
                self._diagnose_rejected_callback(
                    context,
                    phase="audio",
                    current=True,
                )
                return
            if publish_audio_level:
                rms, peak, waveform = _pcm16_audio_level(payload)
                self._publish(
                    context,
                    lambda metadata: AudioLevel(
                        metadata=metadata,
                        rms=rms,
                        peak=peak,
                        waveform=waveform,
                    ),
                )
            if is_batch:
                return
            if provider is None:
                raise RuntimeError("Live provider session is missing")
            provider.submit_audio(frame)
        except BufferError:
            self._schedule_failure(
                context,
                VoiceFailure(
                    VoiceFailureCode.AUDIO_BUFFER_LIMIT,
                    "Voice recording reached its configured audio buffer limit",
                ),
            )
        except Exception as exc:
            self._schedule_failure(
                context,
                VoiceFailure(
                    VoiceFailureCode.CAPTURE_FAILED,
                    f"Audio pipeline failed: {exc}",
                    retryable=True,
                ),
            )

    def _on_partial(self, context: _SessionContext, text: str) -> None:
        normalized = str(text or "").strip()
        if not normalized or not self._accepts_transcript_event(
            context,
            phase="partial",
        ):
            return
        now = float(self._clock())
        with context.data_lock:
            previous = context.last_partial_event_at
            minimum_interval = (
                context.request.partial_event_min_interval_seconds
            )
            if previous is not None and now - previous < minimum_interval:
                return
            context.last_partial_event_at = now
        snapshot = self._next_transcript_snapshot(
            context,
            normalized,
            update_kind="partial",
        )
        if snapshot is None:
            return
        self._publish(
            context,
            lambda metadata: PartialTranscript(
                metadata=metadata,
                snapshot=snapshot,
            ),
        )

    def _on_stable(self, context: _SessionContext, text: str) -> None:
        normalized = str(text or "").strip()
        if not normalized or not self._accepts_transcript_event(
            context,
            phase="stable",
        ):
            return
        snapshot = self._next_transcript_snapshot(
            context,
            normalized,
            update_kind="stable",
        )
        if snapshot is None:
            return
        self._publish(
            context,
            lambda metadata: StableTranscript(
                metadata=metadata,
                snapshot=snapshot,
            ),
        )

    def _on_segment_final(self, context: _SessionContext, text: str) -> None:
        normalized = str(text or "").strip()
        if not normalized or not self._accepts_transcript_event(
            context,
            phase="segment_final",
        ):
            return
        snapshot = self._next_transcript_snapshot(
            context,
            normalized,
            update_kind="segment_final",
        )
        if snapshot is None:
            return
        self._publish(
            context,
            lambda metadata: SegmentFinal(
                metadata=metadata,
                snapshot=snapshot,
            ),
        )

    def _next_transcript_snapshot(
        self,
        context: _SessionContext,
        text: str,
        *,
        update_kind: str,
    ) -> TranscriptSnapshot | None:
        normalized = str(text or "").strip()
        if not normalized:
            return None
        overflow = False
        with context.data_lock:
            if update_kind != "recognition_final" and (
                context.state.is_terminal
                or context.terminal_started
                or context.cancel_requested
                or context.state
                not in {
                    VoiceSessionState.LISTENING,
                    VoiceSessionState.FINISHING,
                    VoiceSessionState.DRAINING,
                }
            ):
                return None

            revision = context.transcript_revision + 1
            segment_id = (
                f"{context.handle.session_id}:final"
                if update_kind == "recognition_final"
                else (
                    f"{context.handle.session_id}:"
                    f"{context.transcript_segment_index}"
                )
            )
            stable_prefix = context.transcript_stable_prefix
            unstable_suffix = normalized
            delta_is_stable = update_kind != "partial"
            if update_kind == "segment_final":
                stable_prefix = _join_transcript_text(
                    stable_prefix,
                    normalized,
                )
                unstable_suffix = ""
            elif update_kind == "recognition_final":
                stable_prefix = normalized
                unstable_suffix = ""

            snapshot = TranscriptSnapshot(
                revision=revision,
                segment_id=segment_id,
                stable_prefix=stable_prefix,
                unstable_suffix=unstable_suffix,
                delta_text=normalized,
                delta_is_stable=delta_is_stable,
            )
            if len(snapshot.text) > context.request.max_transcript_chars:
                overflow = True
            else:
                context.transcript_revision = revision
                if update_kind == "segment_final":
                    context.transcript_stable_prefix = stable_prefix
                    context.transcript_segment_index += 1
                elif update_kind == "recognition_final":
                    context.transcript_stable_prefix = stable_prefix

        if overflow:
            self._schedule_failure(
                context,
                VoiceFailure(
                    VoiceFailureCode.TRANSCRIPT_LIMIT,
                    "Voice transcript reached its configured size limit",
                ),
            )
            return None
        return snapshot

    def _on_runtime_error(
        self,
        context: _SessionContext,
        error: Exception | str,
    ) -> None:
        if not self._accepts_error_callback(
            context,
            phase="provider_error",
        ):
            return
        message = str(error or "Unknown provider error").strip()
        self._schedule_failure(
            context,
            VoiceFailure(
                VoiceFailureCode.RECOGNITION_FAILED,
                f"Voice provider failed: {message}",
                retryable=True,
            ),
        )

    def _on_capture_error(
        self,
        context: _SessionContext,
        error: Exception | str,
    ) -> None:
        if not self._accepts_error_callback(
            context,
            phase="capture_error",
        ):
            return
        message = str(error or "Unknown capture error").strip()
        self._schedule_failure(
            context,
            VoiceFailure(
                VoiceFailureCode.CAPTURE_FAILED,
                f"Microphone capture failed: {message}",
                retryable=True,
            ),
        )

    def _accepts_transcript_event(
        self,
        context: _SessionContext,
        *,
        phase: str,
    ) -> bool:
        current = self._is_current(context)
        if not current:
            self._diagnose_rejected_callback(
                context,
                phase=phase,
                current=False,
            )
            return False
        with context.data_lock:
            accepted = (
                not context.terminal_started
                and not context.cancel_requested
                and context.state
                in {
                    VoiceSessionState.LISTENING,
                    VoiceSessionState.FINISHING,
                    VoiceSessionState.DRAINING,
                }
            )
        if not accepted:
            self._diagnose_rejected_callback(
                context,
                phase=phase,
                current=True,
            )
        return accepted

    def _accepts_error_callback(
        self,
        context: _SessionContext,
        *,
        phase: str,
    ) -> bool:
        current = self._is_current(context)
        if not current:
            self._diagnose_rejected_callback(
                context,
                phase=phase,
                current=False,
            )
            return False
        with context.data_lock:
            accepted = (
                not context.terminal_started
                and not context.cancel_requested
                and not context.failure_started
                and context.state
                in {
                    VoiceSessionState.STARTING,
                    VoiceSessionState.LISTENING,
                    VoiceSessionState.FINISHING,
                    VoiceSessionState.DRAINING,
                }
            )
        if not accepted:
            self._diagnose_rejected_callback(
                context,
                phase=phase,
                current=True,
            )
        return accepted

    def _diagnose_rejected_callback(
        self,
        context: _SessionContext,
        *,
        phase: str,
        current: bool,
    ) -> None:
        code = (
            "out_of_state_callback_ignored"
            if current
            else "stale_callback_ignored"
        )
        phase = str(phase or "").strip().lower()
        key = (code, phase)
        with context.data_lock:
            if key in context.diagnostics_emitted:
                return
            context.diagnostics_emitted.add(key)
            state = context.state
        try:
            occurred_at = float(self._clock())
        except Exception:
            occurred_at = 0.0
        notice = DiagnosticNotice(
            code=code,
            session_id=context.handle.session_id,
            provider_id=context.request.provider_id,
            mode=context.request.mode,
            state=state,
            phase=phase,
            occurred_at=occurred_at,
        )
        sink = self._diagnostic_sink
        if sink is None:
            logger.debug(
                (
                    "Voice diagnostic: code=%s session_id=%s provider=%s "
                    "mode=%s state=%s phase=%s"
                ),
                notice.code,
                notice.session_id,
                notice.provider_id,
                notice.mode.value,
                notice.state.value,
                notice.phase,
            )
            return
        try:
            sink.emit(notice)
        except Exception as exc:
            logger.warning(
                "Voice diagnostic sink failed: sink=%s code=%s error_type=%s",
                type(sink).__name__,
                notice.code,
                type(exc).__name__,
            )

    def _transition(
        self,
        context: _SessionContext,
        state: VoiceSessionState,
    ) -> None:
        with context.data_lock:
            if context.terminal_started or context.state.is_terminal:
                return
            if context.state is state:
                return
            context.state = state
        self._publish(
            context,
            lambda metadata: SessionStateChanged(
                metadata=metadata,
                state=state,
            ),
        )

    def _enter_listening(self, context: _SessionContext) -> bool:
        """Publish Listening and Ready as one ordered readiness boundary."""

        with context.event_lock:
            with context.data_lock:
                if (
                    context.terminal_started
                    or context.state.is_terminal
                    or context.cancel_requested
                    or context.failure_started
                ):
                    return False
                context.state = VoiceSessionState.LISTENING
            self._publish(
                context,
                lambda metadata: SessionStateChanged(
                    metadata=metadata,
                    state=VoiceSessionState.LISTENING,
                ),
            )
            return self._publish_ready(context)

    def _publish_ready(self, context: _SessionContext) -> bool:
        with context.event_lock:
            with context.data_lock:
                if (
                    context.terminal_started
                    or context.state is not VoiceSessionState.LISTENING
                    or context.cancel_requested
                    or context.failure_started
                ):
                    return False
                context.ready_published = True
            self._publish(
                context,
                lambda metadata: SessionReady(
                    metadata=metadata,
                    audio_format=context.request.audio_format,
                ),
            )
            return True

    def _publish_terminal(
        self,
        context: _SessionContext,
        *,
        status: VoiceTerminalStatus,
        final_text: str = "",
        failure: VoiceFailure | None = None,
        release_context: bool = True,
    ) -> None:
        with context.data_lock:
            if context.terminal_started:
                return
            if (
                status
                in {
                    VoiceTerminalStatus.COMPLETED,
                    VoiceTerminalStatus.COMPLETED_EMPTY,
                }
                and context.cancel_requested
            ):
                status = VoiceTerminalStatus.CANCELLED
                final_text = ""
                failure = None
            context.terminal_started = True
            context.state = _terminal_state(status)
            audio_seconds = (
                context.audio_offset_frames / context.request.audio_format.sample_rate_hz
            )
        if release_context:
            self._release_context(context)
        self._publish(
            context,
            lambda metadata: SessionTerminal(
                metadata=metadata,
                status=status,
                final_text=str(final_text or "").strip(),
                failure=failure,
                audio_seconds=audio_seconds,
            ),
        )

    def _publish(
        self,
        context: _SessionContext,
        factory: Callable[[VoiceEventMetadata], VoiceSessionEvent],
    ) -> None:
        with context.event_lock:
            with context.data_lock:
                sequence = context.event_sequence
                context.event_sequence += 1
            metadata = VoiceEventMetadata(
                session_id=context.handle.session_id,
                consumer_request_id=context.request.consumer_request_id,
                sequence=sequence,
                occurred_at=float(self._clock()),
                provider_id=context.request.provider_id,
                mode=context.request.mode,
            )
            context.handle._publish(factory(metadata))

    def _release_context(self, context: _SessionContext) -> None:
        self._lease.release(context.handle.session_id)
        with self._lock:
            if self._active is context:
                self._active = None

    def _get_active(self, session_id: str) -> _SessionContext | None:
        with self._lock:
            context = self._active
            if context is None or context.handle.session_id != session_id:
                return None
            return context

    def _is_current(self, context: _SessionContext) -> bool:
        with self._lock:
            return self._active is context

    @staticmethod
    def _should_cancel(context: _SessionContext) -> bool:
        with context.data_lock:
            return context.cancel_requested or context.terminal_started

    @staticmethod
    def _has_pending_failure(context: _SessionContext) -> bool:
        with context.data_lock:
            return context.failure_started and not context.terminal_started


def _pcm16_audio_level(
    payload: bytes,
) -> tuple[float, float, tuple[float, ...]]:
    """Return normalized metrics and a bounded PCM16 waveform preview."""

    samples = array("h")
    samples.frombytes(payload)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0.0, 0.0, ()
    peak = min(1.0, max(abs(sample) for sample in samples) / 32768.0)
    mean_square = math.fsum(
        float(sample) * float(sample) for sample in samples
    ) / len(samples)
    rms = min(peak, math.sqrt(mean_square) / 32768.0)
    step = max(1, math.ceil(len(samples) / 400))
    waveform = tuple(
        sample / 32768.0
        for sample in samples[::step]
    )
    return rms, peak, waveform


def _join_transcript_text(stable_prefix: str, suffix: str) -> str:
    return " ".join(
        part
        for part in (
            str(stable_prefix or "").strip(),
            str(suffix or "").strip(),
        )
        if part
    )


def _terminal_state(status: VoiceTerminalStatus) -> VoiceSessionState:
    return {
        VoiceTerminalStatus.COMPLETED: VoiceSessionState.COMPLETED,
        VoiceTerminalStatus.COMPLETED_EMPTY: VoiceSessionState.COMPLETED_EMPTY,
        VoiceTerminalStatus.CANCELLED: VoiceSessionState.CANCELLED,
        VoiceTerminalStatus.FAILED: VoiceSessionState.FAILED,
    }[status]


__all__ = [
    "MicrophoneLeaseManager",
    "VoiceSessionHandle",
    "VoiceSessionService",
    "VoiceSessionSubscription",
]
