"""Finite projections of successful owner reads into Agent task memory."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Mapping

from ..chat.fact_memory import normalize_observation

OBSERVATION_TOOLS = frozenset({"canvas.query_elements", "cv.explain_method", "capture.explain_state", "capture.summarize_timeline_selection"})


def observation_for_read(
    kind: str,
    arguments: Mapping[str, Any],
    output: Mapping[str, Any],
    *,
    request_id: str,
    canvas_revision: str = "",
) -> tuple[dict, ...]:
    if kind == "canvas.query_elements":
        source, revision = "canvas.elements", canvas_revision
        query = {key: arguments[key] for key in (
            "conditions", "element_type", "name_contains", "visible", "locked", "selected_only"
        ) if key in arguments}
        value = {
            "query": query,
            "scope": "explicit_elements" if "element_ids" in arguments else "all_elements",
            "total_count": output.get("total_count"),
            "statistics": output.get("statistics", {}),
            "units": output.get("units"),
        }
        if "element_ids" in arguments:
            value["scope_element_count"] = len(arguments["element_ids"])
        # Bind distinct explicit ID sets without preserving executable targets.
        selector = arguments
    elif kind == "cv.explain_method":
        method = output.get("method_parameters")
        if not isinstance(method, Mapping) or method.get("source") != "cv.method_parameters":
            return ()
        source, revision = "cv.method_parameters", method.get("revision")
        properties = dict(method.get("editable_patch_schema") or {}).get("properties", {})
        params = dict(method.get("params") or {})
        value = {
            "mode": method.get("mode"),
            "parameters": {key: params[key] for key in properties if key in params},
            "omitted_parameter_count": len(set(params) - set(properties)),
        }
        selector = {}
    elif kind in {"capture.explain_state", "capture.summarize_timeline_selection"}:
        snapshot = output.get("capture_observation")
        if not isinstance(snapshot, Mapping) or not snapshot.get("revision"):
            return ()
        field = "state" if kind == "capture.explain_state" else "selection"
        source = "capture.state" if field == "state" else "capture.timeline_selection"
        revision, value, selector = snapshot["revision"], snapshot.get(field, {}), {}
    else:
        return ()
    key = hashlib.sha256(json.dumps(
        [source, selector], sort_keys=True, ensure_ascii=False, allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    fact = normalize_observation({
        "key": key, "source": source, "tool": kind, "revision": revision,
        "request_id": request_id,
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "freshness": "observed", "invalidation_reason": "", "value": value,
    })
    return (fact,) if fact else ()
