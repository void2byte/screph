"""Exact pending CV-code review operated through the normal ActionCard button."""

from hashlib import sha256
import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ai_agent.ui.action_card import AgentActionRecordCard


REVIEW_KIND = "cv.review_pipeline_code"
REVIEW_FIELDS = {"task_id", "action_id", "step_id", "source_digest", "source_contract_digest"}


def pending_review(window):
    if window.is_chat_busy() or window._task_state.phase != "awaiting_confirmation":
        return None
    matches = []
    for card in window.views.actions_list.findChildren(AgentActionRecordCard):
        record = card.record()
        metadata = record.get("metadata") or {}
        request = metadata.get("action_request") or {}
        if (record.get("action_kind") == REVIEW_KIND
                and request.get("request_id") in window._task_state.pending_action_ids
                and record.get("id") in window._pending_preview_tokens):
            preview = metadata.get("preview_payload") or {}
            source = preview.get("source")
            if not isinstance(source, str) or sha256(source.encode("utf-8")).hexdigest() != preview.get("source_digest"):
                raise ValueError("Pending code review has no exact published source")
            from screen_selector.cv.programmable.contracts import resolve_contract
            if resolve_contract({"contract": preview.get("contract")}, "python_code").digest != preview.get("source_contract_digest"):
                raise ValueError("Pending code review has no exact data contract")
            matches.append((card, {"task_id": window._task_state.task_id,
                "action_id": request["request_id"], "step_id": preview["step_id"],
                "source_digest": preview["source_digest"], "source_contract_digest": preview["source_contract_digest"],
                "source": source, "contract": preview["contract"], "revision": preview["revision"],
                "review_required": "human_exact_source"}))
    if len(matches) > 1:
        raise ValueError("Review must identify one current pending code action")
    return matches[0] if matches else None


def approve_reviewed_code(execution, supplied):
    if (execution.done or execution.cancel_requested or execution.scenario_id != "agent.explorer-items.external"
            or set(supplied) != REVIEW_FIELDS):
        raise ValueError("Code review is available only for this active owned Explorer scenario")
    window = execution.delegated_window
    pending = pending_review(window)
    if pending is None:
        raise ValueError("No current pending CV code review")
    card, receipt = pending
    if any(type(supplied[key]) is not str or supplied[key] != receipt[key] for key in REVIEW_FIELDS):
        raise ValueError("Reviewed action/source/contract differs from the current pending code")
    # Reveal the owned ActionCard and use its connected button; the adapter
    # remains responsible for exact preview, current revision and publication.
    page = window.views.actions_list
    while page is not None and window.views.tabs.indexOf(page) < 0:
        page = page.parentWidget()
    if page is None:
        raise ValueError("Pending ActionCard has no workspace tab")
    window.views.tabs.setCurrentWidget(page)
    window.show()
    window.raise_()
    button = card.apply_btn
    from PySide6.QtWidgets import QScrollArea
    ancestor = button.parentWidget()
    while ancestor is not None:
        if isinstance(ancestor, QScrollArea):
            ancestor.ensureWidgetVisible(button)
        ancestor = ancestor.parentWidget()
    if not button.isVisible() or not button.isEnabled() or not card._requires_approval:
        raise ValueError("Exact pending ActionCard approval button is unavailable")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    decision = next((row for row in reversed(window._task_state.decisions)
                     if row.get("action_id") == receipt["action_id"] and row.get("decision") == "approved"), None)
    if decision is None or decision.get("status") != "applied":
        raise ValueError("Owner rejected the exact code review approval")
    identity = {key: receipt[key] for key in REVIEW_FIELDS}
    execution.final_evidence.setdefault("human_code_reviews", []).append(identity)
    (execution.output / "pending-code-review.json").write_text(json.dumps(
        {"status": "approved", **identity}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"approved": True, **identity, "via": "owned_action_card_button"}
