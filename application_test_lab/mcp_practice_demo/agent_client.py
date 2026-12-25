"""Scripted external MCP client that plays the agent tool in the MCP film.

It stands in for Claude Code, Codex or another MCP client with a fixed plan.
Every call goes through the authenticated loopback MCP transport of the running
Screph instance (the same application broker real agents discover), from a
worker thread so the GUI loop keeps serving the broker. It uses only public
application and task tools, never private Python/Qt objects, waits for owner
receipts and never repeats a mutation after an unknown outcome.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import threading
import time

from ai_agent.external.client import ScrephClient

FRAME_ID = re.compile(r"^canvas-frame-[a-f0-9]{32}$")
OBJECTIVE = ("Отметь на учебном снимке деталь, ориентир и решётку, опиши их назначение "
             "и сохрани проект в рабочей папке.")
REGIONS = {
    "деталь": ([252, 156, 208, 160], "Деталь, которую нужно найти на снимке."),
    "ориентир": ([554, 188, 121, 86], "Ориентир справа от детали."),
    "решётка": ([83, 369, 107, 90], "Решётка в левом нижнем углу снимка."),
}
ANNOTATIONS = {
    "ориентир": "Ориентир: по нему проверяется положение детали.",
    "деталь": "Деталь: основной объект поиска на учебном снимке.",
}


class AgentPhaseError(RuntimeError):
    pass


class ScriptedMcpAgent:
    """Runs one named phase at a time; the film waits for its completion."""

    def __init__(self, descriptor, *, image, output_root, timeout=60):
        self.client = ScrephClient(Path(descriptor), timeout=timeout)
        self.image = Path(image)
        self.output_root = Path(output_root)
        self.timeout = timeout
        self.task_id = ""
        self.image_id = ""
        self.catalog = set()
        self.elements = {}
        self.receipts = []
        self.calls = []
        self.completed = set()
        self.error = ""
        self.phase = ""
        self._thread = None

    @property
    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, phase):
        if self.busy:
            raise RuntimeError("The scripted agent is still running " + self.phase)
        handler = getattr(self, "_phase_" + phase)
        self.phase, self.error = phase, ""

        def run():
            try:
                handler()
                self.completed.add(phase)
            except BaseException as error:  # reported to the film; never retried
                self.error = f"{phase}: {type(error).__name__}: {error}"

        self._thread = threading.Thread(target=run, name="mcp-practice-agent", daemon=True)
        self._thread.start()

    def finished(self, phase):
        return phase in self.completed or bool(self.error)

    def join(self, seconds=5):
        if self._thread is not None:
            self._thread.join(seconds)

    # -- transport -------------------------------------------------------------
    def _app(self, name, arguments=None):
        deadline = time.monotonic() + self.timeout
        while True:
            result = self.client.tool(name, arguments or {})
            text = result["content"][0]["text"] if result.get("content") else "{}"
            try:
                data = json.loads(text)
            except ValueError:
                data = {"text": text}
            # Both refusals tell that the call did nothing: the window of Screph is busy for a while.
            if (not isinstance(data, dict) or time.monotonic() >= deadline
                    or data.get("error_code") not in ("agent.control.ui_busy", "agent.control.busy")):
                break
            time.sleep(.5)
        self.calls.append({"tool": name, "is_error": bool(result.get("isError")),
                           "status": data.get("status") if isinstance(data, dict) else None})
        if result.get("isError"):
            raise AgentPhaseError(f"{name} failed: {text[:400]}")
        return data

    def _task(self, tool, arguments=None):
        data = self._app("screph_app_task_tool", {"task_id": self.task_id, "tool": tool,
                                                  "arguments": arguments or {}})
        if isinstance(data, dict) and data.get("error_code"):
            raise AgentPhaseError(f"{tool}: {data['error_code']}")
        return data

    def _wait(self, predicate, label, seconds=None):
        deadline = time.monotonic() + (seconds or self.timeout)
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(.25)
        raise AgentPhaseError("Timed out: " + label)

    # -- task helpers ------------------------------------------------------------
    def _refresh(self):
        context = self._task("screph_context")
        frame = _find(context, lambda value: isinstance(value, str) and FRAME_ID.match(value))
        if frame:
            self.image_id = frame
        catalog = self._task("screph_catalog")
        self.catalog = {row["name"]: row for row in catalog.get("tools", []) if isinstance(row, dict)}
        return context

    def _ensure(self, name, competence):
        if name in self.catalog:
            return
        tool = self.catalog.get("agent.use_competence")
        if tool is None:
            raise AgentPhaseError("Neither " + name + " nor agent.use_competence is available")
        schema = tool.get("input_schema") or tool.get("inputSchema") or {}
        field = next(iter(schema.get("required") or schema.get("properties") or ["competence"]))
        self._read("agent.use_competence", {field: competence})
        self._refresh()
        if name not in self.catalog:
            raise AgentPhaseError(name + " is unavailable after agent.use_competence")

    def _read(self, name, arguments):
        result = self._task("screph_call", {"name": name, "arguments": arguments})
        if isinstance(result, dict) and result.get("status") in {"blocked", "failed", "error"}:
            raise AgentPhaseError(f"{name}: {json.dumps(result, ensure_ascii=False)[:400]}")
        return result.get("output", result) if isinstance(result, dict) else result

    def _apply(self, name, arguments):
        """Prepare one owner change; the delegated full-access host applies it."""
        before = len(self._decisions())
        result = self._task("screph_call", {"name": name, "arguments": arguments})
        status = result.get("status") if isinstance(result, dict) else None
        if status not in {"preview", "applied", "completed"}:
            raise AgentPhaseError(f"{name} was not prepared: {json.dumps(result, ensure_ascii=False)[:400]}")

        def applied():
            state = self._task("screph_status")
            decisions = (state.get("task") or {}).get("decisions") or []
            if state.get("ready") and len(decisions) > before:
                return decisions[-1]
            return None
        decision = self._wait(applied, name + " receipt")
        if decision.get("status") != "applied":
            raise AgentPhaseError(f"{name} receipt: {json.dumps(decision, ensure_ascii=False)[:400]}")
        self.receipts.append({"action": name, "status": decision.get("status")})
        self._refresh()
        return decision

    def _decisions(self):
        state = self._task("screph_status")
        return (state.get("task") or {}).get("decisions") or []

    def _inspect(self):
        output = self._read("canvas.inspect_objects", {"object_kind": "element"})
        rows = _find_all(output, lambda value: isinstance(value, dict) and "name" in value and "id" in value)
        self.elements = {row["name"]: str(row["id"]) for row in rows}
        revision = output.get("revision") if isinstance(output, dict) else None
        if not revision:
            raise AgentPhaseError("canvas.inspect_objects returned no revision")
        return revision

    def _regions(self, names):
        regions = [{"name": name, "description": REGIONS[name][1], "purpose": "element",
                    "shape": "rect", "box": REGIONS[name][0]} for name in names]
        self._ensure("canvas.create_regions", "canvas")
        # The owner requires the region purposes and markup catalog in this turn.
        self._read("canvas.describe_region_tools", {})
        return self._apply("canvas.create_regions", {"image_id": self.image_id, "regions": regions})

    def _annotate(self, name):
        revision = self._inspect()
        if name not in self.elements:
            raise AgentPhaseError("The region to annotate is absent: " + name)
        return self._apply("canvas.set_annotation", {"subject_id": self.elements[name],
                                                     "text": ANNOTATIONS[name], "expected_revision": revision})

    # -- film phases -----------------------------------------------------------
    def _phase_connect(self):
        status = self._app("screph_app_status")
        if status.get("status") != "ready" or not status.get("ui_ready"):
            raise AgentPhaseError("Screph is not ready: " + str(status.get("status")))
        self._app("screph_app_instructions")
        listing = self._app("screph_app_skills", {"operation": "list"})
        rows = _find_all(listing, lambda value: isinstance(value, dict)
                         and (value.get("skill_id") or value.get("id")) == "screph.project-workflow")
        if not rows:
            raise AgentPhaseError("screph.project-workflow is absent from screph_app_skills")
        self._app("screph_app_skills", {"operation": "read", "skill_id": "screph.project-workflow"})

    def _phase_task(self):
        document = self._app("screph_app_inspect_document")
        revision = _find(document, lambda value: isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value or ""),
                         keys=("revision", "expected_revision"))
        if not revision:
            raise AgentPhaseError("screph_app_inspect_document returned no revision")
        digest = sha256(self.image.read_bytes()).hexdigest()
        receipt = self._app("screph_app_open_document", {"path": str(self.image.resolve()), "kind": "image",
                                                         "expected_revision": revision, "sha256": digest})
        if not receipt.get("operation_id"):
            raise AgentPhaseError(f"screph_app_open_document refused: {receipt.get('error_code')}")

        def opened():
            current = self._app("screph_app_document_operation_status", {"operation_id": receipt["operation_id"]})
            return current if current.get("state") == "completed" else None
        opening = self._wait(opened, "image document opened")
        if opening["status"] != "applied":
            raise AgentPhaseError(f"The image document was not opened: {opening.get('error_code')}")
        self.output_root.mkdir(parents=True, exist_ok=True)
        task = self._app("screph_app_open_task", {
            "idempotency_key": "mcp-practice-film", "objective": OBJECTIVE, "surface": "selector",
            "execution": "external", "mode": "delegated", "artifact_consent": True,
            "output_root": str(self.output_root.resolve())})
        self.task_id = task.get("control_task_id") or ""
        if not self.task_id:
            raise AgentPhaseError("screph_app_open_task returned no control_task_id")
        self._wait(lambda: (self._app("screph_app_task_status", {"task_id": self.task_id}) or {}).get("connection"),
                   "task connection")
        self._refresh()
        if not self.image_id:
            raise AgentPhaseError("The task context has no Canvas frame")

    def _phase_regions(self):
        self._regions(("деталь", "ориентир"))
        self._annotate("ориентир")

    def _phase_grid(self):
        self._regions(("решётка",))

    def _phase_detail(self):
        self._annotate("деталь")

    def _phase_save(self):
        # agent.use_competence replaces the catalog: read the Canvas revision first.
        revision = self._inspect()
        self._ensure("project.save_current", "project_data")
        decision = self._apply("project.save_current", {"name": "mcp_practice", "expected_revision": revision})
        self.receipts[-1]["saved"] = bool(decision)

    def _phase_finish(self):
        self._task("screph_finish", {"answer": "Деталь, ориентир и решётка отмечены, описания заданы, "
                                               "проект сохранён в рабочей папке."})


def _find(value, predicate, keys=None):
    """First matching leaf; with keys, only values stored under those keys."""
    stack = [value]
    while stack:
        current = stack.pop(0)
        if isinstance(current, dict):
            for key, item in current.items():
                if (keys is None or key in keys) and not isinstance(item, (dict, list)) and predicate(item):
                    return item
                if isinstance(item, (dict, list)):
                    stack.append(item)
        elif isinstance(current, list):
            for item in current:
                if not isinstance(item, (dict, list)) and keys is None and predicate(item):
                    return item
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return None


def _find_all(value, predicate):
    found, stack = [], [value]
    while stack:
        current = stack.pop(0)
        if predicate(current):
            found.append(current)
        if isinstance(current, dict):
            stack.extend(item for item in current.values() if isinstance(item, (dict, list)))
        elif isinstance(current, list):
            stack.extend(item for item in current if isinstance(item, (dict, list)))
    return found
