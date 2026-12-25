"""Contextual speech and finite continuations while the real action is pending."""
from PySide6.QtCore import QObject, QTimer

from application_test_lab.narration import narrator, start_speaking, text_key
from .story import ACTION_BEATS, CONTINUATION_IDLE_SECONDS, screenplay


class ActionSpeech(QObject):
    CONTINUATION_IDLE_SECONDS = CONTINUATION_IDLE_SECONDS

    def __init__(self, ex, scene):
        if getattr(ex, "ros_action_speech", None) is not None:
            raise RuntimeError("The preceding ROS action speech scope is still active")
        super().__init__(ex)
        self.ex, self.voice = ex, narrator(ex)
        document, _ = screenplay(ex.parameters.get("screenplay_profile", "current"), ex.parameters.get("narration_locale", "ru-RU"))
        item = next(item for item in document["scenes"] if item["id"] == scene)
        self.beat = next((beat for beat in item.get("speechBeats", [])
                          if beat["id"] == ACTION_BEATS[scene]), None)
        self.started = self.done = False
        self.operation_ready = False
        self.active_clip = None
        self.idle_since = None
        self.continuation_index = 0
        self.closed = False
        self.error = ""
        self.row = dict(scene=scene, beat=self.beat["id"] if self.beat else "",
                        clip=text_key(self.beat["speech"]) if self.beat else "",
                        status="armed", armed_s=self.now())
        self.row["continuations"] = []
        if self.beat is not None:
            ex.final_evidence.setdefault("action_speech_beats", []).append(self.row)
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        ex.ros_action_speech = self
        ex.defer(self.close)
        if self.beat is None:
            self.done = True
            self.row["status"] = "not_authored_in_selected_profile"
        elif self.voice is None:
            self.done = True
            self.row["status"] = "skipped_narration_disabled"
        else:
            self.timer.start()

    def now(self):
        return round(self.ex.clock.elapsed(), 3)

    def tick(self):
        if self.closed or self.done or self.error:
            return
        try:
            if self.ex.cancel_requested:
                raise RuntimeError("ROS action speech cancelled")
            if self.voice.error:
                raise RuntimeError(self.voice.error)
            if self.ex.clock.paused:
                return
            if self.voice.busy:
                return
            if not self.started:
                start_speaking(self.ex, self.beat["speech"])
                self.started = True
                self.active_clip = self.row
                self.row.update(status="speaking", started_s=self.now())
                return
            if self.active_clip is not None:
                if self.active_clip is self.row:
                    self.row["primary_completed_s"] = self.now()
                else:
                    self.active_clip.update(status="completed", completed_s=self.now())
                self.active_clip = None
                self.idle_since = self.now()
            continuations = self.beat.get("continuations", [])
            if self.operation_ready or self.continuation_index == len(continuations):
                self.done = True
                self.row.update(status="completed", completed_s=self.now())
                self.timer.stop()
            elif self.now() - self.idle_since >= self.CONTINUATION_IDLE_SECONDS:
                continuation = continuations[self.continuation_index]
                start_speaking(self.ex, continuation["speech"])
                self.active_clip = dict(id=continuation["id"], clip=text_key(continuation["speech"]),
                                        status="speaking", started_s=self.now())
                self.row["continuations"].append(self.active_clip)
                self.continuation_index += 1
        except Exception as error:
            self.error = str(error)
            self.row.update(status="failed", error=self.error)
            self.timer.stop()

    def finish(self):
        """Called only after real operation readiness, before its next meaningful action."""
        self.row["operation_completed_s"] = self.now()
        self.operation_ready = True
        self.row["continuations_skipped"] = [item["id"] for item in
            (self.beat.get("continuations", []) if self.beat else [])[self.continuation_index:]]
        def ready():
            if self.error:
                raise RuntimeError(self.error)
            return self.done
        try:
            if not ready():
                yield self.ex.wait(ready, "Полная контекстная реплика действия завершена", 240)
            if not ready():
                raise RuntimeError("ROS action speech barrier ended before the phrase")
            self.row["barrier_completed_s"] = self.now()
        finally:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        if getattr(self.ex, "ros_action_speech", None) is self:
            del self.ex.ros_action_speech
        if not self.done and not self.error:
            self.error = "ROS action speech closed before completion"
            self.row.update(status="cancelled", error=self.error)

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        self.close()
