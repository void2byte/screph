from ai_agent.chat.usage import AgentUsageAccumulator
from ai_agent.ui.workspace_records import _compact_chat_result_payload
from llm.ui.usage import UsageSnapshot


def test_custom_turn_usage_is_counted_once_and_current_turn_is_replaceable():
    usage = AgentUsageAccumulator()
    usage.begin_turn("turn-1")
    usage.observe({"scope": "turn", "prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}, request_id="turn-1")
    usage.observe({"scope": "turn", "prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}, request_id="turn-1")
    usage.begin_turn("turn-2")
    usage.observe({"scope": "turn", "prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5}, request_id="turn-2")

    snapshot = usage.snapshot()
    assert snapshot["prompt_tokens"] == 15
    assert snapshot["completion_tokens"] == 4
    assert snapshot["total_tokens"] == 19
    assert snapshot["turn"]["total_tokens"] == 5


def test_codex_conversation_usage_uses_maximum_and_keeps_unknown_cost():
    usage = AgentUsageAccumulator()
    usage.observe({"source": "codex", "scope": "conversation", "native_conversation_total_tokens": 40, "cost_usd": None})
    usage.observe({"source": "codex", "scope": "conversation", "native_conversation_total_tokens": 32, "cost_usd": None})

    snapshot = UsageSnapshot.from_payload(usage.snapshot())
    assert snapshot.total_tokens == 40
    assert snapshot.cost_usd is None
    assert snapshot.scope == "conversation"


def test_usage_snapshot_preserves_unknown_values_in_details():
    snapshot = UsageSnapshot.from_payload({"source": "codex", "scope": "conversation", "native_conversation_total_tokens": None, "cost_usd": None})
    assert snapshot.total_tokens is None
    assert "—" in "\n".join(snapshot.lines())


def test_shared_usage_details_retranslate_without_changing_accounting(qapp, qtbot):
    from pathlib import Path
    import re

    from PySide6.QtCore import QTranslator
    from llm.ui.usage import UsageDetailsDialog, format_usage_lines

    snapshot = UsageSnapshot(total_tokens=123, cost_usd=None, usage_complete=False)
    dialog = UsageDetailsDialog(snapshot, title="Usage")
    qtbot.addWidget(dialog)
    previous = None
    for locale in ("en_US", "zh_CN", "ru_RU"):
        translator = QTranslator()
        assert translator.load(str(Path("i18n") / f"{locale}_auto.qm"))
        assert translator.translate("LLMUsage", "Всего токенов: {value}")
        qapp.installTranslator(translator)
        try:
            qapp.processEvents()
            lines = format_usage_lines(snapshot)
            text = "\n".join(lines)
            assert dialog.details_label.text() == text
            assert "123" in text and "—" in text
            assert text != previous
            if locale != "ru_RU":
                assert not re.search("[А-Яа-яЁё]", text)
            previous = text
            assert snapshot.total_tokens == 123
            assert snapshot.cost_usd is None
            assert snapshot.usage_complete is False
        finally:
            qapp.removeTranslator(translator)


def test_mixed_known_and_unknown_cost_stays_unknown():
    usage = AgentUsageAccumulator()
    usage.observe({"scope": "turn", "total_tokens": 10, "cost_usd": 0.2}, request_id="a")
    usage.observe({"scope": "turn", "total_tokens": 5, "cost_usd": None}, request_id="b")

    assert UsageSnapshot.from_payload(usage.snapshot()).cost_usd is None


def test_final_provider_cost_replaces_unknown_stream_cost():
    usage = AgentUsageAccumulator()
    usage.observe({"total_tokens": 10}, request_id="a")
    usage.observe({"total_tokens": 20, "cost_usd": 0.25}, request_id="a")
    assert usage.snapshot()["cost_usd"] == 0.25


def test_native_conversation_cost_does_not_hide_unknown_turn_cost():
    usage = AgentUsageAccumulator()
    usage.observe({"scope": "turn", "total_tokens": 10}, request_id="custom")
    usage.observe({"scope": "conversation", "native_conversation_total_tokens": 20,
                   "cost_usd": 3}, request_id="native")
    assert usage.snapshot()["cost_usd"] is None


def test_open_source_aggregation_preserves_large_totals_and_cache_details():
    from llm.core.usage_totals import aggregate_usage_payloads

    totals = aggregate_usage_payloads([
        {"prompt_tokens": 1000000, "completion_tokens": 20, "total_tokens": 1000020,
         "cache_read_tokens": 700000, "cache_write_tokens": 100, "cost_usd": 0.25},
        {"prompt_tokens": 400, "completion_tokens": 30, "total_tokens": 430,
         "cache_read_tokens": 200, "cache_write_tokens": 50, "cost_usd": 0.5},
    ])
    assert totals == {"prompt_tokens": 1000400, "completion_tokens": 50, "total_tokens": 1000450,
                      "cache_read_tokens": 700200, "cache_write_tokens": 150, "cost_usd": 0.75}
    unknown = aggregate_usage_payloads([{"total_tokens": None, "cost_usd": float("nan")}])
    assert unknown == {"cost_usd": None}


def test_vendored_accounting_matches_reviewed_upstream_artifact():
    import hashlib
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "llm/_vendor/openai_agents_usage"
    provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
    for name, digest in provenance["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest


def test_native_completion_and_current_turn_are_preserved():
    usage = AgentUsageAccumulator()
    usage.observe(
        {
            "source": "codex",
            "scope": "conversation",
            "native_conversation_total_tokens": 40,
            "native_last_call": {"totalTokens": 12},
            "usage_complete": True,
            "cost_usd": None,
        },
        request_id="native-1",
    )

    snapshot = usage.snapshot()
    assert snapshot["usage_complete"] is True
    assert snapshot["turn"]["native_last_call"] == {"totalTokens": 12}


def test_compact_usage_preserves_native_cumulative_semantics_and_custom_turns():
    native = AgentUsageAccumulator()
    native.observe(
        {
            "source": "codex", "scope": "conversation",
            "native_conversation_total_tokens": 40,
            "cache_read_tokens": 7, "cost_usd": None,
        }, request_id="native-1",
    )
    native.observe(
        {
            "source": "codex", "scope": "conversation",
            "native_conversation_total_tokens": 80,
            "cache_read_tokens": 12, "cost_usd": None,
        }, request_id="native-2",
    )
    compact = _compact_chat_result_payload({"usage": native.snapshot()})
    restored = AgentUsageAccumulator()
    restored.restore(compact["usage"], request_id="restored-native")
    restored_snapshot = restored.snapshot()
    assert restored_snapshot["native_conversation_total_tokens"] == 80
    assert restored_snapshot["cache_read_tokens"] == 12
    assert restored_snapshot["cost_usd"] is None
    assert restored_snapshot["source"] == "codex"
    assert restored_snapshot["scope"] == "conversation"

    restored_custom = AgentUsageAccumulator()
    for request_id, usage in (
        ("custom-1", {"scope": "turn", "total_tokens": 10}),
        ("custom-2", {"scope": "turn", "total_tokens": 5}),
    ):
        restored_custom.restore(
            _compact_chat_result_payload({"usage": {"turn": usage}})["usage"],
            request_id=request_id,
        )
    assert restored_custom.snapshot()["total_tokens"] == 15
