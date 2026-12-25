"""Standalone, stateless lease selection for the shared Screph workspace MCP."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from .client import ClientError, ScrephClient, client_label, run_stdio, PROTOCOL_VERSION_META_KEY
else:
    from client import ClientError, ScrephClient, client_label, run_stdio, PROTOCOL_VERSION_META_KEY


MAX_POINTER_BYTES = 16 * 1024
MAX_CATALOG_BYTES = 256 * 1024
CONNECTION_ID_PATTERN = r"[0-9a-f]{32}"
TOOL_NAMES = frozenset({"screph_context", "screph_catalog", "screph_call", "screph_skills",
                        "screph_status", "screph_finish"})
HANDSHAKE_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MODERN_VERSIONS = ("2026-07-28",)
SERVER_INFO = {"name": "screph_workspace", "version": "1"}
# The modern revision requires both fields. Zero: a republished catalog is seen at once.
CACHE_HINTS = {"ttlMs": 0, "cacheScope": "private"}


def _read_json(path: Path, limit: int, *, private: bool = False):
    """Bound file reads and reject links, including linked path ancestors."""
    try:
        for parent in (path.parent, *path.parents[1:]):
            if parent.is_symlink():
                raise ValueError
        directory = path.parent.lstat()
        if not stat.S_ISDIR(directory.st_mode):
            raise ValueError
        if private and os.name != "nt" and (
                directory.st_uid != os.getuid() or directory.st_mode & 0o077):
            raise ValueError
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_size > limit:
                raise ValueError
            if private and os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise ValueError
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError
        return json.loads(raw)
    except (OSError, ValueError, TypeError, RecursionError):
        raise ClientError("Screph workspace connection or catalog is unavailable.") from None


class WorkspaceRouter:
    """Route every call by its explicit selector; never remember a selected lease."""

    def __init__(self, registry, catalog):
        self.registry = Path(registry).absolute()
        self.catalog = Path(catalog).absolute()
        # Only protocol negotiation and the client's own name belong to this
        # stdio connection. No lease is chosen for a call, and every call rereads
        # its own revocable pointer.
        self.protocol_version = "2025-03-26"
        self.client_name = ""
        self.session = ""
        self._named = {}  # connection_id -> last ScrephClient; the client named them, so they hear its signals

    def _catalog(self):
        value = _read_json(self.catalog, MAX_CATALOG_BYTES)
        try:
            tools = value["tools"]
            if not isinstance(tools, list) or not 1 <= len(tools) <= 64:
                raise ValueError
            names = {item["name"] for item in tools}
            if len(names) != len(tools):
                raise ValueError
            if value["scope"] != "task" or names != TOOL_NAMES:
                raise ValueError
            if not isinstance(value["instructions"], str) or len(value["instructions"]) > 16000:
                raise ValueError
            for item in tools:
                schema = item["inputSchema"]
                if (not isinstance(item["description"], str) or not isinstance(schema, dict)
                        or "connection_id" not in schema.get("required", ())
                        or not isinstance(schema["properties"]["connection_id"], dict)
                        or schema["properties"]["connection_id"].get("type") != "string"):
                    raise ValueError
            return value
        except (KeyError, TypeError, ValueError):
            raise ClientError("Screph workspace catalog is unavailable.") from None

    def _connection(self, connection_id):
        if not isinstance(connection_id, str) or re.fullmatch(CONNECTION_ID_PATTERN, connection_id) is None:
            raise ClientError("An explicit Screph connection is required.")
        pointer = _read_json(self.registry / (connection_id + ".json"), MAX_POINTER_BYTES, private=True)
        if (not isinstance(pointer, dict) or set(pointer) != {"connection_path"}
                or not isinstance(pointer["connection_path"], str)):
            raise ClientError("Screph workspace connection is unavailable.")
        try:
            path = Path(pointer["connection_path"])
            if not path.is_absolute() or "\x00" in str(path):
                raise ValueError
            # The client enforces descriptor privacy and revocation. Reject
            # linked ancestors too, before handing it any descriptor location.
            if any(parent.is_symlink() for parent in path.parents):
                raise ValueError
            return path
        except (OSError, ValueError):
            raise ClientError("Screph workspace connection is unavailable.") from None

    def lane(self, request):
        """Changes of different applications do not wait for each other."""
        params = request.get("params")
        arguments = params.get("arguments") if isinstance(params, dict) else None
        connection_id = arguments.get("connection_id") if isinstance(arguments, dict) else None
        return connection_id if isinstance(connection_id, str) else ""

    def signal(self, kind):
        for connection_id, client in tuple(self._named.items()):
            try:
                self._connection(connection_id)  # a revoked pointer ends the connection
                present = client.signal(kind)
            except ClientError:
                present = False
            if present is False:
                self._named.pop(connection_id, None)
        return bool(self._named)

    def exchange(self, request, call=None):
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                or type(request.get("id")) not in (str, int)):
            raise ClientError("Invalid MCP request.")
        params = request.get("params", {})
        if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
            raise ClientError("Invalid MCP parameters.")
        method = request.get("method")
        version = params.get("_meta", {}).get(PROTOCOL_VERSION_META_KEY, self.protocol_version)
        if method != "initialize" and version not in (*HANDSHAKE_VERSIONS, *MODERN_VERSIONS):
            return {"jsonrpc": "2.0", "id": request["id"], "error": {
                "code": -32022, "message": "Unsupported MCP protocol version.",
                "data": {"supported": list(MODERN_VERSIONS), "requested": version}}}
        if method == "tools/call":
            arguments = params.get("arguments", {})
            names = {tool["name"] for tool in self._catalog()["tools"]}
            if params.get("name") not in names or not isinstance(arguments, dict):
                raise ClientError("Invalid Screph tool call.")
            path = self._connection(arguments.get("connection_id"))
            forwarded = {**request, "params": {**params, "arguments": {
                key: value for key, value in arguments.items() if key != "connection_id"}}}
            client = ScrephClient(path)
            client.protocol_version = self.protocol_version
            client.client_name = self.client_name
            client.session = self.session
            self._named[arguments["connection_id"]] = client
            return client.exchange(forwarded, call)
        if method == "initialize":
            offered = params.get("protocolVersion")
            self.protocol_version = offered if offered in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[-1]
            info = params.get("clientInfo")
            self.client_name = client_label(info.get("name")) if isinstance(info, dict) else ""
            result = {"protocolVersion": self.protocol_version, "capabilities": {"tools": {}},
                      "serverInfo": dict(SERVER_INFO), "instructions": self._catalog()["instructions"]}
        elif method == "server/discover":
            result = {"supportedVersions": list(MODERN_VERSIONS), "capabilities": {"tools": {}},
                      "instructions": self._catalog()["instructions"], "resultType": "complete", **CACHE_HINTS}
        elif method == "tools/list":
            result = {"tools": self._catalog()["tools"]}
            if version in MODERN_VERSIONS:
                result.update(CACHE_HINTS, resultType="complete")
        elif method == "ping":
            result = {}
        else:
            raise ClientError("Unsupported MCP method.")
        if version in MODERN_VERSIONS and method != "initialize":
            result["_meta"] = {"io.modelcontextprotocol/serverInfo": dict(SERVER_INFO)}
        return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Route an explicitly selected Screph application connection.")
    parser.add_argument("--registry", required=True)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--stdio", required=True, action="store_true")
    args = parser.parse_args(argv)
    return run_stdio(WorkspaceRouter(args.registry, args.catalog))


if __name__ == "__main__":
    raise SystemExit(main())
