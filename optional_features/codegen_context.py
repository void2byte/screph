"""Shared helpers for preparing Screph Code context payloads."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ide_interaction.extensions import (
    collect_additional_context_guide_paths,
    prepare_codegen_project_context,
)
from utils.app_paths import get_runtime_file


@dataclass(frozen=True)
class CodegenContextEnvelope:
    context_path: Path
    payload: dict[str, Any]


def build_codegen_context_payload(
    *,
    settings_manager: Any = None,
    workspace: Optional[Path] = None,
    project_json_path: Optional[Path] = None,
    guide_path: Optional[Path] = None,
    mode: str = "codegen",
    message: str = "Сгенерируй код для проекта.",
) -> CodegenContextEnvelope:
    context_path = get_runtime_file("settings_modules", "codegen_context.json")
    prepared = prepare_codegen_project_context(
        settings_manager=settings_manager,
        project_json_path=project_json_path,
        output_dir=workspace,
        workspace=workspace,
        guide_path=guide_path,
        mode=mode,
    )
    if isinstance(prepared, dict):
        raw_project = prepared.get("project_json_path")
        if raw_project is not None:
            try:
                project_json_path = Path(raw_project)
            except Exception:
                pass
        raw_output = prepared.get("output_dir")
        if raw_output is not None:
            try:
                workspace = Path(raw_output)
            except Exception:
                pass

    output_dir = None
    if workspace is not None:
        output_dir = workspace
    elif project_json_path is not None:
        output_dir = project_json_path.parent

    payload = {
        "project_json": str(project_json_path) if project_json_path else None,
        "output_dir": str(output_dir) if output_dir else None,
        "guide_path": str(guide_path) if guide_path else None,
        "guide_paths": [
            str(path)
            for path in collect_additional_context_guide_paths(
                mode=mode,
                settings_manager=settings_manager,
                preferred_guide_path=guide_path,
                project_json_path=project_json_path,
                workspace=workspace,
            )
        ],
        "include_project_json": True,
        "include_guides": True,
        "auto_generate": True,
        "message": str(message or "").strip() or "Сгенерируй код для проекта.",
        "mode": str(mode or "codegen").strip().lower() or "codegen",
        "context_path": str(context_path),
    }

    os.makedirs(context_path.parent, exist_ok=True)
    context_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return CodegenContextEnvelope(context_path=context_path, payload=payload)
