from __future__ import annotations

from importlib import import_module

__all__ = [
    "TimelineHostContext",
    "TimelineImplementationFactory",
    "TimelineReadyMadeCapabilities",
    "TimelineReadyMadeStrategy",
    "TimelineToggleResolver",
    "build_default_timeline_ready_made_strategy",
    "detect_timeline_ready_made_capabilities",
    "resolve_timeline_implementation",
    "TimelineRuntimeValidationIssue",
    "TimelineRuntimeValidationReport",
    "validate_advanced_timeline_runtime",
]


def __getattr__(name: str):
    if name == "TimelineImplementationFactory":
        return import_module(".factory", __name__).TimelineImplementationFactory
    if name == "TimelineHostContext":
        return import_module(".host_context", __name__).TimelineHostContext
    if name in {
        "TimelineReadyMadeCapabilities",
        "TimelineReadyMadeStrategy",
        "build_default_timeline_ready_made_strategy",
        "detect_timeline_ready_made_capabilities",
    }:
        module = import_module(".ready_made_strategy", __name__)
        return getattr(module, name)
    if name in {"TimelineToggleResolver", "resolve_timeline_implementation"}:
        module = import_module(".toggle_resolver", __name__)
        return getattr(module, name)
    if name in {
        "TimelineRuntimeValidationIssue",
        "TimelineRuntimeValidationReport",
        "validate_advanced_timeline_runtime",
    }:
        module = import_module(".validation", __name__)
        return getattr(module, name)
    raise AttributeError(name)
