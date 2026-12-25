from pathlib import Path

from screen_selector.cv.inspection import (
    InspectionCapability, InspectionPluginDescriptor, InspectionPluginRegistry,
    InspectionRequest,
)
from screen_selector.cv.inspection.adapters import (
    canvas_presentation_evidence_descriptor,
)


def test_registry_is_capability_driven_and_contracts_are_qt_free():
    registry = InspectionPluginRegistry()
    descriptor = InspectionPluginDescriptor("fixture", "Fixture", (InspectionCapability.HISTOGRAM,))
    registry.register(descriptor, lambda request: request.presentation_id)
    request = InspectionRequest("p", 1, 2)
    assert registry.inspect("fixture", request) == "p"
    assert registry.descriptors(InspectionCapability.HISTOGRAM) == (descriptor,)
    source = Path("screen_selector/cv/inspection/contracts.py").read_text(encoding="utf-8")
    assert "PySide6" not in source


def test_generic_canvas_adapter_does_not_claim_specialized_evidence():
    capabilities = set(canvas_presentation_evidence_descriptor().capabilities)

    assert InspectionCapability.PIXEL_SAMPLE in capabilities
    assert InspectionCapability.HISTOGRAM in capabilities
    assert InspectionCapability.COMPONENTS not in capabilities
    assert InspectionCapability.REGISTRATION not in capabilities
    assert InspectionCapability.STABILIZATION not in capabilities
