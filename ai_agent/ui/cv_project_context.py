"""Read-only references from source pages; no prompt size quotas or authority."""
import json
import math
from pathlib import Path
from itertools import islice

from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.message_queue import messages_for_model


def _text(value):
    return str(value or "").replace("\x00", "")


def _params(params):
    result = {}
    if not isinstance(params, dict):
        return result
    for key, value in sorted(params.items(), key=lambda item: str(item[0])):
        if not isinstance(key, str):
            continue
        if any(part in key.lower() for part in ("path", "file", "password", "secret", "token", "url", "endpoint")):
            continue
        if isinstance(value, (bool, int)) or isinstance(value, float) and math.isfinite(value):
            result[key] = value
        elif isinstance(value, str) and not any(c in value for c in ("/", "\\", ":", "\n")):
            result[key] = value
        elif isinstance(value, (list, tuple)) and all(type(v) in (int, float, bool) for v in value):
            if all(not isinstance(v, float) or math.isfinite(v) for v in value):
                result[key] = list(value)
    return result


def _same_project(metadata, identity, project_path):
    key = metadata.get("roi_target", {}).get("project_key")
    if key:
        return key == identity["project_key"]
    stored = metadata.get("project_path")
    return bool(project_path and stored and Path(stored).resolve() == Path(project_path).resolve())


def _recipe(binding):
    row = {"method": binding["mode"], "view": binding["ui_mode"]}
    if binding["ui_mode"] == "single_method":
        row["params"] = _params(binding["params"])
    elif binding["ui_mode"] == "pipeline_linear":
        steps = binding["pipeline"].get("steps", [])
        if not isinstance(steps, list):
            steps = []
        row["steps"] = [{"method": _text(step.get("type")),
            "enabled": step.get("enabled", True) is True, "params": _params(step.get("params", {}))}
            for step in steps if isinstance(step, dict)]
    else:
        nodes = binding["graph"].get("nodes", [])
        if not isinstance(nodes, list):
            nodes = []
        methods = [node for node in nodes if isinstance(node, dict) and node.get("role") == "method"]
        row["methods"] = [_text(node.get("node_type")) for node in methods]
        row["method_count"] = len(methods)
        row["topology_omitted"] = True
    return row


def project_references(panel, target, store, *, project_path="", expanded=False):
    target.validate()
    identity = dict(target.identity)
    payload = {"trust": "untrusted_reference_only_no_action_authority", "recipes": [],
               "messages": [], "regions": []}

    def add(kind, row):
        payload[kind].append(row)

    canvas = getattr(panel.mw, "canvas_controller", None)
    element_map = getattr(canvas, "elements_map", {})
    selected = element_map.get(identity["element_id"])
    elements = ([selected] if selected is not None else []) + list(islice(
        (item for item in element_map.values() if item is not selected), 199))
    from screen_selector.cv.deferred_binding import element_binding
    recipes_seen = set()
    for element in elements:
        try:
            binding = element_binding(element)
        except (ValueError, TypeError):
            continue
        if not binding:
            continue
        row = {**_recipe(binding), "name": _text(getattr(element, "name", ""))}
        fingerprint = json.dumps({k: v for k, v in row.items() if k != "name"}, sort_keys=True)
        if fingerprint not in recipes_seen:
            recipes_seen.add(fingerprint)
            add("recipes", row)
    sessions = [session for session in store.list_sessions(limit=10_000)
                if session["session_id"] != store.session_id and _same_project(
                    session.get("metadata", {}), identity, project_path)][:30]
    for session in sessions:
        historical = AgentWorkspaceStore(sessions_root=store.sessions_root,
            session_id=session["session_id"], mirror_project_history=False)
        for message in messages_for_model(historical, limit=6):
            metadata = message.get("metadata", {})
            if (message.get("role") not in {"user", "assistant"} or message.get("kind") != "message"
                    or metadata.get("action_kind") or metadata.get("chat_result_status") not in (None, "completed")
                    or not str(message.get("content", "")).strip()):
                continue
            add("messages", {"role": message["role"], "text": _text(message["content"])})
    if expanded:
        for element in elements:
            row = {"name": _text(getattr(element, "name", "")),
                   "description": _text(getattr(element, "description_human", ""))}
            geometry = getattr(element, "geometry_v1", None)
            if geometry is not None:
                from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_geometry
                bounds = frame_geometry(element).bounds
                row["bounds_px"] = [bounds.left, bounds.top, bounds.width, bounds.height]
            add("regions", row)
    return payload
