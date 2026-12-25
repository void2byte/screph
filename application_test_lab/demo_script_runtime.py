"""Finite scene commands over the existing cooperative demonstration actions."""
from __future__ import annotations

from contextlib import contextmanager

from .demo_timing import emit_timing
from .guided_tour.clock import ActiveClock


def _wait(execution, predicate, label, seconds, *, expected_duration_s=None):
    wait = getattr(execution, "wait", None) or execution._wait
    if expected_duration_s is not None:
        return wait(predicate, label, seconds, expected_duration_s=expected_duration_s)
    return wait(predicate, label, seconds)


def active_hold(execution, seconds):
    """Presentation time excludes a user's pause; operational timeouts stay intact."""
    if seconds <= 0:
        return
    clock = getattr(execution, "clock", None)
    if clock is None:
        clock = execution.clock = ActiveClock()
    target = clock.elapsed() + seconds
    def ready():
        if execution.cancel_requested:
            raise RuntimeError("Demonstration cancelled")
        return clock.elapsed() >= target
    # This is a presentation hold, not an operation watchdog. A wall deadline
    # would count the user's pause and could discard the remaining active time.
    yield _wait(execution, ready, f"Пауза сценария {seconds:g} с", float("inf"),
                expected_duration_s=seconds)


def _timing_owners(execution):
    result = []
    for owner in (execution, getattr(execution, "presentation", None),
                  getattr(execution, "annotation_presentation", None),
                  getattr(execution, "cv_presentation", None)):
        if owner is None:
            continue
        for item in (owner, getattr(owner, "cursor", None), getattr(owner, "panel_focus", None)):
            if item is not None and hasattr(item, "timing") and all(item is not old for old in result):
                result.append(item)
    return result


@contextmanager
def scene_timing(execution, key, overrides):
    """Absolute scene durations, with one restoration path on success or close."""
    owners = _timing_owners(execution)
    original = [(owner, owner.timing) for owner in owners]
    try:
        if overrides:
            from ui_common.demo_timing import DemoTiming
            baseline = next((timing for owner, timing in original
                             if owner is getattr(execution, "presentation", None)),
                            original[0][1] if original else DemoTiming.from_parameters(execution.parameters))
            timing = baseline.with_overrides(reason=f"User scene timing: {key}", **overrides)
            for owner, _ in original:
                owner.timing = timing
        yield
    finally:
        for owner, timing in original:
            owner.timing = timing


def scene_values(execution, key, defaults=None):
    from .demo_authoring import rendered_scene
    return rendered_scene(execution, key, defaults=defaults)


class SceneCommands:
    """A split scene boundary for actions already implemented inline in a journey.

    before_action yields commands through the single action marker; the caller
    performs that original action once, then after_action executes the suffix.
    """
    def __init__(self, execution, key, *, defaults=None, present=None, caption=None, completed=None,
                 present_result=True):
        from .demo_authoring import scene_edit
        self.ex, self.key = execution, key
        self.edit = scene_edit(execution, key)
        self.values = scene_values(execution, key, defaults)
        self.present, self.completed = present, completed
        self.caption = caption
        self.present_result = present_result
        self.commands = self.values.get("commands") or [{"kind": "narration"}, {"kind": "action"}]
        self.action_index = next(index for index, command in enumerate(self.commands) if command["kind"] == "action")
        if sum(command["kind"] == "action" for command in self.commands) != 1:
            raise ValueError("A scene must have exactly one original action")
        if sum(command["kind"] == "narration" for command in self.commands) != 1:
            raise ValueError("A scene must have exactly one narration")
        self.entered = self.closed = False
        self.after_started = False
        self._timing = scene_timing(execution, key, self.values.get("timing") or {})
        self.evidence = {"scene": key, "edited": self.edit is not None, "commands": [],
                         "title": self.values.get("title", ""),
                         "visual_text": self.values.get("visual_text", ""),
                         "speech_text": self.values.get("speech_text", "")}

    def _check_cancel(self):
        if self.ex.cancel_requested:
            raise RuntimeError("Demonstration cancelled")

    def _record(self, command):
        # Agent notes are authoring context and never enter voice or evidence.
        row = dict(command)
        row["active_s"] = round(self.ex.clock.elapsed(), 3)
        self.evidence["commands"].append(row)
        recording = getattr(self.ex, "recording", None) or getattr(self.ex, "annotation_recording", None)
        current = getattr(recording, "current", None)
        if current is not None:
            current.setdefault("script_commands", []).append({"scene": self.key, **row})
        emit_timing(self.ex, "script_command", scene=self.key, command=dict(command))

    def before_action(self):
        self._check_cancel()
        if self.entered:
            raise RuntimeError("Scene action was already started")
        self.entered = True
        if getattr(self.ex, "clock", None) is None:
            self.ex.clock = ActiveClock()
        self.started = self.ex.clock.elapsed()
        from screph_character.demos.scripted_score import begin_scene_score
        self.score_handle = begin_scene_score(self.ex, self.key, self.values, started=self.started)
        self._timing.__enter__()
        if hasattr(self.ex, "defer"):
            self.ex.defer(self.close)
        evidence = getattr(self.ex, "final_evidence", None)
        if evidence is None:
            evidence = self.ex.final_evidence = {}
        evidence.setdefault("demo_script_scenes", []).append(self.evidence)
        if self.ex.parameters.get("editor_mode") or self.values.get("gestures"):
            from .demo_editor import editor_session
            self.editor_session = editor_session(self.ex)
            self.editor_session.enter_scene(self)
        if self.present:
            self.present(self.values)
        from .demo_character_cues import queue_scene_cue
        queue_scene_cue(self.ex, self.key, "before")
        for command in self.commands[:self.action_index]:
            yield from self._command(command)
        self._check_cancel()
        self.evidence["status"] = "action_running"
        self._notify_command(self.action_index, started=True)

    def after_action(self):
        from .narration import finish_speaking, start_speaking
        if not self.entered or self.after_started or self.closed:
            raise RuntimeError("Scene action boundary was already completed or not started")
        self.after_started = True
        try:
            self._check_cancel()
            self._record({"kind": "action"})
            self._notify_command(self.action_index, started=False)
            emit_timing(self.ex, "action_complete", action=self.key)
            from .demo_character_cues import queue_scene_cue
            queue_scene_cue(self.ex, self.key, "after")
            for command in self.commands[self.action_index + 1:]:
                yield from self._command(command)
            from .demo_visual_runtime import run_visual_cues
            if self.present_result and self.values.get("result_text"):
                yield from finish_speaking(self.ex, completed=self.completed)
                self._caption(self.values["result_text"])
                if self.values.get("result_speech"):
                    start_speaking(self.ex, self.values["result_speech"])
                yield from run_visual_cues(self.ex, self.key, "after")
                yield from finish_speaking(self.ex)
                self.evidence.update(result_text=self.values["result_text"],
                                     result_speech=self.values.get("result_speech", ""))
            else:
                yield from run_visual_cues(self.ex, self.key, "after")
                yield from finish_speaking(self.ex, completed=self.completed)
            minimum = self.values.get("minimum_seconds", 0)
            if hasattr(self, "editor_session"):
                yield _wait(self.ex, lambda: not self.editor_session.pending,
                            "Завершение записанных жестов сцены", float("inf"))
            yield from active_hold(self.ex, max(0, minimum - (self.ex.clock.elapsed() - self.started)))
            self.evidence.update(status="completed", duration_active_s=round(self.ex.clock.elapsed() - self.started, 3))
        finally:
            self.close()

    def _command(self, command):
        from .narration import finish_speaking, start_speaking
        self._check_cancel()
        index = next(index for index, item in enumerate(self.commands) if item is command)
        self._notify_command(index, started=True)
        kind = command["kind"]
        if kind == "narration":
            yield from finish_speaking(self.ex)
            text = self.values.get("speech_text", "")
            if text:
                start_speaking(self.ex, text)
        elif kind == "pause":
            yield from active_hold(self.ex, command["seconds"])
        elif kind == "caption":
            # An inserted caption owns its voice; it cannot replace a playing clip.
            yield from finish_speaking(self.ex)
            self._caption(command["text"])
            if command.get("speech_text"):
                start_speaking(self.ex, command["speech_text"])
            yield from active_hold(self.ex, command.get("seconds", 0))
            yield from finish_speaking(self.ex)
        elif kind == "focus":
            yield from self._focus(command["target"])
        else:
            raise ValueError(f"Unknown scene command: {kind}")
        self._record(command)
        self._notify_command(index, started=False)

    def _notify_command(self, index, *, started):
        workspace = getattr(getattr(self, "editor_session", None), "workspace", None)
        if workspace is not None:
            callback = workspace.command_started if started else workspace.command_finished
            callback(self, index)

    def _caption(self, text):
        if self.caption is not None:
            self.caption(text)
            return
        presentation = (getattr(self.ex, "presentation", None)
                        or getattr(self.ex, "annotation_presentation", None)
                        or getattr(self.ex, "cv_presentation", None))
        if presentation is not None:
            presentation.present(self.values.get("title", ""), text)
        else:
            self.ex.overlay.present({"id": self.key, "title": self.values.get("title", ""),
                                     "on_screen": text}, text)

    def _focus(self, target_key):
        from .program_overview.focus import resolve_target
        target = resolve_target(self.ex.selector, target_key)
        if target is None:
            raise RuntimeError(f"Scene focus target unavailable: {target_key}")
        host = getattr(self.ex, "host", None)
        if host is not None and target is not host and not host.isAncestorOf(target):
            raise RuntimeError(f"Scene focus target is outside the presented window: {target_key}")
        presentation = (getattr(self.ex, "presentation", None)
                        or getattr(self.ex, "annotation_presentation", None)
                        or getattr(self.ex, "cv_presentation", None))
        point = presentation.point if presentation is not None else self.ex._point
        yield from point(target)

    def close(self):
        if self.entered and not self.closed:
            self.closed = True
            from screph_character.demos.scripted_score import end_scene_score
            end_scene_score(getattr(self, "score_handle", None))
            if self.evidence.get("status") != "completed":
                self.evidence["status"] = "cancelled" if self.ex.cancel_requested else "interrupted"
            if hasattr(self, "editor_session"):
                self.editor_session.leave_scene(self)
            self._timing.__exit__(None, None, None)


def run_scene(execution, key, action, *, defaults=None, present=None, caption=None, completed=None,
              present_result=True):
    scene = SceneCommands(execution, key, defaults=defaults, present=present, caption=caption,
                          completed=completed, present_result=present_result)
    try:
        yield from scene.before_action()
        result = yield from action()
        yield from scene.after_action()
        return result
    finally:
        scene.close()
