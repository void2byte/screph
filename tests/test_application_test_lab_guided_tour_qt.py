"""Local component checks of real Qt; not a launch of the full Screph composition."""
import os
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
pytest.importorskip('PySide6', reason='PySide6 отсутствует; Qt/GUI не квалифицирован')
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import QPoint, QPointF, QRect, QSize
from PySide6.QtGui import QImage, QColor
from application_test_lab.guided_tour.overlay import TourOverlay, TourCursor
from application_test_lab.guided_tour.recording import rgba_bytes
from application_test_lab.guided_tour.scenario import load


@pytest.fixture(scope='module')
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.mark.parametrize('chapter', ['all', 'datasets', 'cv_methods', 'screen_capture_codex'])
@pytest.mark.parametrize('size', [(1600, 1000), (1280, 720)])
def test_full_narration_fits_and_controls_inside_frame(app, chapter, size):
    host = QWidget(); host.resize(*size); host.show()
    overlay = TourOverlay(host)
    try:
        for step in load(chapter=chapter)['steps']:
            overlay.present(step, step['narration'])
            app.processEvents()
            assert host.rect().contains(overlay.geometry())
            assert overlay.narration.text() == step['narration']
            assert 360 <= overlay.width() <= 460
            assert overlay.height() <= host.height() * .75
            assert overlay.pause_button.isVisible() and overlay.cancel_button.isVisible()
            assert overlay.narration.height() >= overlay.narration.heightForWidth(overlay.narration.width())
    finally:
        overlay.dispose(); host.close(); host.deleteLater(); app.processEvents()


def test_owned_rgba_bytes_not_qt_shared_buffer(app):
    image = QImage(3, 2, QImage.Format.Format_RGB888)
    image.fill(QColor(11,22,33))
    data = rgba_bytes(image)
    image.fill(QColor(90,100,110))
    assert data == bytes([11,22,33,255]) * 6


def test_cv_reveal_moves_caption_before_testing_control_visibility(app):
    from types import SimpleNamespace as NS
    from PySide6.QtWidgets import QPushButton
    from application_test_lab.guided_tour.cv_methods import CVMethodsChapter
    from ui_common.demo_timing import DemoTiming

    host = QWidget()
    host.resize(1280, 720)
    button = QPushButton('CV method', host)
    button.setGeometry(40, 620, 140, 30)
    overlay = TourOverlay(host)
    host.show()
    step = load(chapter='cv_methods')['steps'][0]
    overlay.present(step, step['narration'])
    app.processEvents()
    overlay.move(20, host.height()-overlay.height()-12)
    overlay.raise_()
    app.processEvents()
    assert overlay.geometry().intersects(button.geometry())
    tour = NS(panel=NS(context_ports=NS(jobs=None)), host=host, overlay=overlay,
              timing=DemoTiming(), _settle=lambda seconds: seconds)
    try:
        flow = CVMethodsChapter(tour).reveal(button)
        list(flow)
        app.processEvents()
        assert not button.visibleRegion().isEmpty()
        assert not overlay.geometry().intersects(button.geometry())
    finally:
        overlay.dispose()
        host.close()
        host.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('point', [(2,2), (1278,2), (2,718), (1278,718), (640,360)])
def test_card_follows_demo_cursor_and_stays_inside_frame(app, point):
    host = QWidget(); host.resize(1280,720); host.show()
    overlay = TourOverlay(host)
    cursor = TourCursor(host)
    cursor.position_changed.connect(overlay.follow_cursor)
    try:
        step = load(chapter='screen_capture_codex')['steps'][1]
        overlay.present(step, step['narration'])
        before = overlay.pos()
        anchor = QPointF(*point)
        cursor.position_changed.emit(anchor)
        app.processEvents()
        assert overlay.pos() != before
        assert host.rect().contains(overlay.geometry())
        assert not overlay.geometry().contains(anchor.toPoint())
        assert overlay.badge.text() == 'ПОДСКАЗКА ТУРА'
        assert overlay.cancel_button.accessibleName()
    finally:
        cursor.stop(); overlay.dispose(); host.close(); host.deleteLater(); app.processEvents()


@pytest.mark.parametrize('point', [QPoint(-1918,2), QPoint(-2,2), QPoint(-1918,1078), QPoint(-2,1078)])
def test_shared_magnifier_edge_policy_handles_negative_monitor_origin(point):
    from ui_common.cursor_placement import place_near_cursor
    bounds = QRect(-1920,0,1920,1080)
    size = QSize(460,320)
    rectangle = QRect(place_near_cursor(point,size,bounds), size)
    assert bounds.contains(rectangle)
    assert not rectangle.contains(point)


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('status', ['passed', 'failed', 'cancelled'])
def test_tour_cleanup_restores_magnifier_without_persisting(enabled, status):
    from types import SimpleNamespace as NS
    from application_test_lab.guided_tour.execution import GuidedTourExecution

    calls = []
    current = [False]
    def toggle(value, *, persist):
        calls.append((value, persist))
        current[0] = value

    manager = NS(toggle_magnifier=toggle, is_magnifier_visible=lambda: current[0])
    tour = NS(cleanup_started=False, cleanup_errors=[], recording=None, runtime=None,
              selector=NS(ui_manager=manager), original_magnifier_enabled=enabled,
              metadata={}, final_evidence={}, finish_status=status, output=Path('unused'),
              parameters={'scope': 'connected'}, _write_tour_report=lambda status: None)
    GuidedTourExecution._cleanup(tour)
    GuidedTourExecution._cleanup(tour)
    assert calls == [(enabled, False)]
    assert current[0] == enabled
    assert tour.metadata['magnifier_restored'] is True
    assert tour.finish_status == status


def test_new_image_does_not_reenable_tour_magnifier(app):
    from types import SimpleNamespace as NS
    from PySide6.QtCore import QObject, Signal
    from application_test_lab.guided_tour.execution import GuidedTourExecution

    class Source(QObject):
        changed = Signal(object)

    enabled = [False]
    calls = []
    def toggle(value, *, persist):
        enabled[0] = value
        calls.append((value, persist))

    tour = NS(selector=NS(ui_manager=NS(toggle_magnifier=toggle)))
    source = Source()
    source.changed.connect(lambda _: toggle(True, persist=False))
    connection = source.changed.connect(lambda image: GuidedTourExecution._hide_tour_magnifier(tour, image))
    source.changed.emit(object())
    assert enabled == [False]
    assert calls == [(True, False), (False, False)]
    QObject.disconnect(connection)
    source.changed.emit(object())
    assert enabled == [True]


def test_save_name_dialog_keeps_space_for_cursor_card(app):
    from types import SimpleNamespace as NS
    from PySide6.QtCore import QObject, QTimer
    from PySide6.QtWidgets import QInputDialog
    from application_test_lab.guided_tour.canvas_project import CanvasProjectChapter

    host = QWidget(); host.resize(1280, 720); host.show()
    overlay = TourOverlay(host)
    step = next(s for s in load(chapter='canvas_project')['steps'] if s['id'] == 'GT-050')
    overlay.present(step, step['narration'])
    chapter = QObject()
    chapter.expecting, chapter.seen, chapter.dialogs = (QInputDialog, host), None, []
    chapter.t = NS(overlay=overlay, context=NS(dialog_guard=NS(defer_dialog=lambda *args: None)))
    results = []
    scheduled = [False]

    class Watch(QObject):
        def eventFilter(self, obj, event):
            CanvasProjectChapter.eventFilter(chapter, obj, event)
            if chapter.seen is obj and not scheduled[0]:
                scheduled[0] = True
                QTimer.singleShot(0, check_dialog)
            return False

    def check_dialog():
        dialog = chapter.seen
        try:
            CanvasProjectChapter.prepare_dialog_presentation(chapter, dialog)
            overlay.set_host(dialog)
            results.append(dialog.rect().contains(overlay.geometry()))
        except Exception as exc:
            results.append((str(exc), dialog.size().toTuple(), dialog.minimumSize().toTuple(),
                            dialog.maximumSize().toTuple(), overlay.size().toTuple()))
        finally:
            overlay.set_host(host)
            dialog.reject()

    watcher = Watch()
    app.installEventFilter(watcher)
    try:
        QInputDialog.getText(host, 'Project', 'Name:')
        assert results and all(item is True for item in results)
    finally:
        app.removeEventFilter(watcher)
        overlay.dispose(); host.close(); host.deleteLater(); app.processEvents()
