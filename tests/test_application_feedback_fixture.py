"""Actual loopback HTTP and strict finite scenario contracts; no live application."""

import pytest

from application_test_lab.catalog import SCENARIOS
from application_test_lab.feedback_fixture import FeedbackHTTPFixture
from auth.chat.api import SupportChatApiError, SupportChatHttpClient
from auth.chat.helper_process import SupportChatHelperRunner
from auth.chat.ipc_protocol import SupportChatRequest
from feedback.draft import FeedbackDraft
from feedback.submission import Submission, validate_receipt
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


def populated_draft():
    item = Observation("test-one", TargetRef("ui", "main", "test.button"), "main",
                       "2026-09-26T00:00:00Z", "Test button", Rect(0, 0, 10, 10),
                       '{"enabled":true,"kind":"button"}')
    return FeedbackDraft("Controlled fixture", observations=(item,))


def test_loopback_acceptance_lost_reply_and_exact_idempotent_receipt():
    fixture = FeedbackHTTPFixture()
    try:
        with SupportChatHttpClient(base_url=fixture.base_url, test_loopback=True) as client:
            auth = {"mode": "guest", "guest_token": fixture.guest_token}
            capability = client.fetch_thread(auth)["context_support"]
            frozen = Submission.freeze(populated_draft(), capability, fixture.base_url)
            # The first answer is lost; the client asks again with the same bytes by itself.
            result = client.submit_context(auth, frozen.wire)
            validate_receipt(result, frozen.wire)
            assert len(result["thread"]["messages"]) == 1
            assert result["thread"]["messages"][0]["context_summary"]["observation_count"] == 1
            evidence = fixture.evidence()
            assert evidence["counts"]["post"] == 2
            assert evidence["counts"]["accepted"] == evidence["counts"]["replayed"] == 1
            assert evidence["production_server_qualified"] is False
            assert evidence["receipt_source"] == "controlled-test-fixture"
            with pytest.raises(SupportChatApiError):
                client.fetch_thread({"mode": "guest", "guest_token": "not-the-fixture-token"})
            with pytest.raises(SupportChatApiError):
                client.fetch_thread({"mode": "profile", "access_token": "test-only"})
    finally:
        fixture.close()
    assert not fixture.thread.is_alive()


def test_catalog_keeps_feedback_opt_in_bounded_and_monitor_explicit():
    definition, = (item for item in SCENARIOS if item.scenario_id == "app.feedback.journey")
    assert not definition.default_selected and definition.mutates_workspace
    parameters = {item.name: item for item in definition.parameters}
    assert parameters["screen_index"].validate(0) == 0
    assert parameters["latency_budget_ms"].default == 250
    for name, value in (("screen_index", -1), ("screen_index", 8), ("latency_budget_ms", 0)):
        with pytest.raises(ValueError):
            parameters[name].validate(value)


@pytest.mark.parametrize("endpoint,auth", [
    ("http://example.test:1234", {"mode": "guest", "guest_token": "a" * 32}),
    ("http://127.0.0.1:1234", {"mode": "profile", "access_token": "test-only"}),
    ("http://127.0.0.1:1234", {"mode": "guest", "guest_token": "a" * 32, "access_token": "test-only"}),
])
def test_helper_rejects_external_origin_or_profile_before_http(endpoint, auth):
    request = SupportChatRequest("test", "chat.fetch", {"base_url": endpoint, "auth": auth, "test_loopback": True})
    with pytest.raises(SupportChatApiError, match="isolated"):
        SupportChatHelperRunner()._dispatch(request)


def test_http_default_keeps_https_gate_and_test_mode_keeps_exact_origin():
    with pytest.raises(SupportChatApiError):
        SupportChatHttpClient(base_url="http://127.0.0.1:1234")
    with pytest.raises(SupportChatApiError):
        SupportChatHttpClient(base_url="http://example.test:1234", test_loopback=True)
    with SupportChatHttpClient(base_url="http://127.0.0.1:1234", test_loopback=True) as client:
        assert client.session.trust_env is False
        for url in ("https://example.test", "http://127.0.0.1:1235", "http://user@127.0.0.1:1234"):
            with pytest.raises(SupportChatApiError):
                client._absolute_url(url)


def test_loopback_rejects_borrowed_session_before_ambient_credentials_or_proxy_can_enter():
    import requests

    with requests.Session() as borrowed:
        borrowed.auth = ("test-only-user", "test-only-password")
        borrowed.proxies = {"http": "http://external-proxy.invalid"}
        borrowed.cookies.set("session", "test-only-cookie")
        with pytest.raises(SupportChatApiError, match="fresh isolated session"):
            SupportChatHttpClient(base_url="http://127.0.0.1:1234", test_loopback=True, session=borrowed)
