"""Authenticated loopback MCP transport for a revocable tool lease.

The application owns tool names, schemas and callbacks. This module owns only
the local HTTP/MCP boundary and never logs bearer credentials or callback data.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hmac
import json
import re
import secrets
import socket
import threading
import time
from typing import Any


def _wrong_argument(error):
    """"Under none of the schemas" explains nothing: the reason is in the variant the caller has chosen."""
    while error.context:
        others = {inner.schema_path[0] for inner in error.context if inner.validator == "const"}
        chosen = [inner for inner in error.context if inner.schema_path[0] not in others]
        if len({inner.schema_path[0] for inner in chosen}) != 1:
            break
        error = chosen[0]
    return error


@dataclass(frozen=True)
class McpToolSpec:
    """One application-owned MCP tool definition."""

    name: str
    description: str
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class McpToolResult:
    """SDK-independent MCP content.

    Each item is a ``{"type": "text", "text": ...}`` or
    ``{"type": "image", "data": <base64>, "mimeType": ...}`` mapping.
    """

    content: Sequence[Mapping[str, Any]]
    is_error: bool = False

    @classmethod
    def text(cls, value: str, *, is_error: bool = False) -> "McpToolResult":
        return cls(({"type": "text", "text": str(value)},), is_error=is_error)


# Screph's stdio wrapper names its process and each call in these headers.
CLIENT_SESSION_HEADER = "Screph-Client-Session"
CLIENT_CALL_HEADER = "Screph-Client-Call"
CLIENT_PROCESS_HEADER = "Screph-Client-Process"
_SESSION_PATTERN = re.compile(r"[0-9a-f]{32}")
_PROCESS_PATTERN = re.compile(r"[1-9][0-9]{0,9}")
_LABEL_PATTERN = re.compile(r"[\x20-\x7e]{1,64}")
_MAX_SIGNAL_BYTES = 4096
_MAX_CALLS = 128


@dataclass(frozen=True)
class McpClient:
    """What a client says about itself: a label for people, never authority.

    ``session`` is one client process, which can serve several chats. It is
    empty for a client without Screph's stdio wrapper. ``process`` is the number
    of the wrapper's process, 0 when it is not told.
    """

    name: str = ""
    session: str = ""
    process: int = field(default=0, compare=False)
    # Per call, not per MCP process. A reply address is never proof of ownership.
    codex_thread: str = field(default="", compare=False, repr=False)


@dataclass(frozen=True, eq=False)
class McpCall:
    """One tool call in progress; ``cancelled`` is set when its client withdraws it."""

    client: McpClient
    call_id: str = ""
    cancelled: threading.Event = field(default_factory=threading.Event)


# A loaded computer can leave the server thread without processor time for many
# seconds. A failure during program start ends the program, so only a dead thread
# fails at once.
_START_TIMEOUT_SECONDS = 30.0


class McpLeaseClosed(RuntimeError):
    """The turn-scoped MCP lease has been revoked."""


class AuthenticatedLoopbackMcpServer:
    """Serve application callbacks over one ephemeral authenticated loopback URL.

    ``catalog`` returns the exact tool definitions admitted for the lease.
    ``call_tool`` receives a validated tool name and argument dictionary. The
    transport calls neither callback after :meth:`close` begins and waits for
    all already-running callbacks before invoking ``close_callback`` or
    returning from :meth:`close`.

    With ``pass_call`` the tool callback also receives the :class:`McpCall`.
    With ``client_signal`` the server accepts ``POST /signal/`` from the stdio
    wrapper: ``{"kind": "alive" | "bye"}`` reaches the callback on the server
    thread, which must return at once; ``{"kind": "cancel", "call": ID}`` sets
    ``cancelled`` of that session's call. A signal is not a tool call.
    """

    def __init__(
        self,
        *,
        server_name: str,
        catalog: Callable[[], Sequence[McpToolSpec]],
        call_tool: Callable[[str, Mapping[str, Any]], Any],
        close_callback: Callable[[], None] | None = None,
        instructions: str | None = None,
        pass_call: bool = False,
        client_signal: Callable[[McpClient, str], None] | None = None,
    ) -> None:
        self._pass_call = bool(pass_call)
        self._client_signal = client_signal
        self._calls: set[McpCall] = set()
        self._catalog_callback = catalog
        self._call_callback: Callable[..., Any] | None = call_tool
        self._close_callback = close_callback
        self._state = threading.Condition(threading.RLock())
        self._closed = False
        self._closing = False
        self._close_complete = False
        self._suspended = False
        self._active_callbacks = 0
        self._tool_specs = self._read_catalog()
        self._token = secrets.token_urlsafe(32)

        # Keep MCP, ASGI and JSON schema dependencies lazy. Hosts that only
        # construct their own application callbacks do not import them.
        from jsonschema import ValidationError, validate
        from mcp.server.lowlevel import Server
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
        from mcp.server.transport_security import TransportSecuritySettings
        from mcp.types import (
            CallToolResult,
            ImageContent,
            ListToolsResult,
            TextContent,
            Tool,
        )
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.routing import Mount
        import uvicorn

        self._mcp_types = (
            CallToolResult,
            ImageContent,
            ListToolsResult,
            TextContent,
            Tool,
        )

        async def list_tools(ctx, params):  # noqa: ARG001
            specs = await self._run_callback(self._read_catalog)
            return ListToolsResult(
                tools=[
                    Tool(
                        name=spec.name,
                        description=spec.description,
                        input_schema=dict(spec.input_schema),
                    )
                    for spec in specs
                ]
            )

        async def call_tool(ctx, params):
            try:
                specs = await self._run_callback(self._read_catalog)
                spec = next(spec for spec in specs if spec.name == params.name)
                arguments = dict(params.arguments or {})
                try:
                    validate(arguments, dict(spec.input_schema))
                except ValidationError as error:  # names the caller's own arguments and nothing of the owner
                    wrong = _wrong_argument(error)
                    return CallToolResult(is_error=True, content=[TextContent(
                        type="text", text=f"invalid_arguments: {wrong.json_path}: {wrong.message}"[:500])])
                headers = getattr(ctx.request, "headers", {})
                call = McpCall(_client(headers, params.meta), _label(headers.get(CLIENT_CALL_HEADER)))
                result = await self._run_callback(
                    self._invoke,
                    str(params.name),
                    arguments,
                    call,
                )
                return self._to_mcp_result(result)
            except Exception:
                # SDK/protocol errors and callback exceptions can include owner
                # data or bearer state. The caller receives one stable redacted
                # failure; diagnostics remain with the domain owner.
                return CallToolResult(
                    is_error=True,
                    content=[
                        TextContent(
                            type="text",
                            text="application_tool_failed_or_lease_closed",
                        )
                    ],
                )

        server = Server(server_name, instructions=instructions,
                        on_list_tools=list_tools, on_call_tool=call_tool)
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        manager = StreamableHTTPSessionManager(
            server,
            json_response=True,
            stateless=True,
            security_settings=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[f"127.0.0.1:{self.port}"],
                allowed_origins=[],
            ),
        )
        token = self._token.encode()

        async def answer(send, status, body=b""):
            await send({"type": "http.response.start", "status": status, "headers": []})
            await send({"type": "http.response.body", "body": body})

        def admitted(scope):
            headers = dict(scope.get("headers", []))
            return (
                scope["type"] == "http"
                and b"origin" not in headers
                and not self._is_closed()
                and hmac.compare_digest(
                    headers.get(b"authorization", b""), b"Bearer " + token
                )
            )

        async def signal(scope, receive, send):
            if not admitted(scope):
                await answer(send, 403, b"Forbidden")
                return
            request = Request(scope, receive)
            body = b""
            async for chunk in request.stream():
                body += chunk
                if len(body) > _MAX_SIGNAL_BYTES:
                    break
            accepted = (
                self._client_signal is not None
                and request.method == "POST"
                and len(body) <= _MAX_SIGNAL_BYTES
                and self._accept_signal(_client(request.headers), body)
            )
            await answer(send, 204 if accepted else 400)

        async def endpoint(scope, receive, send):
            if not admitted(scope):
                await answer(send, 403, b"Forbidden")
                return
            await manager.handle_request(scope, receive, send)

        @asynccontextmanager
        async def lifespan(app):  # noqa: ARG001
            # The default pool is a few threads on a small computer: calls which wait there would hold up a stop.
            asyncio.get_running_loop().set_default_executor(
                ThreadPoolExecutor(_MAX_CALLS, thread_name_prefix=f"{server_name}-call"))
            async with manager.run():
                yield

        app = Starlette(routes=[Mount("/mcp", app=endpoint), Mount("/signal", app=signal)],
                        lifespan=lifespan)
        self._server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_config=None,
                log_level="error",
                loop="asyncio",
                http="h11",
                ws="none",
                lifespan="on",
                access_log=False,
                timeout_graceful_shutdown=3,
            )
        )
        self._thread = threading.Thread(
            target=self._server.run,
            kwargs={"sockets": [self._socket]},
            name=f"{server_name}-mcp",
            daemon=True,
        )

    @property
    def config(self) -> dict[str, Any]:
        """Ephemeral configuration for this lease only; never persist it."""

        names = [spec.name for spec in self._tool_specs]
        return {
            "url": f"http://127.0.0.1:{self.port}/mcp/",
            "http_headers": {"Authorization": "Bearer " + self._token},
            "startup_timeout_sec": 10,
            "tool_timeout_sec": 35,
            "required": True,
            "enabled_tools": names,
            # The server itself authenticates and scopes these tools. Codex's
            # native approval prompt is intentionally bypassed for this known
            # lease; domain confirmation remains in the callback owner.
            "tools": {name: {"approval_mode": "approve"} for name in names},
        }

    def __enter__(self) -> "AuthenticatedLoopbackMcpServer":
        self._thread.start()
        deadline = time.monotonic() + _START_TIMEOUT_SECONDS
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() >= deadline:
                self.__exit__()
                raise RuntimeError("The application tool service could not start.")
            time.sleep(0.02)
        return self

    def __exit__(self, *_: object) -> None:
        try:
            self.close()
        finally:
            self._server.should_exit = True
            if self._thread.is_alive():
                self._thread.join(timeout=5)
            self._socket.close()

    def close(self) -> None:
        """Revoke the lease and drain callbacks before owner cleanup.

        A callback that already entered may finish, but this method blocks until
        it does. Therefore a caller may safely release or roll back mutable
        workspace state after ``close`` returns.
        """

        callback: Callable[[], None] | None = None
        with self._state:
            if self._close_complete:
                return
            if self._closing:
                while not self._close_complete:
                    self._state.wait()
                return
            self._closing = True
            self._closed = True
            while self._active_callbacks:
                self._state.wait()
            callback = self._close_callback
            self._catalog_callback = _closed_catalog
            self._call_callback = None

        try:
            if callback is not None:
                callback()
        finally:
            with self._state:
                self._close_complete = True
                self._state.notify_all()

    def suspend(self, timeout: float = 10.0) -> bool:
        """Reject new callbacks and wait a bounded time for admitted work.

        A timed-out suspension remains in force.  The owner can then fail the
        turn and use normal ``close`` cleanup without allowing more mutations.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._state:
            if self._closed or self._closing:
                return False
            self._suspended = True
            while self._active_callbacks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._state.wait(remaining)
            return True

    def resume(self) -> None:
        """Re-admit callbacks after a successfully reviewed suspension."""
        with self._state:
            if self._closed or self._closing:
                raise McpLeaseClosed("MCP lease is closed")
            self._suspended = False
            self._state.notify_all()

    def call_in_process(self, name: str, arguments: Mapping[str, Any], call: McpCall) -> Any:
        """Run a tool for a caller in the same process, in the caller's thread.

        The admission is that of a network call: :meth:`close` waits for the
        callback, and after it no callback starts. The caller has validated the
        arguments and receives the callback's own result or exception.
        """
        self._begin_callback()
        try:
            return self._invoke(name, arguments, call)
        finally:
            self._end_callback()

    def _read_catalog(self) -> tuple[McpToolSpec, ...]:
        specs = tuple(self._catalog_callback())
        names: set[str] = set()
        for spec in specs:
            if not isinstance(spec, McpToolSpec):
                raise TypeError("MCP catalog entries must be McpToolSpec instances")
            if not spec.name or spec.name in names:
                raise ValueError("MCP catalog tool names must be unique and non-empty")
            names.add(spec.name)
        with self._state:
            self._tool_specs = specs
        return specs

    def _invoke(self, name: str, arguments: Mapping[str, Any], call: McpCall | None = None) -> Any:
        callback = self._call_callback
        if callback is None:
            raise McpLeaseClosed("MCP lease is closed")
        if not self._pass_call:
            return callback(name, arguments)
        call = call or McpCall(McpClient())
        with self._state:
            self._calls.add(call)
        try:
            return callback(name, arguments, call)
        finally:
            with self._state:
                self._calls.discard(call)

    def _accept_signal(self, client: McpClient, body: bytes) -> bool:
        try:
            value = json.loads(body)
            kind = value["kind"]
        except (ValueError, TypeError, KeyError, RecursionError):
            return False
        if not client.session or kind not in ("alive", "bye", "cancel"):
            return False
        if kind == "cancel":
            call_id = _label(value.get("call"))
            if not call_id:
                return False
            with self._state:
                calls = [call for call in self._calls
                         if call.call_id == call_id and call.client.session == client.session]
            for call in calls:
                call.cancelled.set()
            return True
        try:
            self._client_signal(client, kind)
        except Exception:  # a signal must never fail the client's own work
            pass
        return True

    async def _run_callback(self, callback: Callable[..., Any], *args: Any) -> Any:
        self._begin_callback()
        state_lock = threading.Lock()
        state = {"started": False, "cancelled_before_start": False}

        def run() -> Any:
            with state_lock:
                if state["cancelled_before_start"]:
                    return None
                state["started"] = True
            try:
                return callback(*args)
            finally:
                # This must run in the worker, not the awaiting coroutine:
                # asyncio cancellation does not stop asyncio.to_thread work.
                self._end_callback()

        try:
            return await asyncio.to_thread(run)
        except BaseException:
            # If scheduling failed or cancellation won before the worker got a
            # thread, retire the admission here. The lock makes that mutually
            # exclusive with a worker beginning its callback.
            with state_lock:
                if not state["started"]:
                    state["cancelled_before_start"] = True
                    self._end_callback()
            raise

    def _begin_callback(self) -> None:
        with self._state:
            if self._closed or self._suspended:
                raise McpLeaseClosed("MCP lease is closed or suspended")
            self._active_callbacks += 1

    def _is_closed(self) -> bool:
        with self._state:
            return self._closed

    def _end_callback(self) -> None:
        with self._state:
            self._active_callbacks -= 1
            if not self._active_callbacks:
                self._state.notify_all()

    def _to_mcp_result(self, result: Any):
        CallToolResult, ImageContent, _ListToolsResult, TextContent, _Tool = (
            self._mcp_types
        )
        if not isinstance(result, McpToolResult):
            result = McpToolResult.text(
                json.dumps(result, ensure_ascii=False, allow_nan=False)
            )
        content = []
        for item in result.content:
            if not isinstance(item, Mapping):
                raise TypeError("MCP result content must be a mapping")
            kind = str(item.get("type") or "")
            if kind == "text" and isinstance(item.get("text"), str):
                content.append(TextContent(type="text", text=item["text"]))
            elif (
                kind == "image"
                and isinstance(item.get("data"), str)
                and isinstance(item.get("mimeType"), str)
            ):
                content.append(
                    ImageContent(
                        type="image",
                        data=item["data"],
                        mimeType=item["mimeType"],
                    )
                )
            else:
                raise TypeError("MCP result content must be text or image")
        return CallToolResult(content=content, is_error=result.is_error)


def _label(value: Any) -> str:
    return value if isinstance(value, str) and _LABEL_PATTERN.fullmatch(value) else ""


def _client(headers: Mapping[str, str], meta: Mapping[str, Any] | None = None) -> McpClient:
    session = headers.get(CLIENT_SESSION_HEADER) or ""
    process = headers.get(CLIENT_PROCESS_HEADER) or ""
    name = _label(headers.get("Mcp-Client-Name")).strip()
    thread = (meta or {}).get("threadId")
    if (not (name.lower().startswith("codex") or not name and not session)
            or not isinstance(thread, str)
            or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", thread)):
        thread = ""
    return McpClient(name,
                     session if _SESSION_PATTERN.fullmatch(session) else "",
                     int(process) if _PROCESS_PATTERN.fullmatch(process) else 0, thread)


def _closed_catalog() -> Sequence[McpToolSpec]:
    raise McpLeaseClosed("MCP lease is closed")


__all__ = [
    "AuthenticatedLoopbackMcpServer",
    "CLIENT_CALL_HEADER",
    "CLIENT_PROCESS_HEADER",
    "CLIENT_SESSION_HEADER",
    "McpCall",
    "McpClient",
    "McpLeaseClosed",
    "McpToolResult",
    "McpToolSpec",
]
