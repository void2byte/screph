"""Exact local Nyla clips, played alongside their real quick-route actions."""
import json
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from application_test_lab.narration import DemoNarration, narration_asset, normalized_text, start_speaking, text_key


def document():
    source = Path(__file__).resolve().parents[2] / "experiments/ros_quick/speech.json"
    return json.loads(source.read_text(encoding="utf-8"))


def prepare(identity, values, *, cancelled=lambda: False):
    from . import DEMO_ID
    if identity != DEMO_ID:
        raise ValueError("Unsupported quick narration route")
    script = document()
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    for texts in script["scenes"].values():
        for text in texts:
            if cancelled():
                raise RuntimeError("Quick narration preparation cancelled")
            narration_asset(text, root, locale=script["locale"])
    return str(root / "manifest.json")


def attach(ex):
    if not ex.parameters.get("narration_enabled"):
        return {}
    script = document()
    root = Path(ex.parameters["narration_asset_root"])
    expected = {normalized_text(t) for texts in script["scenes"].values() for t in texts}
    for text in expected:
        narration_asset(text, root, locale=script["locale"])
    def resolve(text, locale):
        text = normalized_text(text)
        if locale != script["locale"] or text not in expected:
            raise ValueError("Speech is outside the quick-route screenplay")
        return text
    ex.demo_narration = DemoNarration(ex, asset_directory=root, text_resolver=resolve)
    ex.defer(ex.demo_narration.stop)
    return script["scenes"]


class SceneSpeech(QObject):
    def __init__(self, ex, scene, texts):
        super().__init__(ex)
        self.ex, self.texts = ex, tuple(texts)
        self.index, self.active, self.closed, self.error = 0, None, False, ""
        self.row = {"scene": scene, "clips": [], "status": "running"}
        ex.final_evidence.setdefault("quick_speech", []).append(self.row)
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        ex.defer(self.close)
        self.timer.start()
        self.tick()

    def tick(self):
        if self.closed or self.error or self.ex.clock.paused:
            return
        try:
            voice = self.ex.demo_narration
            if voice.error:
                raise RuntimeError(voice.error)
            if voice.busy:
                return
            if self.active is not None:
                self.active.update(status="completed", ended_s=self.ex.clock.elapsed())
                self.active = None
            if self.index == len(self.texts):
                self.row["status"] = "completed"
                self.timer.stop()
                return
            text = self.texts[self.index]
            self.index += 1
            self.active = {"key": text_key(text), "status": "speaking", "started_s": self.ex.clock.elapsed()}
            self.row["clips"].append(self.active)
            start_speaking(self.ex, text)
        except Exception as error:
            self.error = str(error)
            self.row.update(status="failed", error=self.error)
            self.timer.stop()

    def finish(self):
        self.row["operation_completed_s"] = self.ex.clock.elapsed()
        def ready():
            if self.error:
                raise RuntimeError(self.error)
            return self.row["status"] == "completed"
        try:
            yield self.ex.wait(ready, "Контекстная речь короткой сцены завершена", 240)
        finally:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        if self.row["status"] == "running":
            self.row["status"] = "cancelled"
