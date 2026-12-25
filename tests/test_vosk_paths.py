import os
import sys
from pathlib import Path

from voice_control import runtime_paths
from voice_control.utils.vosk_paths import resolve_vosk_model_path


def test_resolve_vosk_model_path_ignores_legacy_install_dir(monkeypatch, tmp_path):
    install_root = tmp_path / "InstalledApp"
    legacy_model_dir = (
        install_root / "ml_models" / "vosk" / "vosk-model-small-ru-0.22"
    )
    legacy_model_dir.mkdir(parents=True)

    executable = install_root / "Screph.exe"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", os.fspath(executable))
    monkeypatch.delenv(runtime_paths.VOICE_DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(runtime_paths.VOICE_MODEL_DIR_ENV, raising=False)
    monkeypatch.setattr(runtime_paths, "_host_path_adapter", None)
    model_root = tmp_path / "HostData" / "models"
    runtime_paths.configure_voice_runtime_paths(
        runtime_root=tmp_path / "HostData", model_root=model_root,
    )

    resolved = resolve_vosk_model_path("model/vosk-model-small-ru-0.22")

    assert resolved == os.fspath(
        model_root / "vosk-model-small-ru-0.22"
    )
    assert resolved != os.fspath(legacy_model_dir.resolve())


def test_vosk_recognizers_do_not_invent_model_paths():
    for source_path in (
        "voice_control/recognizers/vosk_recognizer.py",
        "voice_control/recognizers/vosk_streaming_recognizer.py",
    ):
        source = Path(source_path).read_text(encoding="utf-8")
        assert "vosk-model-small-{lang}" not in source
        assert "vosk-model-small-{language_code}" not in source
