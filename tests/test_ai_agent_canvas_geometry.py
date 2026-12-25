"""Agent geometry uses the real Selector document and undo owner."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtGui import QImage

from ai_agent.adapters.canvas_geometry import CanvasGeometryAgentAdapter, canvas_geometry_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.features import CoordinateSpace, FeaturePoint
from screen_selector.selector.application.authoring.geometry_transaction import FrameGeometryTransaction
from tests.test_ai_agent_element_commands import commands  # noqa: F401 - shared real owner fixture


@pytest.fixture
def geometry(commands):
    image = QImage(200, 200, QImage.Format.Format_RGBA8888)
    image.fill(0)
    commands.canvas.image_source = CanvasImageSource.from_qimage(image)
    token = commands.canvas.geometry_source_revision_token()
    for element in commands.canvas.elements_cache.values():
        element.properties["geometry_source_revision"] = token
    return CanvasGeometryAgentAdapter(commands.canvas, element_commands=commands.service)


def request(commands, kind, **arguments):
    revision = commands.service.inspect_objects({})["revision"]
    return ActionRequest(kind, {"expected_revision": revision, **arguments}, commands.context)


def spec(kind):
    return next(item for item in canvas_geometry_specs() if item.kind == kind)


def ref(kind, identity):
    return {"object_kind": kind, "id": identity}


def preview_apply(geometry, action):
    descriptor = spec(action.kind)
    prepared = geometry.preview(action, descriptor)
    assert prepared.status == ActionStatus.PREVIEW
    assert prepared.requires_confirmation and prepared.preview_token
    result = geometry.apply(replace(action, confirmed=True, preview_token=prepared.preview_token), descriptor)
    assert result.status == ActionStatus.APPLIED, result
    return prepared, result


def test_schema_requires_inspection_revision_and_typed_targets():
    specs = canvas_geometry_specs()
    assert len(specs) == 4
    for descriptor in specs:
        assert descriptor.adapter_key == "canvas_geometry"
        assert "expected_revision" in descriptor.input_schema["required"]
        Draft202012Validator.check_schema(descriptor.input_schema)
    schema = spec("canvas.move_objects").input_schema
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"targets": [ref("element", "1")], "dx": 1, "dy": 2})
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"expected_revision": "a" * 64,
                                               "targets": [ref("edge", "1")], "dx": 1, "dy": 2})


def test_move_element_and_feature_is_one_undo(commands, geometry):
    canvas = commands.canvas
    before_element = canvas.elements_cache["1"].geometry_v1.bounds
    before_feature = canvas.features_cache["feat_1"].geometry.geometry_v1.bounds
    action = request(commands, "canvas.move_objects", targets=[ref("element", "1"), ref("feature", "feat_1")], dx=2, dy=3)
    prepared, result = preview_apply(geometry, action)
    assert prepared.preview_payload["count"] == result.output_payload["count"] == 2
    assert canvas.elements_cache["1"].geometry_v1.bounds.left == before_element.left + 2
    assert canvas.features_cache["feat_1"].geometry.geometry_v1.bounds.top == before_feature.top + 3
    assert commands.history.stack.count() == 1
    assert commands.history.undo().ok
    assert canvas.elements_cache["1"].geometry_v1.bounds == before_element
    assert canvas.features_cache["feat_1"].geometry.geometry_v1.bounds == before_feature


def test_reviewed_geometry_with_active_cv_impacts_commits_without_second_dialog(commands, geometry, monkeypatch):
    from screen_selector.cv.context_settings import CVSelectionContextSettings
    from screen_selector.selector.ui.dialogs import geometry_change_dialog

    canvas = commands.canvas
    canvas.main_window_logic.cv_panel_widget = SimpleNamespace(
        settings_manager=canvas.main_window_logic.settings_manager,
        selection_context_impacts=lambda element_id: {"cv": True, "video_cv": True, "mode_workspaces": True})
    monkeypatch.setattr(CVSelectionContextSettings, "load",
        classmethod(lambda cls, settings: cls("prompt", "keep_marked")))
    assert canvas._current_geometry_context_impacts_for_elements(("2",))["cv"]

    def second_review(*args, **kwargs):
        raise AssertionError("Already reviewed Agent geometry must not reopen the general geometry dialog")

    monkeypatch.setattr(geometry_change_dialog, "ask_geometry_change_decision", second_review)
    commits = []
    canvas.element_geometry_committed.connect(commits.append)
    before = canvas.elements_cache["2"].geometry_v1.bounds
    expected = canvas.elements_cache["2"].geometry_v1.translated(3, 4).bounds
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=3, dy=4)
    prepared, applied = preview_apply(geometry, action)
    assert prepared.preview_payload["derived_results_policy"] == "mark_stale"
    assert "устареют" in prepared.message and "не будут пересчитаны" in prepared.message
    assert applied.status is ActionStatus.APPLIED
    assert canvas.elements_cache["2"].geometry_v1.bounds == expected
    assert commands.history.stack.count() == 1
    assert commits and commits[-1]["refresh_targets"] == []
    assert commands.history.undo().ok
    assert canvas.elements_cache["2"].geometry_v1.bounds == before
    assert commands.history.redo().ok
    assert canvas.elements_cache["2"].geometry_v1.bounds == expected


def test_manual_geometry_keeps_its_cv_impact_review(commands, geometry, monkeypatch):
    from screen_selector.cv.context_settings import CVSelectionContextSettings
    from screen_selector.selector.ui.dialogs import geometry_change_dialog

    canvas = commands.canvas
    base_settings = canvas.main_window_logic.settings_manager
    # The review dialog is opt-in: selector.geometry_change.confirm.
    monkeypatch.setattr(canvas.main_window_logic, "settings_manager", SimpleNamespace(
        get_setting=lambda key, default=None, expected_type=None: (
            True if key == "selector.geometry_change.confirm"
            else base_settings.get_setting(key, default, expected_type))))
    canvas.main_window_logic.cv_panel_widget = SimpleNamespace(
        settings_manager=canvas.main_window_logic.settings_manager,
        selection_context_impacts=lambda element_id: {"cv": True})
    monkeypatch.setattr(CVSelectionContextSettings, "load",
        classmethod(lambda cls, settings: cls("prompt", "keep_marked")))
    prompts = []
    monkeypatch.setattr(geometry_change_dialog, "ask_geometry_change_decision",
        lambda *args, **kwargs: prompts.append(kwargs) or geometry_change_dialog.GeometryChangeDecision(commit=False))
    before = canvas.elements_cache["2"].geometry_v1
    transaction = FrameGeometryTransaction(canvas.frame_document, (0, 0), ("2",), ())
    transaction.apply_geometries({("element", "2"): before.translated(3, 4)})
    assert not transaction.finish()
    assert len(prompts) == 1 and prompts[0]["impacts"]["cv"]
    assert canvas.elements_cache["2"].geometry_v1 == before
    assert commands.history.stack.count() == 0


@pytest.mark.parametrize("changed", ["approved_geometry", "lock", "source"])
def test_reviewed_transaction_rejects_exact_mismatch_or_stale_owner(commands, geometry, monkeypatch, changed):
    canvas = commands.canvas
    before = canvas.elements_cache["2"].geometry_v1
    approved = {("element", "2"): before.translated(3, 4)}
    transaction = FrameGeometryTransaction(canvas.frame_document, (0, 0), ("2",), ())
    transaction.apply_geometries(approved)
    if changed == "approved_geometry":
        approved = {("element", "2"): before.translated(4, 4)}
    elif changed == "lock":
        canvas.locked_canvas_objects.add((SelectionSubject.element("2").kind, "2"))
    else:
        canvas._source_revision += 1
    approvals = []
    monkeypatch.setattr(canvas.frame_document, "approve_geometry", lambda pending: approvals.append(pending))
    assert not transaction.finish(approved_geometries=approved)
    assert not approvals
    assert canvas.elements_cache["2"].geometry_v1 == before
    assert commands.history.stack.count() == 0


def test_feature_points_follow_move_and_resize_with_one_undo_each(commands, geometry):
    feature = commands.canvas.features_cache["feat_1"]
    feature.point = FeaturePoint(70, 73)
    feature.target_point = FeaturePoint(65, 67)
    feature.target_offset = {"dx": 5, "dy": 7}
    original = (feature.geometry.geometry_v1.bounds, feature.point.as_tuple(),
                feature.target_point.as_tuple(), dict(feature.target_offset))

    move = request(commands, "canvas.move_objects", targets=[ref("feature", feature.id)], dx=3, dy=4)
    preview_apply(geometry, move)
    assert feature.geometry.bbox == {"x": 63, "y": 64, "w": 20, "h": 20}
    assert feature.point.as_tuple() == (73, 77)
    assert feature.target_point.as_tuple() == (68, 71)
    assert feature.target_offset == {"dx": 5, "dy": 7}

    resize = request(commands, "canvas.set_object_bbox", target=ref("feature", feature.id),
                     bbox={"x": 80, "y": 80, "w": 40, "h": 40})
    preview_apply(geometry, resize)
    assert feature.point.as_tuple() == (100, 106)
    assert feature.target_point.as_tuple() == (90, 94)
    assert feature.target_offset == {"dx": 10, "dy": 14}
    assert commands.history.stack.count() == 2
    assert commands.history.undo().ok
    assert feature.point.as_tuple() == (73, 77)
    assert feature.target_point.as_tuple() == (68, 71)
    assert feature.target_offset == {"dx": 5, "dy": 7}
    assert commands.history.undo().ok
    assert (feature.geometry.geometry_v1.bounds, feature.point.as_tuple(),
            feature.target_point.as_tuple(), feature.target_offset) == original


def test_shrink_keeps_interior_target_on_last_valid_pixel(commands, geometry):
    feature = commands.canvas.features_cache["feat_1"]
    feature.point = FeaturePoint(79, 79)
    feature.target_point = FeaturePoint(79, 79)
    feature.target_offset = {"dx": 19, "dy": 19}
    action = request(commands, "canvas.set_object_bbox", target=ref("feature", feature.id),
                     bbox={"x": 100, "y": 100, "w": 2, "h": 2})
    preview_apply(geometry, action)
    assert feature.point.as_tuple() == (101, 101)
    assert feature.target_point.as_tuple() == (101, 101)
    assert feature.target_offset == {"dx": 1, "dy": 1}
    assert commands.history.undo().ok
    assert feature.target_point.as_tuple() == (79, 79)


def test_set_bbox_and_align(commands, geometry):
    first = request(commands, "canvas.set_object_bbox", target=ref("element", "2"),
                    bbox={"x": 20, "y": 20, "w": 10, "h": 12})
    preview_apply(geometry, first)
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds.to_bbox_payload() == {"x": 20, "y": 20, "w": 10, "h": 12}
    second = request(commands, "canvas.align_objects", targets=[ref("element", "2"), ref("element", "3")],
                     anchor=ref("element", "2"), edge="left")
    preview_apply(geometry, second)
    assert commands.canvas.elements_cache["3"].geometry_v1.bounds.left == 20
    assert commands.history.stack.count() == 2


def test_revision_lock_and_outside_image_are_rejected(commands, geometry):
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=1, dy=0)
    commands.canvas.elements_cache["2"].name = "changed"
    assert geometry.preview(action, spec(action.kind)).error_code == "agent.canvas.stale_query"
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=1, dy=0)
    commands.canvas.locked_canvas_objects.add((SelectionSubject.element("2").kind, "2"))
    assert geometry.preview(action, spec(action.kind)).status == ActionStatus.BLOCKED
    commands.canvas.locked_canvas_objects.clear()
    action = request(commands, "canvas.set_object_bbox", target=ref("element", "2"),
                     bbox={"x": -1, "y": 0, "w": 3, "h": 4})
    assert geometry.preview(action, spec(action.kind)).error_code == "agent.canvas.invalid_geometry"
    action = request(commands, "canvas.set_object_bbox", target=ref("element", "2"),
                     bbox={"x": 1, "y": 1, "w": -3, "h": 4})
    assert geometry.preview(action, spec(action.kind)).error_code == "agent.canvas.invalid_geometry"
    assert commands.history.stack.count() == 0


def test_noop_does_not_offer_review_or_add_history(commands, geometry):
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=0, dy=0)
    assert geometry.preview(action, spec(action.kind)).error_code == "agent.canvas.no_change"
    assert commands.history.stack.count() == 0


def test_pixel_feature_without_geometry_is_typed_blocked(commands, geometry):
    feature = commands.canvas.features_cache["feat_1"]
    feature.geometry = None
    action = request(commands, "canvas.move_objects", targets=[ref("feature", feature.id)], dx=1, dy=1)
    result = geometry.preview(action, spec(action.kind))
    assert result.status == ActionStatus.BLOCKED
    assert result.error_code == "agent.canvas.owner_rejected"
    assert commands.history.stack.count() == 0


def test_confirm_rechecks_revision_and_consumes_token(commands, geometry):
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=1, dy=0)
    descriptor = spec(action.kind)
    prepared = geometry.preview(action, descriptor)
    commands.canvas.hidden_element_ids.add("2")
    confirm = replace(action, confirmed=True, preview_token=prepared.preview_token)
    assert geometry.apply(confirm, descriptor).error_code == "agent.canvas.stale_query"
    assert geometry.apply(confirm, descriptor).error_code == "agent.canvas.preview_expired"
    assert commands.history.stack.count() == 0


def test_preview_is_one_use_and_exact_arguments(commands, geometry):
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=1, dy=0)
    descriptor = spec(action.kind)
    prepared = geometry.preview(action, descriptor)
    assert prepared.status == ActionStatus.PREVIEW
    altered = replace(action, input_payload={**action.input_payload, "dx": 2}, preview_token=prepared.preview_token)
    assert geometry.apply(altered, descriptor).error_code == "agent.canvas.preview_mismatch"
    assert geometry.apply(replace(action, preview_token=prepared.preview_token), descriptor).error_code == "agent.canvas.preview_expired"
    assert commands.history.stack.count() == 0


def test_distribution_uses_three_typed_refs(commands, geometry):
    for identity, x in (("2", 10), ("3", 40), ("4", 100)):
        item = commands.canvas.elements_cache[identity]
        item.x1 = x
        item.x2 = x + 10
    action = request(commands, "canvas.distribute_objects",
                     targets=[ref("element", identity) for identity in ("2", "3", "4")], axis="x")
    preview_apply(geometry, action)
    assert commands.canvas.elements_cache["3"].geometry_v1.bounds.left == 55
    assert commands.history.stack.count() == 1


def test_move_selection_area_includes_descendants(commands, geometry):
    query = commands.service.query({"element_ids": ["1"]})
    token, _ = commands.service.prepare(query["query_ref"], "area", {"padding": 5})
    area_id = commands.service.apply(token, query["query_ref"], "area", {"padding": 5})["created_ids"][0]
    before = commands.canvas.elements_cache["1"].geometry_v1.bounds
    action = request(commands, "canvas.move_objects", targets=[ref("element", area_id)],
                     dx=3, dy=4, include_contents=True)
    prepared, _ = preview_apply(geometry, action)
    assert {row["id"] for row in prepared.preview_payload["changes"]} >= {area_id, "1"}
    assert commands.canvas.elements_cache["1"].geometry_v1.bounds.left == before.left + 3
    assert commands.history.stack.count() == 2
    assert commands.history.undo().ok
    assert commands.canvas.elements_cache["1"].geometry_v1.bounds == before


def test_owner_failure_rolls_back_without_undo(commands, geometry, monkeypatch):
    before = commands.canvas.elements_cache["2"].geometry_v1
    action = request(commands, "canvas.move_objects", targets=[ref("element", "2")], dx=2, dy=2)
    prepared = geometry.preview(action, spec(action.kind))
    assert prepared.status == ActionStatus.PREVIEW

    def fail(*_args, **_kwargs):
        raise RuntimeError("injected owner failure")

    monkeypatch.setattr(commands.canvas.frame_document, "invalidate_geometry", fail)
    with pytest.raises(RuntimeError, match="injected owner failure"):
        geometry.commands.apply(prepared.preview_token, "move", action.input_payload)
    assert commands.canvas.elements_cache["2"].geometry_v1 == before
    assert commands.history.stack.count() == 0
    assert geometry.apply(replace(action, preview_token=prepared.preview_token), spec(action.kind)).error_code == "agent.canvas.preview_expired"


def test_owner_coordinate_error_returns_typed_blocked_after_rollback(commands, geometry):
    feature = commands.canvas.features_cache["feat_1"]
    feature.target_point = FeaturePoint(65, 67, CoordinateSpace.WINDOW_CLIENT_LOGICAL_PX)
    before = feature.geometry.geometry_v1
    action = request(commands, "canvas.move_objects", targets=[ref("feature", feature.id)], dx=2, dy=2)
    prepared = geometry.preview(action, spec(action.kind))
    assert prepared.status == ActionStatus.PREVIEW
    result = geometry.apply(replace(action, preview_token=prepared.preview_token), spec(action.kind))
    assert result.status == ActionStatus.BLOCKED
    assert result.error_code == "agent.canvas.geometry_unavailable"
    assert feature.geometry.geometry_v1 == before
    assert feature.target_point.as_tuple() == (65, 67)
    assert commands.history.stack.count() == 0
