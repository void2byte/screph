"""Explicit, per-user Windows login registration; construction and reads never write.

``enabled`` means an available command owned by this runtime is registered in
HKCU Run. Windows can delay or suppress logon execution; this is not evidence
that a login launch was qualified. No startup preference is replayed on launch.
"""

from __future__ import annotations

import builtins
from pathlib import Path
import subprocess
import sys
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import QCoreApplication

from utils.runtime_detection import is_packaged_runtime


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Screph"
MAX_COMMAND_LENGTH = 260


def _launch_argv() -> tuple[str, ...]:
    if is_packaged_runtime(module_globals=globals()):
        executable = getattr(builtins, "__nuitka_binary_exe", None) or sys.executable
        if Path(executable).name.lower() != "screph.exe":
            return ()
        return (str(executable), "--mode", "prod")
    # pythonw belongs to the same environment, never to PATH or an ambient install.
    executable = Path(sys.executable).with_name("pythonw.exe")
    main = Path(__file__).resolve().parents[1] / "main.py"
    return (str(executable), str(main), "--mode", "dev")


class LoginStartupService:
    """Manage only the exact Screph Run command for the current runtime.

    The optional inputs isolate registry and path behaviour in tests. A conflicting
    command is never replaced, even when its target is missing: ownership cannot
    be established from the value name alone.
    """

    def __init__(
        self, *, platform: str | None = None, registry: Any = None,
        argv: Sequence[str] | None = None,
    ) -> None:
        self._platform = sys.platform if platform is None else platform
        self._registry = registry
        self._argv = tuple(_launch_argv() if argv is None else argv)

    def _command(self) -> tuple[str, str]:
        if not self._argv or any(not isinstance(part, str) for part in self._argv):
            return "", QCoreApplication.translate("LoginStartupService", "The login startup command is unavailable.")
        if any('"' in part or "\x00" in part or "\n" in part or "\r" in part for part in self._argv):
            return "", QCoreApplication.translate("LoginStartupService", "The login startup command contains an invalid argument.")
        # Always quote the executable, including paths without spaces. Arguments
        # use the Windows C-runtime quoting algorithm, without a shell.
        executable, *arguments = self._argv
        command = '"' + executable + '"'
        if arguments:
            command += " " + subprocess.list2cmdline(arguments)
        if len(command) > MAX_COMMAND_LENGTH:
            return command, QCoreApplication.translate("LoginStartupService", "The Windows login startup command exceeds 260 characters.")
        targets = [executable]
        if len(arguments) >= 1 and arguments[0].lower().endswith(".py"):
            targets.append(arguments[0])
        for target in targets:
            path = Path(target)
            if not path.is_absolute() or not path.is_file():
                return command, QCoreApplication.translate("LoginStartupService", "The login startup executable or entry point is unavailable.")
        return command, ""

    def _winreg(self) -> Any:
        if self._registry is None:
            import winreg
            self._registry = winreg
        return self._registry

    def _read_value(self, registry: Any) -> tuple[Any, int] | None:
        try:
            with registry.OpenKey(registry.HKEY_CURRENT_USER, RUN_KEY, 0, registry.KEY_READ) as key:
                return registry.QueryValueEx(key, VALUE_NAME)
        except FileNotFoundError:
            return None

    def status(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "supported": self._platform == "win32", "enabled": False,
            "registered": False, "error": "",
        }
        if not result["supported"]:
            result["error"] = QCoreApplication.translate("LoginStartupService", "Login startup is supported only on Windows.")
            return result
        command, target_error = self._command()
        result["command"] = command
        try:
            registry = self._winreg()
            entry = self._read_value(registry)
        except (OSError, ImportError) as exc:
            result["error"] = QCoreApplication.translate("LoginStartupService", "Could not read Windows login startup: ") + str(exc)
            return result
        if entry is not None:
            value, value_type = entry
            if value_type != registry.REG_SZ or not command or value != command:
                result["error"] = QCoreApplication.translate("LoginStartupService", "The Screph login startup entry belongs to another command or installation.")
                return result
            result["registered"] = True
            result["enabled"] = not target_error
        result["error"] = target_error
        return result

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        """Write only following the user's explicit toggle, then read back OS state."""
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool")
        state = self.status()
        if not state["supported"]:
            return state
        command, target_error = self._command()
        if (state["error"] and not state["registered"]) or (enabled and target_error):
            return state
        try:
            registry = self._winreg()
            if enabled:
                key = registry.CreateKeyEx(
                    registry.HKEY_CURRENT_USER, RUN_KEY, 0,
                    registry.KEY_QUERY_VALUE | registry.KEY_SET_VALUE,
                )
            elif state["registered"]:
                key = registry.OpenKey(
                    registry.HKEY_CURRENT_USER, RUN_KEY, 0,
                    registry.KEY_QUERY_VALUE | registry.KEY_SET_VALUE,
                )
            else:
                return state
            with key:
                try:
                    current = registry.QueryValueEx(key, VALUE_NAME)
                except FileNotFoundError:
                    current = None
                if current is not None and current != (command, registry.REG_SZ):
                    return self.status()
                if enabled:
                    registry.SetValueEx(key, VALUE_NAME, 0, registry.REG_SZ, command)
                elif current is not None:
                    registry.DeleteValue(key, VALUE_NAME)
        except OSError as exc:
            state = self.status()
            state["error"] = QCoreApplication.translate("LoginStartupService", "Could not change Windows login startup: ") + str(exc)
            return state
        state = self.status()
        if state["enabled"] != enabled and not state["error"]:
            state["error"] = QCoreApplication.translate("LoginStartupService", "Windows login startup did not retain the requested registration.")
        return state
