"""Discover application-owned local MCP endpoints, never another task's lease.

This stdlib sidecar contains no credentials. A candidate must answer an
authenticated status request with the exact instance and PID it published; one
that is too busy to report must accept the key published beside them, and one
that gives no answer at all must at least have a running process.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import stat
import tempfile

if __package__:
    from .client import ApplicationClosed, ClientError, ResultUnknown, ScrephClient, call_kind, client_label
    from .client import CLIENT_INFO_META_KEY, PROTOCOL_VERSION_META_KEY
    from .connection import ConnectionError
    from .workspace_router import MODERN_VERSIONS, SERVER_INFO, WorkspaceRouter
else:
    from client import ApplicationClosed, ClientError, ResultUnknown, ScrephClient, call_kind, client_label
    from client import CLIENT_INFO_META_KEY, PROTOCOL_VERSION_META_KEY
    from connection import ConnectionError
    from workspace_router import MODERN_VERSIONS, SERVER_INFO, WorkspaceRouter


INSTANCE_PATTERN = re.compile(r"[a-f0-9]{32}")
MAX_METADATA_BYTES = 256 * 1024
MAX_INSTANCES = 128
INSTANCES_PARTS = ("runtime", "ai_assistant", "external", "application", "instances")
BUSY_CODES = frozenset({"agent.control.busy", "agent.control.ui_busy"})
# A client gives its server little time to start. The published catalog answers instead of a slow application.
HANDSHAKE_SECONDS = 10
NEXT_STEP = ("Call screph_app_instances, then screph_app_connect with the instance_id to work with. "
             "When none is running, start Screph or ask the user to open it.")


def application_instances_root(data_root: str | Path) -> Path:
    root = Path(data_root).expanduser()
    if not root.is_absolute():
        raise ValueError("Screph data directory must be absolute.")
    return root.joinpath(*INSTANCES_PARTS)


def create_application_directory(data_root: str | Path) -> Path:
    root = application_instances_root(data_root)
    _reject_links(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return Path(tempfile.mkdtemp(prefix="instance-", dir=root))


def _reject_links(path: Path) -> None:
    for item in (path, *path.parents):
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
            raise ValueError("Screph application discovery cannot traverse links.")


def _read_metadata(path: Path):
    _reject_links(path)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_METADATA_BYTES:
            raise ValueError("Invalid Screph application metadata.")
        raw = stream.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("Invalid Screph application metadata.")
    return json.loads(raw)


def publish_catalog(directory: Path, instructions: str, tools) -> None:
    """Keep the tools and instructions of a discoverable instance readable after it closes.

    A failure costs a client only the tool list while Screph is closed.
    """
    if directory.parent.parts[-len(INSTANCES_PARTS):] != INSTANCES_PARTS:
        return
    path = directory.parent.with_name("catalog.json")
    temporary = None
    try:
        content = json.dumps({"instructions": instructions, "tools": [
            {"name": tool.name, "description": tool.description, "inputSchema": tool.input_schema}
            for tool in tools]}, ensure_ascii=False).encode("utf-8")
        if len(content) > MAX_METADATA_BYTES:
            raise ValueError("Screph tool catalog exceeds its storage limit.")
        _reject_links(path)
        descriptor, temporary = tempfile.mkstemp(prefix=".catalog-", dir=path.parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError, TypeError):
        logging.getLogger(__name__).warning("Screph tool catalog was not published", exc_info=True)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def read_catalog(data_root: str | Path) -> dict:
    """The catalog of the last started application, without tools when there is none."""
    try:
        value = _read_metadata(application_instances_root(data_root).with_name("catalog.json"))
        if (isinstance(value["instructions"], str) and isinstance(value["tools"], list)
                and all(isinstance(tool["name"], str) and isinstance(tool["description"], str)
                        and isinstance(tool["inputSchema"], dict) for tool in value["tools"])):
            return {"instructions": value["instructions"], "tools": value["tools"]}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return {"instructions": "No Screph instance is selected. " + NEXT_STEP, "tools": []}


@dataclass(frozen=True)
class ApplicationInstance:
    instance_id: str
    pid: int
    ui_ready: bool
    directory: Path

    @property
    def descriptor(self) -> Path:
        return self.directory / "connection.json"

    def summary(self) -> dict:
        return {"instance_id": self.instance_id, "pid": self.pid,
                "ui_ready": self.ui_ready, "control_dir": str(self.directory)}


def discover_applications(data_root: str | Path, *, timeout: float = 2) -> tuple[ApplicationInstance, ...]:
    """Read only the application registry and probe status; never select newest.

    A crashed or revoked endpoint is omitted. No files are removed and no task,
    permission, model or subscription is changed by discovery.
    """
    if not 0 < timeout <= 30:
        raise ValueError("Discovery timeout must be between 0 and 30 seconds.")
    root = application_instances_root(data_root)
    _reject_links(root)
    if not root.exists():
        return ()
    published = []
    for directory in root.glob("instance-*"):
        try:
            published.append(((directory / "connection.json").stat().st_mtime, directory))
        except OSError:  # closed
            continue
    if not published:
        return ()
    # Crashed instances leave their directories behind, so the oldest ones over the limit are not asked.
    candidates = [directory for _time, directory in sorted(published, reverse=True)[:MAX_INSTANCES]]
    # The endpoint of a crashed instance takes the whole timeout, so they are asked together.
    with ThreadPoolExecutor(max_workers=16) as pool:
        found = pool.map(lambda directory: _probe(directory, timeout), sorted(candidates))
        return tuple(item for item in found if item is not None)


def _probe(directory: Path, timeout: float) -> ApplicationInstance | None:
    try:
        _reject_links(directory)
        _reject_links(directory / "connection.json")
        if os.name != "nt":
            info = directory.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                return None
        value = _read_metadata(directory / "application.json")
        identity, pid, ui_ready = value["instance_id"], value["pid"], value.get("ui_ready")
        if (value.get("discovery_version") != 1 or not isinstance(identity, str)
                or not INSTANCE_PATTERN.fullmatch(identity) or type(pid) is not int or pid <= 0):
            return None
        client = ScrephClient(directory / "connection.json", timeout=timeout)
        status = _read_status(client)
        if status is None or status.get("error_code") in BUSY_CODES:
            if not _still_running(client, pid):
                return None
        elif (status.get("instance_id") != identity or status.get("pid") != pid
                or status.get("status") not in {"ready", "starting"}):
            return None
        else:
            ui_ready = status.get("ui_ready")
        return ApplicationInstance(identity, pid, bool(ui_ready), directory)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, ClientError, ConnectionError):
        return None


def _still_running(client: ScrephClient, pid: int) -> bool:
    """Whether an instance that reported nothing is there; another program can have the port of a crashed one."""
    accepted = client.signal("alive")
    return _process_runs(pid) if accepted is None else accepted


def _process_runs(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, OverflowError):
            return False
        except OSError:  # it runs, but belongs to another user
            pass
        return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    process = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not process:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such process
    try:
        return kernel.WaitForSingleObject(process, 0) != 0  # 0: it has ended, but somebody holds its handle
    finally:
        kernel.CloseHandle(process)


def _read_status(client: ScrephClient) -> dict | None:
    """The application's own status, or None when it gave no answer in time."""
    try:
        result = client.tool("screph_app_status")
    except ResultUnknown:
        return None
    text, = [item["text"] for item in result["content"] if item.get("type") == "text"]
    status = json.loads(text)
    if result.get("isError") or not isinstance(status, dict):
        raise ValueError("Screph did not report its status.")
    return status


def select_application(data_root: str | Path, *, instance_id: str | None = None,
                       timeout: float = 2) -> ApplicationInstance:
    if instance_id is not None and not INSTANCE_PATTERN.fullmatch(instance_id):
        raise ValueError("Invalid Screph application instance ID.")
    matches = [item for item in discover_applications(data_root, timeout=timeout)
               if instance_id is None or item.instance_id == instance_id]
    if not matches:
        raise ClientError("No matching live Screph application. Start Screph and retry discovery.")
    if len(matches) != 1:
        raise ClientError("Multiple Screph applications are running; use --instance-id from discover.")
    return matches[0]


OWN_TOOLS = (
    {"name": "screph_app_instances",
     "description": "List the running Screph instances; connected marks the one that receives your other calls. "
                    "Works while Screph is closed.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "screph_app_connect",
     "description": "Select the running Screph instance that receives your other calls and read its status. "
                    "Needed after Screph was restarted and when several instances run. Tasks, revisions and "
                    "permissions of another instance do not carry over.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["instance_id"],
                     "properties": {"instance_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}}},
)


class ApplicationRelay(WorkspaceRouter):
    """A stdio process that outlives the Screph instances it works with.

    It answers two tools of its own and passes everything else to one selected
    instance. Only screph_app_connect changes the selection: a restarted
    application is never adopted silently (ADR-037).
    """

    def __init__(self, data_root: str | Path, *, instance_id: str | None = None, timeout: float = 120):
        root = application_instances_root(data_root)
        super().__init__(root, root.with_name("catalog.json"))
        self.data_root = data_root
        self.timeout = timeout
        self.client_name = ""
        self._selected = None
        self._listed = None  # tools the client knows of the application
        self._announces = False
        try:
            self._selected = select_application(data_root, instance_id=instance_id)
        except ClientError:
            pass  # None or several are running: the client chooses.

    def _catalog(self):
        return read_catalog(self.data_root)

    def lane(self, request):
        return ""

    def signal(self, kind):
        selected = self._selected
        return selected is not None and self._client(selected).signal(kind)

    def exchange(self, request, call=None):
        params = request.get("params", {})
        if (type(request.get("id")) not in (int, str) or not isinstance(params, dict)
                or not isinstance(params.get("_meta", {}), dict)):
            raise ClientError("Invalid MCP request.")
        method = request["method"]
        # Known before the first signal to the application: a client can work for minutes without a call.
        info = params.get("clientInfo") if method == "initialize" else params.get("_meta", {}).get(CLIENT_INFO_META_KEY)
        if isinstance(info, dict):
            self.client_name = client_label(info.get("name")) or self.client_name
        if method == "tools/call":
            return self._call(request, params, call)
        reply, selected = None, self._selected
        if selected is not None and method != "ping":
            client = self._client(selected, min(self.timeout, HANDSHAKE_SECONDS))
            try:
                reply = client.exchange(request, call)
            except (ClientError, ConnectionError):
                pass
            else:
                if method == "initialize":
                    self.protocol_version = client.protocol_version
        if reply is None:
            reply = super().exchange(request)
        result = reply.get("result")
        if method == "initialize" and result is not None:
            result["capabilities"] = {**result.get("capabilities", {}), "tools": {"listChanged": True}}
            self._announces = True
        elif method == "tools/list" and result is not None:
            self._listed = result["tools"]
            result["tools"] = [*self._listed, *OWN_TOOLS]
        return reply

    def _client(self, instance, timeout=None):
        client = ScrephClient(instance.descriptor, timeout=timeout or self.timeout)
        client.protocol_version = self.protocol_version
        client.client_name = self.client_name
        client.session = self.session
        return client

    def _call(self, request, params, call):
        name = params.get("name")
        if name == "screph_app_instances":
            return self._answer(request, {"instances": self._instances()})
        if name == "screph_app_connect":
            return self._connect(request, params.get("arguments"), call)
        selected = self._selected
        if selected is None:
            return self._refuse(request, "No Screph instance is selected.")
        client = self._client(selected)
        # Sent to whoever has the port of a crashed instance, a change would come back with an unknown result.
        # A client in a container does not see the process, so its absence alone is no proof.
        if not _process_runs(selected.pid) and not _still_running(client, selected.pid):
            return self._refuse(request, "The selected Screph instance is closed.")
        try:
            return client.exchange(request, call)
        except (ApplicationClosed, ConnectionError):
            return self._refuse(request, "The selected Screph instance is closed.")
        except ResultUnknown:
            if call_kind(request) != "read":
                return self._answer(request, {
                    "status": "failed", "error_code": "agent.control.result_unknown",
                    "message": "The call reached Screph, but its answer did not come back. "
                               "The change may have been made.",
                    "next": "Read the state of the document, task or operation before repeating the change."},
                    refused=True)
            if _still_running(client, selected.pid):
                raise
            return self._refuse(request, "The selected Screph instance is closed.")

    def _instances(self):
        selected = self._selected
        return [{"instance_id": item.instance_id, "pid": item.pid, "ui_ready": item.ui_ready,
                 "connected": selected is not None and item.instance_id == selected.instance_id}
                for item in discover_applications(self.data_root)]

    def _connect(self, request, arguments, call):
        wanted = arguments.get("instance_id") if isinstance(arguments, dict) else None
        chosen = next((item for item in discover_applications(self.data_root) if item.instance_id == wanted), None)
        if chosen is None:
            return self._refuse(request, "No running Screph instance has this instance_id.")
        client = self._client(chosen, min(self.timeout, HANDSHAKE_SECONDS))
        try:
            status = _read_status(client)
            tools = client.rpc("tools/list")["tools"] if self._listed is not None else None
        except (ApplicationClosed, ConnectionError):
            return self._refuse(request, "The requested Screph instance has just closed.")
        except (ClientError, ValueError, TypeError, KeyError):
            status = tools = None
        self._selected = chosen
        if (call is not None and self._announces and self._listed is not None
                and _described(tools or ()) != _described(self._listed)):
            call.notice = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        return self._answer(request, {
            "instance_id": chosen.instance_id, "pid": chosen.pid, "ui_ready": chosen.ui_ready,
            "connected": True, "application": status})

    def _refuse(self, request, message):
        """The call had no effect; the application it was meant for is not there."""
        instances = self._instances()
        return self._answer(request, {
            "status": "blocked",
            "error_code": "agent.control." + ("application_restarted" if instances else "application_closed"),
            "message": message + " Nothing was changed by this call.",
            "next": NEXT_STEP, "instances": instances}, refused=True)

    def _answer(self, request, payload, *, refused=False):
        result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                  "isError": refused}
        if request.get("params", {}).get("_meta", {}).get(PROTOCOL_VERSION_META_KEY) in MODERN_VERSIONS:
            result["resultType"] = "complete"
            result["_meta"] = {"io.modelcontextprotocol/serverInfo": dict(SERVER_INFO)}
        return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def _described(tools) -> dict:
    return {tool["name"]: (tool.get("description"), tool.get("inputSchema")) for tool in tools}
