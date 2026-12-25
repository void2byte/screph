"""Bounded, read-only diagnostics of live plugin hosts; no lifecycle authority."""
from __future__ import annotations

from heapq import nsmallest
import re
from weakref import WeakKeyDictionary

from PySide6.QtCore import QObject
from shiboken6 import isValid

from utils.qt_threading import require_qt_gui_thread

MAX_ROWS = 1024
_STAGES = frozenset({"install", "refresh", "revoke", "shutdown", "cleanup", "drain"})
_ERROR_CODES = frozenset({
    "plugin_host_inactive", "plugin_widget_slot_invalid", "plugin_action_slot_invalid",
    "plugin_slot_requires_cleanup", "plugin_service_lease_limit", "plugin_service_unavailable",
    "plugin_lifecycle_requires_PluginHandle", "plugin_protected_root",
    "plugin_host_requires_gui_thread", "plugin_api_version_unsupported",
    "plugin_identity_invalid_or_duplicate", "plugin_descriptor_invalid",
    "plugin_surface_unavailable", "plugin_install_requires_PluginHandle", "plugin_drain_unknown",
    "extension_context_inactive", "extension_requires_gui_thread", "extension_widget_slot_invalid",
    "extension_action_slot_invalid", "extension_lifecycle_requires_PluginHandle",
    "extension_install_requires_PluginHandle", "extension_service_unavailable", "extension_drain_unknown",
})
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_CLASS_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_hosts = WeakKeyDictionary()


def _gui():
    if not require_qt_gui_thread("application_plugins.diagnostics"):
        raise RuntimeError("plugin_diagnostics_requires_gui_thread")


def _identifier(value, fallback="unknown"):
    return value if type(value) is str and _IDENTIFIER.fullmatch(value) else fallback


def register_host(host, *, host_kind, workspace_kind, instance_id, issues: dict) -> None:
    """Observe an existing owner without retaining its QObject or executing it."""
    _gui()
    if not isinstance(host, QObject) or not isValid(host):
        raise ValueError("plugin_diagnostic_host_invalid")
    if not isinstance(issues, dict):
        raise TypeError("plugin_diagnostic_issues_invalid")
    _hosts[host] = {
        "host_kind": _identifier(host_kind), "workspace_kind": _identifier(workspace_kind),
        "instance_id": _identifier(instance_id), "issues": issues,
    }


def record_error(issues: dict, plugin_id, stage, exc: BaseException) -> None:
    """Replace one plugin issue with safe metadata, never exception text or args."""
    _gui()
    if stage not in _STAGES:
        raise ValueError("plugin_diagnostic_stage_invalid")
    if not isinstance(issues, dict) or not isinstance(exc, BaseException):
        raise TypeError("plugin_diagnostic_issue_invalid")
    error_type = type(exc).__name__
    if not _CLASS_NAME.fullmatch(error_type):
        error_type = "Exception"
    # Recognize only finite owner codes; suffixes may contain paths or document text.
    args = BaseException.args.__get__(exc)
    code = args[0].partition(":")[0] if args and type(args[0]) is str else ""
    issues[_identifier(plugin_id, "invalid")] = {
        "stage": stage, "error_type": error_type,
        "error_code": code if code in _ERROR_CODES else "plugin_" + stage + "_failed",
    }


def runtime_diagnostics() -> list[dict]:
    """Return detached JSON rows for valid, undrained hosts on the GUI thread."""
    _gui()

    def rows():
        for host, metadata in _hosts.items():
            if not isValid(host) or getattr(host, "_drained", False):
                continue
            for plugin_id, issue in metadata["issues"].items():
                if not isinstance(issue, dict) or issue.get("stage") not in _STAGES:
                    continue
                stage = issue["stage"]
                error_type = issue.get("error_type")
                error_code = issue.get("error_code")
                yield {
                    "plugin_id": _identifier(plugin_id, "invalid"),
                    "host_kind": metadata["host_kind"],
                    "workspace_kind": metadata["workspace_kind"],
                    "instance_id": metadata["instance_id"], "stage": stage,
                    "error_type": error_type if type(error_type) is str and _CLASS_NAME.fullmatch(error_type) else "Exception",
                    "error_code": error_code if type(error_code) is str and error_code in _ERROR_CODES else "plugin_" + stage + "_failed",
                }

    return nsmallest(MAX_ROWS, rows(), key=lambda row: (
        row["plugin_id"], row["host_kind"], row["workspace_kind"], row["instance_id"], row["stage"]))


__all__ = ["register_host", "record_error", "runtime_diagnostics"]
