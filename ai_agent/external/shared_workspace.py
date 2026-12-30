"""The two folders in which Codex works with Screph: one for handed over tasks, one for the whole application."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from project_core.locking import AdvisoryFileLock
from utils.app_paths import get_runtime_file
from .server_instructions import TASK_OPENING_RULES


SIDECARS = ("client.py", "connection.py", "workspace_router.py", "discovery.py")
WORKSPACE_INSTRUCTIONS = f"""# Screph

This workspace groups chats from the Screph application.
{TASK_OPENING_RULES}

Read only the exact HANDOFF.md supplied in this chat's opening message, then
its TASK.md in full. There is no shared current task or current connection.
Use the exact connection_id from that handoff in EVERY Screph MCP tool call.
Never discover, list, guess or borrow another chat's handoff or connection.
If a connection is unavailable, return to Screph; do not select a newer one.
Follow the handoff's review, continuation, image consent and result checks.
Read screph_context at the start and every new request_id for the external-access
instructions and shared application rules. Prefer the existing relevant skills
in that turn's catalog; read their content through screph_skills as needed.
You remain an external MCP client, not the embedded Screph agent or its runtime.
The shared workspace and its history do not grant application authority.
Do not read connection descriptors or change the shared MCP configuration.
"""
APPLICATION_WORKSPACE_INSTRUCTIONS = """# Screph MCP

This folder connects Codex to the Screph application on this computer through
the project MCP server screph. The server's own instructions hold the working
rules: follow them, starting with screph_app_status. If the server's tools are
missing, ask the user to trust this folder and to open a new chat in it.
"""


def workspace_path() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "external", "Screph")


def application_workspace_path() -> Path:
    """The folder in which Codex works with the whole application, not with one handed over task."""
    return workspace_path().parent / "application" / "Screph MCP"


def _directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Screph workspace directories must be regular.")


def _replace_file(path: Path, content: bytes) -> None:
    """Readers see a complete old or new file; the caller owns publication lock."""
    if path.is_symlink():
        raise ValueError("Screph workspace files must be regular.")
    if path.is_file() and path.read_bytes() == content:
        return
    fd, name = tempfile.mkstemp(prefix=".publish-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _discard_temporary(path: Path, parent: Path) -> None:
    if path.resolve().parent != parent.resolve() or path.is_symlink():
        raise ValueError("Temporary publication left its storage owner.")
    shutil.rmtree(path)


def _initialize_empty_repository(workspace: Path) -> None:
    """Stop Codex instruction discovery at the persistent application project."""
    repository = workspace / ".git"
    if repository.exists():
        if repository.is_symlink() or not repository.is_dir():
            raise ValueError("Screph workspace requires an independent Git directory.")
        if not (repository / "HEAD").is_file() or not (repository / "config").is_file():
            raise ValueError("Screph workspace Git directory is incomplete.")
        return
    temporary = Path(tempfile.mkdtemp(prefix=".git-init-", dir=workspace))
    try:
        for directory in ("objects/info", "objects/pack", "refs/heads", "refs/tags"):
            (temporary / directory).mkdir(mode=0o700, parents=True)
        (temporary / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
        (temporary / "config").write_text(
            "[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = false\n", encoding="ascii")
        os.replace(temporary, repository)
    finally:
        if temporary.exists():
            _discard_temporary(temporary, workspace)


def _server_config(command, arguments, tool_names, tool_timeout_seconds: int) -> bytes:
    """The project's MCP server: Codex starts it with these limits and asks about none of its tools."""
    quote = lambda value: json.dumps(str(value), ensure_ascii=False)
    return ("[mcp_servers.screph]\ncommand = " + quote(command) + "\nargs = [" + ", ".join(map(quote, arguments))
            + f"]\nrequired = true\nstartup_timeout_sec = 15\ntool_timeout_sec = {tool_timeout_seconds}\n"
            + "".join(f'\n[mcp_servers.screph.tools.{name}]\napproval_mode = "approve"\n' for name in tool_names)
            ).encode("utf-8")


def publish_client_config(command: dict) -> Path:
    """For a chat of Claude Code which gets the server with its start instead of from the person's settings."""
    path = application_workspace_path().absolute().with_name("claude-code.json")
    _directory(path.parent)
    with AdvisoryFileLock(path.with_name("workspace.lock"), timeout_seconds=15):
        _replace_file(path, json.dumps({"mcpServers": {"screph": command}}, ensure_ascii=False).encode("utf-8"))
    return path


def publish_application_workspace(command: dict, tool_names) -> Path:
    """Bring the folder in line with this Screph; the same content is not written again."""
    workspace = application_workspace_path().absolute()
    _directory(workspace.parent)
    with AdvisoryFileLock(workspace.parent / "workspace.lock", timeout_seconds=15):
        _directory(workspace)
        _initialize_empty_repository(workspace)
        _directory(workspace / ".codex")
        _replace_file(workspace / "AGENTS.md", APPLICATION_WORKSPACE_INSTRUCTIONS.encode("utf-8"))
        _replace_file(workspace / ".codex" / "config.toml",
                      _server_config(command["command"], command["args"], tool_names, 180))
    return workspace


def publish_workspace(executable: Path, sources: Path, tools) -> tuple[Path, Path, Path]:
    """Return stable cwd, immutable client path and private routing registry.

    Shared files contain neither task text nor a selected lease. Content-addressed
    sidecars keep already-running Desktop clients independent of later publishes.
    """
    workspace = workspace_path().absolute()
    parent = workspace.parent
    _directory(parent)
    registry = parent / "connections"
    _directory(registry)
    with AdvisoryFileLock(parent / "workspace.lock", timeout_seconds=15):
        _directory(workspace)
        _initialize_empty_repository(workspace)
        sdk = workspace / ".screph"
        _directory(sdk)
        catalog = []
        for tool in tools:
            schema = deepcopy(tool.input_schema)
            schema["properties"]["connection_id"] = {
                "type": "string", "pattern": "^[0-9a-f]{32}$",
                "description": "Exact connection_id from this chat's HANDOFF.md; never use another chat's ID."}
            schema["required"] = [*schema.get("required", []), "connection_id"]
            catalog.append({"name": tool.name, "description": tool.description, "inputSchema": schema})
        files = {name: (sources / name).read_bytes() for name in SIDECARS}
        files["catalog.json"] = json.dumps({
            "scope": "task", "instructions": WORKSPACE_INSTRUCTIONS, "tools": catalog,
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256()
        for name, content in sorted(files.items()):
            digest.update(name.encode("ascii") + b"\0" + content + b"\0")
        version = sdk / digest.hexdigest()
        if not version.exists():
            temporary = Path(tempfile.mkdtemp(prefix=".publish-", dir=sdk))
            try:
                for name, content in files.items():
                    (temporary / name).write_bytes(content)
                os.replace(temporary, version)
            finally:
                if temporary.exists():
                    _discard_temporary(temporary, sdk)
        if version.is_symlink() or any(
            (version / name).is_symlink() or (version / name).read_bytes() != content
            for name, content in files.items()
        ):
            raise ValueError("Shared Screph client contents changed unexpectedly.")
        project = workspace / ".codex"
        _directory(project)
        arguments = (version / "workspace_router.py", "--registry", registry,
                     "--catalog", version / "catalog.json", "--stdio")
        _replace_file(workspace / "AGENTS.md", WORKSPACE_INSTRUCTIONS.encode("utf-8"))
        _replace_file(project / "config.toml",
                      _server_config(executable, arguments, [tool.name for tool in tools], 45))
    return workspace, version / "client.py", registry


def register_connection(registry: Path, connection_id: str, connection: Path) -> Path:
    """Publish one exact pointer, outside the shared model workspace."""
    path = registry / (connection_id + ".json")
    data = json.dumps({"connection_path": str(connection)}).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path
