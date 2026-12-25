from ui_common import notifications

from types import SimpleNamespace as _SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ElementType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.selection_area import (
    is_selection_area,
    mark_as_selection_area,
)
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)
from screen_selector.selector.domain.semantic_command_audit import (
    semantic_source_text_reference,
)


def SimpleNamespace(**kwargs):
    namespace = _SimpleNamespace(**kwargs)
    namespace._require_object_unlocked = lambda *_args, **_kwargs: True
    namespace._asset_repair_issue_codes = InfoPanelController._asset_repair_issue_codes
    namespace._source_repair_issue_codes = InfoPanelController._source_repair_issue_codes
    namespace._select_next_asset_repair_issue = (
        lambda: InfoPanelController._select_next_asset_repair_issue(namespace)
    )
    namespace._set_feature_repair_result = (
        lambda result, feature_id: InfoPanelController._set_feature_repair_result(
            namespace,
            result,
            feature_id,
        )
    )
    return namespace


def test_info_panel_semantic_element_type_marks_selection_area():
    element = ScreenElement(0, 0, 20, 20, id="12")
    refresh_calls = []
    changed = []
    controller = SimpleNamespace(
        _release_frame_capture_element=lambda _element_id, *, reason: bool(reason),
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        _selection_area_service=lambda: SimpleNamespace(
            mark_membership_stale_for_element=lambda element_id, reason: refresh_calls.append(
                (element_id, reason)
            )
        ),
        _mark_selection_area_changed=lambda element_id: changed.append(element_id),
    )

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "selection_area",
        source_text="Это область выделения элементов",
        reason="test_semantic",
    )

    assert result is True
    assert element.element_type == ElementType.SELECTION_AREA
    assert is_selection_area(element)
    assert refresh_calls == [("12", "test_semantic")]
    assert changed == ["12"]
    history = element.properties["semantic_command_history"]
    assert len(history) == 1
    assert history[0]["action"] == "set_element_type"
    assert "source_text" not in history[0]
    assert history[0]["source_text_preview"] == "Это область выделения элементов"
    assert history[0]["source_text_sha256"] == semantic_source_text_reference(
        "Это область выделения элементов"
    )["source_text_sha256"]
    assert history[0]["before"]["element_type"] == "generic"
    assert history[0]["after"]["element_type"] == "selection_area"


def test_info_panel_feature_owner_attach_request_uses_selected_element():
    statuses = []
    updated = []
    feature = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
    )

    def attach(feature_id):
        feature.owner_element_id = "element_1"
        return feature_id == feature.id

    controller = SimpleNamespace(
        tr=lambda text: text,
        current_selected_feature_id=feature.id,
        main_window=SimpleNamespace(
            update_status_bar=statuses.append,
            canvas_controller=SimpleNamespace(
                selection_subject=SelectionSubject.element("element_1"),
                feature_controller=SimpleNamespace(
                    attach_feature_to_selected_element=attach,
                ),
            ),
        ),
        update_for_new_feature_selection=updated.append,
        _set_status=statuses.append,
    )

    InfoPanelController.on_feature_owner_attach_requested(controller)

    assert feature.owner_element_id == "element_1"
    assert updated == [feature.id]
    assert statuses == ["Владелец признака назначен: element_1"]


def test_info_panel_feature_owner_detach_request_uses_feature_controller():
    statuses = []
    updated = []
    feature = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
        owner_element_id="element_1",
    )

    def detach(feature_id):
        feature.owner_element_id = ""
        return feature_id == feature.id

    controller = SimpleNamespace(
        tr=lambda text: text,
        current_selected_feature_id=feature.id,
        main_window=SimpleNamespace(
            update_status_bar=statuses.append,
            canvas_controller=SimpleNamespace(
                feature_controller=SimpleNamespace(
                    detach_feature_owner=detach,
                ),
            ),
        ),
        _features_map=lambda: {feature.id: feature},
        update_for_new_feature_selection=updated.append,
        _set_status=statuses.append,
    )

    InfoPanelController.on_feature_owner_detach_requested(controller)

    assert feature.owner_element_id == ""
    assert updated == [feature.id]
    assert statuses == ["Владелец признака отвязан."]


def test_info_panel_feature_source_attach_request_uses_current_source_payload():
    statuses = []
    changed = []
    feature = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
        asset_meta={"crop": {"stale": False}},
    )
    source_payload = {
        "source_image_id": "shot_001",
        "screenshot_id": "shot_abc",
        "source_image_sha256": "abc123",
        "source_image_ref": "context/source_images/shot_001/full_image.png",
    }

    def update_fields(feature_id, **changes):
        assert feature_id == feature.id
        feature.source = dict(changes["source"])
        changed.append(changes)
        return True

    controller = SimpleNamespace(
        tr=lambda text: text,
        _current_feature=lambda: feature,
        _current_feature_source_payload=lambda: dict(source_payload),
        update_for_new_feature_selection=lambda _feature_id: None,
        _set_status=statuses.append,
        _update_feature_fields=update_fields,
    )

    InfoPanelController.on_feature_source_attach_current_requested(controller)

    assert feature.source == source_payload
    assert changed == [
        {
            "source": source_payload,
            "stale_reason": "source_changed",
        }
    ]
    assert statuses == ["Источник признака назначен."]


def test_info_panel_feature_source_clear_request_clears_existing_source():
    statuses = []
    changed = []
    feature = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
        source={"source_image_id": "shot_001"},
    )

    def update_fields(feature_id, **changes):
        assert feature_id == feature.id
        feature.source = dict(changes["source"])
        changed.append(changes)
        return True

    controller = SimpleNamespace(
        tr=lambda text: text,
        _current_feature=lambda: feature,
        _set_status=statuses.append,
        _update_feature_fields=update_fields,
    )

    InfoPanelController.on_feature_source_clear_requested(controller)

    assert feature.source == {}
    assert changed == [{"source": {}}]
    assert statuses == ["Источник признака очищен."]


def test_info_panel_feature_issue_action_routes_asset_repair():
    statuses = []
    repaired = []
    updated = []
    repair_results = []
    result = _SimpleNamespace(
        ok=True,
        artifact_refs=("features/feat_1/source_crop.png",),
        report={},
        error="",
    )
    controller = SimpleNamespace(
        tr=lambda text: text,
        current_selected_feature_id="feat_1",
        main_window=SimpleNamespace(
            update_status_bar=statuses.append,
            resave_feature_assets=lambda feature_id: repaired.append(feature_id) or result,
        ),
        view=SimpleNamespace(
            feature_properties=SimpleNamespace(
                set_repair_result=lambda repair_result, issues: repair_results.append(
                    (repair_result, issues)
                ),
            ),
        ),
        _issues_for_feature=lambda _feature_id: [],
        update_for_new_feature_selection=updated.append,
        _set_status=statuses.append,
    )

    InfoPanelController.on_feature_issue_action_requested(
        controller,
        "feature_asset_stale",
    )

    assert repaired == ["feat_1"]
    assert updated == ["feat_1"]
    assert repair_results == [(result, [])]
    assert statuses == []


def test_info_panel_feature_issue_action_routes_source_repair():
    statuses = []
    refreshed = []
    updated = []
    selected_issue_sets = []
    repair_results = []
    result = _SimpleNamespace(
        ok=True,
        source_images=({"path": "context/source_images/shot_001/full_image.png"},),
        report={},
        error="",
    )
    controller = SimpleNamespace(
        tr=lambda text: text,
        current_selected_feature_id="feat_1",
        main_window=SimpleNamespace(
            update_status_bar=statuses.append,
            refresh_source_image_snapshots=lambda: refreshed.append(True) or result,
        ),
        view=SimpleNamespace(
            feature_properties=SimpleNamespace(
                select_first_issue_code=lambda codes: selected_issue_sets.append(
                    set(codes)
                ) or True,
                set_repair_result=lambda repair_result, issues: repair_results.append(
                    (repair_result, issues)
                ),
            ),
        ),
        _issues_for_feature=lambda _feature_id: [],
        update_for_new_feature_selection=updated.append,
        _set_status=statuses.append,
    )

    InfoPanelController.on_feature_issue_action_requested(
        controller,
        "feature_source_snapshot_missing",
    )

    assert refreshed == [True]
    assert updated == ["feat_1"]
    assert repair_results == [(result, [])]
    assert selected_issue_sets == [InfoPanelController._asset_repair_issue_codes()]
    assert statuses == [
        "Следующий шаг: пересохраните артефакты выбранного признака."
    ]


def test_info_panel_feature_issue_action_reports_unknown_code():
    statuses = []
    controller = SimpleNamespace(
        tr=lambda text: text,
        current_selected_feature_id="feat_1",
        main_window=SimpleNamespace(update_status_bar=statuses.append),
        update_for_new_feature_selection=lambda _feature_id: None,
        _set_status=statuses.append,
    )

    InfoPanelController.on_feature_issue_action_requested(
        controller,
        "feature_owner_missing",
    )

    assert statuses == ["Для этой проблемы нет автоматического исправления."]


def test_info_panel_current_feature_source_payload_prefers_primary_source_image():
    controller = SimpleNamespace(
        _current_capture_context=lambda: {
            "primary_source_image_id": "shot_002",
            "source_screenshot_id": "screen_77",
            "source_image_hash": "fallback_hash",
            "source_images": [
                {
                    "id": "shot_001",
                    "path": "context/source_images/shot_001/full_image.png",
                    "sha256": "hash_001",
                },
                {
                    "id": "shot_002",
                    "path": "context/source_images/shot_002/full_image.png",
                    "sha256": "hash_002",
                },
            ],
        },
    )

    payload = InfoPanelController._current_feature_source_payload(controller)

    assert payload == {
        "source_image_id": "shot_002",
        "screenshot_id": "screen_77",
        "source_image_sha256": "hash_002",
        "source_image_ref": "context/source_images/shot_002/full_image.png",
    }


def test_info_panel_semantic_element_type_does_not_mutate_locked_element():
    element = ScreenElement(0, 0, 20, 20, id="12")
    controller = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element),
    )
    controller._require_object_unlocked = lambda *_args, **_kwargs: False

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "selection_area",
        source_text="Это область выделения элементов",
    )

    assert result is False
    assert element.element_type == ElementType.GENERIC
    assert not is_selection_area(element)


def test_info_panel_semantic_image_type_requires_image_source():
    element = ScreenElement(0, 0, 20, 20, id="12")
    controller = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(has_source_image=lambda: False)
        ),
        _selection_area_service=lambda: None,
        _mark_selection_area_changed=lambda _element_id: None,
    )

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "image",
        source_text="Это изображение",
    )

    assert result is False
    assert element.element_type == ElementType.GENERIC


def test_info_panel_semantic_container_unmarks_existing_selection_area():
    element = mark_as_selection_area(ScreenElement(0, 0, 20, 20, id="12"))
    changed = []
    controller = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        _mark_selection_area_changed=changed.append,
    )

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "container",
        source_text="Это контейнер",
        reason="test_semantic_container",
    )

    assert result is True
    assert element.element_type == ElementType.CONTAINER
    assert not is_selection_area(element)
    history = element.properties["semantic_command_history"]
    assert history[0]["before"]["element_type"] == "selection_area"
    assert history[0]["after"]["element_type"] == "container"
    assert history[0]["after"]["is_selection_area"] is False
    assert changed == ["12"]


def test_info_panel_semantic_mode_specific_type_sets_markup_ref():
    element = ScreenElement(0, 0, 20, 20, id="12")
    controller = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        _mark_selection_area_changed=lambda _element_id: None,
    )

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "",
        type_catalog_id="general_image",
        type_id="OBJECT",
        source_text="Это объект на изображении",
        reason="test_general_image_type",
    )

    assert result is True
    assert element.element_type == ElementType.GENERIC
    assert element.type_namespace == "screph.general_image"
    assert element.type_catalog_id == "general_image"
    assert element.type_id == "OBJECT"
    assert element.properties["type_catalog_id"] == "general_image"
    assert element.properties["type_id"] == "OBJECT"
    history = element.properties["semantic_command_history"]
    assert history[0]["metadata"]["requested_type_catalog_id"] == "general_image"
    assert history[0]["metadata"]["requested_type_id"] == "OBJECT"


def test_info_panel_semantic_type_uses_active_markup_catalog_when_catalog_omitted():
    element = ScreenElement(0, 0, 20, 20, id="12")
    changed = []
    controller = SimpleNamespace(
        active_markup_catalog_id="uav",
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        _mark_selection_area_changed=changed.append,
    )

    result = InfoPanelController.apply_element_type_from_semantic_command(
        controller,
        "12",
        "vehicle",
        source_text="Это транспорт на аэрофотоснимке",
        reason="test_uav_active_catalog",
    )

    assert result is True
    assert element.element_type == ElementType.GENERIC
    assert element.type_namespace == "screph.uav"
    assert element.type_catalog_id == "uav"
    assert element.type_id == "VEHICLE"
    assert element.properties["type_catalog_id"] == "uav"
    assert element.properties["type_id"] == "VEHICLE"
    assert changed == ["12"]
    history = element.properties["semantic_command_history"]
    assert history[0]["metadata"]["requested_element_type"] == "vehicle"
    assert history[0]["metadata"]["requested_type_catalog_id"] == ""
    assert history[0]["metadata"]["legacy_element_type"] == "generic"


def test_info_panel_type_picker_handler_routes_to_semantic_type_command():
    calls = []
    refreshed = []
    controller = SimpleNamespace(
        current_selected_element_id="12",
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        ),
        _update_view_for_selected_element=refreshed.append,
    )

    InfoPanelController.on_element_markup_type_changed(
        controller,
        "uav",
        "VEHICLE",
    )

    assert calls == [
        (
            ("12", ""),
            {
                "type_catalog_id": "uav",
                "type_id": "VEHICLE",
                "reason": "info_panel_type_picker",
            },
        )
    ]
    assert refreshed == ["12"]


def test_info_panel_type_picker_requires_preview_for_foreign_type_conversion(
    monkeypatch,
):
    element = ScreenElement(
        0,
        0,
        20,
        20,
        id="12",
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="PART",
    )
    calls = []
    refreshed = []
    questions = []
    controller = SimpleNamespace(
        active_markup_catalog_id="uav",
        view=object(),
        tr=lambda text: text,
        current_selected_element_id="12",
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "12"
            else None
        ),
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        ),
        _update_view_for_selected_element=refreshed.append,
    )
    controller._confirm_markup_type_change = lambda element, **kwargs: (
        InfoPanelController._confirm_markup_type_change(
            controller,
            element,
            **kwargs,
        )
    )

    def _question(*args, **_kwargs):
        questions.append(args)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _question)

    InfoPanelController.on_element_markup_type_changed(
        controller,
        "uav",
        "VEHICLE",
    )

    assert calls == []
    assert refreshed == ["12"]
    assert len(questions) == 1
    assert "industrial:PART" in questions[0][2]
    assert "uav:VEHICLE" in questions[0][2]


def test_info_panel_semantic_creates_area_from_basket_subjects():
    area = SimpleNamespace(id="area_1")
    create_calls = []
    cleared = []
    selected = []
    changed = []
    controller = SimpleNamespace(
        _selection_area_basket_element_ids=["e1"],
        _selection_area_basket_feature_ids=["f1"],
        _resolve_selection_area_basket_subjects=lambda: (["e1"], ["f1"], []),
        _semantic_subjects_from_current_selection=lambda: ([], []),
        _selection_area_service=lambda: SimpleNamespace(
            create_area_around_subjects=lambda **kwargs: (
                create_calls.append(kwargs) or area
            )
        ),
        _clear_canvas_selection_set=lambda **kwargs: cleared.append(
            kwargs
        ),
        _select_created_selection_area=selected.append,
        _mark_selection_area_changed=changed.append,
    )

    result = InfoPanelController.create_selection_area_from_semantic_subjects(
        controller,
        reason="test_semantic_area",
        source_text="Создай область из выделенных элементов",
        padding=12,
    )

    assert result is True
    assert create_calls == [
        {
            "element_ids": ["e1"],
            "feature_ids": ["f1"],
            "padding": 12,
            "reason": "test_semantic_area",
            "dataset_model": False,
        }
    ]
    assert controller._selection_area_basket_element_ids == []
    assert controller._selection_area_basket_feature_ids == []
    assert cleared == [{"reason": "test_semantic_area"}]
    assert selected == ["area_1"]
    assert changed == ["area_1"]
    history = area.properties["semantic_command_history"]
    assert history[0]["action"] == "create_selection_area_from_subjects"
    assert "source_text" not in history[0]
    assert history[0]["source_text_preview"] == (
        "Создай область из выделенных элементов"
    )
    assert history[0]["metadata"]["element_ids"] == ["e1"]
    assert history[0]["metadata"]["feature_ids"] == ["f1"]


def test_info_panel_semantic_creates_area_from_current_element_when_basket_empty():
    element = ScreenElement(0, 0, 20, 20, id="e1")
    child = ScreenElement(2, 2, 6, 6, id="child_1")
    feature = SimpleNamespace(id="f1", owner_element_id="child_1")
    area = SimpleNamespace(id="area_1")
    create_calls = []
    controller = SimpleNamespace(
        current_selection_subject=SelectionSubject.element("e1"),
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: {
                "e1": element,
                "child_1": child,
            }.get(element_id)
        ),
        _descendant_element_ids_for=lambda element_id: ["child_1"]
        if element_id == "e1"
        else [],
        _features_map=lambda: {"f1": feature},
        _selection_area_basket_element_ids=[],
        _selection_area_basket_feature_ids=[],
        _resolve_selection_area_basket_subjects=lambda: ([], [], []),
        _selection_area_service=lambda: SimpleNamespace(
            create_area_around_subjects=lambda **kwargs: (
                create_calls.append(kwargs) or area
            )
        ),
        _clear_canvas_selection_set=lambda **_kwargs: None,
        _select_created_selection_area=lambda _area_id: None,
        _mark_selection_area_changed=lambda _area_id: None,
    )
    controller._semantic_subjects_from_current_selection = (
        lambda: InfoPanelController._semantic_subjects_from_current_selection(
            controller
        )
    )

    result = InfoPanelController.create_selection_area_from_semantic_subjects(
        controller,
        reason="test_current_element",
    )

    assert result is True
    assert create_calls[0]["element_ids"] == ["e1", "child_1"]
    assert create_calls[0]["feature_ids"] == ["f1"]


def test_semantic_area_subject_snapshot_does_not_prune_stale_basket():
    element = ScreenElement(0, 0, 20, 20, id="e1")
    controller = SimpleNamespace(
        _selection_area_basket_element_ids=["e1", "deleted"],
        _selection_area_basket_feature_ids=["missing_feature"],
        selection_manager=_SimpleNamespace(get_element_by_id=lambda identity: element if identity == "e1" else None),
        _features_map=lambda: {},
    )
    controller._resolve_selection_area_basket_subjects = lambda **kwargs: (
        InfoPanelController._resolve_selection_area_basket_subjects(controller, **kwargs)
    )
    with pytest.raises(ValueError, match="stale"):
        InfoPanelController.semantic_selection_area_subjects(controller)
    assert controller._selection_area_basket_element_ids == ["e1", "deleted"]
    assert controller._selection_area_basket_feature_ids == ["missing_feature"]


def test_semantic_area_explicit_subjects_never_use_live_selection(monkeypatch):
    calls = []
    controller = SimpleNamespace(
        view=None, tr=lambda text: text,
        _update_selection_area_basket_ui=lambda: None,
        _semantic_subjects_from_current_selection=lambda: pytest.fail("Rebound live selection"),
        _resolve_selection_area_basket_subjects=lambda: pytest.fail("Rebound live basket"),
        _selection_area_basket_element_ids=["different"],
        _selection_area_basket_feature_ids=[],
        _selection_area_service=lambda: _SimpleNamespace(
            create_area_around_subjects=lambda **kwargs: calls.append(kwargs) or _SimpleNamespace(id="area"),
        ),
        _clear_canvas_selection_set=lambda **kwargs: None,
        _select_created_selection_area=lambda identity: None,
        _mark_selection_area_changed=lambda identity: None,
    )
    monkeypatch.setattr(notifications, "information", lambda *args: None)
    assert not InfoPanelController.create_selection_area_from_semantic_subjects(
        controller, element_ids=(), feature_ids=(),
    )
    assert not calls
    assert InfoPanelController.create_selection_area_from_semantic_subjects(
        controller, element_ids=("frozen",), feature_ids=(),
    )
    assert calls[0]["element_ids"] == ["frozen"]


def test_info_panel_semantic_feature_kind_writes_audit_history():
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="f1",
        point=FeaturePoint(10, 20),
    )
    emitted = []
    view_calls = []
    save_calls = []
    dirty_calls = []
    refresh_calls = []
    controller = SimpleNamespace(
        _features_map=lambda: {"f1": feature},
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                features_changed_signal=SimpleNamespace(
                    emit=lambda: emitted.append(True)
                ),
                update_view=lambda: view_calls.append(True),
                data_manager=SimpleNamespace(
                    trigger_auto_save=lambda: save_calls.append(True)
                ),
            ),
            mark_dirty=lambda: dirty_calls.append(True),
        ),
        refresh_element_tree=lambda: refresh_calls.append(True),
        current_selected_feature_id="",
    )

    result = InfoPanelController.apply_feature_kind_from_semantic_command(
        controller,
        "f1",
        "pixel",
        source_text="Это пиксельный признак",
        reason="test_semantic_feature",
    )

    assert result is True
    assert feature.kind == FeatureKind.PIXEL
    history = feature.properties["semantic_command_history"]
    assert history[0]["action"] == "set_feature_kind"
    assert history[0]["before"]["feature_kind"] == "region"
    assert history[0]["after"]["feature_kind"] == "pixel"
    assert emitted == [True]
    assert view_calls == [True]
    assert save_calls == [True]
    assert dirty_calls == [True]
    assert refresh_calls == [True]


def test_info_panel_semantic_feature_kind_rejects_incompatible_geometry():
    feature = ImagePrimitiveFeature(kind=FeatureKind.PIXEL, id="f1", point=FeaturePoint(1, 2))
    controller = SimpleNamespace(
        _features_map=lambda: {"f1": feature},
    )

    result = InfoPanelController.apply_feature_kind_from_semantic_command(
        controller,
        "f1",
        "pattern",
        source_text="Это шаблон",
        reason="test_semantic_feature",
    )

    assert result is False
    assert feature.kind == FeatureKind.PIXEL
    assert "semantic_command_history" not in feature.properties


def test_info_panel_semantic_feature_kind_accepts_rect_region_geometry():
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="f1",
        geometry=FeatureGeometry(type="rect", bbox={"x": 1, "y": 2, "w": 3, "h": 4}),
    )
    emitted = []
    controller = SimpleNamespace(
        _features_map=lambda: {"f1": feature},
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                features_changed_signal=SimpleNamespace(emit=lambda: emitted.append(True)),
                update_view=lambda: None,
                data_manager=None,
            ),
            mark_dirty=lambda: None,
        ),
        refresh_element_tree=lambda: None,
        current_selected_feature_id="",
    )

    result = InfoPanelController.apply_feature_kind_from_semantic_command(
        controller,
        "f1",
        "pattern",
        source_text="Это шаблон",
        reason="test_semantic_feature",
    )

    assert result is True
    assert feature.kind == FeatureKind.PATTERN
    assert emitted == [True]


def test_info_panel_semantic_feature_kind_rejects_static_diff_without_pair_context():
    feature = ImagePrimitiveFeature(kind=FeatureKind.REGION, id="f1")
    controller = SimpleNamespace(
        _features_map=lambda: {"f1": feature},
    )

    result = InfoPanelController.apply_feature_kind_from_semantic_command(
        controller,
        "f1",
        "static_diff",
        source_text="Это статическая разница",
        reason="test_semantic_feature",
    )

    assert result is False
    assert feature.kind == FeatureKind.REGION
    assert "semantic_command_history" not in feature.properties


def test_info_panel_semantic_edge_type_writes_audit_history():
    edge = Edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        id="edge_1",
        edge_type=EdgeType.HIERARCHY,
    )
    selected_edges = []
    view_calls = []
    save_calls = []
    dirty_calls = []
    controller = SimpleNamespace(
        _edges_map=lambda: {"edge_1": edge},
        _relation_service=lambda: SimpleNamespace(
            set_edge_type=lambda _edge_id, edge_type, **_kwargs: (
                setattr(edge, "edge_type", edge_type) or edge
            )
        ),
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                update_view=lambda: view_calls.append(True),
                data_manager=SimpleNamespace(
                    trigger_auto_save=lambda: save_calls.append(True)
                ),
            ),
            mark_dirty=lambda: dirty_calls.append(True),
        ),
        update_for_new_edge_selection=selected_edges.append,
    )

    result = InfoPanelController.apply_edge_type_from_semantic_command(
        controller,
        "edge_1",
        "association",
        source_text="Это ассоциативная связь",
        reason="test_semantic_edge",
    )

    assert result is True
    assert edge.edge_type == EdgeType.ASSOCIATION
    history = edge.properties["semantic_command_history"]
    assert history[0]["action"] == "set_edge_type"
    assert history[0]["before"]["edge_type"] == "hierarchy"
    assert history[0]["after"]["edge_type"] == "association"
    assert view_calls == [True]
    assert save_calls == [True]
    assert dirty_calls == [True]
    assert selected_edges == ["edge_1"]


def test_info_panel_edge_endpoint_repoint_uses_relation_service(qtbot, monkeypatch):
    from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
    from test_selector_canvas_selection_area_multi_selection import _make_controller, _add_element

    canvas, view, frame, feature = _make_controller()
    qtbot.addWidget(view)
    other = _add_element(canvas, "2", (80, 80, 120, 120))
    history = ProjectUndoService(project_generation=0)
    history.setParent(canvas)
    canvas.main_window_logic.project_undo_service = history
    service = canvas._relation_service()
    edge = service.create_edge(EdgeEndpoint.element(frame.id), EdgeEndpoint.element(other.id))
    repoint_calls, selected_edges, view_calls, save_calls = [], [], [], []
    real_repoint = service.repoint_edge_endpoint

    def repoint(edge_id, endpoint_role, endpoint, **kwargs):
        repoint_calls.append((edge_id, endpoint_role, endpoint))
        return real_repoint(edge_id, endpoint_role, endpoint, **kwargs)

    monkeypatch.setattr(service, "repoint_edge_endpoint", repoint)
    monkeypatch.setattr(canvas, "update_view", lambda: view_calls.append(True))
    monkeypatch.setattr(canvas.data_manager, "trigger_auto_save", lambda: save_calls.append(True))
    controller = SimpleNamespace(
        current_selected_edge_id=edge.id,
        _edges_map=lambda: canvas.edges_map,
        main_window=canvas.main_window_logic,
        update_for_new_edge_selection=selected_edges.append,
    )
    controller.main_window.canvas_controller = canvas

    InfoPanelController.on_edge_endpoint_repoint_requested(controller, "target", "feature", feature.id)

    assert repoint_calls == [(edge.id, "target", EdgeEndpoint.feature(feature.id))]
    assert canvas.edges_map[edge.id].target == EdgeEndpoint.feature(feature.id)
    assert view_calls == [True] and save_calls == [True]
    assert selected_edges == [edge.id]
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.edges_map[edge.id].target == EdgeEndpoint.element(other.id)


@pytest.mark.parametrize("dataset_relation", (False, True))
def test_info_panel_semantic_hierarchy_to_previous_uses_relation_service(monkeypatch, dataset_relation):
    graph = GraphManager()
    parent = ScreenElement(0, 0, 10, 10, id="1")
    child = ScreenElement(20, 0, 30, 10, id="2")
    if dataset_relation:
        from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT
        from screen_selector.selector.ui.dataset_area_relation_warning import DatasetRelationChoice
        child.properties["learning_dataset"] = {"format": DATASET_BINDING_FORMAT,
            "dataset_id": "dataset:demo", "task_ref": "classification.single_label.v1", "name": "Demo"}
        monkeypatch.setattr("screen_selector.selector.ui.info_panel.controllers.inspector_actions.relations.choose_dataset_area_relation",
            lambda **_kwargs: DatasetRelationChoice.DATASET)
    graph.add_element(parent)
    graph.add_element(child)
    update_calls = []
    dirty_calls = []
    tree_calls = []
    view_calls = []
    controller = SimpleNamespace(
        selection_manager=graph,
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                update_view=lambda: update_calls.append(True),
                data_manager=SimpleNamespace(trigger_auto_save=lambda: None),
                require_objects_unlocked=lambda *_args, **_kwargs: True,
            ),
            mark_dirty=lambda: dirty_calls.append(True),
        ),
        _relation_service=lambda: RelationService(
            graph_manager=graph,
            elements_map=graph.elements,
            mutation_guard=lambda *_args, **_kwargs: True,
        ),
        update_tree_display=lambda: tree_calls.append(True),
        _update_view_for_selected_element=lambda element_id: view_calls.append(
            element_id
        ),
    )

    result = InfoPanelController.apply_hierarchy_to_previous_from_semantic_command(
        controller,
        "2",
        "1",
        source_text="Сделай текущий элемент дочерним предыдущему",
        reason="test_semantic_hierarchy",
    )

    assert result is True
    if dataset_relation:
        edge = next(iter(graph.edge_objects.values()))
        assert edge.edge_type == EdgeType.DATASET_MODEL
        assert child.parent_id is None and parent.children_ids == []
        assert edge.properties["dataset_model"]["endpoints"]["target"]["dataset_id"] == "dataset:demo"
        assert edge.properties["semantic_command_history"][0]["action"] == "create_dataset_model_relation"
        assert edge.properties["semantic_command_history"][0]["metadata"] == {
            "source_id": parent.id, "target_id": child.id, "edge_id": edge.id}
        return
    assert child.parent_id == "1"
    assert "2" in parent.children_ids
    assert len(graph.edge_objects) == 1
    edge = next(iter(graph.edge_objects.values()))
    assert edge.edge_type == EdgeType.HIERARCHY
    assert edge.properties["source"] == "selection_semantics"
    child_history = child.properties["semantic_command_history"]
    parent_history = parent.properties["semantic_command_history"]
    edge_history = edge.properties["semantic_command_history"]
    assert child_history[0]["action"] == "create_hierarchy_to_previous"
    assert child_history[0]["before"]["parent_id"] == ""
    assert child_history[0]["after"]["parent_id"] == "1"
    assert parent_history[0]["metadata"]["child_id"] == "2"
    assert edge_history[0]["metadata"] == {"parent_id": "1", "child_id": "2"}
    assert update_calls == [True]
    assert dirty_calls == [True]
    assert tree_calls == [True]
    assert view_calls == ["2"]


def test_info_panel_update_tree_display_accepts_graph_manager_elements():
    graph = GraphManager()
    element = ScreenElement(0, 0, 10, 10, id="0")
    graph.add_element(element)
    calls = []
    controller = SimpleNamespace(
        selection_manager=graph,
        current_selected_element_id="0",
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(hidden_feature_ids=set())
        ),
        _hidden_element_ids_for_tree=lambda: set(),
        _tree_module_statuses_for_tree=lambda: {},
        _edges_map=lambda: {},
        _features_for_subject_views=lambda: {},
        _feature_statuses_for_subject_views=lambda _features: {},
        view=SimpleNamespace(
            update_element_tree_display=lambda elements, selected_id, **_projection: (
                calls.append((elements, selected_id))
            ),
        ),
    )

    InfoPanelController.update_tree_display(controller)

    assert calls == [(graph.elements, "0")]


def test_info_panel_restores_persisted_element_focus_to_canvas_and_panel():
    graph = GraphManager()
    element = ScreenElement(0, 0, 10, 10, id="12")
    graph.add_element(element)
    canvas_calls = []
    tree_calls = []
    detail_calls = []
    cleared = []
    canvas = SimpleNamespace(
        selection_subject=SelectionSubject.none(),
        set_selection_subject=lambda subject: setattr(canvas, "selection_subject", subject),
        update_view_for_selection=canvas_calls.append,
    )
    controller = SimpleNamespace(
        selection_manager=graph,
        main_window=SimpleNamespace(
            canvas_controller=canvas
        ),
        view=SimpleNamespace(
            persisted_focused_element_id=lambda: "12",
            clear_persisted_focused_element_id=lambda: cleared.append(True),
            select_element_in_tree_display=lambda element_id, emit_signal=True: (
                tree_calls.append((element_id, emit_signal))
            ),
        ),
        _update_view_for_selected_element=detail_calls.append,
    )

    restored = InfoPanelController._restore_persisted_element_focus(
        controller,
        graph.elements,
    )

    assert restored is True
    assert controller.main_window.canvas_controller.selection_subject == SelectionSubject.element("12")
    assert controller.current_selected_element_id == "12"
    assert canvas_calls == ["12"]
    assert tree_calls == [("12", False)]
    assert detail_calls == ["12"]
    assert cleared == []


def test_info_panel_restores_persisted_feature_focus_to_canvas_and_panel():
    feature = ImagePrimitiveFeature(kind=FeatureKind.REGION, id="feature-1")
    canvas_calls = []
    panel_calls = []
    controller = SimpleNamespace(
        _features_map=lambda: {"feature-1": feature},
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                select_feature_on_canvas=canvas_calls.append,
            )
        ),
        view=SimpleNamespace(
            persisted_focused_subject=lambda: ("feature", "feature-1"),
        ),
        update_for_new_feature_selection=panel_calls.append,
    )

    restored = InfoPanelController._restore_persisted_subject_focus(
        controller,
        {},
    )

    assert restored is True
    assert canvas_calls == ["feature-1"]
    assert panel_calls == ["feature-1"]


def test_info_panel_restores_persisted_edge_focus_to_canvas_and_panel():
    edge = Edge(EdgeEndpoint.element("1"), EdgeEndpoint.element("2"), id="edge-1")
    subject_calls = []
    update_calls = []
    panel_calls = []
    controller = SimpleNamespace(
        _edges_map=lambda: {"edge-1": edge},
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                set_selection_subject=subject_calls.append,
                update_view=lambda: update_calls.append(True),
            )
        ),
        view=SimpleNamespace(
            persisted_focused_subject=lambda: ("edge", "edge-1"),
        ),
        update_for_new_edge_selection=panel_calls.append,
    )

    restored = InfoPanelController._restore_persisted_subject_focus(
        controller,
        {},
    )

    assert restored is True
    assert subject_calls == [SelectionSubject.edge("edge-1")]
    assert update_calls == [True]
    assert panel_calls == ["edge-1"]


def test_info_panel_clears_persisted_element_focus_when_selection_is_cleared():
    cleared = []
    detail_clears = []
    basket_updates = []
    emitted = []
    controller = SimpleNamespace(
        current_selected_element_id="12",
        view=SimpleNamespace(
            clear_persisted_focused_element_id=lambda: cleared.append(True),
            clear_details_panel=lambda: detail_clears.append(True),
        ),
        _update_selection_area_basket_ui=lambda: basket_updates.append(True),
        element_selected_in_panel=SimpleNamespace(
            emit=lambda value: emitted.append(value),
        ),
    )

    InfoPanelController.on_element_selected_from_tree(controller, None)

    assert controller.current_selected_element_id is None
    assert cleared == [True]
    assert detail_clears == [True]
    assert basket_updates == [True]
    assert emitted == [None]
