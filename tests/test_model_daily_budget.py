"""Daily usage survives Lab restarts without counting estimates or native history."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date

import pytest

from application_test_lab.model_budget import ModelBudget, ModelLimits
from application_test_lab.model_preferences import MODEL_LIMITS_KEY, ModelLimitsPreferences
from application_test_lab.model_token_day import TokenDay
from llm.core.contracts import LLMInvokeRequest, LLMProfile, LLMUsage
from llm.core.errors import LLMBudgetExceededError
from settings_core import JsonSettingsStore
from settings_core.stores import set_nested


def test_daily_defaults_and_validation():
    assert ModelLimits().daily_tokens == 500_000_000
    assert ModelLimits().window_tokens == 0
    for value in (-1, True, 1.5):
        with pytest.raises(ValueError, match="daily_tokens"):
            ModelLimits(daily_tokens=value).validated()


def test_only_reported_deltas_count_across_midnight_and_restart(tmp_path):
    clock = [date(2026, 10, 16)]
    path = tmp_path / "daily.sqlite3"
    day = TokenDay(path, today=lambda: clock[0])
    budget = ModelBudget(daily_usage=day)
    budget.begin("run", ModelLimits())
    profile = LLMProfile("api", "API", "direct", "model")
    ticket = budget.admit(LLMInvokeRequest(profile_id="api", feature="agent", system_prompt="", user_prompt="task"), profile, "model")
    assert ticket.row["reserved_tokens"] > 0
    assert budget.snapshot()["daily"]["tokens"] == 0
    ticket.usage(LLMUsage(40, 10, 50))
    ticket.usage(LLMUsage(40, 10, 50))
    assert TokenDay(path, today=lambda: clock[0]).snapshot()["tokens"] == 50

    clock[0] = date(2026, 10, 17)
    assert budget.snapshot()["daily"]["tokens"] == 0
    # The request crosses midnight: only its new delta belongs to the new date.
    ticket.usage(LLMUsage(80, 20, 100))
    ticket.close()
    assert TokenDay(path, today=lambda: clock[0]).snapshot() == {"date": "2026-10-17", "tokens": 50}


@pytest.mark.parametrize("feature", ["agent", "codegen"])
def test_shared_daily_guard_for_both_native_consumers(tmp_path, feature):
    day = TokenDay(tmp_path / "daily.sqlite3")
    budget = ModelBudget(daily_usage=day)
    budget.begin("first", ModelLimits(daily_tokens=100))
    kwargs = dict(model="model", prompt="task", startup_bytes=0, has_history=False, source="chatgpt")
    admit = budget.admit_agent if feature == "agent" else budget.admit_codegen
    ticket = admit(**kwargs)
    assert budget.snapshot()["daily"]["tokens"] == 0  # Large context reservation is not spend.
    ticket.usage({"inputTokens": 80, "outputTokens": 20, "totalTokens": 100})
    ticket.usage({"inputTokens": 80, "outputTokens": 20, "totalTokens": 100})
    assert ticket.cancelled()
    ticket.finish({"status": "cancelled"})
    restarted = ModelBudget(daily_usage=TokenDay(day.path))
    restarted.begin("second", ModelLimits(daily_tokens=100))
    with pytest.raises(LLMBudgetExceededError, match="Daily reported"):
        restarted.admit_agent(**kwargs)
    assert restarted.snapshot()["daily"]["tokens"] == 100


def test_daily_store_serializes_separate_writers(tmp_path):
    path = tmp_path / "daily.sqlite3"
    TokenDay(path).snapshot()
    def add(_):
        TokenDay(path).observe({"total_tokens": 10}, 0)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(add, range(20)))
    assert TokenDay(path).snapshot()["tokens"] == 200


def test_new_plan_after_midnight_reopens_exhausted_daily_budget(tmp_path):
    clock = [date(2026, 10, 16)]
    budget = ModelBudget(daily_usage=TokenDay(tmp_path / "daily.sqlite3", today=lambda: clock[0]))
    budget.begin("today", ModelLimits(daily_tokens=10))
    ticket = budget.admit_agent(model="model", prompt="task", startup_bytes=0, has_history=False, source="chatgpt")
    ticket.usage({"inputTokens": 8, "outputTokens": 2, "totalTokens": 10})
    ticket.finish({"status": "cancelled"})
    assert budget.stopped
    clock[0] = date(2026, 10, 17)
    budget.begin("tomorrow", ModelLimits(daily_tokens=10))
    assert budget.snapshot()["daily"]["tokens"] == 0
    next_ticket = budget.admit_agent(model="model", prompt="task", startup_bytes=0, has_history=False, source="chatgpt")
    next_ticket.finish({"status": "cancelled"})


def test_installed_budget_uses_shared_model_source_across_processes(tmp_path, monkeypatch):
    import subprocess
    import sys
    from application_test_lab.model_budget import install_test_model_budget
    from llm.core.execution_policy import remove_execution_policy

    source = tmp_path / "source"
    monkeypatch.setenv("SCREPH_TEST_MODEL_SOURCE", str(source))
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "disposable-one"))
    policy = install_test_model_budget()
    try:
        assert policy.day.path == source / "local_state/application_test_lab_daily_tokens.sqlite3"
        policy.day.observe({"total_tokens": 345}, 0)
    finally:
        remove_execution_policy(policy)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "disposable-two"))
    child = subprocess.run([sys.executable, "-c",
        "from application_test_lab.model_budget import install_test_model_budget; "
        "p=install_test_model_budget(); print(p.day.snapshot()['tokens'])"],
        check=True, capture_output=True, text=True, timeout=30)
    assert child.stdout.strip() == "345"


@pytest.mark.parametrize("window,seconds,migrated", [(5_000_000, 900, True), (1234, 900, False), (5_000_000, 60, False)])
def test_preferences_migrate_only_old_standard_pair(tmp_path, window, seconds, migrated):
    path = tmp_path / "preferences.json"
    old = asdict(ModelLimits(window_tokens=window, window_seconds=seconds, requests=12))
    old.pop("daily_tokens")
    document = {}
    set_nested(document, MODEL_LIMITS_KEY, old)
    JsonSettingsStore(path).save(document)
    limits = ModelLimitsPreferences(path).load()
    assert limits.daily_tokens == 500_000_000
    assert limits.window_tokens == (0 if migrated else window)
    assert limits.requests == 12
    assert ModelLimitsPreferences(path).load() == limits
    # An explicit saved plan keeps its exact sliding-window choice.
    assert ModelLimits.from_document(old).window_tokens == window


def test_daily_editor_and_review_show_actual_calendar_usage(qtbot):
    from application_test_lab.ui.model_panel import ModelLimitsEditor, ModelUsagePanel

    editor = ModelLimitsEditor()
    qtbot.addWidget(editor)
    assert editor.editors["daily_tokens"].value() == 500_000_000
    editor.editors["daily_tokens"].setValue(700_000_000)
    assert editor.limits().daily_tokens == 700_000_000
    editor.disable_spending_limits.setChecked(True)
    assert not editor.editors["daily_tokens"].isEnabled()
    panel = ModelUsagePanel()
    qtbot.addWidget(panel)
    panel.update_usage({"daily": {"date": "2026-10-16", "tokens": 123, "limit_tokens": 500_000_000}})
    assert "2026-10-16" in panel.summary.text()
    assert "123/500000000" in panel.summary.text()


def test_daily_review_renders_date_and_can_raise_limit(qtbot):
    from application_test_lab.ui.model_limit_dialog import ModelLimitDialog

    dialog = ModelLimitDialog({"kind": "daily_tokens", "daily": {
        "tokens": 500_000_000, "limit_tokens": 500_000_000, "date": "2026-10-16"}}, ModelLimits())
    qtbot.addWidget(dialog)
    assert dialog.review_values["observed"].text() == "500000000 токенов"
    assert "2026-10-16" in dialog.review_values["window"].text()


def test_failed_persistence_does_not_advance_usage_baseline(monkeypatch):
    day = TokenDay()
    budget = ModelBudget(daily_usage=day)
    budget.begin("run", ModelLimits())
    ticket = budget.admit_agent(model="model", prompt="task", startup_bytes=0, has_history=False, source="chatgpt")
    original = day.observe
    def fail(*args):
        raise OSError("disk unavailable")
    monkeypatch.setattr(day, "observe", fail)
    usage = {"inputTokens": 8, "outputTokens": 2, "totalTokens": 10}
    with pytest.raises(OSError, match="disk unavailable"):
        ticket.usage(usage)
    assert ticket.row["total_tokens"] == 0
    monkeypatch.setattr(day, "observe", original)
    ticket.usage(usage)
    assert day.snapshot()["tokens"] == 10
    ticket.finish({"status": "cancelled"})
