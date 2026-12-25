import os
from pathlib import Path

import pytest

from screen_selector.capture.application import video_cut_editor
from utils import ffmpeg_runtime
from voice_control.utils import ffmpeg as voice_ffmpeg


def _disable_candidates(monkeypatch):
    monkeypatch.delenv("SCREPH_FFMPEG_EXE", raising=False)
    monkeypatch.setattr(
        ffmpeg_runtime,
        "_managed_ffmpeg_executable",
        lambda: (_ for _ in ()).throw(RuntimeError("managed unavailable")),
    )
    monkeypatch.setattr(ffmpeg_runtime.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        ffmpeg_runtime,
        "_imageio_ffmpeg_executable",
        lambda: (_ for _ in ()).throw(RuntimeError("imageio unavailable")),
    )


def test_ffmpeg_resolver_prefers_explicit_override(tmp_path, monkeypatch):
    executable = tmp_path / "explicit" / "ffmpeg.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"ffmpeg")
    monkeypatch.setenv("SCREPH_FFMPEG_EXE", str(executable))
    monkeypatch.setattr(
        ffmpeg_runtime,
        "_managed_ffmpeg_executable",
        lambda: pytest.fail("managed resolver must not run"),
    )

    assert ffmpeg_runtime.resolve_ffmpeg_executable() == str(executable)


def test_ffmpeg_resolver_prefers_managed_runtime_over_path_and_imageio(
    tmp_path,
    monkeypatch,
):
    managed = tmp_path / "managed" / "ffmpeg.exe"
    managed.parent.mkdir()
    managed.write_bytes(b"ffmpeg")
    monkeypatch.delenv("SCREPH_FFMPEG_EXE", raising=False)
    monkeypatch.setattr(
        ffmpeg_runtime,
        "_managed_ffmpeg_executable",
        lambda: str(managed),
    )
    monkeypatch.setattr(
        ffmpeg_runtime.shutil,
        "which",
        lambda _name: pytest.fail("PATH fallback must not run"),
    )

    assert ffmpeg_runtime.resolve_ffmpeg_executable() == str(managed)


def test_ffmpeg_resolver_uses_path_then_imageio_fallback(tmp_path, monkeypatch):
    _disable_candidates(monkeypatch)
    global_executable = tmp_path / "global" / "ffmpeg.exe"
    global_executable.parent.mkdir()
    global_executable.write_bytes(b"global")
    monkeypatch.setattr(
        ffmpeg_runtime.shutil,
        "which",
        lambda name: str(global_executable) if name == "ffmpeg" else None,
    )

    assert ffmpeg_runtime.resolve_ffmpeg_executable() == str(global_executable)

    imageio_executable = tmp_path / "imageio" / "ffmpeg.exe"
    imageio_executable.parent.mkdir()
    imageio_executable.write_bytes(b"imageio")
    monkeypatch.setattr(ffmpeg_runtime.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        ffmpeg_runtime,
        "_imageio_ffmpeg_executable",
        lambda: str(imageio_executable),
    )

    assert ffmpeg_runtime.resolve_ffmpeg_executable() == str(imageio_executable)


def test_ffmpeg_resolver_reports_all_failed_sources(monkeypatch):
    _disable_candidates(monkeypatch)
    monkeypatch.setenv("SCREPH_FFMPEG_EXE", "missing-explicit-ffmpeg.exe")

    with pytest.raises(ffmpeg_runtime.FFmpegResolutionError) as error:
        ffmpeg_runtime.resolve_ffmpeg_executable()

    message = str(error.value)
    assert "SCREPH_FFMPEG_EXE" in message
    assert "video.runtime" in message
    assert "PATH" in message
    assert "imageio-ffmpeg" in message


def test_voice_and_video_consumers_delegate_to_shared_resolver(tmp_path, monkeypatch):
    executable = tmp_path / "ffmpeg.exe"
    executable.write_bytes(b"ffmpeg")
    voice_ffmpeg.get_ffmpeg_executable.cache_clear()
    monkeypatch.setattr(
        voice_ffmpeg,
        "resolve_ffmpeg_executable",
        lambda: str(executable),
    )
    monkeypatch.setattr(
        video_cut_editor,
        "resolve_ffmpeg_executable",
        lambda: str(executable),
    )

    assert voice_ffmpeg.get_ffmpeg_executable() == str(executable)
    assert video_cut_editor.VideoCutEditor._resolve_ffmpeg_path() == str(executable)
    voice_ffmpeg.get_ffmpeg_executable.cache_clear()


def test_voice_path_setup_returns_absolute_binary_without_process_mutation(
    tmp_path,
    monkeypatch,
):
    executable = tmp_path / "managed" / "ffmpeg.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"ffmpeg")
    monkeypatch.setattr(
        voice_ffmpeg,
        "resolve_ffmpeg_executable",
        lambda: str(executable),
    )
    original_path = os.environ.get("PATH", "")
    voice_ffmpeg.get_ffmpeg_executable.cache_clear()
    voice_ffmpeg.get_ffmpeg_path_alias.cache_clear()

    resolved = voice_ffmpeg.prepend_ffmpeg_to_path()

    assert resolved == str(executable)
    assert os.environ.get("PATH", "") == original_path
    voice_ffmpeg.get_ffmpeg_executable.cache_clear()
    voice_ffmpeg.get_ffmpeg_path_alias.cache_clear()


def test_video_consumer_translates_shared_resolution_error(monkeypatch):
    monkeypatch.setattr(
        video_cut_editor,
        "resolve_ffmpeg_executable",
        lambda: (_ for _ in ()).throw(
            ffmpeg_runtime.FFmpegResolutionError("no ffmpeg")
        ),
    )

    with pytest.raises(video_cut_editor.VideoCutError, match="no ffmpeg"):
        video_cut_editor.VideoCutEditor._resolve_ffmpeg_path()


def test_google_audio_conversion_uses_shared_resolver_and_cleans_failed_output(
    tmp_path,
    monkeypatch,
):
    from voice_control.recognizers import google_recognizer

    source = tmp_path / "source.raw"
    source.write_bytes(b"not-wave")
    output = tmp_path / "converted.wav"

    def fake_mkstemp(*, suffix):
        assert suffix == ".wav"
        descriptor = os.open(output, os.O_CREAT | os.O_RDWR)
        return descriptor, str(output)

    captured_commands = []
    monkeypatch.setattr(google_recognizer.tempfile, "mkstemp", fake_mkstemp)
    monkeypatch.setattr(
        google_recognizer,
        "resolve_ffmpeg_executable",
        lambda: str(tmp_path / "managed" / "ffmpeg.exe"),
    )
    monkeypatch.setattr(
        google_recognizer.subprocess,
        "run",
        lambda command, **_kwargs: captured_commands.append(command),
    )
    recognizer_stub = object()

    result = google_recognizer.GoogleSpeechRecognizer._convert_audio_if_needed(
        recognizer_stub,
        str(source),
        16000,
    )

    assert result == str(output)
    assert captured_commands[0][0] == str(tmp_path / "managed" / "ffmpeg.exe")

    output.unlink()
    monkeypatch.setattr(
        google_recognizer,
        "resolve_ffmpeg_executable",
        lambda: (_ for _ in ()).throw(
            ffmpeg_runtime.FFmpegResolutionError("unavailable")
        ),
    )

    result = google_recognizer.GoogleSpeechRecognizer._convert_audio_if_needed(
        recognizer_stub,
        str(source),
        16000,
    )

    assert result == str(source)
    assert not output.exists()
