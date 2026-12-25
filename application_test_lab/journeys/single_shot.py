"""One native screenshot of an explicitly selected test-owned window, through F5."""

from __future__ import annotations

from dataclasses import asdict, replace
import os

from PySide6.QtCore import QPoint, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from .base import PrerequisiteUnavailable
from .persistence import clear


class _PatternWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("testLabScreenshotTarget")
        self.setWindowTitle("Screph Test Lab — explicit screenshot target")
        self.setFixedSize(320, 240)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#164a77"))
        painter.fillRect(QRect(36, 44, 108, 84), QColor("#e33d42"))
        painter.fillRect(QRect(200, 160, 70, 58), QColor("#31b16c"))
        painter.end()


def _select_owned_window(ex, session, fixture):
    """Finite test setup: select the actual provider row for a test-owned window."""
    from screph_capture.window_capture_polling import request_window_open, window_result_current
    from ..guided_tour.screen_capture import matching_fixture_window
    opening = request_window_open(session)
    if opening is not None:
        yield ex.wait(lambda: opening.done, "Shared window provider opened without blocking Qt")
        if not opening.poll().ok:
            raise PrerequisiteUnavailable(opening.poll().error_code)
    yield ex.wait(lambda: session.snapshot()['state'] not in {'new', 'opening'}, "Shared window provider is ready")
    if session.snapshot()['state'] != 'active':
        raise PrerequisiteUnavailable(session.snapshot()['error_code'] or 'window_reopen_required')
    catalogue = session.enumerate_windows(exclude_process_id=None)
    yield ex.wait(lambda: catalogue.done, "Owned-window catalogue received without default process exclusion")
    result = catalogue.poll()
    if not result.ok or not window_result_current(session, result):
        raise PrerequisiteUnavailable(result.error_code or 'window_epoch_changed')
    identity = matching_fixture_window(result.value, fixture)
    selection = session.select(identity.reference)
    yield ex.wait(lambda: selection.done, "Shared session accepted the exact owned-window claim")
    accepted = selection.poll()
    if not accepted.ok or not window_result_current(session, accepted, selection=True):
        raise PrerequisiteUnavailable(accepted.error_code or 'window_selection_changed')
    return accepted.value


def explicit_screenshot(ex):
    """Use LiveJourneyExecution(prepare=False), managed Windows only."""
    if (QApplication.platformName() != "windows"
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("Native screenshot requires a managed Windows Test Lab")
    from screen_selector.capture.backends.qt_coordinates import qt_logical_rect_to_physical
    from screen_selector.capture.application.single_shot_capture import single_shot_availability_error
    from ..guided_tour.screen_capture import restore_window_selection

    capture = ex.selector.screen_capture_widget
    session = capture.controller.window_capture_session
    settings = capture.controller.model.capture_settings
    source_panel = capture.controller.view.ui_manager.source_panel
    keys = (
        "capture.source.source_type", "capture.source.source_path", "capture.source.source_paths",
        "capture.source.stream_url", "capture.scope.mode", "capture.scope.window_hint",
        "capture.scope.monitor_device_name", "capture.scope.window_capture_cursor",
        "capture.image_series.format",
    )
    for key in keys:
        ex.preserve_setting(key, ex.selector.settings_manager.get_setting(key))
    old_scope, old_source = replace(settings.capture_scope_settings), settings.source_settings.source_type
    old_selection = session.snapshot()
    restoration = {}

    def restore_selection():
        settings.update_source_settings(source_type=old_source)
        settings.update_capture_scope_settings(**asdict(old_scope))
        if not restoration:
            restore_window_selection(session, old_selection, ex, restoration)
            ex.final_evidence['live_selection_restoration'] = restoration

    ex.defer(restore_selection)
    ex.defer(ex.selector.screenshot_service.cancel_pending_screenshot)
    yield ex.wait(lambda: not ex.selector.frame_service.startup_pending and not capture.is_media_import_pending(),
                  "Normal startup completed before explicit screenshot")
    yield from clear(ex, False)
    ex.selector.frame_service.show_opening_frame()
    yield ex.settle()
    ex.check("Opening an empty Selector never captures", {"frames": 0, "image": False},
             {"frames": capture.get_frame_count(), "image": ex.canvas.image_source is not None},
             matches=capture.get_frame_count() == 0 and ex.canvas.image_source is None
             and not ex.selector.screenshot_service.is_screenshot_pending())

    target = _PatternWindow()
    ex.defer(target.deleteLater)
    ex.defer(target.close)
    target.move(80, 80)
    target.show()
    yield ex.wait(lambda: target.isVisible() and target.windowHandle().isExposed(), "Synthetic native target is exposed")
    hwnd = int(target.winId())
    screen_index = source_panel.source_type_combo.findData("screen")
    if screen_index < 0:
        raise AssertionError("Production screen source selection is unavailable")
    source_panel.source_type_combo.setCurrentIndex(screen_index)
    source_panel.scope_picker.scope_combo.setCurrentIndex(source_panel.scope_picker.scope_combo.findData("selected_window"))
    # The ordinary catalogue excludes this process. Test setup selects only the
    # actual row returned by that same controller session's explicit enumeration.
    identity = yield from _select_owned_window(ex, session, {
        'hwnd': hwnd, 'process_id': os.getpid(), 'title': target.windowTitle(),
    })
    ex.check("Capture target is owned by this test process", os.getpid(), identity.process_id,
             matches=identity.process_id == os.getpid())
    settings.update_capture_scope_settings(window_hint=identity.hint, window_capture_cursor=False)
    settings.update_image_series_settings(format="png")
    ex.selector.showMaximized()
    ex.selector.activateWindow()
    ex.scene.view.setFocus(Qt.FocusReason.OtherFocusReason)
    yield ex.wait(lambda: ex.selector.isMaximized() and ex.scene.view.hasFocus(), "Selector has its original focus and maximized presentation")
    presentation = ex.selector.windowState()
    ex.final_evidence['selected_window'] = identity.to_dict()
    failures, observations = [], []
    failed = failures.append
    ex.selector.screenshot_service.screenshot_failed.connect(failed)
    ex.defer(ex.selector.screenshot_service.screenshot_failed.disconnect, failed)
    timer = QTimer(ex)
    timer.setInterval(5)
    timer.timeout.connect(lambda: observations.append((ex.selector.isVisible(), target.isVisible())))
    timer.start()
    ex.defer(timer.stop)
    QTest.keyClick(ex.scene.view, Qt.Key.Key_F5)
    yield ex.wait(lambda: bool(failures) or (capture.get_frame_count() == 1 and ex.canvas.image_source is not None
                  and ex.canvas.image_context.metadata.get("capture_target", {}).get("source_id") == identity.reference.source_id),
                  "F5 publishes the native frame on timeline and Canvas", seconds=15)
    ex.check("Native screenshot completed without a backend error", [], failures, matches=not failures)
    yield ex.wait(lambda: not ex.selector.screenshot_service.is_screenshot_pending() and not single_shot_availability_error(),
                  "Single-shot native owner released", seconds=12)
    image = ex.canvas.image_source.image
    context = ex.canvas.image_context
    metadata = context.metadata
    frame_target = metadata["capture_target"]
    ex.check("Native frame preserves the selected provider claim and display hint",
             {'source_id': identity.reference.source_id, 'window_hint': identity.hint.to_dict()}, frame_target,
             matches=frame_target['source_id'] == identity.reference.source_id
             and frame_target['provider'] == identity.reference.provider and frame_target['window_hint'] == identity.hint.to_dict()
             and not any(key in frame_target for key in ('window_hwnd', 'window_process_id', 'window_title', 'window_class_name')))
    rect = frame_target['rect']
    # Size, origin and scale are typed fields of the Canvas image context. The
    # capture time belongs to the stored timeline frame the Canvas is bound to.
    frame_metadata = capture.get_current_frame_metadata() or {}
    ex.check("Native pixels match their frame-bound physical window geometry", rect,
             {'size': [image.width(), image.height()], 'origin': context.capture_origin,
              'raw_size_px': context.raw_size_px, 'device_pixel_ratio': context.device_pixel_ratio,
              'frame_captured_at_ns': frame_metadata.get('captured_at_ns')},
             matches=frame_target['kind'] == 'window' and frame_target['coordinate_space'] == 'screen_physical_px'
             and [image.width(), image.height()] == [rect['w'], rect['h']]
             and context.raw_size_px == {'w': image.width(), 'h': image.height()}
             and context.capture_origin == {'x': rect['x'], 'y': rect['y']}
             and context.device_pixel_ratio == 1.0
             and metadata.get('capture_provenance') == 'selector_screenshot'
             and metadata.get('capture_scope_mode') == 'selected_window'
             and all(type(frame_target.get(key)) is int and frame_target[key] > 0
                     for key in ('geometry_revision', 'sequence', 'captured_at_ns'))
             and frame_metadata.get('captured_at_ns') == frame_target['captured_at_ns'])
    samples = []
    for x, y, color in ((8, 8, "#164a77"), (80, 80, "#e33d42"), (230, 190, "#31b16c")):
        point = target.mapToGlobal(QPoint(x, y))
        physical = qt_logical_rect_to_physical(QRect(point.x(), point.y(), 1, 1))
        samples.append((physical.left - rect['x'], physical.top - rect['y'], color))
    colors = []
    for x, y, expected in samples:
        actual = image.pixelColor(x, y)
        wanted = QColor(expected)
        colors.append({"position": [x, y], "expected": expected, "actual": actual.name()})
        ex.check("Synthetic native pattern pixel survived Capture and Canvas", expected, actual.name(),
                 matches=max(abs(actual.red()-wanted.red()), abs(actual.green()-wanted.green()), abs(actual.blue()-wanted.blue())) <= 2)
    preview = metadata.get("preview_timeline_context", {})
    placement = capture.controller.model.frame_manager.timeline_mapping_service().resolve_placement(0)
    ref = placement.source_frame_ref
    source_ref = f"{ref.asset_id}@{ref.asset_revision_id}"
    ex.check("Canvas is bound to the ordinary Capture frame", source_ref,
             {"source_ref": ex.canvas.image_source.source_ref, "preview": preview},
             matches=ex.canvas.image_source.source_ref == source_ref and preview.get("frame_index") == 0)
    ex.check("Selected own window remained visible while other windows hid", True, observations[-100:],
             matches=any(not selector_visible and target_visible for selector_visible, target_visible in observations))
    yield ex.wait(lambda: ex.selector.isVisible() and ex.scene.view.hasFocus(), "Original Selector focus restored")
    ex.check("Screenshot restores the exact maximized state", int(presentation.value), int(ex.selector.windowState().value),
             matches=ex.selector.windowState() == presentation)
    usage = capture.controller.window_capture_usage.snapshot()
    ex.check('Screenshot releases acquisition while retaining its selected claim',
             {'users': 0, 'suspend_pending': False, 'suspend_error': ''}, usage,
             matches=usage == {'users': 0, 'suspend_pending': False, 'suspend_error': ''}
             and session.snapshot()['state'] == 'active' and session.snapshot()['selected_reference'] == identity.reference)
    ex.final_evidence.update(pixel_samples=colors, frame_target=frame_target, timeline_id=capture.controller.model.frame_manager.timeline_id,
                             selected_frame=0, screenshot_provenance=metadata.get("capture_provenance"),
                             qualification="native capture of one synthetic own-process window; no desktop pixels")
    timer.stop()
    restore_selection()
    yield ex.wait(lambda: restoration.get('status') != 'pending', 'Original live selection restoration acknowledged', seconds=5)
    ex.check('Original live selection restored without reconstructing a native reference', 'restored', restoration,
             matches=restoration.get('status') == 'restored')
    target.close()
    yield from clear(ex, False)
