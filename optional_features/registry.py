"""Registry for optional and premium Screph feature bindings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import Generic, TypeVar

from optional_features.stubs import (
    AccountWidgetStub,
)


T = TypeVar("T")


@dataclass(frozen=True)
class FeatureClassBinding(Generic[T]):
    cls: type[T]
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class OptionalFeatureRegistry:
    account_widget: FeatureClassBinding[object]


def _feature_enabled(*env_names: str, default: bool = True) -> bool:
    for env_name in env_names:
        raw_value = str(os.environ.get(env_name, "") or "").strip().lower()
        if not raw_value:
            continue
        return raw_value not in {"0", "false", "off", "no"}
    return default


def _disabled_reason(*env_names: str) -> str:
    names = ", ".join(env_names)
    return f"Disabled by environment flag(s): {names}"


def _resolve_class_binding(
    *,
    env_names: tuple[str, ...],
    module_name: str,
    attr_name: str,
    stub_class: type[T],
) -> FeatureClassBinding[T]:
    if not _feature_enabled(*env_names):
        return FeatureClassBinding(
            cls=stub_class,
            available=False,
            reason=_disabled_reason(*env_names),
        )

    try:
        module = import_module(module_name)
        resolved_class = getattr(module, attr_name)
    except Exception as exc:
        return FeatureClassBinding(
            cls=stub_class,
            available=False,
            reason=str(exc),
        )

    return FeatureClassBinding(
        cls=resolved_class,
        available=True,
    )


@lru_cache(maxsize=1)
def get_optional_feature_registry() -> OptionalFeatureRegistry:
    return OptionalFeatureRegistry(
        account_widget=_resolve_class_binding(
            env_names=("SCREPH_ACCOUNT_ENABLED",),
            module_name="auth.account_widget",
            attr_name="ModernAccountWidget",
            stub_class=AccountWidgetStub,
        ),
    )


def clear_optional_feature_registry_cache() -> None:
    get_optional_feature_registry.cache_clear()
