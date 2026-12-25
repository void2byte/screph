"""Bounded Test Lab adapter for the existing CV practice demonstrations."""

from __future__ import annotations

from time import monotonic
from PySide6.QtCore import QCoreApplication, QTimer
from shiboken6 import isValid

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.guided_tour.introduction import show_introduction
from application_test_lab.guided_tour.io_utils import write_json
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.demo_script_runtime import run_scene
from screen_selector.cv.practice.catalog import EXERCISES
from screen_selector.cv.practice.demonstration import PracticeDemonstration

from .agent_demo_presentation import DemoPresentation
from .base import LiveJourneyExecution


def _exercise(method_id: str):
    return next(item for item in EXERCISES if item.method_id == method_id)


def _native_speed(percent: int) -> float:
    return percent / 100


def _practice_completion_budget(playback):
    """The adapter waits for presentation phases; CV's own deadline is unchanged."""
    from ui_common.demo_timing import DemoTiming
    baseline = DemoTiming.for_pace("natural", speed_percent=round(playback.speed * 100),
                                   action_pause_percent=playback.action_pause_percent)
    timing = playback._timing()
    # Adaptive pointer travel can exceed the nominal duration. Allow the added
    # presentation time conservatively for every native step, without extending
    # its separate worker or narration watchdog.
    added = sum(max(0, getattr(timing, field) - getattr(baseline, field))
                for field in playback.timing_overrides)
    return 360 + len(playback.steps) * added * 3


def _link_playback_clock(ex, demo) -> None:
    """Keep the recorded active timeline aligned with native pause controls.

    The native owner deliberately knows nothing about Test Lab.  Its resume
    operation restarts a narrator, so resume the Test Lab clock *before*
    delegating to it; otherwise a resumed clip can be recorded against a
    frozen active timeline.
    """
    playback = demo.playback
    editor = getattr(ex, "demo_editor", None)
    if editor is not None and editor.enabled:
        editor.register_native_playback(playback)
        demo.destroyed.connect(lambda *_: editor.register_native_playback(None))

    def synchronize() -> None:
        if editor is not None and editor.enabled and editor._manual:
            if playback.state in {"running", "narrating", "finishing"}:
                playback.pause()
            ex.clock.pause()
            return
        if playback.state == "paused":
            ex.clock.pause()
        else:
            ex.clock.resume()

    def pause(_checked=False) -> None:
        if editor is not None and editor.enabled and editor.scene is not None:
            if not editor._user_paused:
                editor.invoke(editor.toggle_pause)
            return
        if playback.state in {"running", "narrating", "finishing"}:
            ex.clock.pause()
        playback.pause()

    def play(_checked=False) -> None:
        if editor is not None and editor.enabled and editor._user_paused:
            editor.invoke(editor.toggle_pause)
            return
        if playback.state == "paused":
            ex.clock.resume()
        # Preserve PracticeDemonstration._play: it resets the two preview
        # images before a new run and then delegates to playback.play().
        demo._play()

    demo.play.clicked.disconnect(demo._play)
    demo.pause.clicked.disconnect(playback.pause)
    demo.play.clicked.connect(play)
    demo.pause.clicked.connect(pause)
    playback.changed.connect(synchronize)
    # Retain Python slots for the lifetime of the dialog.
    demo._test_lab_playback_clock = (synchronize, pause, play)


def _practice_text_adapter(ex, demo, exercise):
    """Native playback keeps its phases; only its finite text inputs are replaced."""
    from application_test_lab.demo_authoring import scene_edit
    from application_test_lab.demo_timing import emit_timing
    from application_test_lab.narration import narrator
    from screen_selector.cv.practice.demonstration import narration_texts
    texts = narration_texts(exercise)
    whole = scene_edit(ex, "practice")
    edits = {index: scene_edit(ex, f"practice.step.{index}") for index in range(len(demo.playback.steps))}
    completion = scene_edit(ex, "practice.complete")
    from screph_character.demos.scripted_score import bind_native_scores
    demo._test_lab_speech_score = bind_native_scores(ex, demo.playback, edits, completion)
    def speech_step(item):
        edit = edits.get(demo.playback.index)
        return edit["speech_text"] if edit is not None else texts["step"](item)
    demo.playback.set_narration(narrator(ex), {
        "introduction": "" if whole is not None else texts["introduction"],
        "step": speech_step,
        "complete": completion["speech_text"] if completion is not None else texts["complete"],
    })
    if whole is None and completion is None and not any(edits.values()):
        return
    seen = set()
    base_title = whole["title"] if whole is not None else demo.windowTitle()
    def render():
        playback = demo.playback
        key, edit = None, None
        if playback.state in {"running", "narrating"} and playback.index < len(playback.steps):
            key, edit = f"practice.step.{playback.index}", edits.get(playback.index)
        elif playback.state in {"finishing", "complete"}:
            key, edit = "practice.complete", completion
        demo.setWindowTitle(edit["title"] if edit is not None else base_title)
        if whole is not None:
            demo.description.setText(whole["visual_text"])
        if edit is not None:
            demo.status.setText(edit["visual_text"])
            if key not in seen:
                seen.add(key)
                ex.final_evidence.setdefault("demo_script_scenes", []).append({
                    "scene": key, "edited": True, "commands_supported": False,
                    "title": edit["title"], "visual_text": edit["visual_text"],
                    "speech_text": edit["speech_text"], "status": "native_playback"})
                emit_timing(ex, "script_native_scene", scene=key,
                            visual_text=edit["visual_text"], speech_text=edit["speech_text"])
    demo.playback.changed.connect(render)
    demo._test_lab_authored_texts = (speech_step, render)
    render()


class CVDemonstrationExecution(LiveJourneyExecution):
    """Close the practice owner before the normal Selector cleanup begins."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completed.connect(lambda _evidence: self._record_outcome('passed'))
        self.failed.connect(lambda error, _details: self._record_outcome('failed', error))
        self.blocked.connect(lambda error, _details: self._record_outcome('blocked', error))

    def _record_outcome(self, status, error=''):
        write_json(self.output / 'tour-report.json', {
            'status': status, 'error': error, 'method_id': self.parameters['method_id'],
            'record_video': self.parameters['record_video'],
            'demo_script_scenes': self.final_evidence.get('demo_script_scenes', []),
        })

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        recording = getattr(self, "cv_recording", None)
        demo = getattr(self, "cv_demo", None)
        self.timer.stop()
        if recording is not None:
            try:
                recording.close()
            except Exception as exc:
                error = f"{error}; recording cleanup failed: {exc}".lstrip("; ")
        if demo is not None and isValid(demo) and not demo._disposed:
            if not hasattr(self, '_demo_close_deadline'):
                self._demo_close_deadline = monotonic() + 8
                demo.playback.stop()
            if demo.panel.context_ports.jobs.is_running:
                if monotonic() < self._demo_close_deadline:
                    QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                    return
                self.context.session_tainted = True
                error = f'{error}; CV demonstration worker did not stop'.lstrip('; ')
                blocked = False
            else:
                self.cv_presentation.close()
                demo.close()
        super()._finish(error, details, blocked=blocked)


def cv_demonstration(ex):
    """Play one real, presentation-scoped practice lesson and retain evidence."""
    try:
        exercise = _exercise(ex.parameters["method_id"])
    except StopIteration as exc:
        raise ValueError("Unknown CV practice method") from exc
    ex.clock = ActiveClock()
    ex.host = ex.selector
    presentation = DemoPresentation(ex, ex.host)
    ex.cv_presentation = presentation
    presentation.overlay.badge.setText(QCoreApplication.translate('ApplicationTestLabCatalog', 'Демонстрация CV'))
    ex.cursor, ex.overlay = presentation.cursor, presentation.overlay
    recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1280, 800),
                              fps=int(ex.parameters["video_fps"]))
    ex.recording = recording
    ex.cv_recording = recording
    ex.defer(recording.close)
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)

    demo = PracticeDemonstration(ex.selector, exercise, reduced_motion=ex.parameters["reduced_motion"])
    _practice_text_adapter(ex, demo, exercise)
    from application_test_lab.demo_timing import emit_timing
    demo.playback.trace = lambda event, **details: emit_timing(
        ex, event, cursor_xy=[round(demo.cursor.position.x()), round(demo.cursor.position.y())], **details)
    _link_playback_clock(ex, demo)
    ex.cv_demo = demo
    demo.playback.action_pause_percent = int(ex.parameters.get("action_pause_percent", 100))
    speed = _native_speed(ex.parameters["speed_percent"])
    if demo.speed.findData(speed) < 0:
        demo.speed.addItem(f'{speed:g}×', speed)
    demo.speed.setCurrentIndex(demo.speed.findData(speed))
    demo._preferences()
    demo.reduced_motion.setChecked(ex.parameters["reduced_motion"])
    hints = ex.parameters["show_hints"]
    for widget in (demo.description, demo.explanation, demo.status):
        widget.setVisible(hints)
    demo.show()
    demo.raise_()
    demo.activateWindow()
    ex.host = demo
    presentation.set_host(demo)
    definition = next(item for item in DEMONSTRATIONS if item.scenario_id == ex.scenario_id)
    title = QCoreApplication.translate("ApplicationTestLabCatalog", definition.title)
    presentation.present(title, "")
    from application_test_lab.demo_authoring import scene_edit
    practice_edit = scene_edit(ex, "practice")
    recording.start_step({"id": "practice"}, practice_edit["speech_text"] if practice_edit else "", record=True)
    def action():
        from application_test_lab.demo_authoring import scene_edit
        from application_test_lab.narration import finish_speaking
        edit = scene_edit(ex, "practice")
        original_overrides, original_reason = dict(demo.playback.timing_overrides), demo.playback.timing_override_reason
        try:
            if edit is not None:
                demo.playback.set_timing_overrides(edit["timing"], reason="User scene timing: practice")
                # Native step descriptions share this narrator. Finish the whole
                # lesson's opening clip before starting those native phases.
                yield from finish_speaking(ex)
            yield from presentation.click(demo.play)
            presentation.cursor.stop()
            presentation.overlay.hide()
            yield ex.wait(lambda: demo.playback.state in {"complete", "error"}, "Practice playback completed",
                          _practice_completion_budget(demo.playback))
        finally:
            if not demo._disposed:
                demo.playback.set_timing_overrides(original_overrides, reason=original_reason)
    from application_test_lab.demo_authoring import scene_edit
    if scene_edit(ex, "practice") is not None or ex.parameters.get("editor_mode", False):
        yield from run_scene(ex, "practice", action,
                             defaults={"title": title, "visual_text": "", "speech_text": ""},
                             present=lambda current: presentation.present(current["title"], current["visual_text"]))
    else:
        yield from action()
    ex.check("Practice playback completed", "complete", demo.playback.state,
             matches=demo.playback.state == "complete")
    results = demo.playback.results
    ex.check("Two actual CV masks differ", "two receipts with different mask digests",
             [item.mask_digest for item in results],
             matches=len(results) == 2 and results[0].mask_digest != results[1].mask_digest)
    from application_test_lab.demo_timing import emit_timing
    # Native playback has produced and verified its result before this accent.
    emit_timing(ex, "action_complete", action="practice.complete")
    from application_test_lab.demo_visual_runtime import run_visual_cues
    yield from run_visual_cues(ex, "practice.complete", "after")
    if presentation.timing.result_hold:
        yield ex.settle(presentation.timing.result_hold)
    screenshot = ex.output / "cv-practice-result.png"
    if not demo.grab().save(str(screenshot), "PNG"):
        raise RuntimeError("Could not save CV practice screenshot")
    recording.end_step()
    recording.close()
    ex.final_evidence.update(
        method_id=exercise.method_id,
        playback_speed=speed,
        result_masks=[item.mask_digest for item in results],
        practice_screenshot=str(screenshot),
        movie_manifest=str(ex.output / "movie.json"),
        practice_owner=demo.panel.execution_context.owner_id,
    )
