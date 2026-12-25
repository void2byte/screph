from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ai_agent.contracts import ActionResult, ActionStatus
from ai_agent.ui.action_card import AgentActionSummaryCard


_APP = QApplication.instance() or QApplication([])


def test_action_card_formats_llm_readiness_details():
    card = AgentActionSummaryCard()
    card.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="llm.check_agent_readiness",
            competence="llm_diagnostics",
            message="LLM role 'agent' не готова.",
            preview_payload={
                "role": "agent",
                "ready": False,
                "selection": {
                    "profile_id": "assistant-main",
                    "effective_model": "openai/gpt-5-mini",
                    "reason": "API key is not configured",
                },
            },
        )
    )

    text = card.details_label.text()
    assert "role=agent" in text
    assert "profile=assistant-main" in text
    assert "model=openai/gpt-5-mini" in text
    assert "API key is not configured" in text


def test_action_card_formats_project_audit_details():
    card = AgentActionSummaryCard()
    card.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="project.audit_history_mirror",
            competence="project_data",
            message="History mirror audit complete.",
            preview_payload={
                "context_summary": {
                    "project_path": "C:/demo/project.json",
                    "stream_count": 3,
                    "missing_count": 1,
                    "mismatch_count": 2,
                }
            },
        )
    )

    text = card.details_label.text()
    assert "C:/demo/project.json" in text
    assert "streams=3" in text
    assert "missing=1" in text
    assert "mismatch=2" in text


def test_action_card_formats_support_bundle_details():
    card = AgentActionSummaryCard()
    card.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="support.prepare_diagnostics_bundle",
            competence="crash_support",
            message="Prepare diagnostics bundle.",
            preview_payload={
                "policy_gate": "support_prepare_diagnostics",
                "context_summary": {
                    "manifest_count": 4,
                    "bundle_path": "C:/demo/diagnostics.zip",
                },
            },
        )
    )

    text = card.details_label.text()
    assert "manifest=4" in text
    assert "C:/demo/diagnostics.zip" in text
    assert "gate=support_prepare_diagnostics" in text


def test_action_card_formats_docs_open_details():
    card = AgentActionSummaryCard()
    card.show_result(
        ActionResult(
            status=ActionStatus.APPLIED,
            kind="docs.open_page",
            competence="i18n_docs",
            message="Documentation page opened.",
            output_payload={
                "page_key": "user_manual",
                "anchor": "capture",
                "title": "User Manual",
                "context_summary": {
                    "page_key": "user_manual",
                    "anchor": "capture",
                    "title": "User Manual",
                },
            },
        )
    )

    text = card.details_label.text()
    assert "user_manual" in text
    assert "anchor=capture" in text
    assert "User Manual" in text


def test_action_card_formats_tree_summary_details():
    card = AgentActionSummaryCard()
    card.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="tree_module.summarize_context",
            competence="tree_modules",
            message="Tree context summary ready.",
            preview_payload={
                "context_summary": {
                    "module_id": "module_login_form",
                    "freshness": "stale",
                    "module_json_path": "C:/demo/modules/login/module.json",
                }
            },
        )
    )

    text = card.details_label.text()
    assert "module_login_form" in text
    assert "freshness=stale" in text
    assert "C:/demo/modules/login/module.json" in text
