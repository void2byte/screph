"""Managed journey lifetime for the detached native Code budget owner."""

from contextlib import ExitStack
import json
import os
from types import SimpleNamespace

import pytest

from application_test_lab.model_budget import ModelBudget, ModelLimits
from application_test_lab.journeys import native_code_budget as scope
from llm.core.native_execution_policy_proxy import PROXY_ENV, proxy_from_environment


@pytest.fixture
def journey(tmp_path, monkeypatch):
    budget = ModelBudget()
    budget.begin("scope-run", ModelLimits())
    cleanup = ExitStack()
    ex = SimpleNamespace(context=SimpleNamespace(model_budget=budget), scenario_id="scope-scenario",
        selector=SimpleNamespace(settings_manager=object()), output=tmp_path, final_evidence={}, defer=cleanup.callback)
    monkeypatch.setenv("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "1")
    monkeypatch.delenv(PROXY_ENV, raising=False)
    monkeypatch.setattr(scope, "require_disposable_settings", lambda ex: None)
    monkeypatch.setattr(scope, "current_execution_policy", lambda: budget)
    monkeypatch.setattr(scope, "get_codegen_status", lambda **kw: dict(
        available=True, backend="codex", kind="chatgpt", model="scope-model"))
    yield ex, cleanup, budget
    cleanup.close()
    budget.end()


def test_scenario_relay_is_metered_and_revoked_after_later_owned_child_cleanup(journey):
    ex, cleanup, budget = journey
    release_environment = scope.register_native_code_budget(ex)
    private_identity = os.environ[PROXY_ENV]
    proxy = proxy_from_environment()
    ticket = proxy.admit_codegen(model="scope-model", prompt="private prompt", startup_bytes=0,
                                has_history=False, source="chatgpt")
    ticket.mark_dispatched()
    release_environment()
    release_environment()
    assert PROXY_ENV not in os.environ and not ticket.cancelled()
    observed = []
    ex.defer(lambda: observed.append(not ticket.cancelled()))
    cleanup.close()
    assert observed == [True]
    assert ticket.cancelled() and PROXY_ENV not in os.environ
    assert budget.snapshot()["pending"] == 0
    assert budget.snapshot()["charged_tokens"] > 0
    assert ex.final_evidence["native_code_budget"]["status"] == "closed"
    receipt = (ex.output / "native-code-budget.json").read_text(encoding="utf-8")
    assert json.loads(receipt)["model"] == "scope-model"
    for secret in (json.loads(private_identity)["token"], "private prompt", "127.0.0.1"):
        assert secret not in receipt


def test_existing_proxy_or_foreign_parent_owner_cannot_be_replaced(journey, monkeypatch):
    ex, cleanup, budget = journey
    monkeypatch.setenv(PROXY_ENV, "foreign-owner")
    with pytest.raises(RuntimeError, match="current managed"):
        scope.register_native_code_budget(ex)
    assert os.environ[PROXY_ENV] == "foreign-owner"
    monkeypatch.delenv(PROXY_ENV)
    monkeypatch.setattr(scope, "current_execution_policy", lambda: object())
    with pytest.raises(RuntimeError, match="current managed"):
        scope.register_native_code_budget(ex)
    assert PROXY_ENV not in os.environ
    assert budget.snapshot()["requests"] == 0


def test_unmetered_code_route_rejected_before_proxy_or_dispatch(journey, monkeypatch):
    ex, cleanup, budget = journey
    monkeypatch.setattr(scope, "get_codegen_status", lambda **kw: dict(
        available=True, backend="openhands", kind="direct", model="scope-model"))
    with pytest.raises(scope.PrerequisiteUnavailable, match="native ChatGPT"):
        scope.register_native_code_budget(ex)
    assert PROXY_ENV not in os.environ and budget.snapshot()["requests"] == 0


def test_changed_environment_taints_cleanup_without_clobbering_foreign_owner(journey, monkeypatch):
    ex, cleanup, budget = journey
    scope.register_native_code_budget(ex)
    proxy = proxy_from_environment()
    ticket = proxy.admit_codegen(model="scope-model", prompt="x", startup_bytes=0,
                                has_history=False, source="chatgpt")
    monkeypatch.setenv(PROXY_ENV, "changed-owner")
    with pytest.raises(RuntimeError, match="environment changed"):
        cleanup.close()
    assert os.environ[PROXY_ENV] == "changed-owner"
    assert ticket.cancelled() and budget.snapshot()["pending"] == 0
    assert ex.final_evidence["native_code_budget"]["status"] == "failed"
