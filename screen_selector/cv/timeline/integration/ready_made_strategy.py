from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec


@dataclass(frozen=True, slots=True)
class TimelineReadyMadeCapabilities:
    pyqtgraph_available: bool
    opentimelineio_available: bool


@dataclass(frozen=True, slots=True)
class TimelineReadyMadeStrategy:
    capabilities: TimelineReadyMadeCapabilities
    selection_region_backend: str
    interchange_backend: str
    external_annotation_bridge: str
    timeline_ui_strategy: str


def detect_timeline_ready_made_capabilities() -> TimelineReadyMadeCapabilities:
    return TimelineReadyMadeCapabilities(
        pyqtgraph_available=find_spec("pyqtgraph") is not None,
        opentimelineio_available=find_spec("opentimelineio") is not None,
    )


def build_default_timeline_ready_made_strategy() -> TimelineReadyMadeStrategy:
    capabilities = detect_timeline_ready_made_capabilities()
    return TimelineReadyMadeStrategy(
        capabilities=capabilities,
        selection_region_backend="pyqtgraph",
        interchange_backend=(
            "opentimelineio"
            if capabilities.opentimelineio_available
            else "custom_manifest"
        ),
        external_annotation_bridge="adapters_only",
        timeline_ui_strategy="custom_ui",
    )
