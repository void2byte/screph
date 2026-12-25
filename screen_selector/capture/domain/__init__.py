"""Capture domain exports; pure contracts do not load Qt or image runtimes."""

from importlib import import_module


_EXPORT_MODULES = {
    "FrameManager": ".frame_manager",
    "ActionFrameIndex": ".action_frame_index",
    "ActionFrameRecord": ".action_frame_index",
    "StatisticsManager": ".statistics_manager",
    **dict.fromkeys(
        (
            "ActionCvConsumerSettings", "ActionSequenceSettings",
            "ActionTimelineSettings", "AutomationContextSettings",
            "CaptureScopeSettings", "CaptureSettings", "CapturePrivacySettings",
            "ImageSeriesSettings", "InputDiagnosticsSettings",
            "UserActionLoggingSettings",
        ),
        ".capture_settings",
    ),
}
__all__ = list(_EXPORT_MODULES)


def __getattr__(name):
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name, __name__), name)
    globals()[name] = value
    return value
