"""Pixel-free descriptor persistence and explicit source rebinding policies.

The registry, material store, signals and frame publication belong to the
controller. These policies return values and never publish partial state.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from screen_selector.selector.application.canvas.presentations.material_store import (
    CanvasMaterialRecord,
    CanvasMaterialRetention,
    presentation_persistence_policy,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationIssue,
    CanvasPresentationKind,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingIssue,
    PresentationProcessingState,
    PresentationProcessingStatus,
)


def _presentation_issue(issue: PresentationProcessingIssue) -> CanvasPresentationIssue:
    return CanvasPresentationIssue(
        code=issue.code, message=issue.message, severity=issue.severity
    )


def _restore_processing(
    spec: CanvasPresentationSpec,
    *,
    source_ref: str,
    source_revision: int,
    context_revision: int,
) -> CanvasPresentationSpec:
    state = PresentationProcessingState.from_dict(spec.processing or {})
    same_source = bool(source_ref and source_ref == spec.canonical_source_ref)
    issue = PresentationProcessingIssue(
        code=(
            "presentation_not_rendered"
            if same_source
            else "presentation_source_mismatch"
        ),
        message=(
            "Saved presentation parameters were restored; render explicitly."
            if same_source
            else "Saved presentation belongs to another canonical source."
        ),
        severity="warning" if same_source else "error",
    )
    return replace(
        spec,
        source_revision=source_revision if same_source else spec.source_revision,
        context_revision=context_revision if same_source else spec.context_revision,
        artifact_ref="",
        status=(
            CanvasPresentationStatus.READY
            if same_source
            else CanvasPresentationStatus.UNAVAILABLE
        ),
        issues=() if same_source else (_presentation_issue(issue),),
        processing=replace(
            state,
            status=(
                PresentationProcessingStatus.DIRTY
                if same_source
                else PresentationProcessingStatus.UNAVAILABLE
            ),
            state_revision=state.state_revision + 1,
            input_source_revision=(
                source_revision if same_source else state.input_source_revision
            ),
            input_context_revision=(
                context_revision if same_source else state.input_context_revision
            ),
            result_artifact_ref="",
            active_job_id="",
            issues=(issue,),
        ).to_dict(),
    )


def restore_descriptor(
    spec: CanvasPresentationSpec,
    *,
    source_ref: str,
    source_revision: int,
    context_revision: int,
    material_record: CanvasMaterialRecord | None,
    load_project_material: Callable[
        [CanvasPresentationSpec], tuple[CanvasMaterialRecord | None, str]
    ],
) -> CanvasPresentationSpec:
    """Restore parameters; require explicit recomputation of processed pixels."""
    if spec.kind is CanvasPresentationKind.PROCESSED_RASTER:
        return _restore_processing(
            spec,
            source_ref=source_ref,
            source_revision=source_revision,
            context_revision=context_revision,
        )
    if not source_ref:
        return spec
    if spec.canonical_source_ref and source_ref != spec.canonical_source_ref:
        return replace(
            spec,
            status=CanvasPresentationStatus.UNAVAILABLE,
            issues=(
                CanvasPresentationIssue(
                    code="presentation_source_mismatch",
                    message="Saved presentation belongs to another canonical source.",
                ),
            ),
        )
    if spec.kind in {
        CanvasPresentationKind.DISPLAY_TRANSFORM,
        CanvasPresentationKind.PAIR_COMPOSITE,
    }:
        return replace(
            spec,
            canonical_source_ref=source_ref,
            source_revision=source_revision,
            context_revision=context_revision,
            status=CanvasPresentationStatus.READY,
            issues=(),
        )

    policy = presentation_persistence_policy(spec, material_record=material_record)
    load_failure = ""
    if (
        material_record is None
        and policy.retention is CanvasMaterialRetention.PROJECT_ARTIFACT
    ):
        material_record, load_failure = load_project_material(spec)
    if material_record is not None:
        return spec
    code, message = {
        CanvasMaterialRetention.PROJECT_ARTIFACT: (
            "presentation_project_artifact_not_loaded",
            "The project artifact is not loaded; restore its durable payload before using this presentation.",
        ),
        CanvasMaterialRetention.REPRODUCIBLE: (
            "presentation_recompute_required",
            "Presentation material must be recomputed from its saved lineage.",
        ),
        CanvasMaterialRetention.SESSION: (
            "presentation_session_material_expired",
            "Temporary presentation pixels expired with the previous session.",
        ),
    }[policy.retention]
    if load_failure:
        code = "presentation_project_artifact_load_failed"
        message = f"The project artifact could not be loaded: {load_failure}"
    return replace(
        spec,
        status=CanvasPresentationStatus.UNAVAILABLE,
        issues=(
            CanvasPresentationIssue(
                code=code,
                message=message,
                severity=(
                    "warning"
                    if policy.retention is CanvasMaterialRetention.REPRODUCIBLE
                    else "error"
                ),
            ),
        ),
    )


def descriptor_after_source_change(
    spec: CanvasPresentationSpec,
    source: CanvasPresentationSpec,
    *,
    initial_binding: bool,
) -> CanvasPresentationSpec:
    """Invalidate old results without attaching them to an unrelated image."""
    if spec.kind is CanvasPresentationKind.DISPLAY_TRANSFORM:
        return replace(
            spec,
            canonical_source_ref=source.canonical_source_ref,
            source_revision=source.source_revision,
            context_revision=source.context_revision,
            content_revision=spec.content_revision + 1,
        )
    if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
        return spec
    if (
        initial_binding
        and spec.canonical_source_ref
        and spec.canonical_source_ref == source.canonical_source_ref
    ):
        return _restore_processing(
            spec,
            source_ref=source.canonical_source_ref,
            source_revision=source.source_revision,
            context_revision=source.context_revision,
        )
    mismatch = bool(
        spec.canonical_source_ref
        and spec.canonical_source_ref != source.canonical_source_ref
    )
    state = PresentationProcessingState.from_dict(spec.processing or {})
    issue = PresentationProcessingIssue(
        code=(
            "presentation_source_mismatch"
            if mismatch
            else "presentation_source_changed"
        ),
        message=(
            "Working presentation belongs to another canonical source."
            if mismatch
            else "Canonical source changed; rebind and render explicitly."
        ),
        severity="error" if mismatch else "warning",
    )
    return replace(
        spec,
        status=(
            CanvasPresentationStatus.UNAVAILABLE
            if mismatch
            else CanvasPresentationStatus.STALE
        ),
        issues=(_presentation_issue(issue),),
        processing=replace(
            state,
            status=(
                PresentationProcessingStatus.UNAVAILABLE
                if mismatch
                else PresentationProcessingStatus.STALE
            ),
            state_revision=state.state_revision + 1,
            active_job_id="",
            issues=(issue,),
        ).to_dict(),
    )


def export_descriptor(
    spec: CanvasPresentationSpec, record: CanvasMaterialRecord | None
) -> dict:
    """Include durable integrity metadata, never runtime pixels or jobs."""
    payload = spec.to_dict()
    provenance = dict(payload.get("provenance") or {})
    provenance["persistence_policy"] = presentation_persistence_policy(
        spec, material_record=record
    ).to_dict()
    if (
        record is not None
        and record.retention is CanvasMaterialRetention.PROJECT_ARTIFACT
    ):
        material_provenance = record.material.provenance or {}
        durable_ref = str(material_provenance.get("durable_artifact_ref") or "").strip()
        if durable_ref:
            provenance["durable_artifact_ref"] = durable_ref
        for key in (
            "durable_artifact_sha256",
            "content_hash",
            "material_space",
            "geometry",
        ):
            if key in material_provenance:
                provenance[key] = material_provenance[key]
        provenance["material_revision"] = record.material.material_revision
        provenance["artifact_revision"] = record.material.artifact_revision
    payload["provenance"] = provenance
    return payload
