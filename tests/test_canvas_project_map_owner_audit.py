"""Owners around the project map: the agent's mark, the robot beside the pointer, the history position."""

from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF

from ai_agent import activity
from ai_agent.action_registry import AgentActionRegistry
from ai_agent.action_router import AgentActionRouter
from ai_agent.contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_canvas_project_map_frame_entry import _settle, _wheel_out_to_map, frames_on_map  # noqa: F401
from tests.test_image_edit_agent import _window


class _Adapter:
    """Reports whether the agent's mark was up while the action ran."""

    def __init__(self):
        self.marked = []

    def apply(self, request, spec):
        self.marked.append(activity._depth > 0)
        return ActionResult(kind=spec.kind, competence=spec.competence, status=ActionStatus.APPLIED)


def test_an_action_that_only_reads_leaves_no_agent_mark(monkeypatch):
    """An agent that reads the state every couple of seconds must not claim the user's views.

    With "count images opened by the agent" switched off, every frame the user opened
    inside the mark's afterglow dropped out of the order of the map's stacks.
    """
    registry = AgentActionRegistry()
    registry.register(ActionSpec(kind="probe.read", competence="probe", title="Read",
                                 can_apply_directly=True))
    registry.register(ActionSpec(kind="probe.show", competence="probe", title="Show",
                                 risk_level=ActionRiskLevel.LOW, can_apply_directly=True))
    adapter = _Adapter()
    router = AgentActionRouter(registry=registry, adapters={"probe": adapter})
    monkeypatch.setattr(activity, "_last_end", float("-inf"))

    assert router.apply(ActionRequest("probe.read")).status == ActionStatus.APPLIED
    assert adapter.marked == [False] and not activity.is_agent_acting()

    assert router.apply(ActionRequest("probe.show")).status == ActionStatus.APPLIED
    assert adapter.marked == [False, True] and activity.is_agent_acting()


def test_companion_follows_the_pointer_to_the_bottom_edge_and_keeps_few_receipts(qtbot, monkeypatch, tmp_path):
    """The feet stand below the robot's anchor.

    A destination with the feet outside the pane is refused after the flight in progress
    was cancelled, so the robot halted in mid-air while the pointer was near the bottom
    edge. Every command also left a receipt in a list nobody trimmed.
    """
    from screen_selector.selector.ui.canvas import companion as module

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1200, 800)
        window.show()
        qtbot.waitExposed(window)
        companion = window.canvas_companion
        pointer = {"at": QPoint()}
        monkeypatch.setattr(module, "QCursor", SimpleNamespace(pos=lambda: pointer["at"]))
        companion.button.click()
        companion._timer.stop()  # the test takes the follow steps itself
        actor = companion.actor
        host = actor.parentWidget()
        relocate, accepted = actor.relocate_to, []
        monkeypatch.setattr(actor, "relocate_to",
                            lambda *args, **kwargs: accepted.append(relocate(*args, **kwargs)))

        for step in range(90):
            x = 220 + (step % 2) * 420  # far enough apart for a new flight every time
            pointer["at"] = host.mapToGlobal(QPoint(x, host.height() - 3))
            companion._follow()

        assert len(accepted) == 90 and all(accepted)
        assert len(actor.records) <= module._RECEIPTS
        companion.button.click()
    finally:
        window._closing_for_update = True
        window.close()


def test_fit_ends_the_overview_also_when_the_image_is_already_fitted(frames_on_map, qtbot):  # noqa: F811
    """A repeated Fit changes neither the zoom nor the place of the image.

    The overview ends only on a change of those (a new image or the pixel grid publish the
    same state and must not end it), so the map also hears the command itself.
    """
    window, layer, _ = frames_on_map
    window.fit_zoom()
    _settle(qtbot, layer)
    view = window.canvas_controller.primary_view
    place = (view.scale_factor, view.pos())
    layer._toggle_overview(True)   # the "Обзор карты" button: the image keeps its zoom under the map
    qtbot.waitUntil(lambda: layer._free and not layer._moving(), timeout=10000)
    assert (view.scale_factor, view.pos()) == place

    window.set_pixel_grid_enabled(True)   # publishes the view state, is no camera command
    qtbot.wait(50)
    assert layer._free

    window.fit_zoom()

    assert not layer._free
    assert (view.scale_factor, view.pos()) == place


def test_another_layout_brings_the_whole_graph_back_into_the_overview(frames_on_map, qtbot):  # noqa: F811
    window, layer, frames = frames_on_map
    _wheel_out_to_map(qtbot, window, layer)
    _settle(qtbot, layer)
    layer._fly(layer._centre + QPointF(40.0, 0.0), layer._scale)   # the camera has left the graph
    qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)

    def frames_in_view():
        rects = [rect for ref, rect in zip(layer._refs, layer._geometry()[0])
                 if rect is not None and ref.kind == "frame"]
        return bool(rects) and all(layer.rect().contains(rect.toRect()) for rect in rects)

    assert not frames_in_view()

    layer.set_appearance(replace(layer.appearance, strategy="radial"))

    qtbot.waitUntil(lambda: not layer._fit_pending and not layer._moving(), timeout=10000)
    assert frames_in_view()


def test_playback_gives_the_overview_back_to_canvas_and_a_single_step_does_not(frames_on_map, qtbot, monkeypatch):  # noqa: F811
    """Playback is watched on Canvas; a map rebuilt for every frame would starve it."""
    window, layer, frames = frames_on_map
    owner, capture = layer.owner, window.screen_capture_widget
    _wheel_out_to_map(qtbot, window, layer)

    capture.go_to_frame(0)   # one step along the timeline
    qtbot.waitUntil(lambda: owner.current == frames[0], timeout=10000)
    qtbot.wait(100)
    assert layer._free

    monkeypatch.setattr(layer, "_playing", lambda: True)
    capture.go_to_frame(1)
    qtbot.waitUntil(lambda: owner.current == frames[1], timeout=10000)

    qtbot.waitUntil(lambda: not layer._free, timeout=3000)
