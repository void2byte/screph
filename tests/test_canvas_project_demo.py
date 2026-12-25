"""Canvas project history uses real Qt pointer input at the live zoom level."""
import os
import json
from hashlib import sha256
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from application_test_lab.canvas.scene import CanvasScene
from application_test_lab.guided_tour.canvas_project import CanvasProjectChapter, _saved_mask_checks
from application_test_lab.guided_tour.overlay import TourCursor
from application_test_lab.guided_tour.steps_canvas import CanvasSteps
from application_test_lab.performance import PerformanceRecorder
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.image_source import CanvasImageSource
from test_selector_canvas_selection_area_multi_selection import _make_controller, _add_element
from ui_common.demo_timing import DemoTiming


def test_save_reapplies_offline_profile_after_import_resets_project(qtbot):
    from PySide6.QtWidgets import QWidget
    from screen_selector.selector.application.save_profile_service import get_default_save_profile

    original = get_default_save_profile()
    current, calls, evidence = [original], [], []
    def set_profile(profile, **options):
        current[0] = profile
        calls.append(options)

    handler = SimpleNamespace(set_save_profile=set_profile, get_save_profile=lambda: current[0])
    panel = QWidget()
    qtbot.addWidget(panel)
    delivery = QPushButton('Code', panel)
    delivery.setObjectName('CVDeliveryCode')
    delivery.setCheckable(True)
    delivery.setChecked(True)
    selector = SimpleNamespace(action_handler=handler, cv_panel_scroll=panel,
        tools_panel=SimpleNamespace(save_btn=object()),
        capture_tabs=SimpleNamespace(setCurrentWidget=lambda _: None))
    image = QImage(1, 1, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.gray)
    tour = SimpleNamespace(original_profile=original, panel=panel, selector=selector,
        scene=SimpleNamespace(canvas=SimpleNamespace(image_source=SimpleNamespace(image=image), edges_map={})),
        _wait=lambda *_: 'delivery-ready', _add_evidence=lambda **row: evidence.append(row))
    chapter = SimpleNamespace(t=tour, geometry_snapshot=lambda: {})
    chapter.apply_save_profile = lambda: CanvasProjectChapter.apply_save_profile(chapter)
    def open_dialog(*_, **options):
        # Observe the profile at the actual Save boundary, after new-project
        # import replaced the preparation-time state with user defaults.
        assert current[0].result_project.agent_documents.enabled is False
        assert current[0].result_project.python_environment.enabled is False
        assert options == {'feedback': False}
        yield 'save-dialog'
    chapter.open_dialog = open_dialog
    chapter.apply_save_profile()
    current[0] = original  # New-project reset during the real media import.
    flow = CanvasProjectChapter.save(chapter)
    assert next(flow) == 'delivery-ready'
    assert next(flow) == 'save-dialog'
    flow.close()
    assert calls == [{'persist_user_settings': False}] * 2
    assert original == get_default_save_profile()
    assert delivery.isChecked()
    assert evidence == [dict(demo_save_profile=dict(open_code_tool_after_save=False,
        agent_documents_enabled=False, python_environment_enabled=False,
        allow_network=False, sync_dependencies=False))]


def test_save_recap_requires_actual_completion_and_keeps_operation_deadline(monkeypatch):
    from application_test_lab import narration, demo_timing
    voice = SimpleNamespace(busy=False, error='')
    click = SimpleNamespace(done=False)
    spoken, events = [], []
    tour = SimpleNamespace(steps=[dict(id='first', result_narration='First verified result'),
        dict(id='second', result_narration='Second verified result'),
        dict(id='future', result_narration='Unverified future result')],
        records=[dict(id='first', status='passed'), dict(id='second', status='passed'),
                 dict(id='future', status='not_started')])
    monkeypatch.setattr(narration, 'narrator', lambda _: voice)
    def speak(_, text):
        spoken.append(text)
        voice.busy = True
    monkeypatch.setattr(narration, 'start_speaking', speak)
    monkeypatch.setattr(demo_timing, 'emit_timing', lambda *_, **row: events.append(row))
    monkeypatch.setattr(narration, 'finish_speaking', lambda _: iter(('finish-speaking',)))
    def wait(predicate, reason, seconds):
        yield predicate, reason, seconds
    chapter = SimpleNamespace(t=tour, visual_wait=wait)
    flow = CanvasProjectChapter.wait_for_save(chapter, click, 37.)
    predicate, reason, deadline = next(flow)
    assert reason == 'Сохранение не завершилось' and deadline == 37.
    assert predicate() is False
    assert spoken == ['Second verified result']
    assert predicate() is False and len(spoken) == 1
    voice.busy = False
    assert predicate() is False
    voice.busy = False
    assert predicate() is False  # All recaps ended; Save has not returned.
    assert spoken == ['Second verified result', 'First verified result']
    assert [row['source_scene'] for row in events] == ['second', 'first']
    click.done = True
    assert predicate() is True and len(spoken) == 2
    assert next(flow) == 'finish-speaking'
    with pytest.raises(StopIteration):
        next(flow)


@pytest.mark.parametrize("threshold,locked", [(10, False), (30, False), (30, True)])
def test_project_history_moves_nested_template_at_live_zoom(qtbot, threshold, locked):
    original_threshold = QApplication.startDragDistance()
    QApplication.setStartDragDistance(threshold)
    canvas, view, _frame, _feature = _make_controller()
    qtbot.addWidget(view)
    view.resize(900, 500)
    view.show()
    canvas.elements_map.clear()
    canvas.features_map.clear()
    image = QImage(768, 512, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.gray)
    canvas.set_image_source(CanvasImageSource.from_qimage(image))
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    _add_element(canvas, "search", (16, 16, 752, 496))
    template = _add_element(canvas, "template", (237, 139, 476, 331))
    canvas.set_object_display_mode("all")
    canvas.set_mode("select")
    view.set_scale_factor(.404)
    canvas.update_view()
    scene = object.__new__(CanvasScene)
    scene.canvas, scene.view, scene.history = canvas, view, history
    scene.selector = view
    scene.performance = PerformanceRecorder()
    scene._presentation_mouse = None
    subject = scene.subject("ordinary", template.id)
    cursor = TourCursor(view)
    qtbot.addWidget(cursor)
    tour = SimpleNamespace(scene=scene, subjects={"template": subject}, cursor=cursor,
        timing=DemoTiming(), parameters={"reduced_motion": False}, held_point=None,
        gesture_active=False, _settle=lambda seconds: ("settle", seconds))
    def select_case(case):
        scene.click(284.8, 177.4)
        assert canvas.selection_subject == subject
        yield ("settle", 0)
    tour._select_case = select_case
    def point_canvas(x, y):
        scene.move(x, y)
        yield ("settle", 0)
    tour._point_canvas = point_canvas
    tour._wait = lambda predicate, message, seconds=20: ("wait", predicate, message, seconds)
    tour._drag_gesture = lambda *args, **kwargs: CanvasSteps._drag_gesture(tour, *args, **kwargs)
    tour._drag = lambda *args, **kwargs: CanvasSteps._drag(tour, *args, **kwargs)
    scene.action = lambda action: history.undo() if action == "selectorUndoAction" else history.redo()
    evidence = []
    tour._add_evidence = lambda **values: evidence.append(values)
    reset = QPushButton("100%", view)
    reset.setGeometry(780, 400, 80, 30)
    reset.show()
    resets = []
    reset.clicked.connect(lambda: (resets.append(True), view.set_scale_factor(1.0)))
    tour.selector = SimpleNamespace(tools_panel=SimpleNamespace(zoom_reset_btn=reset))
    def click_widget(widget):
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        yield ("settle", 0)
    tour._click_widget = click_widget
    chapter = SimpleNamespace(t=tour, reveal=lambda widget: iter(()))
    chapter.move_template = lambda: CanvasProjectChapter.move_template(chapter)
    chapter.visual_wait = lambda predicate, message: iter((tour._wait(predicate, message),))
    try:
        # At a native threshold above the observed 18px, the old image-space
        # gesture is only a click: no translation and no undo command.
        start, end = (356.5, 235), (380.5, 251)
        distance = (scene.point(*end) - scene.point(*start)).manhattanLength()
        if threshold > distance:
            scene.press(*start)
            scene.move(*end, held=True)
            scene.release(*end)
            assert scene.bounds(subject) == (237, 139, 476, 331)
            assert history.stack.count() == 0
        if locked:
            canvas.set_object_locked("element", template.id, True)
        def run():
            for request in CanvasProjectChapter.edit_history(chapter):
                if request[0] == "wait":
                    qtbot.waitUntil(request[1], timeout=round(request[3] * 1000))
                else:
                    qtbot.wait(round(request[1] * 1000))
        if locked:
            with pytest.raises(AssertionError, match="Перемещение не изменило рамку"):
                run()
            assert evidence == []
            return
        run()
        assert evidence[0]["undo_redo_verified"]
        assert scene.bounds(subject) == (237, 139, 476, 331)
        assert history.stack.count() == 1
        assert resets == [True]
        assert evidence[0]["moved"] == [261, 155, 500, 347]
    finally:
        cursor.stop()
        QApplication.setStartDragDistance(original_threshold)


@pytest.mark.parametrize('damage', [None, 'roi', 'pixels', 'file', 'crop'])
def test_reopened_mask_matches_original_pixels_and_roi(tmp_path, damage):
    import cv2
    import numpy as np

    # Persisted outputs contain a tight crop; the receipt describes the full
    # authored ROI. A matching run ID alone must not accept a damaged result.
    mask = np.array([[0, 255, 0], [255, 0, 255]], dtype=np.uint8)
    full = np.zeros((5, 7), dtype=np.uint8)
    full[1:3, 2:5] = mask
    artifacts = tmp_path / 'artifacts'
    artifacts.mkdir()
    path = artifacts / 'mask.png'
    assert cv2.imwrite(str(path), mask)
    asset = dict(kind='mask', artifact_ref='mask.png', sha256=sha256(path.read_bytes()).hexdigest(),
        coordinate_contract=dict(roi_window_px=dict(x=20, y=30, w=7, h=5),
                                 selection_context=dict(element_id='2')),
        metadata=dict(source_window_in_base_roi_px=dict(x=2, y=1, w=3, h=2)))
    record = dict(run_id='saved-run', element_id='2', roi=[20, 30, 7, 5],
                  mask_sha256=sha256(full.tobytes()).hexdigest())
    if damage == 'roi':
        asset['coordinate_contract']['roi_window_px']['x'] += 1
    elif damage == 'pixels':
        mask[0, 0] = 255
        assert cv2.imwrite(str(path), mask)
        asset['sha256'] = sha256(path.read_bytes()).hexdigest()
    elif damage == 'file':
        path.write_bytes(b'corrupt PNG')
    elif damage == 'crop':
        asset['metadata']['source_window_in_base_roi_px']['x'] = 6
    (tmp_path / 'manifest.json').write_text(json.dumps(dict(cv_runs=[dict(
        run_id='saved-run', outputs=dict(assets=[asset]))])), encoding='utf-8')
    package = SimpleNamespace(project_dir=str(tmp_path), payload=dict(
        artifact_root='artifacts', cv_result_manifest_path='manifest.json'))
    if damage:
        with pytest.raises(AssertionError):
            _saved_mask_checks(package, {'template': record})
    else:
        checked = _saved_mask_checks(package, {'template': record})
        assert checked['template']['mask_sha256'] == record['mask_sha256']


def test_reopen_shows_each_persisted_mask_without_recalculating_stale_intent(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget, QVBoxLayout
    from screen_selector.selector.ui.info_panel.views.image_series_widget import ImageSeriesWidget
    from application_test_lab.guided_tour.mask_focus import _mask_tile, _tile_preview

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1200, 800)
    layout = QVBoxLayout(host)
    series = ImageSeriesWidget()
    layout.addWidget(series)
    path = tmp_path / 'mask.png'
    image = QImage(40, 30, QImage.Format.Format_Grayscale8)
    image.fill(255)
    assert image.save(str(path), 'PNG')
    records = {'search': dict(run_id='saved-search'), 'template': dict(run_id='saved-template')}
    shown, selected = [], []
    selector = SimpleNamespace(info_dock_tabs=SimpleNamespace(show_information=series.show), info_panel_widget=SimpleNamespace(image_series=series))
    tour = SimpleNamespace(selector=selector, host=host, cv_records=records, cancel_requested=False,
        timing=SimpleNamespace(result_hold=0, feedback=0, scroll=0),
        overlay=SimpleNamespace(avoid=lambda rect: None), cursor=SimpleNamespace(freeze=lambda: None),
        _settle=lambda seconds: ('settle', seconds),
        _wait=lambda predicate, message, seconds: ('wait', predicate, message, seconds))
    def select_case(case):
        selected.append(case)
        series.update_list([dict(entry_ref={}, outputs=[dict(
            kind='mask', cv_run_id=records[case]['run_id'], image_path=str(path))])])
        # Qt must deliver Show/LayoutRequest for the newly rebuilt tiles,
        # matching the real selection feedback pause.
        yield ('settle', .02)
    def point(preview):
        case = selected[-1]
        assert preview is _tile_preview(_mask_tile(selector, records[case]['run_id']))
        assert preview.isVisible()
        shown.append(case)
        yield ('settle', 0)
    tour._select_case, tour._point = select_case, point
    host.show()
    qtbot.waitExposed(host)
    for request in CanvasProjectChapter.present_saved_masks(SimpleNamespace(t=tour)):
        if request[0] == 'wait':
            qtbot.waitUntil(request[1], timeout=round(request[3] * 1000))
        else:
            qtbot.wait(round(request[1] * 1000))
    assert shown == ['search', 'template']
