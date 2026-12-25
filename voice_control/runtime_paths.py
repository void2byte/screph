"""Runtime path helpers for reusable voice_control deployments."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading


VOICE_DATA_DIR_ENV = "VOICE_CONTROL_DATA_DIR"
VOICE_MODEL_DIR_ENV = "VOICE_CONTROL_MODEL_DIR"


@dataclass(frozen=True, slots=True)
class VoiceRuntimePathAdapter:
    """Host-owned roots consumed by portable voice path helpers."""

    runtime_root: Path
    model_root: Path


_adapter_lock = threading.RLock()
_host_path_adapter: VoiceRuntimePathAdapter | None = None


def configure_voice_runtime_paths(
    *,
    runtime_root: str | os.PathLike[str],
    model_root: str | os.PathLike[str] | None = None,
) -> VoiceRuntimePathAdapter:
    """Install the process host's explicit runtime/model path adapter."""

    runtime_path = _normalized_path(runtime_root)
    model_path = (
        _normalized_path(model_root)
        if model_root is not None
        else runtime_path / "model"
    )
    adapter = VoiceRuntimePathAdapter(
        runtime_root=runtime_path,
        model_root=model_path,
    )
    global _host_path_adapter
    with _adapter_lock:
        _host_path_adapter = adapter
    return adapter


def get_voice_runtime_root() -> Path:
    """Return the root folder for standalone voice_control runtime data."""
    env_root = _env_path(VOICE_DATA_DIR_ENV)
    if env_root is not None:
        return env_root

    adapter = _configured_adapter()
    if adapter is not None:
        return adapter.runtime_root / "voice_control"

    return Path.home() / ".voice_control"


def get_voice_runtime_file(*parts: str | os.PathLike[str]) -> Path:
    """Return a path under the voice_control runtime root."""
    env_root = _env_path(VOICE_DATA_DIR_ENV)
    if env_root is not None:
        return env_root.joinpath(*map(os.fspath, parts))

    return get_voice_runtime_root().joinpath(*map(os.fspath, parts))


def get_voice_model_file(*parts: str | os.PathLike[str]) -> Path:
    """Return a speech-model path, using Screph's shared model dir when present."""
    env_root = _env_path(VOICE_MODEL_DIR_ENV)
    if env_root is not None:
        return env_root.joinpath(*map(os.fspath, parts))

    data_root = _env_path(VOICE_DATA_DIR_ENV)
    if data_root is not None:
        return data_root.joinpath("model", *map(os.fspath, parts))

    adapter = _configured_adapter()
    if adapter is not None:
        return adapter.model_root.joinpath(*map(os.fspath, parts))

    return get_voice_runtime_root().joinpath("model", *map(os.fspath, parts))


def _env_path(name: str) -> Path | None:
    raw = str(os.getenv(name, "") or "").strip()
    if not raw:
        return None
    return Path(os.path.expandvars(raw)).expanduser()


def _normalized_path(value: str | os.PathLike[str]) -> Path:
    raw = os.fspath(value).strip()
    if not raw:
        raise ValueError("voice runtime path root must not be empty")
    return Path(os.path.expandvars(raw)).expanduser()


def _configured_adapter() -> VoiceRuntimePathAdapter | None:
    with _adapter_lock:
        return _host_path_adapter


__all__ = [
    "VOICE_DATA_DIR_ENV",
    "VOICE_MODEL_DIR_ENV",
    "VoiceRuntimePathAdapter",
    "configure_voice_runtime_paths",
    "get_voice_model_file",
    "get_voice_runtime_file",
    "get_voice_runtime_root",
]
