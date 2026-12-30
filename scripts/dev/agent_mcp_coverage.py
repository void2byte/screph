"""Opt-in pytest observation of Agent boundaries; never records tool payloads.

Usage: python -m pytest -p scripts.dev.agent_mcp_coverage --agent-mcp-report PATH TESTS
The JSON is source-fixture evidence, not native CLI/Desktop qualification.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
import inspect
import json
from pathlib import Path
import re
import sys
import threading

import pytest


WRAPPERS = ("screph_context", "screph_catalog", "screph_call", "screph_skills",
            "screph_status", "screph_finish")
STATUSES = frozenset({"applied", "preview", "blocked", "failed", "cancelled", "completed",
                     "pending", "accepted", "processing", "awaiting_review", "turn_changed",
                     "awaiting_confirmation", "ready", "running", "unobserved", "unknown", "rejected", "closed",
                     "not_supported", "unsupported", "error", "ok", "succeeded", "returned"})
BLOCKED = frozenset({"blocked", "cancelled", "failed", "error", "not_supported", "unsupported", "rejected", "closed"})
CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z0-9_]+){1,9}\Z")


def _result_metadata(result):
    """Read only the finite top-level status/code, never retain a returned object."""
    payload = getattr(result, "payload", result)
    if not isinstance(payload, Mapping):
        content = getattr(result, "content", ())
        payload = {}
        for item in content:
            if isinstance(item, Mapping) and item.get("type") == "text":
                raw = item.get("text")
                if isinstance(raw, str):
                    try:
                        decoded = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(decoded, Mapping):
                        payload = decoded
                        break
        if not payload:
            payload = {"status": getattr(result, "status", None),
                       "error_code": getattr(result, "error_code", None)}
    status = getattr(payload.get("status"), "value", payload.get("status"))
    code = payload.get("error_code")
    return {"status": status if isinstance(status, str) and status in STATUSES else "returned",
            "error_code": code if isinstance(code, str) and len(code) <= 120 and CODE.fullmatch(code) else ""}


class CoverageObserver:
    def __init__(self, nodeid, names, sink):
        self.nodeid, self.names, self.sink = nodeid, frozenset(names), sink
        self._local = threading.local()

    def wrap(self, original, *, boundary, name_argument=1, transport=False):
        @wraps(original)
        def observed(*args, **kwargs):
            previous = getattr(self._local, "http", False)
            if transport:
                self._local.http = True
            request_boundary = boundary.startswith(("runtime.", "router.", "adapter."))
            name = args[name_argument] if len(args) > name_argument else kwargs.get(
                "request" if request_boundary else "kind" if boundary == "tool_session.invoke" else "name")
            if request_boundary:
                name = getattr(name, "kind", None)
            layer = ("adapter-direct" if boundary.startswith("adapter.") else
                     "router-direct" if boundary.startswith("router.") else
                     "HTTP-external" if getattr(self._local, "http", False) else "direct-owner")
            # Names are accepted only from the registry, never from arbitrary arguments.
            known = isinstance(name, str) and name in self.names
            try:
                result = original(*args, **kwargs)
            except BaseException as exc:
                if known:
                    self.sink.append({"nodeid": self.nodeid, "name": name, "layer": layer,
                                      "boundary": boundary, "status": "exception", "error_code": "",
                                      "exception_type": type(exc).__name__})
                raise
            else:
                if known:
                    try:
                        metadata = _result_metadata(result)
                    except Exception:
                        # Diagnostics must never change a successful application call.
                        metadata = {"status": "returned", "error_code": ""}
                    self.sink.append({"nodeid": self.nodeid, "name": name, "layer": layer,
                                      "boundary": boundary, **metadata})
                return result
            finally:
                if transport:
                    self._local.http = previous
        return observed

    @contextmanager
    def installed(self, targets):
        replacements = []
        try:
            for owner, method, boundary in targets:
                original = getattr(owner, method)
                wrapped = self.wrap(original, boundary=boundary, transport=boundary == "http.dispatch")
                setattr(owner, method, wrapped)
                replacements.append((owner, method, original, wrapped))
            yield
        finally:
            for owner, method, original, wrapped in reversed(replacements):
                # A test-owned replacement must not be overwritten by observer cleanup.
                if getattr(owner, method) is wrapped:
                    setattr(owner, method, original)


def _loaded_adapter_targets():
    """Observe only loaded canonical classes, without importing extra adapters."""
    seen = set()
    for module in tuple(sys.modules.values()):
        module_name = getattr(module, "__name__", "")
        if not module_name.startswith("ai_agent.adapters."):
            continue
        for owner in tuple(vars(module).values()):
            if not isinstance(owner, type) or owner.__module__ != module_name or id(owner) in seen:
                continue
            seen.add(id(owner))
            for method in ("preview", "apply"):
                if inspect.isfunction(vars(owner).get(method)):
                    yield owner, method, "adapter." + module_name.removeprefix("ai_agent.adapters.") + "." + owner.__name__ + "." + method


def _targets(include_adapters=False):
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.external.session import ExternalAgentSession
    from ai_agent.runtime import AIAgentRuntime
    from ai_agent.tools.service import AgentApplicationToolService
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
    targets = ((AgentToolSession, "invoke", "tool_session.invoke"),
            (ExternalAgentSession, "call", "external_session.call"),
            (AgentApplicationToolService, "call_content", "tool_service.call_content"),
            (AIAgentRuntime, "preview_action", "runtime.preview_action"),
            (AIAgentRuntime, "apply_action", "runtime.apply_action"),
            (AuthenticatedLoopbackMcpServer, "_invoke", "http.dispatch"))
    if include_adapters:
        from ai_agent.action_router import AgentActionRouter
        targets += ((AgentActionRouter, "preview", "router.preview"),
                    (AgentActionRouter, "apply", "router.apply"), *_loaded_adapter_targets())
    return targets


def _inventory():
    from ai_agent.action_registry import build_default_action_registry
    specs = build_default_action_registry().specs()
    rows = [{"name": spec.kind, "title": spec.title, "category": "ActionSpec", "competence": spec.competence,
             "adapter": spec.adapter_key, "risk": spec.risk_level.value,
             "policy_gate": spec.policy_gate, "has_schema": spec.input_schema is not None,
             "required_prerequisites": _prerequisites(spec)}
            for spec in specs]
    rows.append({"name": "agent.use_competence", "title": "Выбрать инструменты компетенции", "category": "discovery"})
    titles = ("Прочитать контекст задачи", "Прочитать актуальный каталог", "Вызвать предметную команду",
              "Прочитать разрешённые навыки", "Прочитать состояние задачи", "Вернуть итоговый ответ")
    rows.extend({"name": name, "title": title, "category": "MCP-wrapper"} for name, title in zip(WRAPPERS, titles))
    return rows


def _prerequisites(spec):
    """Contract conditions only; an unevaluated condition is never a blocker."""
    requirements = {"enabled_competence": spec.competence,
                    "attached_owner_adapter": spec.adapter_key,
                    "enabled_policy_gate": spec.policy_gate or None,
                    "owner_review_required": spec.permission_required,
                    "required_input_keys": list((spec.input_schema or {}).get("required", ())),
                    "current_owner_scope_and_revisions": True}
    if spec.adapter_key == "canvas_regions" or spec.kind in {
            "canvas.inspect_crop", "canvas.create_feature", "canvas.refresh_feature_assets", "cv.inspect_run_image"}:
        requirements["approved_task_image"] = "canvas_frame"
    if spec.kind == "cv.sequence.inspect_frame":
        requirements["approved_task_image"] = "sequence_frame"
    if spec.adapter_key in {"learning_dataset", "cv_auto_tune"}:
        requirements["available_owner"] = True
    if spec.adapter_key == "runtime_workbench":
        requirements["explicit_runtime_session_attachment"] = True
    if spec.kind.startswith(("cv.industrial.", "cv.general.", "cv.gui_automation.",
                             "cv.ground_robotics.", "cv.uav.")):
        requirements["available_cv_mode_provider"] = spec.kind.split(".")[1]
    return requirements


def static_references(root, names):
    """Literal references are discovery hints only; no execution credit."""
    references = {name: [] for name in names}
    pattern = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) + r")(?![A-Za-z0-9_.])")
    for path in sorted((root / "tests").glob("test_*.py")):
        relative = path.relative_to(root).as_posix()
        for line, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name in {match.group(1) for match in pattern.finditer(text)}:
                references[name].append({"file": relative, "line": line})
    return references


def build_report(inventory, events, tests, references, *, exitstatus, test_runs=None):
    def fully_passed(event):
        run_tests = (test_runs or {}).get(event.get("run_id"), tests)
        return all(run_tests.get(event["nodeid"], {}).get(phase) == "passed" for phase in ("setup", "call", "teardown"))
    grouped = {row["name"]: [] for row in inventory}
    for event in events:
        grouped[event["name"]].append(event)
    rows = []
    for original in inventory:
        calls = grouped[original["name"]]
        successful = [e for e in calls if e["status"] not in BLOCKED | {"exception", "awaiting_review", "turn_changed"}]
        passing = [e for e in successful if fully_passed(e)]
        state = "executed" if successful else "blocked" if calls else "not_exercised"
        applied = [e for e in calls if e["boundary"] == "runtime.apply_action" and e["status"] == "applied"]
        rows.append({**original, "fresh_state": state, "observed_calls": len(calls),
                     "statuses": dict(Counter(e["status"] for e in calls)),
                     "layers": sorted({e["layer"] for e in calls}),
                     "statuses_by_layer": {layer: dict(Counter(e["status"] for e in calls if e["layer"] == layer))
                                           for layer in sorted({e["layer"] for e in calls})},
                     "observed_boundaries": sorted({e["boundary"] for e in calls}),
                     "test_nodeids": sorted({e["nodeid"] for e in calls}),
                     "owner_apply_observed": bool(applied),
                     "owner_mutation_apply_observed": bool(applied) and original.get("risk") not in {None, "read_only"},
                     "positive_outcome_in_passing_test": bool(passing),
                     "passing_test_nodeids": sorted({e["nodeid"] for e in passing}),
                     "failed_or_incomplete_test_nodeids": sorted({e["nodeid"] for e in calls if not fully_passed(e)}),
                     "owner_mutation_apply_in_passing_test": original.get("risk") not in {None, "read_only"}
                         and any(e["boundary"] == "runtime.apply_action" and e["status"] == "applied" for e in passing),
                     "static_literal_references": references.get(original["name"], [])})
    return {"format_version": 1, "created_utc": datetime.now(timezone.utc).isoformat(),
            "qualification": "source-fixture; no native model or Desktop qualification",
            "semantics": {"executed": "Observed boundary returned a non-blocked result; preview/read/ACK is not proof of effect or terminal job.",
                          "positive_outcome_in_passing_test": "At least one non-blocked return belongs to a test whose recorded setup/call/teardown all passed; still not proof of native or terminal effects.",
                          "blocked": "Calls were observed, but none returned a non-blocked outcome; inspect individual failed/blocked/exception statuses. This is not proof of a missing external prerequisite.",
                          "not_exercised": "No observed call in this batch; never inferred to be blocked.",
                          "required_prerequisites": "Static contract conditions, not evaluated readiness or proven missing prerequisites.",
                          "owner_apply_observed": "runtime.apply_action returned applied in this fixture; reads and mocked owners may also return applied.",
                          "HTTP-external": "Observed inside authenticated loopback server _invoke on the same thread.",
                          "direct-owner": "No same-thread HTTP dispatch proof, including GUI-dispatched invocations of HTTP requests.",
                          "adapter-direct": "Optional direct production adapter boundary observation; never HTTP/native qualification.",
                          "router-direct": "Optional direct router validation/dispatch observation; never HTTP/native qualification.",
                          "static_literal_references": "Text discovery only; not execution coverage."},
            "pytest_exitstatus": None if exitstatus is None else int(exitstatus), "tests": tests,
            "summary": {"inventory": len(rows), "action_specs": sum(r["category"] == "ActionSpec" for r in rows),
                        "fresh_states": dict(Counter(r["fresh_state"] for r in rows)),
                        "events": len(events)}, "inventory": rows, "events": events}


def merge_reports(named_reports):
    """Union actual calls while keeping every input run/outcome identifiable."""
    reports = list(named_reports)
    if not reports:
        raise ValueError("At least one coverage report is required")
    inventory = reports[0][1]["inventory"]
    names = {row["name"] for row in inventory}
    events, tests, runs = [], {}, []
    precedence = {"passed": 0, "skipped": 1, "failed": 2}
    for run_id, report in reports:
        if report.get("format_version") != 1 or {row["name"] for row in report["inventory"]} != names:
            raise ValueError("Coverage inventories differ; do not merge different command sets")
        if any(row["id"] == run_id for row in runs):
            raise ValueError("Coverage run IDs must be unique")
        runs.append({"id": run_id, "created_utc": report["created_utc"],
                     "pytest_exitstatus": report["pytest_exitstatus"],
                     "run_complete": report.get("run_complete", report["pytest_exitstatus"] is not None), "tests": report["tests"]})
        for event in report["events"]:
            if event["name"] not in names:
                raise ValueError("Unknown observed command")
            events.append({key: value for key, value in event.items()
                           if key in {"nodeid", "name", "layer", "boundary", "status", "error_code", "exception_type"}} | {"run_id": run_id})
        for nodeid, phases in report["tests"].items():
            target = tests.setdefault(nodeid, {})
            for phase, outcome in phases.items():
                if precedence[outcome] >= precedence.get(target.get(phase), -1):
                    target[phase] = outcome
    references = {row["name"]: row.get("static_literal_references", []) for row in inventory}
    merged = build_report(inventory, events, tests, references,
                          exitstatus=max(report["pytest_exitstatus"] if report["pytest_exitstatus"] is not None else 2 for _, report in reports),
                          test_runs={run["id"]: run["tests"] for run in runs})
    merged["merged_runs"] = runs
    merged["run_complete"] = all(run["run_complete"] for run in runs)
    return merged


class CoveragePlugin:
    def __init__(self, path, root, reference_report=None, include_adapters=False):
        self.path, self.root = Path(path), Path(root)
        self.inventory = _inventory()
        self.names = {r["name"] for r in self.inventory}
        self.events, self.tests = [], {}
        self.active_nodeid = None
        self.stage = "configured"
        self.references = {}
        self.reference_report = reference_report
        self.include_adapters = include_adapters
        if reference_report:
            reference = json.loads(Path(reference_report).read_text(encoding="utf-8"))
            if {row["name"] for row in reference["inventory"]} != self.names:
                raise ValueError("Static reference inventory differs from current registry")
            self.references = {row["name"]: row.get("static_literal_references", []) for row in reference["inventory"]}

    def _write(self, *, exitstatus=None, complete=False):
        report = build_report(self.inventory, self.events, self.tests, self.references, exitstatus=exitstatus)
        report["run_complete"] = complete
        report["active_nodeid"] = self.active_nodeid
        report["stage"] = self.stage
        report["static_reference_report"] = Path(self.reference_report).name if self.reference_report else None
        report["adapter_observation_enabled"] = self.include_adapters
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def pytest_runtest_logstart(self, nodeid, location):
        self.stage = "running_tests"
        self.active_nodeid = nodeid
        self._write()

    def pytest_sessionstart(self, session):
        self.stage = "collection"
        self._write()

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item, nextitem):
        observer = CoverageObserver(item.nodeid, self.names, self.events)
        with observer.installed(_targets(self.include_adapters)):
            yield

    def pytest_runtest_logreport(self, report):
        self.tests.setdefault(report.nodeid, {})[report.when] = report.outcome
        if report.when == "teardown":
            self.active_nodeid = None
        if report.failed or report.when == "teardown":
            self._write()

    def pytest_sessionfinish(self, session, exitstatus):
        if not self.reference_report:
            self.references = static_references(self.root, self.names)
        self.stage = "finished"
        self._write(exitstatus=exitstatus, complete=True)


def pytest_addoption(parser):
    parser.addoption("--agent-mcp-report", help="Write payload-free Agent boundary coverage JSON")
    parser.addoption("--agent-mcp-reference-report", help="Reuse only static literal references from a matching inventory report")
    parser.addoption("--agent-mcp-adapters", action="store_true", help="Also observe already loaded production adapter/router methods as separate direct layers")


def pytest_configure(config):
    path = config.getoption("--agent-mcp-report")
    if path:
        config.pluginmanager.register(CoveragePlugin(path, config.rootpath, config.getoption("--agent-mcp-reference-report"),
                                                   config.getoption("--agent-mcp-adapters")), "agent-mcp-coverage-observer")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--merge", nargs="+", type=Path, default=[], help="Union previously observed JSON runs; never synthesizes execution")
    parser.add_argument("--enrich", type=Path, help="Refresh only static inventory metadata from this report")
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    if options.merge:
        output = merge_reports((path.name, json.loads(path.read_text(encoding="utf-8"))) for path in options.merge)
    else:
        # Inventory-only mode is deliberately not execution evidence.
        inventory = _inventory()
        output = build_report(inventory, [], {}, static_references(root, {r["name"] for r in inventory}), exitstatus=0)
    if options.enrich:
        reference = json.loads(options.enrich.read_text(encoding="utf-8"))
        static = {row["name"]: row for row in reference["inventory"]}
        if static.keys() != {row["name"] for row in output["inventory"]}:
            raise SystemExit("Static inventory differs; refusing enrichment")
        keys = {"title", "category", "competence", "adapter", "risk", "policy_gate", "has_schema",
                "required_prerequisites", "static_literal_references"}
        output["inventory"] = [{**row, **{key: value for key, value in static[row["name"]].items() if key in keys}}
                               for row in output["inventory"]]
        output["static_inventory_reference"] = options.enrich.name
    destination = options.output
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
