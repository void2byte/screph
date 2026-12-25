"""Canonical reproducibility recipe adapter for persisted Industrial runs."""

from __future__ import annotations

from typing import Any, Mapping

import cv2

from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNode,
    CVExecutionRecipeNodeKind,
    CVExecutionRecipeStep,
    CVExecutionResourceRef,
    CVRecipeInputSource,
)
from screen_selector.cv.result_store.recipe_persistence import (
    CVCodegenRecipeIR,
    build_codegen_recipe_ir,
)

from .domain.inputs import IndustrialFrameInput


_REFERENCE_STEP_TYPES = {
    "align_reference_ecc",
    "reference_diff",
    "template_match",
}


def build_industrial_action_execution_recipe(
    *,
    run_id: str,
    action: Any,
    compiled_pipeline_spec: Any,
    source_input: IndustrialFrameInput,
    reference_inputs: Mapping[str, IndustrialFrameInput],
) -> CVExecutionRecipeGraph:
    """Capture exact compiled params and content-addressed resources before run."""

    resources = {
        source_ref: CVExecutionResourceRef(
            resource_id=source_ref,
            kind="industrial_reference_image",
            content_hash=frame.content_hash,
            version=str(dict(frame.metadata or {}).get("version") or "content-addressed"),
        )
        for source_ref, frame in reference_inputs.items()
    }
    recipe_steps: list[CVExecutionRecipeStep] = []
    for index, step in enumerate(tuple(compiled_pipeline_spec.steps or ())):
        if not bool(getattr(step, "enabled", True)):
            continue
        step_type = str(getattr(step, "type", "") or "").strip()
        params = dict(getattr(step, "params", {}) or {})
        step_resources: tuple[CVExecutionResourceRef, ...] = ()
        if step_type in _REFERENCE_STEP_TYPES:
            reference_ref = str(params.get("reference_ref") or "").strip()
            resource = resources.get(reference_ref)
            if resource is None:
                raise ValueError(
                    f"Industrial recipe cannot resolve reference resource {reference_ref!r}."
                )
            step_resources = (resource,)
        recipe_steps.append(
            CVExecutionRecipeStep(
                step_id=str(getattr(step, "id", "") or f"step-{index}"),
                method_key=step_type,
                params=params,
                resources=step_resources,
                settings_scope="declared_none",
            )
        )
    if not recipe_steps:
        raise ValueError("Industrial action recipe requires compiled steps.")

    image = source_input.image
    source_metadata = dict(source_input.metadata or {})
    source_revision = _nonnegative_revision(
        source_metadata.get("source_revision")
    )
    context_revision = _nonnegative_revision(
        source_metadata.get("context_revision")
    )
    canonical_source_ref = str(
        source_metadata.get("canonical_source_ref") or source_input.source_ref
    ).strip()
    color_space = "gray" if image.ndim == 2 else "bgr"
    channels = 1 if image.ndim == 2 else int(image.shape[2])
    input_contract = CVExecutionRecipeInput(
        input_id="input",
        source=CVRecipeInputSource.CANONICAL_SOURCE,
        data_kind="image",
        source_ref=source_input.source_ref,
        source_revision=source_revision,
        context_revision=context_revision,
        pixel_format=f"{image.dtype}x{channels}",
        color_space=color_space,
        shape=tuple(int(value) for value in image.shape),
        dtype=str(image.dtype),
        coordinate_space="industrial_source_image_px",
        mapping_ref="action_roi_and_spatial_contract",
    )
    source_node = CVExecutionRecipeNode(
        node_id="source",
        kind=CVExecutionRecipeNodeKind.SOURCE,
        input_ids=("input",),
        output_kind="image",
    )
    pipeline_node = CVExecutionRecipeNode(
        node_id="industrial.pipeline",
        kind=CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE,
        input_ids=("source",),
        steps=tuple(recipe_steps),
        output_kind="result",
        params={
            "action_id": str(getattr(action, "action_id", "") or ""),
            "action_type": str(getattr(action, "action_type", "") or ""),
            "source_ref": str(getattr(action, "source_ref", "") or ""),
            "roi": dict(getattr(action, "roi", {}) or {}),
        },
    )
    registration_step = next(
        (step for step in recipe_steps if step.method_key == "align_reference_ecc"),
        None,
    )
    component_step = next(
        (step for step in recipe_steps if step.method_key == "connected_components"),
        None,
    )
    implementation_provenance = {
        "producer": "Screph",
        "opencv_version": str(cv2.__version__),
    }
    if registration_step is not None:
        implementation_provenance.update(
            {
                "registration_kernel": (
                    "vision.cv_algorithms.registration.register_image_2d"
                ),
                "registration_backend": "opencv.findTransformECC",
                "transform_convention": (
                    "homogeneous_column_vector_source_to_target"
                ),
            }
        )
    if component_step is not None:
        implementation_provenance.update(
            {
                "component_kernel": (
                    "vision.cv_algorithms.components.analyze_binary_components"
                ),
                "component_backend": "opencv.connectedComponentsWithStats",
                "component_evidence_schema_version": 1,
            }
        )
    output_contract: dict[str, Any] = {
        "root_node_id": "industrial.pipeline",
        "data_kind": "result",
    }
    if registration_step is not None:
        output_contract["registration"] = {
            "producer_step": "align_reference_ecc",
            "transform_kind": "transform_2d",
            "direction": "source_to_target",
            "motion_model": str(
                registration_step.params.get("motion_model") or "translation"
            ),
            "valid_overlap_role": "registration_valid_overlap",
        }
    if component_step is not None:
        component_index = recipe_steps.index(component_step)
        output_contract["component_evidence"] = {
            "schema_version": 1,
            "producer_step": "connected_components",
            "component_step_id": component_step.step_id,
            "mask_ancestor_step_ids": [
                step.step_id for step in recipe_steps[:component_index]
            ],
            "identity": "evidence_id",
            "mask_role": "accepted_component_mask",
        }

    return CVExecutionRecipeGraph(
        recipe_id=f"{run_id}:{getattr(action, 'action_id', '')}",
        cv_mode="industrial",
        lineage=CVExecutionLineage(
            canonical_source_ref,
            source_revision,
            context_revision,
        ),
        inputs=(input_contract,),
        nodes=(source_node, pipeline_node),
        resources=tuple(resources.values()),
        execution_settings={
            "runtime": "industrial_compiled_linear_pipeline",
            "parameter_source": "compiled_plan_snapshot",
        },
        implementation_provenance=implementation_provenance,
        declared_output_contract=output_contract,
    )


def industrial_codegen_recipe_ir(
    run_payload: Mapping[str, Any],
    *,
    action_id: str,
) -> CVCodegenRecipeIR:
    """Build codegen IR from an immutable Industrial run payload, never UI state."""

    recipes = dict(run_payload.get("execution_recipes", {}) or {})
    payload = recipes.get(str(action_id or ""))
    if not isinstance(payload, Mapping):
        raise ValueError(f"Industrial run has no execution recipe for {action_id!r}.")
    return build_codegen_recipe_ir(payload)


def _nonnegative_revision(value: Any) -> int:
    if value in (None, ""):
        return 0
    try:
        revision = int(value)
    except (TypeError, ValueError):
        return 0
    return revision if revision >= 0 else 0
