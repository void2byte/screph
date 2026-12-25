"""Keep complete Nyla recordings on the demonstrated surface, at sentence gaps."""
from hashlib import sha256

from PySide6.QtCore import QObject

from ..demo_timing import emit_timing
from ..demo_script_runtime import scene_values


# Early points inside observed sentence gaps in the qualified RU WAVs leave
# headroom for Qt's position notification and synchronous UI work. Hashes
# prevent a regenerated voice from accidentally inheriting another take's cues.
CUES = {
    "context": ("03b3d8131674312045844b7a50de884f7b77ae477f09310eb572ce3c322f3a6f",
                (("open_graph", 7.68), ("graph_visible", 10.0))),
    "fragment": ("1fc57888e03cf9c51f8645c14f986481886d663b6e0d55dc64bcd96171d34669",
                 (("fragment_ready", 6.2),)),
    "compute": ("3835183e0c56b5acd2e7dda9c921fa6a91bd5f8b1716176eff74217b99c65133",
                (("computed", 7.04),)),
    "repeat": ("f29bbafce3b3697846715a9cc68b62e10482560fd3903e6d5aa3aee486e321df",
               (("repeat_fragment", 3.2), ("repeat_configured", 8.56), ("run_repeat", 12.96))),
    "python": ("f92e1f7409312bb89efc44d27b44a1c2f44ca71b84cc770d44433b97d819ac03",
               (("python_settings", 3.98),)),
    "roi": ("18524ba89ac72ffbd7ab9357631494ed6b5a35fa97f10a9db73202c4cd3e8880",
            (("roi_settings", 3.86), ("roi_limit", 10.32))),
    "finish": ("515448700727761c9e746262c802dafc490c741d29655c0c1eecd6c4a846cdb7",
               (("run_started", 2.7), ("graph_returned", 5.98))),
}


class GraphSpeechCues(QObject):
    def __init__(self, ex):
        super().__init__(ex)
        self.ex, self.voice, self.connection = ex, None, None
        self.scene, self.cues, self.index, self.held, self.error = "", (), 0, False, ""
        self.events = ex.presentation_event.connect(self.on_event)
        ex.defer(self.close)

    def narration_during_action(self, scene):
        commands = [command["kind"] for command in scene_values(self.ex, scene)["commands"]]
        return commands.index("narration") < commands.index("action")

    def on_event(self, event):
        if event["event"] != "audio_playing":
            return
        self.detach()
        self.scene = event.get("step", "")
        self.voice = self.ex.demo_narration
        self.cues, self.index, self.held, self.error = (), 0, False, ""
        if (self.scene not in CUES or self.voice.locale != "ru-RU"
                or not self.narration_during_action(self.scene)):
            return
        expected, self.cues = CUES[self.scene]
        if sha256(self.voice.path.read_bytes()).hexdigest() != expected:
            self.error = "Обновите речевые границы для новой записи: " + self.scene
            return
        self.connection = self.voice.audio.player.positionChanged.connect(self.position)

    def position(self, milliseconds):
        if self.held or self.index >= len(self.cues) or not self.voice.busy:
            return
        name, seconds = self.cues[self.index]
        if milliseconds < seconds * 1000:
            return
        self.held = True
        self.voice.pause(reason="graph-checkpoint")
        emit_timing(self.ex, "speech_checkpoint_hold", checkpoint=name,
                    source_position_s=milliseconds / 1000, boundary_s=seconds)

    def checkpoint(self, name):
        scene = getattr(self.ex.recording, "_trace_step", "")
        spec = CUES.get(scene)
        if (not self.ex.parameters.get("narration_enabled") or not spec
                or not self.narration_during_action(scene)):
            return
        names = [item[0] for item in spec[1]]
        if name not in names:
            return
        voice = getattr(self.ex, "demo_narration", None)
        if voice is not None and voice.locale != "ru-RU":
            return
        def reached():
            if self.error:
                raise RuntimeError(self.error)
            return self.scene == scene and self.held and self.cues[self.index][0] == name
        yield self.ex.wait(reached, "Речевая граница: " + name, 60)
        self.index += 1
        self.held = False
        emit_timing(self.ex, "speech_checkpoint_release", checkpoint=name,
                    source_position_s=self.voice.audio.player.position() / 1000)
        self.voice.resume(reason="graph-checkpoint")

    def detach(self):
        if self.connection is not None:
            QObject.disconnect(self.connection)
            self.connection = None

    def close(self):
        self.detach()
        if self.events is not None:
            QObject.disconnect(self.events)
            self.events = None
