"""Disposable, opt-in Codex App Server availability probe.

This package is intentionally not wired into the default code-tool registry.
It exists to measure the installed Codex binary and its protocol surface before
we choose an App Server transport for production.
"""

from .probe import (
    AppServerProbeResult,
    AppServerSchemaResult,
    resolve_codex_executable,
    probe_codex_app_server,
    probe_initialize,
    probe_schema,
)

__all__ = [
    "AppServerProbeResult",
    "AppServerSchemaResult",
    "resolve_codex_executable",
    "probe_codex_app_server",
    "probe_initialize",
    "probe_schema",
]
