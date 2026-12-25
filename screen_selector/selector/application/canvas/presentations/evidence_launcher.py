"""Atomic evidence-session publication into the Canvas workspace."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationSpec,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasOperationRejected,
    CanvasOperationResult,
)


def open_canvas_evidence_comparison(
    *,
    specs: Sequence[CanvasPresentationSpec],
    materials: Mapping[str, CanvasArtifactMaterial],
    presentation_ids: Sequence[str],
    presentation_controller: Any,
    open_canvas_comparison: Any,
    layout: str,
    evidence_plugin_id: str,
) -> tuple[str, ...]:
    """Publish materials, descriptors and assignments as one operation.

    A compatibility path remains for embedding hosts that do not advertise the
    atomic comparison contract. The application-owned service always uses the
    transactional path.
    """

    if not callable(open_canvas_comparison):
        raise TypeError("open_canvas_comparison must be callable")
    ordered_specs = tuple(specs)
    selected_ids = tuple(str(value or "") for value in presentation_ids)
    specs_by_id = {spec.presentation_id: spec for spec in ordered_specs}
    missing = tuple(
        presentation_id
        for presentation_id in selected_ids
        if presentation_id not in specs_by_id
    )
    if missing:
        raise KeyError(
            "Evidence session is missing selected presentations: " + ", ".join(missing)
        )
    selected_specs = tuple(specs_by_id[value] for value in selected_ids)
    if _supports_atomic_material_registration(open_canvas_comparison):
        return _opened_ids(
            open_canvas_comparison(
                selected_specs,
                layout=layout,
                evidence_plugin_id=evidence_plugin_id,
                artifact_materials=materials,
                registry_presentations=ordered_specs,
                replace_existing=True,
            )
        )

    for artifact_ref, material in materials.items():
        presentation_controller.register_artifact_material(artifact_ref, material)
    for spec in ordered_specs:
        existing = presentation_controller.spec(spec.presentation_id)
        if existing is None:
            presentation_controller.register(spec)
        elif existing.descriptor_hash != spec.descriptor_hash:
            presentation_controller.update(spec)
    selected = tuple(
        presentation_controller.spec(presentation_id)
        for presentation_id in selected_ids
    )
    return _opened_ids(
        open_canvas_comparison(
            tuple(spec for spec in selected if spec is not None),
            layout=layout,
            evidence_plugin_id=evidence_plugin_id,
        )
    )


def _opened_ids(outcome: Any) -> tuple[str, ...]:
    if isinstance(outcome, CanvasOperationResult):
        if not outcome.ok:
            raise CanvasOperationRejected(outcome.primary_issue)
        return tuple(outcome.value or ())
    return tuple(outcome or ())


def _supports_atomic_material_registration(callback: Any) -> bool:
    owner = getattr(callback, "__self__", None)
    return bool(
        getattr(callback, "supports_atomic_artifact_materials", False)
        or getattr(owner, "supports_atomic_artifact_materials", False)
    )


__all__ = ["open_canvas_evidence_comparison"]
