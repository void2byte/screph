"""Real Canvas framing and nonzero comparison holds for runtime output PNGs."""
from types import SimpleNamespace
from time import monotonic
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow, QScrollArea, QWidget

from application_test_lab.guided_tour.panel_focus import CapturePanelFocus, FullSourceFraming
from application_test_lab.guided_tour.steps_delivery import DeliverySteps
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from screen_selector.selector.ui.canvas.controller import CanvasController
from screen_selector.selector.ui.canvas.workspace.object_display_button import CanvasObjectDisplayButton
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.local_state_service import SelectorLocalStateService
from ui_common.demo_timing import DemoTiming


def test_shared_save_wait_is_owned_by_tour_chapter_before_saving(tmp_path, monkeypatch):
    from application_test_lab.guided_tour import canvas_project
    created = []
    class SaveChapter:
        def __init__(self, tour):
            self.t = tour
            created.append(self)
        def save(self, *, project_name):
            assert project_name == 'object_search'
            assert self.t.canvas_project_chapter is self
            assert self.t.selector.action_handler.default_save_dir == str(tmp_path)
            yield 'save-pending'
    def select(case):
        assert case == 'template'
        yield 'selected'
    tour = SimpleNamespace(output=tmp_path, _select_case=select,
        selector=SimpleNamespace(action_handler=SimpleNamespace(default_save_dir='old')))
    monkeypatch.setattr(canvas_project, 'CanvasProjectChapter', SaveChapter)
    flow = DeliverySteps._act_save_project(tour)
    assert next(flow) == 'selected'
    assert next(flow) == 'save-pending'
    assert tour.canvas_project_chapter is created[0]
    flow.close()


def test_results_wait_for_loading_then_hold_each_full_frame(qtbot, tmp_path, monkeypatch):
    host = QMainWindow()
    qtbot.addWidget(host)
    host.resize(1280, 720)
    view = CanvasWidgetView()
    area = QScrollArea(host)
    area.setWidgetResizable(False)
    area.setWidget(view)
    host.setCentralWidget(area)
    dock = QDockWidget('Processing', host)
    dock.setMinimumHeight(100)
    tools = QWidget()
    tools.setMinimumHeight(100)
    dock.setWidget(tools)
    host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    host.capture_dock, host.active_scroll_area, host.active_canvas_view = dock, area, view
    zoom = ZoomManager()
    host.view_transform = SimpleNamespace(
        focus_canvas_bounds=lambda bounds: zoom.fit_bounds_to_viewport(view, area, bounds))
    loading = QWidget(view)
    loading.setObjectName('canvasFrameLoadingOverlay')
    runtime = QWidget()
    qtbot.addWidget(runtime)
    host.show()
    runtime.show()
    host.resizeDocks([dock], [180], Qt.Orientation.Vertical)
    QApplication.processEvents()
    baseline_height = dock.height()
    state = {'index': -1, 'frames': 0}
    events, evidence, holds, loading_waits = [], [], [], []

    def replace(paths):
        assert [p.rsplit('\\', 1)[-1].rsplit('/', 1)[-1] for p in paths] == [
            'original-found.png', 'shifted-found.png', 'absent-found.png']
        state['frames'] = 3
        return True
    capture = SimpleNamespace(
        model=SimpleNamespace(get_frame_count=lambda: state['frames'],
                              get_current_frame_number=lambda: state['index']),
        source_controller=SimpleNamespace(replace_media_sources=replace,
                                          is_media_update_pending=False))
    host.screen_capture_widget = SimpleNamespace(controller=capture)
    image = QImage(768, 512, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    graph = GraphManager()
    def setting(key, default=None, expected_type=None):
        value = 'general' if key == 'selector.app_mode' else default
        return expected_type(value) if expected_type is not None else value
    owner = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=setting),
                            ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
                            mark_dirty=Mock())
    controller = CanvasController(view, graph, graph, graph.elements, owner,
                                  default_projects_dir=str(tmp_path / 'projects'), parent=host)
    controller.data_manager.trigger_auto_save = Mock()
    context = CanvasImageContext.from_image_size(width=768, height=512,
        capture_context={'source_image_sha256': 'sha256:' + 'b'*64, 'source_mode': 'capture'})
    controller.set_image_source(CanvasImageSource.from_qimage(image, context=context))
    for name, dataset in [('ordinary', False), ('dataset', True)]:
        properties = {'geometry_source_revision': 'a'*64,
                      'geometry_source_size_px': {'w': 768, 'h': 512}}
        if dataset:
            properties['learning_dataset'] = {'format': 'screph.canvas-dataset-binding.v1',
                'dataset_id': 'dataset:parts', 'name': 'Parts', 'task_ref': 'classification.single_label.v1'}
        graph.add_element(ScreenElement(20, 20, 150, 150, id=name, properties=properties))
    button = CanvasObjectDisplayButton(controller, shortcut_host=host, parent=host,
        local_state=SelectorLocalStateService(str(tmp_path / 'layout.json')))
    button.dataset_display_action.trigger()
    original_ids = set(graph.elements)
    assert len(original_ids) == 2
    assert set(controller.visible_elements_map()) == original_ids
    original_pixels = bytes(controller.image_source.image.constBits())
    tour = SimpleNamespace(selector=host, runtime=SimpleNamespace(window=runtime),
        parameters={'show_hints': False, 'narration_enabled': True},
        timing=DemoTiming().for_description_mode(show_hints=False, narration_enabled=True),
        result_dir=tmp_path, scene=SimpleNamespace(view=view, canvas=SimpleNamespace(
            image_source=SimpleNamespace(image=image))),
        _wait=lambda predicate, reason, timeout=30: (predicate, reason),
        _add_evidence=lambda **item: evidence.append(item))
    tour.set_host = lambda window: setattr(tour, 'host', window)
    def point(widget):
        assert widget is host.menuBar()
        yield 0.01
    tour._point = point

    def settle(seconds):
        if seconds == DemoTiming().result_hold:
            assert not loading.isVisible() and not runtime.isVisible()
            assert FullSourceFraming(tour, (768, 512)).visible()
            source, viewport = FullSourceFraming(tour, (768, 512)).geometry()
            assert source.width() >= 600 and source.height() >= 400
            assert not controller.visible_elements_map()
            assert not view.elements_to_draw
            assert not dock.isVisible()
            assert bytes(controller.image_source.image.constBits()) == original_pixels
            holds.append((state['index'], seconds))
        deadline = monotonic() + seconds
        return lambda: monotonic() >= deadline, 'hold'
    tour._settle = settle
    tour.panel_focus = CapturePanelFocus(host, settle, timing=tour.timing)
    for request in tour.panel_focus.focus(tools):
        qtbot.waitUntil(request[0])
        QApplication.processEvents()
    assert dock.height() > baseline_height
    area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())

    def go_frame(index, path):
        state['index'] = index
        loading.show()  # Pixel readiness precedes removal of the visual cover.
        yield 'pixels-ready'
    tour._go_frame = go_frame
    monkeypatch.setattr('application_test_lab.guided_tour.steps_delivery.emit_timing',
                        lambda *_args, **details: events.append(details))
    assert tour.timing.result_hold == 0
    for request in DeliverySteps._act_show_results(tour):
        QApplication.processEvents()
        if isinstance(request, tuple):
            predicate, reason = request
            if 'Canvas' in reason and 'загружен' in reason:
                assert not predicate()
                loading_waits.append(state['index'])
                loading.hide()
            qtbot.waitUntil(predicate)
    assert loading_waits == [0, 1, 2]
    assert holds == [(0, 2.5), (1, 2.5), (2, 2.5)]
    shown = [event for event in events if event['action'] == 'program_output_visible']
    assert [event['frame_index'] for event in shown] == [0, 1, 2]
    assert all(event['target'] == 'Canvas' for event in shown)
    assert [item['output_case'] for item in evidence[:-1]] == ['original', 'shifted', 'absent']
    assert tour.host is host and tour.panel_focus.original_height is None
    assert not dock.isVisible()  # Final snapshot remains spacious.
    tour.panel_focus.close()
    assert dock.isVisible()
    assert set(controller.visible_elements_map()) == original_ids
    assert set(graph.elements) == original_ids
    assert bytes(controller.image_source.image.constBits()) == original_pixels
