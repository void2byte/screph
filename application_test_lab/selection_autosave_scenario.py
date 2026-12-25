"""Real Canvas gestures while Canny auto-apply and autosave share the event loop."""

from __future__ import annotations

from application_test_lab.selector_readiness import selector_ready

import json
from pathlib import Path
from time import monotonic
import traceback
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QCoreApplication, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QCheckBox, QComboBox, QMessageBox, QWidget
from shiboken6 import isValid

from .execution import ScenarioExecution


def _lifecycle_facts(live, saved, saved_context):
    """Bounded facts that tell a stale source publication from a lost result."""
    def describe(properties):
        binding = dict(properties.get("cv_compute_binding") or {})
        lifecycle = dict(properties.get("cv_compute_lifecycle") or {})
        intent = dict(lifecycle.get("intent") or {})
        context = dict(intent.get("selection_context") or {})
        return {
            "geometry_source_ref": properties.get("geometry_source_ref"),
            "geometry_source_sha256": str(properties.get("geometry_source_sha256") or "")[:16],
            "binding_source_ref": binding.get("source_ref"),
            "binding_source_sha256": str(binding.get("source_sha256") or "")[:23],
            "intent_source_identity": str(intent.get("source_identity") or "")[:16],
            "intent_source_ref": context.get("source_ref"),
            "intent_source_revision": context.get("source_revision"),
            "state": lifecycle.get("state"), "message": lifecycle.get("message"),
            "result_saved": lifecycle.get("result_saved"),
            "run_id": dict(lifecycle.get("result") or {}).get("run_id"),
        }
    return {"live": describe(live), "autosave": describe(saved),
            "autosave_source_ref": saved_context.get("source_image_ref")}


class SelectionAutosaveExecution(ScenarioExecution):
    def __init__(self, context, parent=None, *, parameters=None):
        super().__init__(parent)
        self.context = context
        self.simplified_mode = bool((parameters or {}).get("simplified_mode", False))
        self.general_settings_state = None
        self.output = context.workspace_root / f"selection-autosave-{uuid4().hex[:8]}"
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._advance)
        self.modal_timer = QTimer(self)
        self.modal_timer.setInterval(100)
        self.modal_timer.timeout.connect(self._inspect_modal)
        self.modal_error = ""
        self.done = False
        self.advancing = False
        self.waiting = None
        self.records = []
        self.preview_evidence = {}

    def start(self):
        self.output.mkdir(parents=True)
        self.flow = self._workflow()
        self.timer.start()
        self.modal_timer.start()

    def cancel(self):
        self._finish("Selection/autosave scenario cancelled")

    @staticmethod
    def _wait(predicate, message, seconds=40):
        return predicate, message, monotonic() + seconds

    def _settle(self, seconds=0.3):
        deadline = monotonic() + seconds
        return self._wait(
            lambda: monotonic() >= deadline, "UI did not settle", seconds + 2
        )

    def _advance(self):
        if self.done or self.advancing:
            return
        self.advancing = True
        try:
            if self.modal_error:
                raise RuntimeError(self.modal_error)
            if self.waiting:
                predicate, message, deadline = self.waiting
                if not predicate():
                    if monotonic() >= deadline:
                        raise TimeoutError(message)
                    return
            self.waiting = next(self.flow)
        except StopIteration:
            self._finish()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())
        finally:
            self.advancing = False

    def _inspect_modal(self):
        modal = QApplication.activeModalWidget()
        if not isinstance(modal, QMessageBox):
            return
        self.modal_error = modal.text() + "\n" + modal.detailedText()
        modal.reject()

    @staticmethod
    def _configure_processing_method(panel, key):
        from screen_selector.cv.panel.constants import set_current_algo_mode
        set_current_algo_mode(panel, key)

    @staticmethod
    def _choose(combo, value, role=Qt.ItemDataRole.UserRole):
        index = combo.findData(value, role)
        if index < 0:
            raise RuntimeError(f"Missing scenario choice: {value}")
        combo.setCurrentIndex(index)
        combo.activated.emit(index)

    def _set_simplified_mode_ui(self, enabled):
        window = self.context.application.main_window
        if self.general_settings_state is None:
            self.general_settings_state = {
                "window": window, "visible": window.isVisible(),
                "row": window.nav_list.currentRow(),
                "enabled": self.context.application.settings_manager.get_setting(
                    "general.simplified_mode", expected_type=bool),
            }
        window.showNormal()
        page = next(index for index, spec in enumerate(window._page_specs)
                    if spec["attr"] == "settings_tab")
        row = next(index for index, (_item, target) in enumerate(window._nav_items)
                   if target == page)
        item = window.nav_list.item(row)
        window.nav_list.scrollToItem(item)
        QTest.mouseClick(window.nav_list.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.nav_list.visualItemRect(item).center())
        checkbox = window.findChild(QCheckBox, "general_simplified_mode")
        if checkbox is None:
            raise RuntimeError("General simplified mode checkbox is unavailable")
        window.settings_tab.scroll.ensureWidgetVisible(checkbox)
        if checkbox.isChecked() != enabled:
            QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton,
                             pos=QPoint(10, checkbox.height() // 2))
        if (checkbox.isChecked() != enabled
                or self.selector.settings_manager.get_setting(
                    "general.simplified_mode", expected_type=bool) != enabled):
            raise RuntimeError("General mode did not reach the composed Selector")
        if not self.general_settings_state["visible"]:
            window.hide()
        self.selector.raise_()
        self.selector.activateWindow()

    def _enable_voice_autostart_ui(self):
        self.scene.key(Qt.Key.Key_Q)
        menus = tuple(getattr(self.scene.view, "_active_context_menus", ()))
        if len(menus) != 1:
            raise RuntimeError("Canvas palette did not open for voice settings")
        palette = menus[0]
        try:
            toggle = palette.findChild(QAbstractButton, "CanvasPaletteSettingsToggle")
            if toggle is None:
                raise RuntimeError("Canvas palette settings toggle is unavailable")
            if not toggle.isChecked():
                QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
            checkbox = palette.findChild(QCheckBox, "CanvasPaletteSetting_voice_autostart")
            if checkbox is None or not checkbox.isVisible() or not checkbox.isEnabled():
                raise RuntimeError("Canvas voice autostart checkbox is unavailable")
            if not checkbox.isChecked():
                QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton,
                                 pos=QPoint(10, checkbox.height() // 2))
            if not self.selector.settings_manager.get_setting(
                    "selection.voice_annotation_autostart_enabled", expected_type=bool):
                raise RuntimeError("Voice autostart preference did not enable")
        finally:
            palette.close()

    def _workflow_result_evidence(self):
        workflow = self.selector.findChild(QWidget, "selectorSimplifiedWorkflow")
        if workflow is None or not workflow.isVisible():
            raise RuntimeError("Simplified workflow is not visible")
        next_button = workflow.findChild(QAbstractButton, "simplifiedWorkflowNext")
        configure = workflow.findChild(QAbstractButton, "simplifiedWorkflowConfigure")
        route = workflow.findChild(QWidget, "simplifiedWorkflowRoute")
        if (next_button is None or not next_button.isEnabled()
                or next_button.text() != workflow.tr("Показать результат")
                or configure is None or not configure.isVisible()
                or route is None
                or workflow.tr("Результат сохранён") not in route.accessibleDescription()):
            raise RuntimeError("Simplified workflow did not present its saved result")
        if self.selector.ui_manager.voice_annotation_handler.is_widget_visible():
            raise RuntimeError("Simplified Canvas creation opened voice annotation")
        if self.selector.capture_tabs.currentWidget() is not self.selector.cv_panel_scroll:
            raise RuntimeError("Simplified creation did not hand off to processing")
        if not self.selector.capture_dock.isVisible():
            raise RuntimeError("Processing handoff did not open the lower panel")
        if self.selector.capture_dock.height() != self.dock_height:
            raise RuntimeError("Processing handoff changed the height of the lower panel")
        return {"next_action": next_button.text(), "route": route.accessibleDescription(),
                "voice_annotation_visible": False, "processing_tab_active": True,
                "dock_height": self.selector.capture_dock.height()}

    def _inspect_large_preview(self):
        panel = self.selector.cv_panel_widget
        button = panel.findChild(QAbstractButton, "cvPreviewPopupButton")
        if button is None or not button.isEnabled():
            raise RuntimeError("Large preview button is unavailable")
        self.selector.cv_panel_scroll.ensureWidgetVisible(button)
        yield self._wait(lambda: not button.visibleRegion().isEmpty(),
                         "Large preview button did not become visible", 10)
        expected_image = panel.preview_selection.image.copy()
        editor_parent = panel.method_params_editor.parentWidget()
        editor_layout = editor_parent.layout()
        editor_index = editor_layout.indexOf(panel.method_params_editor)
        if panel.preview.mapTo(panel, QPoint()).x() <= panel.method_params_group.mapTo(panel, QPoint()).x():
            raise RuntimeError("Compact preview is not to the right of method settings")
        if panel.preview.visibleRegion().isEmpty():
            raise RuntimeError("Compact preview is outside the active processing viewport")
        self.selector.grab().save(str(self.output / "processing-panel.png"))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        yield self._wait(lambda: panel.preview._preview_popup is not None
                         and isValid(panel.preview._preview_popup)
                         and panel.preview._preview_popup.isVisible(),
                         "Preview click did not open a popup", 10)
        popup = panel.preview._preview_popup
        if not popup.isFullScreen() or popup.settings_scroll.widget() is not panel.method_params_editor:
            raise RuntimeError("Large preview did not open fullscreen with the current method editor")
        if popup.viewer.image != expected_image:
            raise RuntimeError("Large preview does not show the current result")
        def saved_run_id():
            state = self.selector.deferred_cv_binding.state_for(self.element_id)
            return str((state.result or {}).get("run_id") or "") if state is not None and state.result_saved else ""

        before_run = saved_run_id()
        spin = panel.method_params_editor.parameter_widget("threshold1")
        before_value = spin.value()
        new_value = min(spin.maximum(), before_value + 11)
        spin.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(spin, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(spin, str(new_value))
        QTest.keyClick(spin, Qt.Key.Key_Tab)
        yield self._wait(lambda: panel.method_params_editor.get_params().get("threshold1") == new_value
                         and bool(saved_run_id()) and saved_run_id() != before_run,
                         "Editing parameters in the large preview did not save a fresh CV result", 40)
        if not popup.isVisible() or popup.viewer.image != panel.preview_selection.image:
            raise RuntimeError("Live result replacement closed or failed to update the large preview")
        if not popup.selection_controls.combo.isVisible() or not popup.selection_controls.pin.isVisible():
            raise RuntimeError("Large preview view selector or pin is unavailable")
        popup.grab().save(str(self.output / "preview-popup.png"))
        close = popup.findChild(QAbstractButton, "cvPreviewPopupClose")
        QTest.mouseClick(close, Qt.MouseButton.LeftButton)
        yield self._wait(lambda: not isValid(popup) or not popup.isVisible(),
                         "Preview close button did not close its popup", 10)
        if (panel.method_params_editor.parentWidget() is not editor_parent
                or editor_layout.indexOf(panel.method_params_editor) != editor_index):
            raise RuntimeError("Closing the preview did not return the method editor")
        # The workflow action shares the same viewer. Return it to windowed
        # presentation, then exercise a native outside click and focus loss.
        next_button = self.selector.findChild(QAbstractButton, "simplifiedWorkflowNext")
        QTest.mouseClick(next_button, Qt.MouseButton.LeftButton)
        yield self._wait(lambda: panel.preview._preview_popup is not None
                         and isValid(panel.preview._preview_popup)
                         and panel.preview._preview_popup.isVisible(),
                         "Preview did not reopen", 10)
        popup = panel.preview._preview_popup
        QTest.mouseClick(popup.fullscreen_button, Qt.MouseButton.LeftButton)
        yield self._wait(lambda: not popup.isFullScreen(), "Preview did not leave fullscreen", 10)
        status = self.selector.statusBar()
        point = status.mapTo(self.selector, status.rect().center())
        QTest.mouseClick(self.selector.windowHandle(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point)
        yield self._wait(lambda: not isValid(popup) or not popup.isVisible(),
                         "Preview did not close after outside click", 10)
        yield self._settle()
        if self.selector.capture_dock.height() != self.dock_height:
            raise RuntimeError("Work in the lower panel changed its height")
        self.preview_evidence = {"same_image": True, "closed_with_button": True,
                                 "closed_on_outside_click": True,
                                 "fullscreen_with_settings": True,
                                 "live_parameter_change_saved": True,
                                 "parameter": "threshold1", "parameter_before": before_value,
                                 "parameter_after": new_value, "compact_preview_on_right": True,
                                 "dock_height": self.dock_height}

    def _workflow(self):
        from screen_selector.cv.demo_images import resolve_demo_image
        from screen_selector.cv.panel.constants import (
            MODE_KEY_ROLE,
            UI_MODE_SINGLE_METHOD,
        )
        from screen_selector.selector.domain.image_source import CanvasImageSource
        from .canvas.scene import CanvasScene
        from .canvas.cv_fixture import CanvasCVFixture
        from utils.crash_reporting import get_crash_report_manager

        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.show()
        controller = self.selector.canvas_controller
        panel = self.selector.cv_panel_widget
        manager = controller.data_manager
        # Source project, if supplied by the isolated profile, is restored by main.py.
        yield self._wait(
            lambda: selector_ready(self.selector),
            "Selector startup did not finish",
        )
        yield self._settle()
        self._set_simplified_mode_ui(False)
        yield self._settle()
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        self.scene = CanvasScene(self.selector, self.context)
        self.cv_fixture = CanvasCVFixture(panel)
        self.extra_checks = {name: getattr(panel, name).isChecked() for name in (
            'delegate_algo_chk', 'apply_to_full_image_chk',
        )}
        self.auto_tune_mode = panel.auto_tune_mode_combo.currentData()
        self.cv_fixture.prepare()
        self.scene.prepare()
        image = QImage(str(resolve_demo_image('coffee')))
        if image.isNull():
            raise RuntimeError('The bundled coffee source is unavailable')
        controller.set_image_source(CanvasImageSource.from_qimage(image))
        self.selector.fit_image_action.trigger()

        self._configure_processing_method(panel, "Edges")
        if panel.auto_tune_mode_combo.currentData() != "heuristic":
            guard = getattr(self.context, "dialog_guard", None)
            if guard is None:
                raise RuntimeError("The live dialog guard is unavailable")
            before = len(guard.records)
            warning_text = QCoreApplication.translate(
                "AutoTuneUI",
                "Эвристический auto-tune реализован частично и может давать неполные параметры.",
            )
            with guard.expectations.expect("QMessageBox", warning_text):
                self._choose(panel.auto_tune_mode_combo, "heuristic")
                yield self._wait(
                    lambda: any(
                        record.get("expected") and record.get("name") == "screphNotification"
                        for record in guard.records[before:]
                    ),
                    "Expected heuristic auto-tune warning was not observed and dismissed",
                    10,
                )
        else:
            self._choose(panel.auto_tune_mode_combo, "heuristic")
        panel.delegate_algo_chk.setChecked(False)
        panel.auto_recalculate_result_chk.setChecked(False)
        panel.auto_apply_future_chk.setChecked(not self.simplified_mode)
        panel.apply_to_full_image_chk.setChecked(False)
        self._choose(
            self.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo"),
            "element",
        )
        yield self._settle()
        if self.simplified_mode:
            self._set_simplified_mode_ui(True)
            yield self._settle()
            self._enable_voice_autostart_ui()
            yield self._settle()
            if panel.auto_apply_future_chk.isChecked() or panel.auto_recalculate_result_chk.isChecked():
                raise RuntimeError("Individual CV automatic flags must remain off")
        source = controller.image_source
        if source is None:
            raise RuntimeError("Canvas did not retain the scenario source")
        # Publication may replace the wrapper, but never the canonical QImage,
        # frame, source generation or pixels captured before the gestures.
        source_cache_key = int(source.image.cacheKey())
        source_pixels = source.image.convertToFormat(QImage.Format.Format_RGBA8888).copy()
        source_revision = int(controller.source_revision)
        project_generation = int(controller._project_generation)
        self.before_count = len(controller.elements_map)
        self.manager = manager
        self.panel = panel
        self.progress.emit(10, "Drawing with automatic Canny and autosave enabled")
        for index in range(3):
            # These regions overlap. Universal would edit the preceding region
            # and open its geometry confirmation instead of creating a new one.
            create = self.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
            advanced = self.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")

            def reveal(button):
                if (button is not None and not button.isVisible()
                        and advanced is not None and advanced.isVisible()
                        and advanced.isEnabled() and not advanced.isChecked()):
                    QTest.mouseClick(advanced, Qt.MouseButton.LeftButton)

            universal = self.selector.findChild(QAbstractButton, "ToolsPanelModeButton_universal")
            if universal is not None and universal.isChecked():
                # Universal is an explicit mode, not a toggle. Select is the
                # real UI route out before choosing an overlapping shape.
                select = self.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
                reveal(select)
                if select is None or not select.isVisible() or not select.isEnabled():
                    raise RuntimeError("Canvas Select tool is unavailable")
                QTest.mouseClick(select, Qt.MouseButton.LeftButton)
                if controller.mode.value != "select":
                    raise RuntimeError("Canvas did not leave Universal for Select")
            reveal(create)
            yield self._settle()
            if create is None or not create.isVisible() or not create.isEnabled():
                raise RuntimeError(
                    "Canvas creation tool is unavailable: "
                    f"present={create is not None}, "
                    f"visible={create.isVisible() if create is not None else None}, "
                    f"enabled={create.isEnabled() if create is not None else None}"
                )
            if not create.isChecked() or controller.mode.value != "create":
                QTest.mouseClick(create, Qt.MouseButton.LeftButton)
            if controller.mode.value != "create":
                raise RuntimeError("Canvas did not activate element creation")
            yield self._settle()
            if self.simplified_mode:
                if index == 0:
                    self.dock_height = self.selector.capture_dock.height()
                    self.selector.capture_tabs.setCurrentWidget(self.selector.screen_capture_widget)
                    self.selector.capture_dock.hide()
                    yield self._settle()
                elif index == 1:
                    self.selector.capture_tabs.setCurrentWidget(self.selector.screen_capture_widget)
                    yield self._settle()
            before = set(controller.elements_map)
            view = self.selector.active_canvas_view
            width, height = source.image.width(), source.image.height()
            x, y = width * (0.2 + index * 0.1), height * 0.3
            mapper = view.coordinate_mapper()
            start = mapper.canvas_to_widget(QPointF(x, y)).toPoint()
            end = mapper.canvas_to_widget(
                QPointF(x + width * 0.2, y + height * 0.25)
            ).toPoint()
            QTest.mousePress(
                view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start
            )
            QTest.mouseMove(view, end, 100)
            QTest.mouseRelease(
                view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end
            )
            yield self._wait(
                lambda: len(set(controller.elements_map) - before) == 1,
                "Pointer gesture did not create one element",
            )
            element_id = (set(controller.elements_map) - before).pop()
            self.element_id = element_id
            yield self._wait(
                lambda: isinstance(panel.last_mask, np.ndarray)
                and any(
                    entry.annotation.startswith("cv_result;")
                    for entry in controller.elements_map[element_id].image_series
                ),
                "Automatic Canny did not persist its result",
                60,
            )
            yield self._wait(
                lambda: not manager.autosave_in_progress,
                "Autosave did not finish",
                60,
            )
            yield self._settle()
            saved = json.loads(
                Path(manager.get_auto_save_filepath()).read_text("utf-8")
            )
            saved_elements = {
                str(item.get("id")): item for item in saved["gui_elements"]
            }
            if element_id not in saved_elements:
                raise RuntimeError("Autosave omitted the created element")
            entries = controller.elements_map[element_id].image_series
            run_ids = {entry.cv_run_id for entry in entries if entry.cv_run_id}
            saved_run_ids = {
                entry.get("cv_run_id")
                for entry in saved_elements[element_id].get("image_series", [])
            }
            if not run_ids or not run_ids.issubset(saved_run_ids):
                raise RuntimeError("Autosave omitted the final CV result")
            lifecycle = (
                saved_elements[element_id]
                .get("properties", {})
                .get("cv_compute_lifecycle", {})
            )
            self.lifecycle_evidence = _lifecycle_facts(
                controller.elements_map[element_id].properties,
                saved_elements[element_id].get("properties", {}),
                saved.get("capture_context", {}),
            )
            live_lifecycle = (
                controller.elements_map[element_id].properties.get("cv_compute_lifecycle") or {}
            )
            saved_receipt = (lifecycle.get("result") or {}).get("run_id")
            # The image was never saved: the autosave writes it as a new PNG
            # representation (another file SHA), and a result computed on the
            # unsaved image is stale for that source by the publication
            # contract. The exact run must still be kept as its receipt.
            first_publication = (
                lifecycle.get("state") == "stale"
                and lifecycle.get("message") == "source_published"
                and live_lifecycle.get("state") == "ready"
                and not str(controller.image_source.source_ref or "")
                and bool(str(saved.get("capture_context", {}).get("source_image_ref") or ""))
            )
            if (
                not lifecycle.get("result_saved")
                or saved_receipt not in run_ids
                or (lifecycle.get("state") != "ready" and not first_publication)
            ):
                raise RuntimeError(
                    "Autosave omitted the ready CV lifecycle or its exact saved run"
                )
            saved_source_ref = str(saved.get("capture_context", {}).get("source_image_ref") or "")
            if not self.simplified_mode:
                if controller.image_source is not source:
                    raise RuntimeError("Creation replaced the canonical image")
            else:
                current = controller.image_source
                saved_hash = str(saved.get("capture_context", {}).get("source_image_hash") or "")
                published = next((item for item in saved.get("source_images", [])
                                  if str(item.get("path") or "") == saved_source_ref), None)
                if current is None:
                    raise RuntimeError("Source publication removed the Canvas source")
                source_checks = {
                    "image_object": current.image is source.image,
                    "image_cache_key": int(current.image.cacheKey()) == source_cache_key,
                    "rgba_pixels": current.image.convertToFormat(QImage.Format.Format_RGBA8888) == source_pixels,
                    "source_revision": int(controller.source_revision) == source_revision,
                    "project_generation": int(controller._project_generation) == project_generation,
                    "frame_ref": current.frame_ref == source.frame_ref,
                    "raw_size_px": current.context.raw_size_px == source.context.raw_size_px,
                    "capture_origin": current.context.capture_origin == source.context.capture_origin,
                    # This fixture has no capture metadata. The canonical
                    # writer resolves display DPR on first publication; it
                    # need not equal CanvasImageContext's unsourced default.
                    "device_pixel_ratio": current.context.device_pixel_ratio > 0
                    and current.context.device_pixel_ratio == saved["capture_context"]["device_pixel_ratio"],
                    "coordinate_origin": current.context.coordinate_origin == source.context.coordinate_origin,
                    "source_ref": bool(saved_source_ref) and current.source_ref == saved_source_ref,
                    "context_source_ref": current.context.source_image_ref == saved_source_ref,
                    "source_hash": bool(saved_hash) and current.context.source_image_sha256 == saved_hash,
                    "published_source_hash": published is not None and published.get("sha256") == saved_hash,
                }
                failed_checks = [name for name, ok in source_checks.items() if not ok]
                if failed_checks:
                    raise RuntimeError("Source publication invariants failed: " + ", ".join(failed_checks))
            workflow_evidence = self._workflow_result_evidence() if self.simplified_mode else {}
            self.records.append(
                {
                    "element_id": element_id,
                    "simplified_mode": self.simplified_mode,
                    "processing_handoff_from": ("hidden_panel", "capture_tab", "processing_tab")[index]
                    if self.simplified_mode else "processing_tab",
                    "saved_source_ref": saved_source_ref,
                    "source_frame_ref": controller.image_source.frame_ref,
                    "source_revision": int(controller.source_revision),
                    "device_pixel_ratio": controller.image_source.context.device_pixel_ratio,
                    "workflow": workflow_evidence,
                    "mask_shape": list(panel.last_mask.shape),
                    "cv_run_ids": sorted(run_ids),
                    "cv_result_saved": lifecycle["result_saved"],
                    "image_series": len(
                        controller.elements_map[element_id].image_series
                    ),
                }
            )
            self.progress.emit(
                30 + index * 25, f"Selection {index + 1}: Canny and autosave completed"
            )
        if self.simplified_mode:
            yield from self._inspect_large_preview()
        crash = get_crash_report_manager()
        if crash is None or not crash.record_runtime_snapshot():
            raise RuntimeError("Crash diagnostics is not active")
        crash.build_diagnostics_bundle(self.output / "diagnostics.zip")
        self.selector.grab().save(str(self.output / "selector.png"))

    def _finish(self, error="", detail=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self.modal_timer.stop()
        if error:
            from utils.crash_reporting import get_crash_report_manager

            selector = getattr(self, "selector", None)
            if selector is not None and isValid(selector):
                selector.grab().save(str(self.output / "failure-window.png"))
                button = selector.cv_panel_widget.findChild(QAbstractButton, "cvPreviewPopupButton")
                viewport = selector.cv_panel_scroll.viewport()
                detail += "\n" + str({
                    "dock_height": selector.capture_dock.height(),
                    "viewport_height": viewport.height(),
                    "preview_button_y": button.mapTo(viewport, QPoint()).y() if button else None,
                    "preview_y": selector.cv_panel_widget.preview.mapTo(viewport, QPoint()).y(),
                })

            crash = get_crash_report_manager()
            if crash is not None:
                crash.record_handled_exception(
                    "test_lab.selection_autosave", RuntimeError(error)
                )
                crash.build_diagnostics_bundle(self.output / "failure-diagnostics.zip")
        report = {
            "status": "failed" if error else "passed",
            "error": error,
            "detail": detail,
            "records": self.records,
            "simplified_mode": self.simplified_mode,
            "large_preview": self.preview_evidence,
            "qt_platform": QApplication.platformName(),
            "element_id": getattr(self, "element_id", ""),
            "autosave_running": getattr(
                getattr(self, "manager", None), "_autosave_running", None
            ),
            "lifecycle": getattr(self, "lifecycle_evidence", None),
        }
        try:
            if self.general_settings_state is not None:
                self._set_simplified_mode_ui(False)
            fixture = getattr(self, 'cv_fixture', None)
            scene = getattr(self, 'scene', None)
            try:
                if fixture is not None:
                    fixture.prepare()
                if scene is not None:
                    scene.close()
            finally:
                if fixture is not None:
                    for name, checked in self.extra_checks.items():
                        getattr(fixture.panel, name).setChecked(checked)
                    index = fixture.panel.auto_tune_mode_combo.findData(self.auto_tune_mode)
                    if index >= 0:
                        fixture.panel.auto_tune_mode_combo.setCurrentIndex(index)
                    fixture.close()
        except Exception as exc:
            error = error or f'Scenario restoration failed: {exc}'
            detail += '\n' + traceback.format_exc()
        try:
            if self.general_settings_state is not None:
                state = self.general_settings_state
                self._set_simplified_mode_ui(state["enabled"])
                state["window"].nav_list.setCurrentRow(state["row"])
                if not state["visible"]:
                    state["window"].hide()
        except Exception as exc:
            error = error or f'General mode restoration failed: {exc}'
            detail += '\n' + traceback.format_exc()
        report.update(status='failed' if error else 'passed', error=error, detail=detail,
                      fixture_source='bundled:coffee')
        (self.output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if error:
            self.failed.emit(error, detail)
        else:
            self.completed.emit(
                {"report": str(self.output / "report.json"), "records": self.records}
            )
