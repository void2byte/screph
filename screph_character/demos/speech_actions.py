"""Finite character accents driven by the narration player's source position."""
from dataclasses import dataclass

from ..action_catalog import ACTION_BY_NAME, TARGET_ACTIONS


@dataclass(frozen=True)
class SpeechBeat:
    position_s: float
    action: str
    kind: str


class SpeechActions:
    EXPLANATION_INTERVAL = 8.
    EXPLANATION_ACTIONS = ("explain", "compare", "nod", "explain", "shrug")

    def __init__(self, companion):
        self.companion = companion
        self._serial = 0
        self._beats = ()
        self._next = 0
        self._active = False
        self._paused = False
        self.position_s = 0.

    def begin(self, *, text, duration_s, joke=None, wait_filler=False):
        self.stop("audio_replaced")
        self._serial += 1
        self._active, self._paused = True, False
        self._next, self.position_s = 0, 0.
        self._duration = duration_s
        self._scene = joke["scene"] if joke is not None else self.companion.director.scene
        beats = []
        explanation_end = joke["onset_s"] if joke is not None else duration_s
        if not wait_filler:
            index, position = 0, 0.
            while position+1. <= explanation_end:
                beats.append(SpeechBeat(position, self.EXPLANATION_ACTIONS[index % len(self.EXPLANATION_ACTIONS)],
                                        "explanation"))
                index, position = index+1, position+self.EXPLANATION_INTERVAL
        if joke is not None:
            name = joke["action"]
            if name not in ACTION_BY_NAME or name in TARGET_ACTIONS:
                raise ValueError("Narration requires a finite gesture without a widget target")
            beats.append(SpeechBeat(joke["onset_s"], name, joke["kind"]))
        explanation = [beat for beat in beats if beat.kind == "explanation"][:3 if joke is None else 2]
        authored = [beat for beat in beats if beat.kind != "explanation"]
        self._beats = tuple(sorted(explanation+authored, key=lambda beat: beat.position_s))
        self._text = text
        self._joke_onset_source = joke["onset_source"] if joke is not None else None
        self.advance(0.)

    def advance(self, position_s):
        if not self._active or self._paused:
            return
        self.position_s = max(0., position_s)
        while self._next < len(self._beats) and self._beats[self._next].position_s <= self.position_s:
            index, beat = self._next, self._beats[self._next]
            self._next += 1
            remaining = self._duration-self.position_s
            if remaining < .6:
                continue
            companion = self.companion
            if companion.director.score.has_scene(self._scene):
                continue
            # A developer's saved score owns its scene, including its empty
            # intervals. Automatic speech accents never fill those intervals.
            from application_test_lab.demo_authoring import scene_edit
            edit = scene_edit(companion.execution, self._scene)
            if edit is not None and any(row["kind"] in {"character", "character_action", "zoom"}
                                        for row in edit.get("gestures", ())):
                continue
            seconds = min(ACTION_BY_NAME[beat.action].seconds, remaining)
            accepted = companion.scene_actions.queue(self._scene, f"speech-{self._serial}-{index}", beat.action,
                seconds=seconds, source="speech", expires=companion._elapsed+remaining,
                audio_position_s=self.position_s, speech_kind=beat.kind)
            from application_test_lab.demo_timing import emit_timing
            emit_timing(companion.execution, "character_speech_cue", action=beat.action, kind=beat.kind,
                        position_s=round(self.position_s, 3), onset_s=round(beat.position_s, 3),
                        onset_source=self._joke_onset_source if beat.kind != "explanation" else "explanation_interval",
                        expected_seconds=seconds, accepted=accepted, scene=self._scene)

    def pause(self):
        self._paused = True
        self.companion.scene_actions.cancel_speech("audio_paused")

    def resume(self):
        self._paused = False

    def stop(self, reason="audio_finished"):
        self._active = False
        self.companion.scene_actions.cancel_speech(reason)
