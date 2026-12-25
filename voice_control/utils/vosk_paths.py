"""Canonical path helpers for Vosk speech models."""

from __future__ import annotations

import os
from pathlib import Path

from voice_control.runtime_paths import get_voice_model_file


_VOSK_MODEL_CORE_FILES = (
    "am/final.mdl",
    "conf/mfcc.conf",
    "conf/model.conf",
    "graph/phones/word_boundary.int",
)
_VOSK_MODEL_GRAPH_LAYOUTS = (
    ("graph/HCLG.fst",),
    ("graph/HCLr.fst", "graph/Gr.fst"),
)


def get_vosk_models_dir() -> Path:
    """Return the canonical directory for Vosk and recasepunc models."""
    return get_voice_model_file()


def resolve_vosk_model_path(model_path: str | os.PathLike[str] | None) -> str:
    """Resolve a Vosk model path against the canonical runtime model directory."""
    if model_path is None:
        return ""

    raw_text = os.fspath(model_path).strip()
    if not raw_text:
        return ""

    candidate = Path(os.path.expandvars(raw_text)).expanduser()
    if candidate.is_absolute():
        return os.fspath(candidate)

    normalized_parts = tuple(part for part in candidate.parts if part not in ("", "."))
    if normalized_parts and normalized_parts[0] == "ScrephData":
        normalized_parts = normalized_parts[1:]
    if normalized_parts and normalized_parts[0] == "model":
        normalized_parts = normalized_parts[1:]
    return os.fspath(get_vosk_models_dir().joinpath(*normalized_parts))


def find_vosk_model_layout_issues(
    model_path: str | os.PathLike[str],
) -> tuple[str, ...]:
    """Return missing core assets without loading the native Vosk model."""

    root = Path(model_path)
    issues = [
        relative_path
        for relative_path in _VOSK_MODEL_CORE_FILES
        if not _is_nonempty_file(root / relative_path)
    ]
    if not any(
        all(_is_nonempty_file(root / relative_path) for relative_path in layout)
        for layout in _VOSK_MODEL_GRAPH_LAYOUTS
    ):
        issues.append(
            "graph/HCLG.fst or graph/HCLr.fst + graph/Gr.fst"
        )
    return tuple(issues)


def _is_nonempty_file(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0
