"""Markup moves between timeline frames with IDs, relations and CV bindings kept."""

import hashlib
import os
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from jsonschema import Draft202012Validator
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QPainter

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.canvas_markup_transfer import (
    CanvasMarkupTransferAgentAdapter,
    canvas_markup_transfer_specs,
)
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.deferred_binding import PROPERTY_KEY as BINDING_KEY, binding_recipe_hash
from screen_selector.cv.reference_assets import PREFIX as REFERENCE_PREFIX
from screen_selector.selector.application.authoring.cv_state import PROPERTY_KEY as LIFECYCLE_KEY
from screen_selector.selector.application.authoring.frame_scope import markup_subjects_in_frame_ranges
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.image_edit_markup_transfer import (
    FRAME_TRANSFER_PROPERTY,
    apply_markup_transfer,
    plan_markup_transfer,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_edit import Crop, EditRect, ImageEditRecipe
from screen_selector.selector.domain.image_edit_markup import MarkupTransferDecision
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType, ScreenElement
from tests.test_ai_agent_element_commands import commands  # noqa: F401 - shared real owner fixture

FRAME_A, FRAME_B, FRAME_C = "asset_a@rev_a:0", "asset_b@rev_b:0", "asset_c@rev_c:0"
SHA = {"a": "a" * 64, "b": "b" * 64, "c": "c" * 64}


def _image(width, height, color, mark=None):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    if mark is not None:
        painter = QPainter(image)
        painter.fillRect(*mark, QColor("#204080"))
        painter.end()
    return image


def _binding(reference="", *, source_ref="asset_a@rev_a", sha256=SHA["a"]):
    params = {"threshold": 0.8}
    if reference:
        params["template_path"] = reference
    return {
        "format": "screph.cv-compute-binding.v1", "mode": "Template-Match", "ui_mode": "single_method",
        "cv_mode": "gui_automation", "params": params, "pipeline": {}, "graph": {}, "full_image": True,
        "source_ref": source_ref, "source_sha256": "sha256:" + sha256,
        "presentation_id": "", "presentation_recipe_hash": "",
    }


def _lifecycle(binding, element_id, *, frame_ref=FRAME_A, identity=SHA["a"]):
    return {
        "format": "screph.cv-compute-lifecycle.v1",
        "intent": {
            "binding_recipe_hash": binding_recipe_hash(binding), "source_identity": identity,
            "selection_context": {
                "project_ref": "", "element_id": element_id, "geometry_revision": 0, "source_revision": 1,
                "source_ref": binding["source_ref"], "frame_ref": frame_ref, "timeline_id": "timeline_1",
                "timeline_revision": 1, "frame_index": 0, "schema_version": "selection-context.v1"},
        },
        "state": "ready", "result_saved": True, "result_applied": False, "message": "",
        "result": {"run_id": "run-1", "artifact_ref": "cv/run-1.json", "artifact_sha256": "d" * 64},
    }


@pytest.fixture
def stage(commands):
    """Three timeline frames; frame A carries a small family with a CV binding."""
    canvas = commands.canvas
    images = {
        FRAME_A: (_image(400, 300, "#d0d0d0", (60, 50, 40, 30)), SHA["a"], "asset_a@rev_a"),
        FRAME_B: (_image(320, 240, "#d0d0d0", (40, 40, 40, 30)), SHA["b"], "asset_b@rev_b"),
        FRAME_C: (_image(400, 300, "#c8c8c8", (60, 50, 40, 30)), SHA["c"], "asset_c@rev_c"),
    }
    clips = [{"clip_id": f"clip_{name}", "asset_id": f"asset_{name}", "asset_revision_id": f"rev_{name}",
              "start_frame": index, "end_frame": index, "source_start_frame": 0, "frame_count": 1}
             for index, name in enumerate("abc")]
    manager = SimpleNamespace(
        timeline_id="timeline_1", timeline_revision=1, current_frame=0,
        external_source_generation=0, clip_groups=[],
        get_frame_count=lambda: 3,
        timeline_mapping_service=lambda: TimelineMappingService(
            timeline_id="timeline_1", timeline_revision=1, clips=clips),
    )
    manager.get_clip_groups = lambda: list(manager.clip_groups)
    canvas.main_window_logic.screen_capture_widget = SimpleNamespace(model=SimpleNamespace(frame_manager=manager))

    def show(frame_ref, *, timeline=True):
        image, digest, source_ref = images[frame_ref]
        context = CanvasImageContext.from_capture_context(
            {"source_image_hash": digest}, image_size_px={"w": image.width(), "h": image.height()})
        manager.current_frame = [FRAME_A, FRAME_B, FRAME_C].index(frame_ref)
        canvas.set_image_source(CanvasImageSource.from_qimage(
            image, context=context, source_ref=source_ref, frame_ref=frame_ref if timeline else ""))

    def element(name, bounds, **properties):
        item = ScreenElement(*bounds, name=name, properties={
            **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token(),
            **properties})
        canvas.create_element(item)
        return item.id

    show(FRAME_A)
    ids = {"panel": element("panel", (50, 40, 250, 200)),
           "anchor": element("anchor", (60, 50, 100, 80)),
           "button": element("button", (120, 60, 180, 90)),
           "status": element("status", (300, 10, 340, 40))}
    relations = canvas._relation_service()
    assert relations.establish_hierarchy(ids["panel"], ids["anchor"]) is not None
    assert relations.establish_hierarchy(ids["panel"], ids["button"]) is not None
    association = relations.create_edge(
        EdgeEndpoint("element", ids["button"]), EdgeEndpoint("element", ids["status"]),
        edge_type=EdgeType.ASSOCIATION)
    assert association is not None
    binding = _binding()
    anchor = canvas.elements_cache[ids["anchor"]]
    anchor.properties[BINDING_KEY] = binding
    anchor.properties[LIFECYCLE_KEY] = _lifecycle(binding, anchor.id)
    token = canvas.geometry_source_revision_token()
    feature = ImagePrimitiveFeature(
        id="feat_panel", kind=FeatureKind.REGION, name="panel mark",
        geometry=FeatureGeometry(type="rect", bbox={"x": 70, "y": 100, "w": 20, "h": 20},
                                 source_size=(400, 300), source_revision=token),
        target_point=FeaturePoint(75, 105), target_offset={"dx": 5, "dy": 5},
        owner_element_id=ids["panel"],
        source={"source_image_ref": "asset_a@rev_a", "source_image_sha256": SHA["a"],
                "source_image_id": "shot_a"},
        asset_meta={"crop": {"stale": False}},
        properties={**source_properties(canvas), "geometry_source_revision": token})
    canvas.features_map[feature.id] = feature
    manager.clip_groups = [{"group_id": "group_1", "branch_element_id": ids["panel"],
                            "member_clip_ids": ["clip_a"]}]
    adapter = commands.runtime.action_router.adapters["canvas_markup_transfer"]
    assert isinstance(adapter, CanvasMarkupTransferAgentAdapter)
    return SimpleNamespace(commands=commands, canvas=canvas, show=show, ids=ids, adapter=adapter,
                           manager=manager, association=association.id, element=element, images=images)


def _spec(kind):
    return next(item for item in canvas_markup_transfer_specs() if item.kind == kind)


def _request(stage, kind, **arguments):
    revision = stage.commands.service.inspect_objects({})["revision"]
    return ActionRequest(kind, {"expected_revision": revision, **arguments}, stage.commands.context)


def _preview(stage, kind, **arguments):
    action = _request(stage, kind, **arguments)
    return action, stage.adapter.preview(action, _spec(kind))


def _apply(stage, action, prepared):
    result = stage.adapter.apply(
        replace(action, confirmed=True, preview_token=prepared.preview_token), _spec(action.kind))
    assert result.status == ActionStatus.APPLIED, (result.error_code, result.message, result.output_payload)
    return result


def _ref(identity, kind="element"):
    return {"object_kind": kind, "id": identity}


def _bounds(item):
    return item.x1, item.y1, item.x2, item.y2


def _on_frame(stage, index):
    mapping = stage.manager.timeline_mapping_service()
    return markup_subjects_in_frame_ranges(
        stage.canvas.elements_cache, stage.canvas.features_cache, [(index, index)], mapping)


def test_specs_are_reviewed_schema_valid_and_registered():
    registry = build_default_action_registry()
    specs = canvas_markup_transfer_specs()
    assert {spec.kind for spec in specs} == {"canvas.transfer_markup", "canvas.replace_markup_image"}
    for spec in specs:
        registered = registry.get(spec.kind)
        assert registered is not None and registered.adapter_key == "canvas_markup_transfer"
        assert registered.permission_required and registered.risk_level.value == "medium"
        assert "expected_revision" in spec.input_schema["required"]
        Draft202012Validator.check_schema(spec.input_schema)


def test_transfer_moves_a_family_keeps_ids_and_is_one_undo(stage):
    canvas, ids = stage.canvas, stage.ids
    before = {name: _bounds(canvas.elements_cache[key]) for name, key in ids.items()}
    original = {key: (dict(item.properties), _bounds(item)) for key, item in canvas.elements_cache.items()}
    history = stage.commands.history.stack.count()

    stage.show(FRAME_B)
    action, prepared = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
    assert prepared.status == ActionStatus.PREVIEW and prepared.requires_confirmation, prepared.message
    plan = prepared.preview_payload
    assert plan["from"] == {"frame_ref": FRAME_A, "frame_indices": [0], "clip_ids": ["clip_a"], "size": [400, 300]}
    assert plan["to"]["frame_ref"] == FRAME_B and plan["to"]["frame_index"] == 1 and plan["to"]["size"] == [320, 240]
    assert plan["counts"]["move"] == 4 and plan["counts"]["elements"] == 3 and plan["counts"]["features"] == 1
    assert {row["id"] for row in plan["objects"]} == {ids["panel"], ids["anchor"], ids["button"], "feat_panel"}
    consequences = plan["consequences"]
    assert consequences["ids_preserved"] and consequences["hierarchy_split_count"] == 0
    assert [row["edge_id"] for row in consequences["relations_becoming_cross_frame"]] == [stage.association]
    assert consequences["cv_bindings"][0]["element_id"] == ids["anchor"]
    assert consequences["cv_bindings"][0]["binding"] == "rebound"
    assert consequences["cv_bindings"][0]["result"] == "stale"
    assert consequences["feature_assets_stale"] == ["feat_panel"]
    assert consequences["clip_groups_to_review"] == [{
        "group_id": "group_1", "branch_element_id": ids["panel"],
        "has_source_clip": True, "has_target_clip": False}]
    assert consequences["source_frame"]["remaining_element_ids"] == [ids["status"]]
    assert consequences["source_frame"]["released"] is False
    from ai_agent.ui.canvas_change_details import canvas_change_details
    review = canvas_change_details("canvas.transfer_markup", plan)
    assert "С кадра 0 на кадр 1 (320×240), смещение -20, -10." in review
    assert "Переходит: 4;" in review and "Привязок обработки: 1." in review
    assert "На исходном кадре останется объектов: 1." in review
    # The preview changes nothing.
    assert {key: (dict(item.properties), _bounds(item)) for key, item in canvas.elements_cache.items()} == original
    assert stage.commands.history.stack.count() == history

    committed = []
    canvas.element_geometry_committed.connect(committed.append)
    result = _apply(stage, action, prepared)
    assert committed and set(committed[-1]["affected_element_ids"]) == {ids["panel"], ids["anchor"], ids["button"]}
    assert committed[-1]["refresh_targets"] == []
    output = result.output_payload
    assert sorted(output["moved"]) == sorted([ids["panel"], ids["anchor"], ids["button"], "feat_panel"])
    assert output["ids_preserved"] and output["source_frame"]["released"] is False
    assert output["cv_bindings"] == {ids["anchor"]: "rebound"}
    assert stage.commands.history.stack.count() == history + 1
    for name in ("panel", "anchor", "button"):
        item = canvas.elements_cache[ids[name]]
        x1, y1, x2, y2 = before[name]
        assert _bounds(item) == (x1 - 20, y1 - 10, x2 - 20, y2 - 10)
        assert item.properties["geometry_source_frame_ref"] == FRAME_B
        assert item.properties["geometry_source_sha256"] == SHA["b"]
        assert item.properties["geometry_source_ref"] == "asset_b@rev_b"
        assert item.geometry_v1.source_size == (320, 240)
        assert item.properties[FRAME_TRANSFER_PROPERTY]["from_frame_ref"] == FRAME_A
        assert item.properties[FRAME_TRANSFER_PROPERTY]["dx"] == -20
    assert canvas.elements_cache[ids["anchor"]].parent_id == ids["panel"]
    assert _bounds(canvas.elements_cache[ids["status"]]) == before["status"]
    assert canvas.elements_cache[ids["status"]].properties["geometry_source_frame_ref"] == FRAME_A
    assert stage.association in canvas.edges_map

    anchor = canvas.elements_cache[ids["anchor"]]
    binding = anchor.properties[BINDING_KEY]
    assert binding["source_ref"] == "asset_b@rev_b" and binding["source_sha256"] == "sha256:" + SHA["b"]
    assert binding["params"] == {"threshold": 0.8}
    lifecycle = anchor.properties[LIFECYCLE_KEY]
    assert lifecycle["state"] == "stale" and lifecycle["message"] == "markup_transferred"
    assert lifecycle["result"] is None and lifecycle["result_saved"] is False
    assert lifecycle["intent"]["binding_recipe_hash"] == binding_recipe_hash(binding)
    assert lifecycle["intent"]["source_identity"] == SHA["b"]
    assert lifecycle["intent"]["selection_context"]["frame_ref"] == FRAME_B
    assert lifecycle["intent"]["selection_context"]["geometry_revision"] == anchor.geometry_revision

    feature = canvas.features_cache["feat_panel"]
    assert (feature.geometry.x, feature.geometry.y) == (50, 90)
    assert (feature.target_point.x, feature.target_point.y) == (55, 95)
    assert feature.target_offset == {"dx": 5, "dy": 5}
    assert feature.properties["geometry_source_frame_ref"] == FRAME_B
    assert feature.source["source_image_sha256"] == SHA["b"] and "source_image_id" not in feature.source
    assert feature.asset_meta["crop"]["stale"] is True
    assert feature.owner_element_id == ids["panel"]

    # Capture's delete guard reads the same binding: only "status" holds frame A.
    assert _on_frame(stage, 0) == {"element_ids": [ids["status"]], "feature_ids": []}
    assert sorted(_on_frame(stage, 1)["element_ids"]) == sorted([ids["panel"], ids["anchor"], ids["button"]])

    assert stage.commands.history.undo().ok
    assert {key: (dict(item.properties), _bounds(item)) for key, item in canvas.elements_cache.items()} == original
    restored = canvas.features_cache["feat_panel"]
    assert (restored.geometry.x, restored.geometry.y) == (70, 100)
    assert restored.source["source_image_id"] == "shot_a" and restored.asset_meta["crop"]["stale"] is False


def test_dangerous_moves_are_refused_with_a_code_and_the_objects(stage):
    canvas, ids = stage.canvas, stage.ids
    stage.show(FRAME_B)

    # 1. Objects that leave the target image need an explicit decision.
    #    With dx=100 the panel (150..350) crosses the right edge of the 320 px frame.
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=100)
    assert refused.status == ActionStatus.BLOCKED
    assert refused.error_code == "agent.canvas.transfer_out_of_bounds"
    assert [row["id"] for row in refused.output_payload["objects"]] == [ids["panel"]]
    assert refused.output_payload["objects"][0]["placement"] == "partial"
    assert refused.output_payload["objects"][0]["visible_percent"] == 85.0
    assert refused.output_payload["target_size"] == [320, 240]
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=1000)
    assert refused.error_code == "agent.canvas.transfer_out_of_bounds"
    assert {row["placement"] for row in refused.output_payload["objects"]} == {"outside"}

    # 2. "Keep on the source frame" for the parent would split the family.
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=100, partial="keep")
    assert refused.error_code == "agent.canvas.transfer_splits_family"
    assert {(row["parent_id"], row["child_id"], row["moves"]) for row in refused.output_payload["hierarchy_splits"]} >= {
        (ids["panel"], ids["anchor"], "child"), (ids["panel"], ids["button"], "child")}

    # 3. Clipping is an accepted decision and is reported per object.
    _a, clipped = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=100, partial="clip")
    assert clipped.status == ActionStatus.PREVIEW, clipped.message
    row = next(row for row in clipped.preview_payload["objects"] if row["id"] == ids["panel"])
    assert row["action"] == "clip" and row["bounds_after"] == {"x": 150, "y": 40, "w": 170, "h": 160}
    assert row["bounds_before"] == {"x": 50, "y": 40, "w": 200, "h": 160}

    # 4. A child alone leaves its parent behind.
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["button"])])
    assert refused.error_code == "agent.canvas.transfer_splits_family"
    action, allowed = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["button"])],
                               allow_family_split=True)
    assert allowed.status == ActionStatus.PREVIEW
    assert allowed.preview_payload["consequences"]["hierarchy_split_count"] == 1

    # 5. A locked child is excluded, which again splits the family.
    canvas.set_objects_locked("element", [ids["button"]], True)
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
    assert refused.error_code == "agent.canvas.transfer_splits_family"
    canvas.set_objects_locked("element", [ids["button"]], False)

    # 6. Sources and targets that make no sense.
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"]), _ref("1")])
    assert refused.error_code == "agent.canvas.transfer_mixed_source_frames"
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref("no-such-id")])
    assert refused.error_code == "agent.canvas.missing_subject"
    stage.show(FRAME_A)
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])])
    assert refused.error_code == "agent.canvas.transfer_same_frame"
    stage.show(FRAME_B, timeline=False)
    _a, refused = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
    assert refused.error_code == "agent.canvas.transfer_target_not_timeline_frame"

    # 7. Revisions: a stale read, a change after the preview, a reused preview.
    stage.show(FRAME_B)
    stale = ActionRequest("canvas.transfer_markup", {
        "expected_revision": "0" * 64, "targets": [_ref(ids["panel"])]}, stage.commands.context)
    assert stage.adapter.preview(stale, _spec(stale.kind)).error_code == "agent.canvas.stale_query"
    action, prepared = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
    moved = canvas.elements_cache[ids["button"]]
    moved.name = "renamed by another client"
    late = stage.adapter.apply(replace(action, confirmed=True, preview_token=prepared.preview_token),
                               _spec(action.kind))
    assert late.status == ActionStatus.BLOCKED and late.error_code == "agent.canvas.stale_query"
    assert canvas.elements_cache[ids["panel"]].properties["geometry_source_frame_ref"] == FRAME_A
    again = stage.adapter.apply(replace(action, confirmed=True, preview_token=prepared.preview_token),
                                _spec(action.kind))
    assert again.error_code == "agent.canvas.preview_expired"


def test_replace_puts_another_image_under_the_whole_frame_markup(stage):
    canvas, ids = stage.canvas, stage.ids
    history = stage.commands.history.stack.count()
    stage.show(FRAME_C)  # the same screen captured again: same size, other pixels

    _a, refused = _preview(stage, "canvas.replace_markup_image", from_frame_index=2)
    assert refused.error_code == "agent.canvas.transfer_same_frame"
    _a, refused = _preview(stage, "canvas.replace_markup_image", from_frame_index=1)
    assert refused.error_code == "agent.canvas.transfer_source_frame_empty"
    _a, refused = _preview(stage, "canvas.replace_markup_image", from_frame_index=7)
    assert refused.error_code == "agent.canvas.transfer_frame_out_of_range"

    action, prepared = _preview(stage, "canvas.replace_markup_image", from_frame_index=0)
    assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
    plan = prepared.preview_payload
    assert plan["counts"]["move"] == 5 and plan["offset"] == {"dx": 0, "dy": 0}
    consequences = plan["consequences"]
    assert consequences["hierarchy_split_count"] == 0
    assert consequences["relations_becoming_cross_frame_count"] == 0
    assert consequences["source_frame"]["released"] is True
    assert any("capture.remove_clips" in note for note in consequences["notes"])

    before = {key: _bounds(canvas.elements_cache[key]) for key in ids.values()}
    result = _apply(stage, action, prepared)
    assert result.output_payload["source_frame"]["released"] is True
    assert stage.commands.history.stack.count() == history + 1
    for key in ids.values():
        item = canvas.elements_cache[key]
        assert _bounds(item) == before[key]
        assert item.properties["geometry_source_frame_ref"] == FRAME_C
        assert item.properties["geometry_source_sha256"] == SHA["c"]
    assert canvas.elements_cache[ids["button"]].parent_id == ids["panel"]
    assert stage.association in canvas.edges_map
    # Nothing holds frame A any more: Capture's clip removal guard lets it go.
    assert _on_frame(stage, 0) == {"element_ids": [], "feature_ids": []}
    assert stage.commands.history.undo().ok
    assert len(_on_frame(stage, 0)["element_ids"]) == 4


def test_objects_of_earlier_sessions_move_by_their_frame_and_unframed_ones_by_id(stage):
    """Save re-points a frame's objects to the saved file: the frame decides."""
    canvas = stage.canvas
    saved_ref, saved_sha = "project_artifacts/context/base/base_screenshot.png", "e" * 64
    old = stage.element("old-session", (10, 220, 60, 260))
    item = canvas.elements_cache[old]
    binding = _binding(source_ref=saved_ref, sha256=saved_sha)
    item.properties.update(geometry_source_ref=saved_ref, geometry_source_sha256=saved_sha,
                           geometry_source_revision=saved_sha)
    item.properties[BINDING_KEY] = binding
    item.properties[LIFECYCLE_KEY] = _lifecycle(binding, old, identity=saved_sha)
    # Bound to the saved file, while the binding was assigned on the Capture frame.
    later = stage.element("assigned-later", (70, 220, 120, 260))
    item = canvas.elements_cache[later]
    binding = _binding()
    item.properties.update(geometry_source_ref=saved_ref, geometry_source_sha256=saved_sha,
                           geometry_source_revision=saved_sha)
    item.properties[BINDING_KEY] = binding
    item.properties[LIFECYCLE_KEY] = _lifecycle(binding, later)
    # Processing set up on a processed view cannot follow the element.
    derived = stage.element("derived", (130, 220, 180, 260))
    item = canvas.elements_cache[derived]
    item.properties[BINDING_KEY] = dict(_binding(), presentation_id="edges", presentation_recipe_hash="f" * 64)

    stage.show(FRAME_C)
    action, prepared = _preview(stage, "canvas.replace_markup_image", from_frame_index=0)
    assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
    rows = {row["element_id"]: row for row in prepared.preview_payload["consequences"]["cv_bindings"]}
    assert rows[old]["binding"] == rows[later]["binding"] == "rebound"
    assert rows[derived]["binding"] == "derived_presentation" and rows[derived]["result"] == "unchanged"
    result = _apply(stage, action, prepared)
    assert result.output_payload["cv_bindings"][derived] == "derived_presentation"
    for key in (old, later):
        moved = canvas.elements_cache[key]
        assert moved.properties["geometry_source_sha256"] == SHA["c"]
        assert moved.properties["geometry_source_revision"] == canvas.geometry_source_revision_token()
        assert moved.properties[BINDING_KEY]["source_sha256"] == "sha256:" + SHA["c"]
        assert moved.properties[LIFECYCLE_KEY]["state"] == "stale"
    untouched = canvas.elements_cache[derived].properties[BINDING_KEY]
    assert untouched["presentation_id"] == "edges" and untouched["source_sha256"] == "sha256:" + SHA["a"]

    # An object without a frame (an image opened earlier) is bound by its ID.
    stage.show(FRAME_B)
    action, prepared = _preview(stage, "canvas.transfer_markup", targets=[_ref("2")])
    assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
    assert prepared.preview_payload["from"]["frame_ref"] is None
    _apply(stage, action, prepared)
    assert canvas.elements_cache["2"].properties["geometry_source_frame_ref"] == FRAME_B


def test_pixel_feature_moves_and_foreign_coordinates_stay(stage):
    canvas, ids = stage.canvas, stage.ids
    token = SHA["a"]
    canvas.features_map["feat_pixel"] = ImagePrimitiveFeature(
        id="feat_pixel", kind=FeatureKind.PIXEL, name="status pixel", point=FeaturePoint(130, 70),
        owner_element_id=ids["button"],
        properties={"geometry_source_ref": "asset_a@rev_a", "geometry_source_sha256": token,
                    "geometry_source_frame_ref": FRAME_A, "geometry_source_revision": token})
    # Screen coordinates: an offset in image pixels does not apply to them.
    canvas.elements_cache[ids["status"]].properties["geometry_coordinate_space"] = "screen_logical_px"

    stage.show(FRAME_C)
    action, prepared = _preview(stage, "canvas.replace_markup_image", from_frame_index=0, dx=3, dy=4)
    assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
    plan = prepared.preview_payload
    assert plan["to"]["existing_objects"] == 0
    assert [row["id"] for row in plan["excluded"]] == [ids["status"]]
    pixel = next(row for row in plan["objects"] if row["id"] == "feat_pixel")
    assert pixel["action"] == "move" and pixel["bounds_before"] is None
    assert pixel["bounds_after"] == {"x": 133, "y": 74, "w": 1, "h": 1}
    assert plan["consequences"]["source_frame"]["remaining_element_ids"] == [ids["status"]]
    assert plan["consequences"]["source_frame"]["released"] is False
    assert [row["edge_id"] for row in plan["consequences"]["relations_becoming_cross_frame"]] == [stage.association]
    _apply(stage, action, prepared)
    moved = canvas.features_cache["feat_pixel"]
    assert (moved.point.x, moved.point.y) == (133, 74) and moved.geometry is None
    assert moved.properties["geometry_source_frame_ref"] == FRAME_C
    assert canvas.elements_cache[ids["status"]].properties["geometry_source_frame_ref"] == FRAME_A
    # The target frame now holds markup: a later plan reports it.
    stage.show(FRAME_B)
    _a, later = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["status"])],
                         partial="clip", allow_family_split=True)
    assert later.error_code == "agent.canvas.no_change"  # the only object is excluded
    assert later.output_payload["excluded"][0]["id"] == ids["status"]


def test_reference_image_is_kept_and_compared_with_the_new_pixels(stage, monkeypatch):
    canvas, ids = stage.canvas, stage.ids

    def png(image):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        assert image.save(buffer, "PNG")
        return bytes(buffer.data())

    # The anchor (60,50,100,80) lands on (40,40,80,70) of frame B: the mark drawn there.
    same = png(stage.images[FRAME_B][0].copy(40, 40, 40, 30))
    other = png(_image(40, 30, "#ff0000"))
    partial = png(_image(10, 10, "#204080"))
    files = {hashlib.sha256(data).hexdigest(): data for data in (same, other, partial)}

    class Store:
        def read_bytes(self, ref, max_bytes):
            return files[ref.rsplit("/", 1)[-1].removesuffix(".png")]

    monkeypatch.setattr("screen_selector.cv.reference_assets.store_for_canvas", lambda _canvas: Store())
    stage.show(FRAME_B)
    expected = {}
    for data, outcome in ((same, (True, True)), (other, (True, False)), (partial, (False, None))):
        uri = REFERENCE_PREFIX + hashlib.sha256(data).hexdigest()
        binding = _binding(uri)
        anchor = canvas.elements_cache[ids["anchor"]]
        anchor.properties[BINDING_KEY] = binding
        anchor.properties[LIFECYCLE_KEY] = _lifecycle(binding, anchor.id)
        _a, prepared = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
        assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
        row = prepared.preview_payload["consequences"]["cv_bindings"][0]
        assert row["reference_policy"] == "kept"
        image = row["reference_images"][0]
        assert image["reference"] == uri
        assert (image["checked"], image.get("pixels_equal")) == outcome
        expected[uri] = image
    assert expected[REFERENCE_PREFIX + hashlib.sha256(same).hexdigest()]["similarity"] == 1.0
    assert expected[REFERENCE_PREFIX + hashlib.sha256(partial).hexdigest()]["reason"] == "size_differs_from_object"
    action, prepared = _preview(stage, "canvas.transfer_markup", targets=[_ref(ids["panel"])], dx=-20, dy=-10)
    _apply(stage, action, prepared)
    # The recipe, and so the reference the automation searches for, is unchanged.
    kept = canvas.elements_cache[ids["anchor"]].properties[BINDING_KEY]["params"]["template_path"]
    assert kept == REFERENCE_PREFIX + hashlib.sha256(partial).hexdigest()


def test_agent_turn_reads_canvas_first_and_applies_the_reviewed_plan(stage):
    """The catalog route shared by the built-in agent and an external MCP client."""
    commands, ids = stage.commands, stage.ids
    stage.show(FRAME_B)
    history = commands.history.stack.count()
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    arguments = {"targets": [_ref(ids["panel"])], "dx": -20, "dy": -10,
                 "expected_revision": commands.service.capture_turn_revision().digest}
    unread = session.invoke("canvas.transfer_markup", arguments)
    assert unread.payload["error_code"] == "agent.canvas.object_read_required"
    revision = session.invoke("canvas.inspect_objects", {}).payload["output"]["revision"]
    execution = session.invoke("canvas.transfer_markup", {**arguments, "expected_revision": revision})
    assert execution.payload["status"] == "preview", execution.payload
    assert commands.history.stack.count() == history
    proposal, = execution.proposed_actions
    unconfirmed = commands.runtime.apply_action(ActionRequest(
        kind=proposal["kind"], input_payload=proposal["input_payload"],
        preview_token=proposal["preview_token"], context=commands.context))
    assert unconfirmed.status == ActionStatus.BLOCKED  # review is required
    assert stage.canvas.elements_cache[ids["panel"]].properties["geometry_source_frame_ref"] == FRAME_A


def test_image_edit_transfer_uses_the_frame_rule_and_carries_cv_binding_and_feature_points(stage):
    """The shared mechanism: a crop of the shown frame keeps CV intent and feature points."""
    canvas, ids = stage.canvas, stage.ids
    saved_sha = "e" * 64
    button = canvas.elements_cache[ids["button"]]
    button.properties.update(geometry_source_sha256=saved_sha, geometry_source_revision=saved_sha)
    recipe = ImageEditRecipe((Crop(EditRect(40, 30, 320, 240)),))
    plan = plan_markup_transfer(canvas, source_token=SHA["a"], recipe=recipe, original_size=(400, 300),
                                from_frame_ref=FRAME_A, from_source_sha256=SHA["a"])
    # "button" carries the SHA of a saved file and is still an object of frame A.
    assert {item.subject.id for item in plan.items} == {*ids.values(), "feat_panel"}
    stage.show(FRAME_B)  # stands for the derived 320×240 frame
    result = apply_markup_transfer(canvas, plan, MarkupTransferDecision())
    assert ids["button"] in result.moved and result.cv_intents == {ids["anchor"]: "rebound"}
    anchor = canvas.elements_cache[ids["anchor"]]
    assert _bounds(anchor) == (20, 20, 60, 50)
    assert anchor.properties[BINDING_KEY]["source_sha256"] == "sha256:" + SHA["b"]
    assert anchor.properties[LIFECYCLE_KEY]["state"] == "stale"
    feature = canvas.features_cache["feat_panel"]
    assert (feature.geometry.x, feature.geometry.y) == (30, 70)
    assert (feature.target_point.x, feature.target_point.y) == (35, 75)
    assert feature.target_offset == {"dx": 5, "dy": 5}


def test_real_selector_window_moves_markup_between_captured_frames(qtbot, monkeypatch, tmp_path):
    """Real Capture identities: the frame a shot is bound to, Capture's delete guard, Undo."""
    from PySide6.QtGui import QPixmap

    from screen_selector.selector.application.element_commands import ElementCommandService
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget

        def shoot(color):
            previous = getattr(canvas.image_source, "frame_ref", None)
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: canvas.image_source is not None
                            and canvas.image_source.frame_ref != previous
                            and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
            return str(canvas.image_source.frame_ref)

        first = shoot("#e6e6e6")
        token = canvas.geometry_source_revision_token()
        parent = ScreenElement(100, 80, 300, 200, name="panel", properties={
            **source_properties(canvas), "geometry_source_revision": token})
        child = ScreenElement(120, 100, 180, 140, name="button", properties={
            **source_properties(canvas), "geometry_source_revision": token})
        canvas.create_element(parent)
        canvas.create_element(child)
        assert canvas._relation_service().establish_hierarchy(parent.id, child.id) is not None
        guard = capture.controller._timeline_markup_references
        assert guard([(0, 0)])["element_ids"] == sorted([parent.id, child.id])

        second = shoot("#d2d2e6")
        assert second != first
        service = ElementCommandService(canvas)
        adapter = CanvasMarkupTransferAgentAdapter(canvas, element_commands=service)
        spec = _spec("canvas.replace_markup_image")
        action = ActionRequest(spec.kind, {
            "expected_revision": service.inspect_objects({})["revision"], "from_frame_index": 0, "dx": 5})
        prepared = adapter.preview(action, spec)
        assert prepared.status == ActionStatus.PREVIEW, (prepared.error_code, prepared.output_payload)
        plan = prepared.preview_payload
        assert plan["from"]["frame_ref"] == first and plan["from"]["frame_indices"] == [0]
        assert plan["to"]["frame_ref"] == second and plan["to"]["frame_index"] == 1
        assert plan["consequences"]["source_frame"]["released"] is True
        history = window.project_undo_service.stack.count()
        applied = adapter.apply(replace(action, confirmed=True, preview_token=prepared.preview_token), spec)
        assert applied.status == ActionStatus.APPLIED, (applied.error_code, applied.output_payload)
        assert window.project_undo_service.stack.count() == history + 1
        moved = canvas.elements_cache[parent.id]
        assert (moved.x1, moved.y1, moved.x2, moved.y2) == (105, 80, 305, 200)
        assert moved.properties["geometry_source_frame_ref"] == second
        assert canvas.elements_cache[child.id].parent_id == parent.id
        # Capture's own guard: the first frame is free, the second holds the markup.
        assert guard([(0, 0)]) == {"element_ids": [], "feature_ids": []}
        assert guard([(1, 1)])["element_ids"] == sorted([parent.id, child.id])
        canvas.update_view()
        assert {parent.id, child.id} <= set(canvas.view.elements_to_draw)

        # Save while the target frame is shown: the moved objects are its objects.
        import json
        project = tmp_path / "saved" / "project.json"
        project.parent.mkdir()
        assert canvas.data_manager.save_annotations(str(project)), canvas.data_manager.current_save_diagnostics
        saved = json.loads(project.read_text(encoding="utf-8"))
        rows = {row["id"]: row for row in saved["gui_elements"]}
        assert rows[parent.id]["properties"]["geometry_source_frame_ref"] == second
        assert rows[child.id]["parent_id"] == parent.id
        used = [set(row.get("used_by", {}).get("element_ids", ())) for row in saved["source_images"]]
        assert {parent.id, child.id} in used
        after_save = canvas.elements_cache[parent.id]
        assert after_save.properties["geometry_source_frame_ref"] == second
        assert guard([(0, 0)]) == {"element_ids": [], "feature_ids": []}

        assert window.project_undo_service.undo().ok
        assert canvas.elements_cache[parent.id].properties["geometry_source_frame_ref"] == first
        assert guard([(0, 0)])["element_ids"] == sorted([parent.id, child.id])
    finally:
        window._closing_for_update = True
        window.close()


def test_transfer_texts_are_translated_in_the_contexts_the_code_uses(qapp):
    """A text is found only under the context its call resolves to at run time."""
    from pathlib import Path

    from PySide6.QtCore import QTranslator

    from ai_agent.adapters import canvas_markup_transfer as adapter_module
    from ai_agent.ui.canvas_change_details import _markup_transfer_lines, canvas_change_title
    from screen_selector.selector.application.element_commands import ElementCommandError

    def cyrillic(text):
        return any("а" <= letter.lower() <= "я" for letter in text)

    def preview(released):
        return {
            "from": {"frame_indices": [] if released else [0]}, "to": {"frame_index": 1, "size": [100, 50]},
            "counts": {"move": 3, "clip": 1, "fit": 0, "keep": 0, "delete": 0, "excluded": 2},
            "offset": {"dx": 4, "dy": -2},
            "consequences": {
                "hierarchy_split_count": 1, "relations_becoming_cross_frame_count": 2, "cv_binding_count": 1,
                "cv_bindings": [{"reference_images": [{"checked": True, "pixels_equal": False}]}],
                "feature_assets_stale": ["a"], "clip_groups_to_review": ["g"],
                "source_frame": {"released": released, "remaining_count": 5}},
        }

    root = Path(__file__).resolve().parents[1] / "i18n"
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(root / f"{locale}_auto.qm"))
        qapp.installTranslator(translator)
        try:
            texts = [spec.title for spec in canvas_markup_transfer_specs()]
            texts += [canvas_change_title(kind) for kind in ("canvas.transfer_markup", "canvas.replace_markup_image")]
            texts += [adapter_module.markup_transfer_error_message(ElementCommandError(code, ""))
                      for code in (*adapter_module._ERROR_MESSAGES, "unknown_code")]
            texts += _markup_transfer_lines(preview(False)) + _markup_transfer_lines(preview(True))
            texts += [qapp.translate(context, source) for context, source in (
                ("MarkupFrameTransfer", "Перенести разметку на другой кадр"),
                ("MarkupFrameTransfer", "Заменить изображение под разметкой"),
                ("ImageEditMarkupTransfer", "Перенести разметку на изменённый кадр"),
                ("ImageEditMarkupTransfer", "у объекта нет геометрии"),
                ("CaptureTimelineCommands", "Изображения добавлены в таймлайн"),
                ("CaptureTimelineCommands", "Удалить клипы таймлайна"),
                ("ApplicationTestLabCatalog", "Разметка: замена изображения под разметкой кадра"),
                ("ApplicationTestLabCatalog", "Снимок экрана на таймлайн"),
                ("ApplicationTestLabCatalog", "Снимок экрана: выбор на экране"))]
            assert all(texts) and not any(cyrillic(text) for text in texts), (
                locale, [text for text in texts if not text or cyrillic(text)])
        finally:
            qapp.removeTranslator(translator)
