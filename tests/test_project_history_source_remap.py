"""Source publication rebases authored history without weakening its guards."""

import pytest

from screen_selector.selector.application.undo.canvas.gateway import CanvasProjectMutationGateway
from screen_selector.selector.application.undo.project_command import (
    TransitionDirection, TransitionPreparationError,
)
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from test_selector_canvas_project_undo import _Canvas
from test_selector_project_undo_service import _SetValueCommand


OLD, NEW = "a" * 64, "b" * 64


def _properties():
    return {"geometry_source_sha256": OLD, "geometry_source_revision": OLD,
            "geometry_source_ref": "old-source", "evidence": {"sha256": OLD}}


def _remap(subject):
    if not isinstance(subject, (ScreenElement, ImagePrimitiveFeature)):
        return False
    if subject.properties.get("geometry_source_sha256") != OLD:
        return False
    subject.properties.update(geometry_source_sha256=NEW,
                              geometry_source_revision=NEW,
                              geometry_source_ref="project/source.png")
    return True


def _owner():
    canvas = _Canvas()
    canvas.graph_manager = GraphManager()
    canvas.elements_cache = canvas.graph_manager.elements
    canvas.edges_map = canvas.graph_manager.edge_objects
    service = ProjectUndoService(project_generation=1)
    gateway = CanvasProjectMutationGateway(canvas, service)
    return canvas, service, gateway


def _create(canvas, gateway):
    element = ScreenElement(id="1", x1=0, y1=0, x2=10, y2=10,
                            name="created", properties=_properties())
    gateway.run_element_creation(
        element, lambda: canvas.graph_manager.add_element(element), label="Create")
    return element


def _remap_live(canvas):
    for subject in (*canvas.elements_cache.values(), *canvas.features_cache.values()):
        _remap(subject)


def _assert_published(canvas):
    for subject in (*canvas.elements_cache.values(), *canvas.features_cache.values()):
        assert subject.properties["geometry_source_sha256"] == NEW
        assert subject.properties["geometry_source_revision"] == NEW
        assert subject.properties["evidence"] == {"sha256": OLD}


def test_source_remap_preserves_macro_redo_and_all_owned_snapshot_guards():
    canvas, service, gateway = _owner()
    with service.transaction("Create objects"):
        element = _create(canvas, gateway)
        feature = ImagePrimitiveFeature(next(iter(FeatureKind)), id="feature",
                                        owner_element_id=element.id, properties=_properties())
        gateway.run_feature_presence_mutation(
            feature.id, lambda: canvas.features_cache.update({feature.id: feature}), label="Feature")
    gateway.run_element_mutation([element.id], lambda: setattr(element, "name", "edited"), label="Name")
    gateway.run_feature_mutation(feature.id, lambda: setattr(feature, "name", "edited"), label="Feature name")
    gateway.run_frame_mutation(
        lambda: (setattr(element, "x1", 2), setattr(feature, "name", "frame")),
        element_ids=[element.id], feature_ids=[feature.id], label="Frame")
    gateway.run(lambda: setattr(element, "description_human", "checkpoint"), label="Checkpoint")

    def delete():
        canvas.graph_manager.remove_element(element.id)
        feature.owner_element_id = ""

    gateway.run_element_deletion(element.id, delete, label="Delete")
    assert service.undo().ok  # Keep deletion on the redo branch during Save.
    commands = service._source_remap_commands()
    created = commands[0]._created
    signature = (service.stack.count(), service.stack.index(), tuple(c.metadata for c in commands))
    signals = []
    service.state_changed.connect(lambda: signals.append(True))
    plan = service.prepare_source_remap(_remap)
    assert commands[0]._created is created
    assert created.element.properties["geometry_source_sha256"] == OLD
    assert canvas.elements_cache[element.id].properties["geometry_source_sha256"] == OLD
    assert not signals
    plan.check_current()
    _remap_live(canvas)
    plan.commit()
    assert not signals
    assert signature == (service.stack.count(), service.stack.index(), tuple(c.metadata for c in commands))
    _assert_published(canvas)
    assert service.redo().ok
    assert service.move_to(0).ok
    assert not canvas.elements_cache and not canvas.features_cache
    assert service.move_to(service.stack.count()).ok
    _assert_published(canvas)
    assert service.undo().ok
    _assert_published(canvas)
    assert service.undo().ok  # Leave the aggregate checkpoint before testing a delta guard.
    # An unrelated external mutation still triggers the exact existing guard.
    canvas.elements_cache[element.id].name = "external edit"
    assert not service.undo().ok


def test_source_remap_rollback_restores_original_history_without_signals():
    canvas, service, gateway = _owner()
    element = _create(canvas, gateway)
    command = service.stack.command(0)
    original = command._created
    signals = []
    service.state_changed.connect(lambda: signals.append(True))
    plan = service.prepare_source_remap(_remap)
    plan.commit()
    assert command._created.element.properties["geometry_source_sha256"] == NEW
    plan.rollback()
    plan.rollback()
    assert command._created is original and not signals
    assert element.properties["geometry_source_sha256"] == OLD
    assert service.undo().ok and service.redo().ok
    assert canvas.elements_cache[element.id].properties["geometry_source_sha256"] == OLD


@pytest.mark.parametrize("change", ["push", "undo_redo", "reset"])
def test_source_remap_refuses_changed_history_even_if_index_returns(change):
    canvas, service, gateway = _owner()
    element = _create(canvas, gateway)
    plan = service.prepare_source_remap(_remap)
    if change == "push":
        gateway.run_element_mutation([element.id], lambda: setattr(element, "name", "new"), label="New")
    elif change == "undo_redo":
        assert service.undo().ok and service.redo().ok
    else:
        service.reset_for_document(1, initially_clean=True)
    with pytest.raises(TransitionPreparationError, match="history changed"):
        plan.check_current()
    with pytest.raises(TransitionPreparationError, match="history changed"):
        plan.commit()
    assert canvas.elements_cache[element.id].properties["geometry_source_sha256"] == OLD


@pytest.mark.parametrize("busy", ["macro", "prepared", "inflight", "quarantined"])
def test_source_remap_rejects_busy_history(busy):
    canvas, service, gateway = _owner()
    _create(canvas, gateway)
    if busy == "macro":
        with service.transaction("Active"):
            with pytest.raises(TransitionPreparationError):
                service.prepare_source_remap(_remap)
    elif busy == "prepared":
        command = service.stack.command(0)
        command.prepare_transition(TransitionDirection.UNDO, project_generation=1)
        try:
            with pytest.raises(TransitionPreparationError):
                service.prepare_source_remap(_remap)
        finally:
            command.discard_preparation()
    elif busy == "quarantined":
        service._enter_quarantine("test")
        with pytest.raises(TransitionPreparationError):
            service.prepare_source_remap(_remap)
    else:
        command = _SetValueCommand({"value": 0}, before=0, after=1, label="Other")
        prepare = command._prepare_transition

        def during_prepare(direction):
            with pytest.raises(TransitionPreparationError):
                service.prepare_source_remap(_remap)
            return prepare(direction)

        command._prepare_transition = during_prepare
        assert service.execute(command).ok


def test_callback_failure_leaves_prepared_history_untouched():
    canvas, service, gateway = _owner()
    element = _create(canvas, gateway)
    command = service.stack.command(0)
    original = command._created

    def failing(subject):
        _remap(subject)
        raise ValueError("invalid source proof")

    with pytest.raises(ValueError, match="invalid source proof"):
        service.prepare_source_remap(failing)
    assert command._created is original
    assert element.properties["geometry_source_sha256"] == OLD
    assert service.undo().ok


def test_empty_and_unrelated_commands_are_noop_without_visiting_payloads():
    service = ProjectUndoService(project_generation=1)
    visited = []
    plan = service.prepare_source_remap(lambda subject: visited.append(subject))
    plan.commit()
    plan.rollback()
    model = {"value": 0}
    assert service.execute(_SetValueCommand(model, before=0, after=1, label="Other")).ok
    plan = service.prepare_source_remap(lambda subject: visited.append(subject))
    plan.commit()
    assert not visited
    assert service.undo().ok and model == {"value": 0}
