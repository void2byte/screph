from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ai_agent.context_builder import build_context_snapshot
from ai_agent.contracts import (
    ActionResult,
    ActionRiskLevel,
    ActionStatus,
    ProposedAction,
)
from ai_agent.permissions import AgentPolicy
from ai_agent.ui.action_card import AgentActionRecordCard
from ai_agent.ui.action_card import AgentActionSummaryCard
from ai_agent.ui.workspace import AgentWorkspaceStore, AgentWorkspaceWindow
from tests.settings_test_double import MutableSettingsTestDouble


_APP = QApplication.instance() or QApplication([])


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


class _RuntimeStub:
    def __init__(self) -> None:
        self.settings_manager = _SettingsManager()
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.action_router = SimpleNamespace(policy=AgentPolicy())
        self.history_store = None


def _build_context_snapshot(*, subject_id: str) -> object:
    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element" if subject_id else "",
        subject_id=subject_id,
        project_path="",
        metadata=None,
    )


def _cv_graph_patch_preview() -> dict[str, object]:
    return {
        "operation_digest": [
            {
                "index": 1,
                "op": "add_node",
                "summary": "add preprocess_gaussian_blur",
                "as": "blur",
            },
            {
                "index": 2,
                "op": "connect",
                "summary": "connect source:image -> blur:image",
            },
        ],
        "context_summary": {
            "nodes_before": 2,
            "nodes_after": 3,
            "edges_before": 0,
            "edges_after": 2,
        },
        "structural_diff": {
            "added_node_types": ["preprocess_gaussian_blur"],
            "removed_node_types": [],
            "edge_count_delta": 2,
        },
    }


def _cv_auto_tune_preview() -> dict[str, object]:
    return {
        "mode": "Edges",
        "confidence": 0.73,
        "explanation": "raise upper threshold",
        "changed_keys": ["threshold2"],
        "context_summary": {
            "mode": "Edges",
            "changed_count": 1,
            "changed_keys": ["threshold2"],
            "confidence": 0.73,
        },
    }


def _voice_semantic_intent_preview() -> dict[str, object]:
    return {
        "semantic_intent": {
            "raw_text": "create cv pipeline canny -> contours",
            "normalized_text": "create cv pipeline canny -> contours",
            "confidence": 1.0,
            "target_feature": "cv",
            "candidate_action_kind": "cv.create_pipeline_draft",
            "extracted_slots": {"steps": ["canny", "contours"]},
            "requires_confirmation": True,
            "source": "cv",
            "diagnostics": {},
        }
    }


def _workspace(
    *,
    tmp_path: Path,
    session_id: str,
    subject_id: str,
) -> AgentWorkspaceWindow:
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id=session_id,
    )
    return AgentWorkspaceWindow(
        runtime=_RuntimeStub(),
        context=_build_context_snapshot(subject_id=subject_id),
        store=store,
    )


def test_workspace_action_card_formats_cv_graph_operation_digest_record():
    card = AgentActionRecordCard()
    card.show_record(
        {
            "action_kind": "cv.patch_graph_spec",
            "status": "preview",
            "competence": "cv",
            "summary": "",
            "metadata": {"preview_payload": _cv_graph_patch_preview()},
        }
    )

    text = card.summary_label.text()
    assert "CV graph patch:" in text
    assert "1. add preprocess_gaussian_blur as blur" in text
    assert "Nodes: 2 -> 3; edges: 0 -> 2" in text


def test_workspace_records_cv_graph_operation_digest_summary(tmp_path):
    window = _workspace(
        tmp_path=tmp_path,
        session_id="cv_graph_digest_summary",
        subject_id="cv_graph",
    )
    window._append_proposed_action_records(
        proposed_actions=(
            ProposedAction(
                action_id="cv_graph_patch",
                kind="cv.patch_graph_spec",
                competence="cv",
                human_title="Подготовить patch CV graph",
                human_summary="Подготовить structural patch текущего CV graph.",
                input_payload={"operations": []},
                preview_payload=_cv_graph_patch_preview(),
                risk_level=ActionRiskLevel.LOW,
            ),
        ),
        context_payload={"source": "cv", "project_path": ""},
        agent_message={"id": "assistant_msg"},
    )

    actions = window.store.load_actions(limit=10)
    assert len(actions) == 1
    summary = actions[0]["summary"]
    assert "CV graph patch:" in summary
    assert "add preprocess_gaussian_blur as blur" in summary
    assert "connect" in summary


def test_workspace_records_cv_auto_tune_preview_summary(tmp_path):
    window = _workspace(
        tmp_path=tmp_path,
        session_id="cv_auto_tune_summary",
        subject_id="cv_auto_tune",
    )
    window._append_proposed_action_records(
        proposed_actions=(
            ProposedAction(
                action_id="cv_auto_tune",
                kind="cv.preview_auto_tune",
                competence="cv",
                human_title="Preview CV AutoTune",
                human_summary="Preview current method tuning.",
                input_payload={},
                preview_payload=_cv_auto_tune_preview(),
                risk_level=ActionRiskLevel.READ_ONLY,
            ),
        ),
        context_payload={"source": "cv", "project_path": ""},
        agent_message={"id": "assistant_msg"},
    )

    actions = window.store.load_actions(limit=10)
    assert len(actions) == 1
    summary = actions[0]["summary"]
    assert "CV AutoTune preview:" in summary
    assert "Mode: Edges" in summary
    assert "Keys: threshold2" in summary


def test_workspace_records_voice_semantic_intent_summary(tmp_path):
    window = _workspace(
        tmp_path=tmp_path,
        session_id="voice_semantic_intent_summary",
        subject_id="cv_voice",
    )
    window._append_proposed_action_records(
        proposed_actions=(
            ProposedAction(
                action_id="cv_pipeline_voice",
                kind="cv.create_pipeline_draft",
                competence="cv",
                human_title="Подготовить CV pipeline draft",
                human_summary="Подготовить draft линейного CV pipeline.",
                input_payload={"steps": ["canny", "contours"]},
                preview_payload=_voice_semantic_intent_preview(),
                risk_level=ActionRiskLevel.LOW,
            ),
        ),
        context_payload={"source": "cv", "project_path": ""},
        agent_message={"id": "assistant_msg"},
    )

    actions = window.store.load_actions(limit=10)
    assert len(actions) == 1
    summary = actions[0]["summary"]
    assert "Voice intent:" in summary
    assert "Action: cv.create_pipeline_draft" in summary
    assert "Slots: steps" in summary
    assert "Requires confirmation" in summary


def test_assistant_summary_card_shows_cv_graph_operation_digest_on_generic_card():
    popup = AgentActionSummaryCard()
    popup.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="cv.patch_graph_spec",
            competence="cv",
            message="Preview graph patch.",
            preview_payload=_cv_graph_patch_preview(),
        )
    )

    text = popup.details_label.text()
    assert "CV graph patch:" in text
    assert "1. add preprocess_gaussian_blur as blur" in text
    assert "Nodes: 2 -> 3; edges: 0 -> 2" in text


def test_assistant_summary_card_shows_cv_auto_tune_preview_on_generic_card():
    popup = AgentActionSummaryCard()
    popup.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="cv.preview_auto_tune",
            competence="cv",
            message="CV AutoTune preview.",
            preview_payload=_cv_auto_tune_preview(),
        )
    )

    text = popup.details_label.text()
    assert "CV AutoTune preview:" in text
    assert "Mode: Edges" in text
    assert "Changed: 1" in text
    assert "Keys: threshold2" in text


def test_assistant_summary_card_shows_voice_semantic_intent_on_generic_card():
    popup = AgentActionSummaryCard()
    popup.show_result(
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind="cv.create_pipeline_draft",
            competence="cv",
            message="Draft pipeline.",
            preview_payload=_voice_semantic_intent_preview(),
        )
    )

    text = popup.details_label.text()
    assert "Voice intent:" in text
    assert "Action: cv.create_pipeline_draft" in text
    assert "Target: cv; confidence=1.00" in text
    assert "Slots: steps" in text
    assert "Requires confirmation" in text
