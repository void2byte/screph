from __future__ import annotations

from types import MethodType, SimpleNamespace

import pytest

from screen_selector.selector.domain.models import Edge, EdgeEndpoint
from screen_selector.selector.domain.selection_subject import (
    SelectionSubjectKind,
)
from screen_selector.selector.ui.canvas.controller import (CanvasController)


class _Signal:
    def __init__(self) -> None:
        self.payloads: list[object] = []

    def emit(self, payload: object = None) -> None:
        self.payloads.append(payload)


def _controller_with_object_state():
    controller = SimpleNamespace(
        elements_cache={"element-b": object(), "element-a": object()},
        features_cache={"feature-b": object(), "feature-a": object()},
        edges_map={
            "edge-b": Edge(
                EdgeEndpoint.feature("feature-a"),
                EdgeEndpoint.feature("feature-b"),
                id="edge-b",
            ),
            "edge-a": Edge(
                EdgeEndpoint.element("element-a"),
                EdgeEndpoint.element("element-b"),
                id="edge-a",
            ),
        },
        hidden_element_ids={"element-b"},
        hidden_feature_ids={"feature-a"},
        hidden_edge_ids={"edge-b"},
        last_roi_element_id="element-a",
        locked_canvas_objects={
            (SelectionSubjectKind.FEATURE, "feature-b"),
            (SelectionSubjectKind.EDGE, "edge-a"),
            (SelectionSubjectKind.ELEMENT, "element-b"),
        },
        canvas_object_state_changed=_Signal(),
        update_calls=0,
    )
    controller.update_view = lambda: setattr(
        controller,
        "update_calls",
        controller.update_calls + 1,
    )
    for name in (
        "_prune_hidden_element_ids",
        "_prune_canvas_object_state",
        "is_object_locked",
        "require_objects_unlocked",
        "require_group_member_delete_allowed",
        "require_element_delete_unlocked",
        "project_canvas_object_state",
        "restore_project_canvas_object_state",
        "remember_roi_element",
    ):
        setattr(
            controller,
            name,
            MethodType(getattr(CanvasController, name), controller),
        )
    controller.markup_groups_cache = {}
    return controller


def test_element_delete_guard_includes_locked_incident_edges_and_neighbors():
    controller = _controller_with_object_state()
    controller.elements_cache["element-a"] = SimpleNamespace(
        parent_id="element-b",
        children_ids=[],
    )
    controller.edges_map["edge-a"] = SimpleNamespace(
        source=EdgeEndpoint.element("element-a"),
        target=EdgeEndpoint.element("element-b"),
    )

    assert controller.require_element_delete_unlocked("element-a") is False

    controller.locked_canvas_objects.clear()

    assert controller.require_element_delete_unlocked("element-a") is True


def test_looking_at_another_object_does_not_change_the_project():
    controller = _controller_with_object_state()
    controller.hidden_element_ids.clear()
    recovery, dirty = [], []
    controller.data_manager = SimpleNamespace(
        schedule_focus_auto_save=lambda: recovery.append(True))
    controller.main_window_logic = SimpleNamespace(mark_dirty=lambda: dirty.append(True))

    assert controller.remember_roi_element("element-b")
    assert controller.last_roi_element_id == "element-b"
    assert recovery == [True]  # after a crash the user returns to the same object
    assert dirty == []
    assert not controller.remember_roi_element("element-b")


def _valid_payload() -> dict[str, object]:
    return {
        "hidden_ids": {
            "element": ["element-a"],
            "feature": ["feature-b"],
            "edge": ["edge-a"],
        },
        "locked_objects": [
            {"kind": "element", "id": "element-a"},
            {"kind": "feature", "id": "feature-a"},
            {"kind": "edge", "id": "edge-b"},
        ],
        "last_roi_element_id": "element-b",
    }


def _runtime_state(
    controller,
) -> tuple[set[str], set[str], set[str], set[tuple], str | None]:
    return (
        set(controller.hidden_element_ids),
        set(controller.hidden_feature_ids),
        set(controller.hidden_edge_ids),
        set(controller.locked_canvas_objects),
        controller.last_roi_element_id,
    )


def test_project_canvas_object_state_is_deterministic_and_canonical():
    controller = _controller_with_object_state()

    expected = {
        "hidden_ids": {
            "element": ["element-b"],
            "feature": ["feature-a"],
            "edge": ["edge-b"],
        },
        "locked_objects": [
            {"kind": "edge", "id": "edge-a"},
            {"kind": "element", "id": "element-b"},
            {"kind": "feature", "id": "feature-b"},
        ],
        "last_roi_element_id": "element-a",
    }

    assert controller.project_canvas_object_state() == expected
    assert controller.project_canvas_object_state() == expected


def test_restore_project_canvas_object_state_replaces_runtime_state():
    controller = _controller_with_object_state()

    controller.restore_project_canvas_object_state(_valid_payload())

    assert controller.hidden_element_ids == {"element-a"}
    assert controller.hidden_feature_ids == {"feature-b"}
    assert controller.hidden_edge_ids == {"edge-a"}
    assert controller.locked_canvas_objects == {
        (SelectionSubjectKind.ELEMENT, "element-a"),
        (SelectionSubjectKind.FEATURE, "feature-a"),
        (SelectionSubjectKind.EDGE, "edge-b"),
    }
    assert controller.last_roi_element_id == "element-b"
    assert controller.update_calls == 1
    assert len(controller.canvas_object_state_changed.payloads) == 1


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"hidden_ids": {}, "locked_objects": []},
        {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": "edge-a",
            },
            "locked_objects": [],
        },
        {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": [],
            },
            "locked_objects": [{"kind": "element"}],
        },
        {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": [],
            },
            "locked_objects": [],
            "last_roi_element_id": "missing-element",
        },
    ],
)
def test_restore_rejects_malformed_payload_atomically(payload):
    controller = _controller_with_object_state()
    before = _runtime_state(controller)

    with pytest.raises(ValueError):
        controller.restore_project_canvas_object_state(payload)

    assert _runtime_state(controller) == before
    assert controller.update_calls == 0
    assert controller.canvas_object_state_changed.payloads == []


@pytest.mark.parametrize(
    "path, unknown_value",
    [
        (("hidden_ids", "element"), "missing-element"),
        (("hidden_ids", "feature"), "missing-feature"),
        (("hidden_ids", "edge"), "missing-edge"),
        (("locked_objects",), {"kind": "measurement", "id": "line-1"}),
        (("locked_objects",), {"kind": "element", "id": "missing-element"}),
    ],
)
def test_restore_rejects_unknown_objects_atomically(
    path,
    unknown_value,
):
    controller = _controller_with_object_state()
    payload = _valid_payload()
    if path[0] == "locked_objects":
        payload["locked_objects"] = [unknown_value]
    else:
        hidden_ids = payload["hidden_ids"]
        hidden_ids[path[1]] = [unknown_value]
    before = _runtime_state(controller)

    with pytest.raises(ValueError):
        controller.restore_project_canvas_object_state(payload)

    assert _runtime_state(controller) == before
    assert controller.update_calls == 0
    assert controller.canvas_object_state_changed.payloads == []
