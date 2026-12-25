"""Passive signal bridge for agent event ingestion."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .event_normalizer import AgentEvent, normalize_event

logger = logging.getLogger(__name__)

PayloadBuilder = Callable[..., Mapping[str, Any] | None]
EventSink = Callable[[AgentEvent], None]
EventFilter = Callable[[AgentEvent], bool]


@dataclass(frozen=True)
class AgentSignalBinding:
    binding_id: str
    source_name: str
    signal_name: str
    event_kind: str


@dataclass
class AgentSignalBridge:
    """Connect app signals to normalized agent events.

    The bridge is deliberately passive: it stores lightweight event payloads,
    calls optional sinks, and never lets agent-side failures escape back to
    the source signal.
    """

    max_events: int = 200
    max_errors: int = 100
    event_filter: EventFilter | None = None
    sources: dict[str, Any] = field(default_factory=dict)
    _bindings: dict[str, tuple[Any, Callable[..., None], AgentSignalBinding]] = (
        field(default_factory=dict, init=False)
    )
    _events: deque[AgentEvent] = field(default_factory=deque, init=False)
    _errors: deque[dict[str, Any]] = field(default_factory=deque, init=False)
    _sinks: list[EventSink] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.max_events = max(1, int(self.max_events or 1))
        self.max_errors = max(1, int(self.max_errors or 1))
        self._events = deque(maxlen=self.max_events)
        self._errors = deque(maxlen=self.max_errors)

    def attach_source(self, name: str, source: Any) -> None:
        normalized = str(name or "").strip()
        if not normalized:
            raise ValueError("Agent signal source name must not be empty")
        if source is None:
            raise ValueError("Agent signal source must not be None")
        self.sources[normalized] = source

    def add_event_sink(self, sink: EventSink) -> None:
        if not callable(sink):
            raise TypeError("Agent event sink must be callable")
        if sink not in self._sinks:
            self._sinks.append(sink)

    def remove_event_sink(self, sink: EventSink) -> None:
        if sink in self._sinks:
            self._sinks.remove(sink)

    def bind_signal(
        self,
        *,
        source_name: str,
        signal_name: str,
        event_kind: str,
        payload_builder: PayloadBuilder | None = None,
        subject: str = "",
        project_ref: str = "",
        ui_ref: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> AgentSignalBinding:
        source_key = str(source_name or "").strip()
        signal_key = str(signal_name or "").strip()
        if source_key not in self.sources:
            raise KeyError(f"Agent signal source is not attached: {source_key}")
        if not signal_key:
            raise ValueError("Agent signal name must not be empty")
        signal = getattr(self.sources[source_key], signal_key, None)
        connector = getattr(signal, "connect", None)
        if not callable(connector):
            raise TypeError(
                f"Agent signal source {source_key}.{signal_key} has no connect()"
            )
        binding = AgentSignalBinding(
            binding_id=f"{source_key}:{signal_key}:{event_kind}",
            source_name=source_key,
            signal_name=signal_key,
            event_kind=event_kind,
        )

        def _handler(*args: Any, **kwargs: Any) -> None:
            try:
                payload = _build_signal_payload(
                    payload_builder,
                    args=args,
                    kwargs=kwargs,
                )
                event = normalize_event(
                    event_kind,
                    source_key,
                    payload,
                    subject=subject,
                    project_ref=project_ref,
                    ui_ref=ui_ref,
                    metadata={
                        **dict(metadata or {}),
                        "signal_name": signal_key,
                        "binding_id": binding.binding_id,
                    },
                )
                self.publish(event)
            except Exception as exc:
                self._record_error(
                    code="agent.signal_handler_failed",
                    message=str(exc),
                    binding=binding,
                )

        connector(_handler)
        self._bindings[binding.binding_id] = (signal, _handler, binding)
        return binding

    def publish(self, event: AgentEvent) -> None:
        if self.event_filter is not None and not self.event_filter(event):
            return
        self._events.append(event)
        for sink in tuple(self._sinks):
            try:
                sink(event)
            except Exception as exc:
                self._record_error(
                    code="agent.signal_sink_failed",
                    message=str(exc),
                    event=event,
                )

    def events(self, *, limit: int | None = None) -> tuple[AgentEvent, ...]:
        items = tuple(self._events)
        if limit is None:
            return items
        return items[-max(0, int(limit)) :]

    def errors(self, *, limit: int | None = None) -> tuple[dict[str, Any], ...]:
        items = tuple(self._errors)
        if limit is None:
            return items
        return items[-max(0, int(limit)) :]

    def disconnect_all(self) -> None:
        for signal, handler, binding in tuple(self._bindings.values()):
            disconnect = getattr(signal, "disconnect", None)
            if not callable(disconnect):
                continue
            try:
                disconnect(handler)
            except Exception as exc:
                self._record_error(
                    code="agent.signal_disconnect_failed",
                    message=str(exc),
                    binding=binding,
                )
        self._bindings.clear()

    def _record_error(
        self,
        *,
        code: str,
        message: str,
        binding: AgentSignalBinding | None = None,
        event: AgentEvent | None = None,
    ) -> None:
        payload = {
            "code": code,
            "message": message,
            "binding_id": binding.binding_id if binding else "",
            "source": binding.source_name if binding else getattr(event, "source", ""),
            "event_kind": binding.event_kind if binding else getattr(event, "kind", ""),
        }
        self._errors.append(payload)
        logger.exception("%s: %s", code, message)


def _build_signal_payload(
    payload_builder: PayloadBuilder | None,
    *,
    args: tuple[Any, ...],
    kwargs: Mapping[str, Any],
) -> Mapping[str, Any]:
    if payload_builder is None:
        return {
            "args": [_safe_signal_value(value) for value in args],
            "kwargs": {
                str(key): _safe_signal_value(value)
                for key, value in dict(kwargs or {}).items()
            },
        }
    payload = payload_builder(*args, **dict(kwargs or {}))
    if payload is None:
        return {}
    if not isinstance(payload, Mapping):
        raise TypeError("Agent signal payload_builder must return a mapping")
    return dict(payload)


def _safe_signal_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_signal_value(item) for item in value[:20]]
    if isinstance(value, Mapping):
        return {
            str(key): _safe_signal_value(item)
            for key, item in list(value.items())[:50]
        }
    return repr(value)
