import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import screen_selector.selector.ui.shell.dock_builder as dock_builder_module
from screen_selector.local_state_service import (
    SelectorInfoPanelViewState,
    SelectorLocalStateService,
)
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ImageAnnotationEntry
from screen_selector.selector.ui.info_panel.series_cards import build_image_series_cards
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import (
    MainInfoPanelView,
)


_APP = QApplication.instance() or QApplication([])


class _InfoPanel(QWidget):
    opened_by_command = Signal()


def _drain_events() -> None:
    for _ in range(5):
        _APP.processEvents()


def test_info_panel_section_drags_grow_scroll_content_without_squeezing_neighbors(monkeypatch, tmp_path, qtbot):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    view = MainInfoPanelView(controller=None)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(view)
    scroll.resize(400, 600)
    view.show_subject_details("element")
    # The form is taller than this saved preference: a drag must start from
    # the visible boundary rather than spending its first pixels catching up.
    view._set_section_heights(tree=310, properties=110, image_series=340)
    scroll.show()
    _drain_events()

    for key, handle, section in (
        ("tree", view.tree_resize_handle, view.element_tree_tabs),
        ("properties", view.properties_resize_handle, view.element_properties),
        ("image_series", view.image_series_resize_handle, view.image_series),
    ):
        for delta in (70, -40):
            scroll.ensureWidgetVisible(handle)
            _drain_events()
            before = section.height()
            content_before = view.minimumHeight()
            other_sections = [widget for widget in
                (view.element_tree_tabs, view.element_properties, view.image_series) if widget is not section]
            neighbors_before = [widget.height() for widget in other_sections]
            origin = handle.rect().center()
            qtbot.mousePress(handle, Qt.MouseButton.LeftButton, pos=origin)
            qtbot.mouseMove(handle, pos=origin + QPoint(0, delta))
            qtbot.mouseRelease(handle, Qt.MouseButton.LeftButton)
            _drain_events()
            assert section.height() == before + delta
            assert view.minimumHeight() == content_before + delta
            assert [widget.height() for widget in other_sections] == neighbors_before
            assert SelectorLocalStateService().load_info_panel_heights()[key] == section.height()
            assert view.details_group.y() > view.element_tree_tabs.geometry().bottom()
            assert view.image_series.y() > view.element_properties.geometry().bottom()
            assert scroll.verticalScrollBar().maximum() > 0


def test_info_panel_section_heights_are_persisted(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    first_view = MainInfoPanelView(controller=None)
    first_view.resize(360, 720)
    first_view.show()
    first_view.show_subject_details("element")
    _drain_events()

    first_view._set_section_heights(tree=310, properties=280, image_series=340)
    first_view.close()
    first_view.deleteLater()
    _drain_events()

    second_view = MainInfoPanelView(controller=None)
    second_view.resize(360, 720)
    second_view.show()
    second_view.show_subject_details("element")
    _drain_events()

    assert abs(second_view.element_tree_tabs.height() - 310) <= 8
    assert second_view.element_properties.height() == 280
    assert second_view.edge_properties.height() == 280
    assert second_view.image_series.height() == 340

    second_view.close()
    second_view.deleteLater()
    _drain_events()


def test_info_panel_element_graph_is_nested_element_tab(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    try:
        top_level_tabs = [
            view.tabs.tabText(index)
            for index in range(view.tabs.count())
        ]
        element_tabs = [
            view.element_tree_tabs.tabText(index)
            for index in range(view.element_tree_tabs.count())
        ]

        assert "Граф" not in top_level_tabs
        assert "Признаки" not in top_level_tabs
        assert "Иерархия" not in element_tabs
        assert element_tabs == ["Граф", "Дерево", "Датасеты"]
        assert view.element_graph.parent() is view.graph_block
        assert view.feature_properties.parent() is view.details_group
    finally:
        view.close()


def test_info_panel_restores_and_persists_active_tabs(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SelectorLocalStateService().save_info_panel_view_state(
        SelectorInfoPanelViewState(
            active_tab="elements",
            active_element_view_tab="tree",
            focused_element_id="7",
        )
    )

    view = MainInfoPanelView(controller=None)
    try:
        assert view.tabs.currentWidget() is view.elements_tab
        assert view.element_tree_tabs.currentWidget() is view.element_tree_block
        assert view.persisted_focused_element_id() == "7"

        view.tabs.setCurrentWidget(view.diagnostics_tab)
        view.element_tree_tabs.setCurrentWidget(view.element_tree_block)
        _drain_events()

        assert SelectorLocalStateService().load_info_panel_view_state() == (
            SelectorInfoPanelViewState(
                active_tab="diagnostics",
                active_element_view_tab="tree",
                focused_element_id="7",
                focused_subject_kind="element",
                focused_subject_id="7",
            )
        )
    finally:
        view.close()


def test_info_panel_feature_fields_are_embedded_in_details(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_1",
        name="Target pixel",
        description_human="Use this pixel as the action target.",
    )

    try:
        view.show()
        view.show_elements_tab()
        view.show_subject_details("feature")
        view.set_feature_data(feature)
        _drain_events()

        top_level_tabs = [
            view.tabs.tabText(index)
            for index in range(view.tabs.count())
        ]

        assert "Признаки" not in top_level_tabs
        assert view.tabs.currentWidget() is view.elements_tab
        assert view.details_group.title() == "Детали признака"
        assert view.feature_properties.parent() is view.details_group
        assert not view.feature_properties.isHidden()
        assert view.element_properties.isHidden()
        assert view.image_series.isHidden()
        assert view.feature_properties.name_edit.text() == "Target pixel"
        assert (
            view.feature_properties.description_edit.toPlainText()
            == "Use this pixel as the action target."
        )
    finally:
        view.close()


def test_info_panel_restores_late_image_inspection_tab(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SelectorLocalStateService().save_info_panel_view_state(
        SelectorInfoPanelViewState(active_tab="image")
    )

    view = MainInfoPanelView(controller=None)
    image_tab = QWidget()
    try:
        assert view.tabs.currentWidget() is view.elements_tab

        view.add_image_inspection_tab(image_tab)

        assert view.tabs.currentWidget() is image_tab
    finally:
        view.close()


def test_info_panel_restores_tree_column_state(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SelectorLocalStateService().save_info_panel_view_state(
        SelectorInfoPanelViewState(
            expanded_element_ids=("1",),
            element_tree_column_widths=(220, 70),
        )
    )

    view = MainInfoPanelView(controller=None)
    try:
        view.update_element_tree_display(
            {
                "1": {"id": "1", "name": "Parent"},
                "2": {"id": "2", "name": "Child", "parent_id": "1"},
            },
            None,
        )
        assert view.element_tree.element_item_map["1"].isExpanded()
        assert view.element_tree.columnWidth(0) == 220

        view.element_tree.setColumnWidth(0, 260)
        _drain_events()

        assert (
            SelectorLocalStateService()
            .load_info_panel_view_state()
            .element_tree_column_widths[0]
            == 260
        )
    finally:
        view.close()


def test_info_panel_can_exceed_viewport_and_enable_vertical_scrollbar(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    view.show_subject_details("element")
    view._set_section_heights(tree=280, properties=260, image_series=420)

    scroll = QScrollArea()
    scroll.resize(320, 320)
    scroll.setWidgetResizable(True)
    scroll.setWidget(view)
    scroll.show()
    _drain_events()

    assert view.minimumHeight() > scroll.viewport().height()
    assert scroll.verticalScrollBar().maximum() > 0

    scroll.close()


def test_info_panel_scroll_geometry_has_one_height_owner(monkeypatch, tmp_path, qtbot):
    from screen_selector.selector.ui.image_inspection.panel import ImageInspectionPanel

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(controller=None)
    view.add_image_inspection_tab(ImageInspectionPanel())
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(view)

    class GeometryTrace(QObject):
        observed = Signal()

        def __init__(self):
            super().__init__(view)
            self.resizes = []

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Resize:
                self.resizes.append((event.size().width(), event.size().height()))
            return False

    trace = GeometryTrace()
    view.installEventFilter(trace)
    scroll.show()

    # The image-inspection tab's preferred size exceeds its minimum. A second
    # height owner used to alternate those bounds and the scrollbar width.
    for width, height in ((439, 461), (439, 760), (439, 300), (650, 461), (439, 461)):
        scroll.resize(width, height)
        _drain_events()
        trace.resizes.clear()
        view._sync_container_height()
        _drain_events()
        assert trace.resizes == [], "Content must not resize parent-allocated geometry"
        with qtbot.waitSignal(trace.observed, timeout=2000):
            QTimer.singleShot(120, trace.observed.emit)
        assert trace.resizes == [], "Scroll geometry must remain settled at idle"
        assert view.minimumHeight() >= view.main_layout.minimumSize().height()
        assert view.height() >= view.minimumHeight()
        if scroll.viewport().height() < view.minimumHeight():
            assert scroll.verticalScrollBar().maximum() > 0
        else:
            assert scroll.verticalScrollBar().maximum() == 0

    # Growing reviewed sections preserves the working minimum and scrolling;
    # clearing them and enlarging the viewport returns to a settled surface.
    view.show_subject_details("element")
    view._set_section_heights(tree=280, properties=400, image_series=420)
    _drain_events()
    assert view.minimumHeight() > scroll.viewport().height()
    assert scroll.verticalScrollBar().maximum() > 0
    assert view.element_properties.height() >= view.element_properties.minimumSizeHint().height()
    view.clear_details_panel()
    scroll.resize(650, 900)
    _drain_events()
    trace.resizes.clear()
    with qtbot.waitSignal(trace.observed, timeout=2000):
        QTimer.singleShot(120, trace.observed.emit)
    assert trace.resizes == []
    assert scroll.verticalScrollBar().maximum() == 0


def test_info_panel_element_tree_stays_top_aligned_without_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    view.resize(320, 720)
    view.show()
    view.clear_details_panel()
    _drain_events()

    assert view.element_tree_tabs.y() <= 2

    view.close()


def test_info_panel_selection_area_actions_toggle_without_layout_breakage(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    view.resize(360, 720)
    view.show()
    view.show_subject_details("element")
    _drain_events()

    view.set_selection_area_actions_state(selected=True, is_area=True)
    _drain_events()

    assert view.selection_area_actions.isVisible()
    assert view.selection_area_actions.semantics_label.isVisible()
    assert "Структурная область" in view.selection_area_actions.semantics_label.text()
    assert view.selection_area_actions.refresh_button.isVisible()
    assert view.selection_area_actions.attach_button.isVisible()
    assert view.selection_area_actions.attach_all_button.isVisible()
    assert view.selection_area_actions.detach_button.isVisible()
    assert view.selection_area_actions.membership_lock_button.isVisible()
    assert view.selection_area_actions.convert_to_element_button.isVisible()
    assert view.selection_area_actions.create_around_button.isHidden()
    assert view.selection_area_actions.convert_from_element_button.isHidden()
    assert view.image_series.isHidden()

    view.set_selection_area_actions_state(selected=True, is_area=False)
    _drain_events()

    assert view.selection_area_actions.isVisible()
    assert view.selection_area_actions.semantics_label.isHidden()
    assert view.selection_area_actions.refresh_button.isHidden()
    assert view.selection_area_actions.attach_button.isHidden()
    assert view.selection_area_actions.attach_all_button.isHidden()
    assert view.selection_area_actions.detach_button.isHidden()
    assert view.selection_area_actions.membership_lock_button.isHidden()
    assert view.selection_area_actions.convert_to_element_button.isHidden()
    assert view.selection_area_actions.create_around_button.isVisible()
    assert view.selection_area_actions.convert_from_element_button.isVisible()
    assert view.image_series.isVisible()

    view.close()


def test_info_panel_selection_area_basket_controls_are_synced(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    view.resize(420, 720)
    view.show()
    view.show_subject_details("element")
    _drain_events()

    view.set_selection_area_basket_state(
        element_count=2,
        feature_count=1,
        current_subject_available=True,
        current_subject_in_basket=False,
    )
    _drain_events()

    assert view.element_basket.isVisible()
    assert view.feature_basket.isHidden()
    assert view.element_basket.summary_label.text() == (
        "Набор области: элементов=2, признаков=1"
    )
    assert view.element_basket.add_button.isEnabled()
    assert view.element_basket.create_button.isEnabled()
    assert view.element_basket.clear_button.isEnabled()

    view.set_selection_area_basket_state(
        element_count=2,
        feature_count=1,
        current_subject_available=True,
        current_subject_in_basket=True,
    )
    _drain_events()

    assert view.element_basket.add_button.text() == "Уже в наборе"
    assert not view.element_basket.add_button.isEnabled()

    view.set_selection_area_basket_state(
        element_count=0,
        feature_count=0,
        current_subject_available=False,
        current_subject_in_basket=False,
    )
    _drain_events()

    assert view.element_basket.isHidden()
    assert view.feature_basket.isHidden()

    view.show_subject_details("feature")
    view.set_selection_area_basket_state(
        element_count=2,
        feature_count=1,
        current_subject_available=True,
        current_subject_in_basket=False,
    )
    _drain_events()

    assert view.element_basket.isHidden()
    assert view.feature_basket.isVisible()

    view.close()


def test_capture_dock_uses_scrollable_roi_and_info_panels(monkeypatch, qtbot):
    class _ComputePolicy(QObject):
        pending_changed = Signal(object)
        authored_apply = Signal(object)
        submitted = Signal(object)
        completed = Signal(object)

        def clear_pending(self):
            self.pending_changed.emit(None)

        def invalidate(self, *_args):
            self.clear_pending()

    class _CanvasSignals(QObject):
        selection_subject_changed = Signal(object)
        source_image_changed = Signal(object)
        element_geometry_committed = Signal(object)
        element_geometry_edit_pending = Signal(object)

    class _StubWidget(QWidget):
        timeline_presentation_host_changed = Signal(object)
        storage_settings_requested = Signal()

        def __init__(self, *args, **kwargs):
            super().__init__()
            self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: None)
            self.controller = SimpleNamespace(
                view=SimpleNamespace(ui_manager=SimpleNamespace(source_panel=QWidget(self)))
            )
            self.timeline_mounts = []
            self.timeline_releases = []
            self.timeline_widget = QWidget(self)
            timeline_layout = QVBoxLayout(self.timeline_widget)
            self.current_total_counter = QLabel(
                "Frame 7 / 23",
                self.timeline_widget,
            )
            self.current_total_counter.setObjectName(
                "captureTimelineCurrentTotalCounter"
            )
            timeline_layout.addWidget(self.current_total_counter)

        def mount_timeline_presentation(self, host):
            self.timeline_mounts.append(host)
            host.layout().addWidget(self.timeline_widget)
            return self.timeline_widget

        def release_timeline_presentation(self, host):
            self.timeline_releases.append(host)
            self.timeline_widget.setParent(self)

    class _StubToolsPanel(QWidget):
        BTN_WIDTH_L = PANEL_WIDTH_EXTRA = PANEL_MARGIN = 4

        def take_project_bar(self):
            return QWidget(self)

    class _ViewportFollower:
        def __init__(self):
            self.viewport = None

        def follow_viewport(self, viewport):
            self.viewport = viewport

    class _StubCVPanel(_StubWidget):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.automatic_compute = _ComputePolicy(self)
            self.cv_columns_splitter = _ViewportFollower()

        def bind_external_signal(self, signal, callback):
            signal.connect(callback)

    monkeypatch.setattr(dock_builder_module, "ScreenCaptureWidget", _StubWidget)
    monkeypatch.setattr(dock_builder_module, "CVPanel", _StubCVPanel)
    monkeypatch.setattr(
        "screen_selector.selector.application.camera_calibration_workspace.CameraCalibrationWorkspace",
        lambda owner, capture, source_panel: QObject(owner),
    )
    monkeypatch.setattr(
        "screen_selector.selector.application.action_recording_workspace.ActionRecordingWorkspace",
        lambda owner, *_args: QObject(owner),
    )
    monkeypatch.setattr(
        "screen_selector.selector.ui.canvas.widgets.cv_settings_overlay.CanvasCVSettings",
        lambda owner, *_args, **_kwargs: QObject(owner),
    )

    window = QMainWindow()
    qtbot.addWidget(window)
    window.settings_manager = SimpleNamespace(
        get_setting=lambda _key, default=None, **_kwargs: default,
        set_setting=lambda _key, _value: True,
    )
    window.canvas_controller = _CanvasSignals(window)
    window.tools_panel = _StubToolsPanel()
    window.info_panel_widget = _InfoPanel()
    window.translation_manager = object()
    window.image_analysis_widget = QWidget()

    surfaces = dock_builder_module.DockBuilder().build(window)

    assert window.canvas_cv_compute_prompt.policy is window.cv_panel_widget.automatic_compute
    assert window.deferred_cv_binding.panel is window.cv_panel_widget
    assert not window.capture_dock.isHidden()
    assert not window.capture_dock.isFloating()
    assert window.dockWidgetArea(window.capture_dock) == (
        Qt.DockWidgetArea.BottomDockWidgetArea
    )
    tools, inspector, image = surfaces
    assert [surface.id for surface in surfaces] == [
        "selector.tools", "selector.inspector", "selector.image_work",
    ]
    assert all(surface.visible() for surface in surfaces)
    assert window.capture_dock.widget().layout().itemAt(0).widget() is window.capture_container
    assert window.tools_dock.widget().isAncestorOf(window.tools_scroll)
    assert not window.info_panel_scroll.parentWidget().isAncestorOf(window.info_dock_tabs.chat_place)
    inspector.allow(False)
    assert not inspector.visible() and tools.visible() and image.visible()
    inspector.allow(True)
    assert inspector.visible()
    image.allow(False)
    window.capture_container.hide()
    image.allow(True)
    assert not image.visible()
    window.capture_container.show()
    assert image.visible()
    assert window.capture_layout.indexOf(window.capture_timeline_host) == 0
    assert window.capture_layout.indexOf(window.capture_tabs) == 1
    assert window.capture_timeline_host.property(
        "capture_timeline_controls_variant"
    ) == "full"
    assert window.screen_capture_widget.timeline_mounts == [
        window.capture_timeline_host
    ]
    assert window.screen_capture_widget.timeline_widget.parentWidget() is (
        window.capture_timeline_host
    )
    assert window.cv_panel_widget.cv_columns_splitter.viewport is (
        window.cv_panel_scroll.viewport()
    )
    roi_page = window.capture_tabs.widget(1)
    assert roi_page is window.cv_panel_scroll
    assert isinstance(roi_page, QScrollArea)
    assert roi_page.widget() is window.cv_panel_widget
    assert roi_page.widgetResizable() is True
    assert (
        roi_page.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    assert (
        roi_page.verticalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    # Docks shrink only in favour of the central area.
    window.setCentralWidget(QWidget())
    window.resize(1200, 800)
    window.show()
    _drain_events()
    window.resizeDocks(
        [window.capture_dock],
        [1],
        Qt.Orientation.Vertical,
    )
    _drain_events()
    # The dock remains discoverable even when restored state requests a collapse:
    # its floor is the content minimum. An explicit one would keep the dock tall
    # after its content shrinks.
    assert window.capture_dock.height() == window.capture_dock.minimumSizeHint().height()
    assert window.capture_timeline_host.height() >= window.capture_timeline_host.minimumSizeHint().height() > 0
    window.resizeDocks([window.capture_dock], [300], Qt.Orientation.Vertical)
    _drain_events()
    assert window.capture_dock.height() == 300
    assert window.capture_tabs.height() > window.capture_tabs.tabBar().height()
    assert (
        window.capture_tabs.sizePolicy().verticalPolicy()
        == QSizePolicy.Policy.Ignored
    )
    # LearningWorkspaceCoordinator adds this page after dock construction.
    learning_tab = QWidget(window.capture_tabs)
    learning_tab.setObjectName("learningWorkspaceCompositionTestPage")
    window.capture_tabs.addTab(learning_tab, "Датасеты и обучение")
    for page in (
        window.screen_capture_widget,
        window.feature_assets_review_widget,
        window.image_analysis_widget,
        learning_tab,
    ):
        window.capture_tabs.setCurrentWidget(page)
        _drain_events()
        assert window.capture_timeline_host.isVisible()
        assert window.screen_capture_widget.timeline_widget.parentWidget() is (
            window.capture_timeline_host
        )
        assert window.screen_capture_widget.current_total_counter.isVisible()
        assert window.screen_capture_widget.current_total_counter.text() == (
            "Frame 7 / 23"
        )
    window.capture_dock.hide()
    _drain_events()
    assert window.screen_capture_widget.timeline_widget.parentWidget() is (
        window.capture_timeline_host
    )
    assert not window.screen_capture_widget.timeline_releases
    window.capture_dock.show()
    _drain_events()
    assert window.capture_timeline_host.isVisible()
    toggle = window.capture_dock_title_bar.findChild(
        QWidget, "capture_timeline_visibility_button"
    )
    assert window.capture_dock.titleBarWidget() is window.capture_dock_title_bar
    toggle.click()
    _drain_events()
    assert window.capture_timeline_host.isHidden()
    assert window.capture_tabs.currentWidget() is learning_tab
    assert window.capture_tabs.isVisible()
    toggle.click()
    _drain_events()
    assert window.capture_timeline_host.isVisible()
    assert window.screen_capture_widget.current_total_counter.text() == "Frame 7 / 23"
    assert window.screen_capture_widget.timeline_widget.parentWidget() is window.capture_timeline_host
    assert isinstance(window.info_panel_scroll, QScrollArea)
    assert not hasattr(window.info_panel_scroll, "_screph_scroll_content_guard")
    assert window.info_dock.isAncestorOf(window.info_panel_scroll)
    assert window.info_panel_scroll.widget() is window.info_panel_widget
    assert (
        window.info_panel_scroll.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    assert (
        window.info_panel_scroll.verticalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )

    window.close()


def test_info_panel_edge_details_use_relation_widget(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    edge = Edge(
        id="edge_1",
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        description="move next",
        properties={"role": "primary"},
    )

    view.set_edge_data(edge, source_text="1: Source", target_text="2: Target")
    view.show_subject_details("edge")

    assert view.element_properties.isHidden()
    assert not view.edge_properties.isHidden()
    assert view.image_series.isHidden()
    assert view.edge_properties.type_combo.currentData() == EdgeType.ASSOCIATION.value
    assert view.edge_properties.description_edit.toPlainText() == "move next"
    assert "primary" in view.edge_properties.properties_edit.toPlainText()

    view.close()


def test_edge_relation_widget_emits_endpoint_repoint(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    view = MainInfoPanelView(controller=None)
    edge = Edge(
        id="edge_1",
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
    )
    emitted = []
    view.edge_endpoint_repoint_requested.connect(
        lambda role, kind, subject_id: emitted.append((role, kind, subject_id))
    )

    view.set_edge_data(
        edge,
        source_text="1: Source",
        target_text="2: Target",
        endpoint_options=[
            ("element", "1", "element:1"),
            ("feature", "feat_1", "feature:feat_1"),
        ],
    )
    view.edge_properties.endpoint_combo.setCurrentIndex(1)
    view.edge_properties.repoint_target_button.click()

    assert emitted == [("target", "feature", "feat_1")]

    view.close()


def test_image_series_cards_expose_cv_run_human_note():
    entry = ImageAnnotationEntry(
        image_path="",
        annotation="mask run",
        cv_metadata={
            "run_id": "run_1",
            "human_note": "Use this run as mask evidence.",
            "primary_output_kind": "cutout",
            "primary_output_artifact_ref": "cv/run_1/cutout.png",
            "assets": [
                {
                    "kind": "cutout",
                    "role": "standard_output",
                    "artifact_ref": "cv/run_1/cutout.png",
                    "path": "",
                }
            ],
        },
        cv_run_id="run_1",
        output_kind="cutout",
        artifact_ref="cv/run_1/cutout.png",
    )

    cards = build_image_series_cards([entry], lambda path: path)

    assert cards[0]["human_note"] == "Use this run as mask evidence."


def test_info_panel_shows_last_feature_operation_outside_feature_details():
    view = MainInfoPanelView(controller=None)
    try:
        view.set_feature_operation_result(
            {
                "operation": "delete_feature",
                "subject_kind": "feature",
                "subject_id": "feat_deleted",
                "status": "ok",
                "removed_relation_ids": ["edge_1"],
                "removed_match_ids": ["match_1", "match_2"],
                "error": "",
            }
        )

        text = view.feature_operation_result_label.text()
        assert not view.feature_operation_result_label.isHidden()
        assert "delete_feature" in text
        assert "feature:feat_deleted" in text
        assert "удалено связей: 1" in text
        assert "совпадений: 2" in text
    finally:
        view.close()
        view.deleteLater()
