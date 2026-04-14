from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..settings import TimelineModuleSettings
from ..state import TimelineRuntimeState


@dataclass(slots=True)
class TimelinePluginEvent:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class TimelinePluginContext:
    host_widget: object | None = None
    metrics_source: object | None = None
    settings: TimelineModuleSettings | None = None
    runtime_state: TimelineRuntimeState = field(default_factory=TimelineRuntimeState)
