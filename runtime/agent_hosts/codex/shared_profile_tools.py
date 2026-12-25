"""Keep personal MCP configuration out of Screph-owned model turns.

Codex 0.159 merges config tables instead of replacing them. Disable known
personal servers, then inspect the effective thread runtime before inference.
This is not an atomic upstream MCP-startup allowlist: a concurrent external
config edit may still cause server initialization before it is detected.
"""

from .errors import CodexError


def restrict_shared_mcp(rpc, params, **kwargs):
    response = rpc.request("config/read", {"cwd": params.get("cwd"), "includeLayers": False}, **kwargs)
    config = response.get("config")
    if not isinstance(config, dict) or not isinstance(config.get("mcp_servers", {}), dict):
        raise CodexError("Cannot inspect the shared Codex tool configuration", code="shared_profile_tools_unavailable", dispatched=False)
    personal = config.get("mcp_servers", {})
    overrides = dict(params.get("config") or {})
    supplied = dict(overrides.get("mcp_servers") or {})
    # A matching name merges transport/credentials too; never mix a user
    # server's fields into an application-owned endpoint.
    if personal.keys() & supplied.keys():
        raise CodexError("A personal MCP server conflicts with a Screph server name", code="shared_profile_tools_conflict", dispatched=False)
    overrides["mcp_servers"] = {**{name: {"enabled": False} for name in personal}, **supplied}
    params["config"] = overrides
    return frozenset(supplied)


def verify_shared_mcp(rpc, thread_id, allowed, **kwargs):
    cursor = None
    seen = set()
    for _ in range(20):
        response = rpc.request("mcpServerStatus/list", {
            "threadId": thread_id, "cursor": cursor, "limit": 100, "detail": "toolsAndAuthOnly"}, **kwargs)
        rows = response.get("data")
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("name"), str) for row in rows):
            raise CodexError("Cannot verify the shared Codex tool catalog", code="shared_profile_tools_unavailable", dispatched=False)
        if any(row["name"] not in allowed and row.get("runtimeStatus") != "disabled" for row in rows):
            raise CodexError("Personal Codex tools are active outside the Screph task", code="shared_profile_tools_conflict", dispatched=False)
        cursor = response.get("nextCursor")
        if not cursor:
            return
        if not isinstance(cursor, str) or cursor in seen:
            break
        seen.add(cursor)
    raise CodexError("Cannot verify the complete Codex tool catalog", code="shared_profile_tools_unavailable", dispatched=False)
