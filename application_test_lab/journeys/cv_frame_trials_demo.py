"""Google-narrated presentation over the qualified shared trial workflow."""
import json
import math
from pathlib import Path
import struct

from hashlib import sha256

from PySide6.QtCore import Qt
from shiboken6 import isValid

from .cv_frame_trials import FrameTrialsExecution, frame_trials
from ..narration import DemoNarration, finish_speaking, narration_asset, normalized_text, start_speaking, text_key

SCENARIO_ID = "experimental.cv-frame-trials-demo"
SPEECH_PATH = Path(__file__).resolve().parents[2] / "experiments/cv_frame_trials/speech.json"


def speech_document():
    document = json.loads(SPEECH_PATH.read_text(encoding="utf-8"))
    if (document.get("format") != "screph.cv-frame-trial-speech.v1"
            or document.get("locale") != "ru-RU" or document.get("backend") != "google-vids"
            or document.get("voice") != "Nyla" or document.get("model") != "Google Vids Gemini 3.1 Flash"):
        raise ValueError("Frame-trial demo requires the selected Google Vids Nyla narration")
    if any(not isinstance(texts, list) or len(texts) != 1 or not isinstance(texts[0], str)
           or not texts[0].strip() for texts in document["scenes"].values()):
        raise ValueError("Each frame-trial scene requires one exact prepared narration clip")
    return document


def prepare_narration(identity, values, *, cancelled=lambda: False):
    """Verify prepared Google files; playback never calls a synthesizer."""
    if identity != SCENARIO_ID or values.get("narration_locale", "ru-RU") != "ru-RU":
        raise ValueError("Unsupported frame-trial narration route or locale")
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for texts in speech_document()["scenes"].values():
        for text in texts:
            if cancelled():
                raise RuntimeError("Local frame-trial narration preparation cancelled")
            clip = manifest["clips"].get(text_key(text))
            provenance = clip.get("provenance", {}) if clip is not None else {}
            if (clip is None or provenance.get("backend") != "google-vids"
                    or provenance.get("voice") != "Nyla" or provenance.get("language") != "ru-RU"
                    or provenance.get("model") != "Google Vids Gemini 3.1 Flash"
                    or not provenance.get("run_id") or not provenance.get("export_source_sha256")
                    or not provenance.get("doc_url")):
                raise ValueError("Narration clip has no verified Google Vids Nyla provenance")
            narration_asset(text, root, locale="ru-RU")
    return str(root / "manifest.json")


def validate_movie_contract(root, viewport, scenes, *, narration_enabled, asset_root):
    """Qualify actual closed recording files, never manufacture missing media."""
    from ..guided_tour.io_utils import owned_path
    from ..narration_checks import duration_expectation
    root = Path(root)
    manifest_path = owned_path(root, "movie.json")
    if manifest_path.stat().st_size > 8_000_000:
        raise ValueError("Frame-trial movie manifest exceeds the encoder limit")
    movie = json.loads(manifest_path.read_text(encoding="utf-8"))
    frames, segments, audio = movie["frames"], movie["segments"], movie["audio_clips"]
    if (movie.get("format") != "screph.tour-movie.v1" or movie.get("writer_status") != "passed"
            or movie.get("viewport") != list(viewport) or movie.get("window_only") is not True
            or not frames or movie.get("frame_count") != len(frames)):
        raise ValueError("Frame-trial recording has no complete successful managed-window viewport")
    if len(segments) != len(scenes) or {row["id"] for row in segments} != set(scenes):
        raise ValueError("Frame-trial recording must contain every screenplay scene exactly once")
    for frame in frames:
        path = owned_path(root, frame["file"])
        with path.open("rb") as source:
            header = source.read(24)
        if (len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n"
                or struct.unpack(">II", header[16:24]) != tuple(viewport)
                or not math.isfinite(frame["duration"]) or frame["duration"] <= 0):
            raise ValueError("Captured frame geometry or duration is incomplete")
        bounds, dpr = frame["capture_bounds"], frame["dpr"]
        if (len(bounds) != 4 or min(bounds[2:]) <= 0 or dpr <= 0
                or frame["source_pixels"] != [math.ceil(bounds[2] * dpr), math.ceil(bounds[3] * dpr)]):
            raise ValueError("Captured frame does not retain its complete managed-window bounds")
    duration = sum(frame["duration"] for frame in frames)
    if not math.isclose(duration, movie["duration_seconds"], abs_tol=0.01):
        raise ValueError("Movie duration differs from the actual captured frame clock")
    offset = 0.
    consumed = set()
    for segment in segments:
        key = segment["id"]
        if (normalized_text(segment["narration"]) != normalized_text(scenes[key][0])
                or not 0 <= segment["first_frame"] <= segment["last_frame"] < len(frames)
                or segment["duration"] <= 0):
            raise ValueError("Recorded scene does not match its exact completed screenplay")
        if narration_enabled:
            source = narration_asset(scenes[key][0], Path(asset_root), locale="ru-RU")
            digest = sha256(source.read_bytes()).hexdigest()
            candidates = [(index, clip) for index, clip in enumerate(audio) if index not in consumed
                          and clip["sha256"] == digest and offset - 0.05 <= clip["start"]
                          and clip["start"] + clip["duration"] <= offset + segment["duration"] + 0.05]
            expected_duration = duration_expectation(source)["duration_s"]
            if not candidates or expected_duration is None:
                raise ValueError("Scene has no qualified recording of its prepared local speech")
            tolerance = max(0.25, expected_duration * 0.02)
            end = 0.
            # Pause/resume legitimately splits one WAV into multiple recording
            # intervals. Qualify continuous source coverage, not a fixed count.
            for index, clip in sorted(candidates, key=lambda row: row[1].get("source_start", 0)):
                source_start = clip.get("source_start", 0)
                if (clip["duration"] <= 0 or not math.isfinite(source_start) or source_start < 0
                        or source_start > end + tolerance
                        or sha256(owned_path(root, clip["file"]).read_bytes()).hexdigest() != digest):
                    raise ValueError("Recorded scene audio is empty, discontinuous or changed")
                end = max(end, source_start + clip["duration"])
                consumed.add(index)
            if abs(end - expected_duration) > tolerance:
                raise ValueError("Recorded local speech did not reach its complete prepared duration")
        offset += segment["duration"]
    if len(consumed) != len(audio) or not narration_enabled and audio:
        raise ValueError("Movie audio coverage differs from its actual narrated-scene plan")
    return {"status": "passed", "viewport": list(viewport), "frames": len(frames),
            "scene_ids": [row["id"] for row in segments], "scene_count": len(segments),
            "audio_clips": len(audio), "narration_requested": narration_enabled,
            "duration_seconds": duration, "window_only": True,
            "mp4_encoding_and_visual_review": "pending"}


def demo_journey(ex):
    yield from ex.prepare_visuals()
    yield from frame_trials(ex)
    yield from ex.begin_visual_scene("finish", ex.panel.frame_trial_controls.pin)
    yield from ex.end_visual_scene()
    ex.recording.close()
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             narration_backend="google-vids", speech_model="Google Vids Gemini 3.1 Flash",
                             speech_voice="Nyla", shared_functional_route="cv.timeline-frame-trials")


class FrameTrialsDemoExecution(FrameTrialsExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=demo_journey)
        self.trial_modes = ("single_method",)
        self.host = self.recording = None
        self._visual_scene = None
        self._artifact_checked = False
        self.completed.connect(lambda _evidence: self._terminal_report("passed"))
        self.failed.connect(lambda error, _details: self._terminal_report(
            "cancelled" if self.cancel_requested else "failed", error))
        self.blocked.connect(lambda error, _details: self._terminal_report("blocked", error))

    def start(self):
        super().start()
        # This experimental route is outside the public demo catalogue. Own
        # the original magnifier before the first tick installs Canvas fixtures,
        # as the shared public-demo branch does; restore after source cleanup.
        if not getattr(self, "_owns_demonstration_magnifier", False):
            manager = self.selector.ui_manager
            self._owns_demonstration_magnifier = True
            self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
            self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _terminal_report(self, status, error=""):
        """Terminal signal comes only after functional cleanup/restoration."""
        from ..guided_tour.io_utils import write_json
        path = self.output / "tour-report.json"
        report = {"format": "screph.guided-tour-report.v1", "scenario_id": self.scenario_id,
                  "status": status, "error": error, "record_video": self.parameters.get("record_video", True),
                  "scope": self.final_evidence.get("recording_contract", {"status": "incomplete"}),
                  "scenes": self.final_evidence.get("presentation_scenes", []),
                  "restoration": self.final_evidence.get("restoration", []),
                  "managed_process_shutdown": "pending_parent_test_lab_report"}
        try:
            write_json(path, report)
        except Exception as failure:
            self.final_evidence["tour_report_error"] = str(failure)
            self.final_evidence["artifact_export_ready"] = False
        else:
            self.final_evidence["tour_report"] = str(path)
            self.final_evidence["artifact_export_ready"] = (
                status == "passed" and self.final_evidence.get("recording_contract", {}).get("status") == "passed")

    def prepare_visuals(self):
        from ..guided_tour.clock import ActiveClock
        from ..guided_tour.recording import TourRecording
        from .agent_demo_presentation import DemoPresentation
        self.speech = speech_document()["scenes"]
        if self.parameters.get("narration_enabled", True):
            prepare_narration(SCENARIO_ID, self.parameters, cancelled=lambda: self.cancel_requested)
            exact = {normalized_text(text) for texts in self.speech.values() for text in texts}
            def resolve(text, locale):
                normalized = normalized_text(text)
                if locale != "ru-RU" or normalized not in exact:
                    raise ValueError("Speech is outside the finite local frame-trial script")
                return normalized
            self.demo_narration = DemoNarration(self, asset_directory=self.parameters["narration_asset_root"],
                                               text_resolver=resolve)
            self.defer(self.demo_narration.stop)
        self.clock, self.host = ActiveClock(), self.selector
        self.timer.setInterval(min(self.timer.interval(), 25))
        geometry = self.selector.saveGeometry()
        self.defer(self.selector.restoreGeometry, geometry)
        self.selector.showMaximized()
        yield self.wait(self.selector.isMaximized, "Selector maximized for the pin demonstration")
        self.presentation = DemoPresentation(self, self.selector)
        scale = (100 / self.parameters.get("speed_percent", 100)
                 * self.parameters.get("action_pause_percent", 100) / 100)
        self.menu_timing = self.presentation.timing.with_overrides(
            reason="Read each native settings menu, then hold its highlighted selection during narration",
            region_dwell=3.5 * scale, before_click=2.0 * scale)
        self.cursor, self.overlay = self.presentation.cursor, self.presentation.overlay
        self.overlay.badge.setText(self.tr("Одна обработка — разные изображения"))
        self.recording = TourRecording(self, video=self.parameters.get("record_video", True),
                                       viewport=(1600, 1000), fps=self.parameters.get("video_fps", 12))
        self.defer(self.recording.close)
        self._terminal_report("running")
        yield from self._introduction()

    def _introduction(self):
        from ..guided_tour.introduction import DemoIntroduction
        text = self.speech["introduction"][0]
        dialog = DemoIntroduction(self.tr("Одна обработка на разных изображениях"), text, self.selector,
                                  show_description=self.parameters.get("show_hints", False))
        dialog.cancel_button.clicked.connect(self.cancel)
        self.defer(lambda: dialog.deleteLater() if isValid(dialog) else None)
        self.cursor.stop()
        self.overlay.hide()
        dialog.show()
        dialog.raise_()
        self.host = dialog
        try:
            yield self.wait(dialog.isVisible, "Large introduction is visible")
            self.recording.start_step({"id": "introduction"}, text, record=True)
            scene = {"scene": "introduction", "started_s": self.clock.elapsed(), "text_key": text_key(text)}
            self.final_evidence.setdefault("presentation_scenes", []).append(scene)
            start_speaking(self, text)
            yield from finish_speaking(self)
            if not self.parameters.get("narration_enabled", True):
                yield self.settle(self.presentation.timing.result_hold)
            self.recording.end_step()
            scene.update(ended_s=self.clock.elapsed(), status="completed")
        finally:
            self.host = self.selector
            dialog.hide()
            dialog.deleteLater()

    def begin_visual_scene(self, key, target=None):
        if self._visual_scene is not None:
            raise RuntimeError("The preceding frame-trial presentation scene is still active")
        if key not in self.speech:
            raise ValueError("Unknown frame-trial demonstration scene: " + key)
        text = self.speech[key][0]
        self._visual_scene = {"scene": key, "started_s": self.clock.elapsed(), "text_key": text_key(text)}
        self.final_evidence.setdefault("presentation_scenes", []).append(self._visual_scene)
        self.recording.start_step({"id": key}, text, record=True)
        self.presentation.present(self.tr("Проверка обработки"), text)
        if target is not None:
            yield from self.presentation.point(target)
        start_speaking(self, text)

    def end_visual_scene(self):
        if self._visual_scene is None:
            return
        yield from finish_speaking(self)
        if not self.parameters.get("narration_enabled", True):
            yield self.settle(self.presentation.timing.result_hold)
        self.recording.end_step()
        self._visual_scene.update(ended_s=self.clock.elapsed(), status="completed")
        self._visual_scene = None

    def _finish(self, error="", details="", *, blocked=False):
        if not self.done:
            voice = getattr(self, "demo_narration", None)
            if voice is not None:
                voice.stop()
            if self.recording is not None:
                try:
                    self.recording.close()
                    self.recording.check()
                    if not error and not blocked and not self.cancel_requested and not self._artifact_checked:
                        scenes = self.final_evidence.get("presentation_scenes", [])
                        if (len(scenes) != len(self.speech) or {row["scene"] for row in scenes} != set(self.speech)
                                or any(row.get("status") != "completed" for row in scenes)):
                            raise ValueError("The local frame-trial demo did not complete every screenplay scene")
                        if self.parameters.get("record_video", True):
                            contract = validate_movie_contract(self.output, self.recording.viewport, self.speech,
                                narration_enabled=self.parameters.get("narration_enabled", True),
                                asset_root=self.parameters.get("narration_asset_root"))
                        else:
                            contract = {"status": "disabled_by_plan", "scene_count": len(scenes),
                                        "narration_requested": self.parameters.get("narration_enabled", True)}
                        self.final_evidence["recording_contract"] = contract
                        self._artifact_checked = True
                except Exception as failure:
                    error = (error + "; Recording qualification failed: " + str(failure)).lstrip("; ")
                    blocked = False
                    self.final_evidence["recording_contract"] = {"status": "failed", "error": str(failure)}
        super()._finish(error, details, blocked=blocked)


def create_execution(context, *, parameters, parent=None):
    return FrameTrialsDemoExecution(context, parameters=parameters, parent=parent)
