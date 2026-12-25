"""Typed, viewport-free inspection contracts for canvas evidence."""

from .contracts import (
    InspectionCapability,
    InspectionPluginDescriptor,
    InspectionReport,
    InspectionRequest,
    InspectionSampleLevel,
)
from .registry import InspectionPluginRegistry
from .registration import (
    REGISTRATION_EVIDENCE_PLUGIN_ID,
    RegistrationEvidenceInspector,
    registration_evidence_descriptor,
)
from .stabilization import (
    STABILIZATION_EVIDENCE_PLUGIN_ID,
    StabilizationEvidenceInspector,
    stabilization_evidence_descriptor,
)
from .components import (
    COMPONENT_EVIDENCE_PLUGIN_ID,
    COMPONENT_EVIDENCE_SCHEMA_VERSION,
    ComponentEvidenceInspector,
    ComponentEvidenceSelectionModel,
    component_evidence_descriptor,
    component_evidence_overlay,
)

__all__ = [
    "InspectionCapability", "InspectionPluginDescriptor", "InspectionReport",
    "InspectionRequest", "InspectionSampleLevel", "InspectionPluginRegistry",
    "REGISTRATION_EVIDENCE_PLUGIN_ID", "RegistrationEvidenceInspector",
    "registration_evidence_descriptor",
    "STABILIZATION_EVIDENCE_PLUGIN_ID", "StabilizationEvidenceInspector",
    "stabilization_evidence_descriptor",
    "COMPONENT_EVIDENCE_PLUGIN_ID", "COMPONENT_EVIDENCE_SCHEMA_VERSION",
    "ComponentEvidenceInspector", "ComponentEvidenceSelectionModel",
    "component_evidence_descriptor", "component_evidence_overlay",
]
