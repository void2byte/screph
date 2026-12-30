"""Standalone stdlib MCP client and stdio proxy. Never emits credentials."""

from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
from collections import deque
from copy import copy
import http.client
import itertools
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
from typing import NoReturn
from uuid import uuid4

if __package__:
    from .connection import ConnectionError, read_connection, validate_url
else:
    from connection import ConnectionError, read_connection, validate_url

MAX_REQUEST_BYTES = 8 * 1024 * 1024
# Owner-approved PNGs can be 16 MiB before base64 encoding. Preserve that
# existing image contract through HTTP and the stdio/CLI output projection.
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
ALLOWED_METHODS = frozenset({"initialize", "server/discover", "ping", "tools/list", "tools/call"})
CLIENT_NAME_HEADER = "Mcp-Client-Name"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_NAME_LIMIT = 64
PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_SESSION_HEADER = "Screph-Client-Session"
CLIENT_CALL_HEADER = "Screph-Client-Call"
CLIENT_PROCESS_HEADER = "Screph-Client-Process"  # by it the application finds the name of the chat
SIGNAL_SECONDS = 15.0
# A refused loopback connection takes Windows two seconds to report.
SIGNAL_TIMEOUT = 3.0
PARALLEL_CALLS = 16
WAIT_RELEASE_SECONDS = 3.0

STOP_TOOLS = frozenset({"screph_app_cancel_task", "screph_app_input_emergency_stop"})
# A dialog or a message can be what holds the running change, so its answer cannot wait for it.
ANSWER_TOOLS = frozenset({"screph_app_reply", "screph_app_resolve", "screph_app_dialog_respond"})
TASK_READ_TOOLS = frozenset({"screph_status", "screph_catalog", "screph_skills", "screph_context"})
VCS_READS = frozenset({"status", "preview_merge"})
# These change nothing. Every tool that is not named in the three lists counts as a change.
READ_TOOLS = frozenset({
    "screph_app_status", "screph_app_instructions", "screph_app_skills", "screph_app_view",
    "screph_app_inbox", "screph_app_input_safety", "screph_app_dialogs", "screph_app_dialog_inspect",
    "screph_app_dialog_operation_status", "screph_app_task_status", "screph_app_list_tasks",
    "screph_app_inspect_document", "screph_app_program_mode", "screph_app_list_projects",
    "screph_app_inspect_project", "screph_app_document_operation_status", "screph_app_code_instances",
    "screph_app_instances"}) | TASK_READ_TOOLS


class ClientError(RuntimeError):
    """Sanitized transport or MCP error (request is never retried automatically)."""


class ApplicationClosed(ClientError):
    """The application behind this connection is gone; the request had no effect."""


class ResultUnknown(ClientError):
    """The request was sent, but no valid answer came: a change may have been made."""


class ScrephClient:
    """One connection. Calls from several threads are independent of each other."""

    def __init__(self, connection_path, *, timeout: float = 120):
        self.connection_path = connection_path
        self.timeout = timeout
        self.protocol_version = "2025-03-26"
        self.client_name = ""  # clientInfo.name of the MCP client behind this relay
        self.session = ""  # names the stdio process; a single command has none

    def rpc(self, method: str, params=None):
        reply = self.exchange({"jsonrpc": "2.0", "id": 1, "method": method,
                               "params": {} if params is None else params})
        if "error" in reply:
            raise ClientError("Screph returned an MCP protocol error.")
        return reply["result"]

    def exchange(self, request: dict, call: StdioCall | None = None):
        """Relay the complete JSON-RPC envelope, including modern per-call metadata."""
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                or type(request.get("id")) not in (int, str)):
            raise ClientError("Invalid MCP request.")
        method = request.get("method")
        if method not in ALLOWED_METHODS:
            raise ClientError("Unsupported MCP method.")
        params = request.get("params", {})
        if not isinstance(params, dict):
            raise ClientError("MCP parameters must be an object.")
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            raise ClientError("MCP metadata must be an object.")
        version = meta.get(PROTOCOL_VERSION_META_KEY,
                           params.get("protocolVersion", self.protocol_version))
        if (not isinstance(version, str) or not version or len(version) > 100
                or any(ord(char) < 33 or ord(char) > 126 for char in version)):
            raise ClientError("Invalid MCP protocol version.")
        # The handshake names the client once; the modern envelope names it on every call.
        info = params.get("clientInfo") if method == "initialize" else meta.get(CLIENT_INFO_META_KEY)
        if isinstance(info, dict) and client_label(info.get("name")):
            self.client_name = client_label(info.get("name"))
        descriptor = read_connection(self.connection_path)  # Stop removes/revokes the descriptor.
        endpoint = validate_url(descriptor.url)
        body = json.dumps(request).encode("utf-8")
        if len(body) > MAX_REQUEST_BYTES:
            raise ClientError("MCP request exceeds the message limit.")
        if call is not None:
            call.endpoint = self
            if call.cancelled:  # withdrawn before a signal could follow it
                raise ClientError("The client withdrew this call.")
        # HTTPConnection has neither ambient proxies nor redirect following.
        transport = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=self.timeout)
        connected = False
        try:
            headers = {
                "Authorization": "Bearer " + descriptor.bearer,
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": version, "Mcp-Method": method}
            if self.client_name:
                # The application shows who works in it; the name grants nothing.
                headers[CLIENT_NAME_HEADER] = self.client_name
            if self.session:
                headers[CLIENT_SESSION_HEADER] = self.session
                headers[CLIENT_PROCESS_HEADER] = str(os.getpid())
                if call is not None:
                    headers[CLIENT_CALL_HEADER] = call.call_id
            if method == "tools/call" and isinstance(params.get("name"), str):
                name = params["name"]
                if (not name or name != name.strip() or name.startswith("=?base64?")
                        or any(ord(char) < 32 or ord(char) > 126 for char in name)):
                    name = "=?base64?" + b64encode(name.encode("utf-8")).decode("ascii") + "?="
                headers["Mcp-Name"] = name
            transport.connect()
            connected = True
            transport.request("POST", endpoint.path or "/", body=body, headers=headers)
            response = transport.getresponse()
            if response.status == 403:  # revoked, or the port now belongs to another application
                raise ApplicationClosed("Screph connection is closed; reconnect or inspect Screph status.")
            if response.status not in (200, 400):
                raise ResultUnknown("Screph connection rejected the request; reconnect or inspect Screph status.")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ResultUnknown("MCP response exceeds the message limit.")
            result = json.loads(raw)
            if (not isinstance(result, dict) or result.get("jsonrpc") != "2.0"
                    or type(result.get("id")) is not type(request["id"]) or result["id"] != request["id"]
                    or ("result" in result) == ("error" in result)):
                raise ResultUnknown("Invalid MCP response.")
            if "error" in result:
                # Preserve negotiation/error codes, without reflecting arbitrary
                # server diagnostics. The modern retry needs only supported versions.
                error = result["error"]
                if not isinstance(error, dict) or type(error.get("code")) is not int:
                    raise ResultUnknown("Invalid MCP error response.")
                safe_error = {"code": error["code"], "message": "Screph MCP request rejected."}
                supported = error.get("data", {}).get("supported") if isinstance(error.get("data"), dict) else None
                if (error["code"] == -32022 and isinstance(supported, list) and len(supported) <= 32
                        and all(isinstance(item, str) and len(item) <= 100
                                and all(33 <= ord(char) <= 126 for char in item) for item in supported)):
                    safe_error["data"] = {"supported": supported, "requested": version}
                return {"jsonrpc": "2.0", "id": request["id"], "error": safe_error}
            if method == "initialize" and isinstance(result["result"], dict):
                negotiated = result["result"].get("protocolVersion")
                if isinstance(negotiated, str) and 0 < len(negotiated) <= 100:
                    self.protocol_version = negotiated
            return result
        except ConnectionRefusedError:
            raise ApplicationClosed("Screph connection is closed; reconnect or inspect Screph status.") from None
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            failure = ResultUnknown if connected else ClientError
            raise failure("Screph transport failed; inspect connection status before retrying a change.") from None
        finally:
            transport.close()

    def signal(self, kind: str, call_id: str = "") -> bool | None:
        """Report "alive" or "bye", or withdraw a call with "cancel".

        Returns True when the application took the connection's key; one without
        a receiver answers 400, which is no failure. False: the application is
        gone, its port is closed or belongs to another program. None: no answer
        in time, so it can be either busy or gone.
        """
        try:
            descriptor = read_connection(self.connection_path)
            endpoint = validate_url(descriptor.url)
            transport = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=SIGNAL_TIMEOUT)
            try:
                transport.request("POST", "/signal/", body=json.dumps(
                    {"kind": kind, "call": call_id} if call_id else {"kind": kind}), headers={
                        "Authorization": "Bearer " + descriptor.bearer, "Content-Type": "application/json",
                        CLIENT_NAME_HEADER: self.client_name, CLIENT_SESSION_HEADER: self.session,
                        CLIENT_PROCESS_HEADER: str(os.getpid())})
                return transport.getresponse().status in (204, 400)
            finally:
                transport.close()
        except TimeoutError:
            return None
        except (ConnectionError, OSError, http.client.HTTPException):
            return False

    def lane(self, request) -> str:
        """Changes of one lane run in order; a single connection has one."""
        return ""

    def tool(self, name: str, arguments=None):
        if not isinstance(name, str) or not name or not isinstance(arguments if arguments is not None else {}, dict):
            raise ClientError("Tool name and object arguments are required.")
        params = {"name": name, "arguments": {} if arguments is None else arguments}
        # Only the calling SDK process knows its own Codex shell. A shared stdio
        # bridge passes request _meta unchanged and never inherits a launcher's chat.
        if not self.session and not self.client_name and (thread := os.environ.get("CODEX_THREAD_ID")):
            params["_meta"] = {"threadId": thread}
        return self.rpc("tools/call", params)

    def context(self, **arguments):
        return self.tool("screph_context", arguments)

    def catalog(self, **arguments):
        return self.tool("screph_catalog", arguments)

    def status(self, **arguments):
        return self.tool("screph_status", arguments)

    def call(self, tool: str, arguments=None):
        return self.tool("screph_call", {"name": tool, "arguments": {} if arguments is None else arguments})


def client_label(value) -> str:
    """A client's self-given name as a short printable ASCII label, or "" when it has none."""
    if not isinstance(value, str):
        return ""
    text = "".join(char for char in value.strip() if 32 <= ord(char) <= 126)[:CLIENT_NAME_LIMIT]
    return text.strip()


def call_kind(request: dict) -> str:
    """How a request runs: "stop" at once, "read" and "answer" beside a change, "change" in its turn."""
    params = request.get("params")
    if request["method"] != "tools/call" or not isinstance(params, dict):
        return "read"
    name, arguments = params.get("name"), params.get("arguments")
    if not isinstance(name, str):
        return "change"
    if name == "screph_app_task_tool" and isinstance(arguments, dict):
        tool = arguments.get("tool")
        return "read" if isinstance(tool, str) and tool in TASK_READ_TOOLS else "change"
    if name == "screph_app_project_vcs" and isinstance(arguments, dict):
        operation = arguments.get("operation")
        return "read" if isinstance(operation, str) and operation in VCS_READS else "change"
    return ("stop" if name in STOP_TOOLS else "answer" if name in ANSWER_TOOLS
            else "read" if name in READ_TOOLS else "change")


class StdioCall:
    """One request line of the client, until its answer is written."""

    def __init__(self, request: dict, call_id: str):
        self.request = request
        self.call_id = call_id
        params = request.get("params")
        arguments = params.get("arguments") if isinstance(params, dict) else None
        self.waits = (request["method"] == "tools/call" and isinstance(arguments, dict)
                      and params.get("name") == "screph_app_inbox" and bool(arguments.get("timeout_seconds")))
        self.started = False
        self.cancelled = False
        self.endpoint = None  # the ScrephClient that carries the call, for its withdrawal
        self.notice = None  # a notification to the client that follows the answer


class _Lane:
    """Calls that start in arrival order, at most ``limit`` at a time (None: no limit)."""

    def __init__(self, limit):
        self.limit = limit
        self.active = 0
        self.waiting = deque()


class _ClaudeChannel:
    """Wake the local Claude Code session. Only an ordinary inbox read takes a message."""

    def __init__(self):
        self.ready = False
        self._last_number = {}

    @classmethod
    def offer(cls, client, request, reply):
        params = request.get("params")
        info = params.get("clientInfo") if isinstance(params, dict) else None
        result = reply.get("result")
        if (not isinstance(info, dict) or info.get("name") != "claude-code"
                or os.environ.get("SCREPH_CLAUDE_CHANNEL") != "1" or not isinstance(result, dict)
                or not isinstance(result.get("capabilities"), dict)):
            return None
        # A shared workspace router requires an explicit connection_id for every call.
        if not isinstance(client, ScrephClient) and not hasattr(client, "data_root"):
            return None
        capabilities = result["capabilities"]
        experimental = capabilities.get("experimental", {})
        if not isinstance(experimental, dict):
            return None
        capabilities["experimental"] = {**experimental, "claude/channel": {}}
        return cls()

    def poll(self, client):
        # Freeze the selected application and bound the read without changing concurrent task calls.
        reader = copy(client)
        reader.timeout = min(SIGNAL_TIMEOUT, reader.timeout)
        try:
            query = {"jsonrpc": "2.0", "id": "screph-channel", "method": "tools/call",
                     "params": {"name": "screph_app_inbox", "arguments": {"notify": True}}}
            answer = reader.exchange(query)
            result = answer.get("result")
            if not isinstance(result, dict) or result.get("isError"):
                return
            text = result["content"][0]
            if text["type"] != "text":
                return
            rows = json.loads(text["text"])["notifications"]
        except (ClientError, ConnectionError, OSError, ValueError, RecursionError, KeyError, IndexError, TypeError):
            # A closed instance, an older broker or an invalid answer cannot break presence.
            return
        if not isinstance(rows, list):
            return
        selected = getattr(reader, "_selected", None)
        for row in rows:
            if not isinstance(row, dict):
                continue
            code, message = row.get("conversation_id"), row.get("message_id")
            if (not isinstance(code, str) or not re.fullmatch("[a-z0-9]{6}", code)
                    or not isinstance(message, str) or not re.fullmatch(code + "-[1-9][0-9]{0,15}", message)):
                continue
            if selected is not getattr(client, "_selected", None):
                return  # screph_app_connect changed the application during this read
            # The log numbers consecutive messages. A stopped conversation may temporarily disappear.
            key = getattr(selected, "instance_id", None), code
            number = int(message.rpartition("-")[2])
            if number <= self._last_number.get(key, 0):
                continue
            body = row.get("text", "")
            attachments = row.get("attachments", "")
            if not isinstance(body, str) or not isinstance(attachments, str):
                continue
            yield {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {
                "content": (f"Screph {message}. Before acting, check screph_app_inbox for conversation "
                            f"{code} and reply through screph_app_reply.\n\n{body}"
                            + (f"\n\nScreph attachments (screph_app_resolve)\n{attachments}" if attachments else "")),
                "meta": {"conversation_id": code, "message_id": message}}}
            self._last_number[key] = number


class _StdioServer:
    """Serve one client process: order, withdrawal, presence and whole output lines."""

    def __init__(self, client, target):
        self.client = client
        self.target = target
        self.code = 0
        self._state = threading.Condition()
        self._output = threading.Lock()
        self._lanes = {}
        self._open = set()  # accepted calls without a written answer
        self._ids = {}  # (type, id) -> an open call the client can still withdraw
        self._numbers = itertools.count(1)
        self._presence = None
        self._channel = None
        self._leaving = threading.Event()
        self._input_closed = self._output_closed = False

    def read(self, source):
        """Accept lines on a thread of its own: a blocked read cannot be interrupted."""
        try:
            while not self._output_closed:
                line = source.readline(MAX_REQUEST_BYTES + 1)
                if not line:
                    return
                if len(line) > MAX_REQUEST_BYTES:
                    self.code = 2  # Never parse or drain an unbounded input frame.
                    return
                self._accept(line)
        finally:
            with self._state:
                self._input_closed = True
                self._state.notify_all()

    def wait(self) -> int:
        """Finish the accepted calls after the input closes, then take leave of the application."""
        with self._state:
            self._state.wait_for(lambda: self._input_closed or self._output_closed)
            waits = [call for call in self._open if call.waits]
            for call in waits:
                if not call.started:
                    self._drop(call)
        for call in waits:
            if call.started:
                self._withdraw(call)
        with self._state:
            self._state.wait_for(lambda: self._output_closed or all(call.waits for call in self._open))
            self._state.wait_for(lambda: self._output_closed or not self._open, WAIT_RELEASE_SECONDS)
            presence = self._presence
        if presence is not None:
            self._leaving.set()
            presence.join(SIGNAL_TIMEOUT)
        return self.code

    def _accept(self, line):
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError
            method, request_id = request.get("method"), request.get("id")
            if type(request_id) not in (int, str) and request_id is not None:
                raise ValueError
            supported = method in ALLOWED_METHODS
        except (ValueError, TypeError, RecursionError):
            self._write(_error(None, -32600, "Invalid MCP request."))
            return
        if "id" not in request:
            if method == "notifications/cancelled" and isinstance(request.get("params"), dict):
                self._cancel(request["params"].get("requestId"))
            elif method == "notifications/initialized" and self._channel is not None:
                self._channel.ready = True
            return
        if not supported:
            self._write(_error(request_id, -32601, "Unsupported MCP method."))
            return
        call = StdioCall(request, str(next(self._numbers)))
        kind = "initialize" if method == "initialize" else call_kind(request)
        limit = {"stop": None, "change": 1}.get(kind, PARALLEL_CALLS)
        lane = (limit, self.client.lane(request) if kind == "change" else "")
        with self._state:
            if self._output_closed:
                return
            self._open.add(call)
            self._ids[type(request_id), request_id] = call
            if kind != "initialize":
                self._queue(call, lane, limit)
                return
            call.started = True
        self._run(call)  # Later lines rely on what initialize has negotiated.

    def _queue(self, call, key, limit):
        lane = call.lane = self._lanes.setdefault(key, _Lane(limit))
        lane.waiting.append(call)
        if lane.active != limit:
            lane.active += 1
            threading.Thread(target=self._work, args=(key, lane), daemon=True).start()

    def _work(self, key, lane):
        while True:
            with self._state:
                if not lane.waiting:
                    lane.active -= 1
                    if not lane.active:
                        del self._lanes[key]
                    return
                call = lane.waiting.popleft()
                call.started = True
            self._run(call)

    def _run(self, call):
        request = call.request
        try:
            reply = self.client.exchange(request, call)
        except Exception:  # One failed call must not stop the calls behind it.
            reply = _error(request["id"], -32000, "Screph connection unavailable or request rejected.")
        key = type(request["id"]), request["id"]
        with self._state:
            if self._ids.get(key) is call:
                del self._ids[key]
            answered = not call.cancelled
        if answered:
            if request["method"] == "initialize":
                self._channel = _ClaudeChannel.offer(self.client, request, reply)
            self._write(reply)
        if call.notice is not None:
            self._write(call.notice)
        with self._state:
            if request["method"] in ("initialize", "server/discover") and self._presence is None:
                self._presence = threading.Thread(target=self._stay_present, daemon=True)
                self._presence.start()
            self._open.discard(call)
            self._state.notify_all()

    def _cancel(self, request_id):
        if type(request_id) not in (int, str):
            return
        with self._state:
            call = self._ids.pop((type(request_id), request_id), None)
            if call is None:
                return
            call.cancelled = True
            if not call.started:
                self._drop(call)
                return
        self._withdraw(call)

    def _drop(self, call):
        call.lane.waiting.remove(call)
        self._open.discard(call)
        self._state.notify_all()

    def _withdraw(self, call):
        def send():
            # The signal can overtake its call on the way to the application, so it is repeated.
            for _attempt in range(3):
                if call.endpoint is not None:
                    call.endpoint.signal("cancel", call.call_id)
                with self._state:
                    if self._state.wait_for(lambda: call not in self._open, 1):
                        return
        threading.Thread(target=send, daemon=True).start()

    def _stay_present(self):
        while True:
            present = self.client.signal("alive")
            channel = self._channel
            if (present and channel is not None and channel.ready and not self._input_closed
                    and self.client.client_name == "claude-code"):
                for event in channel.poll(self.client):
                    if self._leaving.is_set() or self._input_closed or self._output_closed or self._channel is not channel:
                        break
                    self._write(event)
            if self._leaving.wait(SIGNAL_SECONDS):
                break
        self.client.signal("bye")

    def _write(self, message):
        data = json.dumps(message, ensure_ascii=True).encode("utf-8") + b"\n"
        if len(data) > MAX_RESPONSE_BYTES:
            data = json.dumps(_error(message["id"], -32000, "MCP response exceeds the message limit.")
                              ).encode("utf-8") + b"\n"
        try:
            with self._output:
                self.target.write(data)
                self.target.flush()
        except (OSError, ValueError):
            # The client is gone. Nobody would learn the outcome of the calls that still wait.
            with self._state:
                self._output_closed = True
                self._ids.clear()
                for lane in self._lanes.values():
                    self._open.difference_update(lane.waiting)
                    lane.waiting.clear()
                self._state.notify_all()


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve_stdio(client, source=None, target=None) -> int:
    """Relay newline-delimited MCP JSON-RPC; no stdout diagnostics or token output.

    ``client`` is a ScrephClient or a router with its own ``exchange``, ``signal(kind)`` and ``lane``.
    """
    source = source if source is not None else sys.stdin.buffer
    target = target if target is not None else sys.stdout.buffer
    client.session = uuid4().hex
    server = _StdioServer(client, target)
    threading.Thread(target=server.read, args=(source,), daemon=True).start()
    return server.wait()


def run_stdio(client) -> NoReturn:
    """Serve this process's own client and end together with it."""
    # On Windows Ctrl+C does not interrupt a main thread that waits on a lock.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    code = serve_stdio(client)
    # The reader can still be blocked on stdin, which would break interpreter shutdown.
    os._exit(code)


def save_images(result, folder: Path) -> None:
    """Put pictures into files: an agent in a terminal can open those, but not read base64."""
    for item in result.get("content", ()):
        if item.get("type") == "image" and isinstance(item.get("data"), str):
            folder.mkdir(parents=True, exist_ok=True)
            suffix = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(item.get("mimeType"), ".png")
            path = folder.resolve() / f"screph-{uuid4().hex[:12]}{suffix}"
            path.write_bytes(b64decode(item.pop("data")))
            item["file"] = str(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Use the current revocable Screph application connection.")
    location = parser.add_mutually_exclusive_group(required=True)
    location.add_argument("--connection")
    location.add_argument("--data-dir", help="Discover a local application in this Screph data directory")
    parser.add_argument("--instance-id")
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("command", choices=("catalog", "context", "status", "call", "skills", "finish", "tool"), nargs="?")
    parser.add_argument("tool", nargs="?")
    parser.add_argument("--arguments", default="{}", help="JSON; - reads it from standard input")
    parser.add_argument("--images", metavar="FOLDER", help="Save pictures of the answer there as files")
    args = parser.parse_args(argv)
    try:
        if args.stdio and args.command:
            parser.error("--stdio cannot be combined with a command")
        if args.data_dir:
            if __package__:
                from .discovery import ApplicationRelay, discover_applications, select_application
            else:
                from discovery import ApplicationRelay, discover_applications, select_application
            if args.discover:
                if args.command or args.stdio or args.instance_id:
                    parser.error("--discover cannot execute a command or select an instance")
                print(json.dumps({"instances": [item.summary() for item in discover_applications(args.data_dir)]}))
                return 0
            if args.stdio:
                return run_stdio(ApplicationRelay(args.data_dir, instance_id=args.instance_id))
            descriptor = select_application(args.data_dir, instance_id=args.instance_id).descriptor
        else:
            if args.discover or args.instance_id:
                parser.error("--discover and --instance-id require --data-dir")
            descriptor = args.connection
        client = ScrephClient(descriptor)
        if args.stdio:
            return run_stdio(client)
        if args.command is None:
            parser.error("a command or --stdio is required")
        text = args.arguments.encode("utf-8")
        if args.arguments == "-":  # Windows PowerShell takes the quotes out of JSON in an argument
            text = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(text) > MAX_REQUEST_BYTES:
            raise ClientError("Arguments exceed the message limit.")
        arguments = json.loads(text.decode("utf-8-sig"))
        if not isinstance(arguments, dict):
            raise ClientError("Arguments must be a JSON object.")
        if args.command == "tool":
            if not args.tool:
                parser.error("tool requires an MCP tool name")
            result = client.tool(args.tool, arguments)
        elif args.command == "catalog" and args.data_dir:
            result = client.rpc("tools/list")
        elif args.command == "status" and args.data_dir:
            result = client.tool("screph_app_status", arguments)
        elif args.command == "call":
            if not args.tool:
                parser.error("call requires a tool name")
            result = client.call(args.tool, arguments)
        else:
            result = client.tool("screph_" + args.command, arguments)
        if args.images:
            try:
                save_images(result, Path(args.images))
            except OSError:
                print("Screph answered, but the pictures were not saved; do not repeat a change.", file=sys.stderr)
                return 3
        output = json.dumps(result, ensure_ascii=True)
        if len(output.encode("utf-8")) + 1 > MAX_RESPONSE_BYTES:
            raise ClientError("CLI output exceeds the message limit.")
        print(output)
        return 0
    except (ConnectionError, ClientError, ValueError, RecursionError):
        print("Screph request failed; inspect the connection and application status.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # discovery.py and workspace_router.py import this file by name: their errors
    # are the ones main() handles only when it comes from the same module.
    if __package__:
        from .client import main
    else:
        from client import main
    raise SystemExit(main())
