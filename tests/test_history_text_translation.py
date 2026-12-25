from __future__ import annotations

from screen_selector.selector.application.undo.history_contracts import HistoryText


def test_history_text_uses_its_explicit_qt_translation_context(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        "screen_selector.selector.application.undo.history_contracts."
        "QCoreApplication.translate",
        lambda context, source: calls.append((context, source)) or f"{context}:{source}",
    )

    rendered = HistoryText.translated(
        "MainWindow",
        "Граф обработки · {owner}",
        owner="pipeline-a",
    ).render()

    assert rendered == "MainWindow:Граф обработки · pipeline-a"
    assert calls == [("MainWindow", "Граф обработки · {owner}")]
