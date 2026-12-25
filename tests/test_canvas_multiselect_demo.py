"""Route contracts and failure evidence; the real GUI run is separate."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from application_test_lab.journeys.canvas_multiselect import (
    CanvasMultiSelectExecution, MultiSelectScene, INITIAL_BOUNDS, fixture_image,
)
from application_test_lab.journeys.canvas_multiselect_content import SCENARIO_ID, INTRO, DESCRIPTIONS


def test_registered_route_defaults_help_and_exact_speech(qapp, tmp_path):
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.help_topics import get_topic
    from application_test_lab.narration import normalized_text, text_key
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution
    parameters = demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID]
    assert parameters["narration_enabled"] and not parameters["show_hints"]
    assert "profile_id" not in parameters
    assert sum(d.scenario_id == SCENARIO_ID for d in DEMONSTRATIONS) == 1
    assert sum(d.scenario_id == SCENARIO_ID for d in scenario_catalog()) == 1
    assert SCENARIO_ID in get_topic("canvas").scenario_ids
    inventory = source_texts()
    for text in (INTRO, *(row[2] for row in DESCRIPTIONS)):
        assert inventory[text_key(text)] == normalized_text(text)
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path), parameters=parameters)
    assert isinstance(execution, CanvasMultiSelectExecution)
    assert execution.journey.__name__ == "canvas_multiselect"
    assert not execution.timer.isActive()
    execution.deleteLater()


def check(_name, _expected, _actual, *, matches=True):
    if not matches:
        raise AssertionError(_name)


def test_history_shortcut_waits_for_activation_before_delivery():
    events = []
    state = {"active": False, "focused": False, "index": 0}
    view = SimpleNamespace(
        setFocus=lambda _reason: events.append("focus-request"),
        hasFocus=lambda: state["focused"],
    )
    selector = SimpleNamespace(
        raise_=lambda: events.append("raise"),
        activateWindow=lambda: events.append("activation-request"),
        isActiveWindow=lambda: state["active"],
    )

    def key(target, key, *, modifiers):
        assert target is view and state["active"] and state["focused"]
        assert key == Qt.Key.Key_Z
        assert modifiers == (Qt.KeyboardModifier.ControlModifier
                             | Qt.KeyboardModifier.ShiftModifier)
        events.append("shortcut")
        yield "key-held"

    demo = object.__new__(MultiSelectScene)
    demo.ex = SimpleNamespace(
        selector=selector,
        scene=SimpleNamespace(view=view, history=SimpleNamespace(
            stack=SimpleNamespace(index=lambda: state["index"]))),
        presentation=SimpleNamespace(key=key),
        wait=lambda predicate, _description, _timeout: predicate,
    )
    flow = demo._history_shortcut(
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, 1)
    activation_ready = next(flow)
    assert not activation_ready() and "shortcut" not in events
    state.update(active=True, focused=True)
    assert activation_ready()
    assert next(flow) == "key-held"
    history_ready = next(flow)
    assert not history_ready()
    state["index"] = 1
    assert history_ready()
    with pytest.raises(StopIteration):
        next(flow)


@pytest.mark.parametrize("defect", ["none", "first", "unselected", "pixels"])
def test_geometry_evidence_rejects_wrong_frame_or_changed_source(defect):
    from application_test_lab.guided_tour.recording import image_digest
    demo = object.__new__(MultiSelectScene)
    positions = list(INITIAL_BOUNDS)
    if defect in {"first", "unselected"}:
        positions[0 if defect == "first" else 2] = (1, 2, 3, 4)
    image = fixture_image()
    demo.source_digest = image_digest(image)
    if defect == "pixels":
        image.fill(Qt.GlobalColor.red)
    demo.canvas = SimpleNamespace(image_source=SimpleNamespace(image=image))
    demo.ex = SimpleNamespace(check=check)
    demo.positions = lambda: tuple(positions)
    if defect == "none":
        demo.verify_positions(INITIAL_BOUNDS)
    else:
        with pytest.raises(AssertionError):
            demo.verify_positions(INITIAL_BOUNDS)


@pytest.mark.parametrize("finish", ["cancel", "error", "success"])
def test_drag_always_releases_mouse_and_stops_animation(finish):
    events = []
    cursor = SimpleNamespace(tracing=True, trace_error="failed trace" if finish == "error" else "")
    def trace(*_args, **_kwargs):
        events.append("trace")
    cursor.trace = trace
    cursor.stop = lambda: events.append("stop")
    cursor.click_pulse = lambda: events.append("pulse")
    scene = SimpleNamespace(press=lambda *p: events.append(("press", p)),
        release=lambda *p: events.append(("release", p)),
        key=lambda k: events.append(("key", k)), move=lambda *p, **kw: None)
    demo = object.__new__(MultiSelectScene)
    demo.ex = SimpleNamespace(scene=scene, cursor=cursor, parameters={"reduced_motion": False},
        presentation=SimpleNamespace(timing=SimpleNamespace(drag=1, before_click=.45, feedback=1.1)),
        settle=lambda seconds: seconds, wait=lambda *_a: "wait")
    def point(*_args):
        yield "point"
    demo.point = point
    flow = demo.drag((10, 20), (30, 40))
    assert next(flow) == "point"
    assert next(flow) == .45
    assert next(flow) == "wait"
    assert events[:2] == [("press", (10, 20)), "trace"]
    if finish == "cancel":
        flow.close()
    elif finish == "error":
        with pytest.raises(RuntimeError, match="failed trace"):
            next(flow)
    else:
        assert next(flow) == 1.1
        with pytest.raises(StopIteration):
            next(flow)
    if finish == "success":
        assert ("release", (30, 40)) in events
        assert not any(isinstance(e, tuple) and e[0] == "key" for e in events)
    else:
        assert events[-3:] == ["stop", ("key", Qt.Key.Key_Escape), ("release", (10, 20))]
    assert "stop" in events


@pytest.mark.parametrize("projected", [set(), {"first", "third"}])
def test_hidden_or_wrong_projected_selection_is_not_success(projected):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    first, second = SelectionSubject.element("first"), SelectionSubject.element("second")
    demo = object.__new__(MultiSelectScene)
    demo.subjects = [first, second]
    demo.canvas = SimpleNamespace(selection_set=(first, second))
    demo.ex = SimpleNamespace(check=check,
        scene=SimpleNamespace(view=SimpleNamespace(multi_selected_element_ids=projected)))
    with pytest.raises(AssertionError, match="Canvas"):
        demo.verify_selection((0, 1))


@pytest.mark.parametrize("owned", [True, False])
def test_cancel_rejects_only_own_pending_geometry_dialog(qtbot, tmp_path, owned):
    from PySide6.QtWidgets import QApplication, QDialog, QWidget
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.registry import create_execution
    owner, foreign = QWidget(), QWidget()
    qtbot.addWidget(owner)
    qtbot.addWidget(foreign)
    dialog = QDialog(owner if owned else foreign)
    dialog.setObjectName("canvasGeometryChangeDialog")
    dialog.setModal(True)
    qtbot.addWidget(dialog)
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path),
        parameters=demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID])
    execution.selector = owner
    execution.advancing = True
    execution._geometry_confirmation_pending = True
    dialog.show()
    qtbot.waitUntil(lambda: QApplication.activeModalWidget() is dialog)
    execution.cancel()
    assert execution.cancel_requested
    assert dialog.isVisible() is not owned
    dialog.reject()
    execution.deleteLater()
