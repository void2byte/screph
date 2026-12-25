"""Qt-free contracts shared by inspection plugins and the Evidence Console."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class InspectionCapability(StrEnum):
    PIXEL_SAMPLE = "pixel_sample"
    HISTOGRAM = "histogram"
    CLIPPING = "clipping"
    COMPARISON = "comparison"
    PROVENANCE = "provenance"
    REGISTRATION = "registration"
    STABILIZATION = "stabilization"
    COMPONENTS = "components"


class InspectionSampleLevel(StrEnum):
    RAW = "raw"
    MATERIAL = "material"
    DISPLAY = "display"


@dataclass(frozen=True, slots=True)
class InspectionPluginDescriptor:
    plugin_id: str
    label: str
    capabilities: tuple[InspectionCapability, ...]
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class InspectionRequest:
    presentation_id: str
    source_revision: int
    context_revision: int
    levels: tuple[InspectionSampleLevel, ...] = tuple(InspectionSampleLevel)
    point: tuple[int, int] | None = None
    peer_presentation_id: str = ""


@dataclass(frozen=True, slots=True)
class InspectionReport:
    plugin_id: str
    presentation_id: str
    summary: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: tuple[Mapping[str, Any], ...] = ()
    provenance: Mapping[str, Any] = field(default_factory=dict)
    samples: Mapping[str, Any] = field(default_factory=dict)
    histograms: Mapping[str, Any] = field(default_factory=dict)
    clipped: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id, "presentation_id": self.presentation_id,
            "summary": dict(self.summary), "diagnostics": [dict(item) for item in self.diagnostics],
            "provenance": dict(self.provenance), "samples": dict(self.samples),
            "histograms": dict(self.histograms), "clipped": dict(self.clipped),
        }
