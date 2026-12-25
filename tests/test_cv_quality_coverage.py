import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.composition import build_default_method_registry
from screen_selector.cv.providers.registry import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.quality import (
    CVQualityCapabilityMetricPolicy,
    CVQualityCoverageStatus,
    CVQualityMetricDefinition,
    CVQualityMetricDirection,
    CVQualityMetricRegistry,
    build_registered_quality_coverage,
    build_quality_coverage_table,
    build_general_video_file_farneback_preview_quality_vertical,
)
from screen_selector.cv.supported_surface import (
    CVSurfaceComponentKind,
    CVSurfaceIdentityPolicy,
    CVSurfaceRegistration,
    build_surface_inventory_manifest,
)
from screen_selector.cv.temporal.association import (
    build_association_backend_registry,
)


def _registration(output_kind="contours"):
    return CVSurfaceRegistration(
        component_kind=CVSurfaceComponentKind.METHOD,
        component_id="method.edge",
        app_mode="general",
        input_kinds=("image",),
        output_kind=output_kind,
        descriptor_ref="cv.method_descriptor:sha256:descriptor",
    )


def _surface_policy(registration):
    return CVSurfaceIdentityPolicy(
        component_kind=registration.component_kind,
        component_id=registration.component_id,
        app_mode=registration.app_mode,
        output_kind=registration.output_kind,
        execution_role="headless_method",
        source_kind="image",
        backend_profile="cpu",
        output_intent="candidate",
        platform_profile="windows",
        build_profile="source",
        policy_ref="policy:surface.v1",
    )


def _manifest(*, include_second=False):
    registrations = [_registration()]
    if include_second:
        registrations.append(_registration("metrics"))
    return build_surface_inventory_manifest(
        registrations,
        (_surface_policy(registrations[0]),),
        inventory_revision="inventory:shadow.v1",
    )


def _metric_registry():
    return CVQualityMetricRegistry(
        metric_definitions=(
            CVQualityMetricDefinition(
                metric_ref="metric.contour.distance.v1",
                unit="px",
                threshold_profile_ref="threshold.contour.preview.v1",
                direction=CVQualityMetricDirection.LOWER_IS_BETTER,
                definition_revision="metric.contour.distance.v1",
            ),
        ),
    )


def _metric_policy(capability_key, *, measurable=True):
    return CVQualityCapabilityMetricPolicy(
        capability_key=capability_key,
        metric_family_ref="metric_family.contour_geometry.v1",
        metric_refs=(
            ("metric.contour.distance.v1",) if measurable else ()
        ),
        primitive_success_ref="success.contour_geometry.v1",
        workflow_success_ref="success.candidate_review.v1",
        policy_ref="policy:quality.contours.v1",
        measurable=measurable,
        unavailable_reason=(
            "" if measurable else "No accepted measurable contract."
        ),
    )


def test_registered_surface_and_metric_policy_produce_available_coverage():
    manifest = _manifest()
    capability_key = manifest.entries[0].capability_key

    table = build_quality_coverage_table(
        manifest,
        (_metric_policy(capability_key),),
        _metric_registry(),
        policy_revision="quality-policy:v1",
    )

    entry = table.entries[0]
    assert entry.status is CVQualityCoverageStatus.AVAILABLE
    assert entry.metric_refs == ("metric.contour.distance.v1",)
    assert table.table_ref.startswith("cv.quality.coverage_table:sha256:")


def test_missing_surface_and_metric_policies_are_explicitly_unavailable():
    manifest = _manifest(include_second=True)
    mapped = next(item for item in manifest.entries if item.capability_key)

    table = build_quality_coverage_table(
        manifest,
        (),
        _metric_registry(),
        policy_revision="quality-policy:v1",
    )

    by_output = {item.output_kind: item for item in table.entries}
    assert by_output["metrics"].issue_codes == (
        "quality.surface_identity_unavailable",
    )
    assert by_output[mapped.registration.output_kind].issue_codes == (
        "quality.metric_policy_unavailable",
    )


def test_missing_metric_definition_and_unmeasurable_contract_do_not_pass():
    manifest = _manifest()
    capability_key = manifest.entries[0].capability_key
    policy = _metric_policy(capability_key)

    missing = build_quality_coverage_table(
        manifest,
        (policy,),
        CVQualityMetricRegistry(),
        policy_revision="quality-policy:v1",
    )
    unmeasurable = build_quality_coverage_table(
        manifest,
        (_metric_policy(capability_key, measurable=False),),
        _metric_registry(),
        policy_revision="quality-policy:v1",
    )

    assert missing.entries[0].issue_codes == (
        "quality.metric_definition_unavailable",
    )
    assert unmeasurable.entries[0].issue_codes == (
        "quality.measurable_contract_unavailable",
    )


def test_metric_policy_for_unknown_surface_is_rejected():
    manifest = _manifest()

    with pytest.raises(ValueError, match="unknown surface"):
        build_quality_coverage_table(
            manifest,
            (_metric_policy("cv.surface:sha256:missing"),),
            _metric_registry(),
            policy_revision="quality-policy:v1",
        )


def test_registered_quality_coverage_is_complete_and_fail_closed():
    temporal_registry = build_default_temporal_provider_registry()
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        temporal_registry
    )
    surface_manifest, coverage_table = build_registered_quality_coverage(
        method_registry=build_default_method_registry(),
        method_app_modes=tuple(AppMode),
        temporal_provider_registry=temporal_registry,
        temporal_app_modes=("general",),
        association_backend_registry=build_association_backend_registry(),
        association_app_modes=("general",),
        surface_identity_policies=(vertical.surface_policy,),
        metric_policies=(vertical.metric_policy,),
        metric_registry=vertical.metric_registry,
        inventory_revision="inventory.cv.surface.all.v1",
        policy_revision="quality_policy.cv.surface.all.v1",
    )

    assert len(surface_manifest.entries) == len(coverage_table.entries)
    assert len(coverage_table.entries) == 471
    assert sum(
        item.status is CVQualityCoverageStatus.AVAILABLE
        for item in coverage_table.entries
    ) == 1
    assert all(
        item.status is CVQualityCoverageStatus.AVAILABLE
        or item.issue_codes
        for item in coverage_table.entries
    )
