"""Reviewed geometry uses canonical creation, source guards and one Undo entry."""

from dataclasses import replace
from copy import deepcopy
import json

import pytest
from PySide6.QtCore import Qt

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.ui.region_review import AgentRegionReviewDialog
from llm.core.contracts import LLMInvokeResponse
from tests.test_ai_agent_element_commands import _choice
from tests.test_ai_agent_request_execution import provider as provider_fixture
from tests.test_ai_agent_task_lifecycle import window_for
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.creation_tools import learning_handoff_route_from_properties
from screen_selector.selector.domain.selection_area import is_selection_area
from tests.test_ai_agent_canvas_frames import commands as commands_fixture, frame_owner as frame_owner_fixture, _request, _source


commands = commands_fixture
frame_owner = frame_owner_fixture
provider = provider_fixture


def _regions():
    return [
        {"name": "cat", "class_label": "cat", "purpose": "dataset_area", "shape": "rect", "markup_type": "OBJECT", "box": [0, 0, 3, 2]},
        {"name": "dog", "class_label": "dog", "purpose": "element", "shape": "ellipse", "markup_type": "OBJECT", "box": [3, 0, 3, 3]},
        {"name": "group", "purpose": "selection_area", "shape": "polygon", "markup_type": "REGION", "points": [[0, 3], [4, 3], [2, 5]]},
    ]


def _prepare(commands):
    frame = commands.runtime.capture_canvas_frame()
    request = _request(commands, frame)
    session = commands.runtime.create_tool_session(request, commands.context)
    described = session.invoke("canvas.describe_region_tools", {})
    assert described.payload["status"] == "applied"
    assert described.payload["output"]["markup_catalog"]["types"]
    output = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": _regions()})
    assert output.payload["status"] == "preview", dict(output.payload["output"])
    proposal, = output.proposed_actions
    return frame, session, ActionRequest(kind=proposal["kind"], input_payload=proposal["input_payload"],
        context=commands.context, request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True)


def test_regions_have_exact_shapes_purposes_and_one_undo(commands, frame_owner):
    before = set(commands.canvas.elements_cache)
    frame, session, action = _prepare(commands)
    assert set(commands.canvas.elements_cache) == before
    result = commands.runtime.apply_action(action)
    assert result.status == ActionStatus.APPLIED, result
    ids = result.output_payload["created_ids"]
    assert len(ids) == 3 and commands.history.stack.count() == 1
    elements = [commands.canvas.elements_cache[i] for i in ids]
    assert [e.geometry_v1.kind.value for e in elements] == ["rect", "ellipse", "polygon"]
    assert learning_handoff_route_from_properties(elements[0].properties) == "dataset_direct"
    assert elements[0].properties["agent_region"]["class_label"] == "cat"
    assert elements[0].properties["agent_region"]["image_id"] == frame.image_id
    assert is_selection_area(elements[2])
    assert not result.output_payload["dataset_imported"]
    assert commands.history.undo().ok
    assert set(commands.canvas.elements_cache) == before
    assert commands.history.redo().ok
    assert set(ids).issubset(commands.canvas.elements_cache)
    assert commands.runtime.apply_action(action).status == ActionStatus.BLOCKED
    session.cancel()


def test_regions_go_to_the_frame_the_agent_was_given_whatever_is_shown_now(commands, frame_owner):
    canvas = commands.canvas
    origin, token = source_properties(canvas), canvas.geometry_source_revision_token()
    assert origin["geometry_source_frame_ref"] == "timeline-frame-1"

    def look_at_another_frame():
        frame_owner.source = _source(red=20, frame_ref="timeline-frame-2")
        frame_owner.source_revision += 1
        canvas.set_image_source(frame_owner.source)
        assert canvas.geometry_source_revision_token() != token

    def apply(output):
        proposal, = output.proposed_actions
        result = commands.runtime.apply_action(ActionRequest(
            kind=proposal["kind"], input_payload=proposal["input_payload"], context=commands.context,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True))
        assert result.status == ActionStatus.APPLIED, result
        for element in (canvas.elements_cache[i] for i in result.output_payload["created_ids"]):
            assert element.geometry_v1.source_revision == token
            assert {key: element.properties[key] for key in origin} == origin

    frame = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    session.invoke("canvas.describe_region_tools", {})
    waits = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": _regions()})
    look_at_another_frame()
    apply(waits)  # offered before the person has left the frame
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    session.invoke("canvas.describe_region_tools", {})
    apply(session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": _regions()}))  # and after
    session.cancel()


@pytest.mark.parametrize("change", ["revision", "arguments", "policy", "cancel"])
def test_region_preview_fails_closed_without_mutation(commands, frame_owner, change):
    _, session, action = _prepare(commands)
    before = set(commands.canvas.elements_cache)
    if change == "revision":
        commands.canvas.elements_cache["2"].name = "changed"
    elif change == "arguments":
        payload = deepcopy(action.input_payload)
        payload["regions"][0]["box"][2] = 4
        action = replace(action, input_payload=payload)
    elif change == "policy":
        commands.settings.values["ai_agent.context.allow_images"] = False
    else:
        session.cancel()
    result = commands.runtime.apply_action(action)
    assert result.status == ActionStatus.BLOCKED, result
    assert set(commands.canvas.elements_cache) == before and commands.history.stack.count() == 0


def test_region_postcondition_failure_rolls_back_whole_batch(commands, frame_owner, monkeypatch):
    _, _, action = _prepare(commands)
    before = set(commands.canvas.elements_cache)
    create = commands.canvas.create_element

    def corrupted(element, **kwargs):
        result = create(element, **kwargs)
        if element.name == "dog":
            element.name = "wrong class"
        return result

    monkeypatch.setattr(commands.canvas, "create_element", corrupted)
    result = commands.runtime.apply_action(action)
    assert result.status == ActionStatus.BLOCKED, result
    assert set(commands.canvas.elements_cache) == before and commands.history.stack.count() == 0


@pytest.mark.parametrize("row", [
    {"name": "bad", "purpose": "dataset_area", "shape": "rect", "box": [-1, 0, 2, 2]},
    {"name": "bad", "purpose": "dataset_area", "shape": "rect", "box": [0, 0, 10, 2]},
    {"name": "bad", "purpose": "element", "shape": "polygon", "points": [[0, 0], [4, 4], [4, 0], [0, 4]]},
    {"name": "bad", "purpose": "dataset_area", "shape": "rect", "box": [0, 0, 2, 2], "markup_type": "nonexistent"},
])
def test_invalid_geometry_or_type_never_creates_preview(commands, frame_owner, row):
    row = {"markup_type": "OBJECT", **row}
    frame = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    session.invoke("canvas.describe_region_tools", {})
    output = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": [row]})
    assert output.payload["status"] == "blocked" and not output.proposed_actions
    assert commands.history.stack.count() == 0


@pytest.mark.parametrize("markup_type", ["REGION", None])
def test_markup_type_outside_the_mode_catalog_names_catalog_and_switch_route(commands, frame_owner, markup_type):
    # Industrial mode has no REGION type.
    commands.canvas.main_window_logic.active_markup_catalog_id = "industrial"
    frame = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    described = session.invoke("canvas.describe_region_tools", {}).payload["output"]
    assert described["markup_catalog"]["catalog_id"] == "industrial"
    assert "application.set_program_mode" in described["program_mode"]["switch"]
    row = {"name": "hud", "purpose": "element", "shape": "rect", "box": [0, 0, 3, 2]}
    if markup_type:
        row["markup_type"] = markup_type
    output = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": [row]})
    payload = output.payload
    assert payload["status"] == "blocked" and not output.proposed_actions
    assert payload["error_code"] == "agent.canvas.regions_unavailable"
    details = payload["output"]
    assert details["markup_catalog_id"] == "industrial" and "PART" in details["markup_type_ids"]
    assert "REGION" not in details["markup_type_ids"]
    assert "application.set_program_mode" in details["next"]
    assert "industrial" in payload["message"]
    assert commands.history.stack.count() == 0


def test_region_description_is_kept_and_markup_type_is_optional(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, frame), commands.context)
    session.invoke("canvas.describe_region_tools", {})
    rows = [
        {"name": "save", "purpose": "element", "shape": "rect", "box": [0, 0, 3, 2],
         "description": "Save button of the dialog"},
        {"name": "area", "purpose": "selection_area", "shape": "rect", "box": [3, 0, 3, 3]},
    ]
    output = session.invoke("canvas.create_regions", {"image_id": frame.image_id, "regions": rows})
    assert output.payload["status"] == "preview", dict(output.payload["output"])
    proposal, = output.proposed_actions
    result = commands.runtime.apply_action(ActionRequest(
        kind=proposal["kind"], input_payload=proposal["input_payload"], context=commands.context,
        request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True))
    assert result.status == ActionStatus.APPLIED, result
    save, area = (commands.canvas.elements_cache[i] for i in result.output_payload["created_ids"])
    assert save.type_id == "REGION"
    assert save.description_human == "Save button of the dialog"
    assert is_selection_area(area)
    session.cancel()


def test_region_tools_require_current_task_image_and_catalog_read(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()
    unpictured = commands.runtime.create_tool_session(commands.request, commands.context)
    assert "canvas.create_regions" not in {item["name"] for item in unpictured.catalog}
    request = _request(commands, frame)
    session = commands.runtime.create_tool_session(request, commands.context)
    args = {"image_id": frame.image_id, "regions": _regions()}
    assert session.invoke("canvas.create_regions", args).payload["error_code"] == "agent.region_tools_read_required"
    session.invoke("canvas.describe_region_tools", {})
    other = commands.runtime.capture_canvas_frame()
    assert session.invoke("canvas.create_regions", {**args, "image_id": other.image_id}).payload["error_code"] == "agent.image_not_from_this_turn"
    commands.canvas.elements_cache["2"].name = "changed during planning"
    assert session.invoke("canvas.create_regions", args).payload["error_code"] == "agent.canvas.turn_stale"


def test_provider_proposes_regions_and_card_opens_exact_pixel_review(
    commands, frame_owner, provider, tmp_path, qtbot, monkeypatch,
):
    window = window_for(commands, tmp_path, qtbot)
    window.views.frame_attachment.capture()
    frame = window.views.frame_attachment.frame
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda _: True)
    calls = []

    def invoke(call):
        calls.append(call)
        text = _choice("canvas.describe_region_tools", {}) if len(calls) == 1 else _choice(
            "canvas.create_regions", {"image_id": frame.image_id, "regions": _regions()})
        assert json.loads(call.user_prompt)["task_context"]["delivered_images"]["items"][0]["id"] == frame.image_id
        return LLMInvokeResponse(text, "p", "m")

    provider[0].invoke = invoke
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text("Найди кошку и собаку, создай рамки")
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=10000)
    assert window._task_state.phase == "awaiting_confirmation", window.store.load_messages(limit=1)
    card = next(card for card in window.views.actions_list._cards if card.record().get("action_kind") == "canvas.create_regions")
    assert not card.inspect_btn.isHidden()
    qtbot.mouseClick(card.inspect_btn, Qt.MouseButton.LeftButton)
    dialog = window._region_review
    assert isinstance(dialog, AgentRegionReviewDialog) and not dialog.isModal()
    assert dialog.names.count() == 3
    assert dialog.names.width() >= 180
    assert "3 × 2" in dialog.names.item(0).text()
    assert len(dialog.scene.items()) == 7
    assert commands.history.stack.count() == 0
    # Task termination also closes the local pixel preview.
    window.stop_task()
    assert window._region_review is None and not window._task_state.request.transient_images
    window.close()
