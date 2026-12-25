from __future__ import annotations

from types import SimpleNamespace

import pytest

from screen_selector.selector.application.canvas.composition import (CanvasSubsystemFactory, CanvasSubsystemStartupError)
from screen_selector.selector.application.undo.canvas_project_state import (
    CANVAS_LAYER_PARTICIPANT_ID,
)


class _Signal:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)


class _ProjectionHub:
    def __init__(self) -> None:
        self.registrations = []
        self.unregistered = []

    def register_pane(self, pane_id, view, **options) -> None:
        self.registrations.append((pane_id, view, options))

    def unregister_pane(self, pane_id) -> None:
        self.unregistered.append(pane_id)


class _Workspace:
    def __init__(self) -> None:
        self.fit_all_requested = _Signal()
        self.reset_requested = _Signal()
        self.pane_factory = None
        self.attach = None
        self.detach = None

    def set_pane_factory(self, factory) -> None:
        self.pane_factory = factory

    def set_pane_lifecycle(self, *, attach, detach) -> None:
        self.attach = attach
        self.detach = detach


def _composition(*, fail_step: str = ""):
    order = []
    objects = {}

    def component(name, **members):
        def create(**ports):
            order.append(name)
            if fail_step == name:
                raise RuntimeError(f"{name} unavailable")
            value = SimpleNamespace(ports=ports, **members)
            objects[name] = value
            return value

        return create

    viewport = component("viewport_links", fit_all=lambda: None)
    presentation = component(
        "presentations",
        frame=lambda _presentation_id: None,
        reset_to_source=lambda: SimpleNamespace(ok=True, issues=()),
    )
    pixel_sources = component("pixel_sources")
    active_view = component("active_view")
    interaction_session = component("interaction_session")
    interaction_router = component("interaction_router")
    layer_signal = _Signal()
    layer_state = {"value": {"layers": []}}
    layers = component(
        "layers",
        project_state_changed=layer_signal,
        project_state=lambda: dict(layer_state["value"]),
        restore_project_state=lambda payload: layer_state.update(
            value=dict(payload or {})
        ),
    )
    factory = CanvasSubsystemFactory(
        viewport_links_factory=viewport,
        presentation_factory=presentation,
        pixel_source_factory=pixel_sources,
        active_binding_factory=active_view,
        interaction_session_factory=interaction_session,
        interaction_router_factory=interaction_router,
        layer_controller_factory=layers,
    )
    hub = _ProjectionHub()
    controller = SimpleNamespace(
        projection_hub=hub,
        image_source=None,
        source_revision=4,
        context_revision=7,
        mark_canvas_layer_state_changed=lambda _state: None,
    )
    workspace = _Workspace()
    primary = SimpleNamespace(
        pane_id="primary",
        canvas_view=object(),
        read_only=False,
    )
    ports = {
        "host": SimpleNamespace(),
        "canvas_controller": controller,
        "workspace": workspace,
        "primary_pane": primary,
        "pane_factory": lambda pane_id, label: (pane_id, label),
        "view_transform": object(),
        "parent": None,
    }
    return factory, ports, order, objects, hub, workspace, controller


def test_factory_wires_required_canvas_subsystem_in_one_explicit_order() -> None:
    factory, ports, order, objects, hub, workspace, controller = _composition()

    subsystem = factory.create(**ports)

    assert order == [
        "viewport_links",
        "presentations",
        "pixel_sources",
        "active_view",
        "interaction_session",
        "interaction_router",
        "layers",
    ]
    assert subsystem.projection_hub is hub
    assert controller.canvas_layer_controller is subsystem.layer_controller
    assert controller.canvas_project_state_participants.participant_ids == (
        CANVAS_LAYER_PARTICIPANT_ID,
    )
    assert workspace.pane_factory is ports["pane_factory"]
    assert workspace.fit_all_requested.callbacks == [subsystem.viewport_links.fit_all]
    assert len(workspace.reset_requested.callbacks) == 1
    workspace.reset_requested.callbacks[0]()
    assert objects["active_view"].ports["presentation_controller"] is (
        subsystem.presentation_controller
    )
    assert objects["interaction_router"].ports["interaction_session"] is (
        subsystem.interaction_session
    )
    assert hub.registrations[0][0] == "primary"

    replica = SimpleNamespace(
        pane_id="view_b",
        canvas_view=object(),
        read_only=True,
    )
    workspace.attach(replica)
    assert hub.registrations[-1] == (
        "view_b",
        replica.canvas_view,
        {
            "visibility_owner": replica,
            "read_only": True,
            "initialize_hidden": True,
        },
    )


def test_required_wiring_failure_is_typed_and_names_the_failed_step() -> None:
    factory, ports, _order, _objects, _hub, _workspace, _controller = _composition(
        fail_step="layers"
    )

    with pytest.raises(CanvasSubsystemStartupError) as raised:
        factory.create(**ports)

    assert raised.value.step == "layers"
    assert raised.value.code == "canvas_required_wiring_failed.layers"
    assert isinstance(raised.value.__cause__, RuntimeError)


def test_optional_failure_is_retained_as_typed_capability_issue() -> None:
    factory, ports, _order, _objects, _hub, _workspace, _controller = _composition()
    subsystem = factory.create(**ports)

    issue = subsystem.report_capability_failure(
        "image_analysis",
        RuntimeError("plugin runtime missing"),
    )

    assert issue.capability == "image_analysis"
    assert issue.code == "canvas_optional_capability_unavailable"
    assert issue.exception_type == "RuntimeError"
    assert subsystem.capability_issues == (issue,)


def test_reset_result_issue_is_reported_through_host_status_boundary() -> None:
    statuses = []
    issue = SimpleNamespace(
        code="canvas_gesture_finalize_rejected",
        message="Finish the active gesture first.",
        context={"pane_id": "view_b"},
    )
    handler = CanvasSubsystemFactory._reset_handler(
        SimpleNamespace(update_status_bar=statuses.append),
        SimpleNamespace(
            reset_to_source=lambda: SimpleNamespace(
                ok=False,
                issues=(issue,),
            )
        ),
    )

    handler()

    assert statuses == ["Finish the active gesture first."]
