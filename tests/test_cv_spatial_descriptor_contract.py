from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.contracts import (
    CVContractEvaluationError,
    CVParameterCondition,
    CVSpatialBehavior,
    CVSpatialCapability,
    CVSpatialEffect,
    CVSpatialInputRequirement,
)
from screen_selector.cv.methods.core.nodes import ImageToImageStep
from screen_selector.cv.methods.core.registry import (
    get_method_descriptor_by_step_type,
)
from screen_selector.cv.pipeline.method_graph_ui.adapters import (
    pipeline_spec_to_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    _method_to_graph_descriptor,
    get_graph_node_descriptor,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import (
    compiled_graph_plan_digest,
    compile_graph_spec,
)
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def test_spatial_requirement_is_conditional_and_capability_typed() -> None:
    behavior = CVSpatialBehavior(
        requirements=(
            CVSpatialInputRequirement(
                key="world_units",
                any_of=(
                    CVSpatialCapability.WORLD_SCALE,
                    CVSpatialCapability.WORLD_TRANSFORM,
                ),
                when=(
                    CVParameterCondition(
                        key="units",
                        accepted_values=("mm",),
                        default="px",
                    ),
                ),
            ),
        ),
    )

    assert behavior.missing_requirements({}, ()) == ()
    assert behavior.missing_requirements({"units": "PX"}, ()) == ()
    assert [
        item.key
        for item in behavior.missing_requirements({"units": "MM"}, ())
    ] == ["world_units"]
    assert behavior.missing_requirements(
        {"units": "mm"},
        (CVSpatialCapability.WORLD_SCALE,),
    ) == ()
    with pytest.raises(CVContractEvaluationError, match="must be a scalar"):
        behavior.missing_requirements({"units": ["mm"]}, ())
    assert CVSpatialBehavior(
        effect=CVSpatialEffect.GEOMETRY_TRANSFORM
    ).output_capabilities(
        (
            CVSpatialCapability.WORLD_SCALE,
            CVSpatialCapability.WORLD_TRANSFORM,
        )
    ) == frozenset({CVSpatialCapability.WORLD_TRANSFORM})
    assert CVSpatialBehavior(
        effect=CVSpatialEffect.SCALE_PRESERVING_TRANSFORM
    ).output_capabilities(
        (CVSpatialCapability.WORLD_SCALE,)
    ) == frozenset({CVSpatialCapability.WORLD_SCALE})


def test_new_spatial_effect_is_the_linear_and_graph_geometry_authority() -> None:
    class ContractOnlyGeometryMethod(ImageToImageStep):
        name = "_ContractOnlyGeometry"
        display_name = "Contract-only Geometry"
        step_type = "contract_only_geometry"
        spatial_effect = CVSpatialEffect.GEOMETRY_TRANSFORM

    method = ContractOnlyGeometryMethod()
    method_descriptor = method.get_descriptor()
    linear_definition = method.get_step_definition()
    graph_descriptor = _method_to_graph_descriptor(
        method_descriptor,
        {},
        cv_mode=AppMode.GENERAL,
    )

    assert method.changes_geometry is False
    assert method_descriptor.changes_geometry is True
    assert linear_definition is not None
    assert linear_definition.changes_geometry is True
    assert graph_descriptor.changes_geometry is True
    assert (
        graph_descriptor.spatial_behavior.effect
        is CVSpatialEffect.GEOMETRY_TRANSFORM
    )


def test_industrial_methods_own_their_spatial_preconditions() -> None:
    world_units = get_method_descriptor_by_step_type(
        "measure_contour",
        cv_mode=AppMode.INDUSTRIAL,
    )
    angle = get_method_descriptor_by_step_type(
        "measure_angle",
        cv_mode=AppMode.INDUSTRIAL,
    )

    assert world_units is not None
    assert angle is not None
    assert [
        item.key
        for item in world_units.spatial_behavior.missing_requirements(
            {"units": "mm"},
            (),
        )
    ] == ["world_units"]
    assert world_units.spatial_behavior.missing_requirements(
        {"units": "px"},
        (),
    ) == ()
    assert [
        item.key
        for item in angle.spatial_behavior.missing_requirements(
            {"space": "world_mm"},
            (CVSpatialCapability.WORLD_SCALE,),
        )
    ] == ["world_transform"]
    assert angle.spatial_behavior.missing_requirements(
        {"space": "world_mm"},
        (CVSpatialCapability.WORLD_TRANSFORM,),
    ) == ()


def test_graph_catalog_and_compiler_preserve_descriptor_spatial_behavior() -> None:
    descriptor = get_graph_node_descriptor(
        "preprocess_resize",
        cv_mode=AppMode.GENERAL,
    )
    assert descriptor is not None
    assert (
        descriptor.spatial_behavior.effect
        is CVSpatialEffect.GEOMETRY_TRANSFORM
    )

    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            cv_mode=AppMode.GENERAL,
            steps=[
                StepSpec(
                    id="resize",
                    type="preprocess_resize",
                    params={"width": 32, "height": 24},
                )
            ],
        )
    )
    plan = compile_graph_spec(graph)
    compiled = next(
        node for node in plan.nodes if node.node_type == "preprocess_resize"
    )

    assert (
        compiled.spatial_behavior.effect
        is CVSpatialEffect.GEOMETRY_TRANSFORM
    )
    assert compiled.spatial_behavior.to_dict() == (
        descriptor.spatial_behavior.to_dict()
    )


def test_compiled_operations_are_immutable_and_plan_digest_is_canonical() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            cv_mode=AppMode.GENERAL,
            steps=[
                StepSpec(
                    id="resize",
                    type="preprocess_resize",
                    params={"width": 32, "height": 24},
                )
            ],
        )
    )
    reordered = deepcopy(graph)
    reordered.nodes.reverse()
    reordered.edges.reverse()

    plan = compile_graph_spec(graph)
    reordered_plan = compile_graph_spec(reordered)
    operation = next(
        node for node in plan.nodes if node.node_type == "preprocess_resize"
    )

    assert len(plan.plan_digest) == 64
    assert plan.plan_digest == compiled_graph_plan_digest(plan)
    assert reordered_plan.plan_digest == plan.plan_digest
    assert operation.canonical_params["width"] == 32
    with pytest.raises(TypeError):
        operation.canonical_params["width"] = 64
    with pytest.raises(AttributeError):
        plan.nodes.append(operation)
    with pytest.raises(ValueError, match="digest does not match"):
        replace(plan, plan_digest="0" * 64)

    changed = deepcopy(graph)
    next(
        node
        for node in changed.nodes
        if node.node_type == "preprocess_resize"
    ).params["width"] = 64
    assert compile_graph_spec(changed).plan_digest != plan.plan_digest
