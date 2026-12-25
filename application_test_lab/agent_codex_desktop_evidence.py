"""Read-only, bounded observation of the real external application's callbacks.

Only the scenario-owned transport callback is decorated; every invocation and
result passes unchanged. No endpoint, bearer, pixel, source path or arbitrary
context/answer text is retained in the evidence.
"""
from copy import deepcopy
import json
import hashlib
from threading import Lock

from runtime.agent_hosts.mcp_server import McpToolResult


# Paths are output contracts, never evaluator values. Only finite scalar fields
# from disposable owner fixtures may enter a checkpoint or a model's JSON answer.
INSPECTION_PATHS = {
    "canvas.query_elements": {"total_count": "total_count"},
    "cv.explain_current_state": {"current_mode": "cv_state.mode.current_mode", "method": "cv_state.mode.method"},
    "cv.explain_pipeline": {key: "pipeline_summary." + key for key in
                            ("runtime_mode", "linear_steps", "enabled_linear_steps", "graph_nodes", "graph_edges")},
    "capture.explain_state": {key: "capture_state." + key for key in
                              ("source_type", "frame_count", "current_frame", "recording_state", "stream_active", "pending_media_import")},
    "capture.summarize_timeline_selection": {key: "selection_summary." + key for key in
                                             ("selection_count", "selected_frame_count")},
    "settings.explain_registry": {key: "registry." + key for key in ("provider_count", "spec_count")},
    "settings.read_value": {key: key for key in ("key", "value", "revision")},
    "project.target.current": {"project_id": "project_id", "mode": "mode", "context": "context",
                               "revision": "revision", "platform_id": "selection.platform_id", "available": "available"},
    "project.target.catalog": {"project_id": "project_id", "mode": "mode", "context": "context",
                               "revision": "revision", "platform_count": "platforms.length"},
}


def inspection_projection(kind, output):
    projection = {}
    for key, path in INSPECTION_PATHS[kind].items():
        value = output
        for part in path.split("."):
            value = len(value) if part == "length" and isinstance(value, (list, tuple)) else value[part]
        if not (value is None or type(value) in (bool, int, float) or isinstance(value, str) and len(value) <= 256):
            raise ValueError("Inspection evidence must be finite scalar data")
        projection[key] = value
    # Reject non-finite numbers instead of writing invalid JSON evidence.
    json.dumps(projection, allow_nan=False)
    return projection


def inspection_answer(value):
    if not isinstance(value, dict) or set(value) not in (
            {"request_id", "observations"}, {"request_id", "observations", "skill_name"}):
        return None
    if not isinstance(value["request_id"], str) or len(value["request_id"]) > 256:
        return None
    if "skill_name" in value and (not isinstance(value["skill_name"], str) or len(value["skill_name"]) > 160):
        return None
    observations = value["observations"]
    if not isinstance(observations, dict) or not observations or set(observations) - INSPECTION_PATHS.keys():
        return None
    for kind, fields in observations.items():
        if not isinstance(fields, dict) or set(fields) != set(INSPECTION_PATHS[kind]):
            return None
        if any(not (item is None or type(item) in (bool, int, float) or isinstance(item, str) and len(item) <= 256)
               for item in fields.values()):
            return None
    json.dumps(value, allow_nan=False)
    return value


def text_payload(result):
    if isinstance(result, dict):
        return result
    if isinstance(result, McpToolResult):
        texts = [row["text"] for row in result.content if row.get("type") == "text"]
        if len(texts) == 1:
            value = json.loads(texts[0])
            return value if isinstance(value, dict) else {}
    return {}


class DesktopCallEvidence:
    LIMIT = 500

    def __init__(self, target_id):
        self.target_id = target_id
        self._lock = Lock()
        self._rows = []
        self.overflow = False

    def snapshot(self):
        with self._lock:
            return deepcopy(self._rows)

    def attach(self, session):
        server = session.server
        if server is None or session.bundle is None:
            return False
        # Installation precedes the operator's Send. Never replace an active
        # callback, or another observer/owner's callback.
        with server._state:
            callback = server._call_callback
            if getattr(callback, "__self__", None) is not session or server._active_callbacks:
                return False

            def observed(name, arguments):
                request_id = session.request.request_id
                row = {"name": str(name), "request_id": request_id}
                if name == "screph_call":
                    row["tool"] = str(arguments.get("name", ""))
                    if row["tool"] == "canvas.move_objects":
                        values = arguments.get("arguments", {})
                        row["move"] = {key: deepcopy(values[key]) for key in
                            ("targets", "dx", "dy", "include_contents", "expected_revision") if key in values}
                elif name == "screph_skills":
                    row["command"] = arguments.get("command")
                    row["skill_ref"] = arguments.get("skill_ref")
                try:
                    result = callback(name, arguments)
                except Exception as error:
                    row["error_type"] = type(error).__name__
                    self._record(row)
                    raise
                try:
                    payload = text_payload(result)
                    row["status"] = str(payload.get("status", ""))
                    row["error_code"] = str(payload.get("error_code", ""))
                    if name == "screph_context":
                        row["context_request_id"] = payload.get("request_id")
                        row["decisions"] = [{key: item.get(key) for key in ("kind", "decision", "status")}
                            for item in payload.get("task_memory", {}).get("decisions", ())]
                    elif name == "screph_catalog":
                        row["tools"] = [item["name"] for item in payload.get("tools", ())]
                    elif name == "screph_status":
                        row.update(ready=payload.get("ready"), current_request_id=payload.get("request_id"))
                    elif name == "screph_skills":
                        if row["command"] == "list":
                            row["skills"] = [{key: item.get(key) for key in ("name", "skill_ref")}
                                             for item in payload.get("skills", ())[:128]]
                        elif row["command"] == "read":
                            text = payload.get("text", "")
                            row["skill_read"] = {key: payload.get(key) for key in ("name", "skill_ref", "relative_path")}
                            row["skill_read"].update(bytes=len(text.encode("utf-8")),
                                                    sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
                    elif row.get("tool") in INSPECTION_PATHS and row["status"] == "applied":
                        row["observation"] = inspection_projection(row["tool"], payload["output"])
                    elif row.get("tool") == "canvas.inspect_objects":
                        output = payload.get("output", {})
                        row["revision"] = output.get("revision")
                        row["objects"] = [{"id": item["id"], "bbox": item.get("geometry", {}).get("bbox")}
                            for item in output.get("objects", ())
                            if item.get("object_kind") == "element" and item.get("id") == self.target_id]
                    elif name == "screph_finish":
                        try:
                            answer = json.loads(arguments.get("answer", ""))
                        except (TypeError, ValueError):
                            answer = None
                        keys = {"object_id", "bbox", "request_id"}
                        row["answer"] = (answer if isinstance(answer, dict) and set(answer) == keys
                                         else inspection_answer(answer))
                except Exception as error:
                    # Evidence failures must not change the application's result.
                    row["evidence_error_type"] = type(error).__name__
                self._record(row)
                return result

            server._call_callback = observed
        return True

    def _record(self, row):
        with self._lock:
            if len(self._rows) < self.LIMIT:
                self._rows.append(row)
            else:
                self.overflow = True


def verify_desktop_flow(rows, *, target_id, before, after, first_request, continued_request):
    """Check real observations, independently of the model's final claim."""
    assert first_request and continued_request and first_request != continued_request
    moves = [row for row in rows if row.get("tool") == "canvas.move_objects"]
    assert len(moves) == 1 and moves[0]["status"] == "preview", "Expected one reviewed move proposal"
    move = moves[0]["move"]
    assert move["targets"] == [{"object_kind": "element", "id": target_id}]
    assert move["dx"] == 3 and move["dy"] == 4 and not move.get("include_contents", False)
    reads = [row for row in rows if row.get("tool") == "canvas.inspect_objects" and row["status"] == "applied"]
    initial = [row for row in reads if row["request_id"] == first_request and row["objects"] == [{"id": target_id, "bbox": before}]]
    final = [row for row in reads if row["request_id"] == continued_request and row["objects"] == [{"id": target_id, "bbox": after}]]
    assert initial and final and initial[0]["revision"] != final[-1]["revision"], "Missing fresh owner geometry reads"
    assert move["expected_revision"] == initial[-1]["revision"]
    assert rows.index(initial[0]) < rows.index(moves[0]) < rows.index(final[-1])
    contexts = [row for row in rows if row["name"] == "screph_context"]
    assert any(row.get("context_request_id") == first_request for row in contexts)
    assert any(row.get("context_request_id") == continued_request and
        {"kind": "canvas.move_objects", "decision": "approved", "status": "applied"} in row.get("decisions", ())
        for row in contexts), "Continuation did not read the actual approval receipt"
    for request_id in (first_request, continued_request):
        assert any(row["name"] == "screph_catalog" and row["request_id"] == request_id and
            {"canvas.inspect_objects", "canvas.move_objects"} <= set(row.get("tools", ())) for row in rows)
    finishes = [row for row in rows if row["name"] == "screph_finish"]
    assert len(finishes) == 1 and finishes[0]["status"] == "completed"
    assert finishes[0]["request_id"] == continued_request
    assert finishes[0]["answer"] == {"object_id": target_id, "bbox": after, "request_id": continued_request}
    assert rows.index(final[-1]) < rows.index(finishes[0])


def verify_inspection_flow(rows, *, expected, request_id, skills=False):
    assert request_id and expected
    assert all(row["request_id"] == request_id and not row.get("error_type")
               and not row.get("evidence_error_type") for row in rows), "Invalid or stale external evidence"
    assert any(row["name"] == "screph_context" and row.get("context_request_id") == request_id for row in rows)
    assert any(row["name"] == "screph_status" and row.get("current_request_id") == request_id
               and row.get("ready") is True for row in rows), "Missing live ready status"
    catalogs = [row for row in rows if row["name"] == "screph_catalog"]
    assert catalogs, "No current application catalog was read"
    observed = {}
    for index, row in enumerate(rows):
        if row["name"] != "screph_call":
            continue
        kind = row.get("tool")
        assert kind in {*expected, "agent.use_competence"}, "Unexpected application operation in read-only task"
        assert row.get("status") == "applied" and not row.get("error_code"), "Owner read did not succeed"
        if kind in expected:
            assert any(kind in catalog.get("tools", ()) for catalog in rows[:index]
                       if catalog["name"] == "screph_catalog"), "Owner tool was not discovered before calling"
            assert row.get("observation") == expected[kind], "Actual owner result differs from fixture oracle"
            observed[kind] = row["observation"]
    assert observed == expected, "Missing actual domain read"
    finishes = [row for row in rows if row["name"] == "screph_finish"]
    assert len(finishes) == 1 and finishes[0].get("status") == "completed"
    assert rows[-1] is finishes[0], "Calls continued after finish"
    answer = finishes[0].get("answer")
    assert isinstance(answer, dict) and answer.get("request_id") == request_id
    assert answer.get("observations") == expected, "Model answer does not reflect actual owner reads"
    if skills:
        lists = [row for row in rows if row["name"] == "screph_skills" and row.get("command") == "list"]
        reads = [row for row in rows if row["name"] == "screph_skills" and row.get("command") == "read"]
        assert lists and reads, "Skill catalog and actual SKILL.md read are required"
        assert any(read.get("skill_read", {}).get("bytes", 0) > 0
                   and not read["skill_read"].get("relative_path")
                   and read["skill_read"].get("name") == answer.get("skill_name")
                   and any(item == {"name": read["skill_read"]["name"], "skill_ref": read["skill_read"]["skill_ref"]}
                           for listing in rows[:rows.index(read)] if listing in lists for item in listing.get("skills", ()))
                   for read in reads), "Read must use a real enabled skill from this turn's list"
    else:
        assert set(answer) == {"request_id", "observations"}
