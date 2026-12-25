"""Real CPU jobs: automatic admission, deferred UI and stale completion."""

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtWidgets import QAbstractButton, QApplication, QMenu


def choose(box, key, role):
    index = box.findData(key, role)
    if index < 0:
        raise AssertionError(f"Required CV choice is unavailable: {key}")
    box.setCurrentIndex(index)


def configure(ex):
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
    from copy import deepcopy
    panel = ex.panel
    observe_worker(ex)
    snapshot = (panel.mode_box.currentData(MODE_KEY_ROLE), panel.single_method_box.currentData(MODE_KEY_ROLE),
                deepcopy(panel.method_params_editor.get_params()), panel._params_dirty)
    def restore_draft():
        restoring = bool(getattr(panel, "_restoring_selection_analysis_state", False))
        panel._restoring_selection_analysis_state = True
        try:
            choose(panel.mode_box, snapshot[0], MODE_KEY_ROLE)
            choose(panel.single_method_box, snapshot[1], MODE_KEY_ROLE)
            panel.method_params_editor.apply_external_params(snapshot[2])
        finally:
            panel._restoring_selection_analysis_state = restoring
            panel.automatic_compute.invalidate()
            panel._params_dirty = snapshot[3]
    ex.defer(restore_draft)
    for name in ("auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    ex.preserve_check(ex.panel.auto_compute_cost_chk, True)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    from screen_selector.cv.panel.constants import set_current_algo_mode
    set_current_algo_mode(ex.panel, "Edges")
    yield ex.settle()
    set_thresholds(ex, 45, 135)
    yield ex.settle()


def observe_worker(ex):
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    port = ex.panel.context_ports.jobs
    signal = port.scheduler.job_finished
    def completed(owner, result):
        if owner.owner_id != port.owner_id:
            return
        value = result.value
        if isinstance(value, CVApplyWorkerResult):
            ex.performance.observe("cv.worker."+value.request.mode, value.duration_ms,
                                   failed=result.status.value != "succeeded")
    signal.connect(completed)
    ex.defer(signal.disconnect, completed)


def set_thresholds(ex, low, high):
    for key, value in {"threshold1": low, "threshold2": high, "blur": 3}.items():
        widget = ex.panel.method_params_editor._widgets[key]
        (widget.primary_widget() if hasattr(widget, "primary_widget") else widget).setValue(value)


def source(ex, width=640, height=360):
    from screen_selector.selector.domain.image_source import CanvasImageSource
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(28, 30, 34))
    painter = QPainter(image)
    painter.fillRect(width//4, height//4, width//2, height//2, QColor(220, 110, 55))
    painter.fillRect(width//3, height//3, width//8, height//8, QColor(255, 240, 200))
    painter.end()
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    ex.scene.view.set_scale_factor(min(1.0, (ex.scene.view.width()-25)/width,
                                      (ex.scene.view.height()-25)/height))
    return image


def run_ids(ex, subject):
    frame = ex.canvas.elements_map.get(subject.id)
    return {entry.cv_run_id for entry in frame.image_series if entry.cv_run_id} if frame else set()


def jobs(ex):
    return ex.panel.context_ports.jobs


def apply(ex, subject):
    # Selection restoration may restore the region's automatic-preview preference.
    # Let any already admitted preview drain before clicking the enabled save action.
    ex.panel.auto_recalculate_result_chk.setChecked(False)
    ex.panel.auto_apply_future_chk.setChecked(False)
    yield ex.wait(lambda: not jobs(ex).is_running and ex.panel.apply_now_btn.isEnabled(),
                  "Manual CV action became available")
    ex.check("Apply targets the selected frame", subject.id, ex.canvas.selection_subject.id,
             matches=ex.canvas.selection_subject == subject)
    before = run_ids(ex, subject)
    with ex.performance.measure("cv.manual.result_ready"):
        with ex.performance.measure("cv.manual.dispatch"):
            ex.panel.apply_now_btn.click()
        yield ex.wait(lambda: bool(run_ids(ex, subject)-before), "Real CV result was saved on the selected frame")
    yield ex.wait(lambda: not jobs(ex).is_running, "CV worker released its lane")
    return run_ids(ex, subject)-before


def automatic_deferred(ex):
    yield from configure(ex)
    source(ex)
    ex.panel.auto_recalculate_result_chk.setChecked(True)
    ex.panel.auto_apply_future_chk.setChecked(True)
    with ex.performance.measure("cv.automatic.draw_to_result"):
        subject = yield from draw(ex, (10, 10, 620, 340))
        yield ex.wait(lambda: bool(run_ids(ex, subject)), "Cheap Canny was computed and saved automatically")
    ex.check("Automatic Canny has edges", "nonempty mask", int(np.count_nonzero(ex.panel.last_mask)),
             matches=bool(np.count_nonzero(ex.panel.last_mask)))
    ex.panel.auto_recalculate_result_chk.setChecked(False)
    ex.panel.auto_apply_future_chk.setChecked(False)
    yield ex.wait(lambda: not jobs(ex).is_running, "Automatic job completed")
    source(ex, 2400, 1600)
    ex.panel.auto_recalculate_result_chk.setChecked(True)
    ex.panel.auto_apply_future_chk.setChecked(True)
    large = yield from draw(ex, (5, 5, 2390, 1590))
    yield ex.wait(lambda: ex.panel.automatic_compute.pending is not None, "Large ROI requires explicit computation")
    ex.check("Deferred work saved no result", [], list(run_ids(ex, large)), matches=not run_ids(ex, large))
    button = ex.selector.findChild(QAbstractButton, "canvasCVComputeNow")
    ex.check("Deferred action is beside the Canvas frame", True, bool(button and button.isVisible()),
             matches=bool(button and button.isVisible()))
    ex.scene.frame(large).description_human = "Объект для длительного расчёта"
    yield ex.settle(0.8)
    ex.check("Annotation time does not dismiss the action", True, button.isVisible(), matches=button.isVisible())
    before = run_ids(ex, large)
    with ex.performance.measure("cv.deferred.result_ready"):
        with ex.performance.measure("cv.deferred.dispatch"):
            button.click()
        button.click()
        yield ex.wait(lambda: bool(run_ids(ex, large)-before), "Frame callout applied the deferred result")
    yield ex.wait(lambda: not jobs(ex).is_running, "Deferred worker finished")
    ex.check("Repeated click produced one saved run", 1, len(run_ids(ex, large)-before),
             matches=len(run_ids(ex, large)-before) == 1)
    set_thresholds(ex, 48, 138)
    ex.final_evidence["changed_recipe"] = {
        "automatic": ex.panel.auto_recalculate_result_chk.isChecked(),
        "future": ex.panel.auto_apply_future_chk.isChecked(),
        "cost_policy": ex.panel.auto_compute_cost_chk.isChecked(),
        "restoring": bool(getattr(ex.panel, "_restoring_selection_analysis_state", False)),
        "params": ex.panel.method_params_editor.get_params(),
        "timer": ex.panel.automatic_compute.timer.isActive(),
        "context": ex.panel.current_selection_context_token().stable_key,
        "queued": ex.panel.automatic_compute._queued_context,
    }
    yield ex.wait(lambda: ex.panel.automatic_compute.pending is not None, "Changed recipe is deferred again")
    ex.scene.tool("select")
    ex.scene.click(1200, 800, button=Qt.MouseButton.RightButton)
    yield ex.settle(0.05)
    menu = QApplication.activePopupWidget()
    action = next((a for a in menu.actions() if a.objectName() == "calculateAndApplyDeferredCV"), None) if isinstance(menu, QMenu) else None
    ex.check("Frame menu exposes computation", True, bool(action and action.isEnabled()), matches=bool(action and action.isEnabled()))
    before = run_ids(ex, large)
    with ex.performance.measure("cv.menu.result_ready"):
        with ex.performance.measure("cv.menu.dispatch"):
            action.trigger()
        menu.close()
        yield ex.wait(lambda: bool(run_ids(ex, large)-before), "Context-menu computation saved the changed recipe")
    yield ex.wait(lambda: not jobs(ex).is_running, "Context-menu worker finished")


def stale_completion(ex):
    yield from configure(ex)
    for mutation in ("geometry", "delete", "source", "cancel"):
        source(ex)
        ex.scene.tool("select")
        subject = ex.scene.add("ordinary", (20, 20, 500, 300))
        ex.scene.click(300, 170)
        yield ex.settle()
        ex.check("Race targets the selected frame", subject.id, ex.canvas.selection_subject.id,
                 matches=ex.canvas.selection_subject == subject)
        before = run_ids(ex, subject)
        ex.panel.apply_now_btn.click()
        ex.check("Real worker started before mutation", True, jobs(ex).is_running, matches=jobs(ex).is_running)
        # Do not yield here: the worker cannot deliver its result to Qt before mutation.
        if mutation == "geometry":
            with ex.scene.accept_geometry_change():
                ex.scene.press(300, 170, immediate=True)
                ex.scene.move(325, 187, held=True)
                preview = ex.scene.bounds(subject)
                transaction = ex.canvas._selection_translation
                ex.final_evidence["geometry_race"] = {
                    "mode": ex.canvas.mode.value, "selection": ex.canvas.selection_subject.id,
                    "preview": preview, "blocked": getattr(ex.canvas, "last_authoring_block_reason", ""),
                    "policy": ex.canvas.frame_document.reason((subject,)),
                    "translation": ex.canvas._selection_translation is not None,
                    "current": transaction.current() if transaction else None,
                    "start_token": repr(transaction.token) if transaction else "",
                    "live_token": repr(ex.canvas.frame_document.context_token()),
                    "revision": ex.scene.frame(subject).geometry_revision,
                    "start_revision": transaction.element_snapshots[subject.id].geometry_revision if transaction else None,
                }
                ex.scene.release(325, 187, immediate=True)
                ex.final_evidence["geometry_race"].update(
                    post_token=repr(ex.canvas.frame_document.context_token()),
                    post_revision=ex.scene.frame(subject).geometry_revision,
                    same_object=ex.canvas.frame_document.elements.get(subject.id) is transaction.elements[subject.id],
                )
            ex.check("Geometry changed before result delivery", "moved frame", ex.scene.bounds(subject),
                     matches=ex.scene.bounds(subject) != (20, 20, 500, 300))
        elif mutation == "delete":
            with ex.scene.confirm_delete(subject):
                ex.scene.key(Qt.Key.Key_Delete)
        elif mutation == "source":
            source(ex, 641, 361)
        else:
            jobs(ex).cancel("Test Lab explicitly cancelled CV")
        yield ex.wait(lambda: not jobs(ex).is_running, f"Worker ended after {mutation}")
        yield ex.settle()
        ex.check(f"Late result after {mutation} was not applied", [], list(run_ids(ex, subject)-before),
                 matches=not (run_ids(ex, subject)-before))
        if mutation == "delete":
            ex.check("Late completion did not resurrect the frame", False, subject.id in ex.canvas.elements_map,
                     matches=subject.id not in ex.canvas.elements_map)
        if subject.id in ex.canvas.elements_map:
            ex.scene.hide(subject)
    source(ex)
    subject = ex.scene.add("ordinary", (10, 10, 620, 340))
    ex.scene.click(300, 170)
    yield ex.settle()
    yield from apply(ex, subject)
    ex.check("CV can run successfully after cancellation and stale jobs", True, bool(run_ids(ex, subject)),
             matches=bool(run_ids(ex, subject)))


def draw(ex, bounds):
    from PySide6.QtWidgets import QComboBox
    intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    choose(intent, "element", Qt.ItemDataRole.UserRole)
    ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect").click()
    before = set(ex.canvas.elements_map)
    x1, y1, x2, y2 = bounds
    ex.scene.press(x1, y1)
    ex.scene.move(x2, y2, held=True)
    ex.scene.release(x2, y2)
    yield ex.wait(lambda: len(set(ex.canvas.elements_map)-before) == 1, "User gesture created a new CV region")
    return ex.scene.subject("ordinary", next(iter(set(ex.canvas.elements_map)-before)))
