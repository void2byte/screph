"""Verified local narration assets; demonstrations never synthesize on the network."""
import hashlib
import json
from pathlib import Path
from time import monotonic

from screph_character.speech_score import parse_score

from PySide6.QtCore import QObject, Signal
from ui_common.audio_description import AudioDescription

from utils.app_paths import get_resource_file

ASSET_ROOT = get_resource_file('application_test_lab', 'fixtures', 'narration', 'ru-RU')


def asset_root(locale="ru-RU"):
    from .narration_locales import narration_locale
    locale = narration_locale(locale)
    return ASSET_ROOT if locale == "ru-RU" else get_resource_file(
        'application_test_lab', 'fixtures', 'narration', locale)


def normalized_text(*parts):
    cleaned = (parse_score(str(part)).speech_text for part in parts)
    return " ".join(" ".join(part.split()) for part in cleaned if part.strip())


def text_key(text):
    return hashlib.sha256(normalized_text(text).encode("utf-8")).hexdigest()


def narration_asset(text, root=None, *, locale="ru-RU"):
    text = parse_score(text).speech_text
    from .narration_locales import narration_locale
    locale = narration_locale(locale)
    if root is None:
        try:
            return narration_asset(text, asset_root(locale), locale=locale)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
            from .narration_delivery import cached_path, clip_entry, delivery_catalog, verified
            _descriptor, clips = delivery_catalog(locale=locale)
            entry = clip_entry(text, clips)
            path = cached_path(entry)
            if not verified(path, entry):
                raise RuntimeError(f"Narration is not ready: {text[:120]}")
            return path.resolve()
    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if locale != "ru-RU" and manifest.get("locale") != locale:
        raise ValueError("Narration manifest locale mismatch")
    return local_narration_asset(text, root, manifest["clips"])


def local_narration_asset(text, root, clips):
    """Verify one installed clip using an already loaded local catalogue."""
    key = text_key(text)
    item = clips.get(key)
    if item is None or normalized_text(item["text"]) != normalized_text(text):
        raise RuntimeError(f"No narration for description: {text[:120]}")
    unresolved = root / item["file"]
    if not unresolved.is_file():
        # The source tree lists prepared clips without carrying the recordings.
        raise FileNotFoundError(f"No narration for description: {text[:120]}")
    path = unresolved.resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or unresolved.is_symlink():
        raise ValueError("Narration file is outside its asset directory")
    if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
        raise ValueError("Narration file integrity mismatch")
    return path


class DemoNarration(QObject):
    finished = Signal()

    def __init__(self, execution, *, asset_directory=None, text_resolver=None):
        super().__init__(execution)
        self.execution = execution
        self.asset_directory = Path(asset_directory) if asset_directory is not None else None
        # Authorial scripts may provide already localized, preflighted text.
        # They own exact membership checks; ordinary demos use the catalogue.
        self.text_resolver = text_resolver
        from .narration_locales import current_narration_locale, narration_locale
        language = execution.parameters.get("narration_locale", "auto")
        self.locale = current_narration_locale() if language == "auto" else narration_locale(language)
        self.audio = AudioDescription(self)
        self.audio.started.connect(self._started)
        self.audio.finished.connect(self._finished)
        self.path = None
        self.text = ""
        self._recording = None
        self._verification_error = ""
        self._play_started_at = None
        self._pause_started_at = None
        self._paused_s = 0.0
        self._pause_reasons = set()
        self._humor_filler = False
        self._pending_speech = None
        self._character_position_connection = None

    @property
    def busy(self):
        return self.audio.busy

    @property
    def error(self):
        return self.audio.error or self._verification_error

    def play(self, text, *, wait_filler=False):
        text = parse_score(text).speech_text
        if self.busy:
            if self._humor_filler and not wait_filler and self._pending_speech is None:
                self._pending_speech = text
                from .demo_timing import emit_timing
                emit_timing(self.execution, "audio_queued", clip=text_key(text), reason="contextual_wait_joke")
                return
            raise RuntimeError("The preceding description has not finished")
        self._humor_filler = wait_filler
        if not wait_filler:
            from .demo_humor import alternative_speech
            text = alternative_speech(self.execution, text, locale=self.locale)
        self._source_start = 0.0
        recording = getattr(self.execution, "recording", None)
        trace_enabled = (self.execution.parameters.get("debug_capture_actions", False)
                         and getattr(recording, "_trace_step", None) == "GT-052")
        def trace(phase):
            from .demo_timing import emit_timing
            emit_timing(self.execution, "native_phase", operation="narration", phase=phase)
        if trace_enabled:
            trace("asset_enter")
        from .narration_locales import localized_text
        text = (self.text_resolver or localized_text)(text, self.locale)
        from .demo_timing import emit_timing
        emit_timing(self.execution, "audio_requested", clip=text_key(text), text=text, locale=self.locale)
        try:
            self.path = narration_asset(text, root=self.asset_directory, locale=self.locale)
        except Exception as error:
            emit_timing(self.execution, "audio_unavailable", clip=text_key(text), error=str(error))
            raise
        from .narration_checks import duration_expectation
        self._expectation = duration_expectation(self.path)
        self._expected_duration_s = self._expectation["duration_s"]
        self._verification_error = ""
        self._play_started_at, self._pause_started_at, self._paused_s = None, None, 0.0
        self._pause_reasons.clear()
        if trace_enabled:
            trace("asset_exit")
        self.text = normalized_text(text)
        if trace_enabled:
            self.audio.play(self.path, trace=trace)
        else:
            self.audio.play(self.path)
        emit_timing(self.execution, "audio_start", clip=text_key(text), text=self.text,
                    expected_duration_s=self._expected_duration_s)

    def _started(self):
        from .demo_timing import emit_timing
        from .narration_checks import playback_snapshot
        self._play_started_at = monotonic()
        ex = self.execution
        self._recording = getattr(ex, "recording", None) or getattr(ex, "annotation_recording", None)
        if self._recording:
            # Timing observers may synchronously capture the window while audio
            # keeps playing. Preserve its origin before dispatching that work.
            self._recording.start_audio(self.path)
        emit_timing(self.execution, "audio_playing", clip=text_key(self.text),
                    **playback_snapshot(self.audio))
        actions = self._character_speech_actions()
        if actions is not None and self._expected_duration_s is not None:
            if self._character_position_connection is None:
                self._character_position_connection = self.audio.player.positionChanged.connect(self._character_position)
            from .demo_humor import speech_gesture_cue
            joke = (speech_gesture_cue(ex, self.text, self._expected_duration_s, wait_filler=self._humor_filler)
                    if self.locale == "ru-RU" else None)
            actions.begin(text=self.text, duration_s=self._expected_duration_s,
                          joke=joke, wait_filler=self._humor_filler)

    def _character_speech_actions(self):
        companion = getattr(self.execution, "demonstration_character", None)
        return companion.speech_actions if companion is not None and not companion._closed else None

    def _character_position(self, position_ms):
        if not self.busy or self._play_started_at is None or self._pause_started_at is not None:
            return
        actions = self._character_speech_actions()
        if actions is not None:
            actions.advance(position_ms/1000.)

    def _finished(self):
        actions = self._character_speech_actions()
        if actions is not None:
            actions.stop()
        from .demo_timing import emit_timing
        from .narration_checks import playback_snapshot, qualify_playback
        snapshot = playback_snapshot(self.audio)
        qualification = qualify_playback(self._expected_duration_s, snapshot,
                                         expected_source=self._expectation["source"])
        emit_timing(self.execution, "audio_verification", clip=text_key(self.text),
                    actual_playing_elapsed_s=(monotonic() - self._play_started_at - self._paused_s
                                             if self._play_started_at is not None else None),
                    **snapshot, **qualification)
        if qualification["passed"] is False:
            self._verification_error = "Could not verify narration playback start, end, duration or audio output"
        emit_timing(self.execution, "audio_end", position_s=round(self.audio.player.position() / 1000, 3),
                    error=self.audio.error)
        if self._recording:
            self._recording.end_audio(duration=self.audio.player.position() / 1000 - self._source_start)
        pending, self._pending_speech = self._pending_speech, None
        self._humor_filler = False
        if pending is not None and not self.error:
            # Do not deliver a queued instruction's finished signal for the
            # preceding joke. Both clips retain independent qualifications.
            self.play(pending)
            return
        self.finished.emit()

    def pause(self, *, reason="playback"):
        if not self.busy:
            return
        already_paused = bool(self._pause_reasons)
        self._pause_reasons.add(reason)
        if already_paused:
            return
        actions = self._character_speech_actions()
        if actions is not None:
            actions.pause()
        from .demo_timing import emit_timing
        emit_timing(self.execution, "audio_pause", position_s=round(self.audio.player.position() / 1000, 3))
        if self._recording:
            self._recording.end_audio(duration=self.audio.player.position() / 1000 - getattr(self, '_source_start', 0))
        self.audio.pause()
        if self.busy and self._pause_started_at is None:
            self._pause_started_at = monotonic()

    def resume(self, *, reason="playback"):
        if reason not in self._pause_reasons:
            return
        self._pause_reasons.remove(reason)
        if self._pause_reasons or not self.busy:
            return
        actions = self._character_speech_actions()
        if actions is not None:
            actions.resume()
        from .demo_timing import emit_timing
        emit_timing(self.execution, "audio_resume", position_s=round(self.audio.player.position() / 1000, 3))
        if self._recording and self.path and self.busy:
            self._source_start = self.audio.player.position() / 1000
            self._recording.start_audio(self.path, source_start=self._source_start)
        self.audio.resume()
        if self._pause_started_at is not None:
            self._paused_s += monotonic() - self._pause_started_at
            self._pause_started_at = None

    def stop(self, *, discard_error=False):
        actions = self._character_speech_actions()
        if actions is not None:
            actions.stop("audio_stopped")
        from .demo_timing import emit_timing
        emit_timing(self.execution, "audio_stop", position_s=round(self.audio.player.position() / 1000, 3))
        if self.busy:
            from .narration_checks import playback_snapshot
            emit_timing(self.execution, "audio_interrupted", clip=text_key(self.text),
                        expected_duration_s=getattr(self, "_expected_duration_s", None),
                        reason="scene_recovery" if discard_error else "stop_requested",
                        **playback_snapshot(self.audio))
        if self._recording:
            self._recording.end_audio(duration=self.audio.player.position() / 1000 - getattr(self, '_source_start', 0))
        self._pending_speech = None
        self._humor_filler = False
        self._pause_reasons.clear()
        self.audio.stop()
        if discard_error:
            # The failure is already recorded against its scene. Do not let
            # finish_speaking reject every subsequent clip before it can start.
            self.audio.error = ""
            self._verification_error = ""


def narrator(execution):
    if not execution.parameters.get("narration_enabled", False):
        return None
    if not hasattr(execution, "demo_narration"):
        execution.demo_narration = DemoNarration(execution)
    return execution.demo_narration


def start_speaking(execution, text):
    """Start this step's speech without delaying its actions."""
    voice = narrator(execution)
    if voice is not None:
        voice.play(normalized_text(text))
    else:
        from .demo_timing import emit_timing
        emit_timing(execution, "audio_skipped", clip=text_key(text), reason="narration_disabled")


def finish_speaking(execution, *, completed=None):
    """Step boundary: wait only for speech that is still playing."""
    voice = narrator(execution)
    if voice is None:
        if completed:
            completed()
        return
    wait = getattr(execution, "wait", None) or execution._wait
    try:
        if voice.busy:
            yield wait(lambda: not voice.busy, "Narration playback did not finish", 240)
        if voice.error:
            raise RuntimeError(voice.error)
        if completed:
            completed()
    finally:
        if voice.busy:
            voice.stop()


def speak(execution, text, *, completed=None):
    """Standalone description (such as an introduction) has no parallel action."""
    start_speaking(execution, text)
    yield from finish_speaking(execution, completed=completed)
