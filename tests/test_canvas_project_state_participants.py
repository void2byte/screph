from __future__ import annotations

from types import SimpleNamespace

import pytest

from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.canvas_project_participants import (
    CanvasProjectParticipantError,
    install_canvas_project_participant_registry,
)
from screen_selector.selector.application.undo.canvas_project_state import (
    CANVAS_LAYER_PARTICIPANT_ID,
    FRAME_BOUND_INDEX_PARTICIPANT_ID,
    PARTICIPANT_MANIFEST_KEY,
    PARTICIPANT_STATES_KEY,
    capture_canvas_project_state,
    restore_canvas_project_state,
)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.graph import GraphManager


def _canvas():
    graph_manager = GraphManager()
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        feature_matches_cache={},
        markup_groups_cache={},
        edges_map=graph_manager.edge_objects,
        hidden_element_ids=set(),
        hidden_feature_ids=set(),
        hidden_edge_ids=set(),
        locked_canvas_objects=set(),
        tree_modules_registry=[],
        feature_operation_history=[],
        selected_feature_id=None,
        selected_feature_match_id=None,
        selected_edge_id=None,
        update_count=0,
    )

    def update_view() -> None:
        canvas.update_count += 1

    canvas.update_view = update_view
    install_canvas_project_participant_registry(canvas)
    return canvas


def _register_state(registry, participant_id: str, state: dict[str, object]):
    owner = object()

    def capture():
        return dict(state)

    def restore(payload):
        state.clear()
        state.update(dict(payload or {}))

    registry.register(
        participant_id,
        capture=capture,
        restore=restore,
        owner=owner,
    )
    return owner


def test_registered_participants_are_manifested_and_restored_atomically() -> None:
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    layers = {"visible": True}
    frame_index = {"capture_count": 2}
    _register_state(registry, CANVAS_LAYER_PARTICIPANT_ID, layers)
    _register_state(registry, FRAME_BOUND_INDEX_PARTICIPANT_ID, frame_index)
    snapshot = capture_canvas_project_state(canvas)

    assert snapshot[PARTICIPANT_MANIFEST_KEY] == (
        CANVAS_LAYER_PARTICIPANT_ID,
        FRAME_BOUND_INDEX_PARTICIPANT_ID,
    )
    assert snapshot[PARTICIPANT_STATES_KEY] == {
        CANVAS_LAYER_PARTICIPANT_ID: {"visible": True},
        FRAME_BOUND_INDEX_PARTICIPANT_ID: {"capture_count": 2},
    }
    assert snapshot["canvas_layer_state"] is snapshot[PARTICIPANT_STATES_KEY][
        CANVAS_LAYER_PARTICIPANT_ID
    ]
    assert snapshot["frame_bound_index"] is snapshot[PARTICIPANT_STATES_KEY][
        FRAME_BOUND_INDEX_PARTICIPANT_ID
    ]

    layers["visible"] = False
    frame_index["capture_count"] = 9
    restore_canvas_project_state(canvas, snapshot)

    assert layers == {"visible": True}
    assert frame_index == {"capture_count": 2}


def test_after_capture_failure_rolls_back_every_registered_participant() -> None:
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    state = {"value": "before"}
    captures = 0
    owner = object()

    def capture():
        nonlocal captures
        captures += 1
        if captures == 2:
            raise RuntimeError("participant after-capture failed")
        return dict(state)

    def restore(payload):
        state.clear()
        state.update(dict(payload or {}))

    registry.register("mandatory", capture=capture, restore=restore, owner=owner)
    service = ProjectUndoService(project_generation=4)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def mutate() -> None:
        canvas.elements_cache["new"] = {"name": "new"}
        state["value"] = "after"

    boundary = gateway.begin_checkpoint()
    mutate()
    with pytest.raises(
        CanvasProjectParticipantError,
        match="checkpoint capture failed",
    ):
        gateway.record_checkpoint_applied(boundary, label="Bulk mutation")

    assert canvas.elements_cache == {}
    assert state == {"value": "before"}
    assert service.stack.count() == 0


def test_participant_restore_failure_keeps_undo_at_committed_after_state() -> None:
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    first = {"value": "before-first"}
    second = {"value": "before-second"}
    _register_state(registry, "first", first)
    second_owner = object()
    fail_restore = {"armed": False}

    def capture_second():
        return dict(second)

    def restore_second(payload):
        second.clear()
        second.update(dict(payload or {}))
        if fail_restore["armed"] and second["value"] == "before-second":
            fail_restore["armed"] = False
            raise RuntimeError("second participant failed")

    registry.register(
        "second",
        capture=capture_second,
        restore=restore_second,
        owner=second_owner,
    )
    service = ProjectUndoService(project_generation=5)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def mutate() -> None:
        canvas.elements_cache["committed"] = {"name": "committed"}
        first["value"] = "after-first"
        second["value"] = "after-second"

    assert gateway.run(mutate, label="Bulk mutation")
    fail_restore["armed"] = True

    result = service.undo()

    assert not result.ok
    assert canvas.elements_cache == {"committed": {"name": "committed"}}
    assert first == {"value": "after-first"}
    assert second == {"value": "after-second"}
    assert service.stack.count() == 1


def test_manifest_mismatch_rejects_restore_without_changing_current_state() -> None:
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    first = {"value": "snapshot"}
    first_owner = _register_state(registry, "first", first)
    snapshot = capture_canvas_project_state(canvas)
    canvas.elements_cache["current"] = {"name": "current"}
    first["value"] = "current"
    registry.unregister("first", owner=first_owner)

    with pytest.raises(CanvasProjectParticipantError, match="manifest mismatch"):
        restore_canvas_project_state(canvas, snapshot)

    assert canvas.elements_cache == {"current": {"name": "current"}}
    assert first == {"value": "current"}


@pytest.mark.parametrize("fail_rollback", [False, True])
def test_participant_cannot_rewrite_its_expected_restore_payload(fail_rollback):
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    state = {"value": "current"}
    def restore(payload):
        if payload["value"] == "target" or fail_rollback:
            payload["value"] = "wrong"
        state.update(payload)
    registry.register("mutator", capture=lambda: dict(state), restore=restore, owner=object())
    target = {"mutator": {"value": "target"}}
    with pytest.raises(CanvasProjectParticipantError) as caught:
        registry.restore_all(target, participant_ids=("mutator",))
    assert target == {"mutator": {"value": "target"}}
    assert caught.value.rollback_errors == (("mutator",) if fail_rollback else ())
    assert state == {"value": "wrong" if fail_rollback else "current"}


def test_restore_postcondition_rejects_a_participant_that_lies_about_apply() -> None:
    canvas = _canvas()
    registry = canvas.canvas_project_state_participants
    state = {"value": "before"}
    owner = object()
    registry.register(
        "liar",
        capture=lambda: dict(state),
        restore=lambda _payload: None,
        owner=owner,
    )
    snapshot = capture_canvas_project_state(canvas)
    canvas.elements_cache["current"] = {"name": "current"}
    state["value"] = "after"

    with pytest.raises(CanvasProjectParticipantError, match="restore failed"):
        restore_canvas_project_state(canvas, snapshot)

    assert canvas.elements_cache == {"current": {"name": "current"}}
    assert state == {"value": "after"}
