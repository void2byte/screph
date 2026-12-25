"""One lookup of a Canvas object by its short number or permanent key for every agent action."""

from dataclasses import replace

import pytest
from PySide6.QtGui import QImage

from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.redaction import redact_context_payload
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_ai_agent_canvas_activation import activation  # noqa: F401 - real activation owner
from tests.test_ai_agent_cv_saved_binding import apply as apply_binding, preview as preview_binding
from tests.test_ai_agent_cv_saved_binding import saved, spec as binding_spec  # noqa: F401
from tests.test_ai_agent_element_commands import commands  # noqa: F401 - shared real owner fixture
from tests.test_markup_frame_transfer import FRAME_A, FRAME_B, FRAME_C, stage  # noqa: F401


@pytest.fixture
def board(commands):
    """Every element on the shown image; element "1" is an area."""
    canvas = commands.canvas
    image = QImage(200, 200, QImage.Format.Format_RGBA8888)
    image.fill(0)
    canvas.image_source = CanvasImageSource.from_qimage(image)
    token = canvas.geometry_source_revision_token()
    for element in canvas.elements_cache.values():
        element.properties["geometry_source_revision"] = token
    mark_as_selection_area(canvas.elements_cache["1"])
    return commands


def _key(commands, identity):
    return commands.canvas.elements_cache[identity].uuid_val


def _run(commands, kind, arguments, *, apply_with=None):
    """Preview an action, then apply it; both through the agent runtime."""
    revision = commands.service.inspect_objects({})["revision"]
    request = ActionRequest(kind, {"expected_revision": revision, **arguments}, commands.context)
    prepared = commands.runtime.preview_action(request)
    if prepared.status is not ActionStatus.PREVIEW:
        return prepared, prepared
    final = {"expected_revision": revision, **(apply_with or arguments)}
    return prepared, commands.runtime.apply_action(replace(
        request, input_payload=final, confirmed=True, preview_token=prepared.preview_token))


def _ref(identity, kind="element"):
    return {"object_kind": kind, "id": identity}


ACTIONS = {
    "canvas.move_objects": lambda name: {"targets": [_ref(name("2")), _ref("feat_1", "feature")], "dx": 5, "dy": 7},
    "canvas.set_object_bbox": lambda name: {"target": _ref(name("2")), "bbox": {"x": 9, "y": 8, "w": 7, "h": 6}},
    "canvas.align_objects": lambda name: {
        "targets": [_ref(name("1")), _ref(name("3"))], "anchor": _ref(name("1")), "edge": "left"},
    "canvas.distribute_objects": lambda name: {
        "targets": [_ref(name("1")), _ref(name("2")), _ref(name("3"))], "axis": "x"},
    "canvas.set_annotation": lambda name: {"subject_id": name("2"), "text": "Кнопка запуска"},
    "canvas.create_relation": lambda name: {
        "source": {"kind": "element", "id": name("1")}, "target": {"kind": "element", "id": name("2")},
        "relation_type": "hierarchy"},
    "canvas.assign_feature_owner": lambda name: {"feature_id": "feat_1", "area_id": name("1")},
}


def _state(canvas):
    return {
        "elements": {identity: (item.geometry_v1.bounds, item.description_human, item.parent_id)
                     for identity, item in canvas.elements_cache.items()},
        "features": {identity: (item.geometry.geometry_v1.bounds, item.owner_element_id)
                     for identity, item in canvas.features_cache.items()},
        "relations": sorted((edge.source.id, edge.target.id) for edge in canvas.edges_map.values()),
    }


@pytest.mark.parametrize("kind", ACTIONS)
def test_the_permanent_key_and_the_number_name_the_same_object(board, kind):
    if kind == "canvas.distribute_objects":
        right = board.canvas.elements_cache["1"].geometry_v1.bounds.right
        for identity, left in (("2", right + 10), ("3", right + 33)):  # gaps of 10 and 20 become 15 each
            item = board.canvas.elements_cache[identity]
            item.geometry_v1 = item.geometry_v1.translated(left, 0)
    before = _state(board.canvas)
    by_number = ACTIONS[kind](lambda identity: identity)
    by_key = ACTIONS[kind](lambda identity: _key(board, identity))
    prepared, applied = _run(board, kind, by_number)
    assert applied.status is ActionStatus.APPLIED, applied
    changed = _state(board.canvas)
    assert changed != before
    assert board.history.undo().ok and _state(board.canvas) == before

    prepared_by_key, applied = _run(board, kind, by_key)
    assert applied.status is ActionStatus.APPLIED, applied
    assert _state(board.canvas) == changed
    # Answers name the object by its number in the open project.
    for name in ("changes", "subject_id", "detached_edge_ids", "source", "target", "after_owner_id"):
        assert prepared_by_key.preview_payload.get(name) == prepared.preview_payload.get(name)


def test_an_action_prepared_by_key_applies_by_number(board):
    prepared, applied = _run(
        board, "canvas.move_objects", {"targets": [_ref(_key(board, "2"))], "dx": 5, "dy": 0},
        apply_with={"targets": [_ref("2")], "dx": 5, "dy": 0})
    assert applied.status is ActionStatus.APPLIED, applied
    assert board.canvas.elements_cache["2"].x1 == 5


def test_a_query_accepts_keys_and_numbers_together(board):
    result = board.service.query({"element_ids": [_key(board, "2"), "3", "2"]})
    assert [row["id"] for row in result["elements"]] == ["2", "3"]
    token, preview = board.service.prepare(result["query_ref"], "lock", {"locked": True})
    assert preview["element_ids"] == ["2", "3"]
    board.service.apply(token, result["query_ref"], "lock", {"locked": True})
    assert {identity for _, identity in board.canvas.locked_canvas_objects} == {"2", "3"}


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_deleted_or_foreign_object_is_refused_and_nothing_changes(board, kind):
    """A new frame with the same name in the same place is not the deleted one."""
    canvas = board.canvas
    deleted = {"canvas.align_objects": "3", "canvas.assign_feature_owner": "1"}.get(kind, "2")
    old, key = canvas.elements_cache[deleted], _key(board, deleted)
    twin = ScreenElement(old.x1, old.y1, old.x2, old.y2, id="5", name=old.name, properties=dict(old.properties))
    feature = canvas.features_cache["feat_1"]
    assert canvas.delete_subjects((SelectionSubject.element(deleted),))
    canvas.features_cache["feat_1"] = feature  # an area takes its feature with it
    canvas.graph_manager.add_element(twin)
    before = _state(canvas)
    for name in (key, deleted, old.name):
        prepared, _ = _run(board, kind, ACTIONS[kind](
            lambda identity: name if identity == deleted else identity))
        assert prepared.status is ActionStatus.BLOCKED
        assert prepared.error_code == "agent.canvas.missing_subject"
        assert name in prepared.output_payload["reason"]
    assert _state(canvas) == before


def test_two_frames_with_one_key_are_refused_until_named_by_number(board):
    canvas = board.canvas
    canvas.elements_cache["3"].uuid_val = _key(board, "2")
    prepared, _ = _run(board, "canvas.move_objects", {"targets": [_ref(_key(board, "2"))], "dx": 1, "dy": 0})
    assert prepared.error_code == "agent.canvas.ambiguous_subject"
    _, applied = _run(board, "canvas.move_objects", {"targets": [_ref("3")], "dx": 1, "dy": 0})
    assert applied.status is ActionStatus.APPLIED


def test_features_relations_and_groups_are_named_by_their_permanent_id(board):
    from screen_selector.selector.application.canvas_object_inventory import resolve_object
    from screen_selector.selector.application.element_commands import ElementCommandError
    from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember

    canvas = board.canvas
    relation = canvas._relation_service().establish_hierarchy("1", "2")
    canvas.markup_groups_map["group-1"] = MarkupGroup(
        "group-1", "Buttons", members=(MarkupGroupMember("element", "2"),))
    for kind, identity in (("feature", "feat_1"), ("edge", relation.id), ("group", "group-1")):
        assert resolve_object(canvas, kind, identity) == identity
        with pytest.raises(ElementCommandError) as refused:
            resolve_object(canvas, kind, "elsewhere")
        assert refused.value.code == "missing_subject"
    # A key names an object of its own kind only.
    with pytest.raises(ElementCommandError):
        resolve_object(canvas, "feature", _key(board, "2"))


def test_activation_accepts_the_permanent_key(activation):
    canvas = activation.canvas
    key = canvas.elements_cache["2"].uuid_val
    commands = activation.adapter.commands
    arguments = {"object_kind": "element", "subject_id": key,
                 "expected_revision": commands.inspect_objects({})["revision"]}
    token, preview = activation.adapter.activation.prepare(arguments)
    assert preview["subject_id"] == "2"
    # The preview named the object by its number, so the agent may apply with it.
    assert activation.adapter.activation.apply(token, {**arguments, "subject_id": "2"})["subject_id"] == "2"
    assert canvas.selection_subject == SelectionSubject.element("2")


def test_a_cv_action_answers_about_a_deleted_object_like_the_canvas_ones(saved):
    actions, _panel, args, _binding, _canvas = saved
    kind = "cv.inspect_bound_workflow"
    read = actions.dispatch(ActionRequest(kind, {
        "subject_id": "gone", "expected_canvas_revision": args["expected_canvas_revision"]}),
        binding_spec(kind), ActionStatus.APPLIED)
    assert read.error_code == "agent.canvas.missing_subject" and "gone" in read.output_payload["reason"]


def test_a_saved_scheme_is_read_and_restored_by_key(saved):
    actions, _panel, args, binding, canvas = saved
    key = canvas.elements_cache[args["subject_id"]].uuid_val
    kind = "cv.inspect_bound_workflow"
    read = actions.dispatch(ActionRequest(kind, {
        "subject_id": key, "expected_canvas_revision": args["expected_canvas_revision"]}),
        binding_spec(kind), ActionStatus.APPLIED)
    assert read.status is ActionStatus.APPLIED, read.message
    assert read.output_payload["subject_id"] == args["subject_id"]
    by_key = {**args, "subject_id": key}
    prepared = preview_binding(actions, by_key)
    assert prepared.status is ActionStatus.PREVIEW, prepared.message
    assert apply_binding(actions, by_key, prepared).status is ActionStatus.APPLIED


def test_markup_moves_to_another_frame_by_key(stage):
    from tests.test_markup_frame_transfer import _apply, _preview

    canvas, ids = stage.canvas, stage.ids
    stage.show(FRAME_B)
    key = canvas.elements_cache[ids["status"]].uuid_val
    action, prepared = _preview(stage, "canvas.transfer_markup", targets=[
        _ref(key), _ref(ids["status"])], dx=-40, dy=0)
    assert prepared.status is ActionStatus.PREVIEW, prepared
    named = replace(action, input_payload={**action.input_payload, "targets": [_ref(ids["status"])] * 2})
    result = _apply(stage, named, prepared)
    assert result.output_payload["moved"] == [ids["status"]]
    assert canvas.elements_cache[ids["status"]].properties["geometry_source_frame_ref"] == FRAME_B


def test_reading_names_the_key_the_description_and_the_frame(stage):
    canvas, ids, service = stage.canvas, stage.ids, stage.commands.service
    canvas.elements_cache[ids["button"]].description_human = "Кнопка запуска"
    canvas.elements_cache[ids["status"]].description_human = "x" * 5000
    canvas.edges_map[stage.association].description = "Нажать и ждать"
    stage.show(FRAME_C)
    on_c = stage.element("late", (10, 10, 30, 30))
    page = service.inspect_objects({})
    assert redact_context_payload(page).payload == page  # an agent without image consent reads the same
    rows = {(row["object_kind"], row["id"]): row for row in page["objects"]}
    button = rows["element", ids["button"]]
    assert button["key"] == canvas.elements_cache[ids["button"]].uuid_val
    assert button["description"] == "Кнопка запуска" and "description_truncated" not in button
    assert button["placed_frame"] == {"frame_ref": FRAME_A, "clip_id": "clip_a", "frame_index": 0}
    status = rows["element", ids["status"]]
    assert len(status["description"]) == 1000 and status["description_truncated"] is True
    assert rows["element", on_c]["placed_frame"] == {"frame_ref": FRAME_C, "clip_id": "clip_c", "frame_index": 2}
    assert rows["element", "2"]["placed_frame"] is None  # drawn on an image outside the timeline
    mark = rows["feature", "feat_panel"]
    assert mark["key"] == "feat_panel" and mark["placed_frame"]["frame_index"] == 0
    relation = rows["edge", stage.association]
    assert relation["key"] == stage.association and relation["description"] == "Нажать и ждать"

    found = service.query({"element_ids": [ids["button"]]})["elements"][0]
    assert {name: found[name] for name in ("key", "description", "placed_frame")} == {
        name: button[name] for name in ("key", "description", "placed_frame")}
    features = stage.commands.runtime.action_router.adapters["canvas_features"].commands.inspect({})["features"]
    assert next(row for row in features if row["id"] == "feat_panel")["placed_frame"] == mark["placed_frame"]


def test_a_source_frame_placed_twice_lists_every_number(stage):
    from screen_selector.capture.domain.temporal_identity import TimelineMappingService

    def clip(name, asset, start):
        return {"clip_id": name, "asset_id": f"asset_{asset}", "asset_revision_id": f"rev_{asset}",
                "start_frame": start, "end_frame": start, "source_start_frame": 0, "frame_count": 1}

    clips = [clip("first", "a", 0), clip("middle", "b", 1), clip("again", "a", 2)]
    stage.manager.timeline_mapping_service = lambda: TimelineMappingService(
        timeline_id="timeline_1", timeline_revision=1, clips=clips)

    def frame():
        rows = stage.commands.service.query({"element_ids": [stage.ids["button"]]})["elements"]
        return rows[0]["placed_frame"]

    stage.manager.current_frame = 1
    assert frame() == {"frame_ref": FRAME_A, "clip_id": "first", "frame_index": 0, "frame_indices": [0, 2]}
    stage.manager.current_frame = 2  # the person looks at the second placement
    assert frame()["frame_index"] == 2 and frame()["clip_id"] == "again"
    clips.clear()  # the frame left the timeline, its address stays
    assert frame() == {"frame_ref": FRAME_A, "clip_id": None, "frame_index": None}


def test_a_task_reads_its_selection_and_its_receipts_by_key(commands):
    """A key passed after a read by number still refers to the read object."""
    key = _key(commands, "2")
    context = replace(commands.context, metadata={"selected_element_ids": ["2", "3"]})
    session = commands.runtime.create_tool_session(commands.request, context)
    result = session.invoke("canvas.query_elements", {"selected_only": True, "element_ids": [key]})
    assert [row["id"] for row in result.payload["output"]["elements"]] == ["2"]
    gone = session.invoke("canvas.query_elements", {"selected_only": True, "element_ids": [key, "gone"]}).payload
    assert gone["error_code"] == "agent.canvas.missing_subject" and "gone" in gone["output"]["reason"]
    malformed = session.invoke("canvas.query_elements", {"selected_only": True, "element_ids": [["2"]]})
    assert malformed.payload["error_code"] == "agent.invalid_tool_arguments"

    digest, revision = "d" * 64, "e" * 64
    session._canvas_object_revisions.add(revision)
    session._cv_workflow_revisions.add(revision)
    kind, read = "cv.restore_bound_workflow", "cv.inspect_bound_workflow"
    for name in (kind, read):
        session._available_specs[name] = session._specs[name] = binding_spec(name)
    session._adapters["cv"] = commands.runtime.action_router.adapters["cv"]
    commands.runtime.preview_action = lambda request: ActionResult.blocked(
        kind=request.kind, competence="cv", code="reached.owner", message="")
    commands.runtime.apply_action = lambda request: ActionResult(
        status=ActionStatus.APPLIED, kind=request.kind, competence="cv", output_payload={
            "subject_id": "2", "subject_key": key, "binding_digest": digest, "canvas_revision": revision})
    session.invoke(read, {"subject_id": "2", "expected_canvas_revision": revision})
    arguments = {"subject_id": key, "expected_binding_digest": digest,
                 "expected_cv_revision": revision, "expected_canvas_revision": revision}
    assert session.invoke(kind, arguments).payload["error_code"] == "reached.owner"
    foreign = session.invoke(kind, {**arguments, "subject_id": _key(commands, "3")})
    assert foreign.payload["error_code"] == "agent.cv.binding_read_required"
