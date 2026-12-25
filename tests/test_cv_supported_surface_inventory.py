from dataclasses import dataclass

import pytest

from screen_selector.cv.supported_surface import (
    CVSurfaceComponentKind,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryStatus,
    build_surface_inventory_manifest,
    collect_association_backend_registrations,
    collect_method_registrations,
    collect_temporal_provider_registrations,
    decode_surface_inventory_manifest,
    encode_surface_inventory_manifest,
)
from screen_selector.cv.temporal.association import (
    AssociationBackendDescriptor,
    TemporalAssociationBackendRegistry,
)


@dataclass(frozen=True)
class _MethodDescriptor:
    name: str = "method.edge"
    step_type: str = "edge"
    family: str = "image_to_contours"
    supports_ui: bool = True
    supports_pipeline: bool = True
    supports_headless: bool = True
    resource_requirements: tuple[str, ...] = ()

    def input_kinds(self):
        return ("image",)

    def output_kinds(self):
        return ("contours", "metrics")


class _Method:
    name = "method.edge"

    def get_descriptor(self):
        return _MethodDescriptor()


class _MethodRegistry:
    def get_all_methods(self, *, cv_mode):
        assert cv_mode == "general"
        return (_Method(),)


@dataclass(frozen=True)
class _ProviderDescriptor:
    provider_id: str = "provider.flow"
    output_kinds: tuple[str, ...] = ("flow_metric",)
    output_schemas: tuple[object, ...] = ()
    available: bool = False
    unavailable_reason: str = "runtime dependency is absent"
    method_id: str = "flow"
    algorithm_id: str = "flow.synthetic"
    implementation_id: str = "flow.synthetic.v1"
    implementation_version: str = "1"
    target: str = "cpu"


class _ProviderRegistry:
    def descriptors(self):
        return (_ProviderDescriptor(),)


def _policy(registration, *, policy_ref="policy:surface.v1"):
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
        policy_ref=policy_ref,
    )


def test_registry_adapters_preserve_every_declared_output_and_availability():
    methods = collect_method_registrations(
        _MethodRegistry(),
        app_modes=("general",),
    )
    providers = collect_temporal_provider_registrations(
        _ProviderRegistry(),
        app_modes=("general",),
    )
    backend_registry = TemporalAssociationBackendRegistry()
    backend_registry.register(
        AssociationBackendDescriptor(
            backend_id="association.synthetic",
            algorithm_id="association.synthetic",
            implementation_id="association.synthetic.v1",
            implementation_version="1",
            available=False,
            unavailable_reason="optional dependency is absent",
            unavailable_code="backend_missing_dependency",
            repair_action="install_python_package:synthetic",
        ),
        None,
    )
    backends = collect_association_backend_registrations(
        backend_registry,
        app_modes=("general",),
    )

    assert {item.output_kind for item in methods} == {
        "contours",
        "metrics",
    }
    assert providers[0].registered_available is False
    assert providers[0].unavailable_reason == "runtime dependency is absent"
    assert backends[0].input_kinds == ("detections",)
    assert backends[0].output_kind == "track_observation"


def test_shadow_manifest_is_canonical_and_never_infers_missing_policy():
    registrations = collect_method_registrations(
        _MethodRegistry(),
        app_modes=("general",),
    )
    manifest = build_surface_inventory_manifest(
        registrations,
        (_policy(registrations[0]),),
        inventory_revision="inventory:shadow.v1",
    )

    assert {item.status for item in manifest.entries} == {
        CVSurfaceInventoryStatus.AVAILABLE,
        CVSurfaceInventoryStatus.INCOMPLETE,
    }
    incomplete = next(
        item
        for item in manifest.entries
        if item.status is CVSurfaceInventoryStatus.INCOMPLETE
    )
    assert incomplete.capability_key == ""
    assert incomplete.issue_codes == (
        "surface.identity_policy_unavailable",
    )
    encoded = encode_surface_inventory_manifest(manifest)
    assert decode_surface_inventory_manifest(encoded) == manifest


def test_unavailable_registration_keeps_identity_but_not_available_status():
    registration = collect_temporal_provider_registrations(
        _ProviderRegistry(),
        app_modes=("general",),
    )[0]
    manifest = build_surface_inventory_manifest(
        (registration,),
        (_policy(registration),),
        inventory_revision="inventory:shadow.v1",
    )

    entry = manifest.entries[0]
    assert entry.status is CVSurfaceInventoryStatus.UNAVAILABLE
    assert entry.capability_key.startswith("cv.surface:sha256:")
    assert entry.issue_codes == ("surface.registration_unavailable",)


def test_identity_policy_for_unregistered_component_is_rejected():
    registration = collect_method_registrations(
        _MethodRegistry(),
        app_modes=("general",),
    )[0]
    stale_policy = CVSurfaceIdentityPolicy(
        component_kind=CVSurfaceComponentKind.METHOD,
        component_id="missing.method",
        app_mode="general",
        output_kind="mask",
        execution_role="headless_method",
        source_kind="image",
        backend_profile="cpu",
        output_intent="candidate",
        platform_profile="windows",
        build_profile="source",
        policy_ref="policy:stale.v1",
    )

    with pytest.raises(ValueError, match="unregistered"):
        build_surface_inventory_manifest(
            (registration,),
            (stale_policy,),
            inventory_revision="inventory:shadow.v1",
        )
