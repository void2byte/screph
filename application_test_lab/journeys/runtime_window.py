"""Native Workbench source selection, rebind and target loss in the real app."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, replace
import os

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .base import PrerequisiteUnavailable
from .single_shot import _PatternWindow, _select_owned_window


class _SecondWindow(_PatternWindow):
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#e6b842"))
        painter.end()


def _control(workbench):
    snapshot = workbench.controller.state.control_snapshot
    return snapshot.state if snapshot is not None else {}


def _frame_count(workbench):
    snapshot = workbench.controller.state.inspection_snapshot
    if snapshot is None:
        return 0
    return max((int(sample.inline_payload.get("frames_published", 0))
                for sample in snapshot.latest_samples), default=0)


def _verify_pixels(ex, workbench, window, identity, expected_color):
    from screen_selector.capture.application.runtime_preview_target import SOURCE_BASE_FRAME_CHANNEL
    from screen_selector.capture.backends.qt_coordinates import qt_logical_rect_to_physical

    state = workbench.controller.state
    sample = next(item for item in state.inspection_snapshot.latest_samples
                  if item.channel_id == SOURCE_BASE_FRAME_CHANNEL)
    pixels = workbench.controller.resolve_inspection_payload(sample.payload_ref)
    dimensions = sample.inline_payload
    source = state.context.source
    point = window.mapToGlobal(QPoint(8, 8))
    physical = qt_logical_rect_to_physical(QRect(point.x(), point.y(), 1, 1))
    x, y = physical.left - identity.rect.left, physical.top - identity.rect.top
    offset = y * dimensions["stride"] + x * 4
    b, g, r, _a = pixels[offset:offset + 4]
    actual = QColor(r, g, b)
    wanted = QColor(expected_color)
    evidence = {
        "source_id": sample.frame_ref.source_id,
        "source_revision": source.source_revision,
        "coordinate_revision": sample.frame_ref.coordinate_space_revision,
        "width": dimensions["width"], "height": dimensions["height"],
        "pixel": actual.name(), "expected_pixel": expected_color,
    }
    ex.check("Workbench pixels belong to its explicitly bound native window", expected_color, evidence,
             matches=actual.isValid() and max(abs(r-wanted.red()), abs(g-wanted.green()), abs(b-wanted.blue())) <= 2
             and source.kind.value == "window"
             and sample.frame_ref.source_id == source.source_id
             and sample.frame_ref.coordinate_space_revision == source.coordinate_space.revision
             and (dimensions["width"], dimensions["height"]) == (identity.rect.width, identity.rect.height))
    return evidence


def _attach_and_start(ex, workbench):
    yield ex.wait(workbench.attach_button.isEnabled, "Bound source makes Capture Preview available")
    QTest.mouseClick(workbench.attach_button, Qt.MouseButton.LeftButton)
    yield ex.wait(workbench.start_button.isEnabled, "Workbench attached the selected source target")
    QTest.mouseClick(workbench.start_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: _frame_count(workbench) >= 3
                  or _control(workbench).get("state") == "error", "Native Preview receives bounded frames", seconds=15)
    ex.check("Native source is running without substitution", "running", dict(_control(workbench)),
             matches=_control(workbench).get("state") == "running")


def _detach(ex, workbench):
    QTest.mouseClick(workbench.detach_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: workbench.controller.state.session is None and workbench.source_selector.current_button.isEnabled(),
                  "Workbench closes its consumer and enables explicit source rebinding", seconds=15)


@contextmanager
def _expect_source_invalidation(ex):
    diagnostics = ex.context.diagnostics
    cursor = len(diagnostics.records)
    with diagnostics.expectations.expect("logging.exception", "Source preview failed"):
        yield
    records = diagnostics.records[cursor:]
    ex.check("The deliberate window invalidation reports exactly its expected source error", 1, records,
             matches=len(records) == 1 and records[0]["expected"]
             and records[0]["message"] == "Source preview failed"
             and "window_source.py" in records[0]["traceback"]
             and "runtime.sources.contracts.SourceUnavailableError:" in records[0]["traceback"])


def selected_window(ex):
    if (QApplication.platformName() != "windows"
            or QApplication.instance().property("screph.test_mode") is not True):
        raise PrerequisiteUnavailable("Native Workbench qualification requires a managed Windows Test Lab")
    from runtime.workbench import WorkbenchLifecycle
    from screen_selector.capture.application.runtime_preview_target import SOURCE_PREVIEW_TARGET_ID
    from ..guided_tour.screen_capture import restore_window_selection

    capture = ex.selector.screen_capture_widget
    session, usage = capture.controller.window_capture_session, capture.controller.window_capture_usage
    settings = capture.controller.model.capture_settings
    panel = capture.controller.view.ui_manager.source_panel
    for key in ("capture.source.source_type", "capture.scope.mode", "capture.scope.window_hint",
                "capture.scope.window_capture_cursor"):
        ex.preserve_setting(key, ex.selector.settings_manager.get_setting(key))
    old_scope, old_source = replace(settings.capture_scope_settings), settings.source_settings.source_type
    old_selection, restoration = session.snapshot(), {}

    def restore_selection():
        settings.update_source_settings(source_type=old_source)
        settings.update_capture_scope_settings(**asdict(old_scope))
        if not restoration:
            restore_window_selection(session, old_selection, ex, restoration)
            ex.final_evidence["live_selection_restoration"] = restoration

    ex.defer(restore_selection)
    yield ex.wait(lambda: not ex.selector.frame_service.startup_pending and not capture.is_media_import_pending(),
                  "Normal Selector startup completed")
    first, second = _PatternWindow(), _SecondWindow()
    for index, window in enumerate((first, second)):
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        window.setWindowTitle(f"Screph Test Lab — Workbench owned target {index + 1}")
        window.move(80 + 380 * index, 80)
        ex.defer(lambda item=window: item.deleteLater() if isValid(item) else None)
        ex.defer(lambda item=window: item.close() if isValid(item) else None)
        window.show()
    yield ex.wait(lambda: all(window.isVisible() and window.windowHandle().isExposed() for window in (first, second)),
                  "Both native test-owned windows are exposed")
    panel.source_type_combo.setCurrentIndex(panel.source_type_combo.findData("screen"))
    panel.scope_picker.scope_combo.setCurrentIndex(panel.scope_picker.scope_combo.findData("selected_window"))
    settings.update_capture_scope_settings(window_capture_cursor=False)

    def fixture(window):
        return {"hwnd": int(window.winId()), "process_id": os.getpid(), "title": window.windowTitle()}

    first_identity = yield from _select_owned_window(ex, session, fixture(first))
    settings.update_capture_scope_settings(window_hint=first_identity.hint)
    ex.selector.action_handler.open_run_inspection()
    yield ex.wait(lambda: getattr(ex.selector, "_run_inspection_window", None) is not None,
                  "Selector opens the production Run and inspect")
    workbench = ex.selector._run_inspection_window
    ex.defer(lambda: workbench.close() if isValid(workbench) else None)
    QTest.mouseClick(workbench.source_selector.current_button, Qt.MouseButton.LeftButton)
    for row in range(workbench.target_list.count()):
        item = workbench.target_list.item(row)
        if item.data(Qt.ItemDataRole.UserRole) == SOURCE_PREVIEW_TARGET_ID:
            workbench.target_list.setCurrentItem(item)
            break
    else:
        raise AssertionError("Capture Preview target is absent from the real composition")
    yield from _attach_and_start(ex, workbench)
    first_spec = workbench.controller.state.context.source
    first_pixels = _verify_pixels(ex, workbench, first, first_identity, "#164a77")
    if ex.parameters.get("screenshots", True):
        path = ex.output / "runtime-window-preview.png"
        if not workbench.grab().save(str(path)):
            raise AssertionError("Cannot save the real Workbench Preview")
        ex.final_evidence["workbench_screenshot"] = str(path)

    QTest.mouseClick(workbench.stop_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: _control(workbench).get("state") == "stopped" and usage.snapshot()["users"] == 0
                  and not usage.snapshot()["suspend_pending"], "Explicit stop releases acquisition while retaining the source")
    previous_count = _frame_count(workbench)
    yield ex.wait(workbench.start_button.isEnabled, "The same unchanged window may be started again")
    QTest.mouseClick(workbench.start_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: _frame_count(workbench) >= previous_count + 3 or _control(workbench).get("state") == "error",
                  "Restart reacquires the same window without changing its coordinate identity", seconds=15)
    ex.check("Native acquisition restart preserves an unchanged window binding", "running", dict(_control(workbench)),
             matches=_control(workbench).get("state") == "running"
             and workbench.controller.state.context.source is first_spec)
    _verify_pixels(ex, workbench, first, first_identity, "#164a77")

    with _expect_source_invalidation(ex):
        second_identity = yield from _select_owned_window(ex, session, fixture(second))
        settings.update_capture_scope_settings(window_hint=second_identity.hint)
        yield ex.wait(lambda: _control(workbench).get("state") == "error" and usage.snapshot()["users"] == 0
                      and not usage.snapshot()["suspend_pending"], "Selection change invalidates the first consumer and releases acquisition")
    ex.check("Changing Capture selection never silently rebinds a running Workbench", first_spec.source_id,
             dict(_control(workbench)), matches=workbench.controller.state.context.source is first_spec
             and _control(workbench).get("source_id") == first_spec.source_id and bool(_control(workbench).get("error")))
    _verify_pixels(ex, workbench, first, first_identity, "#164a77")
    first_error = _control(workbench)["error"]
    yield from _detach(ex, workbench)
    ex.check("Closing Workbench's first consumer preserves the shared selection", second_identity.reference.source_id,
             usage.snapshot(), matches=session.snapshot()["state"] == "active"
             and session.snapshot()["selected_reference"] == second_identity.reference
             and usage.snapshot() == {"users": 0, "suspend_pending": False, "suspend_error": ""})

    QTest.mouseClick(workbench.source_selector.current_button, Qt.MouseButton.LeftButton)
    second_spec = workbench.controller.state.context.source
    ex.check("Explicit current-source action binds the second window", True, second_spec.source_id,
             matches=second_spec.source_id != first_spec.source_id)
    yield from _attach_and_start(ex, workbench)
    second_pixels = _verify_pixels(ex, workbench, second, second_identity, "#e6b842")
    with _expect_source_invalidation(ex):
        second.close()
        yield ex.wait(lambda: _control(workbench).get("state") == "error" and usage.snapshot()["users"] == 0
                      and not usage.snapshot()["suspend_pending"], "Closing the native target stops its consumer and releases acquisition", seconds=15)
    ex.check("Lost native target never falls back to another window", second_spec.source_id, dict(_control(workbench)),
             matches=_control(workbench).get("source_id") == second_spec.source_id
             and bool(_control(workbench).get("error")) and session.snapshot()["selected_reference"] is None)
    second_error = _control(workbench)["error"]
    yield from _detach(ex, workbench)
    workbench.close()
    yield ex.wait(lambda: workbench.controller.state.lifecycle is WorkbenchLifecycle.CLOSED,
                  "Workbench closes through its existing asynchronous cleanup owner")
    ex.check("Workbench releases consumers without closing the shared native provider", "active", usage.snapshot(),
             matches=session.snapshot()["state"] == "active"
             and usage.snapshot() == {"users": 0, "suspend_pending": False, "suspend_error": ""})
    yield ex.wait(lambda: getattr(ex.selector, "_run_inspection_window", None) is None,
                  "Closed Workbench is removed from its Selector owner")
    ex.selector.action_handler.open_run_inspection()
    yield ex.wait(lambda: getattr(ex.selector, "_run_inspection_window", None) is not None,
                  "The normal launcher opens a fresh usable Workbench after full close")
    reopened = ex.selector._run_inspection_window
    ex.defer(lambda: reopened.close() if isValid(reopened) else None)
    ex.check("Reopening never revives the closed controller", "catalog_ready", reopened.controller.state.lifecycle.value,
             matches=reopened is not workbench and reopened.source_selector.current_button.isEnabled()
             and reopened.controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY)
    reopened.close()
    yield ex.wait(lambda: reopened.controller.state.lifecycle is WorkbenchLifecycle.CLOSED,
                  "The reopened Workbench releases its own controller")
    restore_selection()
    yield ex.wait(lambda: restoration.get("status") != "pending", "Original shared selection restoration acknowledged", seconds=5)
    ex.check("Original native selection restored", "restored", restoration, matches=restoration.get("status") == "restored")
    ex.final_evidence.update(first_frame=first_pixels, second_frame=second_pixels,
                             selection_change_error=first_error, target_loss_error=second_error,
                             qualification="Native Windows Workbench: two owned windows, real pixels, stop/restart, explicit rebind, target loss and consumer cleanup; Linux not qualified")
