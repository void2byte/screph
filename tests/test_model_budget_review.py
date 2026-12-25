"""Qt-free coverage for rolling Test Lab model-budget reviews."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import pytest

from application_test_lab import model_budget as budget_module
from application_test_lab.model_budget import ModelBudget, ModelLimits
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from llm.core.errors import LLMBudgetExceededError


PROFILE = LLMProfile("test-provider", "Test", "direct", "model")


def request(**kwargs):
    return LLMInvokeRequest(
        profile_id=PROFILE.id,
        feature="test",
        system_prompt="system",
        user_prompt="private prompt",
        **kwargs,
    )


def _wait_for_review(budget):
    deadline = monotonic() + 2
    while monotonic() < deadline:
        review = budget.snapshot()["review_pending"]
        if review:
            return review
        sleep(0.01)
    pytest.fail("The blocked admission did not publish a review")


def test_default_limits_allow_longer_api_and_native_turns():
    limits = ModelLimits()

    assert limits.request_seconds == 300
    assert limits.native_request_seconds == 1_800


def test_rolling_window_counts_each_cumulative_usage_delta_once_and_expires(monkeypatch):
    clock = [1_000.0]
    monkeypatch.setattr(budget_module, "monotonic", lambda: clock[0])
    budget = ModelBudget()
    budget.begin("run", ModelLimits(window_tokens=10_000, window_seconds=10))

    ticket = budget.admit(request(), PROFILE, "model")
    reserved = ticket.row["reserved_tokens"]
    assert budget.snapshot()["rolling"] == {
        "tokens": reserved,
        "observed_tokens": 0,
        "reserved_tokens": reserved,
        "seconds": 10,
        "limit_tokens": 10_000,
        "ceilings_removed": False,
        "enabled": True,
    }

    ticket.usage(LLMUsage(prompt_tokens=40, completion_tokens=10, total_tokens=50))
    ticket.usage(LLMUsage(prompt_tokens=40, completion_tokens=10, total_tokens=50))
    ticket.usage(LLMUsage(prompt_tokens=60, completion_tokens=20, total_tokens=80))
    rolling = budget.snapshot()["rolling"]
    assert rolling["observed_tokens"] == 80
    assert rolling["reserved_tokens"] == reserved - 80
    assert rolling["tokens"] == reserved

    ticket.complete(LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(60, 20, 80)))
    assert budget.snapshot()["rolling"]["tokens"] == 80

    clock[0] += 11
    assert budget.snapshot()["rolling"] == {
        "tokens": 0,
        "observed_tokens": 0,
        "reserved_tokens": 0,
        "seconds": 10,
        "limit_tokens": 10_000,
        "ceilings_removed": False,
        "enabled": True,
    }
    ticket.close()


def test_review_blocks_worker_admission_until_completed_api_response_and_edited_continue():
    budget = ModelBudget()
    budget.begin("run", ModelLimits(requests=10, window_tokens=600, window_seconds=60))
    budget.configure_review(True)
    first = budget.admit(request(), PROFILE, "model")

    with ThreadPoolExecutor(max_workers=2) as pool:
        admission = pool.submit(budget.admit, request(), PROFILE, "model")
        review = _wait_for_review(budget)
        assert review["kind"] == "window_tokens"
        assert not admission.done()

        completion = pool.submit(
            first.complete,
            LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(10, 2, 12)),
        )
        sleep(0.05)
        assert not completion.done(), "An already admitted API response must wait for the review decision"

        amended = ModelLimits(requests=10, window_tokens=2_000, window_seconds=60)
        budget.resolve_review(review["review_id"], proceed=True, limits=amended)
        completion.result(timeout=1)
        second = admission.result(timeout=1)

    assert budget.snapshot()["limits"]["window_tokens"] == 2_000
    assert budget.snapshot()["reviews"][-1]["action"] == "continue"
    first.close()
    second.close()


def test_review_decision_is_single_use_and_remove_ceilings_resets_per_run():
    budget = ModelBudget()
    budget.begin("run-one", ModelLimits(requests=10, window_tokens=600, window_seconds=60))
    budget.configure_review(True)
    first = budget.admit(request(), PROFILE, "model")

    with ThreadPoolExecutor(max_workers=1) as pool:
        admission = pool.submit(budget.admit, request(), PROFILE, "model")
        review = _wait_for_review(budget)
        budget.resolve_review(review["review_id"], proceed=True, remove_ceilings=True)
        second = admission.result(timeout=1)

    with pytest.raises(ValueError, match="no longer active"):
        budget.resolve_review(review["review_id"], proceed=True)
    assert budget.snapshot()["rolling"]["ceilings_removed"] is True

    first.complete(LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(50, 10, 60)))
    second.complete(LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(40, 10, 50)))
    first.close()
    second.close()

    # Observed usage remains in the rolling ledger across plans, but the
    # operator's one-run removal choice never does.
    budget.begin("run-two", ModelLimits(requests=10, window_tokens=1, window_seconds=60))
    budget.configure_review(False)
    assert budget.snapshot()["rolling"]["ceilings_removed"] is False
    assert budget.snapshot()["rolling"]["observed_tokens"] == 110
    with pytest.raises(LLMBudgetExceededError, match="sliding window"):
        budget.admit(request(), PROFILE, "model")

    # The persisted plan-level disablement bypasses count and token/window
    # ceilings, while normal transport deadlines remain outside this assertion.
    budget.begin("run-three", ModelLimits(enabled=False, requests=1, window_tokens=1, window_seconds=60))
    admitted = budget.admit(request(), PROFILE, "model")
    assert admitted.request.max_tokens is None
    admitted.close()
