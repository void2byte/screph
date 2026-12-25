"""The documentation route stays in the validated demo and real UI graph paths."""
from types import SimpleNamespace
from contextlib import nullcontext

import pytest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QGroupBox, QLabel, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget


IDS = (
    "main-window", "program-modes", "simplified-mode", "manual-control", "settings", "projects", "history",
    "processing-graph",
)


def _drain(flow):
    return list(flow)


def _finish(flow):
    while True:
        try:
            next(flow)
        except StopIteration as result:
            return result.value


@pytest.mark.parametrize("surface", IDS)
def test_documentation_prepares_its_own_surfaces_without_overview_cues(surface):
    from application_test_lab.documentation_tour.navigation import DocumentationNavigation

    nav = object.__new__(DocumentationNavigation)
    nav._lighting = None
    nav.show = lambda selected: iter((selected,))
    assert list(nav.prepare(surface)) == [surface]
    assert nav._prepared_surface == surface


def test_documentation_tour_plan_factory_and_narration(tmp_path, qtbot):
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.documentation_tour.content import SCENES
    from application_test_lab.documentation_tour.execution import DocumentationTourExecution
    from application_test_lab.narration import normalized_text
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution

    identity = "demo.documentation-surfaces"
    catalog = {item.scenario_id: item for item in scenario_catalog()}
    assert identity in catalog
    assert tuple(scene.surface for scene in SCENES) == IDS
    assert all(scene.narration and scene.speech_text for scene in SCENES)
    inventory = set(source_texts().values())
    assert all(normalized_text(scene.speech_text) in inventory for scene in SCENES)
    plan = demo_plan([identity], {"record_video": True, "video_steps": "history,processing-graph"})
    assert plan.parameters[identity]["video_steps"] == "history,processing-graph"
    execution = create_execution(identity, SimpleNamespace(workspace_root=tmp_path),
                                 parameters=plan.parameters[identity])
    assert isinstance(execution, DocumentationTourExecution)
    assert execution.scenario_id == identity


@pytest.mark.parametrize("initial", [False, True])
@pytest.mark.parametrize("complete", [False, True])
@pytest.mark.parametrize("info_open", [False, True])
def test_interaction_mode_restores_original_after_completion_or_cancel(qtbot, initial, complete, info_open):
    from application_test_lab.documentation_tour.interaction_mode import InteractionModeWalkthrough
    from ui_common.information_popover import InformationButton

    class Settings:
        value = initial

        def get_setting(self, key, *, expected_type):
            assert key == "general.simplified_mode" and expected_type is bool
            return self.value

        def set_setting(self, key, value):
            assert key == "general.simplified_mode"
            self.value = value

    page = QWidget()
    qtbot.addWidget(page)
    page.settings_manager = Settings()
    layout = QVBoxLayout(page)
    page.interaction_group = QGroupBox("Работа с интерфейсом", page)
    layout.addWidget(page.interaction_group)
    group = QVBoxLayout(page.interaction_group)
    control = page.simplified_mode_checkbox = QCheckBox("Упрощённый режим", page.interaction_group)
    control.setObjectName("general_simplified_mode")
    control.setChecked(initial)
    group.addWidget(control)
    page.simplified_mode_info = InformationButton(
        page.interaction_group, title="Упрощённый режим",
        text="Ручная настройка остаётся доступна",
    )
    page.simplified_mode_info.setObjectName("generalSimplifiedModeInfo")
    group.addWidget(page.simplified_mode_info)
    control.toggled.connect(lambda enabled: page.settings_manager.set_setting("general.simplified_mode", enabled))
    page.resize(700, 260)
    page.show()
    qtbot.waitUntil(lambda: control.isVisible())
    if info_open:
        page.simplified_mode_info.click()

    def click(widget):
        qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, widget.height() // 2))
        yield None

    def wait(predicate, *_args):
        assert predicate()
        return None

    ex = SimpleNamespace(host=page, wait=wait, settle=lambda _seconds: None,
                         presentation=SimpleNamespace(click=click, timing=SimpleNamespace(result_hold=0)))
    nav = SimpleNamespace(ex=ex, main_window=page, _open_main_page=lambda _name: page,
                          _maximize_host=lambda _window: None, _point=lambda _widget: iter((None,)))
    walkthrough = InteractionModeWalkthrough(nav)
    _drain(walkthrough.prepare())
    enabled_evidence = _finish(walkthrough.present(True))
    assert control.isChecked() and page.settings_manager.value
    assert enabled_evidence[0]["native_click"] is (not initial)
    assert enabled_evidence[0]["explanation_target"] == "generalSimplifiedModeInfo"
    assert enabled_evidence[0]["explanation_visible"]
    assert page.simplified_mode_info.popup.isVisible()
    if complete:
        disabled_evidence = _finish(walkthrough.present(False))
        assert not control.isChecked() and not page.settings_manager.value
        assert disabled_evidence[0]["native_click"]
    walkthrough.close()
    walkthrough.close()  # Cleanup is also safe after an earlier cancellation.
    assert control.isChecked() is initial
    assert page.settings_manager.value is initial
    assert page.simplified_mode_info.popup.isVisible() is info_open


def test_processing_graph_uses_real_snippet_and_restores_editor(monkeypatch, qtbot):
    import application_test_lab.documentation_tour.navigation as module
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_PIPELINE_GRAPH
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

    selector = QWidget()
    qtbot.addWidget(selector)
    mode_box = QComboBox(selector)
    mode_box.addItem("Операция")
    mode_box.setItemData(0, "single_method", MODE_KEY_ROLE)
    mode_box.addItem("Граф")
    mode_box.setItemData(1, UI_MODE_PIPELINE_GRAPH, MODE_KEY_ROLE)
    view = QWidget(selector)
    original = GraphSpec()
    events = []

    class GraphHost(QWidget):
        graph_view = SimpleNamespace(view=view, fit_to_graph=lambda: events.append("fit"))

        def __init__(self):
            super().__init__(selector)
            self.spec = original

        def get_graph_spec(self):
            return self.spec

        def hydrate_graph_spec(self, spec):
            events.append("restore" if spec is original else "prepare")
            self.spec = spec

    host = GraphHost()
    qtbot.addWidget(host)
    button = QPushButton("Expand", selector)
    panel = SimpleNamespace(mode_box=mode_box, pipeline_editor=SimpleNamespace(
        graph_host=host, graph_stage_gallery_btn=button))
    selector.cv_panel_widget = panel
    selector.cv_panel_scroll = QWidget(selector)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    def expand(target):
        assert target is button
        panel._pipeline_stage_gallery_window = dialog
        yield None
    ex = SimpleNamespace(selector=selector, presentation=SimpleNamespace(click=expand),
                         wait=lambda predicate, *_args: predicate, settle=lambda _seconds: None)
    nav = object.__new__(module.DocumentationNavigation)
    nav.ex = ex
    nav.selector = selector
    nav._history_menu = None
    nav._project_dialog = None
    nav._graph_original = None
    nav._graph_mode_index = None
    nav._interaction_mode = SimpleNamespace(close=lambda: None)
    nav._select_capture_page = lambda _page: events.append("page")
    nav._point = lambda _widget: iter((None,))
    nav._own = lambda window: events.append("own")
    nav._maximize_host = lambda window: events.append("maximize")
    nav.assert_processing_graph_visible = lambda: {}
    monkeypatch.setattr("screen_selector.cv.panel.mode.update_visible_groups_for_mode",
                        lambda _panel: events.append("mode"))
    monkeypatch.setattr(module.OverviewNavigation, "close", lambda _self: events.append("close"))
    _drain(nav._show_processing_graph())
    assert host.spec is not original
    assert [node.node_type for node in host.spec.nodes] == ["source_image", "canny", "result_output"]
    assert len(host.spec.edges) == 2
    assert mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_PIPELINE_GRAPH
    assert events[:3] == ["page", "mode", "prepare"]
    nav.close()
    assert host.spec is original
    assert mode_box.currentIndex() == 0
    assert events[-3:] == ["restore", "mode", "close"]


def test_scene_presentation_yields_wait_and_returns_action_evidence():
    from application_test_lab.documentation_tour.navigation import DocumentationNavigation

    nav = object.__new__(DocumentationNavigation)
    nav._prepared_surface = "projects"
    nav._project_dialog = SimpleNamespace(
        projects_tree=SimpleNamespace(objectName=lambda: "projectTree",
                                      model=lambda: SimpleNamespace(rowCount=lambda: 1)),
    )
    nav.ex = SimpleNamespace(settle=lambda _seconds: "cooperative-wait")
    flow = nav.present("projects")
    assert next(flow) == "cooperative-wait"
    assert _finish(flow) == [{"target": "projectTree", "action": "project_visible", "rows": 1}]


def test_project_media_crop_tracks_visible_splitter_in_source_pixels(qtbot):
    from application_test_lab.documentation_tour.navigation import _project_media_crop

    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    path = QLabel("Temporary project path", dialog)
    layout.addWidget(path)
    splitter = QSplitter(dialog)
    tabs = QTabWidget(splitter)
    tabs.addTab(QWidget(), "Projects")
    splitter.addWidget(tabs)
    splitter.addWidget(QLabel("Minimap", splitter))
    layout.addWidget(splitter, 1)
    footer = QPushButton("Close", dialog)
    layout.addWidget(footer)
    dialog.tabs = tabs
    dialog.resize(820, 520)
    dialog.show()
    qtbot.waitUntil(lambda: splitter.width() > 0 and splitter.height() > 0)

    crop = _project_media_crop(dialog)
    origin = splitter.mapTo(dialog, QPoint(0, 0))
    dpr = dialog.devicePixelRatioF()
    assert crop == [round(origin.x() * dpr), round(origin.y() * dpr),
                    round((origin.x() + splitter.width()) * dpr) - round(origin.x() * dpr),
                    round((origin.y() + splitter.height()) * dpr) - round(origin.y() * dpr)]
    image = dialog.grab().toImage()
    assert crop[0] >= 0 and crop[1] > 0
    assert crop[0] + crop[2] <= image.width()
    assert crop[1] + crop[3] <= image.height()
    assert crop[1] >= round((path.y() + path.height()) * dpr)
    assert crop[1] + crop[3] <= round(footer.y() * dpr)


def test_shared_presenter_records_selected_scene_actions(monkeypatch, qtbot, tmp_path):
    import application_test_lab.program_overview.execution as presenter
    from application_test_lab.documentation_tour.content import SCENES
    from application_test_lab.documentation_tour.navigation import DocumentationNavigation

    selector = QWidget()
    qtbot.addWidget(selector)

    class Recording:
        def __init__(self, *_args, **_kwargs):
            pass

        def start_step(self, *_args, **_kwargs):
            pass

        def end_step(self):
            pass

        def close(self):
            pass

    class Presentation:
        def __init__(self, *_args):
            self.cursor = SimpleNamespace()
            self.overlay = SimpleNamespace(badge=SimpleNamespace(setText=lambda _text: None))

        def present(self, *_args):
            pass

    class Navigation(DocumentationNavigation):
        def __init__(self, ex):
            self.ex = ex
            self._project_dialog = SimpleNamespace(
                projects_tree=SimpleNamespace(objectName=lambda: "projectTree",
                    model=lambda: SimpleNamespace(rowCount=lambda: 1)),
            )

        def prepare(self, surface):
            self._prepared_surface = surface
            yield None

    def no_voice(*_args, **_kwargs):
        yield None

    monkeypatch.setattr(presenter, "TourRecording", Recording)
    monkeypatch.setattr(presenter, "DemoPresentation", Presentation)
    monkeypatch.setattr(presenter, "show_introduction", no_voice)
    monkeypatch.setattr("application_test_lab.narration.start_speaking", lambda *_args: None)
    monkeypatch.setattr("application_test_lab.narration.finish_speaking", no_voice)
    ex = SimpleNamespace(
        selector=selector, scenario_id="demo.documentation-surfaces", output=tmp_path,
        parameters={"record_video": False, "video_fps": "24", "show_hints": False,
                    "narration_enabled": False, "screenshots": False},
        final_evidence={}, defer=lambda *_args: None,
        settle=lambda _seconds: None, progress=SimpleNamespace(emit=lambda *_args: None),
        cancel_requested=False,
    )
    project_scene = next(scene for scene in SCENES if scene.surface == "projects")
    _drain(presenter.present_scenes(ex, (project_scene,), Navigation, "Окна Screph"))
    assert ex.final_evidence["overview_scenes"][0]["actions"] == [
        {"target": "projectTree", "action": "project_visible", "rows": 1},
    ]


def test_history_popup_returns_to_journey_and_closes_owned_menu(monkeypatch, tmp_path, qtbot):
    import application_test_lab.documentation_tour.navigation as module
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMenu, QToolButton

    button = QToolButton()
    menu = QMenu(button)
    for title in ("Canvas", "До перемещения", "Перемещение"):
        menu.addAction(title)
    button.setMenu(menu)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    qtbot.addWidget(button)
    button.show()
    subject = object()
    stack = SimpleNamespace(value=0, index=lambda: stack.value)
    canvas = SimpleNamespace(selection_subject=None, set_image_source=lambda _source: None)
    scene = SimpleNamespace(
        canvas=canvas, history=SimpleNamespace(stack=stack),
        view=SimpleNamespace(set_scale_factor=lambda _value: None),
        add=lambda *_args, **_kwargs: subject, tool=lambda _mode: None,
        click=lambda *_args: setattr(canvas, "selection_subject", subject),
        press=lambda *_args: None, move=lambda *_args, **_kwargs: None,
        release=lambda *_args: setattr(stack, "value", 1),
        accept_geometry_change=nullcontext,
    )
    selector = SimpleNamespace(
        active_scroll_area=SimpleNamespace(viewport=lambda: SimpleNamespace(
            width=lambda: 900, height=lambda: 700)),
        history_navigator_widget=SimpleNamespace(history_button=button, history_menu=menu),
    )
    hosts = []
    ex = SimpleNamespace(scene=scene, wait=lambda predicate, *_args: predicate,
                         set_host=hosts.append)
    nav = object.__new__(module.DocumentationNavigation)
    nav.ex, nav.selector = ex, selector
    nav.descriptor = tmp_path / "project" / "canvas_tutorial.json"
    nav._history_menu = None
    nav._close_project_dialog = nav._activate_selector = lambda: None
    nav._point = lambda _button: iter((None,))
    monkeypatch.setattr(module, "QImage", lambda _path: SimpleNamespace(
        isNull=lambda: False, width=lambda: 768, height=lambda: 512))
    monkeypatch.setattr(module, "CanvasImageSource", SimpleNamespace(from_qimage=lambda _image: object()))
    monkeypatch.setattr(module, "emit_timing", lambda *_args, **_kwargs: None)
    flow = nav._show_history()
    assert next(flow)()
    assert next(flow) is None
    # A blocking mouseClick would return only after this safety close and the
    # visibility predicate would fail, instead of hanging the test process.
    safety_close = QTimer(menu)
    safety_close.setSingleShot(True)
    safety_close.timeout.connect(menu.close)
    safety_close.start(1000)
    assert next(flow)()
    assert menu.isVisible() and not hosts
    _finish(flow)
    assert hosts == [menu]
    assert not menu.grab().isNull()
    safety_close.stop()
    nav._close_history_menu()
    assert not menu.isVisible()


def test_expanded_real_graph_keeps_cards_visible_and_restores_clipped_parent(qtbot):
    import pytest
    from application_test_lab.documentation_tour.navigation import DocumentationNavigation
    from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import CVMethodGraphViewWidget
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
    from screen_selector.cv.pipeline.method_graph_ui.snippets import build_method_flow_snippet_package
    from screen_selector.cv.pipeline.stage_gallery import PipelineStageGalleryDialog, StageGallerySnapshot

    clipped = QWidget()
    qtbot.addWidget(clipped)
    clipped.resize(650, 300)
    parent = QWidget(clipped)
    parent.setGeometry(0, -400, 650, 850)
    layout = QVBoxLayout(parent)
    graph = CVMethodGraphViewWidget(parent)
    layout.addWidget(graph)
    package = build_method_flow_snippet_package("preprocess_canny_contours")
    graph.set_graph_spec(GraphSpec(nodes=list(package.nodes), edges=list(package.edges)))
    clipped.show()
    qtbot.waitUntil(lambda: graph.view.viewport().isVisible())
    graph.fit_to_graph()
    nav = object.__new__(DocumentationNavigation)
    nav.selector = SimpleNamespace(cv_panel_widget=SimpleNamespace(
        pipeline_editor=SimpleNamespace(graph_host=SimpleNamespace(graph_view=graph))))
    assert graph.scene.sceneRect().isValid()
    with pytest.raises(RuntimeError, match="mapped=.*visible="):
        nav.assert_processing_graph_visible()

    dialog = PipelineStageGalleryDialog()
    qtbot.addWidget(dialog)
    dialog.set_context(panel=SimpleNamespace(), source="graph",
                       provider=lambda: StageGallerySnapshot("graph", ()), editor_widget=graph)
    dialog.resize(1100, 750)
    dialog.show()
    qtbot.waitUntil(lambda: graph.view.viewport().visibleRegion().contains(graph.view.viewport().rect()))
    graph.fit_to_graph()
    geometry = nav.assert_processing_graph_visible()
    assert geometry["mapped_bounds"][1] >= geometry["visible_bounds"][1]
    dialog.resize(1000, 700)
    qtbot.waitUntil(lambda: graph.view.viewport().height() < 750)
    graph.fit_to_graph()
    nav.assert_processing_graph_visible()
    dialog.close()
    assert graph.parentWidget() is parent and layout.indexOf(graph) == 0
    with pytest.raises(RuntimeError, match="Карточки графа обрезаны"):
        nav.assert_processing_graph_visible()


def test_documentation_capture_checks_current_graph_before_grab(monkeypatch):
    import pytest
    from application_test_lab.documentation_tour.execution import DocumentationTourExecution
    from application_test_lab.program_overview.execution import ProgramOverviewExecution

    captures = []
    monkeypatch.setattr(ProgramOverviewExecution, "screenshot", lambda _self, name: captures.append(name))
    def clipped():
        raise RuntimeError("clipped at capture")
    ex = SimpleNamespace(navigation=SimpleNamespace(_prepared_surface="processing-graph",
                                                    assert_processing_graph_visible=clipped),
                         final_evidence={})
    with pytest.raises(RuntimeError, match="clipped at capture"):
        DocumentationTourExecution.screenshot(ex, "08-processing-graph")
    assert captures == []
