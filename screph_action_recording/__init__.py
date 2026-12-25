"""Screph action recording: user actions on a window of this or another machine, with screenshots.

Every action gets its frames: the window before it, at it and after it. Frames, events and the
index that connects them are written into one folder while the recording runs.

``start_recording`` runs a recording in a process of its own and returns its control handle.
``python -m screph_action_recording`` offers the same from the command line. No Qt, no Screph
settings and no project are involved.
"""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "start_recording": "session",
    "RecordingSession": "session",
    "RecordingFailed": "session",
    "list_windows": "session",
    "LocalMachine": "machines",
    "SshMachine": "machines",
    "CommandMachine": "machines",
    "WindowChoice": "window_source",
    "RecordingOptions": "options",
    "ActionRecorder": "recorder",
    "ActionSequence": "sequence",
    "TakenFrame": "sequence",
    "RecordingFolder": "folder",
    "UserActionEvent": "events",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    try:
        module = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    return getattr(import_module(f"{__name__}.{module}"), name)
