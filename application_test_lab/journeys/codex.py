"""Live managed Codex delivery, exact turn results and observed test budget."""

import json
import os
import subprocess
import threading


from ide_interaction.codex_cli import CodexCLIInteraction
from ide_interaction.codex_context import build_codex_file_context, code_project_overrides
from runtime.dependencies import codex as runtime

from .base import PrerequisiteUnavailable
from .delivery import save_delivery
from .llm_services import account_ready, selected, worker


def prompt_preflight(settings, workspace, model, prompt, output_tokens):
    """Render local context only. This CLI command submits no model turn."""
    with runtime.runtime_lock():
        executable = runtime.selected_executable(settings)
        runtime.probe(executable)
        command = [str(executable), "debug", "prompt-input"]
        for key, value in {"cwd": str(workspace), "sandbox_mode": "workspace-write",
                           "approval_policy": "on-request", "forced_login_method": "chatgpt",
                           "cli_auth_credentials_store": "keyring", "model": model,
                           **code_project_overrides(workspace)}.items():
            command.extend(["-c", f"{key}={json.dumps(value)}"])
        command.extend(["--", prompt])
        result = subprocess.run(command, cwd=workspace, env=runtime.child_environment(),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise PrerequisiteUnavailable("Native Codex context preflight failed; no model request was sent")
    if len(result.stdout) > 2_000_000:
        raise PrerequisiteUnavailable("Native Codex context exceeds the preview bound; no model request was sent")
    messages = json.loads(result.stdout)
    if not isinstance(messages, list):
        raise ValueError("Invalid Codex prompt preview")
    parts = [part.get("text", "") for message in messages
             for part in message.get("content", []) if part.get("type") == "input_text"]
    # Conservative visible-input byte estimate. Provider/tool schemas and later
    # file reads are absent: this is deliberately not a complete token estimate.
    return {"rendered_context_bytes": len(result.stdout), "visible_input_reservation": len(result.stdout)+output_tokens,
            "project_instructions_bytes": sum(len(part.encode("utf-8")) for part in parts
                                              if part.startswith("# AGENTS.md instructions")),
            "skill_catalog_entries": sum(part.count("(file:") for part in parts
                                        if part.startswith("<skills_instructions>")),
            "complete_request_metered": False, "model_request_sent": False}


def enforce_native_budget(preflight, limits):
    if limits.enabled and limits.total_tokens and preflight["visible_input_reservation"] > limits.total_tokens:
        raise PrerequisiteUnavailable("Native Codex preview exceeds the local test reservation; no model request was sent")


def native_codex(ex):
    if os.name != "nt":
        raise PrerequisiteUnavailable("Native Codex requires Windows")
    service, profile, model = selected(ex, role="test", channel="chatgpt")
    yield from account_ready(ex, service, profile, model)
    ex.preserve_setting("codex_cli.enabled", True)
    # This scenario qualifies the metered, managed backend, not an external UI.
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    ex.preserve_setting("codex_cli.model", model)
    for x, width in ((20, 40), (150, 90), (290, 70)):
        ex.scene.add("ordinary", (x, 30, x + width, 120), name=f"item_{width}")
    yield ex.settle()
    descriptor = save_delivery(ex, ex.output / "p", name="codex_probe")
    from screen_selector.selector.persistence.project_location import resolve_code_project_location
    location = resolve_code_project_location(descriptor)
    from runtime.dependencies import RuntimeDependencyService
    from ide_interaction.agent_handoff_v2.verification import HostVerificationExecutor, VerificationCommandResolver
    components = RuntimeDependencyService(settings_manager=service.settings_manager).load_policy()
    components["script.runtime"].update(enabled=True, selected_source="custom",
                                        custom_path=str(ex.context.python_executable))
    ex.preserve_setting("runtime_dependencies.components", components)
    check = VerificationCommandResolver(settings_manager=service.settings_manager).resolve(
        language="python", primary_file="main.py", workspace=location.workspace_root)
    ex.final_evidence["verification_contract"] = check.contract
    if not check.available:
        raise PrerequisiteUnavailable(check.contract["reason"])
    adapter = CodexCLIInteraction(settings_manager=service.settings_manager)
    closed = threading.Event()
    def checkpoint():
        if closed.is_set() or ex.cancel_requested:
            from llm.core.errors import LLMCancelledError
            raise LLMCancelledError()
    def cleanup():
        closed.set()
        if adapter.last_session:
            adapter.last_session.stop()
            adapter.last_session.join(5)
            if not adapter.last_session.done:
                raise RuntimeError("Task-owned native coding session did not stop")
            state = adapter.last_session.snapshot()
            ex.final_evidence["native_session"] = {k:state[k] for k in
                ("status", "model", "thread_id", "turn_id", "usage", "changes", "error_code", "tool_count", "sandbox", "workspace_check")}
    ex.defer(cleanup)
    objective = ("Create main.py. Read the supplied canonical project JSON from disk and implement "
                 "element_widths(project_path): return the widths of all GUI elements as a sorted list. "
                 "Use actual geometry data; do not hardcode this fixture. Do not install dependencies or perform input actions. "
                 "Report the files changed and checks run.")
    from llm.core.errors import LLMError
    try:
        request = yield from worker(ex, lambda: adapter._send(workspace=location.workspace_root,
            checkpoint=checkpoint,
            project_json_path=location.canonical_path, guide_path=descriptor.parent / "AGENT_INSTRUCTIONS.md",
            objective=objective, model=model,
            session_options={"cancelled": lambda: ex.cancel_requested or closed.is_set(), "approve": lambda _: False,
                             "timeout": ex.context.model_budget.limits.native_request_seconds}), operation="codex.turn_start")
    except LLMError as error:
        if error.code == "coding_workspace_unavailable":
            raise PrerequisiteUnavailable(str(error)) from error
        raise
    session = adapter.last_session
    from ide_interaction.codex_session_ui import show_coding_session
    dialog = show_coding_session(ex.selector, location.workspace_root)
    if dialog is not None:
        ex.defer(dialog.close)
    yield ex.wait(lambda: session.done, "Native Codex returned the terminal result", ex.context.model_budget.limits.native_request_seconds+10)
    state = session.snapshot()
    ex.final_evidence.update(request_path=str(request), native_session={k:state[k] for k in
        ("status","model","thread_id","turn_id","usage","changes","error_code","tool_count")},
        budget_precision="provider usage, output bytes and deadline; best effort, no per-model-step admission")
    ex.check("Native Codex completed its real coding turn", "completed", state["status"], matches=state["status"] == "completed")
    ex.check("Native coding model matches the selected model", model, state["model"], matches=model == state["model"])
    entry = location.workspace_root / "main.py"
    ex.check("Native agent produced the primary program", True, entry.is_file(), matches=entry.is_file())
    result = yield from worker(ex, lambda: HostVerificationExecutor(workspace=location.workspace_root,
        settings_manager=service.settings_manager).execute(task_target={"primary_file":"main.py"},
        verification=[check.contract]), operation="codex.program_syntax")
    ex.final_evidence["verification"] = list(result)
    ex.check("Generated program passes the declared host syntax check", 0, result[0].get("exit_code"), matches=result[0].get("passed") is True)
    yield from account_ready(ex, service, profile, model)
