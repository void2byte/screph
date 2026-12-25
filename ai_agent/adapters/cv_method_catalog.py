"""Screph CV registry adapter for the Agent method advisory use case."""

from __future__ import annotations

from collections.abc import Sequence

from screen_selector.cv.app_mode import AppMode, parse_app_mode
from screen_selector.cv.methods.core.registry import (
    get_method,
    get_method_by_step_type,
    get_pipeline_compatible_methods,
    get_pipeline_methods,
)


class CVRegistryMethodCatalog:
    def normalize_mode(self, value: object) -> str:
        return parse_app_mode(value or AppMode.GENERAL).value

    def pipeline_methods(self, *, cv_mode: str) -> Sequence[object]:
        return get_pipeline_methods(cv_mode=cv_mode)

    def compatible_methods(
        self, previous_step_type: str, *, cv_mode: str
    ) -> Sequence[object]:
        return get_pipeline_compatible_methods(previous_step_type, cv_mode=cv_mode)

    def resolve(self, identifier: str, *, cv_mode: str) -> object | None:
        return get_method_by_step_type(identifier, cv_mode=cv_mode) or get_method(
            identifier, cv_mode=cv_mode
        )
