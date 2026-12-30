import hashlib
import json
import math
import struct
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab import narration
from application_test_lab.guided_tour.recording import TourRecording
from ui_common import audio_description


class _FakeAudio(QObject):
    started = Signal()
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.error = ""
        self.player = type("Player", (), {"position": lambda self: 1000})()

    def play(self, _path):
        self.busy = True

    def pause(self):
        pass

    def resume(self):
        pass

    def stop(self):
        self.busy = False


class _Execution(QObject):
    def __init__(self):
        super().__init__()
        self.parameters = {"narration_enabled": True}
        self.wait_seen = None

    def wait(self, predicate, label, timeout):
        self.wait_seen = (predicate, label, timeout)
        return "audio-wait"


def test_speak_waits_for_end_of_media_and_does_not_complete_early(monkeypatch, tmp_path, capsys):
    source = tmp_path / "clip.wav"
    source.write_bytes(b"wave")
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: source)
    execution = _Execution()
    generator = narration.speak(execution, "описание")
    assert next(generator) == "audio-wait"
    predicate, label, timeout = execution.wait_seen
    assert not predicate()
    execution.demo_narration.audio.busy = False
    with pytest.raises(StopIteration):
        next(generator)
    assert label == "Narration playback did not finish"
    assert timeout == 240
    rows = [json.loads(line.removeprefix("[demo-timing] ")) for line in capsys.readouterr().out.splitlines()
            if line.startswith("[demo-timing] ")]
    requested = next(row for row in rows if row["event"] == "audio_requested")
    started = next(row for row in rows if row["event"] == "audio_start")
    assert requested["clip"] == started["clip"] == narration.text_key("описание")


def test_actions_run_during_speech_and_next_description_waits(monkeypatch, tmp_path):
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: tmp_path / "clip.wav")
    execution = _Execution()
    events = []

    def step():
        narration.start_speaking(execution, "описание")
        events.append("action")
        yield from narration.finish_speaking(execution, completed=lambda: events.append("description_finished"))
        events.append("next_step")

    flow = step()
    assert next(flow) == "audio-wait"
    assert events == ["action"] and execution.demo_narration.busy
    path = execution.demo_narration.path
    with pytest.raises(RuntimeError, match="preceding description"):
        narration.start_speaking(execution, "другое описание")
    assert execution.demo_narration.path == path
    execution.demo_narration.audio.busy = False
    assert list(flow) == []
    assert events == ["action", "description_finished", "next_step"]


def test_no_reading_wait_after_speech_finishes_during_action(monkeypatch, tmp_path):
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: tmp_path / "clip.wav")
    execution = _Execution()
    narration.start_speaking(execution, "описание")
    execution.demo_narration.audio.busy = False
    assert list(narration.finish_speaking(execution)) == []
    assert execution.wait_seen is None


def test_skipped_scene_does_not_reject_the_next_description_with_stale_audio_error(monkeypatch, tmp_path):
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: tmp_path / "clip.wav")
    execution = _Execution()
    voice = narration.narrator(execution)
    voice.audio.error = "Bad first clip"
    with pytest.raises(RuntimeError, match="Bad first clip"):
        list(narration.finish_speaking(execution))
    voice.stop(discard_error=True)
    assert list(narration.finish_speaking(execution)) == []
    narration.start_speaking(execution, "Следующий этап")
    assert voice.busy and not voice.error
    voice.stop()


def test_narration_asset_rejects_missing_and_bad_hash(tmp_path):
    root = tmp_path / "assets"
    root.mkdir()
    clip = root / "clip.wav"
    clip.write_bytes(b"audio")
    key = narration.text_key("Пример")
    (root / "manifest.json").write_text(json.dumps({"clips": {
        key: {"text": "Пример", "file": "clip.wav", "sha256": "bad"}
    }}), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        narration.narration_asset("Пример", root)
    clip.unlink()
    with pytest.raises(FileNotFoundError, match="No narration for description: Пример"):
        narration.narration_asset("Пример", root)


def test_narration_asset_accepts_verified_local_wave(tmp_path):
    root = tmp_path / "assets"
    root.mkdir()
    clip = root / "clip.wav"
    clip.write_bytes(b"audio")
    key = narration.text_key("Пример")
    (root / "manifest.json").write_text(json.dumps({"clips": {
        key: {"text": "Пример", "file": "clip.wav", "sha256": hashlib.sha256(clip.read_bytes()).hexdigest()}
    }}), encoding="utf-8")
    assert narration.narration_asset(" Пример ", root) == clip.resolve()


def test_english_playback_uses_authored_text_and_frozen_locale(monkeypatch, tmp_path):
    from application_test_lab.narration_locales import localized_text
    source = "Показ пройдёт в текущем окне Screph. Он откроет разделы настроек, не меняя ваш проект. После показа вы продолжите работу."
    calls = []
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda text, **options:
                        calls.append((text, options["locale"])) or tmp_path / "english.wav")
    execution = _Execution()
    execution.parameters["narration_locale"] = "en-US"
    voice = narration.narrator(execution)
    execution.parameters["narration_locale"] = "ru-RU"
    voice.play(source)
    assert calls == [(localized_text(source, "en-US"), "en-US")]
    assert voice.text == calls[0][0]


def test_english_missing_audio_never_uses_russian_delivery(monkeypatch, tmp_path):
    from application_test_lab import narration_delivery
    monkeypatch.setattr(narration, "asset_root", lambda _locale: tmp_path / "missing")
    requested = []
    def absent(**options):
        requested.append(options["locale"])
        raise RuntimeError("English delivery not configured")
    monkeypatch.setattr(narration_delivery, "delivery_catalog", absent)
    with pytest.raises(RuntimeError, match="English delivery not configured"):
        narration.narration_asset("English narration.", locale="en-US")
    assert requested == ["en-US"]


def test_prune_stale_narration_rejects_corruption_before_deleting(monkeypatch, tmp_path):
    generation = pytest.importorskip("scripts.dev.generate_demo_narration",
                                     reason="the narration production tools are not part of this copy")

    active_text, stale_text = "Действующая реплика", "Устаревшая реплика"
    active_key, stale_key = narration.text_key(active_text), narration.text_key(stale_text)
    clips = {}
    for key, text in ((active_key, active_text), (stale_key, stale_text)):
        asset = tmp_path / f"{key}.mp3"
        asset.write_bytes(text.encode("utf-8"))
        clips[key] = {"text": text, "file": asset.name,
                      "sha256": hashlib.sha256(asset.read_bytes()).hexdigest()}
    manifest = {"format": "screph.demo-narration.v1", "clips": clips}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(generation, "ASSET_ROOT", tmp_path)
    monkeypatch.setattr(generation, "source_texts", lambda: {active_key: active_text})

    clips[stale_key]["sha256"] = "bad"
    with pytest.raises(ValueError, match="damaged"):
        generation.prune_stale(path, manifest)
    assert (tmp_path / f"{stale_key}.mp3").exists()
    assert set(json.loads(path.read_text("utf-8"))["clips"]) == {active_key, stale_key}

    clips[stale_key]["sha256"] = hashlib.sha256(stale_text.encode("utf-8")).hexdigest()
    assert generation.prune_stale(path, manifest) == 1
    assert not (tmp_path / f"{stale_key}.mp3").exists()
    assert (tmp_path / f"{active_key}.mp3").exists()
    assert set(json.loads(path.read_text("utf-8"))["clips"]) == {active_key}


def _write_wave(path, seconds=0.4):
    rate = 44100
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(rate)
        samples = [int(9000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(round(rate * seconds))]
        output.writeframes(struct.pack("<" + "h" * len(samples), *samples))


def test_audio_description_rejects_unavailable_multimedia_backend(monkeypatch):
    class UnavailablePlayer(QObject):
        def isAvailable(self):
            return False

    monkeypatch.setattr(audio_description, "QAudioOutput", QObject)
    monkeypatch.setattr(audio_description, "QMediaPlayer", UnavailablePlayer)
    with pytest.raises(RuntimeError, match="Qt Multimedia playback backend is unavailable"):
        audio_description.AudioDescription()


@pytest.mark.parametrize("native_trace", [False, True])
def test_audio_description_local_wave_reaches_end_of_media(qtbot, tmp_path, native_trace):
    source = tmp_path / "tone.wav"
    _write_wave(source)
    description = narration.AudioDescription()
    started = []; finished = []
    description.started.connect(lambda: started.append(True))
    description.finished.connect(lambda: finished.append(True))
    phases = []
    description.play(source, trace=phases.append if native_trace else None)
    qtbot.waitUntil(lambda: bool(started), timeout=5000)
    qtbot.waitUntil(lambda: bool(finished), timeout=5000)
    assert len(finished) == 1 and not description.busy


def test_audio_description_pause_resume_and_stop_do_not_finish_early(qtbot, tmp_path):
    source = tmp_path / "tone.wav"
    _write_wave(source, seconds=0.6)
    description = narration.AudioDescription()
    started = []; finished = []
    description.started.connect(lambda: started.append(True))
    description.finished.connect(lambda: finished.append(True))
    description.play(source)
    qtbot.waitUntil(lambda: bool(started), timeout=5000)
    description.pause()
    qtbot.wait(180)
    assert not finished and description.busy
    description.resume()
    qtbot.waitUntil(lambda: bool(finished), timeout=5000)
    assert len(finished) == 1
    description.play(source)
    qtbot.waitUntil(lambda: len(started) == 2, timeout=5000)
    description.stop()
    qtbot.wait(250)
    assert len(finished) == 1 and not description.busy


def test_audio_description_invalid_media_emits_failure(qtbot, tmp_path):
    source = tmp_path / "invalid.wav"
    source.write_bytes(b"not-a-wave")
    description = narration.AudioDescription()
    failures = []
    description.failed.connect(lambda message: failures.append(message))
    description.play(source)
    qtbot.waitUntil(lambda: bool(failures), timeout=5000)
    assert failures and not description.busy


def test_narration_qualifies_native_wave_duration_and_completed_playback(qtbot, monkeypatch, tmp_path, capsys):
    source = tmp_path / "qualified.wav"
    _write_wave(source, seconds=0.4)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: source)
    execution = _Execution()
    voice = narration.narrator(execution)
    narration.start_speaking(execution, "Проверяем завершение реплики")
    qtbot.waitUntil(lambda: not voice.busy, timeout=5000)
    rows = [json.loads(line.removeprefix("[demo-timing] ")) for line in capsys.readouterr().out.splitlines()
            if line.startswith("[demo-timing] ")]
    result = next(row for row in rows if row["event"] == "audio_verification")
    assert result["passed"] and result["played_to_end"] and result["duration_matches"]
    assert result["expected_duration_s"] == 0.4 and result["actual_duration_s"] == pytest.approx(0.4, abs=0.02)
    assert result["expected_duration_source"] == "wav_frames" and not voice.error


def test_manifest_duration_requires_the_exact_clip_hash(tmp_path):
    from application_test_lab.narration_checks import duration_expectation
    source = tmp_path / "clip.mp3"
    source.write_bytes(b"independent metadata fixture")
    manifest = {"clips": {"clip": {"file": source.name, "duration_seconds": 8.0,
                 "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert duration_expectation(source) == {"duration_s": 8.0, "source": "verified_manifest"}
    source.write_bytes(b"changed")
    assert duration_expectation(source)["duration_s"] is None


@pytest.mark.parametrize("change", [{"started": False}, {"position_s": 2.0}, {"muted": True}])
def test_unspoken_truncated_or_muted_phrase_never_qualifies(change):
    from application_test_lab.narration_checks import qualify_playback
    snapshot = dict(started=True, media_status="EndOfMedia", position_s=10.0,
                    muted=False, volume=1.0, error="")
    snapshot.update(change)
    assert qualify_playback(10.0, snapshot)["passed"] is False


class _Clock:
    def __init__(self):
        self.value = 0.0
        self.paused = False

    def elapsed(self):
        return self.value


class _RecordingExecution(QObject):
    def __init__(self, output, clock):
        super().__init__()
        self.output, self.clock = output, clock


@pytest.mark.parametrize("finish, seconds", [(True, 1.0), (False, 0.4)])
def test_playback_trace_delay_does_not_shift_recorded_audio_origin(
        tmp_path, monkeypatch, finish, seconds):
    from types import SimpleNamespace
    from application_test_lab import demo_timing

    source = tmp_path / "tone.wav"
    _write_wave(source, seconds=1.0)
    clock = _Clock()
    clock.value = 2.0
    execution = _Execution()
    execution.output, execution.clock = tmp_path, clock
    execution.recording = TourRecording(execution, video=False)
    execution.recording.writer = object()
    execution.recording.current = {"id": "step", "start": 1.0}
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda _text, **_options: source)
    voice = narration.narrator(execution)
    position = [0]
    voice.audio._started = True
    voice.audio.player = SimpleNamespace(
        position=lambda: position[0], duration=lambda: 1000,
        mediaStatus=lambda: "EndOfMedia")
    voice.audio.output = SimpleNamespace(isMuted=lambda: False, volume=lambda: 1.0)
    emit_timing = demo_timing.emit_timing

    def delayed_trace(owner, event, **details):
        if event == "audio_playing":
            clock.value += .15  # Synchronous observation while playback advances.
        emit_timing(owner, event, **details)

    monkeypatch.setattr(demo_timing, "emit_timing", delayed_trace)
    voice.play("Описание")
    voice.audio.started.emit()
    clock.value = 2.0 + seconds
    position[0] = round(seconds * 1000)
    if finish:
        voice.audio.busy = False
        voice.audio.finished.emit()
        assert not voice.error
    else:
        voice.stop()
    clip, = execution.recording.audio_clips
    assert clip["start"] == pytest.approx(1.0)
    assert clip["duration"] == pytest.approx(seconds)
    assert clip["source_start"] == 0
    assert (tmp_path / clip["file"]).read_bytes() == source.read_bytes()


def test_recording_audio_pause_resume_offsets_are_active_timeline_offsets(tmp_path):
    source = tmp_path / "tone.wav"
    _write_wave(source, seconds=0.5)
    clock = _Clock()
    execution = _RecordingExecution(tmp_path, clock)
    recording = TourRecording(execution, video=False)
    recording.writer = object()
    recording.current = {"id": "step", "start": 0.0, "first_frame": 0, "duration": 0.0}
    recording.start_audio(source)
    clock.value = 0.2
    recording.end_audio(duration=0.2)
    clock.value = 0.5
    recording.start_audio(source, source_start=0.2)
    clock.value = 0.7
    recording.end_audio(duration=0.2)
    assert [round(item["start"], 3) for item in recording.audio_clips] == [0.0, 0.5]
    assert [round(item["duration"], 3) for item in recording.audio_clips] == [0.2, 0.2]


@pytest.mark.parametrize("first, second", [("playback", "graph-checkpoint"),
                                          ("graph-checkpoint", "playback")])
def test_narration_resume_preserves_other_pause_and_records_each_fragment_once(
        tmp_path, monkeypatch, first, second):
    from types import SimpleNamespace

    source = tmp_path / "tone.wav"
    _write_wave(source, seconds=1.0)
    clock = _Clock()
    execution = _Execution()
    execution.output, execution.clock = tmp_path, clock
    execution.recording = TourRecording(execution, video=False)
    execution.recording.writer = object()
    execution.recording.current = {"id": "step", "start": 0.0}
    monkeypatch.setattr(narration, "AudioDescription", _FakeAudio)
    monkeypatch.setattr(narration, "narration_asset", lambda *args, **kwargs: source)
    voice = narration.narrator(execution)
    position, actions = [0], []
    voice.audio.player = SimpleNamespace(position=lambda: position[0])
    voice.audio.pause = lambda: actions.append("pause")
    voice.audio.resume = lambda: actions.append("resume")
    voice.play("Описание")
    voice.audio.started.emit()
    clock.value, position[0] = 0.3, 300
    voice.pause(reason=first)
    voice.pause(reason=second)
    clock.value = 0.8
    voice.resume(reason=first)
    assert actions == ["pause"]
    assert len(execution.recording.audio_clips) == 1
    clock.value = 1.0
    voice.resume(reason=second)
    voice.resume(reason=second)
    assert actions == ["pause", "resume"]
    clock.value, position[0] = 1.7, 1000
    voice.stop()
    assert not voice._pause_reasons
    clips = execution.recording.audio_clips
    assert [(clip["start"], clip["source_start"], clip["duration"]) for clip in clips] == pytest.approx(
        [(0.0, 0.0, 0.3), (1.0, 0.3, 0.7)])

    position[0] = 0
    voice.play("Следующая реплика")
    voice.pause(reason="graph-checkpoint")
    voice.stop()
    voice.play("Ещё одна реплика")
    assert not voice._pause_reasons
    voice.resume()
    assert actions == ["pause", "resume", "pause"]
    voice.stop()


@pytest.mark.parametrize("elapsed, expected_duration", [(0.5, 0.5), (0.3, 0.3)])
def test_recording_audio_copy_delay_preserves_start_and_early_stop(
        tmp_path, monkeypatch, elapsed, expected_duration):
    from application_test_lab.guided_tour import recording as recording_module

    source = tmp_path / "tone.wav"
    _write_wave(source, seconds=0.5)
    clock = _Clock()
    clock.value = 2.0
    execution = _RecordingExecution(tmp_path, clock)
    recording = TourRecording(execution, video=False)
    recording.writer = object()
    recording.segments = [{"duration": 4.0}]
    recording.current = {"id": "step", "start": 1.0, "first_frame": 0, "duration": 0.0}
    copyfile = recording_module.shutil.copyfile

    def delayed_copy(*args, **kwargs):
        clock.value += 0.2
        return copyfile(*args, **kwargs)

    monkeypatch.setattr(recording_module.shutil, "copyfile", delayed_copy)
    recording.start_audio(source)
    clock.value = 2.0 + elapsed
    recording.end_audio(duration=0.5)

    clip, = recording.audio_clips
    assert clip["start"] == pytest.approx(5.0)
    assert clip["duration"] == pytest.approx(expected_duration)
    assert clip["source_start"] == 0.0
    assert (tmp_path / clip["file"]).read_bytes() == source.read_bytes()
