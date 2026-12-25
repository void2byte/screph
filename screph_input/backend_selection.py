"""Explicit process-local input backend selection.

A program may select one supported backend for its own process before the
first input, for example when its configured Arduino is absent at startup.
Persistent user settings are not written. The selection applies to
every later action snapshot and passive preflight of this process. The library
never switches backends by itself after a failure of the selected backend.
"""
import threading

from .settings import INPUT_CONNECTION_MODES

_lock = threading.Lock()
_selected = None


def configure_process_backend(connection_mode):
    """Select a backend for this process, or None to follow persistent settings."""
    global _selected
    mode = None
    if connection_mode is not None:
        mode = str(connection_mode).strip().lower()
        if mode not in INPUT_CONNECTION_MODES:
            raise ValueError(f"Unsupported input connection mode: {connection_mode!r}")
    with _lock:
        _selected = mode
    return mode


def process_backend():
    """Return the explicit process selection, or None."""
    return _selected


def apply_process_backend(settings):
    """Return a copy of a settings snapshot with the process selection applied.

    The persistent value is kept in ``_process_backend_selection`` for
    diagnostics. Applying the same selection twice is idempotent.
    """
    mode = _selected
    result = dict(settings)
    if mode is None:
        return result
    previous = result.get('_process_backend_selection')
    persistent = previous['persistent'] if isinstance(previous, dict) else settings.get('connection_mode')
    result['connection_mode'] = mode
    result['_process_backend_selection'] = dict(selected=mode, persistent=persistent)
    return result
