"""Additional lessons and temporary demonstrations in the managed application."""
from application_test_lab.selector_readiness import selector_ready
from copy import deepcopy

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from .cv_practice_scenario import CVEdgesPracticeExecution


class CVPracticeCurriculumExecution(CVEdgesPracticeExecution):
    def __init__(self, context, parent=None):
        super().__init__(context, parent)
        self.image_id = "practice-curriculum"

    def _workflow(self):
        from screen_selector.cv.practice.catalog import EXERCISES
        from screen_selector.cv.practice.progress import PracticeProgressStore
        from screen_selector.cv.practice.state import PracticeState
        from screen_selector.cv.demo_images import get_demo_image
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD
        from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
        from vision.cv_algorithms.frame_operations import hsv_mask, adaptive_threshold

        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.show()
        self.panel = panel = self.selector.cv_panel_widget
        canvas = self.selector.canvas_controller
        yield self._wait(lambda: selector_ready(self.selector),
                         "Selector did not finish startup", 45)
        capture = self.selector.screen_capture_widget.controller
        if capture.model.get_frame_count():
            self._start_fresh_project()
            yield self._wait(
                lambda: selector_ready(self.selector)
                and capture.model.get_frame_count() == 0
                and canvas.image_source is None,
                "New Project did not clear the previous Capture timeline", 45,
            )
        settings = self.selector.settings_manager
        old_voice = settings.get_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY)
        self._restore.append(lambda: settings.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, old_voice))
        settings.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, False)
        panel.auto_recalculate_result_chk.setChecked(False)
        panel.auto_apply_future_chk.setChecked(False)
        panel.apply_to_full_image_chk.setChecked(False)
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        panel.practice_entry_btn.click()
        self.session = session = panel.cv_practice
        card = session.card
        for exercise in EXERCISES:
            self._choose(card.lesson_box, exercise.guide_id)
            yield self._settle()
            before = self._main_snapshot()
            history = deepcopy(session.state)
            card.buttons["demo"].click()
            demo = session.demo
            if demo is None:
                raise RuntimeError("Demo entry did not open the temporary CV window")
            yield self._wait(lambda: demo.isVisible(), "Demonstration did not show")
            self._choose(demo.speed, 2.0)
            demo.reduced_motion.setChecked(False)
            demo.play.click()
            if exercise == EXERCISES[0]:
                demo.pause.click()
                step = demo.playback.index
                yield self._settle()
                if demo.playback.index != step or demo.playback.timer.isActive():
                    raise RuntimeError("Paused playback continued")
                demo.play.click()
                QTest.mouseClick(demo.panel.mode_box, Qt.MouseButton.LeftButton)
                demo.panel.mode_box.hidePopup()
                if demo.playback.state != "manual":
                    raise RuntimeError("Actual input did not take over playback")
                demo.resize(demo.width() - 80, demo.height() - 40)
                demo.play.click()
            yield self._wait(lambda: demo.playback.state in {"complete", "error"}, "Demo did not finish", 45)
            if demo.playback.state != "complete" or len(demo.playback.results) != 2:
                raise RuntimeError(demo.status.text())
            first, second = demo.playback.results
            if first.mask_digest == second.mask_digest:
                raise RuntimeError("Demonstration did not change actual mask pixels")
            if self._main_snapshot() != before or session.state != history:
                raise RuntimeError("Demonstration modified the main document, parameters or learning progress")
            path = self.output / f"demo-{exercise.method_id}.png"
            demo.grab().save(str(path))
            self.records.append(dict(case="demonstration", guide_id=exercise.guide_id,
                                     jobs=[first.job_id, second.job_id], screenshot=str(path), isolated=True))
            if exercise.method_id == "Color":
                yield from self._demo_presentation(demo)
            demo.close_button.click()
            yield self._wait(lambda: session.demo is None, "Demo did not close")

        for exercise in EXERCISES[1:]:
            self._choose(card.lesson_box, exercise.guide_id)
            for independent in (False, True):
                image_id = exercise.transfer_image if independent else exercise.training_image
                image = get_demo_image(image_id)
                card.buttons["example"].click()
                yield self._wait(lambda: session.pending_example is None
                                 and canvas.image_source.image.width() == image.width
                                 and canvas.image_source.image.height() == image.height, "Lesson image did not open")
                yield self._settle()
                before_elements = set(canvas.elements_map)
                self._draw_roi((image.width * .08, image.height * .08, image.width * .78, image.height * .78))
                yield self._wait(lambda: len(set(canvas.elements_map) - before_elements) == 1,
                                 "Ordinary ROI authoring did not create an element")
                yield self._settle()

                self._configure_processing_method(panel, exercise.method_id)
                panel.reset_btn.click()
                yield self._settle()
                variants = (dict(exercise.initial_params), dict(exercise.changed_params)) if not independent else (
                    dict(exercise.initial_params) | dict(exercise.changed_params),)
                for params in variants:
                    for key, value in params.items():
                        panel.method_params_editor.parameter_widget(key).setValue(value)
                    yield self._settle()
                    panel.apply_now_btn.click()
                    yield self._wait(lambda: panel.current_result_receipt() is not None,
                                     "CV did not publish a current lesson result")
                    yield self._settle()
                    snapshot = panel.context_ports.input.capture_selected_roi(panel)
                    algorithm = hsv_mask if exercise.method_id == "Color" else adaptive_threshold
                    np.testing.assert_array_equal(panel.last_mask, algorithm(
                        snapshot.image, panel.method_params_editor.get_params())["mask"])
                yield self._wait(lambda: session.scroll.horizontalScrollBar().maximum() == 0,
                                 "Wide lesson masks made the card scroll horizontally", 10)
                if not independent and card.step != "review":
                    raise RuntimeError(f"Lesson did not reach comparison review: {card.step}")
                card.boundary.setChecked(True)
                card.noise.setChecked(True)
                card.buttons["finish" if independent else "review"].click()
                expected = "attempt_done" if independent else "complete"
                if card.step != expected or session.state.transferred:
                    raise RuntimeError(f"Lesson assessment is incorrect: {card.step}")
                self.records.append(dict(case="independent" if independent else "guided",
                                         guide_id=exercise.guide_id, screenshot=self._screenshot(
                                             f"{exercise.method_id}-{expected}")))
                if not independent:
                    card.buttons["practice"].click()
                    if not card.buttons["demo"].isHidden() or card.lesson_box.isEnabled():
                        raise RuntimeError("Independent attempt exposed teaching aids")
            restored = PracticeState(exercise=exercise)
            PracticeProgressStore(exercise=exercise).restore(restored)
            if restored.last_attempt["rubric"] != list(exercise.rubric) or restored.satisfied_now:
                raise RuntimeError("Lesson progress did not retain its rubric separately")
        self.final_evidence = dict(demonstrations=3, demonstration_jobs=6, manual_lesson_jobs=6,
                                   new_lessons=2, self_assessed_attempts=2,
                                   isolation=True, pause_and_manual_takeover=True,
                                   separate_history=True)

    def _main_snapshot(self):
        canvas = self.selector.canvas_controller
        return (self.panel.method_params_editor.get_params(), canvas.source_revision,
                tuple(canvas.elements_map), self.panel.current_result_receipt(),
                self.selector.project_undo_service.stack.index(),
                deepcopy(self.selector.settings_manager.get_all_settings()))

    def _demo_presentation(self, demo):
        from i18n.translation_manager import get_translation_manager
        manager = get_translation_manager()
        original_language = manager.get_current_language()
        main = self.context.application.main_window
        index = next(i for i, spec in enumerate(main._page_specs) if spec["attr"] == "settings_tab")
        main._ensure_page_widget(index)
        theme = main.settings_tab.theme_combo
        original_theme = theme.currentIndex()
        self._restore.extend((lambda: theme.setCurrentIndex(original_theme),
                              lambda: manager.change_language(original_language, persist=False)))
        job = demo.panel.current_result_receipt().job_id
        demo.resize(960, 700)
        for locale, theme_index in (("en_US", 1), ("zh_CN", 1), ("ru_RU", 2)):
            manager.change_language(locale, persist=False)
            theme.setCurrentIndex(theme_index)
            yield self._wait(lambda: demo.scroll.horizontalScrollBar().maximum() == 0
                             and all(button.width() >= button.minimumSizeHint().width()
                                     for button in (demo.play, demo.pause, demo.stop, demo.close_button)),
                             "Demo controls overflowed after language/theme change", 10)
            if demo.panel.current_result_receipt().job_id != job:
                raise RuntimeError("Demo language/theme switch changed its current result")
            path = self.output / f"demo-{locale}-{theme_index}.png"
            demo.grab().save(str(path))
            self.records.append(dict(case="demo-presentation", locale=locale, theme=theme_index,
                                     screenshot=str(path)))
        theme.setCurrentIndex(original_theme)
        manager.change_language(original_language, persist=False)
