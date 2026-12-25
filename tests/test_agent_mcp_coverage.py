"""Observer privacy, transparent calls and accurate evidence semantics."""
from inspect import signature
import json
from types import SimpleNamespace
from types import ModuleType
import sys

import pytest

from scripts.dev.agent_mcp_coverage import CoverageObserver, CoveragePlugin, _loaded_adapter_targets, _prerequisites, _result_metadata, build_report, merge_reports


def test_observer_preserves_identity_signature_exception_and_restores_method():
    secret = "private-token-and-pixels"
    result = {"status": "preview", "output": {"secret": secret}}
    failure = ValueError(secret)

    class Owner:
        def call(self, name, arguments):
            if arguments.get("fail"):
                raise failure
            return result

    original = Owner.call
    events = []
    observer = CoverageObserver("test_node", {"canvas.move_objects"}, events)
    with observer.installed(((Owner, "call", "external_session.call"),)):
        assert signature(Owner.call) == signature(original)
        assert Owner().call("canvas.move_objects", {"secret": secret}) is result
        assert Owner().call(secret, {}) is result
        with pytest.raises(ValueError) as caught:
            Owner().call("canvas.move_objects", {"fail": True})
        assert caught.value is failure
    assert Owner.call is original
    assert secret not in json.dumps(events)
    assert [event["status"] for event in events] == ["preview", "exception"]


def test_http_provenance_is_scoped_and_does_not_leak_after_failure():
    events = []
    observer = CoverageObserver("node", {"screph_call", "canvas.query_elements"}, events)

    def service(owner, name, arguments):
        return {"status": "applied"}

    inner = observer.wrap(service, boundary="tool_service.call_content")

    def dispatch(owner, name, arguments):
        inner(owner, "canvas.query_elements", {})
        if arguments.get("fail"):
            raise RuntimeError("private")
        return {"status": "applied"}

    outer = observer.wrap(dispatch, boundary="http.dispatch", transport=True)
    with pytest.raises(RuntimeError):
        outer(None, "screph_call", {"fail": True})
    inner(None, "canvas.query_elements", {})
    assert [row["layer"] for row in events] == ["HTTP-external", "HTTP-external", "direct-owner"]


def test_report_never_credits_listing_or_preview_as_owner_apply():
    inventory = [{"name": name, "category": "ActionSpec"} for name in ("cv.run_current", "cv.run_status", "cv.cancel_auto_tune")]
    events = [{"name": "cv.run_current", "status": "preview", "boundary": "tool_session.invoke", "layer": "direct-owner", "nodeid": "node"},
              {"name": "cv.run_status", "status": "blocked", "boundary": "tool_session.invoke", "layer": "direct-owner", "nodeid": "node"}]
    references = {"cv.cancel_auto_tune": [{"file": "tests/test_example.py", "line": 2}]}
    report = build_report(inventory, events, {"node": {"call": "passed"}}, references, exitstatus=0)
    assert [row["fresh_state"] for row in report["inventory"]] == ["executed", "blocked", "not_exercised"]
    assert not any(row["owner_apply_observed"] for row in report["inventory"])


def test_result_projection_discards_payload_images_and_raw_error_text():
    result = SimpleNamespace(content=[{"type": "image", "data": "secret"}, {"type": "text", "text": json.dumps(
        {"status": "blocked", "error_code": "agent.tool_not_allowed", "output": {"secret": "private"}})}])
    assert _result_metadata(result) == {"status": "blocked", "error_code": "agent.tool_not_allowed"}
    assert _result_metadata({"status": "private", "error_code": "raw exception path C:/secret"}) == {"status": "returned", "error_code": ""}


def test_unreadable_observation_cannot_change_successful_result():
    result = SimpleNamespace(content=None)
    events = []
    wrapped = CoverageObserver("node", {"screph_context"}, events).wrap(
        lambda self, name, arguments: result, boundary="external_session.call")
    assert wrapped(None, "screph_context", {}) is result
    assert events[0]["status"] == "returned"


def test_static_prerequisites_do_not_become_missing_condition_claims():
    spec = SimpleNamespace(competence="automation", adapter_key="runtime_workbench",
                           policy_gate="automation_execution", permission_required=True,
                           input_schema={"required": ["owner_id"]}, kind="runtime.workbench.execute_action")
    prerequisites = _prerequisites(spec)
    assert prerequisites["explicit_runtime_session_attachment"]
    assert prerequisites["enabled_policy_gate"] == "automation_execution"
    assert prerequisites["required_input_keys"] == ["owner_id"]
    report = build_report([{"name": spec.kind, "category": "ActionSpec", "required_prerequisites": prerequisites}],
                          [], {}, {}, exitstatus=0)
    assert report["inventory"][0]["fresh_state"] == "not_exercised"


def test_merge_preserves_calls_and_failed_rerun_without_discovery_credit():
    inventory = [{"name": name, "category": "ActionSpec"} for name in ("cv.run_current", "cv.run_status")]
    event = {"name": "cv.run_current", "status": "preview", "boundary": "tool_session.invoke", "layer": "direct-owner", "nodeid": "node"}
    first = build_report(inventory, [event], {"node": {"setup": "passed", "call": "passed", "teardown": "passed"}}, {}, exitstatus=0)
    second = build_report(inventory, [event], {"node": {"call": "failed"}}, {}, exitstatus=1)
    merged = merge_reports([("first", first), ("second", second)])
    assert merged["tests"]["node"]["call"] == "failed"
    assert merged["pytest_exitstatus"] == 1
    assert merged["events"][0]["run_id"] == "first"
    assert [row["fresh_state"] for row in merged["inventory"]] == ["executed", "not_exercised"]
    assert not any(row["owner_mutation_apply_observed"] for row in merged["inventory"])
    assert merged["inventory"][0]["positive_outcome_in_passing_test"]
    assert merged["inventory"][0]["passing_test_nodeids"] == ["node"]
    assert merged["inventory"][0]["failed_or_incomplete_test_nodeids"] == ["node"]
    with pytest.raises(ValueError, match="unique"):
        merge_reports([("same", first), ("same", second)])


def test_atomic_checkpoint_preserves_active_and_failed_node_before_sessionfinish(tmp_path):
    plugin = CoveragePlugin.__new__(CoveragePlugin)
    plugin.path = tmp_path / "coverage.json"
    plugin.inventory = [{"name": "cv.run_current", "category": "ActionSpec"}]
    plugin.events, plugin.tests, plugin.references = [], {}, {}
    plugin.active_nodeid, plugin.reference_report, plugin.stage = None, None, "configured"
    plugin.include_adapters = False
    plugin.pytest_runtest_logstart("test_example.py::test_worker", None)
    pending = json.loads(plugin.path.read_text(encoding="utf-8"))
    assert pending["active_nodeid"] == "test_example.py::test_worker"
    assert pending["pytest_exitstatus"] is None and not pending["run_complete"]
    plugin.pytest_runtest_logreport(SimpleNamespace(nodeid="test_example.py::test_worker", when="call", outcome="failed", failed=True))
    failed = json.loads(plugin.path.read_text(encoding="utf-8"))
    assert failed["tests"]["test_example.py::test_worker"]["call"] == "failed"
    assert not list(tmp_path.glob("*.tmp"))
    assert not merge_reports([("partial", failed)])["run_complete"]


def test_optional_adapter_targets_are_loaded_owned_unique_and_separate_from_http(monkeypatch):
    module_name = "ai_agent.adapters._coverage_test"
    module = ModuleType(module_name)
    result = {"status": "preview", "output": {"secret": "never serialized"}}

    def preview(self, request, spec):
        return result

    adapter = type("PrivacyAdapter", (), {"__module__": module_name, "preview": preview})
    inherited = type("InheritedAdapter", (adapter,), {"__module__": module_name})
    module.PrivacyAdapter, module.Alias, module.Inherited = adapter, adapter, inherited
    monkeypatch.setitem(sys.modules, module_name, module)
    targets = [target for target in _loaded_adapter_targets() if target[0].__module__ == module_name]
    assert len(targets) == 1 and targets[0][0] is adapter
    events = []
    observer = CoverageObserver("node", {"cv.run_current", "screph_call"}, events)
    with observer.installed(targets):
        def http(self, name, arguments):
            return adapter().preview(SimpleNamespace(kind="cv.run_current"), None)
        wrapped = observer.wrap(http, boundary="http.dispatch", transport=True)
        assert wrapped(None, "screph_call", {}) is result
    assert [event["layer"] for event in events] == ["adapter-direct", "HTTP-external"]
    assert "never serialized" not in json.dumps(events)
