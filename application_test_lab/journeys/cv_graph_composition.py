"""One real-panel journey for nested graph authoring and transient output inspection."""
from hashlib import sha256
import json
from time import monotonic

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox
from shiboken6 import isValid

from .base import LiveJourneyExecution, PrerequisiteUnavailable

SCENARIO_ID = "cv.graph-composition"


def _pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4).copy()


def _digest(array):
    return {"shape": list(array.shape), "sha256": sha256(np.ascontiguousarray(array).tobytes()).hexdigest()}


def _expected_display(ex, shown):
    """Compare the declared bounded trace projection separately from full pixels."""
    # The computational contract is three-channel BGR; match its declared
    # RGB888 display format before scaling. Qt's RGBA scaler rounds edge
    # colours differently, even when both originals are fully opaque.
    rgb = np.ascontiguousarray(ex.expected_bgr[:, :, ::-1])
    image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888).copy()
    return _pixels(image.scaled(shown.width(), shown.height(), Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation))


def _rendered_preview(view):
    """Sample actual viewport pixels within flat source regions, away from edges."""
    image = view.image
    # QGraphicsView's own region excludes its opaque child viewport. The
    # viewport is the surface that actually paints the result pixels.
    visible = view.isVisible() and view.viewport().isVisible() and not view.viewport().visibleRegion().isEmpty()
    samples = []
    ancestors, widget = [], view
    while widget is not None:
        ancestors.append({"type": type(widget).__name__, "name": widget.objectName(),
                          "hidden": widget.isHidden(), "visible": widget.isVisible(),
                          "geometry": [widget.x(), widget.y(), widget.width(), widget.height()],
                          "visible_region": [widget.visibleRegion().boundingRect().width(), widget.visibleRegion().boundingRect().height()]})
        widget = widget.parentWidget()
    if image is not None and visible:
        expected = _pixels(image)
        capture = view.viewport().grab()
        rendered = _pixels(capture.toImage())
        device_scale = capture.devicePixelRatio()
        for y in range(12, image.height() - 12, max(1, image.height() // 6)):
            for x in range(12, image.width() - 12, max(1, image.width() // 8)):
                color = expected[y, x, :3]
                if not np.all(expected[y - 3:y + 4, x - 3:x + 4, :3] == color):
                    continue
                point = view.mapFromScene(QPointF(x + .5, y + .5))
                if not view.viewport().rect().contains(point):
                    continue
                actual = rendered[min(rendered.shape[0] - 1, round(point.y() * device_scale)),
                                  min(rendered.shape[1] - 1, round(point.x() * device_scale)), :3]
                samples.append({"source": [x, y], "expected": color.tolist(), "actual": actual.tolist()})
    return {"visible": visible, "ancestors": ancestors, "samples": samples}, visible and len(samples) >= 6 and all(
        sample["expected"] == sample["actual"] for sample in samples)


def _click(widget):
    if not isValid(widget) or not widget.isVisible() or not widget.isEnabled() or widget.visibleRegion().isEmpty():
        raise AssertionError("Native composition control is unavailable: " + widget.objectName())
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())


def _type(widget, value):
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(widget, value)
    QTest.keyClick(widget, Qt.Key.Key_Tab)


def _publication(ex):
    from .cv import run_ids
    from ..state_audit import canvas_signature
    from screen_selector.cv.pipeline.method_graph_ui.models import graph_spec_semantic_digest
    return {"runs": sorted(run_ids(ex, ex.subject)), "canvas": canvas_signature(ex.canvas),
            "pipeline_frame": id(getattr(ex.panel, "_pipeline_frame", None)),
            "trace": [id(entry) for entry in getattr(ex.panel, "_pipeline_step_previews", [])],
            "graph": graph_spec_semantic_digest(ex.host.get_graph_spec())}


class _CompositionDialogs(QObject):
    """Finite native gestures during the existing dialogs' modal event loops."""
    def __init__(self, ex, mode):
        super().__init__(ex)
        self.ex, self.mode = ex, mode
        self.state = "settings" if mode == "settings" else "inspect"
        self.error, self.dialogs = "", []
        self.deadline = monotonic() + 80
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._tick)
        QApplication.instance().installEventFilter(self)
        self.timer.start()
        ex.defer(self.close)

    def eventFilter(self, watched, event):
        if not isinstance(event, QEvent) or not isValid(event) or event.type() != QEvent.Type.Show or not isinstance(watched, QDialog):
            return False
        from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
        expected = (isinstance(watched, AdvancedMethodNodeSettingsDialog) and watched._node.id == "nested"
                    or watched.objectName() in {"cvGraphDefinitionEditor", "cvGraphTargetInspection"})
        owner = watched.parent()
        owned = False
        for _ in range(20):
            if owner is None:
                break
            if owner is self.ex.host:
                owned = True
                break
            owner = owner.parent()
        self.ex.final_evidence.setdefault("dialog_events", []).append({"type": type(watched).__name__, "expected": expected, "owned": owned})
        if expected and owned and watched not in self.dialogs:
            self.ex.context.dialog_guard.defer_dialog(watched, 90)
            self.dialogs.append(watched)
        return False

    def _capture(self, widget, name):
        if not self.ex.parameters.get("screenshots", True):
            return
        path = self.ex.output / (name + ".png")
        if not widget.grab().save(str(path)):
            raise AssertionError("Composition dialog screenshot could not be written")
        self.ex.final_evidence.setdefault("screenshots", []).append(str(path))

    def _tick(self):
        if self.state == "done":
            return
        try:
            if self.ex.cancel_requested or monotonic() > self.deadline:
                raise TimeoutError("Composition modal gesture cancelled or timed out")
            dialog = QApplication.activeModalWidget()
            if dialog not in self.dialogs or not isValid(dialog):
                return
            from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
            if self.state == "settings" and isinstance(dialog, AdvancedMethodNodeSettingsDialog):
                form = dialog._control_widget
                control, _kind = form.arguments["gamma"]
                _type(control.primary_widget(), "1.0")
                self.ex.check("Native exposed gamma field accepts neutral value", 1.0,
                              form.get_params()["arguments"]["gamma"], matches=form.get_params()["arguments"]["gamma"] == 1.0)
                self.state = "body"
                # Return from this timer's callback before the nested exec()
                # starts, so the same finite driver can operate the body dialog.
                QTimer.singleShot(0, lambda: _click(form.edit_btn))
            elif self.state == "body" and dialog.objectName() == "cvGraphDefinitionEditor":
                QTest.mouseClick(dialog.tabs.tabBar(), Qt.MouseButton.LeftButton, pos=dialog.tabs.tabBar().tabRect(1).center())
                self.ex.check("Real body editor exposes image interface and gamma parameter", True,
                    {"inputs": dialog.tables["inputs"].rowCount(), "outputs": dialog.tables["outputs"].rowCount(), "parameters": dialog.tables["parameters"].rowCount()},
                    matches=dialog.tables["inputs"].rowCount() == 1 and dialog.tables["outputs"].rowCount() == 1 and dialog.tables["parameters"].rowCount() > 0)
                _type(dialog.title_edit, "Live composition body")
                self._capture(dialog, "body-interface")
                self.state = "accept-settings"
                _click(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok))
            elif self.state == "accept-settings" and isinstance(dialog, AdvancedMethodNodeSettingsDialog):
                self._capture(dialog, "composite-settings")
                self.state = "done"
                buttons = dialog.findChild(QDialogButtonBox)
                _click(buttons.button(QDialogButtonBox.StandardButton.Ok))
            elif self.state == "inspect" and dialog.objectName() == "cvGraphTargetInspection":
                self.state = "inspect-wait"
                _click(dialog.run_btn)
                self.ex.check("Selected-output run uses the panel job owner", True, dialog._running, matches=dialog._running)
            elif self.state == "inspect-wait" and dialog.objectName() == "cvGraphTargetInspection" and not dialog._running:
                snapshot = dialog._snapshot
                if snapshot is None:
                    raise AssertionError("Selected-output computation failed: " + dialog.status.text())
                frame = snapshot._pipeline_frame
                nested = next((entry for entry in snapshot._pipeline_step_previews if entry.get("id") == "nested"), {})
                self.ex.check("Transient selected-output result has exact pixels and recorded nested trace", True,
                    {"pixels": _digest(frame.image), "nested_runs": len(nested.get("nested_runs", [])), "status": frame.normalized_status().value},
                    matches=np.array_equal(frame.image, self.ex.expected_bgr) and len(nested.get("nested_runs", [])) == 1)
                shown = dialog.previews.image_view.image
                self.ex.check("Selected-output inspector actually displays computed pixels", True,
                    _digest(_pixels(shown)) if shown is not None else None,
                    matches=shown is not None and np.array_equal(_pixels(shown), _expected_display(self.ex, shown)))
                self.state = "inspect-render"
                self.render_after = monotonic() + .15
            elif self.state == "inspect-render" and dialog.objectName() == "cvGraphTargetInspection":
                if monotonic() < self.render_after:
                    return
                actual, matches = _rendered_preview(dialog.previews.image_view)
                previews = dialog.previews
                actual["stage_state"] = {
                    "selected_stage_id": previews.selected_stage_id,
                    "stage_index": previews.stage_box.currentIndex(), "stage_count": previews.stage_box.count(),
                    "material_index": previews.material_box.currentIndex(), "material_count": previews.material_box.count(),
                    "stages": [{"id": stage.stage_id, "materials": len(stage.materials)} for stage in previews.stages],
                }
                self._capture(dialog, "target-result")
                self.ex.check("Computed output is visible and painted in the real viewport", True, actual, matches=matches)
                self.state = "cancel-wait"
                _click(dialog.run_btn)
                _click(dialog.cancel_btn)
            elif self.state == "cancel-wait" and dialog.objectName() == "cvGraphTargetInspection" and not dialog._running and not self.ex.panel.context_ports.jobs.is_running:
                self.ex.check("Second target request cancellation drains its shared job lane", True,
                              {"running": dialog._running, "jobs_running": self.ex.panel.context_ports.jobs.is_running,
                               "terminal_statuses": self.ex.worker_statuses}, matches="cancelled" in self.ex.worker_statuses)
                self.state = "done"
                QTest.keyClick(dialog, Qt.Key.Key_Escape)
        except Exception as error:
            self.error = str(error)
            self.state = "done"
            for dialog in reversed(self.dialogs):
                if isValid(dialog) and dialog.isVisible():
                    dialog.reject()

    def close(self):
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        for dialog in reversed(self.dialogs):
            if isValid(dialog):
                self.ex.context.dialog_guard.release_dialog(dialog)
                if dialog.isVisible():
                    dialog.reject()
        self.dialogs.clear()


def composition_journey(ex):
    from .cv import source, run_ids
    from .cv_frame_trials import _preserve_processing
    from .timeline_layout import _click_tab
    from ..ros_film.workflow_actions import NativeQtActions, NativePanelFocus
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import default_definition
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
    from screen_selector.cv.methods.core.types import CVResultStatus

    if ex.panel.context_ports.jobs.is_running or ex.panel.frame_trials.is_running or ex.panel.frame_trials.viewing:
        raise PrerequisiteUnavailable("Composition journey needs an idle ordinary CV panel")
    ex.panel_focus = NativePanelFocus(ex)
    ex.actions = NativeQtActions(ex)
    _preserve_processing(ex)
    visible = ex.selector.capture_dock.isVisible()
    old_tab = ex.selector.capture_tabs.currentWidget()
    ex.defer(ex.selector.capture_dock.setVisible, visible)
    ex.defer(ex.selector.capture_tabs.setCurrentWidget, old_tab)
    ex.selector.ensure_capture_ui(show=True)
    _click_tab(ex.selector.capture_tabs, ex.selector.cv_panel_scroll)
    for name in ("auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk", "auto_tune_new_regions_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    image = source(ex)
    ex.expected_rgba = _pixels(image)
    ex.expected_bgr = ex.expected_rgba[:, :, :3][:, :, ::-1].copy()
    ex.subject = ex.scene.add("ordinary", (0, 0, image.width(), image.height()), name="Graph composition fixture")
    ex.scene.click(image.width() // 2, image.height() // 2)
    yield ex.settle()
    workspace = ex.panel.pipeline_editor
    definition = default_definition()
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source", position=(0, 40)),
        build_graph_node("graph_subgraph", node_id="nested", position=(340, 40), params={"definition": definition}),
        build_graph_node("result_output", node_id="result", position=(680, 40))],
        edges=[new_graph_edge("source", "image", "nested", "image"), new_graph_edge("nested", "image", "result", "image")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    yield from ex.actions.processing_view(ex.panel, "pipeline_graph")
    workspace.set_graph_spec(graph)
    ex.host = workspace.graph_host
    ex.check("Public graph import retains the authored composite", True,
             [node.id for node in workspace.get_graph_spec().nodes],
             matches=any(node.id == "nested" for node in workspace.get_graph_spec().nodes))
    yield from ex.actions.click(ex.host.zoom_fit_btn)
    yield ex.wait(lambda: "nested" in ex.host.graph_view._node_items and ex.host.graph_view.view.viewport().isVisible(), "Native graph fixture is visible")
    driver = _CompositionDialogs(ex, "settings")
    node = ex.host.graph_view._node_items["nested"]
    point = ex.host.graph_view.view.mapFromScene(node.mapToScene(node.settings_button_rect().center()))
    viewport = ex.host.graph_view.view.viewport()
    if not viewport.rect().contains(point):
        raise AssertionError("The native node settings button is outside the graph viewport")
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
    yield ex.wait(lambda: driver.state == "done", "Composite and body dialogs completed through native input")
    driver.close()
    if driver.error:
        raise AssertionError(driver.error)
    edited = next(node for node in workspace.get_graph_spec().nodes if node.id == "nested")
    ex.check("Body title edit preserves pinned version while exposed gamma commits", True,
        {"arguments": edited.params["arguments"], "title": edited.params["definition"]["title"], "revision": edited.params["definition"]["revision"]},
        matches=edited.params["arguments"]["gamma"] == 1.0 and edited.params["definition"]["digest"] == definition["digest"]
        and edited.params["definition"]["revision"] == definition["revision"] and edited.params["definition"]["title"] == "Live composition body")
    ex.worker_statuses = []
    jobs = ex.panel.context_ports.jobs
    def finished(owner, result):
        if owner.owner_id == jobs.owner_id:
            ex.worker_statuses.append(result.status.value)
    jobs.scheduler.job_finished.connect(finished)
    ex.defer(jobs.scheduler.job_finished.disconnect, finished)
    before_runs = run_ids(ex, ex.subject)
    yield ex.wait(lambda: not jobs.is_running and ex.panel.apply_now_btn.isEnabled(), "Ordinary graph computation is available")
    yield from ex.actions.click(ex.panel.apply_now_btn)
    yield ex.wait(lambda: not jobs.is_running and getattr(ex.panel, "_pipeline_frame", None) is not None and any(entry.get("id") == "nested" for entry in ex.panel._pipeline_step_previews), "Ordinary composed graph produced its execution trace", 45)
    frame = ex.panel._pipeline_frame
    nested = next(entry for entry in ex.panel._pipeline_step_previews if entry["id"] == "nested")
    ex.check("Ordinary CV result computes exact neutral gamma pixels", True,
        {"pixels": _digest(frame.image), "status": frame.normalized_status().value, "nested_runs": len(nested.get("nested_runs", []))},
        matches=frame.normalized_status() == CVResultStatus.OK and np.array_equal(frame.image, ex.expected_bgr)
        and len(nested.get("nested_runs", [])) == 1)
    ex.final_evidence["ordinary_result"] = {"before_runs": sorted(before_runs), "after_runs": sorted(run_ids(ex, ex.subject)), "pixels": _digest(frame.image)}
    baseline = _publication(ex)
    node = ex.host.graph_view._node_items["nested"]
    center = ex.host.graph_view.view.mapFromScene(node.sceneBoundingRect().center())
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=center)
    yield ex.wait(lambda: ex.host.graph_view.get_selected_node_id() == "nested", "Native graph selects the composite for output inspection")
    driver = _CompositionDialogs(ex, "inspection")
    yield from ex.actions.click(ex.host.inspect_output_btn)
    yield ex.wait(lambda: driver.state == "done" and not jobs.is_running, "Transient inspector closed and worker lane drained", 45)
    driver.close()
    if driver.error:
        raise AssertionError(driver.error)
    current = _publication(ex)
    ex.check("Selected-output inspection leaves published result and Canvas untouched", baseline, current, matches=current == baseline)
    ex.final_evidence["inspection"] = {"published_state_unchanged": current == baseline, "worker_statuses": ex.worker_statuses, "jobs_running": jobs.is_running}
    path = ex.output / "composition-evidence.json"
    path.write_text(json.dumps(ex.final_evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["composition_evidence"] = str(path)


def create_execution(context, *, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=composition_journey, parent=parent)
