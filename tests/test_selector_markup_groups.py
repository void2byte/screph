from __future__ import annotations

from screen_selector.selector.ui.canvas.adapters.mutation_scope import CanvasMutationScope
from screen_selector.selector.ui.canvas.features.store import FeatureStoreCommands

from types import MethodType, SimpleNamespace

import pytest

from schemas.project_validation import canonical_project_schema_validator

from screen_selector.cv.candidate_to_markup import (
    CandidateToMarkupConfig,
    CandidateToMarkupPatch,
    canonical_markup_target_revision,
    prepare_candidate_to_markup_apply,
    preview_candidate_to_markup_apply,
)
from screen_selector.selector.application.markup_group_service import (
    MarkupGroupService,
)
from screen_selector.selector.domain.markup_groups import (
    MarkupGroup,
    MarkupGroupMember,
)
from screen_selector.selector.persistence.project_domain_payload_loader import (
    ProjectDomainPayloadLoader,
)
from screen_selector.selector.persistence.serializers import (
    markup_group_from_dict,
    markup_group_to_dict,
)
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.features.controller import (
    FeatureController,
)


def _group(*, group_id: str = "track_1", members=("element_1", "element_2")):
    return MarkupGroup(
        id=group_id,
        name="Tracked object",
        group_kind="track",
        members=tuple(
            MarkupGroupMember(
                target_kind="element",
                target_ref=member_id,
                role="observation",
                sequence_index=index,
            )
            for index, member_id in enumerate(members)
        ),
        type_namespace="screph.uav",
        type_catalog_id="uav",
        type_id="TRACK_GROUP",
        properties={"operator_tag": "keep"},
    )


def _config() -> CandidateToMarkupConfig:
    return CandidateToMarkupConfig(
        cv_mode="uav",
        schema_version="uav-markup-promotion.v2",
        source_property="uav_markup_promotion",
        element_id_prefix="uav",
        default_name_prefix="UAV",
        allowed_geometry_spaces=("frame_px",),
    )


def _patch(group: MarkupGroup, *, operation="create", expected_revision=""):
    return CandidateToMarkupPatch(
        target=group,
        source_ref=SimpleNamespace(markup_candidate_id="candidate_track_1"),
        review_decision=SimpleNamespace(decision_id="decision_track_1"),
        config=_config(),
        operation=operation,
        expected_target_revision=expected_revision,
    ).to_project_patch()


def test_markup_group_model_and_serializer_preserve_typed_members() -> None:
    group = _group()

    restored = markup_group_from_dict(markup_group_to_dict(group))

    assert restored == group
    assert [member.ref for member in restored.members] == [
        ("element", "element_1"),
        ("element", "element_2"),
    ]
    with pytest.raises(ValueError, match="member refs must be unique"):
        _group(members=("element_1", "element_1"))
    invalid_payload = markup_group_to_dict(group)
    invalid_payload["members"].append("not-an-object")
    with pytest.raises(ValueError, match="member payload must be an object"):
        markup_group_from_dict(invalid_payload)


def test_markup_group_service_rejects_dangling_members_and_supports_update() -> None:
    groups = {}
    service = MarkupGroupService(
        groups_map=groups,
        elements_map={"element_1": object(), "element_2": object()},
        features_map={},
    )

    service.add(_group())
    updated = _group(members=("element_2",))
    updated.name = "Updated track"
    service.update(updated)

    assert groups["track_1"].name == "Updated track"
    with pytest.raises(ValueError, match="missing members"):
        service.add(_group(group_id="track_missing", members=("unknown",)))

    corrupted = _group(group_id="corrupted")
    corrupted.members = ()
    with pytest.raises(ValueError, match="requires at least one"):
        service.add(corrupted)


def test_markup_group_service_guards_previous_and_proposed_members() -> None:
    guarded_refs = []

    def guard(refs, *, operation):
        guarded_refs.append((list(refs), operation))
        return True

    groups = {"track_1": _group(members=("element_1",))}
    service = MarkupGroupService(
        groups_map=groups,
        elements_map={"element_1": object(), "element_2": object()},
        features_map={},
        mutation_guard=guard,
    )

    service.update(_group(members=("element_2",)))

    assert guarded_refs == [
        (
            [("element", "element_1"), ("element", "element_2")],
            "update_markup_group",
        )
    ]


def test_canvas_blocks_deleting_a_canonical_group_member() -> None:
    canvas = SimpleNamespace(markup_groups_cache={"track_1": _group()})

    assert (
        CanvasController.require_group_member_delete_allowed(
            canvas,
            "element",
            "element_1",
        )
        is False
    )
    assert (
        CanvasController.require_group_member_delete_allowed(
            canvas,
            "element",
            "unreferenced",
        )
        is True
    )


def test_canvas_group_api_rolls_back_when_project_change_marking_fails() -> None:
    published = []
    autosaves = []

    class _Signal:
        def emit(self):
            published.append("changed")

    canvas = SimpleNamespace(
        markup_groups_cache={},
        elements_cache={"element_1": object(), "element_2": object()},
        features_cache={},
        require_objects_unlocked=lambda _refs, *, operation: True,
        main_window_logic=SimpleNamespace(
            mark_dirty=lambda: (_ for _ in ()).throw(RuntimeError("mark failed"))
        ),
        update_view=lambda: None,
        markup_groups_changed_signal=_Signal(),
        data_manager=SimpleNamespace(
            trigger_auto_save=lambda: autosaves.append("autosave")
        ),
    )
    canvas.mutation_scope = CanvasMutationScope(canvas)
    for name in (
        "mark_canonical_markup_dirty",
        "_markup_group_service",
        "_prepare_markup_group_change",
        "_refresh_after_markup_group_rollback",
    ):
        setattr(canvas, name, MethodType(getattr(CanvasController, name), canvas))

    with pytest.raises(RuntimeError, match="mark failed"):
        CanvasController.add_group(canvas, _group())
    assert canvas.markup_groups_cache == {}
    assert published == []
    assert autosaves == []

    original = _group(members=("element_1",))
    canvas.markup_groups_cache[original.id] = original
    with pytest.raises(RuntimeError, match="mark failed"):
        CanvasController.update_group(
            canvas,
            _group(members=("element_2",)),
        )
    assert canvas.markup_groups_cache[original.id] == original

    with pytest.raises(RuntimeError, match="mark failed"):
        CanvasController.remove_group(canvas, original.id)
    assert canvas.markup_groups_cache[original.id] == original
    assert published == []
    assert autosaves == []


def test_canvas_group_api_publishes_only_after_commit() -> None:
    events = []

    class _Signal:
        def emit(self):
            events.append("signal")

    canvas = SimpleNamespace(
        markup_groups_cache={},
        elements_cache={"element_1": object(), "element_2": object()},
        features_cache={},
        require_objects_unlocked=lambda _refs, *, operation: True,
        main_window_logic=SimpleNamespace(
            mark_dirty=lambda: events.append("dirty")
        ),
        update_view=lambda: events.append("view"),
        markup_groups_changed_signal=_Signal(),
        data_manager=SimpleNamespace(
            trigger_auto_save=lambda: events.append("autosave")
        ),
    )
    canvas.mutation_scope = CanvasMutationScope(canvas)
    for name in (
        "mark_canonical_markup_dirty",
        "_markup_group_service",
        "_prepare_markup_group_change",
        "_refresh_after_markup_group_rollback",
    ):
        setattr(canvas, name, MethodType(getattr(CanvasController, name), canvas))

    CanvasController.add_group(canvas, _group())

    assert "track_1" in canvas.markup_groups_cache
    assert events == ["view", "dirty", "signal", "autosave"]


def test_canvas_typed_remove_apis_support_shared_apply_rollback() -> None:
    events = []
    elements = {"element_1": object()}

    class _Graph:
        def __init__(self):
            self.elements = elements

        def remove_element(self, target_ref):
            self.elements.pop(target_ref)
            events.append(f"graph-remove:{target_ref}")
            return True

    class _Signal:
        def emit(self):
            events.append("element-signal")

    canvas = SimpleNamespace(
        elements_cache=elements,
        last_roi_element_id="",
        graph_manager=_Graph(),
        require_group_member_delete_allowed=lambda *_args: True,
        require_objects_unlocked=lambda *_args, **_kwargs: True,
        _prune_selection_set=lambda **_kwargs: False,
        update_view=lambda: events.append("view"),
        elements_changed_signal=_Signal(),
        data_manager=SimpleNamespace(
            trigger_auto_save=lambda: events.append("autosave")
        ),
        feature_controller=SimpleNamespace(
            remove_feature_programmatically=lambda target_ref: SimpleNamespace(
                ok=True,
                error="",
            )
        ),
    )

    CanvasController.remove_element(canvas, "element_1")
    CanvasController.remove_feature(canvas, "feature_1")

    assert elements == {}
    assert events == [
        "graph-remove:element_1",
        "view",
        "element-signal",
        "autosave",
    ]


def test_programmatic_feature_rollback_does_not_append_user_history() -> None:
    emitted = []

    class _Signal:
        def emit(self, target_ref):
            emitted.append(target_ref)

    controller = SimpleNamespace(
        _delete_feature_without_history=lambda target_ref: SimpleNamespace(
            ok=True,
            subject_id=target_ref,
        ),
        _record_feature_lifecycle_result=lambda _result: (_ for _ in ()).throw(
            AssertionError("rollback must not append user lifecycle history")
        ),
        context=SimpleNamespace(events=SimpleNamespace(feature_removed=_Signal())),
    )

    result = FeatureStoreCommands.remove_feature_programmatically(
        controller,
        "feature_1",
    )

    assert result.ok is True
    assert emitted == ["feature_1"]


def test_group_apply_preview_create_update_revision_and_member_validation() -> None:
    elements = {"element_1": object(), "element_2": object()}
    canvas = SimpleNamespace(
        elements_map=elements,
        elements_cache=elements,
        features_map={},
        markup_groups_cache={},
    )
    create_patch = _patch(_group())

    create_plan = prepare_candidate_to_markup_apply(create_patch, canvas=canvas)

    assert create_plan.target_kind == "group"
    assert create_plan.group.properties["markup_ref"] == {
        "schema_version": "screph-canonical-markup-ref.v1",
        "target_kind": "group",
        "target_ref": "track_1",
        "group_id": "track_1",
        "group_kind": "track",
        "type_namespace": "screph.uav",
        "type_catalog_id": "uav",
        "type_id": "TRACK_GROUP",
    }
    assert create_plan.preview["diff"]["create_groups"][0]["id"] == "track_1"

    existing = create_plan.group
    existing.properties["selector_note"] = "preserve"
    canvas.markup_groups_cache[existing.id] = existing
    proposed = _group(members=("element_2",))
    proposed.name = "Refined track"
    update_patch = _patch(
        proposed,
        operation="update",
        expected_revision=canonical_markup_target_revision(existing),
    )
    update_plan = prepare_candidate_to_markup_apply(update_patch, canvas=canvas)

    assert update_plan.group.name == "Refined track"
    assert update_plan.group.properties["selector_note"] == "preserve"
    assert [item.target_ref for item in update_plan.group.members] == ["element_2"]
    assert "members" in update_plan.preview["changed_fields"]

    missing_member_preview = preview_candidate_to_markup_apply(
        _patch(_group(group_id="missing", members=("unknown",))),
        canvas=canvas,
    )
    assert missing_member_preview["state"] == "blocked"
    assert missing_member_preview["blockers"] == [
        "group_member_missing:element:unknown"
    ]


def test_project_loader_restores_groups_only_after_canonical_members_exist() -> None:
    group_payload = markup_group_to_dict(_group())
    canvas = SimpleNamespace(
        elements_map={"element_1": object(), "element_2": object()},
        features_map={},
        markup_groups_map={},
    )
    loader = ProjectDomainPayloadLoader(
        canvas_controller=canvas,
        features_data={},
        feature_matches_data={},
    )

    assert loader.load_markup_groups([group_payload]) is True
    assert canvas.markup_groups_map["track_1"].type_id == "TRACK_GROUP"

    missing_canvas = SimpleNamespace(
        elements_map={"element_1": object()},
        features_map={},
        markup_groups_map={},
    )
    missing_loader = ProjectDomainPayloadLoader(
        canvas_controller=missing_canvas,
        features_data={},
        feature_matches_data={},
    )
    missing_loader.load_markup_groups([group_payload])
    assert missing_canvas.markup_groups_map == {}
    assert missing_loader.load_report.errors[0]["message"] == (
        "markup_group_load_failed"
    )


def test_project_schema_accepts_canonical_markup_groups() -> None:
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": "00000000-0000-4000-8000-000000000204",
            "name": "groups",
            "version": "1",
            "annotation_timestamp": "2026-07-10T00:00:00Z",
        },
        "artifact_root": "artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "markup_groups": [markup_group_to_dict(_group())],
    }

    canonical_project_schema_validator().validate(payload)
