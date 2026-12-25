from __future__ import annotations

from dataclasses import dataclass

from .domain.inputs import IndustrialFrameInput, IndustrialInputBundle


INDUSTRIAL_RUNTIME_RESOURCES_KEY = "_industrial_runtime_resources"
INDUSTRIAL_REGISTRATION_MATERIAL_KEY = "_industrial_registration_material"
INDUSTRIAL_COMPONENT_MATERIAL_KEY = "_industrial_component_evidence_material"


@dataclass(frozen=True)
class IndustrialRuntimeResources:
    frames: tuple[IndustrialFrameInput, ...]

    @classmethod
    def from_bundle(
        cls,
        bundle: IndustrialInputBundle,
    ) -> "IndustrialRuntimeResources":
        return cls(frames=tuple(bundle.frames))

    def get(self, source_ref: str) -> IndustrialFrameInput | None:
        normalized_ref = str(source_ref or "").strip()
        return next(
            (
                frame
                for frame in self.frames
                if frame.source_ref == normalized_ref
            ),
            None,
        )


def runtime_resources_from_state(
    state: dict,
) -> IndustrialRuntimeResources | None:
    data = dict(state.get("data", {}) or {})
    resources = data.get(INDUSTRIAL_RUNTIME_RESOURCES_KEY)
    if isinstance(resources, IndustrialRuntimeResources):
        return resources
    return None


def strip_runtime_resources(data: dict) -> dict:
    cleaned = dict(data or {})
    cleaned.pop(INDUSTRIAL_RUNTIME_RESOURCES_KEY, None)
    cleaned.pop(INDUSTRIAL_REGISTRATION_MATERIAL_KEY, None)
    cleaned.pop(INDUSTRIAL_COMPONENT_MATERIAL_KEY, None)
    # Exact sink pixels belong to the live CVFrame. Industrial evidence has
    # separate material/artifact ownership; these arrays are not run metadata.
    cleaned.pop("compiled_result_values", None)
    return cleaned
