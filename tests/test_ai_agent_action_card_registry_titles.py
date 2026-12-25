from __future__ import annotations

from ai_agent.action_registry import build_default_action_registry
from ai_agent.ui.action_card import AgentActionRecordCard, _title_for_kind


def test_every_registered_action_has_specific_action_card_title():
    missing = []
    for spec in build_default_action_registry().specs():
        title = _title_for_kind(spec.kind)
        if not title.strip() or title == "Действие агента":
            missing.append(spec.kind)
    assert missing == []


def test_history_card_names_a_canvas_action_without_its_own_card_title(qtbot):
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    title = build_default_action_registry().get("canvas.undo").title

    card.show_record({"action_kind": "canvas.undo", "title": title, "status": "applied"})

    assert card.title_label.text() == title
