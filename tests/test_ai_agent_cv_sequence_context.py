from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ai_agent.adapters.cv import (
    CVAgentAdapter,
)
from ai_agent.adapters.cv_display import (
    build_cv_context_chips,
)
from ai_agent.adapters.cv_state import (
    build_cv_state_snapshot,
)
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import (
    ActionRequest,
    ActionSpec,
    ActionStatus,
)
from ai_agent.ui.cv_integration import build_cv_agent_context
from screen_selector.cv.agent_contracts import (
    CVModeAgentOutcome,
)
from screen_selector.cv.sequences.contracts import (
    SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION,
)


def _sequence_payload(
    marker: str = "1",
    *,
    active: bool = True,
    available: bool = True,
    status: str = "ready",
) -> dict:
    return {
        "schema_version": SEQUENCE_AGENT_CONTEXT_SCHEMA_VERSION,
        "active": active,
        "available": available,
        "status": status,
        "context_revision": "sha256:" + (marker * 64)[:64],
        "context_digest": "sequence-context-digest" if available else "",
        "issue_codes": (
            [] if available else ["sequence_agent_snapshot_failed"]
        ),
        "message": (
            "Bounded Sequence context is ready."
            if available
            else "Sequence context is unavailable."
        ),
        "input": {
            "available": True,
            "kind": "pair",
            "reference": {
                "kind": "pair",
                "start_frame": 3,
                "end_frame": 4,
                "anchor_frame": 4,
            },
        },
        "selection": {
            "available": True,
            "revision": 8,
            "focused_kind": "output",
            "run_id": "run-a",
            "output_kind": "motion_metric",
        },
        "presentation": {
            "available": True,
            "status": "ready",
            "output": {
                "available": True,
                "status": "ready",
                "view_kind": "table",
                "output_kind": "motion_metric",
                "schema_version": "test.motion-metric.v1",
                "coordinate_space": "source_image_px",
                "clock_domain": "timeline_frame",
                "columns": [
                    {
                        "path": "magnitude",
                        "label": "Magnitude",
                        "value_kind": "float",
                        "unit": "px/frame",
                    }
                ],
                "active_rows": [
                    {
                        "timeline_frame_index": 4,
                        "sequence_number": 4,
                        "selected": True,
                        "empty": False,
                        "values": {"magnitude": 1.25},
                    }
                ],
            },
        },
    }


class _SequenceContextAdapterSpy:
    def __init__(self, payload):
        self.payload = dict(payload)

    def build_snapshot(self):
        payload = json.loads(json.dumps(self.payload))
        return SimpleNamespace(to_dict=lambda: payload)


class _RecordingModeProvider:
    def command_snapshot(self, command):
        return {"context_revision": "sha256:" + "0" * 64}

    def __init__(self):
        self.commands = []

    def preview(self, command):
        self.commands.append(("preview", command))
        return CVModeAgentOutcome(
            status="preview",
            payload={"kind": command.kind},
        )

    def apply(self, command):
        self.commands.append(("apply", command))
        return CVModeAgentOutcome(
            status="applied",
            payload={"kind": command.kind},
        )


class _ProviderRegistry:
    def __init__(self, provider):
        self.provider = provider

    def require(self, _mode):
        return self.provider


def _panel(payload=None):
    sequence_adapter = _SequenceContextAdapterSpy(
        payload or _sequence_payload()
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            sequence_agent_context_adapter=sequence_adapter,
        )
    )
    return panel, sequence_adapter


def test_cv_context_exposes_active_sequence_through_existing_surface():
    panel, _adapter = _panel()

    state = build_cv_state_snapshot(panel)
    chips = build_cv_context_chips(state)
    context = build_cv_agent_context(panel)

    sequence = state["workspace"]["sequence"]
    assert sequence["input"]["reference"]["kind"] == "pair"
    assert (
        sequence["presentation"]["output"]["view_kind"]
        == "table"
    )
    assert any(
        item["label"] == "sequence"
        and "pair=3:4" in item["value"]
        and "table:motion_metric" in item["value"]
        for item in chips
    )
    assert (
        context.metadata["sequence_context"]["context_revision"]
        == sequence["context_revision"]
    )


def test_mode_provider_receives_same_bounded_sequence_workspace_context():
    panel, _sequence_adapter = _panel()
    provider = _RecordingModeProvider()
    adapter = CVAgentAdapter(
        panel,
        provider_registry=_ProviderRegistry(provider),
    )
    context = build_cv_agent_context(panel)
    spec = ActionSpec(
        kind="cv.general.explain_context",
        competence="cv",
        title="Explain general CV context",
    )

    result = adapter.preview(
        ActionRequest(kind=spec.kind, context=context),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    command = provider.commands[-1][1]
    sequence = command.payload["workspace_context"]["sequence"]
    assert sequence["context_revision"] == (
        context.metadata["sequence_context"]["context_revision"]
    )
    assert result.preview_payload["sequence_context"] == sequence


def test_sequence_draft_guard_rejects_missing_stale_and_unavailable_context():
    panel, sequence_adapter = _panel()
    provider = _RecordingModeProvider()
    adapter = CVAgentAdapter(
        panel,
        provider_registry=_ProviderRegistry(provider),
    )
    context = build_cv_agent_context(panel)
    spec = ActionSpec(
        kind="cv.general.create_review_draft",
        competence="cv",
        title="Create review draft",
        permission_required=True,
    )

    current = adapter.preview(
        ActionRequest(kind=spec.kind, context=context),
        spec,
    )
    assert current.status is ActionStatus.PREVIEW
    assert len(provider.commands) == 1

    missing = adapter.preview(ActionRequest(kind=spec.kind), spec)
    assert missing.status is ActionStatus.BLOCKED
    assert missing.error_code == "agent.cv.sequence_context_required"
    assert len(provider.commands) == 1

    sequence_adapter.payload = _sequence_payload("2")
    stale_preview = adapter.preview(
        ActionRequest(kind=spec.kind, context=context),
        spec,
    )
    stale_apply = adapter.apply(
        ActionRequest(kind=spec.kind, context=context, confirmed=True),
        spec,
    )
    assert stale_preview.status is ActionStatus.BLOCKED
    assert stale_apply.status is ActionStatus.BLOCKED
    assert stale_preview.error_code == "agent.cv.sequence_context_stale"
    assert stale_apply.error_code == "agent.cv.sequence_context_stale"
    assert len(provider.commands) == 1

    sequence_adapter.payload = _sequence_payload(
        "3",
        available=False,
        status="failed",
    )
    unavailable = adapter.preview(
        ActionRequest(kind=spec.kind, context=context),
        spec,
    )
    assert unavailable.status is ActionStatus.BLOCKED
    assert (
        unavailable.error_code
        == "agent.cv.sequence_context_unavailable"
    )
    assert len(provider.commands) == 1

    partial_payload = _sequence_payload("4", status="partial")
    partial_payload["issue_codes"] = [
        "sequence_agent_presentation_partial"
    ]
    sequence_adapter.payload = partial_payload
    partial = adapter.preview(
        ActionRequest(
            kind=spec.kind,
            context=build_cv_agent_context(panel),
        ),
        spec,
    )
    assert partial.status is ActionStatus.BLOCKED
    assert partial.error_code == "agent.cv.sequence_context_partial"
    assert len(provider.commands) == 1


def test_selected_context_preserves_sequence_revision_and_other_metadata_whole(tmp_path):
    sequence = _sequence_payload()
    snapshot = {
        "schema_version": 1,
        "payload": {
            "source": "cv", "competence": "cv",
            "metadata": {"noise": "x" * 100_000, "sequence_context": sequence},
        },
    }
    request = build_workspace_chat_request(
        AgentWorkspaceStore(sessions_root=tmp_path, session_id="sequence-context"),
        text="Проверь последовательность", invocation_context={"competence": "cv"},
        context_snapshot=snapshot,
    )
    metadata = request.context_snapshot["payload"]["metadata"]
    assert request.context_snapshot == snapshot
    assert metadata["noise"] == "x" * 100_000
    assert metadata["sequence_context"] == sequence
    assert sequence["context_revision"] in json.dumps(metadata["sequence_context"], ensure_ascii=False)
