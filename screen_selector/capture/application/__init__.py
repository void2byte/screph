"""Capture application services exposed without eager UI/backend imports."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "RecordingController": (".recording_controller", "RecordingController"),
    "PollingUserActionEventStream": (
        ".action_event_stream",
        "PollingUserActionEventStream",
    ),
    "Win32LowLevelHookUserActionEventStream": (
        ".action_event_stream",
        "Win32LowLevelHookUserActionEventStream",
    ),
    "Win32RawInputUserActionEventStream": (
        ".action_event_stream",
        "Win32RawInputUserActionEventStream",
    ),
    "UserActionEvent": (".action_event_stream", "UserActionEvent"),
    "ActionSequenceCaptureController": (
        ".action_sequence_capture_controller",
        "ActionSequenceCaptureController",
    ),
    "ActionCvConsumerController": (
        ".action_cv_consumer_controller",
        "ActionCvConsumerController",
    ),
    "ActionCvConsumerWorker": (
        ".action_cv_consumer_controller",
        "ActionCvConsumerWorker",
    ),
    "AutomationContextExporter": (
        ".automation_context_exporter",
        "AutomationContextExporter",
    ),
    "AutomationContextExportResult": (
        ".automation_context_exporter",
        "AutomationContextExportResult",
    ),
    "AutomationRedactionPolicy": (
        ".automation_redaction",
        "AutomationRedactionPolicy",
    ),
    "AutomationRedactionResult": (
        ".automation_redaction",
        "AutomationRedactionResult",
    ),
    "AutomationRedactor": (".automation_redaction", "AutomationRedactor"),
    "PlaybackController": (".playback_controller", "PlaybackController"),
    "ExportController": (".export_controller", "ExportController"),
    "CaptureModeController": (
        ".capture_mode_controller",
        "CaptureModeController",
    ),
    "SourceController": (".source_controller", "SourceController"),
    "UserActionRecorder": (".user_action_recorder", "UserActionRecorder"),
    "CAPTURE_SOURCE_RESOLVER_ID": (
        ".source_resolver",
        "CAPTURE_SOURCE_RESOLVER_ID",
    ),
    "CaptureSourceSnapshotService": (
        ".source_resolver",
        "CaptureSourceSnapshotService",
    ),
    "CaptureSourceResolver": (
        ".source_resolver",
        "CaptureSourceResolver",
    ),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
