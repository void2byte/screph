"""Opt-in installed Codex -> production Workspace review -> Canvas mutation.

One CLI process observes two real Screph requests. The only test-specific host
policy is a narrower invocation allowlist (inspect_objects/move_objects); the
Workspace, ExternalAgentSession, review, owner apply and continuation are real.
Synthetic Canvas and temporary stores contain no user project or source. The
offline HTTP probe qualifies this harness, never a model or Desktop frontend.
"""

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Lock
import time
import tomllib

import pytest

from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.client import ScrephClient
from ai_agent.external.session import ExternalAgentSession
from ai_agent.ui.workspace import AgentWorkspaceWindow
from runtime.agent_hosts.codex.policy import base_launch_config
from tests.test_agent_external_session import isolated_external_environment, payload, remote
from tests.test_ai_agent_canvas_geometry import geometry
from tests.test_ai_agent_element_commands import commands


TOOLS = ("screph_context", "screph_catalog", "screph_call", "screph_status", "screph_finish")
ACTIONS = ("canvas.inspect_objects", "canvas.move_objects")
TARGET = {"object_kind": "element", "id": "2"}
DELTA = {"dx": 3, "dy": 4}
PROMPT = (
    "One bounded synthetic Screph qualification. Use ONLY the screph MCP tools, "
    "sequentially. No shell, files, web, other services, skills or subagents. "
    "First read screph_context and remember its request_id, then screph_catalog. "
    "Call screph_call canvas.inspect_objects with arguments {} and read the actual "
    "element 2 geometry.bbox and revision. Prepare EXACTLY ONE canvas.move_objects "
    "call: targets [{object_kind: element, id: '2'}], dx 3, dy 4, "
    "include_contents false, expected_revision from that fresh inspection. "
    "This returns a preview; it does NOT apply the move. Do NOT repeat the move. "
    "The test host will approve its ordinary Screph review card. Wait by calling "
    "screph_status sequentially until ready is true AND request_id differs from "
    "the first context request_id. If status says turn_changed read status again. "
    "Then read screph_context AND screph_catalog again; check the approved/applied "
    "canvas.move_objects receipt in task_memory.decisions. Call canvas.inspect_objects "
    "again with {} in this new request. Read the actual post-review bbox; do not "
    "infer it merely by adding the delta. Call screph_finish with answer containing "
    "ONLY JSON with keys object_kind, id, x, y, w, h, request_id (new context ID). "
    "Use the fresh actual inspection coordinates. Return that same JSON as the final "
    "text. If a step is unavailable, report failure without guessing or another move."
)


class _ConfigurationChanged(RuntimeError):
    pass


def _configuration_hash(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _require_unchanged_config(path, expected_sha256):
    # Fail during the model process, not just at its final postcondition. The
    # caller's finally block stops its process tree; never restore user config.
    if _configuration_hash(path) != expected_sha256:
        raise _ConfigurationChanged("Personal Codex configuration changed; stop this qualification without retry")


def _text_result(result):
    assert not result.get("isError"), "MCP returned an error"
    texts = [block["text"] for block in result["content"] if block["type"] == "text"]
    assert len(texts) == 1
    return json.loads(texts[0])


def _bbox(output):
    rows = [row for row in output["objects"] if
            row["object_kind"] == TARGET["object_kind"] and row["id"] == TARGET["id"]]
    assert len(rows) == 1
    return rows[0]["geometry"]["bbox"]


def _answer(bbox, request_id):
    return {**TARGET, **bbox, "request_id": request_id}


def audit_mutation_calls(calls, *, before, after, first_request, next_request):
    """Fail closed on extra tools, repeated proposals or invented observations."""
    assert first_request and next_request and first_request != next_request
    assert calls and all(row["name"] in TOOLS for row in calls)
    decoded = [(row, _text_result(row["result"])) for row in calls]
    moves = [(i, row, result) for i, (row, result) in enumerate(decoded)
             if row["name"] == "screph_call" and row["arguments"].get("name") == ACTIONS[1]]
    assert len(moves) == 1, "Exactly one move proposal is allowed"
    assert all(row["arguments"].get("name") in ACTIONS for row in calls if row["name"] == "screph_call")
    move_index, move, prepared = moves[0]
    assert prepared["status"] == "preview" and not prepared.get("error_code")
    inspections = [(i, row, result) for i, (row, result) in enumerate(decoded)
                   if row["name"] == "screph_call" and row["arguments"].get("name") == ACTIONS[0]]
    assert len(inspections) == 2
    initial_index, initial, initial_result = inspections[0]
    final_index, final, final_result = inspections[1]
    assert initial_index < move_index < final_index
    assert initial["arguments"]["arguments"] == final["arguments"]["arguments"] == {}
    assert initial_result["status"] == final_result["status"] == "applied"
    assert _bbox(initial_result["output"]) == before
    assert _bbox(final_result["output"]) == after
    assert initial_result["output"]["revision"] != final_result["output"]["revision"]
    assert move["arguments"]["arguments"] == {
        "targets": [TARGET], **DELTA, "include_contents": False,
        "expected_revision": initial_result["output"]["revision"],
    }
    contexts = [(i, result) for i, (row, result) in enumerate(decoded) if row["name"] == "screph_context"]
    assert len(contexts) == 2
    assert contexts[0][0] < initial_index and contexts[0][1]["request_id"] == first_request
    assert move_index < contexts[1][0] < final_index and contexts[1][1]["request_id"] == next_request
    catalogs = [(i, result) for i, (row, result) in enumerate(decoded) if row["name"] == "screph_catalog"]
    assert len(catalogs) == 2
    assert contexts[0][0] < catalogs[0][0] < initial_index
    assert contexts[1][0] < catalogs[1][0] < final_index
    assert all({tool["name"] for tool in result["tools"]} == set(ACTIONS) for _, result in catalogs)
    receipts = [row for row in contexts[1][1]["task_memory"]["decisions"] if row.get("kind") == ACTIONS[1]]
    assert len(receipts) == 1
    assert receipts[0]["decision"] == "approved" and receipts[0]["status"] == "applied"
    assert receipts[0]["output"] == {"operation": "move", "count": 1, "undo_available": True}
    assert any(move_index < i < contexts[1][0] and row["name"] == "screph_status"
               and result.get("ready") is True and result.get("request_id") == next_request
               for i, (row, result) in enumerate(decoded))
    finishes = [(i, row, result) for i, (row, result) in enumerate(decoded) if row["name"] == "screph_finish"]
    assert len(finishes) == 1
    finish_index, finish, returned = finishes[0]
    assert final_index < finish_index == len(calls) - 1 and returned["status"] == "completed"
    answer = json.loads(finish["arguments"]["answer"])
    assert answer == _answer(after, next_request)
    return {"before": before, "observed_after": after, "first_request_id": first_request,
            "continued_request_id": next_request, "move_proposals": 1,
            "reviewed_receipts": 1, "fresh_inspections": 2, "answer": answer}


def _skill_discovery_startup_warning():
    config_path = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "config.toml"
    return ("Under-development features enabled: skip_host_skill_discovery. "
            "Under-development features are incomplete and may behave unpredictably. "
            "To suppress this warning, set `suppress_unstable_features_warning = true` in "
            f"{config_path}.")


def _known_startup_warning(message):
    return ((message.startswith("Codex is ignoring ") and
             "unrecognized configuration setting" in message)
            or message == _skill_discovery_startup_warning())


def audit_model_events(events, host_calls, **expected):
    assert any(event.get("type") == "turn.completed" for event in events)
    assert not any(event.get("type") in {"error", "turn.failed"} for event in events)
    items = [event["item"] for event in events if isinstance(event.get("item"), dict)]
    # Inspect started items too: a forbidden tool that failed cannot disappear
    # merely because it has no item.completed notification.
    assert all(item.get("type") in {"agent_message", "mcp_tool_call", "error", "reasoning"} for item in items)
    completed = [event["item"] for event in events if event.get("type") == "item.completed"]
    warnings = [item["message"] for item in completed if item["type"] == "error"]
    assert all(_known_startup_warning(message) for message in warnings)
    calls = [item for item in completed if item["type"] == "mcp_tool_call"]
    assert all(item.get("server") == "screph" and item.get("tool") in TOOLS for item in items
               if item["type"] == "mcp_tool_call")
    assert all(item["status"] == "completed" and item.get("error") is None for item in calls)
    observed = [{"name": row["tool"], "arguments": row["arguments"], "result": row["result"]} for row in calls]
    assert len(observed) == len(host_calls)
    for model, host in zip(observed, host_calls):
        assert model["name"] == host["name"] and model["arguments"] == host["arguments"]
        assert _text_result(model["result"]) == _text_result(host["result"])
    evidence = audit_mutation_calls(observed, **expected)
    messages = [item["text"] for item in completed if item["type"] == "agent_message"]
    assert messages and json.loads(messages[-1]) == evidence["answer"]
    return {**evidence, "only_screph_tools_used": True, "configuration_warnings": warnings,
            "final_answer": messages[-1]}


class _BoundedWorkspace(AgentWorkspaceWindow):
    def _invocation_context_payload(self, context):
        invocation = super()._invocation_context_payload(context)
        return replace(invocation, allowed_actions=ACTIONS,
                       policy_gates={**invocation.policy_gates, "enforce_allowed_actions": True})


def _canvas_state(commands):
    return {"elements": {key: item.geometry_v1.bounds.to_bbox_payload()
                         for key, item in commands.canvas.elements_cache.items()},
            "feature": commands.canvas.features_cache["feat_1"].geometry.geometry_v1.bounds.to_bbox_payload(),
            "history_count": commands.history.stack.count()}


class _Probe:
    def __init__(self, commands, tmp_path, qtbot, monkeypatch):
        self.commands, self.qtbot = commands, qtbot
        self.calls, self.review, self.results = [], None, []
        self.lock = Lock()
        self.before_state = _canvas_state(commands)
        self.before = self.before_state["elements"][TARGET["id"]]
        self.after = {**self.before, "x": self.before["x"] + DELTA["dx"], "y": self.before["y"] + DELTA["dy"]}
        original = ExternalAgentSession.call

        def recorded_call(session, name, arguments):
            with self.lock:
                row = {"name": name, "arguments": deepcopy(arguments), "request_id_at_entry": session.request.request_id}
                self.calls.append(row)
            result = original(session, name, arguments)
            row["result"] = ({"content": list(result.content), "isError": result.is_error}
                if hasattr(result, "content") else {"content": [{"type": "text", "text": json.dumps(result)}], "isError": False})
            return result

        monkeypatch.setattr(ExternalAgentSession, "call", recorded_call)
        commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
        commands.settings.set_setting("codex_agent.permission_mode", "confirm")
        self.window = _BoundedWorkspace(runtime=commands.runtime, context=commands.context,
            store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
            state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
        qtbot.addWidget(self.window)
        self.window._chat_execution.result.connect(self.results.append)
        self.window.views.task_mode_combo.setCurrentIndex(self.window.views.task_mode_combo.findData("manual"))
        self.window.views.task_edit.setPlainText(PROMPT)
        self.window.views.codex_desktop_btn.click()
        self.session = self.window._chat_execution.external
        assert self.session is not None
        qtbot.waitUntil(lambda: self.session.bundle is not None and self.session.server._server.started, timeout=30000)
        self.connection = self.session.bundle.connection_path
        self.first_request = self.session.request.request_id

    def approve_if_ready(self):
        if self.window._task_state.phase != "awaiting_confirmation" or self.review is not None:
            return
        assert _canvas_state(self.commands) == self.before_state, "Preview changed the Canvas before host review"
        proposals = [row for row in self.window.store.load_actions()
            if row.get("metadata", {}).get("phase") == "proposed_action"]
        assert len(proposals) == 1 and proposals[0]["action_kind"] == ACTIONS[1]
        self.review = {"record_id": proposals[0]["id"], "request_id": self.first_request,
                       "pre_review_no_mutation": True, "before": deepcopy(self.before_state)}
        # The ordinary host review entry, not runtime.apply_action/direct token
        # redemption. It writes approval+owner result and schedules continuation.
        self.window._approve_action_record(proposals[0])

    def expected(self):
        return dict(before=self.before, after=self.after, first_request=self.first_request,
                    next_request=self.session.request.request_id)

    def audit_host(self):
        assert self.review and self.review["pre_review_no_mutation"]
        expected_state = deepcopy(self.before_state)
        expected_state["elements"][TARGET["id"]] = self.after
        expected_state["history_count"] = 1
        assert _canvas_state(self.commands) == expected_state
        actions = self.window.store.load_actions()
        receipts = [row for row in actions if row["action_kind"] == ACTIONS[1]
                    and row.get("metadata", {}).get("phase") == "approve_apply"]
        assert len(receipts) == 1 and receipts[0]["status"] == "applied"
        output = receipts[0]["metadata"]["output_payload"]
        assert output["operation"] == "move" and output["count"] == 1
        assert output["changes"] == [{**TARGET, "before": self.before, "after": self.after}]
        assert [row.status for row in self.results] == ["awaiting_confirmation", "completed"]
        assert self.results[0].request_id == self.first_request
        assert self.results[1].request_id == self.session.request.request_id != self.first_request
        assert self.window._task_state.phase == "completed"
        return {**audit_mutation_calls(self.calls, **self.expected()), "review": self.review,
                "owner_receipt": receipts[0], "undo_entry_count": 1}

    def close(self):
        self.window.stop_task()
        self.qtbot.waitUntil(lambda: self.session._cleanup_thread is not None
                            and not self.session._cleanup_thread.is_alive(), timeout=20000)
        assert self.session.closed.is_set() and not self.connection.exists()
        self.window.close()


def _launch_arguments(executable, bundle, config):
    assert not config.get("profile") and not os.environ.get("CODEX_PROFILE"), "An active profile needs explicit effective-config qualification"
    personal = config.get("mcp_servers", {})
    assert isinstance(personal, dict) and "screph" not in personal, "Personal screph MCP name conflicts with the scoped bridge"
    assert all(isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name)
               for name in personal), "Unsupported personal MCP name; cannot safely construct process-scoped dotted overrides"
    # Do not inherit explicit instruction-file/developer-text overrides. The
    # supported current configuration has none; fail rather than rewrite it.
    assert not any(config.get(key) for key in ("model_instructions_file", "experimental_instructions_file", "developer_instructions"))
    project = tomllib.loads((bundle.workspace / ".codex" / "config.toml").read_text(encoding="utf-8"))
    server = project["mcp_servers"]["screph"]
    overrides = {key: value for key, value in base_launch_config().items()
                 if key.startswith(("features.", "tools.", "web_search", "project_doc_"))}
    # No provider, model, reasoning, login or credential-store key is copied.
    assert not any(key.startswith(("model", "forced_login", "cli_auth")) for key in overrides)
    for name in personal:
        # The installed CLI splits dotted keys without TOML-unquoting their
        # segments. Quoting here creates a distinct server with literal quotes.
        overrides[f"mcp_servers.{name}.enabled"] = False
    trust_key = json.dumps(os.path.normcase(str(bundle.workspace.resolve())), ensure_ascii=False)
    for key in ("command", "args", "required", "startup_timeout_sec", "tool_timeout_sec"):
        overrides["mcp_servers.screph." + key] = server[key]
    overrides["mcp_servers.screph.enabled_tools"] = list(TOOLS)
    for tool in TOOLS:
        overrides[f"mcp_servers.screph.tools.{tool}.approval_mode"] = "approve"
    arguments = [executable, "--ask-for-approval", "never", "exec", "--ephemeral", "--skip-git-repo-check",
                 "--json", "--sandbox", "read-only", "--color", "never", "-C", str(bundle.workspace)]
    for key, value in overrides.items():
        arguments.extend(("-c", f"{key}={json.dumps(value, ensure_ascii=False)}"))
    # Paths contain dots/backslashes and cannot be dotted CLI key segments.
    # Put the quoted path inside a real TOML inline-table value instead.
    arguments.extend(("-c", f'projects={{{trust_key}={{trust_level="trusted"}}}}'))
    arguments.append(bundle.desktop_prompt + "\n" + PROMPT)
    return arguments, {"disabled_inherited_mcp": sorted(personal), "sandbox": "read-only",
                       "mcp_tools": list(TOOLS), "application_actions": list(ACTIONS),
                       "model_or_reasoning_overrides": False, "instruction_discovery_disabled": True}


def test_offline_mutation_probe_uses_production_review_and_continuation(commands, geometry, tmp_path, qtbot, monkeypatch):
    """No installed CLI/model: exercise the exact live test's host machinery."""
    probe = _Probe(commands, tmp_path, qtbot, monkeypatch)
    try:
        client = ScrephClient(probe.connection)
        context = payload(remote(qtbot, client.context))
        assert context["request_id"] == probe.first_request
        remote(qtbot, client.catalog)
        inspected = payload(remote(qtbot, lambda: client.call(ACTIONS[0], {})))
        prepared = payload(remote(qtbot, lambda: client.call(ACTIONS[1], {
            "targets": [TARGET], **DELTA, "include_contents": False,
            "expected_revision": inspected["output"]["revision"]})))
        assert prepared["status"] == "preview"
        qtbot.waitUntil(lambda: probe.window._task_state.phase == "awaiting_confirmation")
        # Capture a genuine pending state before review, then use the same
        # conditional review path as the live process observer.
        assert payload(remote(qtbot, client.status))["ready"] is False
        probe.approve_if_ready()
        qtbot.waitUntil(lambda: probe.session.waiting and probe.session.request.request_id != probe.first_request, timeout=20000)
        assert payload(remote(qtbot, client.status))["ready"] is True
        remote(qtbot, client.context)
        remote(qtbot, client.catalog)
        inspected = payload(remote(qtbot, lambda: client.call(ACTIONS[0], {})))
        answer = json.dumps(_answer(_bbox(inspected["output"]), probe.session.request.request_id))
        remote(qtbot, lambda: client.tool("screph_finish", {"answer": answer}))
        qtbot.waitUntil(lambda: probe.window._task_state.phase == "completed")
        probe.audit_host()
        # Exercise the independent JSONL auditor against real HTTP results;
        # these are explicitly controlled events, never model evidence.
        events = [{"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "screph",
            "tool": row["name"], "arguments": row["arguments"], "result": row["result"],
            "status": "completed", "error": None}} for row in probe.calls]
        events += [{"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
                   {"type": "turn.completed", "usage": {}}]
        audit_model_events(events, probe.calls, **probe.expected())
        known_warning = {"type": "item.completed", "item": {"type": "error", "message": _skill_discovery_startup_warning()}}
        with_warning = [known_warning, *events]
        audited = audit_model_events(with_warning, probe.calls, **probe.expected())
        assert audited["configuration_warnings"] == [_skill_discovery_startup_warning()]
        for message in ("Tool execution failed: application transport unavailable",
                        _skill_discovery_startup_warning().replace("skip_host_skill_discovery", "multi_agent"),
                        _skill_discovery_startup_warning().replace("skip_host_skill_discovery.", "skip_host_skill_discovery, multi_agent.")):
            invalid = deepcopy(with_warning)
            invalid[0]["item"]["message"] = message
            with pytest.raises(AssertionError):
                audit_model_events(invalid, probe.calls, **probe.expected())
        invalid = deepcopy(events)
        invalid.insert(0, {"type": "item.started", "item": {"type": "command_execution"}})
        with pytest.raises(AssertionError):
            audit_model_events(invalid, probe.calls, **probe.expected())
        invalid = deepcopy(probe.calls)
        invalid.append(deepcopy(next(row for row in invalid if row["name"] == "screph_call"
                                    and row["arguments"]["name"] == ACTIONS[1])))
        with pytest.raises(AssertionError):
            audit_mutation_calls(invalid, **probe.expected())
        with pytest.raises(AssertionError):
            audit_mutation_calls(probe.calls, **{**probe.expected(), "after": probe.before})
    finally:
        probe.close()


def test_mutation_launch_policy_is_process_only_and_preserves_model(tmp_path):
    workspace = tmp_path / "isolated"
    (workspace / ".codex").mkdir(parents=True)
    (workspace / ".codex" / "config.toml").write_text(
        '[mcp_servers.screph]\ncommand="python"\nargs=["client.py"]\nrequired=true\n'
        'startup_timeout_sec=15\ntool_timeout_sec=45\n', encoding="utf-8")
    from types import SimpleNamespace
    config = {"model": "inherited-model", "model_reasoning_effort": "max",
              "mcp_servers": {"node_repl": {}, "openaiDeveloperDocs": {}}}
    original = deepcopy(config)
    bundle = SimpleNamespace(workspace=workspace, desktop_prompt="Use the current Screph connection.")
    arguments, policy = _launch_arguments("codex", bundle, config)
    assert config == original
    assert arguments[-1] == bundle.desktop_prompt + "\n" + PROMPT
    overrides = arguments[arguments.index("-C") + 2:-1]
    assert "mcp_servers.node_repl.enabled=false" in overrides
    assert "mcp_servers.openaiDeveloperDocs.enabled=false" in overrides
    trust = [value for value in overrides if value.startswith("projects=")]
    assert len(trust) == 1
    expected_path = os.path.normcase(str(workspace.resolve()))
    assert tomllib.loads(trust[0]) == {"projects": {expected_path: {"trust_level": "trusted"}}}
    assert not any(value.startswith("projects.") for value in overrides)
    assert "project_doc_max_bytes=0" in overrides
    assert not any(value.startswith(("model=", "model_reasoning_effort=", "model_provider=", "cli_auth_credentials_store=")) for value in overrides)
    assert policy["model_or_reasoning_overrides"] is False
    with pytest.raises(AssertionError, match="conflicts"):
        _launch_arguments("codex", bundle, {"mcp_servers": {"screph": {}}})
    for unsupported in ('"node_repl"', "server.name", "server name"):
        with pytest.raises(AssertionError, match="Unsupported personal MCP name"):
            _launch_arguments("codex", bundle, {"mcp_servers": {unsupported: {}}})
    personal_config = tmp_path / "personal.toml"
    personal_config.write_bytes(b'model="inherited-model"\n')
    digest = hashlib.sha256(personal_config.read_bytes()).hexdigest()
    _require_unchanged_config(personal_config, digest)
    changed = b'model="changed-outside-the-test"\n'
    personal_config.write_bytes(changed)
    with pytest.raises(_ConfigurationChanged):
        _require_unchanged_config(personal_config, digest)
    assert personal_config.read_bytes() == changed


@pytest.mark.skipif(os.environ.get("SCREPH_RUN_CODEX_EXTERNAL_MUTATION_LIVE") != "1",
                    reason="Explicit opt-in required: one installed Codex model process with reviewed synthetic mutation")
def test_installed_codex_mutates_canvas_only_after_review(commands, geometry, tmp_path, qtbot, monkeypatch):
    executable = shutil.which("codex")
    assert executable, "Installed Codex CLI is unavailable"
    config_path = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "config.toml"
    config_bytes = config_path.read_bytes()
    config_hash = hashlib.sha256(config_bytes).hexdigest()
    config = tomllib.loads(config_bytes.decode("utf-8"))
    report_root = Path(os.environ.get("SCREPH_CODEX_MUTATION_REPORT", str(tmp_path / "report"))).resolve()
    report_root.mkdir(parents=True, exist_ok=True)
    assert not any(report_root.iterdir()), "Use an empty evidence directory; previous reports must not be overwritten"
    report = {"qualification": "installed_cli_real_model_production_workspace_synthetic_canvas",
              "status": "running", "cli": executable,
              "configured_model": config.get("model"), "configured_reasoning": config.get("model_reasoning_effort"),
              "config_sha256_before": config_hash,
              "boundaries": ["test-only narrower invocation allowlist", "synthetic Canvas geometry and temporary stores",
                             "one CLI process, two production Screph requests", "not Desktop UI or installed-binary qualification"]}
    process, probe = None, None
    descendants = {}
    try:
        probe = _Probe(commands, tmp_path, qtbot, monkeypatch)
        arguments, report["launch_policy"] = _launch_arguments(executable, probe.session.bundle, config)
        report["cli_version"] = subprocess.run([executable, "--version"], capture_output=True, text=True,
            timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        _require_unchanged_config(config_path, config_hash)
        started = time.monotonic()
        with (report_root / "events.jsonl").open("w", encoding="utf-8") as stdout, (
                report_root / "stderr.txt").open("w", encoding="utf-8") as stderr:
            process = subprocess.Popen(arguments, cwd=probe.session.bundle.workspace, stdout=stdout, stderr=stderr,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

            def finished():
                import psutil
                try:
                    for child in psutil.Process(process.pid).children(recursive=True):
                        descendants[(child.pid, child.create_time())] = child
                except psutil.NoSuchProcess:
                    pass
                _require_unchanged_config(config_path, config_hash)
                probe.approve_if_ready()
                return process.poll() is not None

            qtbot.waitUntil(finished, timeout=300000)
        report["elapsed_seconds"] = round(time.monotonic() - started, 2)
        report["exit_code"] = process.returncode
        assert process.returncode == 0, "Codex exited unsuccessfully; see the private evidence directory"
        qtbot.waitUntil(lambda: probe.window._task_state.phase == "completed", timeout=10000)
        # Strict JSONL: malformed output is a failed qualification, not dropped.
        events = [json.loads(line) for line in (report_root / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        report["host_evidence"] = probe.audit_host()
        report["model_evidence"] = audit_model_events(events, probe.calls, **probe.expected())
        report["usage"] = [event.get("usage") for event in events if event.get("type") == "turn.completed"]
        report["status"] = "passed"
    except BaseException as exc:
        report.update(status="failed", failure_type=type(exc).__name__)
        raise
    finally:
        import psutil
        failed_before_cleanup = report["status"] == "failed"
        if process is not None:
            try:
                for child in psutil.Process(process.pid).children(recursive=True):
                    descendants[(child.pid, child.create_time())] = child
            except psutil.NoSuchProcess:
                pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
        for child in reversed(list(descendants.values())):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(list(descendants.values()), timeout=5)
        for child in alive:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(alive, timeout=5)
        report["owned_descendants"] = [{"pid": pid, "create_time": created} for pid, created in descendants]
        report["owned_children_drained"] = not alive
        try:
            if probe is not None:
                probe.close()
                report["connection_revoked"] = not probe.connection.exists() and probe.session.closed.is_set()
            else:
                report["connection_revoked"] = True
        except BaseException as exc:
            report["cleanup_failure_type"] = type(exc).__name__
            report["connection_revoked"] = False
            if not failed_before_cleanup:
                raise
        finally:
            report["config_sha256_after"] = _configuration_hash(config_path)
            report["config_unchanged"] = report["config_sha256_after"] == config_hash
            if not all(report.get(key) for key in ("owned_children_drained", "connection_revoked", "config_unchanged")):
                report["status"] = "failed"
                report.setdefault("failure_type", "PostconditionFailed")
            if probe is not None:
                (report_root / "host_calls.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in probe.calls), encoding="utf-8")
                (report_root / "host_actions.json").write_text(json.dumps(probe.window.store.load_actions(), ensure_ascii=False, indent=2), encoding="utf-8")
            (report_root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if not failed_before_cleanup:
            assert report["owned_children_drained"] and report["connection_revoked"] and report["config_unchanged"]
