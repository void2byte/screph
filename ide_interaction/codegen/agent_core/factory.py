from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .openhands_backend import OpenHandsCodegenChatBackend
from .openhands_probe import probe_openhands_runtime
from llm.core.codegen_selection import resolve_codegen_backend


@dataclass(frozen=True)
class AgentRuntimeSelectionDiagnostics:
    requested: bool
    requested_backend: str
    vendored_sdk_present: bool
    runtime_source: str
    runtime_ready: bool
    selected_backend: str
    reasons: tuple[str, ...]
    missing_modules: tuple[str, ...]
    import_error: str


def inspect_agent_runtime_selection(
    *,
    preferred_backend: str = "",
    settings_manager=None,
    workspace_root: Path | None = None,
) -> AgentRuntimeSelectionDiagnostics:
    _ = workspace_root
    backend = resolve_codegen_backend(settings_manager, preferred_backend)
    if backend == "unavailable":
        return AgentRuntimeSelectionDiagnostics(
            requested=True, requested_backend=backend, vendored_sdk_present=False,
            runtime_source="", runtime_ready=False, selected_backend="unavailable",
            reasons=("codegen_connection_missing",), missing_modules=(), import_error="",
        )
    if backend == "codex":
        from runtime.dependencies.codex import selected_executable
        try:
            executable = selected_executable(settings_manager)
            ready = executable.is_file()
            reason, error = ("codex_ready" if ready else "codex_runtime_missing"), ""
        except Exception as exc:
            ready, reason, error = False, "codex_runtime_unavailable", str(exc)
        return AgentRuntimeSelectionDiagnostics(
            requested=True, requested_backend=backend, vendored_sdk_present=False,
            runtime_source="native", runtime_ready=ready,
            selected_backend=backend if ready else "unavailable",
            reasons=(reason,), missing_modules=(), import_error=error,
        )
    probe = probe_openhands_runtime(try_import=True)
    runtime_source_present = probe.layout.present
    runtime_source = str(getattr(probe.layout, "source", "") or "unknown")
    runtime_ready = probe.runtime_ready
    missing_modules = tuple(probe.missing_required_imports)
    import_error = probe.import_error
    reasons: list[str] = []
    selected_backend = "unavailable"
    if not runtime_source_present:
        reasons.append("openhands_runtime_missing")
    elif missing_modules:
        reasons.append("missing_dependencies")
    elif not runtime_ready:
        reasons.append("runtime_import_failed")
    else:
        selected_backend = "openhands"
        reasons.append("openhands_ready")

    return AgentRuntimeSelectionDiagnostics(
        requested=True,
        requested_backend="openhands",
        vendored_sdk_present=runtime_source_present,
        runtime_source=runtime_source,
        runtime_ready=runtime_ready,
        selected_backend=selected_backend,
        reasons=tuple(reasons),
        missing_modules=missing_modules,
        import_error=import_error,
    )


def create_chat_backend(
    *,
    project_json: Path | None,
    output_dir: Path | None,
    settings_manager,
    preferred_backend: str = "",
):
    diagnostics = inspect_agent_runtime_selection(
        preferred_backend=preferred_backend,
        settings_manager=settings_manager,
    )
    if diagnostics.selected_backend == "openhands":
        return OpenHandsCodegenChatBackend(
            project_json=project_json,
            output_dir=output_dir,
            settings_manager=settings_manager,
        )
    if diagnostics.selected_backend == "codex":
        from .codex_backend import CodexCodegenChatBackend
        return CodexCodegenChatBackend(project_json=project_json, output_dir=output_dir,
                                      settings_manager=settings_manager)
    details: list[str] = [f"{diagnostics.requested_backend} runtime is required but unavailable."]
    if diagnostics.missing_modules:
        details.append("Missing modules: " + ", ".join(diagnostics.missing_modules))
    if diagnostics.import_error:
        details.append("Import error: " + diagnostics.import_error)
    raise RuntimeError(" ".join(details))
