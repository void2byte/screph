"""Native Canvas correction and Learning handoff for the recorded film.

The recording is an input. Only its reopened working copy is edited. Creation,
import, annotation and readiness remain owned by Selector and Learning.
"""
from copy import deepcopy
import hashlib
import json

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, QCoreApplication
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QStyle, QStyleOptionButton, QWizard
from shiboken6 import isValid

from application_test_lab.demo_gestures import click_widget
from application_test_lab.guided_tour.overlay import CanvasTarget
from application_test_lab.journeys.base import PrerequisiteUnavailable
from ui_common.presentation_input import present_mouse_event, release_presented_input


def _radio_click_position(button):
    """Use the radio indicator/text hit area even when its layout stretches it."""
    option = QStyleOptionButton()
    button.initStyleOption(option)
    return button.style().subElementRect(QStyle.SubElement.SE_RadioButtonClickRect, option, button).center()


class _ExpectedStoryDialog(QObject):
    """Lease only the exact native dialog before its owner's nested exec loop."""

    def __init__(self, story, kind, name):
        super().__init__(story.ex.selector)
        self.story, self.kind, self.name = story, kind, name
        self.dialog = None
        self.error = None
        self.closed = False
        QApplication.instance().installEventFilter(self)
        story.ex.defer(self.close)

    def eventFilter(self, watched, event):
        if (not self.closed and isinstance(event, QEvent) and isValid(event)
                and event.type() == QEvent.Type.Show
                and isinstance(watched, self.kind) and isValid(watched)
                and watched.objectName() == self.name
                and watched.parentWidget() is self.story.ex.selector):
            self.dialog = watched
            QApplication.instance().removeEventFilter(self)
            self.story.transients.append(watched)
            try:
                self.story.ex.context.dialog_guard.defer_dialog(watched, 180)
            except Exception as error:
                self.error = error
                # Only the dialog we just identified belongs to this attempt.
                QTimer.singleShot(0, lambda: isValid(watched) and watched.reject())
            watched.finished.connect(lambda _result: self.close(dismiss=False))
        return False

    def check(self):
        if self.error is not None:
            raise self.error

    def close(self, *, dismiss=True):
        if self.closed:
            return
        self.closed = True
        QApplication.instance().removeEventFilter(self)
        if self.dialog is not None and isValid(self.dialog):
            self.story.ex.context.dialog_guard.release_dialog(self.dialog)
            if dismiss and self.dialog.isVisible():
                self.dialog.reject()
        self.deleteLater()


class _QueuedOwnerCall:
    """Enter a native modal owner outside the journey's advancement stack."""

    def __init__(self, ex, callback):
        self.ex, self.callback = ex, callback
        self.done, self.error, self.result = False, None, None
        self.running = False
        self.closed = False
        self.timer = QTimer(ex.selector)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.run)
        self.timer.start(0)

    def run(self):
        if self.ex.cancel_requested or self.ex.done:
            self.done = True
            return
        try:
            self.running = True
            self.result = self.callback()
        except Exception as error:
            self.error = error
        finally:
            self.running = False
            self.done = True

    def check(self):
        if self.error is not None:
            raise self.error
        if not self.done:
            raise RuntimeError("Native Learning owner has not returned")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.timer.deleteLater()
        if not self.running:
            self.done = True


def verify_detection_copy(store, artifacts, source, expected):
    """Read the actual owned draft; compare classes and final Canvas geometry."""
    from learning_data import DETECTION_TASK_REF, parse_source_evidence_link
    from application_test_lab.guided_tour.recording import image_digest
    from PySide6.QtGui import QImageReader
    if store.summary().task_ref != DETECTION_TASK_REF:
        raise RuntimeError("Film handoff did not create a detection draft")
    samples = store.list_samples(limit=10)
    if len(samples) != 1:
        raise RuntimeError("Two regions must share one original photograph")
    sample = samples[0]
    if (sample.width, sample.height) != (source.image.width(), source.image.height()):
        raise RuntimeError("Detection handoff cropped the original photograph")
    classes = {item.class_id: item.name for item in store.list_classes()}
    actual = {classes[obj.class_id]: obj.bounds.to_bbox_payload()
              for obj in store.list_objects(sample.sample_id)}
    if actual != expected or len(store.list_objects(sample.sample_id)) != len(expected):
        raise RuntimeError("Dataset boxes or classes differ from final Canvas readback")
    media_path = artifacts.resolve_ref(sample.artifact_ref)
    media_digest = "sha256:" + hashlib.sha256(media_path.read_bytes()).hexdigest()
    if media_digest != sample.content_sha256:
        raise RuntimeError("Dataset photograph artifact failed its persisted digest")
    reader = QImageReader(str(media_path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull() or image_digest(image) != image_digest(source.image):
        raise RuntimeError("Dataset photograph pixels differ from reopened Canvas")
    receipts = []
    for obj in store.list_objects(sample.sample_id):
        link = parse_source_evidence_link(obj.source_ref)
        if link is None:
            raise RuntimeError("Dataset object has no import source receipt")
        path = artifacts.resolve_ref(link.artifact_ref)
        if "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() != link.content_sha256:
            raise RuntimeError("Dataset import source receipt failed integrity")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        context = source.context
        if (manifest["source_image_ref"] != (context.source_image_ref or source.source_ref)
                or manifest["source_image_sha256"] != context.source_image_sha256
                or manifest["entry"]["media_ref"] != sample.artifact_ref
                or manifest["geometry_snapshot"]["bbox"] != expected[classes[obj.class_id]]):
            raise RuntimeError("Dataset import source identity differs from reopened Canvas")
        receipts.append(dict(class_name=classes[obj.class_id], source_ref=manifest["source_image_ref"],
                             source_sha256=manifest["source_image_sha256"], receipt_ref=link.artifact_ref,
                             receipt_sha256=link.content_sha256))
    return sample, actual, dict(pixel_sha256=image_digest(image), media_sha256=media_digest,
                                artifact_ref=sample.artifact_ref, imports=receipts)


class LearningStory:
    """Call correct(), dataset(), training() sequentially after reopen_annotation."""

    def __init__(self, ex, document):
        from ..localized_replies import annotation_display_regions, localized_film
        self.ex, self.document = ex, document
        if localized_film(ex):
            self.document = {**document, "regions": annotation_display_regions(ex, document)}
        self.co = ex.selector.learning_workspace
        self.original = None
        self.calls, self.transients = [], []
        self.dialog_leases = []
        self.closed = False
        self.mouse_receipt = None
        self.expected = None
        ex.defer(self.close)

    def _host(self, host):
        self.ex.host = host
        self.ex.presentation.set_host(host)

    def busy(self):
        return any(call.running for call in self.calls) or bool(
            self.original is not None and self.co._model_catalog_refresh.busy)

    def request_stop(self):
        """Unwind only this story's native dialogs before scope restoration."""
        self._host(self.ex.selector)
        for call in self.calls:
            call.close()
        for lease in self.dialog_leases:
            lease.close()
        for widget in reversed(self.transients):
            if isValid(widget) and widget.isVisible():
                widget.close()
        self.ex.scene.reset_transient_interaction()
        if self.original is not None:
            self.co._model_catalog_refresh.invalidate()

    def _queue(self, callback):
        def owner_call():
            # Lab failures must reach the report instead of opening an unrelated
            # blocking error message while a native handoff is being presented.
            missing = object()
            original = self.co.__dict__.get("_show_operation_failure", missing)
            def fail(message):
                raise RuntimeError(str(message))
            self.co._show_operation_failure = fail
            try:
                return callback()
            finally:
                if original is missing:
                    delattr(self.co, "_show_operation_failure")
                else:
                    self.co._show_operation_failure = original
        call = _QueuedOwnerCall(self.ex, owner_call)
        self.calls.append(call)
        return call

    def _queue_modal(self, kind, name, callback):
        # Install the Show filter before the queued callback can synchronously
        # enter QDialog.exec(). The journey continues from its separate timer.
        lease = _ExpectedStoryDialog(self, kind, name)
        self.dialog_leases.append(lease)
        return self._queue(callback), lease

    def _popup(self, name):
        widgets = [widget for widget in QApplication.topLevelWidgets()
                   if widget.objectName() == name and widget.isVisible()
                   and widget.parentWidget() is self.ex.selector]
        if len(widgets) > 1:
            raise RuntimeError("More than one native film popup is open")
        if not widgets:
            return None
        widget = widgets[0]
        if widget not in self.transients:
            self.transients.append(widget)
        return widget

    def _point(self, xy):
        view = self.ex.selector.active_canvas_view
        local = view.map_canvas_to_widget(QPointF(*xy)).toPoint()
        if not view.visibleRegion().contains(local):
            raise RuntimeError("Film correction point is outside visible Canvas")
        return local

    def _mouse(self, event_type, xy, *, held=False):
        view = self.ex.selector.active_canvas_view
        point = self._point(xy)
        button = (Qt.MouseButton.NoButton if event_type == QEvent.Type.MouseMove
                  else Qt.MouseButton.LeftButton)
        event = QMouseEvent(event_type, QPointF(point), QPointF(view.mapToGlobal(point)),
                            button, Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(view, event)
        self.mouse_receipt = present_mouse_event(view, event, receipt=self.mouse_receipt)

    def _canvas_target(self, xy):
        from types import SimpleNamespace
        scene = SimpleNamespace(view=self.ex.selector.active_canvas_view, point=lambda x, y: self._point((x, y)))
        return CanvasTarget(scene, *xy)

    def _point_canvas(self, xy):
        ex = self.ex
        travel = ex.cursor.point(lambda: self._canvas_target(xy),
                                 round(ex.presentation.timing.pointer_move * 1000),
                                 reduced_motion=ex.parameters.get("reduced_motion", False), adaptive=True) / 1000
        yield ex.settle(travel)
        ex.cursor.finish_point()

    def correct(self):
        ex = self.ex
        self._host(ex.selector)
        yield from ex.presentation.panel_focus.restore()
        ex.selector.fit_image_action.trigger()
        # The reviewed annotation keeps stable IDs across display translations.
        person = next(row for row in self.document["regions"] if row["id"] == "2")
        identity = person["id"]
        before = deepcopy(ex.canvas.elements_map[identity].geometry_v1.to_payload())
        bbox = before["bbox"]
        start = (bbox["x"] + bbox["w"], bbox["y"] + bbox["h"] / 2)
        end = (585, start[1])
        button = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_universal")
        if button is None:
            raise RuntimeError("Native Universal Canvas tool is unavailable")
        yield from ex.presentation.click(button)
        yield from self._point_canvas(start)
        view = ex.selector.active_canvas_view
        ex.selector.activateWindow()
        view.setFocus(Qt.FocusReason.OtherFocusReason)
        held = list(start)
        released = False
        lease = None
        self._mouse(QEvent.Type.MouseMove, start)
        self._mouse(QEvent.Type.MouseButtonPress, start, held=True)
        try:
            target = ex.canvas._universal_resize_target
            if target is None or target.subject.id != identity:
                raise RuntimeError("Native resize did not pick the person's frame")
            def move(progress):
                held[:] = [a + (b - a) * progress for a, b in zip(start, end)]
                self._mouse(QEvent.Type.MouseMove, held, held=True)
            ex.cursor.trace(lambda _p: self._canvas_target(held),
                            round(ex.presentation.timing.drag * 1000), on_progress=move,
                            reduced_motion=ex.parameters.get("reduced_motion", False))
            yield ex.wait(lambda: not ex.cursor.tracing, "Граница рамки перетянута", ex.presentation.timing.drag + 5)
            if ex.cursor.trace_error:
                raise RuntimeError(ex.cursor.trace_error)
            from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog
            call, lease = self._queue_modal(GeometryChangeDialog, "canvasGeometryChangeDialog",
                                           lambda: self._mouse(QEvent.Type.MouseButtonRelease, end))
            yield ex.wait(lambda: call.done or lease.dialog is not None,
                          "Canvas завершает правку геометрии", 10)
            lease.check()
            dialog = lease.dialog
            if dialog is not None:
                self._host(dialog)
                commit = dialog.findChild(QAbstractButton, "canvasGeometryCommitButton")
                if commit is None:
                    raise RuntimeError("Native geometry approval has no commit control")
                yield from click_widget(ex.presentation, commit, move=ex.presentation.point,
                                        before_release=lambda: self._host(ex.selector))
            yield ex.wait(lambda: call.done, "Владелец Canvas сохранил правку", 10)
            call.check()
            released = True
        finally:
            ex.cursor.stop()
            self._host(ex.selector)
            if lease is not None:
                lease.close()
            if not released:
                QTest.keyClick(view, Qt.Key.Key_Escape)
                self._mouse(QEvent.Type.MouseButtonRelease, held)
            release_presented_input(self.mouse_receipt)
            self.mouse_receipt = None
        after = deepcopy(ex.canvas.elements_map[identity].geometry_v1.to_payload())
        changed = after["bbox"]
        if not (abs(changed["x"] + changed["w"] - 585) <= 2
                and all(abs(changed[key] - bbox[key]) <= 2 for key in ("x", "y", "h"))
                and changed["w"] < bbox["w"]):
            raise RuntimeError("Final owner geometry does not match the visible correction")
        self.expected = {row["class_label"]: deepcopy(ex.canvas.elements_map[row["id"]].geometry_v1.to_payload()["bbox"])
                         for row in self.document["regions"]}
        yield from self._point_canvas((changed["x"] + changed["w"], start[1]))
        yield ex.settle(ex.presentation.timing.result_hold)
        receipt = dict(owner="Canvas Universal resize", element_id=identity,
                       before=before, after=after, geometry_readback=True,
                       screenshot=ex.screenshot("annotation-correction"))
        ex.final_evidence["annotation_correction"] = receipt
        return receipt

    def _prepare_scope(self):
        co, ex = self.co, self.ex
        co._ensure_project_scope(open_canvas_sample=False)
        yield ex.wait(lambda: not co._model_catalog_refresh.busy, "Каталог Learning готов", 30)
        if co._training_data_locked() or co._job_controller.is_running:
            raise PrerequisiteUnavailable("Learning занят существующим запуском")
        self.original = dict(override=co._workspace_root_override, active=co.active,
                             dataset=str(co.current_store.database_path) if co.current_store is not None else "",
                             mode=co.display_mode, page=co.training_panel.workspace_tabs.currentIndex(),
                             tab=ex.selector.capture_tabs.currentIndex(),
                             values={name: getattr(co.training_panel, name).value() for name in (
                                 "epochs_spin", "batch_spin", "image_size_spin", "learning_rate_spin",
                                 "validation_spin", "test_fraction_spin", "seed_spin")},
                             choices={name: getattr(co.training_panel, name).currentIndex() for name in (
                                 "architecture_combo", "device_combo", "executor_combo", "local_lifecycle_combo")},
                             checks={name: getattr(co.training_panel, name).isChecked() for name in (
                                 "pretrained_checkbox", "augmentation_checkbox")})
        from application_test_lab.journeys.learning_catalog import _install_fixture_scope
        _install_fixture_scope(co, ex.output / "learning-story")
        co.activate(open_canvas_sample=False)
        yield ex.wait(lambda: not co._model_catalog_refresh.busy, "Отдельная область Learning готова", 30)

    def _create(self):
        from learning_data import DETECTION_TASK_REF
        from learning_workspace.dataset_wizard import DatasetSourceChoice, LearningDatasetWizard
        ex, co = self.ex, self.co
        call, lease = self._queue_modal(LearningDatasetWizard, "learningDatasetWizard",
            lambda: co._create_dataset(fixed_source=DatasetSourceChoice.CANVAS_AREA,
                                      defer_canvas_area_import=True))
        try:
            yield ex.wait(lambda: call.done or lease.dialog is not None,
                          "Мастер нового датасета открыт", 10)
            lease.check()
            wizard = lease.dialog
            if wizard is None:
                call.check()
                raise RuntimeError("Native dataset wizard did not open")
            self._host(wizard)
            yield from ex.presentation.click(wizard.goal_page.name_edit)
            from ..localized_replies import localized_film
            wizard.goal_page.name_edit.setText(("香蕉与人物 · 标注示例" if ex.parameters.get("narration_locale") == "zh-CN" else "Bananas and person · annotation example")
                if localized_film(ex) else QCoreApplication.translate("LearningDatasetWizard", "Бананы и человек · пример разметки"))
            task_button = wizard.goal_page.task_buttons[DETECTION_TASK_REF]
            yield from ex.presentation.click(task_button, position=lambda: _radio_click_position(task_button))
            if wizard.goal_page.task_ref != DETECTION_TASK_REF:
                raise RuntimeError("Native wizard did not select detection")
            yield from ex.presentation.click(wizard.button(QWizard.WizardButton.NextButton))
            for name in self.expected:
                yield from ex.presentation.click(wizard.classes_page.class_name_edit)
                wizard.classes_page.class_name_edit.setText(name)
                yield from ex.presentation.click(wizard.classes_page.add_button)
            yield from click_widget(ex.presentation, wizard.button(QWizard.WizardButton.FinishButton),
                                    move=ex.presentation.point, before_release=lambda: self._host(ex.selector))
            yield ex.wait(lambda: call.done, "Learning создал датасет", 15)
            call.check()
            if not call.result or co.current_store is None:
                raise RuntimeError("Dataset creation was cancelled or failed")
            if co.current_store.summary().task_ref != DETECTION_TASK_REF:
                raise RuntimeError("Native wizard did not create a detection draft")
        finally:
            self._host(ex.selector)
            lease.close()

    def _import(self, identity, class_name):
        from learning_data import DETECTION_TASK_REF
        ex, co = self.ex, self.co
        if co.current_store.summary().task_ref != DETECTION_TASK_REF:
            raise RuntimeError("Canvas annotation handoff requires the owned detection draft")
        class_id = next(item.class_id for item in co.current_store.list_classes() if item.name == class_name)
        # The current owner resolves the already selected class without a
        # popup. Choose it through the actual detection panel for every region.
        co.activate(open_canvas_sample=False)
        panel = co.detection_panel
        button = next((panel.classes_layout.itemAt(index).widget()
                       for index in range(panel.classes_layout.count())
                       if panel.classes_layout.itemAt(index).widget() is not None
                       and panel.classes_layout.itemAt(index).widget().property("class_id") == class_id), None)
        if not isinstance(button, QAbstractButton):
            raise RuntimeError("Recorded class is absent in the native detection panel")
        yield from ex.presentation.click(button)
        from learning_workspace.workflows.dataset_target import selected_class_id
        if selected_class_id(co) != class_id:
            raise RuntimeError("Native detection panel did not select the recorded class")
        call = self._queue(lambda: co.import_frame(identity))
        yield ex.wait(lambda: call.done, "Область добавлена владельцем Learning", 15)
        call.check()
        if not call.result:
            raise RuntimeError("Native Canvas import was cancelled")
        intent = co.canvas_dataset_receipts.intent_for(identity)
        if intent is None or intent.class_id != class_id or intent.dataset_id != co.current_store.draft_id:
            raise RuntimeError("Native Canvas import did not freeze the recorded class and dataset")

    def dataset(self):
        if self.expected is None:
            raise RuntimeError("Correct the reopened Canvas before dataset handoff")
        ex = self.ex
        yield from self._prepare_scope()
        yield from self._create()
        self.source = ex.canvas.image_source
        ex.selector.fit_image_action.trigger()
        yield ex.settle(ex.presentation.timing.feedback)
        for row in self.document["regions"]:
            yield from self._point_canvas(ex.canvas.elements_map[row["id"]].geometry_v1.bounds.center)
            yield from self._import(row["id"], row["class_label"])
        self.store = self.co.current_store
        sample, boxes, source_readback = verify_detection_copy(self.store, self.co._artifacts, self.source, self.expected)
        self.sample = sample
        panel = self.co.detection_panel
        self.co.activate(open_canvas_sample=False)
        index = panel.model.ensure_sample_loaded(sample.sample_id)
        if not index.isValid():
            raise RuntimeError("Imported photograph is absent in native dataset view")
        panel.sample_view.scrollTo(index)
        yield from ex.presentation.click(panel.sample_view.viewport(),
                                        position=lambda: panel.sample_view.visualRect(index).center())
        yield from ex.presentation.click(panel.open_on_canvas_button)
        from application_test_lab.guided_tour.recording import image_digest
        yield ex.wait(lambda: self.co.detection_canvas.current_sample_id == sample.sample_id,
                      "Изображение датасета открыто на Canvas", 15)
        if (ex.canvas.image_source.source_ref != sample.artifact_ref
                or self.co.canvas_adapter.current_sample_id != sample.sample_id
                or image_digest(ex.canvas.image_source.image) != image_digest(self.source.image)):
            raise RuntimeError("Dataset view lost the original photograph pixels")
        if panel.object_list.count() != len(self.expected):
            raise RuntimeError("Native dataset panel does not show both annotations")
        ex.selector.fit_image_action.trigger()
        yield from ex.presentation.point(panel.object_list)
        yield ex.settle(ex.presentation.timing.result_hold)
        yield ex.wait(lambda: not self.co._model_catalog_refresh.busy, "Каталог датасета обновлён", 30)
        receipt = dict(owner="Learning.import_frame", draft_id=self.store.draft_id,
                       database=str(self.store.database_path), sample_id=sample.sample_id,
                       sample_count=1, object_count=len(boxes), classes=list(boxes),
                       geometry_readback=boxes, original_pixels_verified=True,
                       source_readback=source_readback,
                       review_state=sample.state.review_state.value,
                       screenshot=ex.screenshot("annotation-dataset"), frozen_version=False)
        ex.final_evidence["annotation_dataset"] = receipt
        return receipt

    def training(self):
        if not hasattr(self, "sample"):
            raise RuntimeError("Show the owned dataset before training settings")
        ex, co = self.ex, self.co
        co._set_display_mode("advanced", persist=False)
        panel = co.training_panel
        panel.workspace_tabs.setCurrentWidget(panel.setup_scroll)
        yield from ex.presentation.point(panel.architecture_combo, allow_disabled=True)
        yield from ex.presentation.point(panel.epochs_spin, allow_disabled=True)
        yield from ex.presentation.point(panel.architecture_combo, allow_disabled=True)
        yield ex.settle(ex.presentation.timing.result_hold)
        receipt = dict(owner="Learning.training_panel", task_ref=self.store.summary().task_ref,
                       architecture=panel.architecture_combo.currentData(), epochs=panel.epochs_spin.value(),
                       runtime_ready=panel.runtime_dependencies_ready,
                       start_enabled=panel.start_button.isEnabled(), start_tooltip=panel.start_button.toolTip(),
                       next_step=panel.next_step_title_label.text(), training_started=False,
                       model_downloads=0, frozen_version=False,
                       screenshot=ex.screenshot("annotation-training"))
        ex.final_evidence["annotation_training"] = receipt
        return receipt

    def close(self):
        if self.closed:
            return
        if self.busy():
            raise RuntimeError("Native Learning owner/catalog must settle before restoration")
        self.closed = True
        self._host(self.ex.selector)
        for call in self.calls:
            call.close()
        for lease in self.dialog_leases:
            lease.close()
        for widget in reversed(self.transients):
            if isValid(widget) and widget.isVisible():
                widget.close()
        release_presented_input(self.mouse_receipt)
        self.mouse_receipt = None
        if self.original is None:
            return
        co = self.co
        if co._job_controller.is_running or co._training_data_locked():
            raise RuntimeError("Learning started an unexpected operation; restoration refused")
        co.deactivate()
        co._model_catalog_refresh.invalidate()
        from application_test_lab.journeys.learning_catalog import _install_fixture_scope
        _install_fixture_scope(co, self.original["override"])
        co._refresh_dataset_choices(preferred_path=self.original["dataset"], open_canvas_sample=False)
        co._set_display_mode(self.original["mode"], persist=False)
        for name, value in self.original["values"].items():
            getattr(co.training_panel, name).setValue(value)
        for name, value in self.original["choices"].items():
            getattr(co.training_panel, name).setCurrentIndex(value)
        for name, value in self.original["checks"].items():
            getattr(co.training_panel, name).setChecked(value)
        co.training_panel.workspace_tabs.setCurrentIndex(self.original["page"])
        if self.original["active"]:
            co.activate(open_canvas_sample=False)
        self.ex.selector.capture_tabs.setCurrentIndex(self.original["tab"])
        self.ex.final_evidence["learning_story_scope_restored"] = co._workspace_root_override == self.original["override"]
