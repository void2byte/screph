"""Meaningful owner/Qt regressions for feedback without work-state mutation."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow, QSplitter, QTreeWidgetItem

from feedback.domain_policy import validate_domain_metadata
from feedback.text_references import reference_ids
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.integrations.context_feedback.provider import SelectorContextProvider
from screen_selector.selector.integrations.context_feedback.snapshot import owner_ref
from screen_selector.selector.ui.info_panel.views.element_tree_widget import ElementTreeWidget
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from test_selector_canvas_selection_area_multi_selection import _make_controller


def test_selector_identity_matches_optional_navigation_contract_without_import_dependency():
    from ide_interaction.codegen.navigation.contracts import ObjectRef

    controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-safe"))
    for subject, value, native in (
        (SelectionSubject.element(123), SimpleNamespace(uuid_val="element-uuid"), "element-uuid"),
        (SelectionSubject.feature("feat_token"), SimpleNamespace(id="feat_token"), "feat_token"),
    ):
        assert owner_ref(controller, subject, value).key == ObjectRef("project-safe", subject.kind.value, native).key


@pytest.fixture
def surface(qtbot):
    controller, view, element, feature = _make_controller()
    controller.data_manager = SimpleNamespace(current_project_id="project-fixture")
    window = QMainWindow()
    qtbot.addWidget(window)
    splitter = QSplitter(window)
    splitter.addWidget(view)
    tree = ElementTreeWidget(splitter)
    splitter.addWidget(tree)
    window.setCentralWidget(splitter)
    window.resize(1100, 700)
    window.canvas_controller = controller
    window.canvas_view = view
    window.info_panel_widget = SimpleNamespace(element_tree=tree)
    window.show()
    qtbot.waitUntil(window.isVisible)
    provider = SelectorContextProvider(window)
    yield provider, controller, view, element, feature, tree


def _row(tree, element, label="Secret customer name"):
    item = QTreeWidgetItem([label, "misleading-display-id"])
    item.setData(tree.COL_NAME, Qt.ItemDataRole.UserRole, element.id)
    tree.addTopLevelItem(item)
    return item


def _tree_candidate(provider, tree, item):
    point = tree.viewport().mapToGlobal(tree.visualItemRect(item).center())
    return provider.targets_at(point, "selector:fixture", tree.viewport())[0]


def test_real_selector_menu_attaches_current_selection_to_shared_review(surface, monkeypatch, tmp_path, qtbot):
    from screen_selector.selector.integrations.feedback import install_selector_feedback

    provider, controller, view, element, _, _ = surface
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    window = view.window()
    window.settings_manager = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    controller.set_selection_subject(SelectionSubject.element(element.id))
    state = controller.selection_subject, controller.selection_set
    workspace = install_selector_feedback(window)
    try:
        binding = window._feedback_binding
        binding.menu.popup(window.mapToGlobal(QPoint(10, 20)))
        qtbot.waitUntil(binding.menu.isVisible)
        assert binding.current_action.isEnabled()
        QTest.mouseClick(binding.menu, Qt.MouseButton.LeftButton,
                         pos=binding.menu.actionGeometry(binding.current_action).center())
        assert len(workspace.draft.observations) == 1
        observation = workspace.draft.observations[0]
        assert observation.target == provider.current_targets("unused-surface")[0].target
        assert json.loads(observation.properties_json)["source"] == "selection"
        assert workspace._dialog.isVisible()
        assert observation.id in reference_ids(workspace.draft.text)
        assert workspace._dialog.review.details_for(observation.id)["observation"] == (
            workspace.draft.delivery_context.observations[0].to_dict()
        )
        assert (controller.selection_subject, controller.selection_set) == state
    finally:
        workspace.cleanup()


def test_canvas_and_tree_share_owner_uuid_without_leaking_names_or_mutating(surface):
    provider, controller, view, element, _, tree = surface
    element.name = "PRIVATE CUSTOMER"
    element.ocr_text = "password=topsecret"
    element.properties["geometry_source_revision"] = r"C:\private\account.png"
    # Match active source affinity solely inside the owner; the path stays private.
    controller.main_window_logic.current_project_path = element.properties["geometry_source_revision"]
    row = _row(tree, element)
    selection = controller.selection_subject, controller.selection_set
    controller._subject_pick_cycle = ("unchanged",)
    point = view.mapToGlobal(QPoint(20, 20))
    canvas_candidate = provider.targets_at(point, "selector:fixture", view)[0]
    tree_candidate = _tree_candidate(provider, tree, row)
    assert canvas_candidate.target == tree_candidate.target
    assert json.loads(canvas_candidate.target.key) == ["project-fixture", "element", "u1", ""]
    captures = [canvas_candidate.snapshot(), tree_candidate.snapshot()]
    assert captures[0].id != captures[1].id
    assert [json.loads(item.properties_json)["source"] for item in captures] == ["canvas", "tree"]
    for item in captures:
        properties = json.loads(item.properties_json)
        validate_domain_metadata(item.to_dict(), properties)
        serialized = json.dumps(item.to_dict())
        assert all(secret not in serialized for secret in ["PRIVATE", "password", "private", "customer", "account.png"])
        assert properties["revision_status"] == "unknown"
        assert properties["context"]["geometry_source_fingerprint"]
    assert (controller.selection_subject, controller.selection_set) == selection
    assert controller._subject_pick_cycle == ("unchanged",)


def test_snapshot_is_frozen_and_rejects_numeric_id_reuse(surface):
    provider, controller, _, element, _, tree = surface
    candidate = _tree_candidate(provider, tree, _row(tree, element))
    frozen = candidate.snapshot()
    before = frozen.properties_json
    controller.elements_map[element.id] = ScreenElement(10, 10, 40, 40, id=element.id, uuid_val="another-owner")
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()
    assert frozen.properties_json == before


@pytest.mark.parametrize("change", ["project", "frame", "geometry", "tree_reset"])
def test_capture_rejects_stale_owner_or_reset_row(surface, change):
    provider, controller, _, element, _, tree = surface
    candidate = _tree_candidate(provider, tree, _row(tree, element))
    if change == "project":
        controller.data_manager.current_project_id = "another-project"
    elif change == "frame":
        controller._source_revision += 1
    elif change == "geometry":
        element.x2 += 5
    else:
        tree.clear()
    with pytest.raises(ValueError):
        candidate.snapshot()


def test_tree_sort_resolves_persistent_owner_without_display_id_fallback(surface):
    provider, _, _, element, _, tree = surface
    row = _row(tree, element, "Z")
    candidate = _tree_candidate(provider, tree, row)
    tree.addTopLevelItem(QTreeWidgetItem(["A", element.id]))
    tree.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert candidate.snapshot().target == candidate.target
    unowned = tree.topLevelItem(0)
    point = tree.viewport().mapToGlobal(tree.visualItemRect(unowned).center())
    assert provider.targets_at(point, "selector:fixture", tree.viewport()) == ()


def test_current_selection_includes_area_feature_relation_once(surface):
    provider, controller, _, element, feature, _ = surface
    mark_as_selection_area(element)
    edge = Edge(EdgeEndpoint.element(element.id), EdgeEndpoint.feature(feature.id))
    controller.edges_map[edge.id] = edge
    subjects = (SelectionSubject.element(element.id), SelectionSubject.feature(feature.id))
    controller.set_selection_set(subjects=subjects)
    controller.set_selection_subject(SelectionSubject.edge(edge.id))
    before = controller.selection_set, controller.selection_subject
    captures = [candidate.snapshot() for candidate in provider.current_targets("selector:fixture")]
    assert len(captures) == 3
    assert {json.loads(item.properties_json)["entity_kind"] for item in captures} == {
        "selection_area", "feature", "relation"}
    for item in captures:
        validate_domain_metadata(item.to_dict(), json.loads(item.properties_json))
    assert (controller.selection_set, controller.selection_subject) == before


def test_canvas_zoom_maps_hit_and_highlight_to_same_object(surface):
    provider, _, view, element, _, _ = surface
    view.scale_factor = 2.0
    point = view.mapToGlobal(QPoint(40, 40))
    candidate = provider.targets_at(point, "selector:fixture", view)[0]
    assert json.loads(candidate.target.key)[2] == element.uuid_val
    assert candidate.rect.contains(point)
    assert candidate.rect.width() == 60


def test_active_pane_is_used_consistently_and_switch_invalidates_candidate(surface):
    provider, controller, primary, element, _, _ = surface
    original = provider.targets_at(primary.mapToGlobal(QPoint(20, 20)), "selector:fixture", primary)[0]
    replica = CanvasWidgetView(primary.window())
    replica.set_projection_identity("replica", read_only=False)
    replica.scale_factor = 2.0
    replica.show()
    assert controller.activate_interaction_view(SimpleNamespace(view=replica))
    assert provider.targets_at(primary.mapToGlobal(QPoint(20, 20)), "selector:fixture", primary) == ()
    candidate = provider.targets_at(replica.mapToGlobal(QPoint(40, 40)), "selector:fixture", replica)[0]
    assert candidate.target == original.target
    assert candidate.identity != original.identity
    assert candidate.rect.width() == 60
    with pytest.raises(ValueError, match="changed"):
        original.snapshot()
    controller.set_selection_subject(SelectionSubject.element(element.id))
    selected = provider.current_targets("selector:fixture")[0].snapshot()
    assert json.loads(selected.properties_json)["context"] == json.loads(candidate.snapshot().properties_json)["context"]


def test_same_owner_in_two_window_surfaces_has_distinct_observation_identity(surface):
    provider, _, view, _, _, _ = surface
    point = view.mapToGlobal(QPoint(20, 20))
    first = provider.targets_at(point, "selector:first", view)[0]
    second = provider.targets_at(point, "selector:second", view)[0]
    assert first.target == second.target
    assert first.identity != second.identity


def test_feedback_hover_does_not_prune_stale_owner_visibility_or_locks(surface):
    provider, controller, view, _, _, _ = surface
    controller.hidden_element_ids.add("stale-element")
    controller.hidden_feature_ids.add("stale-feature")
    controller.hidden_edge_ids.add("stale-edge")
    controller.locked_canvas_objects.add((SelectionSubjectKind.ELEMENT, "stale-element"))
    controller.last_roi_element_id = "stale-element"
    before = (set(controller.hidden_element_ids), set(controller.hidden_feature_ids),
              set(controller.hidden_edge_ids), set(controller.locked_canvas_objects),
              controller.last_roi_element_id)
    assert provider.targets_at(view.mapToGlobal(QPoint(20, 20)), "selector:fixture", view)
    assert (controller.hidden_element_ids, controller.hidden_feature_ids,
            controller.hidden_edge_ids, controller.locked_canvas_objects,
            controller.last_roi_element_id) == before


@pytest.mark.parametrize("field,value", [
    ("project", r"C:\private\project"), ("native", "file:///private/image"),
    ("native", "customer@example.com"), ("native", "secret document"),
])
def test_unsafe_imported_identity_is_unavailable_instead_of_fabricated(field, value):
    controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-fixture"))
    element = SimpleNamespace(uuid_val="11111111-1111-4111-8111-111111111111")
    if field == "project":
        controller.data_manager.current_project_id = value
    else:
        element.uuid_val = value
    with pytest.raises(ValueError, match="safe bounded owner identity"):
        owner_ref(controller, SelectionSubject.element("1"), element)


def test_generated_feature_owner_id_is_preserved():
    from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature

    feature = ImagePrimitiveFeature(kind=FeatureKind.REGION)
    controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-fixture"))
    target = owner_ref(controller, SelectionSubject.feature(feature.id), feature)
    assert json.loads(target.key) == ["project-fixture", "feature", feature.id, ""]
