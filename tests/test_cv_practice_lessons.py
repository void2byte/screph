"""Per-lesson evidence, isolated real calculations, and interruption semantics."""
from dataclasses import replace
import json

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from screen_selector.cv.practice.catalog import EXERCISES
from screen_selector.cv.practice.demonstration import PracticeDemonstration
from screen_selector.cv.practice.demonstration import narration_texts
from screen_selector.cv.practice.progress import PracticeProgressStore
from screen_selector.cv.practice.state import PracticeState
from ui_common.demo_timing import DemoTiming
from tests.test_cv_edges_practice import observation, receipt


def make_demo(qtbot, exercise, **kwargs):
    # The dialog deletes itself on close. Register its host, not the disposed dialog.
    host = QWidget()
    qtbot.addWidget(host)
    demo = PracticeDemonstration(host, exercise, **kwargs)
    demo._test_host = host  # qtbot keeps only a weak reference to registered widgets.
    return demo


class DelayedNarration(QObject):
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.busy = False
        self.error = ""
        self.texts = []
        self.paused = self.resumed = self.stopped = False

    def play(self, text):
        self.busy = True
        self.texts.append(text)

    def pause(self):
        self.paused = True

    def resume(self):
        self.resumed = True

    def stop(self):
        self.stopped = True
        self.busy = False


class FailingNarration(DelayedNarration):
    def play(self, text):
        super().play(text)
        raise OSError("missing audio file")


@pytest.mark.parametrize("exercise", EXERCISES, ids=lambda item: item.method_id)
def test_lesson_requires_its_own_method_parameter_and_changed_pixels(exercise, tmp_path):
    state = PracticeState(exercise=exercise)
    first = receipt(method_id=exercise.method_id, params_json=json.dumps(dict(exercise.initial_params)))
    assert state.evaluate(observation(first)) == "compare"
    wrong = replace(first, job_id="wrong", method_id="another", mask_digest="different")
    assert state.evaluate(observation(wrong)) == "calculate"
    unchanged = replace(first, job_id="second", params_json=json.dumps(dict(exercise.changed_params)))
    assert state.evaluate(observation(unchanged)) == "compare"
    changed = replace(unchanged, mask_digest="different")
    assert state.review(observation(changed))
    assert state.start_independent(observation(changed))
    assert not state.finish_independent(observation(changed))
    new = observation(replace(changed, job_id="transfer", context_key="new-roi"),
                      source_key=("new-image",), context_key="new-roi")
    assert state.finish_independent(new)
    assert state.last_attempt["rubric"] == exercise.rubric
    assert not state.transferred
    path = tmp_path / "lesson.json"
    PracticeProgressStore(path, exercise=exercise).save(state, reduced_motion=True)
    restored = PracticeState(exercise=exercise)
    PracticeProgressStore(path, exercise=exercise).restore(restored)
    assert restored.last_attempt["rubric"] == list(exercise.rubric)
    assert not restored.satisfied_now and restored.baseline is None
    other = next(item for item in EXERCISES if item != exercise)
    with pytest.raises(ValueError, match="another exercise"):
        PracticeProgressStore(path, exercise=exercise).restore(PracticeState(exercise=other))


@pytest.mark.parametrize("exercise", EXERCISES, ids=lambda item: item.method_id)
def test_demonstration_uses_real_owner_results_and_local_ports(qtbot, exercise):
    from screen_selector.cv.panel.context_ports import LocalCVPanelSettingsPort, LocalCVPanelStatePort
    from screen_selector.cv.demo_images import load_demo_image_bgr
    from vision.cv_algorithms.frame_operations import canny, hsv_mask, adaptive_threshold

    demo = make_demo(qtbot, exercise)
    demo.show()
    assert isinstance(demo.panel.context_ports.settings, LocalCVPanelSettingsPort)
    assert isinstance(demo.panel.context_ports.state, LocalCVPanelStatePort)
    fast = DemoTiming.for_pace().with_overrides(
        reason="Keep real CV calculation check focused on result ownership",
        pointer_move=0.01, pointer_min_move=0.001, before_click=0.001,
        click_hold=0.001, click_pulse=0.001, feedback=0.001,
        key_hold=0.001, key_feedback=0.001)
    demo.playback._timing = lambda: fast
    demo.play.click()
    qtbot.waitUntil(lambda: demo.playback.state in {"complete", "error"}, timeout=20_000)
    assert demo.playback.state == "complete", demo.status.text()
    assert len(demo.playback.results) == 2
    first, second = demo.playback.results
    assert first.job_id != second.job_id and first.mask_digest != second.mask_digest
    assert first.owner_id == second.owner_id == demo.panel.execution_context.owner_id
    algorithm = {"Edges": canny, "Color": hsv_mask, "AdaptiveThreshold": adaptive_threshold}[exercise.method_id]
    expected = algorithm(load_demo_image_bgr(exercise.training_image), demo.panel.method_params_editor.get_params())["mask"]
    np.testing.assert_array_equal(demo.panel.last_mask, expected)
    assert not demo.before.image.isNull() and not demo.after.image.isNull()
    demo.close()
    assert demo.playback.state == "closed" and demo.panel._cv_shutdown
    assert not demo.cursor.timer.isActive() and not demo.playback.timer.isActive()


def test_pause_input_takeover_repeat_and_close(qtbot):
    demo = make_demo(qtbot, EXERCISES[1], reduced_motion=False)
    demo.show()
    demo.play.click()
    demo.pause.click()
    assert demo.playback.state == "paused" and not demo.playback.timer.isActive()
    index = demo.playback.index
    demo.play.click()
    assert demo.playback.state == "running" and demo.playback.index == index
    qtbot.mouseClick(demo.panel.mode_box, Qt.MouseButton.LeftButton)
    assert demo.playback.state == "manual" and not demo.cursor.timer.isActive()
    demo.panel.mode_box.hidePopup()
    # A late completion cannot advance a stopped generation.
    demo.playback._completed(object(), object(), object())
    assert demo.playback.state == "manual" and demo.playback.index == index
    demo.play.click()
    assert demo.playback.state == "running" and demo.playback.index == 0
    demo.close()
    assert demo.playback.state == "closed"
    assert not demo.playback.deadline.isActive()


def test_demonstration_ignores_foreign_event_wrapper(qtbot):
    from PySide6.QtGui import QStandardItem

    class ForeignItem(QStandardItem):
        def type(self):
            raise AssertionError("Foreign wrapper must not be dereferenced")

    demo = make_demo(qtbot, EXERCISES[0])
    try:
        assert demo.eventFilter(demo.panel, ForeignItem()) is False
        assert demo.eventFilter(ForeignItem(), QEvent(QEvent.Type.MouseButtonPress)) is False
        assert demo.playback.state == "idle"
    finally:
        demo.close()


def test_injected_narration_pauses_stops_and_ignores_late_completion(qtbot):
    demo = make_demo(qtbot, EXERCISES[0])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.show()
    demo.play.click()
    assert demo.playback.state == "narrating" and narrator.texts
    demo.play.click()
    assert len(narrator.texts) == 1
    demo.pause.click()
    assert demo.playback.state == "paused" and narrator.paused
    demo.play.click()
    assert demo.playback.state == "narrating" and narrator.resumed
    demo.stop.click()
    assert demo.playback.state == "stopped" and narrator.stopped
    narrator.finished.emit()
    assert demo.playback.state == "stopped" and not demo.playback.timer.isActive()
    demo.close()


def test_step_action_starts_during_narration_and_next_step_waits_for_it(qtbot):
    demo = make_demo(qtbot, EXERCISES[0])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.show()
    demo.play.click()
    assert demo.playback.state == "narrating" and len(narrator.texts) == 1

    # The standalone introduction is a full barrier.  Its completion starts
    # the first cursor/action and that step's narration together.
    narrator.busy = False
    narrator.finished.emit()
    assert demo.playback.state == "running"
    assert len(narrator.texts) == 2 and demo.playback.timer.isActive()

    # Finish the visible action before its clip.  It must not start another
    # action or a second clip until this clip reaches finished.
    demo.playback.timer.stop()
    demo.playback._execute()
    assert demo.playback.index == 0
    assert len(narrator.texts) == 2 and demo.playback._phase == "feedback"

    narrator.busy = False
    narrator.finished.emit()
    assert demo.playback.index == 0
    demo.playback.timer.stop()
    demo.playback._advance_phase()
    assert demo.playback.index == 1
    assert len(narrator.texts) == 3 and demo.playback.timer.isActive()
    demo.close()


def test_takeover_during_narration_stops_audio_and_blocks_late_steps(qtbot):
    demo = make_demo(qtbot, EXERCISES[0])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.show()
    demo.play.click()
    demo.playback.takeover()
    narrator.finished.emit()
    assert demo.playback.state == "manual" and narrator.stopped
    assert demo.playback.index == 0 and not demo.playback.timer.isActive()
    demo.close()


def test_pause_and_resume_preserve_finishing_narration_state(qtbot):
    demo = make_demo(qtbot, EXERCISES[0])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.playback.state = "finishing"
    narrator.busy = True
    demo._render()
    assert demo.pause.isEnabled()
    demo.pause.click()
    assert demo.playback.state == "paused" and narrator.paused
    demo.play.click()
    assert demo.playback.state == "finishing" and narrator.resumed
    demo.close()


def test_end_of_media_arriving_during_pause_resumes_the_deferred_continuation(qtbot):
    demo = make_demo(qtbot, EXERCISES[0])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.show()
    demo.play.click()
    demo.pause.click()
    narrator.busy = False
    narrator.finished.emit()
    assert demo.playback.state == "paused"

    demo.play.click()
    assert demo.playback.state == "running"
    # The finished introduction is consumed once on resume; the first step
    # has started its own narration and action instead of being lost forever.
    assert len(narrator.texts) == 2 and demo.playback.timer.isActive()
    demo.close()


def test_injected_narration_error_stops_before_the_first_playback_step(qtbot):
    demo = make_demo(qtbot, EXERCISES[1])
    narrator = DelayedNarration()
    demo.set_narration(narrator)
    demo.show()
    demo.play.click()
    narrator.error = "offline"
    narrator.finished.emit()
    assert demo.playback.state == "error" and demo.playback.index == 0
    demo.close()


def test_injected_narration_start_error_leaves_no_pending_playback_step(qtbot):
    demo = make_demo(qtbot, EXERCISES[2])
    demo.set_narration(FailingNarration())
    demo.show()
    demo.play.click()
    assert demo.playback.state == "error" and demo.playback.index == 0
    assert not demo.playback.timer.isActive()
    demo.close()


def test_narration_texts_cover_introduction_steps_and_completion_for_each_lesson():
    for exercise in EXERCISES:
        texts = narration_texts(exercise)
        steps = [("mode", None), ("method", None), ("defaults", None),
                 ("calculate", "first"), ("calculate", "repeat")]
        steps.extend(("parameter", pair) for pair in
                     (*exercise.initial_params, *exercise.changed_params))
        assert all(texts["step"](step).strip() for step in steps)
        assert texts["step"](("calculate", "first")) != texts["step"](("calculate", "repeat"))
        assert texts["introduction"] and texts["complete"]


def test_close_during_real_job_never_publishes_or_restarts(qtbot, monkeypatch):
    from threading import Event
    from screen_selector.cv.async_ops import integration
    original = integration.execute_cv_apply_request
    gate = Event()

    def delayed(*args):
        gate.wait(5)
        return original(*args)

    monkeypatch.setattr(integration, "execute_cv_apply_request", delayed)
    # This test exercises cancellation and publication, not the shutdown
    # decision itself. Answer the real close policy before it enters exec().
    from ui_common.application_shutdown import ApplicationShutdownBarrier
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation", lambda *_args: True)
    demo = make_demo(qtbot, EXERCISES[0])
    demo.show()
    fast = DemoTiming.for_pace().with_overrides(
        reason="Reach the real worker before testing close during execution",
        pointer_move=0.01, pointer_min_move=0.001, before_click=0.001,
        click_hold=0.001, click_pulse=0.001, feedback=0.001,
        key_hold=0.001, key_feedback=0.001)
    monkeypatch.setattr(demo.playback, "_timing", lambda: fast)
    demo.play.click()
    try:
        qtbot.waitUntil(lambda: demo.playback.pending is not None, timeout=10_000)
        ports = demo.panel.context_ports
        demo.close()
        assert demo.playback.state == "closed" and demo.playback.pending is None
        assert ports._closed and ports.result.last_result is None
    finally:
        gate.set()
    qtbot.waitUntil(lambda: not ports.jobs.is_running, timeout=10_000)
    assert ports.result.last_result is None


def test_wide_masks_fit_a_narrow_lesson_card(qtbot):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QScrollArea
    from screen_selector.cv.practice.card import PracticeCard
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    card = PracticeCard(scroll)
    card.exercise = EXERCISES[2]
    card.retranslate_ui()
    scroll.setWidget(card)
    scroll.resize(420, 620)
    image = QImage(448, 172, QImage.Format.Format_Grayscale8)
    image.fill(255)
    card.set_images(image, image)
    card.render("review", has_comparison=True)
    scroll.show()
    qtbot.waitUntil(lambda: card.isVisible() and scroll.horizontalScrollBar().maximum() == 0)
    assert card.before.width() < image.width() and card.after.width() < image.width()
