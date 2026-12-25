"""Recent CV runs of one job owner, readable after their pixels are gone.

The job owner records every run it admits, whoever started it. A record holds
the recipe, the source identity, the step outcomes and the reason of a missing
result. It never holds pixels, file locations, credentials or authored code, and
it is not part of the project. All methods belong to the GUI thread.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

import numpy as np

from capability_registry.redaction import sanitize_evidence_facts
from runtime.qt_jobs import JobStatus
from screen_selector.cv.methods.core.types import CVResultStatus, is_problem_status
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.pipeline.result_identity import project_binding
from screen_selector.cv.utils import get_logger

from .processing import CVApplyRequest
from .work_request import CVPanelWorkRequest

logger = get_logger(__name__)

MAX_RUNS = 64
MAX_BYTES = 2 * 1024 * 1024
MAX_RECIPE_BYTES = 64 * 1024
MAX_STEPS = 128
_MAX_TEXT = 400

_RUNNING = "running"
_DETAILS = ("recipe", "steps", "steps_omitted", "issues")
_COUNTED_KINDS = ("mask", "contours", "detections", "elements", "text", "values")

_URL = re.compile(r"(\b\w+://)(?:[^/\s@'\"]*@)?([^\s'\"<>?#]*)(?:[?#][^\s'\"<>]*)?")
_PATH = re.compile(
    r"\bfile:/[^\s'\"<>|]*"
    # An OSError quotes the whole path and doubles its backslashes.
    r"|(?<=')(?:[A-Za-z]:[\\/]|\\\\|~?/[^'/\r\n]+/)[^'\r\n]*(?=')"
    r"|(?<=\")(?:[A-Za-z]:[\\/]|\\\\|~?/[^\"/\r\n]+/)[^\"\r\n]*(?=\")"
    # A folder name may contain spaces; the last component ends at a space.
    r"|(?:(?:\\{2,}[?.]\\+)?(?<![A-Za-z])[A-Za-z]:|\\{2,}[^\\/\s'\"<>|]+)[\\/]+"
    r"(?:[^\\/:*?'\"<>|\r\n]+[\\/]+)*[^\\/:*?'\"<>|\s]*"
    r"|(?<![\w.:/\\>])~?/(?:[^/\s'\"<>|:]+/)+[^\s'\"<>|:]*"
)
_SECRET = re.compile(
    r"(?i)\b([\w-]*(?:api[_-]?key|password|secret|authorization|(?:access|auth|bearer)[_-]?token)[\w-]*)"
    r"(\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+|\bsk-[\w-]{8,}"
)


def _plain_text(value: object, limit: int = _MAX_TEXT) -> str:
    text = _URL.sub(r"\1\2", str(value or ""))
    text = _SECRET.sub(r"\1\2<redacted>", _PATH.sub("<path>", text)).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _without_paths(value: Any) -> Any:
    if isinstance(value, str):
        # Longer values were already bounded by the shared redaction.
        return _plain_text(value, 1024)
    if isinstance(value, dict):
        return {key: _without_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_paths(item) for item in value]
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _count(value: Any) -> int | None:
    if isinstance(value, Mapping) and isinstance(value.get("elements"), (list, tuple)):
        value = value["elements"]
    try:
        return len(value)
    except TypeError:
        return None


def journaled_request(request: object) -> CVApplyRequest | None:
    """The processing a submitted job performs; storage work has none."""

    if isinstance(request, CVPanelWorkRequest):
        request = request.apply_request
    return request if isinstance(request, CVApplyRequest) else None


def record_refused_run(panel: object, reason: str, message: str, **run: str) -> None:
    """Journal a launch of ``panel`` that stopped before its job owner got a request."""

    runs = getattr(getattr(getattr(panel, "context_ports", None), "jobs", None), "runs", None)
    if runs is not None:
        runs.refuse(panel, reason, message, **run)


def run_subject(panel: object, target: object = None) -> dict[str, Any]:
    """The element of a run; empty ids mean the whole image."""

    if target is not None:
        return {"element_id": str(target.element_id), "element_uuid": str(target.element_uuid)}
    getter = getattr(panel, "current_selection_context_token", None)
    element_id = str(getattr(getter() if callable(getter) else None, "element_id", "") or "")
    # A presentation panel reuses the token field for its presentation id.
    context = getattr(panel, "execution_context", None)
    if not element_id or getattr(context, "role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
        return {"element_id": "", "element_uuid": ""}
    manager = getattr(getattr(panel, "mw", None), "selection_manager", None)
    find = getattr(manager, "get_element_by_id", None)
    element = find(element_id) if callable(find) else None
    return {"element_id": element_id, "element_uuid": str(getattr(element, "uuid_val", "") or "")}


def _source(panel: object, request: CVApplyRequest, target: object) -> dict[str, Any]:
    token = request.roi_input_token()
    lineage = json.loads(request.execution_recipe_json).get("lineage") or {}
    height, width = request.image.shape[:2]
    placement = token.get("capture_timeline_placement")
    timeline_frame = None
    if isinstance(placement, Mapping):
        source_frame = dict(placement.get("source_frame_ref") or {})
        timeline_frame = {
            "timeline_id": str(placement.get("timeline_id") or ""),
            "timeline_frame_index": placement.get("timeline_frame_index"),
            "asset_id": str(source_frame.get("asset_id") or ""),
            "source_frame_ordinal": source_frame.get("source_frame_ordinal"),
        }
    return {
        **run_subject(panel, target),
        "scope": "full_image" if request.is_full_image else "selected_roi",
        "roi_rect": [float(value) for value in request.roi_rect],
        "input_size": [int(width), int(height)],
        "timeline_frame": timeline_frame,
        "presentation_id": str(token.get("presentation_id") or ""),
        "source_identity_sha256": hashlib.sha256(
            str(lineage.get("canonical_source_ref") or "").encode("utf-8")).hexdigest(),
    }


def _params(params: object) -> tuple[dict[str, Any], bool]:
    """Portable parameters and whether they are exactly the executed ones."""

    original = dict(params) if isinstance(params, Mapping) else {}
    public = {key: value for key, value in original.items()
              if key != "source" or "source_digest" not in original}
    portable = _without_paths(sanitize_evidence_facts(public))
    return portable, portable == original


def _recipe(request: CVApplyRequest) -> tuple[dict[str, Any], frozenset[str]]:
    pipeline = json.loads(request.pipeline_json or "{}")
    graph = json.loads(request.method_flow_json or "{}")
    operations = []
    complete = True
    for item in graph.get("nodes") or pipeline.get("steps") or ():
        params, exact = _params(item.get("params"))
        complete = complete and exact
        kind = {"node_type": item.get("node_type"), "title": _plain_text(item.get("title"), 120)} if graph else {
            "type": item.get("type")}
        operations.append({"id": str(item.get("id") or ""), **kind,
                           "enabled": item.get("enabled") is not False, "params": params})
    recipe: dict[str, Any] = {"recipe_hash": request.execution_recipe_hash, "cv_mode": request.cv_app_mode}
    if graph:
        recipe.update(
            execution_family=str(graph.get("execution_family") or ""),
            output_binding=dict(graph.get("output_binding") or {}), nodes=operations,
            edges=[{key: edge.get(key) for key in ("source_node_id", "source_port_key",
                                                  "target_node_id", "target_port_key", "enabled")}
                   for edge in graph.get("edges") or ()])
    elif pipeline:
        recipe["steps"] = operations
    else:
        recipe["params"], complete = _params(json.loads(request.params_json or "{}"))
    if len(json.dumps(recipe, default=str)) > MAX_RECIPE_BYTES:
        complete = False
        recipe.pop("params", None)
        for item in operations:
            item.pop("params")
    recipe["complete"] = complete
    return recipe, frozenset(item["id"] for item in operations if item["id"])


def _port_sizes(entry: Mapping[str, Any], side: str) -> dict[str, int]:
    """Amount of data on every port whose amount the runtime measured."""

    sizes = {}
    for port in entry.get(side) or ():
        kind = port.get("kind")
        if not port.get("available") or kind not in _COUNTED_KINDS:
            continue
        debug, table = port.get("debug") or {}, port.get("table") or {}
        size = {"mask": debug.get("nonzero"), "text": debug.get("length"), "values": 1}.get(
            kind, debug.get("count", table.get("total_count")))
        if size is not None:
            sizes[str(port.get("port_key") or kind)] = int(size)
    return sizes


def _step(entry: Mapping[str, Any]) -> dict[str, Any]:
    debug = entry.get("debug") or {}
    state = str(entry.get("runtime_state") or "")
    status = str(debug.get("status") or entry.get("status") or ("runtime_error" if state == "error" else state))
    outputs = _port_sizes(entry, "output_payloads")
    makes_mask = "mask" in str(entry.get("io") or "").partition("->")[2]
    coverage = entry.get("mask_cov") if makes_mask else None
    failed = state == "error" or status in {item.value for item in CVResultStatus} and is_problem_status(status)
    empty = None
    if not failed:
        if status == CVResultStatus.OK_EMPTY.value:
            empty = True
        elif outputs or coverage is not None:
            empty = not any(outputs.values()) and not coverage
    issues = [{"code": str(row.get("code") or ""), "message": _plain_text(row.get("message"))}
              for row in (debug.get("issues") or entry.get("issues") or ())[:4] if isinstance(row, Mapping)]
    if failed and not issues and entry.get("state_reason"):
        issues = [{"code": "", "message": _plain_text(entry["state_reason"])}]
    return {"id": str(entry.get("id") or ""), "type": str(entry.get("type") or ""),
            "title": _plain_text(entry.get("title"), 120), "status": status, "failed": failed, "empty": empty,
            "ms": entry.get("ms"), "mask_coverage": coverage, "outputs": outputs,
            "stop_reason": str(entry.get("stop_reason") or ""), "issues": issues}


def _problem_step(steps: list[dict], outcome: str, recipe: Mapping[str, Any]) -> dict[str, str] | None:
    """The step that failed, or the earliest one that lost the data of an empty result."""

    found = None
    if outcome == "error":
        found = next((step for step in steps if step["failed"]), None)
    elif outcome == "empty" and steps:
        edges = recipe.get("edges")
        parents: dict[str, set[str]] = {}
        if edges is None:
            for before, after in zip(steps, steps[1:]):
                parents[after["id"]] = {before["id"]}
        else:
            for edge in edges:
                if edge["enabled"] is not False:
                    parents.setdefault(edge["target_node_id"], set()).add(edge["source_node_id"])
        by_id = {step["id"]: step for step in steps}
        output = (recipe.get("output_binding") or {}).get("result_node_id")
        # Data still present on the way back cannot have been lost before it.
        pending, reached = [output if output in by_id else steps[-1]["id"]], set()
        while pending:
            step = by_id.get(pending.pop())
            if step is None or step["id"] in reached or step["empty"] is False:
                continue
            reached.add(step["id"])
            pending.extend(parents.get(step["id"], ()))
        found = next((step for step in steps if step["empty"] and step["id"] in reached), None)
    return {key: found[key] for key in ("id", "type", "title")} if found is not None else None


def _outputs(frame: object) -> dict[str, int]:
    values = getattr(getattr(frame, "values", None), "value", None)
    counts = {
        "mask_pixels": None if frame.mask is None else int(np.count_nonzero(frame.mask)),
        "contours": _count(frame.contours), "detections": _count(frame.detections),
        "elements": _count(frame.elements), "text_chars": _count(frame.text),
        "values": None if getattr(frame, "values", None) is None else (
            1 if _count(values) is None else _count(values)),
    }
    return {key: value for key, value in counts.items() if value is not None}


def _frame_outcome(frame: object, outputs: Mapping[str, int]) -> str:
    status = frame.normalized_status()
    metrics = dict(getattr(frame, "metrics", None) or {})
    if is_problem_status(status):
        codes = {row["code"] for row in frame.issue_data()}
        # The graph runtime reports "nothing reached the output" as a config error.
        nothing = metrics.get("method_flow_no_visible_result") and codes <= {"method_flow_no_visible_result"}
        return "empty" if nothing else "error"
    if status is CVResultStatus.OK_EMPTY or outputs and not any(outputs.values()):
        return "empty"
    pictures = frame.image is not None or frame.preview_qimg is not None
    return "success" if outputs or pictures else "empty"


@dataclass(slots=True)
class _Entry:
    project: tuple[str, int] | None
    row: dict[str, Any]
    nodes: frozenset[str] = field(default_factory=frozenset)
    size: int = 0
    superseded: bool = False


def _diagnostic(method):
    """A journal defect must not fail the run it describes."""

    @wraps(method)
    def call(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:
            logger.exception("CV run journal could not %s a run", method.__name__)
            return None

    return call


class CVRunJournal:
    """Bounded history of the runs admitted by one CV job owner."""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    # Recording

    @_diagnostic
    def begin(self, panel: object, request: object, *, target: object = None, initiator: str = "") -> None:
        """Open the record of a run at its admission; a repeated call changes nothing."""

        run = journaled_request(request)
        if run is None or run.run_id in self._entries:
            return
        kind = request.operation if request is not run else (
            "point_prompt" if run.execution_mode == "point_prompt" else "apply")
        recipe, nodes = _recipe(run)
        self._add(panel, nodes, self._row(
            run.run_id, kind, initiator or run.initiator, run.mode, run.ui_mode, owner_id=run.owner_id,
            save_requested=run.force_save, live_preview=run.live_preview,
            source=_source(panel, run, target or getattr(run.persistence_admission, "target", None)),
            recipe=recipe))

    @_diagnostic
    def refuse(self, panel: object, reason: str, message: str = "", *, mode: str = "", ui_mode: str = "",
               initiator: str = "user") -> None:
        """Record a launch that ended before there was a request to run."""

        context = getattr(panel, "execution_context", None)
        row = self._row(uuid4().hex, "apply", initiator, mode, ui_mode,
                        owner_id=str(getattr(context, "owner_id", "") or ""), source=run_subject(panel))
        last = next(reversed(self._entries.values()), None)
        same = ("owner_id", "mode", "ui_mode", "initiator", "source")
        if (last is not None and last.row["started"] is False and last.row["reason"] == reason
                and all(last.row[key] == row[key] for key in same)):
            # Live edits without an input repeat one refusal; it must not push out real runs.
            self._entries.pop(last.row["run_id"])
        row.update(started=False)
        self._add(panel, frozenset(), row)
        self._close(row["run_id"], "error", reason, {"kind": reason, "message": _plain_text(message)})

    @_diagnostic
    def fail(self, request: object, reason: str, message: object = "") -> None:
        """Close a run that its job owner did not start."""

        run = journaled_request(request)
        if run is not None:
            self._close(run.run_id, "error", reason, {"kind": reason, "message": _plain_text(message)},
                        started=False)

    @_diagnostic
    def supersede(self, request: object, *, draining: bool = False) -> None:
        """A newer run replaced this one; a draining worker still reports its end."""

        run = journaled_request(request)
        entry = self._entries.get(run.run_id) if run is not None else None
        if entry is None:
            return
        entry.superseded = True
        if not draining:
            self._close(run.run_id, "superseded", "superseded", started=False)

    @_diagnostic
    def cancel(self, request: object, message: str = "") -> None:
        """Close a queued run that was cancelled before a worker took it."""

        run = journaled_request(request)
        if run is not None:
            self._close(run.run_id, "cancelled", "cancelled",
                        {"kind": "cancelled", "message": _plain_text(message)}, started=False)

    @_diagnostic
    def close_owner(self, owner_id: str = "") -> None:
        """End every open run of a closing panel, or of the whole job owner."""

        for run_id, entry in tuple(self._entries.items()):
            if not owner_id or entry.row["owner_id"] == owner_id:
                self._close(run_id, "cancelled", "owner_closed")

    @_diagnostic
    def finish(self, request: object, result: object, publication: object = None, *,
               failure: Exception | None = None) -> None:
        """Close a run with its terminal job result and the owner's acknowledgement.

        ``failure`` is the exception that stopped the owner from accepting the result.
        """

        run = journaled_request(request)
        entry = self._entries.get(run.run_id) if run is not None else None
        if entry is None or entry.row["outcome"] != _RUNNING:
            return
        worker = result.value
        frame = getattr(worker, "frame", None)
        published = bool(getattr(publication, "accepted", False))
        reason = "finalize_failed" if failure is not None else _plain_text(
            getattr(publication, "reason", "") or result.status.value, 200)
        error = None if result.error is None else {
            "kind": result.error.code.value, "message": _plain_text(result.error.message),
            "exception_type": result.error.exception_type}
        details: dict[str, Any] = {"published": published}
        if frame is not None:
            details["outputs"] = outputs = _outputs(frame)
            details["issues"] = [{"code": row["code"], "message": _plain_text(row["message"])}
                                 for row in frame.issue_data()[:8]]
        if result.status is JobStatus.CANCELLED:
            outcome = "superseded" if entry.superseded else "cancelled"
        elif result.status is JobStatus.STALE:
            outcome = "stale"
        elif frame is None:
            outcome = "error"
        else:
            outcome = _frame_outcome(frame, outputs)
            if outcome == "error":
                first = next(iter(details["issues"]), {"code": "", "message": ""})
                error = {"kind": first["code"] or frame.normalized_status().value, "message": first["message"]}
            elif reason == "finalize_failed":
                outcome = "error"
                error = {"kind": reason, "message": _plain_text(failure or getattr(publication, "message", ""))}
            elif publication is not None and not published:
                outcome = "superseded" if reason == "superseded" else "stale"
        steps = [_step(row) for row in getattr(worker, "pipeline_trace", ()) if isinstance(row, Mapping)]
        details["problem_step"] = _problem_step(steps, outcome, entry.row["recipe"])
        details.update(steps=steps[:MAX_STEPS], steps_omitted=max(0, len(steps) - MAX_STEPS))
        started, finished = result.started_monotonic, result.finished_monotonic
        details["duration_ms"] = round(float(getattr(worker, "duration_ms", 0.0) or 0.0)
                                       or max(0.0, finished - started) * 1000.0, 2) if started else None
        self._close(run.run_id, outcome, reason, error, started=bool(started), **details)

    # Reading

    def recent(self, window: object, *, element_id: str = "", node_id: str = "", limit: int = 20) -> list[dict]:
        """Newest runs of the window's current project, without recipes and steps.

        ``element_id`` accepts the Canvas id or the persistent uuid of an
        element. Node ids repeat between schemes, so pass the element as well.
        Raises ``ValueError`` when the window has no identifiable project.
        """

        project = project_binding(window)
        rows = []
        for entry in reversed(self._entries.values()):
            source = entry.row["source"]
            if (entry.project != project
                    or element_id and element_id not in (source["element_id"], source["element_uuid"])
                    or node_id and node_id not in entry.nodes):
                continue
            row = {key: value for key, value in entry.row.items() if key not in _DETAILS}
            rows.append(deepcopy({**row, "step_count": len(entry.row["steps"]) + entry.row["steps_omitted"]}))
            if len(rows) >= limit:
                break
        return rows

    def read(self, window: object, run_id: str) -> dict | None:
        """One complete record of the window's current project."""

        entry = self._entries.get(str(run_id))
        if entry is None or entry.project != project_binding(window):
            return None
        return deepcopy(entry.row)

    # Storage

    @staticmethod
    def _row(run_id, kind, initiator, mode, ui_mode, *, owner_id, source, recipe=None,
             save_requested=False, live_preview=False) -> dict[str, Any]:
        return {
            "run_id": run_id, "kind": kind, "initiator": initiator, "owner_id": owner_id,
            "outcome": _RUNNING, "reason": "", "error": None, "started": None, "published": False,
            "started_at": _now(), "finished_at": "", "duration_ms": None,
            "mode": mode, "ui_mode": ui_mode, "save_requested": save_requested, "live_preview": live_preview,
            "source": source, "outputs": {}, "problem_step": None,
            "recipe": recipe, "steps": [], "steps_omitted": 0, "issues": [],
        }

    def _add(self, panel, nodes, row) -> None:
        try:
            project = project_binding(getattr(panel, "mw", None))
        except ValueError:
            project = None  # Nothing can prove which project may read this run.
        self._entries[row["run_id"]] = _Entry(project, row, nodes)
        self._trim(row["run_id"])

    def _close(self, run_id, outcome, reason, error=None, **details) -> None:
        entry = self._entries.get(run_id)
        if entry is None or entry.row["outcome"] != _RUNNING:
            return
        entry.row.update(details, outcome=outcome, reason=reason, error=error, finished_at=_now())
        self._trim(run_id)

    def _trim(self, changed: str) -> None:
        entry = self._entries[changed]
        entry.size = len(json.dumps(entry.row, default=str))
        while len(self._entries) > 1 and (
                len(self._entries) > MAX_RUNS or sum(item.size for item in self._entries.values()) > MAX_BYTES):
            # A slider drag leaves many replaced previews: they go first, open runs last.
            self._entries.pop(min(self._entries, key=lambda key: {"superseded": 0, _RUNNING: 2}.get(
                self._entries[key].row["outcome"], 1)))
