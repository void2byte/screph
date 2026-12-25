"""Qt-free ownership of Canvas presentation descriptors and assignments."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationSpec,
)


class CanvasPresentationStateStore:
    """Keep registry membership separate from evaluation and publication."""

    def __init__(self) -> None:
        self._specs: dict[str, CanvasPresentationSpec] = {}
        self._assignments: dict[str, str] = {}

    def specs(self) -> tuple[CanvasPresentationSpec, ...]:
        return tuple(self._specs.values())

    def spec_mapping(self) -> Mapping[str, CanvasPresentationSpec]:
        return MappingProxyType(self._specs)

    def spec(self, presentation_id: str) -> CanvasPresentationSpec | None:
        return self._specs.get(str(presentation_id or ""))

    def require_spec(self, presentation_id: str) -> CanvasPresentationSpec:
        return self._specs[str(presentation_id or "")]

    def register(self, spec: CanvasPresentationSpec) -> CanvasPresentationSpec:
        if not isinstance(spec, CanvasPresentationSpec):
            raise TypeError("Canvas descriptor store requires CanvasPresentationSpec")
        if spec.presentation_id in self._specs:
            raise ValueError(
                f"Presentation id is already registered: {spec.presentation_id}"
            )
        self._specs[spec.presentation_id] = spec
        return spec

    def update(self, spec: CanvasPresentationSpec) -> CanvasPresentationSpec:
        if not isinstance(spec, CanvasPresentationSpec):
            raise TypeError("Canvas descriptor store requires CanvasPresentationSpec")
        if spec.presentation_id not in self._specs:
            raise KeyError(spec.presentation_id)
        self._specs[spec.presentation_id] = spec
        return spec

    def remove(self, presentation_id: str) -> CanvasPresentationSpec | None:
        return self._specs.pop(str(presentation_id or ""), None)

    def assignment(self, pane_id: str) -> str:
        return self._assignments.get(str(pane_id or ""), "")

    def assignments(self) -> Mapping[str, str]:
        return MappingProxyType(self._assignments)

    def assign(self, pane_id: str, presentation_id: str) -> None:
        normalized_pane = str(pane_id or "")
        normalized_presentation = str(presentation_id or "")
        if not normalized_pane or normalized_presentation not in self._specs:
            raise KeyError((normalized_pane, normalized_presentation))
        self._assignments[normalized_pane] = normalized_presentation

    def remove_assignment(self, pane_id: str) -> str:
        return self._assignments.pop(str(pane_id or ""), "")

    def assigned_panes(self, presentation_id: str) -> tuple[str, ...]:
        normalized = str(presentation_id or "")
        return tuple(
            pane_id
            for pane_id, assigned in self._assignments.items()
            if assigned == normalized
        )


__all__ = ["CanvasPresentationStateStore"]
