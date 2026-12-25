import json
import hashlib
import wave
import struct
import tempfile
from pathlib import Path

import pytest

from application_test_lab.guided_tour import encode as encode_module
from application_test_lab.guided_tour.io_utils import rgba_png


def _recording(root: Path, *, duration=0.1, count=2) -> None:
    (root / "frames").mkdir()
    frames = []
    for index in range(count):
        name = f"frames/{index:06}.png"
        (root / name).write_bytes(rgba_png(32, 24, bytes([index * 20, 40, 80, 255]) * (32 * 24)))
        frames.append({"file": name, "duration": duration})
    (root / "movie.json").write_text(json.dumps({
        "format": "screph.tour-movie.v1", "writer_status": "passed",
        "viewport": [32, 24], "frames": frames,
    }), encoding="utf-8")
    (root / "tour-report.json").write_text(json.dumps({"status": "passed", "scope": "connected"}), encoding="utf-8")


def test_imageio_validation_requires_full_manifest_match():
    manifest = {"viewport": [32, 24], "frames": [{"duration": 0.1}, {"duration": 0.1}]}
    decoded = {"meta": {"source_size": [32, 24], "codec": "h264", "duration": 0.2}, "frame_count": 3}
    evidence = encode_module._validate_imageio_decode(decoded, manifest)
    assert evidence["codec"] == "h264"
    with pytest.raises(RuntimeError, match="frame count"):
        encode_module._validate_imageio_decode({**decoded, "frame_count": 1}, manifest)


def test_encode_uses_imageio_when_ffprobe_is_unavailable(tmp_path, monkeypatch):
    _recording(tmp_path, duration=0.1)
    monkeypatch.setattr(encode_module.shutil, "which", lambda name: None if name == "ffprobe" else None)
    result = encode_module.encode(tmp_path, timeout=60)
    assert result["status"] == "passed", result
    assert result["method"] == "imageio_ffmpeg"
    assert result["validation"]["frame_count"] == 3
    assert (tmp_path / "tour.mp4").is_file()
    report = json.loads((tmp_path / "encoding-report.json").read_text(encoding="utf-8"))
    assert report["method"] == "imageio_ffmpeg"


def test_encode_mixes_audio_clip_and_validates_aac_without_ffprobe(tmp_path, monkeypatch):
    _recording(tmp_path, duration=0.1)
    audio = tmp_path / "audio" / "tone.wav"
    audio.parent.mkdir()
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(struct.pack("<" + "h" * 4800, *([12000] * 4800)))
    manifest = json.loads((tmp_path / "movie.json").read_text(encoding="utf-8"))
    manifest["audio_clips"] = [{"file": "audio/tone.wav", "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                                "start": 0.05, "duration": 0.1, "source_start": 0}]
    (tmp_path / "movie.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(encode_module.shutil, "which", lambda _name: None)
    result = encode_module.encode(tmp_path, timeout=60)
    assert result["status"] == "passed", result
    assert result["audio"]["validation"]["codec"] == "aac"
    assert result["audio"]["validation"]["content"] is True


def test_audio_clip_outside_video_is_rejected(tmp_path):
    _recording(tmp_path, duration=0.1)
    manifest = json.loads((tmp_path / "movie.json").read_text(encoding="utf-8"))
    manifest["audio_clips"] = [{"file": "frames/000000.png", "sha256": hashlib.sha256(
        (tmp_path / "frames/000000.png").read_bytes()).hexdigest(), "start": 0.5, "duration": 0.1}]
    (tmp_path / "movie.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="extends beyond"):
        encode_module._audio_spec(manifest, tmp_path, 0.2)


def test_audio_clip_substantially_shorter_than_requested_is_rejected(tmp_path):
    audio = tmp_path / "short.wav"
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack("<" + "h" * 480, *([1000] * 480)))
    clip = {"source": audio, "start": 0.0, "duration": 0.1, "source_start": 0.0, "file": "short.wav"}
    from utils.ffmpeg_runtime import resolve_ffmpeg_executable
    with tempfile.TemporaryDirectory(dir=tmp_path) as temporary:
        with pytest.raises(RuntimeError, match="shorter"):
            encode_module._audio_timeline(tmp_path, [clip], 0.1, resolve_ffmpeg_executable(),
                                          __import__("pathlib").Path(temporary), timeout=60)


def test_audio_clip_slightly_shorter_than_requested_is_mixed_to_actual_eof(tmp_path):
    audio = tmp_path / "rounded.wav"
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack("<" + "h" * 4750, *([1000] * 4750)))
    clip = {"source": audio, "start": 0.0, "duration": 0.1, "source_start": 0.0, "file": "rounded.wav"}
    from utils.ffmpeg_runtime import resolve_ffmpeg_executable
    with tempfile.TemporaryDirectory(dir=tmp_path) as temporary:
        timeline = encode_module._audio_timeline(tmp_path, [clip], 0.1, resolve_ffmpeg_executable(),
                                                  __import__("pathlib").Path(temporary), timeout=60)
        with wave.open(str(timeline), "rb") as output:
            assert output.getnframes() == 4800


def test_variable_duration_frames_include_only_the_final_hold_packet(tmp_path, monkeypatch):
    _recording(tmp_path, count=4)
    path = tmp_path / "movie.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for frame, duration in zip(manifest["frames"], (.04, .20, .08, .12)):
        frame["duration"] = duration
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(encode_module.shutil, "which", lambda name: None)
    result = encode_module.encode(tmp_path, timeout=60)
    assert result["status"] == "passed", result
    assert result["validation"]["frame_count"] == 5


def test_sparse_keyframes_preserve_long_final_hold(tmp_path, monkeypatch):
    _recording(tmp_path, count=3)
    path = tmp_path / "movie.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for frame, duration in zip(manifest["frames"], (110, 110, 30)):
        frame["duration"] = duration
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(encode_module.shutil, "which", lambda _name: None)
    result = encode_module.encode(tmp_path, timeout=60)
    assert result["status"] == "passed", result
    assert result["validation"]["frame_count"] == 4
    assert result["validation"]["duration"] == pytest.approx(250, abs=.05)


def test_final_step_audio_survives_sparse_video_hold(tmp_path, monkeypatch):
    _recording(tmp_path, count=2)
    path = tmp_path / "movie.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["frames"][0]["duration"] = .04
    manifest["frames"][1]["duration"] = 30
    manifest["segments"] = [
        {"id": "first", "first_frame": 0, "last_frame": 0, "duration": .04},
        {"id": "last", "first_frame": 1, "last_frame": 1, "duration": 30},
    ]
    audio = tmp_path / "audio" / "final.wav"
    audio.parent.mkdir()
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack("<" + "h" * 9600, *([12000] * 9600)))
    manifest["audio_clips"] = [
        {"file": "audio/final.wav", "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
         "start": 29.8, "duration": .2, "source_start": 0},
    ]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(encode_module.shutil, "which", lambda _name: None)
    result = encode_module.encode(tmp_path, timeout=60)
    assert result["status"] == "passed", result
    assert result["validation"]["frame_count"] == 3
    assert result["validation"]["duration"] == pytest.approx(30.04, abs=.05)
    assert result["audio"]["validation"]["content"] is True
    assert result["audio"]["validation"]["duration"] == pytest.approx(30.04, abs=.1)
    # Inspect the muxed artifact too: the final-step speech must still be
    # audible near the end, not merely exist somewhere in the audio stream.
    import subprocess
    from utils.ffmpeg_runtime import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    decoded = encode_module._decode_with_imageio(tmp_path / 'tour.mp4', ffmpeg, timeout=60)
    assert decoded['frame_count'] == 3
    assert decoded['meta']['duration'] == pytest.approx(30.04, abs=.05)
    tail = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-ss', '29.85',
                           '-i', str(tmp_path / 'tour.mp4'), '-t', '0.1', '-map', '0:a:0',
                           '-f', 's16le', '-ac', '1', '-ar', '48000', 'pipe:1'],
                          check=True, capture_output=True, timeout=30).stdout
    assert tail and any(tail)


def test_short_mp3_packet_padding_does_not_fail_narration_export(tmp_path):
    import subprocess
    from utils.ffmpeg_runtime import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    source = tmp_path / 'speech.mp3'
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'sine=frequency=440:sample_rate=24000:duration=2.1',
                    '-c:a', 'libmp3lame', '-b:a', '96k', str(source)], check=True, timeout=30)
    clip = {'source': source, 'file': source.name, 'start': 0.,
            'duration': 2.16, 'source_start': 0.}
    with tempfile.TemporaryDirectory(dir=tmp_path) as temporary:
        timeline = encode_module._audio_timeline(tmp_path, [clip], 2.16, ffmpeg,
                                                 Path(temporary), timeout=30)
        with wave.open(str(timeline), 'rb') as output:
            assert output.getnframes() == round(2.16 * 48000)
        clip['duration'] = 2.4
        with pytest.raises(RuntimeError, match='shorter'):
            encode_module._audio_timeline(tmp_path, [clip], 2.4, ffmpeg,
                                          Path(temporary), timeout=30)
