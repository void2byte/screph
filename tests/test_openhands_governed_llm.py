from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from application_test_lab.model_budget import ModelBudget, ModelLimits
from llm.core.adapters.openhands import build_openhands_llm
from llm.core.errors import LLMBudgetExceededError
from llm.core.execution_policy import install_execution_policy, remove_execution_policy
from runtime.agent_hosts.openhands.governed_llm import (
    OpenHandsGovernanceError,
    require_governed_openhands_agent,
    require_governed_openhands_llm,
)
from runtime.agent_hosts.openhands.sdk import load_core_primitives


SCRIPT_CALLS: list[dict] = []
SCRIPT_AUTH_VALUES: list[str | None] = []


class _ScriptedLLM(load_core_primitives()["LLM"]):

    def _reply(self, messages, tools, on_token, kwargs):
        SCRIPT_AUTH_VALUES.append(
            self.api_key.get_secret_value() if self.api_key is not None else None
        )
        SCRIPT_CALLS.append({"messages": messages, "tools": tools, "timeout": self.timeout,
                             "retries": self.num_retries, "output": self.max_output_tokens,
                             "kwargs": dict(kwargs)})
        self.metrics.add_token_usage(
            prompt_tokens=10, completion_tokens=2, cache_read_tokens=1,
            cache_write_tokens=0, context_window=128000, response_id="scripted",
        )
        if on_token is not None:
            on_token({"text": "bounded"})
        return SimpleNamespace(metrics=self.metrics.get_snapshot())

    def completion(self, messages, tools=None, add_security_risk_prediction=False, on_token=None, call_context=None, **kwargs):
        return self._reply(messages, tools, on_token, kwargs)

    def responses(self, messages, tools=None, include=None, store=None, add_security_risk_prediction=False, on_token=None, call_context=None, **kwargs):
        return self._reply(messages, tools, on_token, kwargs)


@pytest.fixture
def active_budget():
    budget = ModelBudget()
    budget.begin("openhands-governed", ModelLimits(total_tokens=10_000, output_tokens=40, requests=4, request_seconds=20))
    install_execution_policy(budget)
    try:
        yield budget
    finally:
        remove_execution_policy(budget)
        budget.end()


def _governed(api_key=""):
    SCRIPT_CALLS.clear()
    SCRIPT_AUTH_VALUES.clear()
    return build_openhands_llm(
        _ScriptedLLM,
        {"kind": "direct", "profile_id": "api", "profile_label": "Test API", "model": "openai/test",
         "timeout_seconds": 300, "retry_count": 3},
        api_key=api_key, usage_id="test",
    )


def test_governed_llm_admits_completion_and_responses_and_reports_metrics(active_budget):
    llm = _governed()
    deltas = []

    llm.completion([{"role": "user", "content": "private input"}], tools=[{"name": "read"}], on_token=deltas.append)
    llm.responses([{"role": "user", "content": "private responses input"}], tools=[{"name": "search"}])

    assert llm.timeout == 20
    assert llm.num_retries == 0
    assert llm.max_output_tokens == 40
    assert SCRIPT_CALLS == [{
        "messages": [{"role": "user", "content": "private input"}], "tools": [{"name": "read"}],
        "timeout": 20, "retries": 0, "output": 40, "kwargs": {},
    }, {
        "messages": [{"role": "user", "content": "private responses input"}], "tools": [{"name": "search"}],
        "timeout": 20, "retries": 0, "output": 40, "kwargs": {},
    }]
    assert deltas == [{"text": "bounded"}]
    record = active_budget.snapshot()["records"]
    assert len(record) == 2
    assert all(item["status"] == "completed" and item["usage_status"] == "reported" for item in record)
    assert all(item["prompt_tokens"] == 10 and item["completion_tokens"] == 2 for item in record)
    # The reserved request contains synthetic byte accounting, never the prompt.
    assert "private input" not in str(record)


def test_governed_llm_keeps_live_secret_without_serializing_it(active_budget):
    secret = "test-api-key-secret"
    llm = _governed(api_key=secret)

    assert llm.api_key is not None
    assert llm.api_key.get_secret_value() == secret
    assert secret not in json.dumps(llm.model_dump(mode="json"), default=str)
    llm.completion([{"role": "user", "content": "use configured credential"}])

    assert SCRIPT_AUTH_VALUES == [secret]
    assert secret not in str(SCRIPT_CALLS)


def test_governed_copy_keeps_ticket_owner_and_serialized_restore_fails_closed(active_budget):
    llm = _governed()
    copied = llm.model_copy()
    require_governed_openhands_llm(copied)
    copied.completion([{"role": "user", "content": "copy call"}])

    restored = type(llm).model_validate(llm.model_dump())
    with pytest.raises(OpenHandsGovernanceError, match="no active budget governor"):
        require_governed_openhands_llm(restored)
    with pytest.raises(OpenHandsGovernanceError, match="no active budget governor"):
        restored.completion([{"role": "user", "content": "must not dispatch"}])
    assert len(SCRIPT_CALLS) == 1
    assert active_budget.snapshot()["requests"] == 1


def test_pinned_sdk_agent_restore_cannot_dispatch_plain_llm(active_budget):
    """Agent's annotated ``LLM`` field strips the runtime subclass on restore."""
    llm = _governed()
    agent_type = load_core_primitives()["Agent"]
    restored_agent = agent_type.model_validate(agent_type(llm=llm, tools=[]).model_dump())

    assert type(restored_agent.llm) is not type(llm)
    with pytest.raises(OpenHandsGovernanceError, match="not instrumented"):
        require_governed_openhands_agent(restored_agent)
    assert SCRIPT_CALLS == []
    assert active_budget.snapshot()["requests"] == 0


def test_governed_llm_refuses_model_copy_route_changes_before_admission(active_budget):
    llm = _governed()

    with pytest.raises(OpenHandsGovernanceError, match="admitted route"):
        llm.model_copy(update={"model": "other/provider"})
    with pytest.raises(OpenHandsGovernanceError, match="Deep OpenHands"):
        llm.model_copy(deep=True)
    with pytest.raises(OpenHandsGovernanceError, match="Async OpenHands"):
        import asyncio
        asyncio.run(llm.acompletion([]))
    assert SCRIPT_CALLS == []
    assert active_budget.snapshot()["requests"] == 0


def test_governed_llm_cancelled_before_dispatch_does_not_call_provider(active_budget):
    llm = _governed()
    active_budget.cancel()

    with pytest.raises(LLMBudgetExceededError):
        llm.completion([{"role": "user", "content": "cancelled"}])
    assert SCRIPT_CALLS == []


@pytest.mark.parametrize(
    ("operation", "kwargs"),
    [
        ("completion", {"model": "other/provider"}),
        ("completion", {"api_base": "https://other.invalid"}),
        ("completion", {"num_retries": 99}),
        ("completion", {"request_timeout": 99}),
        ("completion", {"extra_headers": {"authorization": "other"}}),
        ("completion", {"extra_body": {"model": "other/provider"}}),
        ("completion", {"n": 2}),
        ("completion", {"timeout": None}),
        ("completion", {"timeout": float("nan")}),
        ("completion", {"timeout": 21}),
        ("completion", {"max_tokens": 41}),
        ("completion", {"max_completion_tokens": 41}),
        ("completion", {"max_output_tokens": 41}),
        ("responses", {"model": "other/provider"}),
        ("responses", {"request_timeout": 99}),
        ("responses", {"extra_headers": {"authorization": "other"}}),
        ("responses", {"extra_body": {"model": "other/provider"}}),
        ("responses", {"timeout": None}),
        ("responses", {"timeout": float("nan")}),
        ("responses", {"timeout": 21}),
        ("responses", {"max_output_tokens": 41}),
        ("responses", {"max_tokens": 41}),
        ("responses", {"max_completion_tokens": 41}),
        ("responses", {"unexpected_transport_option": "escape"}),
    ],
)
def test_governed_llm_rejects_kwargs_that_weaken_or_replace_ticket(active_budget, operation, kwargs):
    llm = _governed()

    with pytest.raises(OpenHandsGovernanceError):
        getattr(llm, operation)([{"role": "user", "content": "no escape"}], **kwargs)
    assert SCRIPT_CALLS == []
    # Admission is reserved and then closed as interrupted, so rejected calls
    # cannot hide a potentially started provider operation.
    assert active_budget.snapshot()["requests"] == 1


def test_governed_llm_allows_stricter_ticket_kwargs(active_budget):
    llm = _governed()

    llm.completion(
        [{"role": "user", "content": "strict"}],
        timeout=10, max_tokens=10, temperature=0.2,
    )
    llm.responses(
        [{"role": "user", "content": "strict responses"}],
        timeout=10, max_output_tokens=10, temperature=0.2,
    )

    assert [item["kwargs"] for item in SCRIPT_CALLS] == [
        {"timeout": 10, "max_tokens": 10, "temperature": 0.2},
        {"timeout": 10, "max_output_tokens": 10, "temperature": 0.2},
    ]
