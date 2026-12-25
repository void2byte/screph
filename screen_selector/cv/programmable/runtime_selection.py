"""Resolve the selected CV Python at the execution owner's boundary."""

from __future__ import annotations

from typing import Any

from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.service import RuntimeDependencyServiceError

from .code_process import CodeExecutionError, _resolve_python_executable


def selected_cv_python(
    *,
    panel: Any = None,
    python_executable: str | None = None,
) -> str:
    if python_executable is not None:
        if not isinstance(python_executable, str) or not python_executable.strip():
            raise CodeExecutionError("invalid_runtime", "python_executable must name an exact executable")
        return str(_resolve_python_executable(python_executable))
    settings_manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if settings_manager is None:
        raise CodeExecutionError("runtime_required", "Selected CV Python settings are unavailable")
    try:
        command = RuntimeDependencyService(
            settings_manager=settings_manager
        ).python_command_for_component("cv.runtime")
    except (RuntimeDependencyServiceError, OSError) as exc:
        raise CodeExecutionError(
            "runtime_unavailable", "The selected CV Python runtime is unavailable"
        ) from exc
    if len(command) != 1:
        raise CodeExecutionError(
            "runtime_invalid", "The selected CV Python runtime is not an exact executable"
        )
    return str(_resolve_python_executable(str(command[0])))
