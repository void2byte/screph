"""One session owner observing Selector/CV; it never authors ROI or parameters."""
from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Qt
from PySide6.QtWidgets import QAbstractButton, QComboBox, QDockWidget, QScrollArea, QFrame

from screen_selector.cv.demo_images import get_demo_image, resolve_demo_image
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_mode_key, get_current_algo_ui_mode
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService
from screen_selector.cv.utils.roi import numpy_mask_to_qimage
from .card import PracticeCard, PracticeDock
from .content import step_content, lesson_explanation
from .catalog import EXERCISE, get_exercise
from .presentation import TargetHighlight
from .state import Observation, PracticeState
from .progress import PracticeProgressStore

logger = logging.getLogger(__name__)


class PracticeSession(QObject):
    def __init__(self, panel, guide_id=EXERCISE.guide_id):
        super().__init__(panel)
        self.panel = panel
        self.window = panel.mw
        self.exercise = get_exercise(guide_id)
        self.state = PracticeState(exercise=self.exercise)
        self.progress_store = PracticeProgressStore(exercise=self.exercise)
        self.progress_store.restore(self.state)
        self.progress_error = False
        self.active = False
        self.connections = []
        self.dock = PracticeDock(self.window)
        self.scroll = QScrollArea(self.dock)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.card = PracticeCard(self.scroll)
        self.card.exercise = self.exercise
        self.card.retranslate_ui()
        self.card.reduced_motion.setChecked(self.progress_store.saved["reduced_motion"])
        self.card.reduced_motion.toggled.connect(self._persist_progress)
        self.scroll.setWidget(self.card)
        self.dock.setWidget(self.scroll)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.window.tabifyDockWidget(self.window.info_dock, self.dock)
        self.dock.closed.connect(self.close)
        panel.destroyed.connect(self.dock.deleteLater)
        self.dock.hide()
        self.card.hide()
        self.card.action.connect(self.act)
        self.card.lesson_selected.connect(self.select_lesson)
        self.card.language_changed.connect(self.refresh)
        self.highlight = TargetHighlight(self)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh)
        self.before_image = None
        self.after_image = None
        self.before_job = ""
        self.display_job = ""
        self.pending_example = None
        self._source_notice = False
        self.import_error = ""
        self.demo = None
        # Reuse the real task identity without enabling the experimental catalog UI.
        self.task = TaskCatalogService(build_builtin_task_catalog()).registry.task(self.exercise.task_id)

    def select_lesson(self, guide_id):
        exercise = get_exercise(guide_id)
        if exercise == self.exercise:
            return
        self.close()
        self.exercise = exercise
        self.state = PracticeState(exercise=exercise)
        self.progress_store = PracticeProgressStore(exercise=exercise)
        self.progress_store.restore(self.state)
        self.progress_error = False
        self.card.exercise = exercise
        self.card.reduced_motion.setChecked(self.progress_store.saved["reduced_motion"])
        self.card.retranslate_ui()
        self.task = TaskCatalogService(build_builtin_task_catalog()).registry.task(exercise.task_id)
        self.open()

    def _connect(self, signal, slot=None):
        slot = slot or self.schedule_refresh
        signal.connect(slot)
        self.connections.append((signal, slot))

    def open(self):
        if self.active:
            self.dock.show()
            self.dock.raise_()
            self.card.show()
            self._reveal(self.card)
            return
        self.active = True
        self.state.independent = False
        self.state.bind(self.observe())
        self.before_image = None
        self.after_image = None
        self.before_job = self.display_job = ""
        self.import_error = ""
        self._source_notice = False
        self.card.clear_review()
        self.card.explanation.hide()
        canvas = self.window.canvas_controller
        for signal in (
            canvas.selection_subject_changed, canvas.source_image_changed,
            canvas.elements_changed_signal, canvas.project_data_loaded,
            canvas.element_geometry_edit_pending, canvas.element_geometry_committed,
            self.panel.method_params_editor.params_changed,
            self.panel.mode_box.currentIndexChanged, self.panel.single_method_box.currentIndexChanged,
            self.panel.apply_to_full_image_chk.toggled,
            self.panel.context_ports.jobs.completed,
            self.panel.roi_source_router.input_changed,
        ):
            self._connect(signal)
        source = self.window.screen_capture_widget.controller.source_controller
        for signal in (source.source_loaded, source.external_frame_ready):
            self._connect(signal)
        self._connect(source.media_import_state_changed, self._import_state_changed)
        self._connect(source.error_occurred, self._example_failed)
        self.card.show()
        self.dock.show()
        self.dock.raise_()
        self.refresh()
        self._reveal(self.card)

    def close(self):
        if self.demo is not None:
            self.demo.close()
            self.demo = None
        if self.active and self.state.independent:
            self.state.last_attempt = dict(attempt_id=self.state.attempt_id,
                                           assessment="interrupted", assisted=self.state.assisted)
            self.state.independent = False
        if self.active:
            self._persist_progress()
        self.active = False
        self.refresh_timer.stop()
        self.highlight.clear()
        self.card.gesture.hide()
        self.card.hide()
        self.dock.hide()
        self.pending_example = None
        for signal, slot in self.connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self.connections.clear()

    def schedule_refresh(self, *_args):
        if self.active:
            self.refresh_timer.start(0)

    def observe(self):
        panel = self.panel
        canvas = self.window.canvas_controller
        source = canvas.image_source
        token = panel.current_selection_context_token()
        source_key = ()
        if source is not None and not source.image.isNull():
            source_key = (token.project_ref, token.source_ref, token.source_revision, token.frame_ref)
        descriptor = panel.roi_source_router.descriptor
        roi_ready = bool(source_key and token.element_id
                         and token.element_id == panel.active_cv_roi_element_id() and descriptor.available)
        method_ready = bool(get_current_algo_ui_mode(panel) == "single_method"
                            and get_current_algo_mode_key(panel) == self.exercise.method_id
                            and not panel.apply_to_full_image_chk.isChecked())
        return Observation(source_key, token.stable_key, roi_ready, method_ready,
                           panel.current_result_receipt(),
                           panel.single_method_box.findData(self.exercise.method_id, MODE_KEY_ROLE) >= 0)

    def refresh(self):
        if not self.active:
            return
        observation = self.observe()
        source = self.window.screen_capture_widget.controller.source_controller
        if self.pending_example and not source.is_media_update_pending:
            demo, _previous_source = self.pending_example
            image = self.window.canvas_controller.image_source
            if (image is not None
                    and (image.image.width(), image.image.height()) == (demo.width, demo.height)):
                self.pending_example = None
                if not self.state.independent:
                    self.state.bind(observation)
                self._source_notice = True
        step = self.state.evaluate(observation)
        self._persist_progress()
        result = observation.result
        job = result.job_id if result else ""
        if job != self.display_job:
            self.card.clear_review()
            self.display_job = job
            self.after_image = (numpy_mask_to_qimage(self.panel.last_mask).scaled(
                320, 240, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                if result else None)
        baseline = self.state.baseline
        if baseline is None:
            self.before_image = None
            self.before_job = ""
        if baseline and baseline.job_id != self.before_job and result == baseline:
            self.before_job = baseline.job_id
            self.before_image = self.after_image
        after = self.after_image
        self.card.set_images(self.before_image, after)
        self.card.render(step, has_comparison=self.before_image is not None and after is not None)
        self._render_history()
        self.card.buttons["example"].setEnabled(self.pending_example is None and not source.is_media_update_pending)
        self.card.lesson_box.setEnabled(not self.state.independent and self.pending_example is None)
        if self.import_error:
            self.card.status.setText(QCoreApplication.translate(
                "CVEdgesPractice", "Не удалось открыть учебный кадр: {error}").format(error=self.import_error))
        elif self.state.independent:
            self.card.status.clear()
        elif baseline and result:
            self.card.status.setText(QCoreApplication.translate(
                "CVPractice", "Белых пикселей маски: сначала {before}, сейчас {after}. Это мера изменения, а не оценка качества.").format(
                    before=baseline.edge_pixels, after=result.edge_pixels))
        elif self.pending_example:
            self.card.status.setText(QCoreApplication.translate("CVEdgesPractice", "Учебное изображение открывается…"))
        elif self._source_notice:
            self.card.status.setText(QCoreApplication.translate("CVEdgesPractice", "Учебный кадр открыт в текущем проекте. Закрытие помощи сохраняет сделанные вами изменения."))
        else:
            self.card.status.clear()

    def act(self, action):
        if not self.active:
            return
        observation = self.observe()
        if action == "close":
            self.close()
            return
        if action == "example":
            self._open_example()
            return
        if action == "demo" and not self.state.independent:
            from .demonstration import PracticeDemonstration
            if self.demo is None:
                try:
                    self.demo = PracticeDemonstration(self.window, self.exercise,
                                                      reduced_motion=self.card.reduced_motion.isChecked())
                    from screph_character.demos.native_practice import NativePracticeCharacter
                    self.demo.character_companion = NativePracticeCharacter(
                        self.demo, settings_manager=self.window.settings_manager)
                    self.demo.finished.connect(self._demo_closed)
                except (ValueError, OSError, RuntimeError):
                    logger.exception("Cannot open CV demonstration")
                    self.card.status.setText(QCoreApplication.translate("CVPractice", "Не удалось открыть демонстрацию. Проверьте доступность встроенного изображения."))
                    return
            self.demo.show()
            self.demo.raise_()
            self.demo.activateWindow()
            return
        if action == "rebind":
            self.state.bind(observation)
        elif action == "where":
            self.highlight.clear()
            target = self._target()
            if target is not None:
                self._reveal(target)
                self.highlight.show(self._target, reduced_motion=self.card.reduced_motion.isChecked())
        elif action == "why":
            method = get_method(
                self.exercise.method_id,
                cv_mode=cv_app_mode_for_panel(self.panel, context="CVPractice"),
            )
            explanation = "\n".join([lesson_explanation(self.exercise)] + [
                p.help for p in method.get_params_schema(self.panel)
                if p.name in self.exercise.comparison_keys and p.help])
            self.card.explanation.setText(explanation)
            self.card.explanation.setVisible(self.card.explanation.isHidden())
        elif action == "gesture":
            self.card.gesture.play(reduced_motion=self.card.reduced_motion.isChecked())
        elif action == "pause":
            self.card.gesture.pause()
        elif action == "review" and self.card.boundary.isChecked() and self.card.noise.isChecked():
            self.state.review(observation)
        elif action == "practice":
            if self.demo is not None:
                self.demo.close()
            self.state.start_independent(observation)
            self.highlight.clear()
            self.card.clear_review()
        elif action == "resume":
            self.state.assisted = True
            self.state.last_attempt = dict(attempt_id=self.state.attempt_id, assessment="requested_help", assisted=True)
            self.state.independent = False
            self.state.bind(observation)
        elif action == "forget":
            self.state.seen.clear()
            self.state.last_attempt = None
            self._persist_progress()
            self._render_history()
            return
        elif action == "finish" and self.card.boundary.isChecked() and self.card.noise.isChecked():
            if self.state.finish_independent(observation):
                self.refresh()
                return
            self.card.status.setText(QCoreApplication.translate(
                "CVPractice", "Для завершения нужен новый кадр, выбранная область и актуальный результат {method}. Проверьте настройки и пересчитайте.").format(method=self.exercise.method_id))
            return
        self.refresh()

    def _demo_closed(self, *_args):
        self.demo = None

    def _persist_progress(self, *_args):
        from settings_core.stores import SettingsStoreError
        from settings_modules.settings_fallback_notifier import report_settings_default_fallback
        try:
            self.progress_store.save(self.state, reduced_motion=self.card.reduced_motion.isChecked())
        except (OSError, SettingsStoreError) as exc:
            if not self.progress_error:
                report_settings_default_fallback(
                    key="cv.practice.save", message=QCoreApplication.translate(
                        "CVEdgesPractice", "Не удалось сохранить историю упражнения."),
                    details=str(exc))
            self.progress_error = True
        else:
            self.progress_error = False
        self._render_history()

    def _render_history(self):
        if self.progress_error:
            text = QCoreApplication.translate("CVEdgesPractice", "История не сохранена. Упражнение можно продолжить в этом окне.")
        elif self.state.last_attempt:
            assessment = self.state.last_attempt["assessment"]
            text = {
                "self_report": QCoreApplication.translate("CVEdgesPractice", "Последняя попытка завершена по вашей самооценке. Перенос навыка ещё не проверен."),
                "requested_help": QCoreApplication.translate("CVEdgesPractice", "В последней попытке вы вернулись к подсказкам."),
                "interrupted": QCoreApplication.translate("CVEdgesPractice", "Последняя самостоятельная попытка прервана."),
            }[assessment]
        elif self.state.seen:
            text = QCoreApplication.translate("CVEdgesPractice", "История знакомства сохранена. Условия текущей работы проверяются заново.")
        else:
            text = ""
        self.card.history.setText(text)
        self.card.history.setVisible(bool(text) and not self.state.independent)
        self.card.buttons["forget"].setVisible(bool(self.state.seen or self.state.last_attempt)
                                                and not self.state.independent)

    def _open_example(self):
        capture = self.window.screen_capture_widget.controller
        source = capture.source_controller
        # Opening external media can replace a captured timeline. Never do that
        # as a side effect of a lesson entry; leave the normal New/Open flow intact.
        frames = source.frame_manager
        if (source.is_recording or source.is_paused or source.is_stream_active or source.is_media_update_pending
                or (frames.get_frame_count() and not frames.has_external_source())):
            self.card.status.setText(QCoreApplication.translate(
                "CVEdgesPractice", "Сначала завершите запись. Если на таймлайне есть записанные кадры, сохраните работу и создайте новый проект штатной командой, затем откройте пример."))
            return
        image_id = self.exercise.transfer_image if self.state.independent else self.exercise.training_image
        try:
            self.import_error = ""
            demo = get_demo_image(image_id)
            path = resolve_demo_image(image_id)
            self.pending_example = (demo, self.observe().source_key)
            if not source.open_media_sources([str(path)]):
                self.pending_example = None
                raise RuntimeError("Capture rejected the bundled example")
        except (ValueError, OSError, RuntimeError) as exc:
            self.pending_example = None
            logger.warning("Cannot open CV practice fixture", exc_info=True)
            self.card.status.setText(QCoreApplication.translate(
                "CVEdgesPractice", "Не удалось открыть учебный кадр: {error}").format(error=exc))
            return
        self.refresh()

    def _example_failed(self, message):
        if self.pending_example is not None:
            self.pending_example = None
            self.import_error = str(message)
            self.refresh()

    def _import_state_changed(self, payload):
        if self.pending_example and payload.get("state") in {"cancelled", "failed"}:
            self.pending_example = None
            self.import_error = str(payload.get("error") or payload.get("message") or "")
        self.schedule_refresh()

    def _target(self):
        key = step_content(self.exercise)[self.card.step][2]
        if key == "rectangle":
            intent = self.window.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
            if intent is not None and intent.currentData() != "element":
                return intent
            return self.window.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
        if key == "canvas":
            return self.window.active_canvas_view
        if key == "method":
            if self.panel.apply_to_full_image_chk.isChecked():
                return self.panel.apply_to_full_image_chk
            return self.panel.single_method_box
        if key == "threshold":
            parameter = "s_min" if self.exercise.method_id == "Color" else self.exercise.comparison_keys[0]
            return self.panel.method_params_editor.parameter_widget(parameter)
        if key == "calculate":
            return self.panel.apply_now_btn
        if key == "preview":
            return self.panel.preview
        return None

    @staticmethod
    def _reveal(target):
        ancestor = target.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, QDockWidget):
                ancestor.show()
                ancestor.raise_()
            if isinstance(ancestor, QScrollArea):
                ancestor.ensureWidgetVisible(target, 12, 12)
            ancestor = ancestor.parentWidget()
