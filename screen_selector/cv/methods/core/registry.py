"""Typed CV method registry contract with composition-owned population."""

from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional

from ...app_mode import AppMode, parse_app_mode
from .base import BaseCVMethod
from .types import CVDataKind, CVMethodDescriptor
from .presentation_policy import (
    CVPresentationEligibility,
    presentation_catalog_decisions,
    validate_presentation_method_keys,
)

_TRUE_ENV_VALUES = {"1", "true", "yes", "on"}


class MethodRegistrationError(ValueError):
    """Raised when a method pack violates the startup registry contract."""


def _env_flag_enabled(name: str) -> bool:
    return str(os.environ.get(name, "") or "").strip().lower() in _TRUE_ENV_VALUES


def _method_is_visible(method: BaseCVMethod) -> bool:
    if not bool(getattr(method, "dev_only", False)):
        return True
    env_name = str(getattr(method, "dev_feature_env", "") or "").strip()
    return bool(env_name and _env_flag_enabled(env_name))


class MethodRegistry:
    def __init__(self) -> None:
        self._generation = 0
        self._by_name: Dict[AppMode, Dict[str, BaseCVMethod]] = {
            mode: {} for mode in AppMode
        }
        self._by_step_type: Dict[AppMode, Dict[str, BaseCVMethod]] = {
            mode: {} for mode in AppMode
        }
        self._default_pipeline_steps: Dict[AppMode, tuple[str, ...]] = {
            mode: () for mode in AppMode
        }

    def register(
        self,
        method: BaseCVMethod,
        *,
        modes: Iterable[AppMode | str] = (AppMode.GENERAL,),
    ) -> None:
        name = str(getattr(method, "name", "") or "").strip()
        if not name:
            raise MethodRegistrationError("CV method name must not be empty.")
        step_type = str(getattr(method, "step_type", "") or "").strip()
        resolved_modes = tuple(parse_app_mode(mode) for mode in modes)
        if not resolved_modes:
            raise MethodRegistrationError(
                f"CV method {name!r} must be registered in at least one mode."
            )
        try:
            method.get_descriptor()
            if step_type:
                definition = method.get_step_definition()
                if definition is None or definition.type != step_type:
                    raise ValueError("step definition does not match step_type")
        except Exception as exc:
            raise MethodRegistrationError(
                f"CV method {name!r} has an invalid descriptor/schema: {exc}"
            ) from exc

        for mode in resolved_modes:
            existing_name = self._by_name[mode].get(name)
            if existing_name is not None and existing_name is not method:
                raise MethodRegistrationError(
                    f"Duplicate CV method name {name!r} in {mode.value!r} mode."
                )
            if step_type:
                existing_step = self._by_step_type[mode].get(step_type)
                if existing_step is not None and existing_step is not method:
                    raise MethodRegistrationError(
                        f"Duplicate CV step_type {step_type!r} in {mode.value!r} mode."
                    )
        for mode in resolved_modes:
            self._by_name[mode][name] = method
            if step_type:
                self._by_step_type[mode][step_type] = method
        self._generation += 1

    def set_default_pipeline_steps(
        self,
        step_types: Iterable[str],
        *,
        cv_mode: AppMode | str,
    ) -> None:
        """Publish a mode-owned default chain at the composition boundary."""

        mode = parse_app_mode(cv_mode)
        normalized = tuple(
            str(step_type or "").strip()
            for step_type in tuple(step_types or ())
            if str(step_type or "").strip()
        )
        if len(set(normalized)) != len(normalized):
            raise MethodRegistrationError(
                f"Default pipeline for {mode.value!r} contains duplicates."
            )
        missing = tuple(
            step_type
            for step_type in normalized
            if step_type not in self._by_step_type[mode]
        )
        if missing:
            raise MethodRegistrationError(
                f"Default pipeline for {mode.value!r} references "
                f"unregistered steps: {', '.join(missing)}."
            )
        if self._default_pipeline_steps[mode] == normalized:
            return
        self._default_pipeline_steps[mode] = normalized
        self._generation += 1

    def default_pipeline_steps(
        self,
        *,
        cv_mode: AppMode | str,
    ) -> tuple[str, ...]:
        return tuple(self._default_pipeline_steps[parse_app_mode(cv_mode)])

    def cache_token(
        self,
        *,
        cv_mode: AppMode | str = AppMode.GENERAL,
    ) -> tuple[object, ...]:
        """Return a process-local token for catalog/runtime cache invalidation."""

        resolved_mode = parse_app_mode(cv_mode)
        registrations = tuple(
            sorted(
                (
                    str(name or ""),
                    str(getattr(method, "step_type", "") or ""),
                    id(method),
                    _method_is_visible(method),
                    # The graph catalog caches translated descriptors. Qt can
                    # switch languages without replacing any registered method.
                    str(getattr(method, "display_name", "") or ""),
                )
                for name, method in self._by_name[resolved_mode].items()
            )
        )
        return (
            self._generation,
            resolved_mode.value,
            registrations,
        )

    def get_method(
        self,
        name: str,
        *,
        cv_mode: AppMode | str = AppMode.GENERAL,
    ) -> Optional[BaseCVMethod]:
        method = self._by_name[parse_app_mode(cv_mode)].get(str(name or "").strip())
        return method if method is not None and _method_is_visible(method) else None

    def get_method_by_step_type(
        self,
        step_type: str,
        *,
        cv_mode: AppMode | str = AppMode.GENERAL,
    ) -> Optional[BaseCVMethod]:
        method = self._by_step_type[parse_app_mode(cv_mode)].get(
            str(step_type or "").strip()
        )
        return method if method is not None and _method_is_visible(method) else None

    def get_all_methods(
        self,
        *,
        cv_mode: AppMode | str = AppMode.GENERAL,
    ) -> List[BaseCVMethod]:
        return [
            method
            for method in self._by_name[parse_app_mode(cv_mode)].values()
            if _method_is_visible(method)
        ]


_active_registry: MethodRegistry | None = None


def configure_method_registry(registry: MethodRegistry) -> None:
    global _active_registry
    if not isinstance(registry, MethodRegistry):
        raise TypeError("CV method registry must use MethodRegistry.")
    _active_registry = registry


def active_method_registry() -> MethodRegistry:
    if _active_registry is None:
        raise RuntimeError("CV method registry was not configured by composition.")
    return _active_registry


def method_registry_cache_token(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> tuple[object, ...]:
    registry = active_method_registry()
    return (
        registry,
        *registry.cache_token(cv_mode=cv_mode),
    )


def default_pipeline_step_types(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> tuple[str, ...]:
    return active_method_registry().default_pipeline_steps(cv_mode=cv_mode)


def register_method(
    method: BaseCVMethod,
    *,
    modes: Iterable[AppMode | str] = (AppMode.GENERAL,),
) -> None:
    active_method_registry().register(method, modes=modes)


def get_method(
    name: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Optional[BaseCVMethod]:
    if str(name).startswith("custom-method:"):
        # Saved choices share a finite implementation. Execution uses the
        # captured params, never a mutable library lookup in the worker.
        from ...programmable.presets import method_for_preset_key
        return method_for_preset_key(name, cv_mode=cv_mode)
    return active_method_registry().get_method(name, cv_mode=cv_mode)


def get_method_by_step_type(
    step_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Optional[BaseCVMethod]:
    return active_method_registry().get_method_by_step_type(
        step_type,
        cv_mode=cv_mode,
    )


def get_all_methods(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> List[BaseCVMethod]:
    return active_method_registry().get_all_methods(cv_mode=cv_mode)


def get_method_descriptor(
    name: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Optional[CVMethodDescriptor]:
    method = get_method(name, cv_mode=cv_mode)
    return method.get_descriptor() if method is not None else None


def get_method_descriptor_by_step_type(
    step_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Optional[CVMethodDescriptor]:
    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    return method.get_descriptor() if method is not None else None


def get_all_descriptors(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> List[CVMethodDescriptor]:
    return [method.get_descriptor() for method in get_all_methods(cv_mode=cv_mode)]


def get_presentation_catalog_decisions(
    *, cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, CVPresentationEligibility]:
    """Return an explicit allow/reject decision for every visible method."""
    return dict(presentation_catalog_decisions(get_all_descriptors(cv_mode=cv_mode)))


def validate_presentation_method_sequence(
    method_keys: Iterable[str],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> CVPresentationEligibility:
    return validate_presentation_method_keys(
        method_keys,
        lambda key: (
            get_method_descriptor_by_step_type(key, cv_mode=cv_mode)
            or get_method_descriptor(key, cv_mode=cv_mode)
        ),
    )


def get_pipeline_methods(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> List[BaseCVMethod]:
    return [
        method
        for method in get_all_methods(cv_mode=cv_mode)
        if bool(getattr(method.get_descriptor(), "supports_pipeline", False))
        and str(getattr(method, "step_type", "") or "").strip()
    ]


def get_methods_by_family(
    family: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> List[BaseCVMethod]:
    expected = str(getattr(family, "value", family) or "").strip()
    return [
        method
        for method in get_all_methods(cv_mode=cv_mode)
        if str(
            getattr(
                getattr(method.get_descriptor(), "family", ""),
                "value",
                getattr(method.get_descriptor(), "family", ""),
            )
            or ""
        )
        == expected
    ]


def get_pipeline_compatible_methods(
    previous_step_type: Optional[str] = None,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> List[BaseCVMethod]:
    if not previous_step_type:
        return get_pipeline_methods(cv_mode=cv_mode)
    previous = get_method_descriptor_by_step_type(
        previous_step_type,
        cv_mode=cv_mode,
    )
    if previous is None:
        return get_pipeline_methods(cv_mode=cv_mode)
    if bool(getattr(previous, "terminal_in_pipeline", False)):
        return []
    produced = set(previous.output_kinds())
    produced.add(CVDataKind.IMAGE.value)
    compatible: List[BaseCVMethod] = []
    for method in get_pipeline_methods(cv_mode=cv_mode):
        descriptor = method.get_descriptor()
        required = {
            str(getattr(port.kind, "value", port.kind))
            for port in descriptor.inputs
            if not getattr(port, "optional", False)
        }
        if not required or required.intersection(produced):
            compatible.append(method)
    return compatible
