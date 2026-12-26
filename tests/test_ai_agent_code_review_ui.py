import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ai_agent.ui.action_card import AgentActionRecordCard


@pytest.mark.parametrize("target", ["step_id", "node_id"])
def test_code_review_shows_exact_source_before_explicit_approval(qtbot, target):
    source = 'def process(inputs):\n    return {"image": inputs["image"]}\n'
    record = {"id": "review", "action_kind": "cv.review_pipeline_code", "status": "blocked",
              "error_code": "agent.confirmation_required", "metadata": {
                  "action_request": {"kind": "cv.review_pipeline_code", "request_id": "proposal"},
                  "preview_payload": {target: "code_target_17", "source": source,
                                      "source_digest": "source-digest", "source_contract_digest": "contract-digest",
                                      "contract": {"inputs": [{"key": "image", "kind": "image"}]}}}}
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    card.show_record(record)
    card.show()
    approved = []
    card.approve_requested.connect(approved.append)
    assert source in card.command_details.toPlainText()
    assert "code_target_17" in card.command_details.toPlainText()
    assert '"kind": "image"' in card.command_details.toPlainText()
    assert "source-digest" in card.command_details.toPlainText()
    assert card.command_details.isVisible()
    assert not approved
    QTest.mouseClick(card.apply_btn, Qt.MouseButton.LeftButton)
    assert approved == [record]
