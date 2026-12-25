"""The narrow scene bridge; the score itself does not import the application."""
from ..speech_score import combine_scores


def scene_cues(values):
    texts = [values.get("speech_text", ""), values.get("result_speech", "")]
    texts.extend(command["speech_text"] for command in values.get("commands", ())
                 if command["kind"] == "caption")
    return combine_scores(*texts)


def scene_director(execution):
    companion = getattr(execution, "demonstration_character", None)
    return getattr(companion, "director", None) or getattr(execution, "character", None)


def begin_scene_score(execution, scene, values, *, started):
    director = scene_director(execution)
    if director is None:
        return None
    cues = scene_cues(values)
    companion = getattr(execution, "demonstration_character", None)
    if cues and companion is not None:
        companion.scene_actions.cancel("authored_score")
    token = director.score.begin(scene, cues, clock=execution.clock.elapsed, started=started)
    return (director.score, token) if token is not None else None


def end_scene_score(handle):
    if handle is not None:
        score, token = handle
        score.end(token)


class NativeStepScores:
    """Bind nested CV steps to their existing start events, without a timer."""

    def __init__(self, execution, playback, values):
        self.execution, self.playback = execution, playback
        self.values = values
        self.handle = None
        self.key = None
        self.closed = False
        self.previous_scene = None
        self.connections = [execution.presentation_event.connect(self.on_event),
                            playback.changed.connect(self.on_state),
                            playback.destroyed.connect(self.close)]
        execution.defer(self.close)

    def start(self, key):
        if self.closed or key == self.key:
            return
        end_scene_score(self.handle)
        self.key, self.handle = key, None
        director = scene_director(self.execution)
        if director is not None:
            if self.previous_scene is None:
                self.previous_scene = director.scene
            director.scene = key
        self.handle = begin_scene_score(self.execution, key, self.values.get(key, {}),
                                        started=self.execution.clock.elapsed())

    def on_event(self, payload):
        if payload.get("event") == "practice_action_start":
            self.start(f"practice.step.{int(payload['action_index']) - 1}")
        elif payload.get("event") == "audio_requested" and self.playback.state == "finishing":
            # _narrate emits changed only after starting audio. Claim the
            # completion scene before a synchronous media-start callback can
            # queue an automatic accent under the preceding step's name.
            self.start("practice.complete")

    def on_state(self):
        if self.playback.state == "finishing":
            self.start("practice.complete")
        elif self.playback.state in {"complete", "error", "stopped", "manual", "idle", "closed"}:
            self.close()

    def close(self, *_args):
        if self.closed:
            return
        self.closed = True
        end_scene_score(self.handle)
        self.handle = None
        director = scene_director(self.execution)
        if director is not None and director.scene == self.key:
            director.scene = self.previous_scene
        from PySide6.QtCore import QObject
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()


def bind_native_scores(execution, playback, edits, completion):
    if scene_director(execution) is None:
        return None
    values = {f"practice.step.{index}": edit for index, edit in edits.items() if edit is not None}
    if completion is not None:
        values["practice.complete"] = completion
    if not any(scene_cues(edit) for edit in values.values()):
        return None
    return NativeStepScores(execution, playback, values)
