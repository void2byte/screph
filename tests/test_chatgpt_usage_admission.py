"""Provider permission owns admission; percentages do not prove recovery."""
from types import SimpleNamespace

import pytest

from llm.core.chatgpt import ChatGPTState, ChatGPTLimit, ChatGPTModel, _parse_ordinary_usage
from llm.core.errors import LLMError
from llm.core.chatgpt_usage import ChatGPTCreditUsage, parse_credit_usage
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys import llm_services


@pytest.mark.parametrize("payload,percent,allowed", [
    ({"ordinaryUsageAllowed": True}, 100, True),
    ({"ordinaryUsageAllowed": False}, 10, False),
    ({"ordinaryUsageAllowed": None}, 0, False),
    ({}, 0, False),
])
def test_native_admission_uses_fresh_backend_permission(monkeypatch, payload, percent, allowed):
    state = ChatGPTState(status="ready", ordinary_usage_allowed=_parse_ordinary_usage(payload),
        limits=(ChatGPTLimit("codex", percent, 10080, 0),),
        models=(ChatGPTModel("gpt-6.1-sol", "Sol", ("text", "image")),))
    observed = []
    account = SimpleNamespace(refresh=lambda **kwargs: state)
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: account)
    def worker(ex, callback, **kwargs):
        if False:
            yield
        return callback()
    monkeypatch.setattr(llm_services, "worker", worker)
    ex = SimpleNamespace(cancel_requested=False, final_evidence={}, context=SimpleNamespace(
        model_budget=SimpleNamespace(observe_account=observed.append)))
    iterator = llm_services.account_ready(ex, SimpleNamespace(settings_manager=object()),
        SimpleNamespace(kind="chatgpt"), "gpt-6.1-sol")
    if allowed:
        with pytest.raises(StopIteration):
            next(iterator)
    else:
        with pytest.raises(PrerequisiteUnavailable, match="denied or unavailable"):
            next(iterator)
    assert observed == [state]


@pytest.mark.parametrize("value", [0, 1, "true", [], {}])
def test_usage_permission_rejects_non_boolean_payload(value):
    with pytest.raises(LLMError, match="ordinary usage"):
        _parse_ordinary_usage({"ordinaryUsageAllowed": value})


def test_usage_permission_requires_authenticated_snapshot():
    assert not ChatGPTState(ordinary_usage_allowed=True).ordinary_usage_available


def _credit_packet(**overrides):
    bucket = {"limitId": "codex", "credits": {"hasCredits": True, "unlimited": False, "balance": "60698.8051250000"},
              "spendControlReached": False, "rateLimitReachedType": "rate_limit_reached"}
    bucket.update(overrides)
    return {"ordinaryUsageAllowed": False, "rateLimitsByLimitId": {"codex": bucket}}


@pytest.mark.parametrize("overrides,allowed", [
    ({}, True),
    ({"spendControlReached": True}, False),
    ({"spendControlReached": None}, False),
    ({"rateLimitReachedType": "workspace_owner_credits_depleted"}, False),
    ({"rateLimitReachedType": "workspace_member_usage_limit_reached"}, False),
    ({"rateLimitReachedType": "new_unknown_denial"}, False),
    ({"credits": {"hasCredits": False, "unlimited": False, "balance": "0"}}, False),
    ({"credits": None}, False),
])
def test_credit_admission_keeps_spending_and_workspace_denials(overrides, allowed):
    credit = parse_credit_usage(_credit_packet(**overrides))
    state = ChatGPTState(status="ready", ordinary_usage_allowed=False, credit_usage=credit)
    assert not state.ordinary_usage_available
    assert state.usage_available is allowed
    assert state.usage_source == ("credits" if allowed else "unavailable")
    assert not ChatGPTState(credit_usage=credit).usage_available


def test_credit_admission_does_not_borrow_another_metered_bucket():
    packet = _credit_packet()
    packet["rateLimitsByLimitId"] = {"another-product": packet["rateLimitsByLimitId"]["codex"]}
    assert not parse_credit_usage(packet).available


@pytest.mark.parametrize("credits", [
    {"hasCredits": "true", "unlimited": False},
    {"hasCredits": True, "unlimited": False, "balance": "NaN"},
    {"hasCredits": True, "unlimited": False, "balance": "-1"},
    {"hasCredits": True, "unlimited": False, "balance": 60000},
])
def test_invalid_credit_metadata_is_not_permission(credits):
    with pytest.raises(LLMError):
        parse_credit_usage(_credit_packet(credits=credits))


def test_sparse_notification_does_not_erase_included_permission_or_recover_spending_denial(tmp_path):
    from llm.core.chatgpt import ChatGPTAccountService
    service = ChatGPTAccountService(home=tmp_path)
    blocked = parse_credit_usage(_credit_packet(spendControlReached=True))
    service._state = ChatGPTState(status="ready", ordinary_usage_allowed=True, credit_usage=blocked)
    service._notification("account/rateLimits/updated", {"rateLimits": {"limitId": "codex", "credits": None,
        "spendControlReached": None, "rateLimitReachedType": None}})
    assert service.snapshot.ordinary_usage_allowed is True
    assert service.snapshot.credit_usage == blocked
    assert service.snapshot.refresh_needed
    service._notification("account/updated", {})
    assert service.snapshot.credit_usage == ChatGPTCreditUsage()
    assert not service.snapshot.usage_available


def test_lab_accepts_fresh_paid_credit_admission_without_altering_budget(monkeypatch):
    state = ChatGPTState(status="ready", ordinary_usage_allowed=False,
        credit_usage=parse_credit_usage(_credit_packet()),
        models=(ChatGPTModel("gpt-6.1-sol", "Sol", ("text", "image")),))
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: SimpleNamespace(refresh=lambda **kw: state))
    def worker(ex, callback, **kw):
        if False:
            yield
        return callback()
    monkeypatch.setattr(llm_services, "worker", worker)
    observed = []
    ex = SimpleNamespace(cancel_requested=False, final_evidence={}, context=SimpleNamespace(
        model_budget=SimpleNamespace(observe_account=observed.append)))
    assert list(llm_services.account_ready(ex, SimpleNamespace(settings_manager=object()),
        SimpleNamespace(kind="chatgpt"), "gpt-6.1-sol", image=True)) == []
    assert observed == [state]
    assert ex.final_evidence["account_admission"]["usage_source"] == "credits"
