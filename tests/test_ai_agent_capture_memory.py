"""Capture evidence follows owner revisions and never preserves source targets."""

import json
from types import SimpleNamespace

from PySide6.QtGui import QPixmap

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.capture import CaptureAgentAdapter
from ai_agent.adapters.capture_observations import read_capture_observation
from ai_agent.adapters.fact_observations import observation_for_read
from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.chat.fact_memory import AgentFactMemory
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from tests.settings_test_double import MutableSettingsTestDouble


class _Settings(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def binding_for(manager):
    settings = SimpleNamespace(
        source_settings=SimpleNamespace(
            source_type="screen",
            source_path="C:/private/image.png",
            stream_url="https://private.test/token",
        )
    )
    return SimpleNamespace(
        temporal_source_service=CaptureTemporalSourceService(manager),
        controller=SimpleNamespace(
            model=SimpleNamespace(
                frame_manager=manager,
                capture_settings=settings,
                get_current_frame_number=manager.get_current_frame_number,
            )
        ),
        get_frame_count=manager.get_frame_count,
        get_fps=lambda: 10,
        get_capture_mode=lambda: "automatic",
    )


def read_fact(binding, kind):
    spec = build_default_action_registry().get(kind)
    result = CaptureAgentAdapter(binding).apply(ActionRequest(kind), spec)
    assert result.status == ActionStatus.APPLIED
    return observation_for_read(kind, {}, result.output_payload, request_id="r1")


def test_source_change_invalidates_both_capture_observations(qtbot):
    manager = FrameManager()
    binding = binding_for(manager)
    memory = AgentFactMemory()
    (state,) = read_fact(binding, "capture.explain_state")
    (selection,) = read_fact(binding, "capture.summarize_timeline_selection")
    assert state["revision"] == selection["revision"]
    memory.observe((state, selection), request_id="r1")
    image = QPixmap(8, 5)
    image.fill()
    manager.add_frame(image)
    (changed,) = read_fact(binding, "capture.explain_state")
    assert changed["revision"] != state["revision"]
    memory.observe((changed,), request_id="r1")
    facts = memory.snapshot()["observations"]
    assert facts[0]["source"] == "capture.timeline_selection"
    assert facts[0]["invalidation_reason"] == "source_revision_changed"
    assert facts[1]["value"]["frame_count"] == 1
    assert facts[1]["freshness"] == "observed"
    serialized = json.dumps(facts)
    assert "private" not in serialized and manager.timeline_id not in serialized


def test_equal_counts_from_a_different_timeline_do_not_reuse_revision(qtbot):
    manager = FrameManager()
    binding = binding_for(manager)
    (first,) = read_fact(binding, "capture.explain_state")
    manager.restore_timeline_identity("another-timeline", manager.timeline_revision)
    (second,) = read_fact(binding, "capture.explain_state")
    assert second["value"] == first["value"]
    assert second["revision"] != first["revision"]


def test_missing_or_changed_revision_does_not_invent_current_evidence(qtbot):
    state = {"frame_count": 3}
    selection = {"selection_count": 0}
    binding = SimpleNamespace()
    result = read_capture_observation(
        binding, state_reader=lambda: state, selection_reader=lambda: selection
    )
    assert result == (state, selection, {})
    assert (
        observation_for_read(
            "capture.explain_state", {}, {"capture_state": state}, request_id="r1"
        )
        == ()
    )
    manager = FrameManager()
    binding = binding_for(manager)

    def moving_source():
        manager.restore_timeline_identity(
            "changed-during-read", manager.timeline_revision + 1
        )
        return state

    assert (
        read_capture_observation(
            binding, state_reader=moving_source, selection_reader=lambda: selection
        )[2]
        == {}
    )


def test_selection_keeps_all_ranges_and_omits_ids_notes_and_paths(qtbot):
    manager = FrameManager()
    binding = binding_for(manager)
    selection = {
        "selection_count": 20,
        "selected_frame_count": 20,
        "committed_ranges": [
            {
                "selection_id": f"private:{i}",
                "start_frame": i,
                "end_frame": i,
                "frame_count": 1,
                "note": "C:/private/notes",
                "is_draft": False,
            }
            for i in range(20)
        ],
    }

    def snapshot():
        return read_capture_observation(
            binding,
            state_reader=lambda: {"frame_count": 20},
            selection_reader=lambda: selection,
        )[2]

    first = snapshot()
    (fact,) = observation_for_read(
        "capture.summarize_timeline_selection",
        {},
        {"capture_observation": first},
        request_id="r1",
    )
    assert len(fact["value"]["ranges"]) == 20
    assert fact["value"]["ranges"][-1]["start_frame"] == 19
    assert "omitted_ranges" not in fact["value"]
    assert "private" not in json.dumps(fact)
    selection["committed_ranges"][-1]["end_frame"] = 21
    assert snapshot()["revision"] != first["revision"]


def test_selector_chat_session_reads_capture_state_without_attached_image(qtbot):
    from screen_selector.cv.timeline.selection.models import (
        TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
    )

    manager = FrameManager()
    manager.add_frame(QPixmap(8, 5))
    manager.add_frame(QPixmap(8, 5))
    binding = binding_for(manager)
    selected = TimelineIntervalSelection(TimelineInterval(0, 1), selection_id="test-range")
    binding.get_timeline_selection_snapshot = lambda: TimelineSelectionSnapshot((selected,), selected)
    runtime = AIAgentRuntime(
        settings_manager=_Settings(
            {
                "ai_agent.enabled": True,
            }
        )
    )
    runtime.attach("screen_capture_widget", binding)
    request = AgentChatRequest("capture-turn", "capture-session", "Покажи состояние capture.")
    context = AgentContextSnapshot(source="selector", competence="canvas")

    session = runtime.create_tool_session(request, context)
    assert session is not None
    assert any(item["name"] == "agent.use_competence" for item in session.catalog)
    switched = session.invoke("agent.use_competence", {"competence": "capture"})
    assert switched.payload["status"] == "applied"

    state = session.invoke("capture.explain_state", {})
    summary = session.invoke("capture.summarize_timeline_selection", {})
    assert state.payload["status"] == "applied"
    assert state.payload["output"]["capture_state"]["frame_count"] == 2
    assert summary.payload["status"] == "applied"
    selection = summary.payload["output"]["selection_summary"]
    assert selection["selected_frame_count"] == 2
    assert selection["committed_ranges"][0]["start_frame"] == 0
    assert selection["committed_ranges"][0]["end_frame"] == 1
    serialized = json.dumps(state.payload["output"]).lower()
    assert all(token not in serialized for token in ("rgba", "pixel_data", "base64"))


def test_disabled_capture_competence_cannot_be_loaded_from_selector_session(qtbot):
    manager = FrameManager()
    binding = binding_for(manager)
    runtime = AIAgentRuntime(
        settings_manager=_Settings(
            {
                "ai_agent.enabled": True,
                "ai_agent.competencies.capture.enabled": False,
            }
        )
    )
    runtime.attach("screen_capture_widget", binding)
    request = AgentChatRequest("disabled-turn", "disabled-session", "Состояние capture")
    context = AgentContextSnapshot(source="selector", competence="canvas")

    session = runtime.create_tool_session(request, context)
    assert session is not None
    assert not any(item["name"] == "capture.explain_state" for item in session.catalog)
    result = session.invoke("agent.use_competence", {"competence": "capture"})
    assert result.payload["status"] == "blocked"
    assert result.payload["error_code"] == "agent.competence_disabled"
