from __future__ import annotations

import os
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

import runtime.dependencies.assets as assets_module
from runtime.dependencies.assets import managed_asset_specs_for_component
from runtime.dependencies.installer import RuntimeDependencyInstaller
from runtime.dependencies.manifest import RuntimeDependencyManifest
from runtime.dependencies.service import RuntimeDependencyService
from utils import ffmpeg_runtime


REPO_ROOT = Path(__file__).resolve().parents[1]
FFMPEG_ARCHIVE = (
    REPO_ROOT
    / ".build"
    / "runtime-dependency-assets"
    / "video"
    / "ffmpeg-release-essentials.zip"
)
ASSET_LOCK = (
    REPO_ROOT / "requirements" / "runtime" / "dependencies" / "assets.lock.json"
)


pytestmark = pytest.mark.skipif(
    os.environ.get("SCREPH_RUN_MANAGED_FFMPEG_SMOKE") != "1",
    reason="set SCREPH_RUN_MANAGED_FFMPEG_SMOKE=1 for the real managed asset smoke",
)


def test_real_managed_ffmpeg_install_resolve_and_execute(tmp_path, monkeypatch):
    if not FFMPEG_ARCHIVE.is_file():
        pytest.skip(f"managed FFmpeg archive is not prepared: {FFMPEG_ARCHIVE}")
    if not ASSET_LOCK.is_file():
        pytest.skip(f"managed asset lock is missing: {ASSET_LOCK}")

    runtime_root = tmp_path / "ScrephData"
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(runtime_root))
    specs = managed_asset_specs_for_component(
        "video.runtime",
        asset_lock_path=ASSET_LOCK,
    )
    assert len(specs) == 1
    spec = specs[0]
    original_get_resource_file = assets_module.get_resource_file

    def resolve_resource(*parts: str) -> Path:
        if parts and parts[-1] == spec.filename:
            return FFMPEG_ARCHIVE
        return original_get_resource_file(*parts)

    monkeypatch.setattr(assets_module, "get_resource_file", resolve_resource)
    installer = RuntimeDependencyInstaller()
    component = installer.manifest.component("video.runtime")
    service = RuntimeDependencyService(
        manifest=RuntimeDependencyManifest((component,)),
    )

    try:
        installer._install_managed_asset(spec)
        service_path = service.executable_path_for_component("video.runtime")
        assert Path(service_path).is_file()

        monkeypatch.setattr(
            ffmpeg_runtime,
            "_managed_ffmpeg_executable",
            lambda: service_path,
        )
        monkeypatch.setattr(
            ffmpeg_runtime.shutil,
            "which",
            lambda name: pytest.fail(f"unexpected PATH fallback: {name}"),
        )
        monkeypatch.setattr(
            ffmpeg_runtime,
            "_imageio_ffmpeg_executable",
            lambda: pytest.fail("unexpected imageio fallback"),
        )
        resolved = ffmpeg_runtime.resolve_ffmpeg_executable()
        assert resolved == service_path

        completed = subprocess.run(
            [resolved, "-version"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=(
                subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            ),
        )
        assert completed.returncode == 0, completed.stdout[-2000:]
        assert completed.stdout.startswith("ffmpeg version ")

        audio_output = tmp_path / "voice-smoke.wav"
        completed = subprocess.run(
            [
                resolved,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:duration=0.1",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(audio_output),
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=(
                subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            ),
        )
        assert completed.returncode == 0, completed.stdout[-2000:]
        with wave.open(str(audio_output), "rb") as audio_file:
            assert audio_file.getframerate() == 16000
            assert audio_file.getnchannels() == 1
            assert audio_file.getsampwidth() == 2

        video_output = tmp_path / "video-smoke.mp4"
        completed = subprocess.run(
            [
                resolved,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=32x32:d=0.1",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(video_output),
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=(
                subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            ),
        )
        assert completed.returncode == 0, completed.stdout[-2000:]
        assert video_output.stat().st_size > 0
    finally:
        if runtime_root.exists():
            shutil.rmtree(runtime_root)
