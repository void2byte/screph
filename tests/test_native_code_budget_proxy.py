"""Detached native Code shares the run owner's counters without sharing text."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import time

import pytest

from application_test_lab.model_budget import ModelBudget, ModelLimits
from application_test_lab.native_code_budget import NativeCodeBudgetServer
from llm.core.errors import LLMBudgetExceededError
from llm.core.native_execution_policy_proxy import NativeCodeBudgetProxy, PROXY_ENV


@contextmanager
def owner(**limits):
    budget = ModelBudget()
    budget.begin("run-owned", ModelLimits(**limits))
    server = NativeCodeBudgetServer(budget, scenario_id="scenario-owned", expected_model="model-owned", lease_seconds=2)
    proxy = NativeCodeBudgetProxy(json.loads(server.environment[PROXY_ENV]))
    try:
        yield budget, server, proxy
    finally:
        server.close()
        budget.end()


def admit(proxy, **overrides):
    values = dict(model="model-owned", prompt="private 文本", startup_bytes=45,
                  has_history=False, source="chatgpt", native_thread_id="")
    values.update(overrides)
    return proxy.admit_codegen(**values)


def finish(ticket, status="completed"):
    ticket.finish(dict(status=status, thread_id="thread-owned", turn_id="turn-owned", tool_count=3, error_code=""))


def test_metadata_reservation_matches_local_owner_and_reported_usage():
    with owner(output_tokens=100) as (budget, server, proxy):
        ticket = admit(proxy)
        row = budget.snapshot()["records"][0]
        assert row["estimated_input_tokens"] == len("private 文本".encode()) + 45 + 8192
        assert row["reserved_tokens"] == row["estimated_input_tokens"] + 100
        assert row["feature"] == "codegen"
        ticket.mark_dispatched()
        ticket.usage(dict(inputTokens=30, outputTokens=10, totalTokens=40))
        finish(ticket)
        report = budget.snapshot()
        assert report["charged_tokens"] == 40 and report["pending"] == 0
        assert report["records"][0]["thread_id"] == "thread-owned"
        assert "private" not in json.dumps(report)


@pytest.mark.parametrize("field", ["token", "run_id", "scenario_id"])
def test_auth_and_scope_reject_copied_or_foreign_identity(field):
    with owner() as (budget, server, proxy):
        document = json.loads(server.environment[PROXY_ENV])
        document[field] = "foreign"
        with pytest.raises(LLMBudgetExceededError):
            admit(NativeCodeBudgetProxy(document))
        assert budget.snapshot()["requests"] == 0


@pytest.mark.parametrize("changes", [dict(model="foreign"), dict(source="opencodex"), dict(startup_bytes=True),
    dict(startup_bytes=-1), dict(has_history=1), dict(has_history=True, native_thread_id="foreign")])
def test_admission_fails_closed_on_model_source_or_metadata(changes):
    with owner() as (budget, server, proxy):
        with pytest.raises(LLMBudgetExceededError):
            admit(proxy, **changes)
        assert budget.snapshot()["requests"] == 0


def test_foreign_ticket_unknown_admission_and_unadvertised_methods_reject():
    with owner() as (budget, server, proxy):
        for op, args in [("cancelled", {"ticket_id": "0" * 32}),
                         ("admission", {"admission_id": "0" * 32}), ("admit_agent", {})]:
            with pytest.raises(LLMBudgetExceededError):
                proxy._call(op, args)
        with pytest.raises(LLMBudgetExceededError):
            proxy.require_metered_execution("openhands")
        assert budget.snapshot()["requests"] == 0


def test_parent_end_and_run_change_revoke_admission_and_active_ticket():
    with owner() as (budget, server, proxy):
        ticket = admit(proxy)
        budget.end()
        assert ticket.cancelled()
        with pytest.raises(LLMBudgetExceededError):
            admit(proxy)
    with owner() as (budget, server, proxy):
        budget.run_id = "new-run"
        with pytest.raises(LLMBudgetExceededError):
            admit(proxy)


def test_output_bytes_and_actual_usage_share_parent_caps():
    with owner(output_tokens=10) as (budget, server, proxy):
        ticket = admit(proxy)
        ticket.mark_dispatched()
        ticket.delta("é" * 20)
        assert ticket.cancelled() and budget.stopped
        finish(ticket, "cancelled")
    with owner(output_tokens=10) as (budget, server, proxy):
        ticket = admit(proxy)
        ticket.usage(dict(inputTokens=10, outputTokens=11, totalTokens=21))
        assert ticket.cancelled()
        finish(ticket, "cancelled")


def test_abandon_or_lost_parent_releases_pending_but_keeps_unknown_reservation():
    with owner() as (budget, server, proxy):
        ticket = admit(proxy)
        reserved = budget.snapshot()["charged_tokens"]
        server.close()
        assert ticket.cancelled()
        with pytest.raises(LLMBudgetExceededError):
            ticket.mark_dispatched()
        report = budget.snapshot()
        assert report["pending"] == 0 and report["charged_tokens"] == reserved > 0
        assert report["records"][0]["status"] == "interrupted"
        assert report["records"][0]["usage_status"] == "estimated"


def test_expiry_keeps_spend_and_heartbeat_allows_longer_native_lease():
    with owner() as (budget, server, proxy):
        ticket = admit(proxy)
        until = time.monotonic() + 2.5
        while time.monotonic() < until:
            assert not ticket.cancelled()
            time.sleep(.2)
        assert budget.snapshot()["pending"] == 1
        time.sleep(2.5)
        assert ticket.cancelled()
        report = budget.snapshot()
        assert report["pending"] == 0 and report["charged_tokens"] > 0


def test_async_interactive_review_preserves_quiescence_and_owner_timing():
    with owner(output_tokens=10) as (budget, server, proxy):
        budget.configure_review(True)
        ticket = admit(proxy)
        ticket.mark_dispatched()
        ticket.delta("x" * 40)
        assert ticket.review_requested()
        assert budget.snapshot()["review_pending"]["ready"] is False
        ticket.suspend_for_review()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(ticket.wait_for_review)
            until = time.monotonic() + 2
            while budget.snapshot()["review_pending"]["ready"] is False and time.monotonic() < until:
                time.sleep(.01)
            assert budget.snapshot()["review_pending"]["ready"] is True
            time.sleep(.1)
            review = budget.snapshot()["review_pending"]
            budget.resolve_review(review["review_id"], proceed=True, limits=ModelLimits(output_tokens=100))
            assert pending.result(timeout=3) is True
        ticket.resume_after_review()
        ticket.delta("x" * 360)
        assert ticket.review_requested()  # A second review also remains supported.
        ticket.suspend_for_review()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(ticket.wait_for_review)
            time.sleep(.15)
            budget.resolve_review(budget.snapshot()["review_pending"]["review_id"], proceed=False)
            assert pending.result(timeout=3) is False
        finish(ticket, "cancelled")


def test_close_cancels_pending_admission_without_retry_or_callback_leak():
    with owner(requests=1) as (budget, server, proxy):
        budget.configure_review(True)
        first = admit(proxy)
        finish(first)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(admit, proxy)
            until = time.monotonic() + 2
            while budget.snapshot()["review_pending"] is None and time.monotonic() < until:
                time.sleep(.01)
            assert budget.snapshot()["review_pending"] is not None
            server.close()
            with pytest.raises(LLMBudgetExceededError):
                pending.result(timeout=3)
        assert budget.snapshot()["requests"] == 1 and budget.snapshot()["pending"] == 0


def test_close_cancels_parent_review_and_preserves_reservation():
    with owner(output_tokens=10) as (budget, server, proxy):
        budget.configure_review(True)
        ticket = admit(proxy)
        ticket.mark_dispatched()
        ticket.delta("x" * 40)
        ticket.suspend_for_review()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(ticket.wait_for_review)
            time.sleep(.15)
            reserved = budget.snapshot()["charged_tokens"]
            server.close()
            with pytest.raises(LLMBudgetExceededError):
                pending.result(timeout=3)
        report = budget.snapshot()
        assert report["pending"] == 0 and report["charged_tokens"] == reserved
        assert report["records"][0]["status"] == "interrupted"


def test_bad_usage_payload_and_prompt_text_never_reach_owner():
    with owner() as (budget, server, proxy):
        ticket = admit(proxy)
        with pytest.raises(LLMBudgetExceededError):
            ticket.usage(dict(inputTokens=True, outputTokens=1, totalTokens=1))
        with pytest.raises(LLMBudgetExceededError):
            proxy._call("admit", dict(model="model-owned", prompt_bytes=1, startup_bytes=1,
                has_history=False, source="chatgpt", native_thread_id="", prompt="private prompt"))
        assert budget.snapshot()["records"][0]["total_tokens"] == 0


def test_unknown_admission_after_lost_response_is_never_retried(monkeypatch):
    import http.client
    with owner() as (budget, server, proxy):
        original = http.client.HTTPConnection.getresponse
        def lost_response(connection):
            response = original(connection)
            response.read()
            raise OSError("Admission response lost")
        monkeypatch.setattr(http.client.HTTPConnection, "getresponse", lost_response)
        with pytest.raises(LLMBudgetExceededError):
            admit(proxy)
        until = time.monotonic() + 1
        while not budget.snapshot()["requests"] and time.monotonic() < until:
            time.sleep(.01)
        assert budget.snapshot()["requests"] == 1
        server.close()
        report = budget.snapshot()
        assert report["pending"] == 0 and report["charged_tokens"] > 0
        assert report["records"][0]["status"] == "interrupted"


def test_detached_python_child_bootstraps_same_parent_budget_without_engine(tmp_path):
    import os
    import subprocess
    import sys
    with owner() as (budget, server, proxy):
        environment = dict(os.environ, **server.environment, SCREPH_MODEL_EXECUTION_POLICY_REQUIRED="1")
        script = (
            "from llm.core.execution_policy import execution_policy_for_dispatch\n"
            "p=execution_policy_for_dispatch()\n"
            "t=p.admit_codegen(model='model-owned',prompt='child text',startup_bytes=9,has_history=False,source='chatgpt')\n"
            "t.mark_dispatched()\n"
            "t.usage({'inputTokens':12,'outputTokens':3,'totalTokens':15})\n"
            "t.finish({'status':'completed','thread_id':'child-thread','turn_id':'child-turn','tool_count':0,'error_code':''})\n"
        )
        result = subprocess.run([sys.executable, "-c", script], env=environment, capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr.decode()
        report = budget.snapshot()
        assert report["requests"] == 1 and report["pending"] == 0 and report["actual_tokens"] == 15
        assert report["records"][0]["thread_id"] == "child-thread"


def test_required_bootstrap_uses_proxy_only_without_local_owner(monkeypatch):
    from llm.core import execution_policy
    with owner() as (budget, server, proxy):
        monkeypatch.setenv("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "1")
        monkeypatch.setenv(PROXY_ENV, server.environment[PROXY_ENV])
        monkeypatch.setattr(execution_policy, "current_execution_policy", lambda: None)
        bootstrapped = execution_policy.execution_policy_for_dispatch()
        finish(admit(bootstrapped))
        monkeypatch.setattr(execution_policy, "current_execution_policy", lambda: budget)
        assert execution_policy.execution_policy_for_dispatch() is budget
        monkeypatch.setattr(execution_policy, "current_execution_policy", lambda: None)
        monkeypatch.setenv("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "0")
        assert execution_policy.execution_policy_for_dispatch() is None


@pytest.mark.parametrize("url", ["https://127.0.0.1:123/native-code-budget", "http://localhost:123/native-code-budget",
    "http://example.com/native-code-budget", "http://127.0.0.1:123/native-code-budget?x=1",
    "http://token@127.0.0.1:123/native-code-budget"])
def test_proxy_endpoint_cannot_redirect_credentials_or_use_remote_host(url):
    with pytest.raises(LLMBudgetExceededError):
        NativeCodeBudgetProxy(dict(url=url, token="secret", run_id="run", scenario_id="scenario"))


def test_partial_http_headers_cannot_hold_a_handler_slot_forever():
    import socket
    with owner() as (budget, server, proxy):
        with socket.create_connection(("127.0.0.1", proxy._port), timeout=4) as connection:
            connection.sendall(b"POST /native-code-budget HTTP/1.1\r\nHost:")
            assert connection.recv(1) == b""
        finish(admit(proxy))
        assert budget.snapshot()["requests"] == 1
