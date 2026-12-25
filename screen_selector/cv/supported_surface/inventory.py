"""Plan 39A adapters over existing CV registry public seams."""

from __future__ import annotations

from collections.abc import Iterable
import hashlib
import json
from typing import Any

from .contracts import (
    CVSurfaceComponentKind,
    CVSurfaceIdentity,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryEntry,
    CVSurfaceInventoryManifest,
    CVSurfaceInventoryStatus,
    CVSurfaceRegistration,
)


def _text(value: object, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    return normalized


def _enum_text(value: object) -> str:
    return str(getattr(value, "value", value) or "").strip()


def _canonical_ref(prefix: str, value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"{prefix}:sha256:{hashlib.sha256(encoded).hexdigest()}"


def _app_modes(values: Iterable[object]) -> tuple[str, ...]:
    normalized = tuple(
        dict.fromkeys(_text(_enum_text(item), "app_mode") for item in values)
    )
    if not normalized:
        raise ValueError("at least one explicit app_mode is required.")
    return tuple(sorted(normalized))


def collect_method_registrations(
    method_registry: object,
    *,
    app_modes: Iterable[object],
) -> tuple[CVSurfaceRegistration, ...]:
    getter = getattr(method_registry, "get_all_methods", None)
    if not callable(getter):
        raise TypeError("method_registry must provide get_all_methods().")
    registrations: list[CVSurfaceRegistration] = []
    for app_mode in _app_modes(app_modes):
        methods = tuple(getter(cv_mode=app_mode))
        for method in sorted(
            methods,
            key=lambda item: str(getattr(item, "name", "") or ""),
        ):
            descriptor_getter = getattr(method, "get_descriptor", None)
            if not callable(descriptor_getter):
                raise TypeError("registered method must provide get_descriptor().")
            descriptor = descriptor_getter()
            component_id = _text(
                getattr(descriptor, "name", ""),
                "method descriptor name",
            )
            input_getter = getattr(descriptor, "input_kinds", None)
            output_getter = getattr(descriptor, "output_kinds", None)
            if not callable(input_getter) or not callable(output_getter):
                raise TypeError(
                    "method descriptor must expose input_kinds/output_kinds."
                )
            input_kinds = tuple(input_getter())
            output_kinds = tuple(output_getter())
            if not output_kinds:
                raise ValueError(
                    f"registered method {component_id!r} has no output kinds."
                )
            descriptor_ref = _canonical_ref(
                "cv.method_descriptor",
                {
                    "name": component_id,
                    "step_type": str(
                        getattr(descriptor, "step_type", "") or ""
                    ),
                    "family": _enum_text(getattr(descriptor, "family", "")),
                    "input_kinds": list(input_kinds),
                    "output_kinds": list(output_kinds),
                    "supports_ui": bool(
                        getattr(descriptor, "supports_ui", False)
                    ),
                    "supports_pipeline": bool(
                        getattr(descriptor, "supports_pipeline", False)
                    ),
                    "supports_headless": bool(
                        getattr(descriptor, "supports_headless", False)
                    ),
                    "resource_requirements": list(
                        tuple(
                            getattr(
                                descriptor,
                                "resource_requirements",
                                (),
                            )
                            or ()
                        )
                    ),
                },
            )
            for output_kind in output_kinds:
                registrations.append(
                    CVSurfaceRegistration(
                        component_kind=CVSurfaceComponentKind.METHOD,
                        component_id=component_id,
                        app_mode=app_mode,
                        input_kinds=input_kinds,
                        output_kind=output_kind,
                        descriptor_ref=descriptor_ref,
                    )
                )
    return _unique_registrations(registrations)


def collect_temporal_provider_registrations(
    provider_registry: object,
    *,
    app_modes: Iterable[object],
) -> tuple[CVSurfaceRegistration, ...]:
    getter = getattr(provider_registry, "descriptors", None)
    if not callable(getter):
        raise TypeError("provider_registry must provide descriptors().")
    registrations: list[CVSurfaceRegistration] = []
    modes = _app_modes(app_modes)
    descriptors = tuple(getter())
    for descriptor in sorted(
        descriptors,
        key=lambda item: str(getattr(item, "provider_id", "") or ""),
    ):
        component_id = _text(
            getattr(descriptor, "provider_id", ""),
            "temporal provider_id",
        )
        output_kinds = tuple(getattr(descriptor, "output_kinds", ()) or ())
        if not output_kinds:
            raise ValueError(
                f"temporal provider {component_id!r} has no output kinds."
            )
        output_schemas = tuple(
            getattr(descriptor, "output_schemas", ()) or ()
        )
        schema_payloads = [
            item.to_dict()
            for item in output_schemas
            if callable(getattr(item, "to_dict", None))
        ]
        available = getattr(descriptor, "available", None)
        if not isinstance(available, bool):
            raise TypeError(
                "temporal provider descriptor available must be a boolean."
            )
        reason = str(
            getattr(descriptor, "unavailable_reason", "") or ""
        ).strip()
        descriptor_ref = _canonical_ref(
            "cv.temporal_provider_descriptor",
            {
                "provider_id": component_id,
                "method_id": str(getattr(descriptor, "method_id", "") or ""),
                "algorithm_id": str(
                    getattr(descriptor, "algorithm_id", "") or ""
                ),
                "implementation_id": str(
                    getattr(descriptor, "implementation_id", "") or ""
                ),
                "implementation_version": str(
                    getattr(descriptor, "implementation_version", "") or ""
                ),
                "target": str(getattr(descriptor, "target", "") or ""),
                "output_kinds": list(output_kinds),
                "output_schemas": schema_payloads,
            },
        )
        for app_mode in modes:
            for output_kind in output_kinds:
                registrations.append(
                    CVSurfaceRegistration(
                        component_kind=(
                            CVSurfaceComponentKind.TEMPORAL_PROVIDER
                        ),
                        component_id=component_id,
                        app_mode=app_mode,
                        input_kinds=(),
                        output_kind=output_kind,
                        descriptor_ref=descriptor_ref,
                        registered_available=available,
                        unavailable_reason=reason if not available else "",
                    )
                )
    return _unique_registrations(registrations)


def collect_association_backend_registrations(
    backend_registry: object,
    *,
    app_modes: Iterable[object],
) -> tuple[CVSurfaceRegistration, ...]:
    getter = getattr(backend_registry, "descriptors", None)
    if not callable(getter):
        raise TypeError("backend_registry must provide descriptors().")
    registrations: list[CVSurfaceRegistration] = []
    modes = _app_modes(app_modes)
    descriptors = tuple(getter())
    for descriptor in sorted(
        descriptors,
        key=lambda item: str(getattr(item, "backend_id", "") or ""),
    ):
        component_id = _text(
            getattr(descriptor, "backend_id", ""),
            "association backend_id",
        )
        input_kinds = tuple(getattr(descriptor, "input_kinds", ()) or ())
        output_kinds = tuple(getattr(descriptor, "output_kinds", ()) or ())
        if not output_kinds:
            raise ValueError(
                f"association backend {component_id!r} has no output kinds."
            )
        available = getattr(descriptor, "available", None)
        if not isinstance(available, bool):
            raise TypeError(
                "association backend descriptor available must be a boolean."
            )
        reason = str(
            getattr(descriptor, "unavailable_reason", "") or ""
        ).strip()
        descriptor_ref = _canonical_ref(
            "cv.association_backend_descriptor",
            {
                "backend_id": component_id,
                "algorithm_id": str(
                    getattr(descriptor, "algorithm_id", "") or ""
                ),
                "implementation_id": str(
                    getattr(descriptor, "implementation_id", "") or ""
                ),
                "implementation_version": str(
                    getattr(descriptor, "implementation_version", "") or ""
                ),
                "input_kinds": list(input_kinds),
                "output_kinds": list(output_kinds),
            },
        )
        for app_mode in modes:
            for output_kind in output_kinds:
                registrations.append(
                    CVSurfaceRegistration(
                        component_kind=(
                            CVSurfaceComponentKind.ASSOCIATION_BACKEND
                        ),
                        component_id=component_id,
                        app_mode=app_mode,
                        input_kinds=input_kinds,
                        output_kind=output_kind,
                        descriptor_ref=descriptor_ref,
                        registered_available=available,
                        unavailable_reason=reason if not available else "",
                    )
                )
    return _unique_registrations(registrations)


def _unique_registrations(
    registrations: Iterable[CVSurfaceRegistration],
) -> tuple[CVSurfaceRegistration, ...]:
    normalized = tuple(registrations)
    refs = tuple(item.registration_ref for item in normalized)
    if len(set(refs)) != len(refs):
        raise ValueError("registry adapters produced duplicate registrations.")
    return tuple(sorted(normalized, key=lambda item: item.registration_ref))


def build_surface_inventory_manifest(
    registrations: Iterable[CVSurfaceRegistration],
    policies: Iterable[CVSurfaceIdentityPolicy],
    *,
    inventory_revision: str,
) -> CVSurfaceInventoryManifest:
    typed_registrations = _unique_registrations(tuple(registrations))
    if not typed_registrations:
        raise ValueError("surface inventory needs registered components.")
    typed_policies = tuple(policies)
    if any(not isinstance(item, CVSurfaceIdentityPolicy) for item in typed_policies):
        raise TypeError("policies must be CVSurfaceIdentityPolicy values.")
    policy_identities = tuple(item.policy_identity for item in typed_policies)
    if len(set(policy_identities)) != len(policy_identities):
        raise ValueError("surface inventory contains duplicate identity policies.")
    registrations_by_selector = {
        item.selector: item for item in typed_registrations
    }
    missing_selectors = tuple(
        item.selector
        for item in typed_policies
        if item.selector not in registrations_by_selector
    )
    if missing_selectors:
        raise ValueError(
            "surface identity policy references an unregistered component."
        )
    policies_by_selector: dict[
        tuple[str, str, str, str],
        list[CVSurfaceIdentityPolicy],
    ] = {}
    for policy in typed_policies:
        policies_by_selector.setdefault(policy.selector, []).append(policy)

    entries: list[CVSurfaceInventoryEntry] = []
    for registration in typed_registrations:
        matches = tuple(policies_by_selector.get(registration.selector, ()))
        if not matches:
            entries.append(
                CVSurfaceInventoryEntry(
                    registration=registration,
                    status=CVSurfaceInventoryStatus.INCOMPLETE,
                    issue_codes=("surface.identity_policy_unavailable",),
                    message=(
                        "No exact owner policy maps this registered output "
                        "to a canonical Plan 39 surface."
                    ),
                )
            )
            continue
        for policy in matches:
            identity = CVSurfaceIdentity.from_policy(policy)
            if registration.registered_available:
                entries.append(
                    CVSurfaceInventoryEntry(
                        registration=registration,
                        status=CVSurfaceInventoryStatus.AVAILABLE,
                        identity=identity,
                        policy_ref=policy.policy_ref,
                    )
                )
            else:
                entries.append(
                    CVSurfaceInventoryEntry(
                        registration=registration,
                        status=CVSurfaceInventoryStatus.UNAVAILABLE,
                        identity=identity,
                        policy_ref=policy.policy_ref,
                        issue_codes=("surface.registration_unavailable",),
                        message=registration.unavailable_reason,
                    )
                )
    return CVSurfaceInventoryManifest(
        inventory_revision=inventory_revision,
        entries=tuple(entries),
    )


__all__ = [
    "build_surface_inventory_manifest",
    "collect_association_backend_registrations",
    "collect_method_registrations",
    "collect_temporal_provider_registrations",
]
