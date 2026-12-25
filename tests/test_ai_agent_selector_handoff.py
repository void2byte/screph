from __future__ import annotations

from ui_common import notifications

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ai_agent.contracts import ActionStatus
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.ui.authoring.menu import mutations as context_menu_mutations
from screen_selector.selector.ui.authoring.menu import relations as context_menu_relations
from screen_selector.selector.ui.authoring.menu.presenter import (
    SubjectMenuPresenter,
)


_APP = QApplication.instance() or QApplication([])


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeQtSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        self.slots.remove(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _SignalSpy:
    def __init__(self):
        self.count = 0

    def emit(self):
        self.count += 1


class _AutoSaveSpy:
    def __init__(self):
        self.count = 0

    def trigger_auto_save(self):
        self.count += 1


class _DirtySpy:
    def __init__(self):
        self.count = 0
        self.settings_manager = _FakeSettingsManager()

    def mark_dirty(self):
        self.count += 1


class _AgentOverlayViewSpy:
    def __init__(self, state):
        self.state = state

    def set_agent_preview_overlay(self, overlay):
        self.state["assistant_overlay"] = dict(overlay)

    def clear_agent_preview_overlay(self):
        self.state["assistant_overlay"] = {}


def _make_canvas_with_selected_element():
    graph = GraphManager()
    root = ScreenElement(10, 20, 110, 220, name="RootRegion")
    graph.add_element(root)
    signal = _SignalSpy()
    data_manager = _AutoSaveSpy()
    main_window = _DirtySpy()
    view_state = {"updates": 0, "assistant_overlay": {}}

    def _update_view():
        view_state["updates"] += 1

    canvas = SimpleNamespace(
        graph_manager=graph,
        elements_cache=graph.elements,
        features_cache={},
        elements_changed_signal=signal,
        data_manager=data_manager,
        main_window_logic=main_window,
        update_view=_update_view,
        view=_AgentOverlayViewSpy(view_state),
        selection_subject=SelectionSubject.element(root.id),
    )
    return canvas, root, signal, data_manager, main_window, view_state


def test_element_context_menu_adds_frame_capture_actions_for_image_element():
    calls = []
    capture_controller = SimpleNamespace(
        can_capture=lambda element_id: (element_id == "1", ""),
        is_recording=lambda _element_id: False,
        capture_current=lambda element_id: calls.append(("capture", element_id)),
        start=lambda element_id: calls.append(("start", element_id)),
        stop=lambda element_id: calls.append(("stop", element_id)),
        captures_for_area=lambda _element_id: ({"frame_index": 0},),
        set_active_area=lambda element_id: calls.append(("show", element_id)),
    )
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            frame_bound_series_capture_controller=capture_controller
        ),
        view=QWidget(),
        tr=lambda text: text,
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)
    menu = QMenu(owner.view)

    controller.areas._add_frame_capture_actions(menu, "1")

    actions = {action.text(): action for action in menu.actions() if action.text()}
    assert "Захватить текущий кадр" in actions
    assert "Записать серию из рамки" in actions
    assert "Показать захваченные кадры на таймлайне" in actions
    actions["Захватить текущий кадр"].trigger()
    actions["Записать серию из рамки"].trigger()
    actions["Показать захваченные кадры на таймлайне"].trigger()
    assert calls == [("capture", "1"), ("start", "1"), ("show", "1")]


def test_element_context_menu_blocks_image_frame_conversion(monkeypatch):
    element = ScreenElement(
        0,
        0,
        10,
        10,
        id="1",
        image_series=[ImageAnnotationEntry(image_path="frame.png")],
    )
    warnings = []
    owner = SimpleNamespace(
        main_window=SimpleNamespace(),
        selection_manager=SimpleNamespace(elements={element.id: element}),
        view=QWidget(),
        tr=lambda text: text,
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)
    controller.policy._ensure_unlocked = lambda *_args: True
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *args: warnings.append(args),
    )

    controller.mutations._convert_to_selection_areas([element.id])

    assert not is_selection_area(element)
    assert warnings


def test_element_context_menu_releases_frame_binding_before_conversion():
    element = ScreenElement(0, 0, 10, 10, id="1")
    released = []
    refreshed = []
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            frame_bound_series_capture_controller=SimpleNamespace(
                release_element=lambda element_id, *, reason: (
                    released.append((element_id, reason)) or True
                )
            )
        ),
        selection_manager=SimpleNamespace(elements={element.id: element}),
        view=QWidget(),
        tr=lambda text: text,
        _selection_area_service=lambda: SimpleNamespace(
            mark_membership_stale_for_element=lambda element_id, reason: refreshed.append(
                (element_id, reason)
            )
        ),
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)
    controller.policy._ensure_unlocked = lambda *_args: True
    controller.notifications._mark_graph_changed = lambda: None

    controller.mutations._convert_to_selection_areas([element.id])

    assert is_selection_area(element)
    assert released == [
        (element.id, "info_panel_context_convert_to_selection_area")
    ]
    assert refreshed == [
        (element.id, "info_panel_context_convert_to_selection_area")
    ]


def test_selection_area_context_submenu_exposes_membership_actions():
    owner = SimpleNamespace(
        view=QWidget(),
        tr=lambda text: text,
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)
    calls = []
    controller.areas._refresh_selection_area = lambda area_id: calls.append(
        ("refresh", area_id)
    )
    controller.areas._attach_all_to_selection_area = lambda area_id: calls.append(
        ("attach_all", area_id)
    )
    controller.areas._convert_selection_area_to_frame = lambda area_id: calls.append(
        ("convert", area_id)
    )
    menu = QMenu(owner.view)

    controller.areas._add_selection_area_actions(menu, "area-1")

    area_menu = menu.actions()[0].menu()
    actions = {action.text(): action for action in area_menu.actions() if action.text()}
    actions["Обновить состав"].trigger()
    actions["Привязать всё внутри"].trigger()
    actions["Преобразовать в рамку изображения"].trigger()
    assert calls == [
        ("refresh", "area-1"),
        ("attach_all", "area-1"),
        ("convert", "area-1"),
    ]


def test_element_context_menu_detects_locked_objects_atomically():
    canvas = SimpleNamespace(
        is_object_locked=lambda kind, object_id: (kind, object_id)
        == ("element", "element_2")
    )
    owner = SimpleNamespace(
        main_window=SimpleNamespace(canvas_controller=canvas),
        view=QWidget(),
        tr=lambda text: text,
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)

    assert controller.policy._locked_ids(
        "element", ["element_1", "element_2", "element_3"]
    ) == ["element_2"]


def test_element_context_menu_reports_blocked_locked_operation(monkeypatch):
    warnings = []
    canvas = SimpleNamespace(is_object_locked=lambda _kind, _object_id: True)
    owner = SimpleNamespace(
        main_window=SimpleNamespace(canvas_controller=canvas),
        view=QWidget(),
        tr=lambda text: text,
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *args: warnings.append(args),
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)

    assert controller.policy._ensure_unlocked("edge", ["edge_1", "edge_2"]) is False
    assert len(warnings) == 1
    assert "2" in warnings[0][2]


def test_element_context_menu_relation_targets_include_elements_and_features():
    elements = {
        "1": ScreenElement(0, 0, 10, 10, id="1", name="Root"),
        "2": ScreenElement(20, 0, 30, 10, id="2", name="Child"),
    }
    features = {
        "feat_1": ImagePrimitiveFeature(
            kind=FeatureKind.PIXEL,
            id="feat_1",
            display_id="3",
            name="Pixel",
        ),
    }
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(elements=elements),
        _features_map=lambda: features,
        _format_edge_endpoint=lambda endpoint: f"{endpoint.kind.value}:{endpoint.id}",
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)

    options = controller.relations._relation_endpoint_options(SelectionSubject.element("1"))

    assert options == [
        ("element:2", SelectionSubject.element("2")),
        ("feature:feat_1", SelectionSubject.feature("feat_1")),
    ]


def test_element_context_menu_creates_relation_from_anchor(monkeypatch):
    elements = {"1": ScreenElement(0, 0, 10, 10, id="1", name="Root")}
    features = {
        "feat_1": ImagePrimitiveFeature(
            kind=FeatureKind.PIXEL,
            id="feat_1",
            display_id="2",
            name="Pixel",
        ),
    }
    created_calls = []
    selected_edges = []
    created_edge = Edge(
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.feature("feat_1"),
        id="edge_1",
        edge_type=EdgeType.ASSOCIATION,
    )
    canvas = SimpleNamespace(
        create_subject_relation=lambda source, target, *, edge_type: (
            created_calls.append((source, target, edge_type)) or created_edge
        )
    )
    owner = SimpleNamespace(
        main_window=SimpleNamespace(canvas_controller=canvas),
        selection_manager=SimpleNamespace(elements=elements),
        view=QWidget(),
        tr=lambda text: text,
        _features_map=lambda: features,
        _format_edge_endpoint=lambda endpoint: f"{endpoint.kind.value}:{endpoint.id}",
        update_for_new_edge_selection=lambda edge_id: selected_edges.append(edge_id),
    )
    monkeypatch.setattr(
        context_menu_relations.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("feature:feat_1", True),
    )
    monkeypatch.setattr(
        context_menu_relations,
        "choose_relation_creation",
        lambda *, parent, source, target: SimpleNamespace(
            source=source,
            target=target,
            edge_type=EdgeType.ASSOCIATION,
        ),
    )
    owner.canvas = getattr(getattr(owner, "main_window", None), "canvas_controller", None)
    controller = SubjectMenuPresenter(owner)

    controller.relations._create_relation_from_anchor(SelectionSubject.element("1"))

    assert created_calls == [
        (
            SelectionSubject.element("1"),
            SelectionSubject.feature("feat_1"),
            EdgeType.ASSOCIATION,
        )
    ]
    assert selected_edges == ["edge_1"]
