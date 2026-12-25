"""Deliver a private, scoped connection alongside an external agent workspace."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile
from uuid import uuid4

from .connection import remove_connection, write_connection
from .shared_workspace import SIDECARS, publish_workspace, register_connection
from utils.app_paths import get_resource_file
from utils.runtime_detection import is_packaged_runtime


def _cli_catalog_command(executable, connection, client_path, *, windows: bool) -> str:
    """Format a runnable shell command independently of TOML/JSON escaping."""
    if windows:
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        return "& " + quote(executable) + " " + quote(client_path) + " --connection " + quote(connection) + " catalog"
    return " ".join(shlex.quote(str(value)) for value in (
        executable, client_path, "--connection", connection, "catalog"))


@dataclass(frozen=True)
class ExternalHandoffBundle:
    workspace: Path
    connection_path: Path
    prompt_path: Path
    instructions_path: Path
    connection_id: str
    registration_path: Path
    client_path: Path

    @property
    def desktop_prompt(self) -> str:
        return ("Read AGENTS.md and the complete handoff at " + json.dumps(str(self.instructions_path))
                + ". Continue using the Screph MCP tools with connection_id=" + self.connection_id
                + " on every call. Use only this handoff and connection for this chat.")

    def remove_connection(self) -> None:
        try:
            self.registration_path.unlink(missing_ok=True)
        finally:
            remove_connection(self.connection_path)


def resolve_external_python(settings_manager=None, *, dependency_service=None) -> Path:
    """Resolve the existing owner-selected Python. Never installs or searches PATH."""
    if not is_packaged_runtime(module_globals=globals()):
        executable = Path(sys.executable)
    else:
        if dependency_service is None:
            from runtime.dependencies.service import RuntimeDependencyService

            dependency_service = RuntimeDependencyService(settings_manager=settings_manager)
        try:
            command = dependency_service.python_command_for_component("python.automation")
            if len(command) != 1 or not Path(command[0]).is_absolute():
                raise ValueError
            executable = Path(command[0])
        except Exception:
            raise RuntimeError(
                "External Screph access requires the selected Python runtime. "
                "Configure Python runtime in Dependencies before reconnecting.") from None
    try:
        executable = executable.resolve(strict=True)
        if not executable.is_file():
            raise ValueError
    except (OSError, ValueError):
        raise RuntimeError("The selected Python interpreter is unavailable.") from None
    return executable


def external_client_sources() -> Path:
    """The same finite sidecars for task handoff and installed-app onboarding."""
    packaged = is_packaged_runtime(module_globals=globals())
    sources = get_resource_file("ai_agent", "external") if packaged else Path(__file__).parent
    for name in SIDECARS:
        if not (sources / name).is_file():
            raise RuntimeError("Standalone Screph client sources are unavailable in this installation.")
    return sources


def create_handoff_bundle(root, config, prompt_text: str, *, python_executable=None,
                          settings_manager=None) -> ExternalHandoffBundle:
    """Keep task/lease private to this delivery and reuse the application Desktop project."""
    if not isinstance(prompt_text, str) or "\x00" in prompt_text:
        raise ValueError("A complete text task is required.")
    executable = (resolve_external_python(settings_manager) if python_executable is None
                  else Path(python_executable).resolve(strict=True))
    if not executable.is_file():
        raise ValueError("Python interpreter is unavailable.")
    sources = external_client_sources()
    root = Path(root).absolute()
    root.mkdir(parents=True, exist_ok=True)
    delivery = Path(tempfile.mkdtemp(prefix="screph-external-", dir=root))
    connection = delivery / "private" / "connection.json"
    registration = None
    try:
        write_connection(connection, config)
        from .session import external_catalog
        workspace, client_path, registry = publish_workspace(executable, sources, external_catalog())
        connection_id = uuid4().hex
        prompt_path = delivery / "TASK.md"
        prompt_path.write_text(prompt_text, encoding="utf-8")
        instructions_path = delivery / "HANDOFF.md"
        instructions_path.write_text(
            "# Screph application task\n\n"
            "Read the exact task file " + json.dumps(str(prompt_path)) + " in full. Its user constraints must not be truncated.\n"
            "Use connection_id=" + connection_id + " in EVERY MCP call, including context, catalog, status and finish. "
            "Never switch to another connection, list other handoffs or select the latest task. "
            "The CLI below is already bound to this connection and needs no selector.\n"
            "The screph MCP server connects to the running Screph application using a revocable lease. "
            "Codex loads project MCP configuration only after this workspace is trusted.\n"
            "Start with screph_context and screph_status, then read screph_catalog for current schemas. "
            "Whenever screph_status.request_id changes for a continuation, reread screph_context "
            "and screph_catalog before choosing another tool. "
            "Call domain tools through screph_call with name and arguments; screph_skills supplies skills. "
            "Follow owner revisions, image consent, preview and confirmation requirements. "
            "A prepared proposal is not an applied result. Inspect status and owner receipts before reporting its outcome. "
            "Use screph_finish to report the outcome after checking actual owner results. "
            "Stop in Screph revokes access; a new lease requires user re-entry through Screph.\n\n"
            "## Review and continuation\n\n"
            "After a preview or awaiting_review result, keep the current Desktop turn active. "
            "Do not end the turn with a request for approval, and do not call screph_finish while review or an owner job is pending. "
            "Remember the current Screph request_id as proposal_request_id. Do not repeat the mutation. "
            "Wait using sequential screph_status calls, never concurrent calls: at most 60 status polls "
            "and within the remaining task deadline/tool budget. Sleep 2-5 seconds between completed polls "
            "using the available host wait mechanism. A turn_changed response means read status again. "
            "Continue only when ready == true and request_id != proposal_request_id. Then reread screph_context "
            "and screph_catalog, check the actual approval/job receipt, and inspect the owner's current result "
            "again before reporting success. An expected delta or a preview is not that observation. "
            "If task.phase is cancelled, blocked or failed, the lease is unavailable, or the waiting budget "
            "expires, stop polling and report the actual pending/failure state in Desktop; do not claim "
            "completion, repeat the mutation or recreate a connection. "
            "Screph cannot wake an already-ended Desktop turn: further work then requires another user Send in Desktop.\n\n"
            "If MCP is unavailable, use the standalone CLI:\n\n"
            "```" + ("powershell" if os.name == "nt" else "sh") + "\n"
            + _cli_catalog_command(executable, connection, client_path, windows=os.name == "nt") + "\n```\n\n"
            "Commands: context, catalog, status, skills, finish, or call TOOL --arguments JSON. "
            "CLI output is JSON: base64 image data alone is not visual inspection. Use MCP image content "
            "or decode the returned image into a file and inspect it with your image viewer "
            "before reporting visual findings. "
            "The connection descriptor is private transport data. Never read, copy, print, "
            "or include it in prompts, logs, project files or personal Codex configuration.\n",
            encoding="utf-8")
        registration = register_connection(registry, connection_id, connection)
        return ExternalHandoffBundle(workspace, connection, prompt_path, instructions_path,
                                     connection_id, registration, client_path)
    except BaseException:
        # This directory is freshly created and belongs only to this failed publication.
        if registration is not None:
            registration.unlink(missing_ok=True)
        if delivery.resolve().parent != root.resolve():
            raise RuntimeError("Failed delivery left its storage owner.")
        shutil.rmtree(delivery)
        raise
