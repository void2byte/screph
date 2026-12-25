import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest

from application_test_lab.model_access import prepare_model_access
from application_test_lab.model_budget import ModelBudget, ModelLimits
from application_test_lab.plans import RunPlan
from application_test_lab.replay import replay_plan
from application_test_lab.contracts import RUN_REPORT_FORMAT
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMProfile, LLMUsage
from llm.core.errors import LLMBudgetExceededError
from llm.core.execution_policy import governed_request, install_execution_policy, remove_execution_policy


PROFILE = LLMProfile("test-provider", "Test", "direct", "model", retry_count=10)


def request(**kwargs):
    return LLMInvokeRequest(profile_id=PROFILE.id, feature="test", system_prompt="system", user_prompt="private prompt", **kwargs)


@pytest.fixture
def budget():
    value = ModelBudget()
    value.begin("run", ModelLimits(total_tokens=32000, output_tokens=1024))
    install_execution_policy(value)
    try:
        yield value
    finally:
        value.end()
        remove_execution_policy(value)


def test_normal_execution_keeps_request_unchanged():
    original = request(retry_count=2, max_tokens=4000)
    with governed_request(original, PROFILE, "model") as (prepared, ticket):
        assert prepared is original and ticket is None


def test_native_budget_preserves_unknown_spend_and_stops_observed_loop(budget):
    first = budget.admit_coding(model="gpt-5.6-terra", prompt="task", startup_bytes=32)
    first.mark_dispatched()
    reserved = budget.snapshot()["charged_tokens"]
    first.finish({"status": "failed"})
    assert budget.snapshot()["charged_tokens"] == reserved > 0
    assert budget.snapshot()["pending"] == 0
    second = budget.admit_coding(model="gpt-5.6-terra", prompt="task", startup_bytes=0)
    second.usage({"inputTokens": 100, "outputTokens": 1025, "totalTokens": 1125})
    assert second.cancelled()
    second.usage({"inputTokens": 30, "outputTokens": 2, "totalTokens": 32})
    second.finish({"status": "cancelled", "thread_id": "thread", "turn_id": "turn"})
    report = budget.snapshot()
    assert report["pending"] == 0 and report["charged_tokens"] == reserved + 1125
    assert report["records"][-1]["limit_precision"] == "observed_best_effort"
    with pytest.raises(LLMBudgetExceededError):
        budget.admit_coding(model="gpt-5.6-terra", prompt="retry", startup_bytes=0)


@pytest.mark.parametrize("size", [-1, True, 1.5])
def test_native_budget_rejects_invalid_reservation(budget, size):
    with pytest.raises(ValueError):
        budget.admit_coding(model="gpt-5.6-terra", prompt="task", startup_bytes=size)
    assert budget.snapshot()["requests"] == 0


def test_native_failure_before_dispatch_releases_reservation(budget):
    ticket = budget.admit_coding(model="gpt-5.6-terra", prompt="task", startup_bytes=32)
    ticket.finish({"status": "failed", "error_code": "coding_workspace_unavailable"})
    report = budget.snapshot()
    assert report["charged_tokens"] == 0 and report["pending"] == 0
    assert report["records"][0]["usage_status"] == "not_dispatched"


def test_native_assistant_admission_usage_output_and_history_limits(budget):
    from llm.core.native_execution import NativeAgentExecution
    execution = NativeAgentExecution(lambda: False)
    execution.admit(model="gpt-5.6-terra", prompt="Count frames", startup_bytes=100,
                    has_history=False, source="chatgpt")
    execution.thread_id, execution.turn_id = "assistant-thread", "assistant-turn"
    execution.dispatch()
    execution.observe("thread/tokenUsage/updated", {"threadId": "unrelated", "tokenUsage": {"total": {}}})
    assert not execution.cancelled()
    execution.observe("thread/tokenUsage/updated", {"threadId": execution.thread_id, "turnId": execution.turn_id,
        "tokenUsage": {"total": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}}})
    execution.observe("item/agentMessage/delta", {"threadId": execution.thread_id,
                                                 "delta": "x" * (budget.limits.output_tokens * 4)})
    assert execution.cancelled()
    execution.finish({"status": "failed", "diagnostics": {"code": "budget_exceeded"}}, 2)
    row = budget.snapshot()["records"][0]
    assert row["feature"] == "agent" and row["total_tokens"] == 120
    assert row["tool_count"] == 2 and row["turn_id"] == "assistant-turn"
    assert budget.snapshot()["pending"] == 0
    budget.begin("fresh-run", ModelLimits())
    with pytest.raises(LLMBudgetExceededError, match="run-owned"):
        budget.admit_agent(model="gpt-5.6-terra", prompt="followup", startup_bytes=0,
                               has_history=True, source="chatgpt")
    assert not budget.records


def test_invalid_native_usage_cannot_remove_the_reservation(budget):
    ticket = budget.admit_coding(model="gpt-5.6-terra", prompt="task", startup_bytes=0)
    ticket.mark_dispatched()
    ticket.usage({"inputTokens": -1, "outputTokens": 0, "totalTokens": 0})
    assert ticket.cancelled()
    ticket.finish({"status": "failed"})
    assert budget.snapshot()["charged_tokens"] > 0


def test_uninstrumented_child_cannot_bypass_run_budget(monkeypatch):
    monkeypatch.setenv("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "1")
    with pytest.raises(LLMBudgetExceededError, match="child process"):
        with governed_request(request(), PROFILE, "model"):
            pytest.fail("Dispatched outside the budget owner")


def test_limited_request_preserves_cancel_and_tracks_final_usage(budget):
    cancel = [False]
    original = request(max_tokens=9000, retry_count=50, timeout_seconds=500, cancel_requested=lambda: cancel[0])
    with governed_request(original, PROFILE, "model") as (prepared, ticket):
        assert prepared.max_tokens == 1024
        assert prepared.retry_count == 0 and prepared.timeout_seconds == 300
        assert prepared.stream is original.stream
        assert not prepared.cancel_requested()
        cancel[0] = True
        assert prepared.cancel_requested()
        ticket.complete(LLMInvokeResponse("private response", PROFILE.id, "model", LLMUsage(20, 10, 30), cost_usd=.001))
    snapshot = budget.snapshot()
    assert snapshot["actual_tokens"] == snapshot["charged_tokens"] == 30
    assert snapshot["pending"] == 0
    assert "private prompt" not in json.dumps(snapshot)
    assert "private response" not in json.dumps(snapshot)


def test_budget_reaches_the_production_litellm_dispatch(budget, monkeypatch):
    import asyncio
    from llm.core.lite_runtime import LiteLLMRuntime

    service = SimpleNamespace(resolve_profile_and_model=lambda **_: (PROFILE, "model"),
                              get_api_key=lambda _: "private-key")
    runtime = LiteLLMRuntime(service, SimpleNamespace(append_response=lambda **_: None))
    sent = []
    async def completion(kwargs, **_):
        sent.append(kwargs)
        return {"choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
    monkeypatch.setattr(runtime, "_completion", completion)
    response = asyncio.run(runtime.ainvoke(request(max_tokens=7000, timeout_seconds=500, retry_count=20)))
    assert response.text == "ok" and budget.snapshot()["actual_tokens"] == 12
    assert sent[0]["max_tokens"] == 1024 and sent[0]["num_retries"] == 0
    assert sent[0]["timeout"] <= 300
    budget.end()
    with pytest.raises(LLMBudgetExceededError):
        asyncio.run(runtime.ainvoke(request()))
    assert len(sent) == 1
    assert "private-key" not in json.dumps(budget.snapshot())


def test_unknown_usage_and_failed_requests_keep_reservation(budget):
    with governed_request(request(), PROFILE, "model"):
        pass
    first = budget.snapshot()["charged_tokens"]
    with governed_request(request(), PROFILE, "model") as (_, ticket):
        ticket.complete(LLMInvokeResponse("done", PROFILE.id, "model"))
    assert budget.snapshot()["charged_tokens"] == first*2
    assert budget.snapshot()["actual_tokens"] == 0


def test_unlimited_tokens_observe_usage_without_creating_a_local_api_cap():
    budget = ModelBudget()
    budget.begin("unlimited", ModelLimits())
    install_execution_policy(budget)
    try:
        with governed_request(request(), PROFILE, "model") as (prepared, ticket):
            assert prepared.max_tokens is None
            ticket.complete(LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(500, 9_000, 9_500)))
        with governed_request(request(max_tokens=777), PROFILE, "model") as (prepared, ticket):
            assert prepared.max_tokens == 777
            ticket.complete(LLMInvokeResponse("done", PROFILE.id, "model", LLMUsage(10, 2, 12)))
        snapshot = budget.snapshot()
        assert snapshot["actual_tokens"] == 9_512 and not snapshot["stopped"]
    finally:
        budget.end()
        remove_execution_policy(budget)


def test_native_assistant_continuation_uses_its_run_owned_reported_turn(budget):
    first = budget.admit_agent(model="gpt-5.5", prompt="create dataset", startup_bytes=0,
                                   has_history=False, source="chatgpt")
    first.mark_dispatched()
    first.usage({"inputTokens": 20, "outputTokens": 4, "totalTokens": 24})
    first.usage({"inputTokens": 100, "outputTokens": 40, "totalTokens": 140})
    first.finish({"status": "awaiting_confirmation", "thread_id": "lab-thread", "turn_id": "first"})
    second = budget.admit_agent(model="gpt-5.5", prompt="annotate timeline", startup_bytes=0,
                                    has_history=True, source="chatgpt", native_thread_id="lab-thread")
    second.mark_dispatched()
    # A resumed native subscription can restart total counters. Root normalizes
    # them to this turn before passing them to the Lab ticket.
    second.usage({"inputTokens": 6, "outputTokens": 3, "totalTokens": 9})
    second.usage({"inputTokens": 16, "outputTokens": 7, "totalTokens": 23})
    second.finish({"status": "completed", "thread_id": "lab-thread", "turn_id": "second"})
    rows = budget.snapshot()["records"]
    assert [row["total_tokens"] for row in rows] == [140, 23]
    assert not budget.stopped


def test_native_assistant_continuation_rejects_foreign_or_unknown_history(budget):
    with pytest.raises(LLMBudgetExceededError, match="run-owned"):
        budget.admit_agent(model="gpt-5.5", prompt="continue", startup_bytes=0,
                               has_history=True, source="chatgpt", native_thread_id="foreign-thread")
    assert not budget.records


def test_native_codegen_usage_and_history_are_separate_from_assistant(budget):
    first = budget.admit_codegen(model="gpt-5.5", prompt="write", startup_bytes=0,
                                 has_history=False, source="chatgpt")
    first.mark_dispatched()
    first.usage({"inputTokens": 20, "outputTokens": 4, "totalTokens": 24})
    first.finish({"status": "completed", "thread_id": "code-thread", "turn_id": "first"})
    with pytest.raises(LLMBudgetExceededError, match="run-owned"):
        budget.admit_agent(model="gpt-5.5", prompt="continue", startup_bytes=0,
                              has_history=True, source="chatgpt", native_thread_id="code-thread")
    second = budget.admit_codegen(model="gpt-5.5", prompt="edit", startup_bytes=0,
                                  has_history=True, source="chatgpt", native_thread_id="code-thread")
    second.finish({"status": "cancelled", "thread_id": "code-thread", "turn_id": ""})
    assert budget.snapshot()["actual_tokens"] == 24


def test_all_image_inputs_participate_in_admission_before_dispatch(budget):
    budget.limits = replace(budget.limits, total_tokens=10000)
    with pytest.raises(LLMBudgetExceededError):
        with governed_request(request(image_paths=("full-image.png", "examples.png"), preserve_image_resolution=True), PROFILE, "model"):
            pytest.fail("Two images bypassed the run-owned reservation")
    assert budget.snapshot()["requests"] == 0


def test_concurrent_calls_share_one_atomic_request_limit(budget):
    budget.limits = replace(budget.limits, requests=2)
    def attempt(_):
        try:
            with governed_request(request(), PROFILE, "model"):
                return True
        except LLMBudgetExceededError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(20))) == 2
    assert budget.snapshot()["requests"] == 2


def test_chatgpt_usage_cancels_active_request_without_sending_max_tokens_as_quota(budget):
    profile = replace(PROFILE, kind="chatgpt")
    with governed_request(request(), profile, "model") as (prepared, ticket):
        assert prepared.stream is True
        prepared.on_usage(LLMUsage(100, 2000, 2100))
        assert prepared.cancel_requested()
        assert budget.snapshot()["actual_tokens"] == 2100
    with pytest.raises(LLMBudgetExceededError):
        budget.admit(request(), profile, "model")


def test_idle_and_cancelled_plans_deny_provider_dispatch(budget):
    budget.end()
    with pytest.raises(LLMBudgetExceededError):
        budget.admit(request(), PROFILE, "model")
    budget.begin("next", ModelLimits())
    ticket = budget.admit(request(), PROFILE, "model")
    budget.cancel()
    assert ticket.request.cancel_requested()
    with pytest.raises(RuntimeError, match="not stopped"):
        budget.begin("third", ModelLimits())
    ticket.close()


def test_audio_has_its_own_bound_and_counts_against_requests(budget):
    ticket = budget.admit_audio("openai")
    assert ticket.audio_seconds == 20
    budget.cancel()
    assert ticket.cancelled()
    ticket.close()
    assert budget.snapshot()["records"][0]["usage_status"] == "audio-unavailable"
    assert budget.snapshot()["requests"] == 1


def test_uncooperative_speech_retains_ownership_until_terminal(qtbot, budget):
    from threading import Event

    terminal = Event()
    handle = SimpleNamespace(cancel=lambda: None,
                             wait_terminal=lambda timeout: True if terminal.wait(min(timeout, .005)) else None)
    ticket = budget.admit_audio("openai")
    budget.cancel()
    ticket.watch(handle)
    try:
        qtbot.waitUntil(lambda: bool(budget.stopped))
        assert budget.snapshot()["pending"] == 1
        with pytest.raises(RuntimeError, match="not stopped"):
            budget.begin("next-run", ModelLimits())
    finally:
        terminal.set()
        qtbot.waitUntil(lambda: budget.snapshot()["pending"] == 0)


def test_replay_preserves_custom_model_limits():
    plan = RunPlan(("llm.chatgpt.external",), model_limits=ModelLimits(requests=2, total_tokens=9000))
    replayed = replay_plan({"format": RUN_REPORT_FORMAT, "plan": plan.to_document()}, scenario_id="llm.chatgpt.external")
    assert replayed.model_limits == plan.model_limits


@pytest.mark.parametrize("values", [{"requests": 0}, {"total_tokens": True},
                                   {"total_tokens": -1}, {"output_tokens": -1}, {"arbitrary": 1}])
def test_budget_validation_rejects_invalid_plans(values):
    with pytest.raises(ValueError):
        ModelLimits.from_document(values)


def test_unlimited_token_plan_survives_cli_editor_save_and_replay(qtbot, tmp_path):
    from application_test_lab.batch import parse_arguments
    from application_test_lab.cli_plans import plan_from_arguments
    from application_test_lab.ui.model_panel import ModelLimitsEditor

    args = parse_arguments([
        "--config-root", str(tmp_path / "config"),
        "--workspace-root", str(tmp_path / "workspace"),
        "--report", str(tmp_path / "report.json"),
        "--scenario", "agent.chat.external", "--parameter", "backend=codex",
        "--model-token-budget", "0", "--model-output-tokens", "0",
    ])
    plan = plan_from_arguments(args)
    editor = ModelLimitsEditor()
    qtbot.addWidget(editor)
    editor.load(plan.model_limits)
    assert editor.limits().total_tokens == editor.limits().output_tokens == 0
    assert editor.editors["total_tokens"].specialValueText() == "Без локального лимита"
    saved = replace(plan, model_limits=editor.limits())
    path = tmp_path / "plan.json"
    saved.save(path)
    replayed = replay_plan({"format": RUN_REPORT_FORMAT, "plan": RunPlan.load(path).to_document()})
    assert replayed.model_limits == plan.model_limits


@pytest.mark.parametrize("cap", [-1, 0, True, float("nan")])
def test_invalid_request_cannot_reduce_its_reservation(budget, cap):
    with pytest.raises(ValueError):
        budget.admit(request(max_tokens=cap), PROFILE, "model")
    assert budget.snapshot()["requests"] == 0


def test_runner_waits_for_cancelled_model_tickets_before_reporting(qtbot, budget):
    from application_test_lab.runner import ScenarioPlanRunner
    from application_test_lab.contracts import utc_now
    from time import monotonic

    context = SimpleNamespace(model_budget=budget, session_tainted=False)
    runner = ScenarioPlanRunner(context, RunPlan(("llm.api.external",)))
    runner._run_started_at, runner._run_started_clock = utc_now(), monotonic()
    ticket = budget.admit(request(), PROFILE, "model")
    reports = []
    runner.completed.connect(reports.append)
    runner._finish()
    assert not reports and ticket.request.cancel_requested()
    ticket.close()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["model_usage"]["pending"] == 0
    assert not reports[0]["requires_restart"]


def test_runner_cannot_report_success_with_an_orphaned_model_request(qtbot, budget):
    from application_test_lab.runner import ScenarioPlanRunner
    from application_test_lab.contracts import utc_now
    from time import monotonic

    context = SimpleNamespace(model_budget=budget, session_tainted=False)
    runner = ScenarioPlanRunner(context, RunPlan(("llm.api.external",)))
    runner._run_started_at, runner._run_started_clock = utc_now(), monotonic()
    runner._budget_close_deadline = monotonic()-1
    ticket = budget.admit(request(), PROFILE, "model")
    reports = []
    runner.completed.connect(reports.append)
    runner._finish()
    assert reports[0]["status"] == "failed" and reports[0]["requires_restart"]
    assert reports[0]["model_shutdown_error"] and context.session_tainted
    ticket.close()


def test_model_access_preserves_keyring_identity_without_copying_secrets(tmp_path):
    source, target = tmp_path/"source", tmp_path/"test"
    settings = source/"settings_modules/settings.json"
    settings.parent.mkdir(parents=True)
    payload = {"llm": {"profiles": {"p": {"kind": "direct", "model": "ollama/test", "api_key": "SECRET"}},
                       "roles": {"cv": {"profile_id": "p", "model_id": "ollama/test"}}},
               "voice_recognition": {"recognizer_type": "vosk", "vosk": {"model_path": "ScrephData/model/voice"},
                                     "openai": {"voice_api_key_override": "SECRET"}},
               "codex_agent": {"source": "opencodex", "opencodex": {
                   "mode": "external", "base_url": "http://127.0.0.1:10101/v1", "api_key": "SECRET"}},
               "codex_cli": {"model": "provider/saved-model"},
               "codegen": {"agent_backend": "codex"},
               "auth": {"token": "SECRET"}, "project": {"private": "do not copy"}}
    settings.write_text(json.dumps(payload), encoding="utf-8")
    before = settings.read_bytes()
    result = prepare_model_access(source, target)
    saved = (target/"settings_modules/settings.json").read_text(encoding="utf-8")
    assert settings.read_bytes() == before
    assert "SECRET" not in saved and "do not copy" not in saved
    copied = json.loads(saved)
    assert copied["codex_agent"]["source"] == "opencodex"
    assert copied["codex_cli"]["model"] == "provider/saved-model"
    assert copied["codegen"]["agent_backend"] == "codex"
    assert copied["llm"]["roles"]["cv"]["profile_id"] == "p"
    assert copied["voice_recognition"]["vosk"]["model_path"] == str((source/"model/voice").resolve())
    assert result["chatgpt_home"] == str(source/"llm/chatgpt/codex")
    with pytest.raises(ValueError):
        prepare_model_access(source, source)


def test_import_preserves_complete_runtime_defaults(tmp_path):
    source, target = tmp_path/"source", tmp_path/"target"
    for root, values in ((source, {"enabled": True, "selected_source": "custom", "custom_path": "C:/codex.exe"}),
                         (target, {"enabled": False, "selected_source": "skip", "custom_path": "", "global_path": ""})):
        path = root/"settings_modules/settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"runtime_dependencies": {"components": {"codex.runtime": values}}}), encoding="utf-8")
    prepare_model_access(source, target)
    saved = json.loads((target/"settings_modules/settings.json").read_text(encoding="utf-8"))
    policy = saved["runtime_dependencies"]["components"]["codex.runtime"]
    assert policy["global_path"] == "" and policy["enabled"] is True


def test_model_access_preserves_saved_chatgpt_models_and_roles(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    settings = source / "settings_modules/settings.json"
    settings.parent.mkdir(parents=True)
    payload = {"llm": {"profiles": {
        "account": {"id": "account", "kind": "chatgpt", "model": "gpt-6-astra", "enabled": True},
        "local": {"id": "local", "kind": "direct", "model": "ollama/user-model"},
    }, "roles": {
        "agent": {"profile_id": "account", "model_id": "gpt-6-astra"},
        "cv": {"profile_id": "account", "model_id": "gpt-5.4"},
        "test": {"profile_id": "local", "model_id": "ollama/explicit-model"},
    }}}
    settings.write_text(json.dumps(payload), encoding="utf-8")
    before = settings.read_bytes()
    prepare_model_access(source, target)
    copied = json.loads((target / "settings_modules/settings.json").read_text(encoding="utf-8"))["llm"]
    assert copied["profiles"]["account"]["model"] == "gpt-6-astra"
    assert copied["roles"]["agent"]["model_id"] == "gpt-6-astra"
    assert copied["roles"]["cv"]["model_id"] == "gpt-5.4"
    assert copied["profiles"]["account"]["id"] == "account"
    assert copied["roles"]["test"]["model_id"] == "ollama/explicit-model"
    assert copied["profiles"]["local"]["model"] == "ollama/user-model"
    assert settings.read_bytes() == before


def test_explicit_test_lab_profile_keeps_its_matching_role_model():
    from application_test_lab.journeys.llm_services import _selected

    profile = LLMProfile("account", "Account", "chatgpt", "profile-default")
    selection = SimpleNamespace(profile_id="account", model_id="gpt-5.5")
    calls = []

    class Service:
        def get_role_selection(self, role):
            assert role == "test"
            return selection

        def resolve_profile_and_model(self, **kwargs):
            calls.append(kwargs)
            return profile, kwargs["model_id"] or profile.model

        def get_api_key(self, _):
            pytest.fail("ChatGPT selection must not read an API key")

    ex = SimpleNamespace(parameters={"profile_id": "account"}, final_evidence={})
    _, selected_profile, model = _selected(ex, Service(), "test", "chatgpt")
    assert selected_profile is profile and model == "gpt-5.5"
    assert calls == [{"profile_id": "account", "feature": "test", "model_id": "gpt-5.5"}]
    assert ex.final_evidence["connection"]["model"] == "gpt-5.5"


@pytest.mark.parametrize("section", ["llm", "voice_recognition"])
def test_model_access_rejects_embedded_endpoint_password(tmp_path, section):
    source, target = tmp_path/"source", tmp_path/"target"
    settings = source/"settings_modules/settings.json"
    settings.parent.mkdir(parents=True)
    provider = {"api_base": "https://:fixture-secret@host.invalid"}
    values = {"profiles": {"test": provider}} if section == "llm" else {"openai": provider}
    settings.write_text(json.dumps({section: values}), encoding="utf-8")
    with pytest.raises(ValueError, match="secure storage"):
        prepare_model_access(source, target)
    assert not (target/"settings_modules/settings.json").exists()


def test_finished_cv_result_is_not_applied_inside_geometry_confirmation(monkeypatch):
    from screen_selector.cv.panel import apply_handler
    notices = []
    panel = SimpleNamespace(_selection_context_status="editing", automatic_compute=SimpleNamespace(
        notify_completed=lambda *args: notices.append(args)))
    monkeypatch.setattr(apply_handler, "finalize_apply", lambda *args, **kwargs: pytest.fail("Applied during a draft gesture"))
    request_token = SimpleNamespace(persistence_admission=None)
    publication = apply_handler._handle_apply_job_result(panel, object(), request_token)
    assert notices == [(request_token, "stale", False)]
    assert not publication.accepted and publication.reason == "geometry_editing"


def test_terminal_cv_lifecycle_does_not_replace_element_during_geometry_draft():
    from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
    controller = SimpleNamespace(panel=SimpleNamespace(_selection_context_status="editing"),
                                 _element=lambda *_: pytest.fail("Touched canonical element during preview"))
    DeferredCVBindingController._write_lifecycle(controller, "frame", object())
